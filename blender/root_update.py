"""Invocation-local, one-pass replacement of ordinary base Geometry Nodes nodes.

The authoritative root and its structural I/O are never copied on success.
The one native root backup is used only for best-effort late failure recovery.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import bpy

from ..errors import CompileError, CompileRecoveryError
from ..function_instances import FUNCTION_ROOT_OWNER_ID_PROP
from .group_authority import is_authority_ineligible_group, mark_transaction_private
from .group_backend import (
    BlenderGroupBuildTransaction, _copy_node_properties, _sync_curve_mapping_state,
    _has_local_collection, _resolve_standalone_copy_socket, _sync_repeat_zone_dynamic_items,
    _verify_standalone_copy, _verify_standalone_defaults,
    _validate_collection_copy_source, _verify_collection_edges,
    _sync_bundle_dynamic_items,
)
from . import raw_nodes


_IO_TYPES = frozenset({'NodeGroupInput', 'NodeGroupOutput'})


@dataclass(frozen=True)
class RootUpdateResult:
    """Successful native root publication and local compatibility results."""

    target: object
    skipped_boundary_links: int
    placed_function_groups: tuple[str, ...] = ()


class RootUpdateError(CompileError):
    """Failed root update; `may_have_mutated` tells the UI whether Undo is needed."""

    def __init__(self, message, *, may_have_mutated: bool):
        """Retain whether a failed attempt needs Blender Undo history."""
        super().__init__(message)
        self.may_have_mutated = may_have_mutated


def validate_base_target(target):
    """Reject ineligible roots at the earliest boundary shared by UI/API."""
    if getattr(target, 'bl_idname', None) != 'GeometryNodeTree':
        raise CompileError('Open a base Geometry Nodes tree in the Node Editor')
    if (getattr(target, 'library', None) is not None
            or getattr(target, 'is_library_indirect', False)
            or not getattr(target, 'is_editable', True)):
        raise CompileError('The base Geometry Nodes tree is linked or read-only')
    if is_authority_ineligible_group(target):
        raise CompileError('Transaction-private or provisional node groups cannot be used as a base tree')
    if target.get(FUNCTION_ROOT_OWNER_ID_PROP) or target.get('nodeforge_function_definition_owner'):
        raise CompileError('An authoritative NodeForge function group cannot be used as a base tree')
    if target.get('nodeforge_mesh_compute_stage_v1'):
        raise CompileError('Mesh Compute-managed private roots cannot be used as a base tree')
    return target


def _action_paths(action):
    """Yield FCurve paths from a legacy or layered Blender Action."""
    # Blender 5.2 actions may store curves in slotted channelbags.
    for curve in getattr(action, 'fcurves', ()):
        yield curve.data_path
    for layer in getattr(action, 'layers', ()):
        for strip in layer.strips:
            for bag in getattr(strip, 'channelbags', ()):
                for curve in bag.fcurves:
                    yield curve.data_path


def _animation_paths(tree):
    """Yield driver and active/NLA Action paths, including inactive NLA strips."""
    animation = tree.animation_data
    if animation is None:
        return
    for curve in animation.drivers:
        yield curve.data_path
    if animation.action is not None:
        yield from _action_paths(animation.action)
    # NLA strips can own Actions even when no active Action is assigned.
    for track in animation.nla_tracks:
        for strip in track.strips:
            if strip.action is not None:
                yield from _action_paths(strip.action)


def reject_node_local_animation(tree):
    """Disallow ordinary-node FCurves and drivers before any root mutation."""
    paths = tuple(_animation_paths(tree))
    if not paths:
        return
    for node in _ordinary(tree):
        # Blender owns RNA escaping; the separator prevents partial name matches.
        prefix = node.path_from_id()
        if any(path.startswith((prefix + '.', prefix + '[')) for path in paths):
            raise CompileError(
                f'Root node animation/driver path targets ordinary node {node.name!r}'
            )


def _ordinary(tree):
    """Return physical root nodes other than structural Group Input/Output."""
    return tuple(node for node in tree.nodes if node.bl_idname not in _IO_TYPES)


def _point(node):
    """Capture an absolute editor location independent of any parent Frame."""
    position = getattr(node, 'location_absolute', None)
    if position is not None:
        return tuple(position)
    position = tuple(node.location)
    parent = node.parent
    while parent is not None:
        position = tuple(a + b for a, b in zip(position, parent.location))
        parent = parent.parent
    return position


def _place_absolute(node, position):
    """Position a node in root coordinates even when nested under a Frame."""
    parent = node.parent
    if parent is not None:
        origin = _point(parent)
        node.location = tuple(a - b for a, b in zip(position, origin))
    else:
        node.location = position



def _parent_depth(node):
    """Return Frame nesting depth so layout parents move before children."""
    depth = 0
    parent = node.parent
    while parent is not None:
        depth += 1
        parent = parent.parent
    return depth


def _shape(node):
    """Identify a conservative physical node/function counterpart for layout."""
    group = getattr(node, 'node_tree', None) if node.bl_idname == 'GeometryNodeGroup' else None
    if group is not None:
        function = (group.get('nodeforge_function_definition_owner'),
                    group.get('nodeforge_module_name'),
                    group.get('nodeforge_function_instance_key'))
        key = function if any(function) else ('manual', group.as_pointer())
    else:
        key = None
    return (node.bl_idname, key, getattr(node, 'operation', None),
            getattr(node, 'data_type', None))


def _matches(old, new):
    """Match ordered identical shapes, otherwise only individually unique shapes."""
    old_shapes = [_shape(node) for node in old]
    new_shapes = [_shape(node) for node in new]
    if old_shapes == new_shapes:
        return {a.as_pointer(): b for a, b in zip(old, new)}
    old_counts, new_counts = Counter(old_shapes), Counter(new_shapes)
    unique = {shape: node for node, shape in zip(new, new_shapes) if new_counts[shape] == 1}
    return {node.as_pointer(): unique[shape]
            for node, shape in zip(old, old_shapes)
            if old_counts[shape] == 1 and shape in unique}


def _socket_ref(node, socket, *, output):
    """Detach physical socket identity, display name, type and socket index."""
    sockets = node.outputs if output else node.inputs
    return (socket.identifier, socket.name, socket.bl_idname,
            next(i for i, candidate in enumerate(sockets) if candidate == socket))


def _resolve_socket(node, ref, *, output):
    """Resolve only a unique compatible socket, never guess between duplicates."""
    sockets = node.outputs if output else node.inputs
    identifier, name, kind, index = ref
    candidates = [s for s in sockets if s.identifier == identifier and s.bl_idname == kind]
    if len(candidates) == 1 and candidates[0].name == name:
        return candidates[0]
    candidates = [s for s in sockets if s.name == name and s.bl_idname == kind]
    if len(candidates) == 1 and list(sockets).index(candidates[0]) == index:
        return candidates[0]
    return None


def _boundary(tree):
    """Record pre-stage I/O-facing links in native output-to-input direction."""
    edges = []
    for link in tree.links:
        source, dest = link.from_node, link.to_node
        if (source.bl_idname in _IO_TYPES) == (dest.bl_idname in _IO_TYPES):
            continue
        edges.append((source.as_pointer(), _socket_ref(source, link.from_socket, output=True),
                      dest.as_pointer(), _socket_ref(dest, link.to_socket, output=False)))
    return tuple(edges)


def _interface_signature(tree):
    """Capture immutable interface ordering, identities and defaults for validation."""
    signature = []
    for item in tree.interface.items_tree:
        default = getattr(item, 'default_value', None)
        if default is not None and not isinstance(default, (int, float, bool, str)):
            try:
                default = tuple(default)
            except TypeError:
                default = repr(default)
        signature.append((item.item_type, item.name, getattr(item, 'identifier', None),
                          getattr(item, 'in_out', None), getattr(item, 'socket_type', None),
                          default))
    return tuple(signature)


def _reconnect_boundary(tree, records, matched):
    """Restore compatible, unambiguous pre-stage I/O links in original direction."""
    skipped = 0
    io_by_pointer = {node.as_pointer(): node for node in tree.nodes if node.bl_idname in _IO_TYPES}
    for source_pointer, output_ref, target_pointer, input_ref in records:
        source = matched.get(source_pointer) or io_by_pointer.get(source_pointer)
        target = matched.get(target_pointer) or io_by_pointer.get(target_pointer)
        if source is None or target is None:
            skipped += 1
            continue
        output = _resolve_socket(source, output_ref, output=True)
        input_ = _resolve_socket(target, input_ref, output=False)
        if output is None or input_ is None:
            skipped += 1
            continue
        # Never replace a newly staged input or guess between competing old edges.
        if not getattr(input_, 'is_multi_input', False) and input_.is_linked:
            skipped += 1
            continue
        tree.links.new(output, input_)
    return skipped


def _backup_node_pairs(tree, backup):
    """Bind the native copy to exact original nodes before any child mutation."""
    from .update import _capture_node_identity

    originals = tuple(tree.nodes)
    copies = tuple(backup.nodes)
    if (_interface_signature(tree) != _interface_signature(backup)
            or len(originals) != len(copies)):
        raise CompileError('Native root backup changed interface or node count')
    def layout(node):
        return tuple(tuple((socket.identifier, socket.name, socket.bl_idname) for socket in sockets)
                     for sockets in (node.inputs, node.outputs))

    pairs = {}
    for original, mirror in zip(originals, copies):
        identity = _capture_node_identity(original)
        if _capture_node_identity(mirror) != identity or layout(original) != layout(mirror):
            raise CompileError('Native root backup changed node/socket identity')
        if _has_local_collection(original):
            proofs = {}
            _verify_standalone_copy(original, mirror, proofs=proofs)
            _verify_standalone_defaults(original, mirror)
            if raw_nodes.is_raw_node(original):
                raw_nodes.validate_collection_raw_copy(original, mirror, proofs=proofs)
        pairs[original.name] = (identity, original, mirror)
    def edges(graph):
        return Counter((link.from_node.name, _socket_ref(link.from_node, link.from_socket, output=True),
                        link.to_node.name, _socket_ref(link.to_node, link.to_socket, output=False))
                       for link in graph.links)
    if edges(tree) != edges(backup):
        raise CompileError('Native root backup changed link identity')
    return pairs


def _root_rollback_projection(transaction, tree, backup, pairs, removed):
    """Prove event-local mirrors; discharge only deliberately deleted root endpoints.

    With no removals this is the pre-deletion check. On failure, leave the journal
    untouched so the ordinary strict rollback can still attempt recovery.
    """
    from .update import _capture_node_identity

    for name, (identity, original, mirror) in pairs.items():
        live = tree.nodes.get(name)
        copied = backup.nodes.get(name)
        if copied != mirror or copied is None or _capture_node_identity(copied) != identity:
            raise CompileError(f'Rollback lost native backup node {name!r}')
        if name in removed:
            if live is not None:
                raise CompileError(f'Rollback found unexpected replacement of deleted root node {name!r}')
        elif live != original or live is None or _capture_node_identity(live) != identity:
            raise CompileError(f'Rollback lost original root node {name!r}')

    projected = []
    for event in transaction._mutation_journal:
        for key in ('group_nodes', 'links'):
            records = event['external_state'][key]
            root_records = [record for record in records if record['tree'] == tree]
            mirror_records = [record for record in records if record['tree'] == backup]
            # Match full captured payload, including old and new references, values
            # and physical keys, with multiplicity within this exact mutation event.
            unmatched = list(mirror_records)
            for record in root_records:
                identities = ([record['node']] if key == 'group_nodes' else
                              [record[side]['node'] for side in ('from', 'to')])
                for identity in identities:
                    if identity[0] not in pairs or pairs[identity[0]][0] != identity:
                        raise CompileError('Rollback record does not identify an original root node')
                payload = {k: v for k, v in record.items() if k != 'tree'}
                matches = [i for i, candidate in enumerate(unmatched)
                           if {k: v for k, v in candidate.items() if k != 'tree'} == payload]
                # Multiple identical link records are legal only at matching
                # multiplicity. Group-node records must be individually unique.
                if not matches or (key == 'group_nodes' and len(matches) != 1):
                    raise CompileError(f'Rollback root backup record missing or ambiguous ({key})')
                unmatched.pop(matches[0])
            if unmatched:
                raise CompileError(f'Rollback root backup has unmatched records ({key})')
            if removed:
                def keep(record):
                    if record['tree'] != tree:
                        return True
                    names = ([record['node'][0]] if key == 'group_nodes' else
                             [record[side]['node'][0] for side in ('from', 'to')])
                    return not any(name in removed for name in names)
                projected.append((records, [record for record in records if keep(record)]))
    for records, kept in projected:
        records[:] = kept


def _remove_original_node(tree, node, removed):
    """Record intentional deletion even when native removal raises afterwards."""
    name = node.name
    if tree.nodes.get(name) != node:
        raise CompileError(f'Original root node {name!r} disappeared before cutover')
    try:
        tree.nodes.remove(node)
    except Exception:
        # Inspect the original handle, not a name which another node could take.
        try:
            pointer = node.as_pointer()
        except ReferenceError:
            removed.add(name)
        else:
            if not any(live.as_pointer() == pointer for live in tree.nodes):
                removed.add(name)
        raise
    else:
        removed.add(name)


def _rehearse_root_restore(target, backup):
    """Exercise reconstruction with old dependency versions and native I/O."""
    scratch = target.copy()
    try:
        mark_transaction_private(scratch)
        for node in _ordinary(scratch):
            scratch.nodes.remove(node)
        _copy_missing_old_nodes(scratch, backup, set())
    except Exception as error:
        try:
            _remove_backup(scratch)
        except Exception as cleanup:
            error.add_note(f'Root rehearsal cleanup also failed: {cleanup}')
        raise
    else:
        _remove_backup(scratch)


def _copy_missing_old_nodes(tree, backup, old_ptrs):
    """Best-effort local reconstruction, retaining surviving structural nodes."""
    _validate_collection_copy_source(backup)
    # Old nodes that survived a partial cutover are deliberately not duplicated.
    survived = {node.name: node for node in _ordinary(tree)
                if node.as_pointer() in old_ptrs}
    mapped = dict(survived)
    proofs = {}
    for source in backup.nodes:
        if source.bl_idname in _IO_TYPES or source.name in mapped:
            continue
        target = tree.nodes.new(source.bl_idname)
        if raw_nodes.is_raw_node(source):
            raw_nodes.copy_raw_node_properties(source, target, proofs=proofs)
        else:
            _copy_node_properties(source, target, proofs=proofs)
        mapped[source.name] = target
    # Assign parent references in a separate pass after all Frames exist.
    for source in backup.nodes:
        if source.bl_idname in _IO_TYPES:
            continue
        target = mapped.get(source.name)
        if target is None:
            continue
        parent = source.parent
        target.parent = mapped.get(parent.name) if parent is not None else None
        target.location = tuple(source.location)
    _sync_repeat_zone_dynamic_items(backup, mapped)
    _sync_bundle_dynamic_items(backup, mapped)
    _sync_curve_mapping_state(backup, mapped)
    io = {n.name: n for n in tree.nodes if n.bl_idname in _IO_TYPES}
    copied_edges = []
    for link in backup.links:
        source = mapped.get(link.from_node.name) or io.get(link.from_node.name)
        dest = mapped.get(link.to_node.name) or io.get(link.to_node.name)
        if source is None or dest is None:
            continue
        if link.from_node.bl_idname in _IO_TYPES and link.to_node.bl_idname in _IO_TYPES:
            continue  # Physical I/O-only edges were never deleted.
        def endpoint(original, socket, target, *, output):
            if _has_local_collection(original):
                return _resolve_standalone_copy_socket(original, socket, target, output=output, proofs=proofs)
            return _resolve_socket(target, _socket_ref(original, socket, output=output), output=output)

        left = endpoint(link.from_node, link.from_socket, source, output=True)
        right = endpoint(link.to_node, link.to_socket, dest, output=False)
        if left is None or right is None:
            raise RuntimeError(f'Cannot restore root link {link.from_node.name} -> {link.to_node.name}')
        copied_edges.append((link, left, right))
        if any(edge.from_socket == left and edge.to_socket == right for edge in tree.links):
            continue
        restored = tree.links.new(left, right)
        if (_has_local_collection(link.from_node)
                or _has_local_collection(link.to_node)):
            if restored.from_socket != left or restored.to_socket != right or not restored.is_valid:
                raise CompileError('Collection copy: Blender did not preserve the restored root link')
    for original in backup.nodes:
        if not _has_local_collection(original):
            continue
        target = mapped[original.name]
        _verify_standalone_copy(original, target, proofs=proofs)
        _verify_standalone_defaults(original, target)
        if raw_nodes.is_raw_node(original):
            raw_nodes.validate_collection_raw_copy(original, target, proofs=proofs)
            raw_nodes.validate_raw_node_after_cutover(target, tree)
    _verify_collection_edges(tree, copied_edges,
                             [mapped[node.name] for node in backup.nodes if _has_local_collection(node)])
    return mapped


def _restore_structural_io(tree, io_nodes, positions, active_outputs, parent_names):
    """Restore physical I/O Frame parenting and locations after failed cutover."""
    for node in io_nodes:
        parent_name = parent_names.get(node.as_pointer())
        if parent_name is not None:
            parent = tree.nodes.get(parent_name)
            if parent is None or parent.bl_idname != 'NodeFrame':
                raise RuntimeError(f'Cannot restore structural I/O Frame {parent_name!r}')
            node.parent = parent
        _place_absolute(node, positions[node.as_pointer()])
        if node.bl_idname == 'NodeGroupOutput':
            node.is_active_output = active_outputs[node.as_pointer()]


def _remove_staged(tree, preexisting_ptrs):
    """Remove all attempt-created nodes, including unexpected structural ones."""
    failures = []
    for node in tuple(tree.nodes):
        if node.as_pointer() not in preexisting_ptrs:
            try:
                tree.nodes.remove(node)
            except Exception as exc:
                failures.append(f'new node cleanup: {exc}')
    return failures


def _remove_backup(backup):
    """Dispose of the sole private copy, including on failed attempts."""
    if backup is not None and any(group is backup for group in bpy.data.node_groups):
        bpy.data.node_groups.remove(backup, do_unlink=True)


def _fail(error, failures, *, possible_change):
    """Describe cleanup failures independently and retain Undo if state may differ."""
    summary = str(error)
    notes = getattr(error, '__notes__', ())
    if notes:
        summary += '; ' + '; '.join(notes)
    if failures:
        summary += '; ' + '; '.join(failures)
    raise RootUpdateError(summary, may_have_mutated=possible_change or bool(failures)) from error


def _definition_shape(node):
    """Identify a canonical function independently of its current specialization."""
    import json
    if node.bl_idname != "GeometryNodeGroup" or node.node_tree is None:
        return _shape(node)
    group = node.node_tree
    key = group.get("nodeforge_function_definition_owner")
    if key:
        try:
            identity = json.loads(key)
            identity.pop("signature", None)
            key = json.dumps(identity, sort_keys=True)
        except (ValueError, TypeError, AttributeError):
            pass
        return (node.bl_idname, key, bool(group.get("nodeforge_function_instance_key")))
    extension_key = group.get("nodeforge_extension_call_authority_v1")
    if extension_key:
        return (node.bl_idname, extension_key)
    return _shape(node)


def _root_correspondence(original, working, mode):
    """Match native copies by node identity and rebuilt ordinary nodes conservatively."""
    matched = {}
    for old in original.nodes:
        if mode == "GROUPS_ONLY" or old.bl_idname in _IO_TYPES:
            new = working.nodes.get(old.name)
            if new is not None and new.bl_idname == old.bl_idname:
                matched[old.as_pointer()] = new
    if mode == "ROOT_REPLACEMENT":
        old_nodes = _ordinary(original)
        new_nodes = _ordinary(working)
        # UNIQUE instance keys distinguish repeated calls with unchanged occurrence
        # identity. SHARED calls still require an unambiguous canonical match.
        def occurrence(node):
            group = node.node_tree if node.bl_idname == "GeometryNodeGroup" else None
            return group.get("nodeforge_function_instance_key") if group else None
        old_occ = Counter(occurrence(node) for node in old_nodes)
        new_occ = Counter(occurrence(node) for node in new_nodes)
        by_occ = {occurrence(node): node for node in new_nodes if occurrence(node)
                  and new_occ[occurrence(node)] == 1}
        for old in old_nodes:
            key = occurrence(old)
            if key and old_occ[key] == 1 and key in by_occ:
                matched[old.as_pointer()] = by_occ[key]
        used = {node.as_pointer() for node in matched.values()}
        old_nodes = tuple(node for node in old_nodes if node.as_pointer() not in matched)
        new_nodes = tuple(node for node in new_nodes if node.as_pointer() not in used)
        old_shapes = [_definition_shape(node) for node in old_nodes]
        new_shapes = [_definition_shape(node) for node in new_nodes]
        old_counts, new_counts = Counter(old_shapes), Counter(new_shapes)
        by_shape = {shape: node for shape, node in zip(new_shapes, new_nodes) if new_counts[shape] == 1}
        for node, shape in zip(old_nodes, old_shapes):
            if old_counts[shape] == 1 and shape in by_shape:
                matched[node.as_pointer()] = by_shape[shape]
    return matched


def _interface_item(group, socket, direction):
    """Locate a group instance's native interface item by actual identifier."""
    return next((item for item in group.interface.items_tree
                 if item.item_type == "SOCKET" and item.in_out == direction
                 and item.identifier == socket.identifier), None)


def _matching_instance_socket(old_node, old_socket, new_node, *, output):
    """Resolve a compatible instance endpoint without retargeting an obsolete ID."""
    sockets = new_node.outputs if output else new_node.inputs
    direction = "OUTPUT" if output else "INPUT"
    if old_node.bl_idname in _IO_TYPES:
        matches = [socket for socket in sockets if socket.identifier == old_socket.identifier
                   and socket.bl_idname == old_socket.bl_idname]
        return matches[0] if len(matches) == 1 else None
    if old_node.bl_idname != "GeometryNodeGroup" or not old_node.node_tree or not new_node.node_tree:
        return _resolve_socket(new_node, _socket_ref(old_node, old_socket, output=output), output=output)
    old_group, new_group = old_node.node_tree, new_node.node_tree
    old_key = old_group.get("nodeforge_function_definition_owner")
    new_key = new_group.get("nodeforge_function_definition_owner")
    if old_key == new_key and (old_key or old_group.name == new_group.name or old_group == new_group):
        matches = [socket for socket in sockets if socket.identifier == old_socket.identifier
                   and socket.bl_idname == old_socket.bl_idname]
        return matches[0] if len(matches) == 1 else None
    if not output:
        from .interface import _get_group_input_declarations, _interface_socket_key
        item = _interface_item(old_group, old_socket, direction)
        loc = _interface_socket_key(old_group, item) if item is not None else None
        previous = [record for record in _get_group_input_declarations(old_group).values()
                    if (record["display_name"], record["socket_type"], record["occurrence"]) == loc]
        if len(previous) == 1:
            decl = previous[0]["declaration_id"]
            matches = [record for record in _get_group_input_declarations(new_group).values()
                       if record["declaration_id"].target_name == decl.target_name
                       and record["declaration_id"].declaration_ordinal == decl.declaration_ordinal
                       and record["socket_type"] == previous[0]["socket_type"]]
            if len(matches) != 1:
                return None
            record = matches[0]
            items = [item for item in new_group.interface.items_tree if item.item_type == "SOCKET"
                     and item.in_out == direction and _interface_socket_key(new_group, item) ==
                     (record["display_name"], record["socket_type"], record["occurrence"])]
            if len(items) != 1:
                return None
            return next((socket for socket in sockets if socket.identifier == items[0].identifier
                         and socket.bl_idname == old_socket.bl_idname), None)
    matches = [socket for socket in sockets if socket.name == old_socket.name
               and socket.bl_idname == old_socket.bl_idname]
    old_matches = [socket for socket in (old_node.outputs if output else old_node.inputs)
                   if socket.name == old_socket.name and socket.bl_idname == old_socket.bl_idname]
    return matches[0] if len(matches) == len(old_matches) == 1 else None


def _reconcile_local_defaults(old, new, explicit):
    """Compare the old caller directly with its original child interface."""
    from .update import (_copy_socket_default_value, _defaults_equal,
                         _rotation_defaults_equal, _set_captured_socket_default)
    if old.bl_idname != "GeometryNodeGroup" or not old.node_tree or not new.node_tree:
        return
    for previous in old.inputs:
        if previous.is_linked or not hasattr(previous, "default_value"):
            continue
        current = _matching_instance_socket(old, previous, new, output=False)
        if current is None or current.is_linked or current.identifier in explicit:
            continue
        original_item = _interface_item(old.node_tree, previous, "INPUT")
        current_item = _interface_item(new.node_tree, current, "INPUT")
        if original_item is None or current_item is None or not hasattr(original_item, "default_value"):
            continue
        old_value = _copy_socket_default_value(previous)
        old_default = _copy_socket_default_value(original_item)
        new_default = _copy_socket_default_value(current_item)
        equal = (old_value is None and old_default is None)
        if not equal:
            equal = (_rotation_defaults_equal(old_value, old_default)
                     if previous.bl_idname == "NodeSocketRotation"
                     else _defaults_equal(old_value, old_default))
        if not _set_captured_socket_default(current, new_default if equal else old_value):
            raise CompileError("Could not reconcile compatible local function input")


def reconcile_working_root(original, working, mode, explicit_inputs, created_entries):
    """Reconcile only eligible local state from the intact original before remap."""
    from .node_selection import select_new_nodes

    matched = _root_correspondence(original, working, mode)
    created_entry_ids = {node.as_pointer() for node in created_entries}
    surviving = set()
    for previous in original.nodes:
        current = matched.get(previous.as_pointer())
        if current is None:
            continue
        copied = mode == "GROUPS_ONLY" or previous.bl_idname in _IO_TYPES
        if copied:
            surviving.add(current.as_pointer())
        if mode == "ROOT_REPLACEMENT" and current.as_pointer() not in created_entry_ids:
            _place_absolute(current, _point(previous))
        if mode == "ROOT_REPLACEMENT" or (previous.bl_idname == "GeometryNodeGroup"
                                          and previous.node_tree != current.node_tree):
            _reconcile_local_defaults(previous, current, explicit_inputs.get(current.as_pointer(), ()))

    # Only destinations already wired by the new executable body suppress replay.
    supplied = {link.to_socket.as_pointer() for link in working.links} if mode == "ROOT_REPLACEMENT" else set()
    skipped = 0
    restored_multi = {}
    for link in original.links:
        old_src, old_dst = link.from_node, link.to_node
        src, dst = matched.get(old_src.as_pointer()), matched.get(old_dst.as_pointer())
        if mode == "ROOT_REPLACEMENT":
            if old_src.bl_idname not in _IO_TYPES and old_dst.bl_idname not in _IO_TYPES:
                continue
        elif not any(old.bl_idname == "GeometryNodeGroup" and new is not None
                     and old.node_tree != new.node_tree
                     for old, new in ((old_src, src), (old_dst, dst))):
            continue
        if src is None or dst is None:
            skipped += 1
            continue
        output = _matching_instance_socket(old_src, link.from_socket, src, output=True)
        input_ = _matching_instance_socket(old_dst, link.to_socket, dst, output=False)
        if output is None or input_ is None:
            skipped += 1
            continue
        existing = next((edge for edge in input_.links if edge.from_socket == output), None)
        if existing is not None:
            continue
        if input_.as_pointer() in supplied or (input_.is_linked and not input_.is_multi_input):
            skipped += 1
            continue
        restored = working.links.new(output, input_)
        restored.is_muted = link.is_muted
        if input_.is_multi_input:
            restored_multi[input_.as_pointer()] = (link.to_socket, input_)
    # Native copies already preserve order. If rebinding required missing
    # multi-input edges to be restored, reorder only an exact eligible set.
    for old_input, new_input in restored_multi.values():
        desired = []
        for edge in sorted(old_input.links, key=lambda link: link.multi_input_sort_id):
            src = matched.get(edge.from_node.as_pointer())
            if src is None:
                continue
            socket = _matching_instance_socket(edge.from_node, edge.from_socket, src, output=True)
            candidate = next((link for link in new_input.links if link.from_socket == socket), None)
            if candidate is not None:
                desired.append(candidate)
        if len(desired) != len(new_input.links):
            continue
        for index, wanted in enumerate(desired):
            ordered = sorted(new_input.links, key=lambda link: link.multi_input_sort_id)
            if wanted != ordered[index]:
                wanted.swap_multi_input_sort_id(ordered[index])

    if mode == "ROOT_REPLACEMENT" and created_entries:
        right = max((_point(node)[0] + max(node.width, node.dimensions.x)
                     for node in working.nodes if node.as_pointer() not in created_entry_ids), default=-80)
        x = right + 80
        for node in created_entries:
            node.location = (x, 0)
            x += node.width + 80

    select_new_nodes(working, [node for node in working.nodes if node.as_pointer() not in surviving])
    return skipped


def publish_prepared_root(prepared, target, backend, session, *, entries,
                          root_owner_uuid, mode):
    """Build root and all child groups in one attempt, then publish native IDs."""
    from ..function_instances import FunctionCompilationTrace
    from .direct_composition import (
        validate_prepared_direct, materialize_definition_entries, place_definition_entries,
    )
    from .function_materializer import FunctionMaterializationContext, FunctionMaterializer
    from .root_candidate import build_working_root
    from .generated_resources import (
        GeneratedResourceTransaction, read_group_manifest, write_group_manifest,
    )

    validate_base_target(target)
    validate_prepared_direct(prepared)
    if mode not in {"ROOT_REPLACEMENT", "GROUPS_ONLY"}:
        raise CompileError("Unsupported prepared root mode")
    transaction = BlenderGroupBuildTransaction()
    created = []
    working = target
    explicit_inputs = {}
    skipped = 0
    manifest = read_group_manifest(target)
    try:
        if mode == "ROOT_REPLACEMENT":
            resources = GeneratedResourceTransaction(owner_group_uuid=root_owner_uuid)
            working, context = build_working_root(
                prepared, target, backend, session, transaction=transaction,
                root_owner_uuid=root_owner_uuid, resource_transaction=resources,
            )
            explicit_inputs = context.explicit_group_inputs
            groups = materialize_definition_entries(
                entries, context.function_materializer, context.function_materialization_context,
            )
            manifest = resources.manifest()
            write_group_manifest(working, manifest)
        else:
            # Materialize required children before deciding whether the root itself
            # needs a copy. True no-ops retain the original native root.
            context = FunctionMaterializationContext(
                function_group_cache={}, function_group_transaction=transaction,
                function_compilation_trace=FunctionCompilationTrace(),
                source_callable_session=session,
            )
            groups = materialize_definition_entries(
                entries, FunctionMaterializer(group_backend=backend), context,
            )
            current = {transaction.working_for(node.node_tree).as_pointer()
                       for node in target.nodes if node.bl_idname == "GeometryNodeGroup"
                       and node.node_tree is not None}
            rebinding = any(transaction.working_for(node.node_tree) is not node.node_tree
                            for node in target.nodes if node.bl_idname == "GeometryNodeGroup"
                            and node.node_tree is not None)
            if rebinding or any(group.as_pointer() not in current for group in groups):
                working = transaction.allocate_working(original=target)

        if working is not target:
            for node in working.nodes:
                if node.bl_idname == "GeometryNodeGroup" and node.node_tree is not None:
                    child = transaction.working_for(node.node_tree)
                    if child is not node.node_tree:
                        node.node_tree = child
            place_definition_entries(working, groups, created_nodes=created, mode=mode)
            if _interface_signature(working) != _interface_signature(target):
                raise CompileError("Native working root changed the existing interface")
            skipped = reconcile_working_root(target, working, mode, explicit_inputs, created)
            transaction.complete_working(working, new_manifest=manifest)
        transaction.commit()
        return RootUpdateResult(working, skipped, tuple(node.node_tree.name for node in created))
    except Exception as error:
        if isinstance(error, CompileRecoveryError):
            if not transaction._closed:
                try:
                    transaction.rollback()
                except CompileRecoveryError as cleanup:
                    error = CompileRecoveryError(error.primary_error,
                                                 (*error.cleanup_errors, cleanup.primary_error,
                                                  *cleanup.cleanup_errors), phase=error.phase)
            raise RootUpdateError(str(error), may_have_mutated=True) from error
        if transaction._closed:
            # Preflight rejection has already discarded the attempt. Only the
            # structured recovery error above indicates an uncertain publication.
            raise RootUpdateError(str(error), may_have_mutated=transaction._publication_started) from error
        try:
            transaction.rollback()
        except CompileRecoveryError as cleanup:
            recovery = CompileRecoveryError(error, (cleanup.primary_error, *cleanup.cleanup_errors),
                                            phase="discard")
            raise RootUpdateError(str(recovery), may_have_mutated=True) from recovery
        raise RootUpdateError(str(error), may_have_mutated=False) from error
