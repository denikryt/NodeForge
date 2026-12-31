"""Build and reconcile a native working root before authoritative publication."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import TYPE_CHECKING, Mapping, Sequence, Iterable, cast

if TYPE_CHECKING:
    from bpy.types import Node, NodeSocket, NodeTree, GeometryNodeGroup, NodeTreeInterfaceSocket, NodeLinks, GeometryNodeTree


from ..core.errors import CompileError, CompileRecoveryError
from ..blender.group_authority import validate_base_target, _validate_composition_root_owner_id
from ..blender.interface import (
    _interface_signature, _get_group_input_declarations, _interface_socket_key,
    _get_group_input_defaults,
)
from ..blender.group_backend import BlenderGroupBuildTransaction, BlenderGroupBackend
from ..semantic.group import SemanticGroupCompilation
from ..semantic.source_callable_session import SourceCallableSession
from ..blender.interface import _tree_interface, _is_socket_item
from ..blender.values import InputIntents

import json
from ..semantic.class_socket_contracts import read_class_socket_contracts
from ..blender.input_delivery import input_intent_key
from ..blender.update import (_copy_socket_default_value, _defaults_equal,
                         _rotation_defaults_equal, _set_captured_socket_default)
from ..blender.node_selection import select_new_nodes
from ..blender.generated_resources import (
    GROUP_MANIFEST_PROP, build_manifest, GeneratedResourceTransaction, ResourceManifest, read_group_manifest,
    write_group_manifest,
)
from ..semantic.function_instances import FunctionCompilationTrace
from ..blender.direct_composition import (
        validate_prepared_direct, materialize_definition_entries, create_definition_entries, PreparedDefinitionEntry,
    )
from ..blender.function_materializer import FunctionMaterializationContext, FunctionMaterializer
from ..blender.root_candidate import build_working_root
from ..semantic.root_outputs import has_root_outputs
from ..blender.root_outputs import bind_root_outputs, verify_root_outputs
from ..blender.root_inputs import verify_root_input_schema


_InputIntents = Mapping[tuple[int, str, str, int | None], str]
_IO_TYPES = frozenset({'NodeGroupInput', 'NodeGroupOutput'})


@dataclass(frozen=True)
class RootUpdateResult:
    """Successful native root publication and local compatibility results."""

    target: NodeTree
    skipped_boundary_links: int
    placed_function_groups: tuple[str, ...] = ()


class RootUpdateError(CompileError):
    """Failed root update; `may_have_mutated` tells the UI whether Undo is needed."""

    def __init__(self, message: str, *, may_have_mutated: bool) -> None:
        """Retain whether a failed attempt needs Blender Undo history."""
        super().__init__(message)
        self.may_have_mutated = may_have_mutated


def _ordinary(tree: NodeTree) -> tuple[Node, ...]:
    """Return physical root nodes other than structural Group Input/Output."""
    return tuple(node for node in tree.nodes if node.bl_idname not in _IO_TYPES)


def _point(node: Node) -> tuple[float, ...]:
    """Capture an absolute editor location independent of any parent Frame."""
    position = getattr(node, 'location_absolute', None)
    if position is not None:
        return tuple(position)
    position = tuple(cast(Iterable[float], node.location))
    parent = node.parent
    while parent is not None:
        position = tuple(a + b for a, b in zip(position, cast(Iterable[float], parent.location)))
        parent = parent.parent
    return position


def _place_absolute(node: Node, position: Sequence[float]) -> None:
    """Position a node in root coordinates even when nested under a Frame."""
    parent = node.parent
    if parent is not None:
        origin = _point(parent)
        node.location = tuple(a - b for a, b in zip(position, origin))
    else:
        node.location = position



def _shape(node: Node) -> tuple[object, ...]:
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


def _socket_ref(node: Node, socket: NodeSocket, *, output: bool) -> tuple[str, str, str, int]:
    """Detach physical socket identity, display name, type and socket index."""
    sockets = node.outputs if output else node.inputs
    return (socket.identifier, socket.name, socket.bl_idname,
            next(i for i, candidate in enumerate(sockets) if candidate == socket))


def _resolve_socket(node: Node, ref: tuple[str, str, str, int], *, output: bool) -> NodeSocket | None:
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


def _definition_shape(node: Node) -> tuple[object, ...]:
    """Identify a canonical function independently of its current specialization."""
    if node.bl_idname != "GeometryNodeGroup" or cast("GeometryNodeGroup", node).node_tree is None:
        return _shape(node)
    group = cast("NodeTree", cast("GeometryNodeGroup", node).node_tree)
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


def _root_correspondence(original: NodeTree, working: NodeTree, mode: str) -> dict[int, Node]:
    """Match native copies by node identity and rebuilt ordinary nodes conservatively."""
    matched = {}
    for old in original.nodes:
        if mode == "GROUPS_ONLY" or old.bl_idname in _IO_TYPES:
            new = cast("Node | None", working.nodes.get(old.name))
            if new is not None and new.bl_idname == old.bl_idname:
                matched[old.as_pointer()] = new
    if mode == "ROOT_REPLACEMENT":
        old_nodes = _ordinary(original)
        new_nodes = _ordinary(working)
        # UNIQUE instance keys distinguish repeated calls with unchanged occurrence
        # identity. SHARED calls still require an unambiguous canonical match.
        def occurrence(node: Node) -> object:
            group = cast("GeometryNodeGroup", node).node_tree if node.bl_idname == "GeometryNodeGroup" else None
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
        if old_shapes == new_shapes:
            for old, new in zip(old_nodes, new_nodes):
                if old.bl_idname != "GeometryNodeGroup":
                    matched[old.as_pointer()] = new
        old_counts, new_counts = Counter(old_shapes), Counter(new_shapes)
        by_shape = {shape: node for shape, node in zip(new_shapes, new_nodes) if new_counts[shape] == 1}
        for node, shape in zip(old_nodes, old_shapes):
            if old_counts[shape] == 1 and shape in by_shape:
                matched[node.as_pointer()] = by_shape[shape]
    return matched


def _interface_item(group: NodeTree, socket: NodeSocket, direction: str) -> NodeTreeInterfaceSocket | None:
    """Locate a group instance's native interface item by actual identifier."""
    return next((item for item in _tree_interface(group).items_tree
                 if _is_socket_item(item) and item.in_out == direction
                 and item.identifier == socket.identifier), None)


def _matching_instance_socket(
    old_node: Node, old_socket: NodeSocket, new_node: Node, *, output: bool,
) -> NodeSocket | None:
    """Resolve a compatible instance endpoint without retargeting an obsolete ID."""
    sockets = new_node.outputs if output else new_node.inputs
    direction = "OUTPUT" if output else "INPUT"
    if old_node.bl_idname in _IO_TYPES:
        matches = [socket for socket in sockets if socket.identifier == old_socket.identifier
                   and socket.bl_idname == old_socket.bl_idname]
        return matches[0] if len(matches) == 1 else None
    if old_node.bl_idname != "GeometryNodeGroup" or not cast("GeometryNodeGroup", old_node).node_tree or not cast("GeometryNodeGroup", new_node).node_tree:
        return _resolve_socket(new_node, _socket_ref(old_node, old_socket, output=output), output=output)
    old_group = cast("NodeTree", cast("GeometryNodeGroup", old_node).node_tree)
    new_group = cast("NodeTree", cast("GeometryNodeGroup", new_node).node_tree)
    old_contracts = read_class_socket_contracts(old_group, verify_saved=True)
    new_contracts = read_class_socket_contracts(new_group, verify_saved=True)
    old_contract = old_contracts.get((direction, old_socket.identifier))
    def compatible(socket: NodeSocket) -> bool:
        return new_contracts.get((direction, socket.identifier)) == old_contract
    old_key = old_group.get("nodeforge_function_definition_owner")
    new_key = new_group.get("nodeforge_function_definition_owner")
    if old_key == new_key and (old_key or old_group.name == new_group.name or old_group == new_group):
        matches = [socket for socket in sockets if socket.identifier == old_socket.identifier
                   and socket.bl_idname == old_socket.bl_idname and compatible(socket)]
        return matches[0] if len(matches) == 1 else None
    if not output:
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
            items = [item for item in _tree_interface(new_group).items_tree if _is_socket_item(item)
                     and item.in_out == direction and _interface_socket_key(new_group, item) ==
                     (record["display_name"], record["socket_type"], record["occurrence"])]
            if len(items) != 1:
                return None
            return next((socket for socket in sockets if socket.identifier == items[0].identifier
                         and socket.bl_idname == old_socket.bl_idname and compatible(socket)), None)
    matches = [socket for socket in sockets if socket.name == old_socket.name
               and socket.bl_idname == old_socket.bl_idname and compatible(socket)]
    old_matches = [socket for socket in (old_node.outputs if output else old_node.inputs)
                   if socket.name == old_socket.name and socket.bl_idname == old_socket.bl_idname]
    return matches[0] if len(matches) == len(old_matches) == 1 else None


def _reconcile_local_defaults(old: Node, new: Node, input_intents: _InputIntents) -> None:
    """Compare the old caller directly with its original child interface."""
    if old.bl_idname != "GeometryNodeGroup" or not cast("GeometryNodeGroup", old).node_tree or not cast("GeometryNodeGroup", new).node_tree:
        return
    old, new = cast("GeometryNodeGroup", old), cast("GeometryNodeGroup", new)
    declared = _get_group_input_defaults(cast("NodeTree", old.node_tree))
    for previous in old.inputs:
        if previous.is_linked or not hasattr(previous, "default_value"):
            continue
        current = _matching_instance_socket(old, previous, new, output=False)
        if current is None or current.is_linked or input_intents.get(input_intent_key(current)) == "actual":
            continue
        original_item = _interface_item(cast("NodeTree", old.node_tree), previous, "INPUT")
        current_item = _interface_item(cast("NodeTree", new.node_tree), current, "INPUT")
        if original_item is None or current_item is None or not hasattr(original_item, "default_value"):
            continue
        old_value = _copy_socket_default_value(previous)
        record = declared.get(_interface_socket_key(cast("NodeTree", old.node_tree), original_item))
        old_default = (record["default"] if record and record.get("has_default", True)
                       else _copy_socket_default_value(original_item))
        new_default = _copy_socket_default_value(current_item)
        equal = (old_value is None and old_default is None)
        if not equal:
            equal = (_rotation_defaults_equal(old_value, old_default)
                     if previous.bl_idname == "NodeSocketRotation"
                     else _defaults_equal(old_value, old_default))
        if not _set_captured_socket_default(current, new_default if equal else old_value):
            raise CompileError("Could not reconcile compatible local function input")


def _reconcile_captured_nodes(
    original: NodeTree, matched: Mapping[int, Node], mode: str,
    input_intents: _InputIntents, created_entry_ids: set[int],
) -> set[int]:
    """Restore compatible positions and defaults before replaying manual links."""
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
                                          and cast("GeometryNodeGroup", previous).node_tree != cast("GeometryNodeGroup", current).node_tree):
            _reconcile_local_defaults(previous, current, input_intents)

    return surviving


def _reconcile_manual_links(
    original: NodeTree, working: NodeTree, matched: Mapping[int, Node], mode: str,
    input_intents: _InputIntents, *, authored_output: bool,
    obsolete_input_ids: frozenset[str],
) -> tuple[int, dict[int, tuple[NodeSocket, NodeSocket]]]:
    """Replay eligible boundary links without overriding authored delivery."""
    # Current executable wiring and explicitly authored delivery intent suppress replay.
    supplied = {cast("NodeSocket", link.to_socket).as_pointer() for link in working.links} if mode == "ROOT_REPLACEMENT" else set()
    skipped = 0
    restored_multi = {}
    for link in original.links:
        old_src, old_dst = cast("Node", link.from_node), cast("Node", link.to_node)
        if old_src.bl_idname == "NodeGroupInput" and cast("NodeSocket", link.from_socket).identifier in obsolete_input_ids:
            continue
        if authored_output and old_dst.bl_idname == "NodeGroupOutput":
            continue
        src, dst = matched.get(old_src.as_pointer()), matched.get(old_dst.as_pointer())
        if mode == "ROOT_REPLACEMENT":
            if old_src.bl_idname not in _IO_TYPES and old_dst.bl_idname not in _IO_TYPES:
                continue
        elif not any(old.bl_idname == "GeometryNodeGroup" and new is not None
                     and cast("GeometryNodeGroup", old).node_tree != cast("GeometryNodeGroup", new).node_tree
                     for old, new in ((old_src, src), (old_dst, dst))):
            continue
        if src is None or dst is None:
            skipped += 1
            continue
        output = _matching_instance_socket(old_src, cast("NodeSocket", link.from_socket), src, output=True)
        input_ = _matching_instance_socket(old_dst, cast("NodeSocket", link.to_socket), dst, output=False)
        if output is None or input_ is None:
            skipped += 1
            continue
        existing = next((edge for edge in cast("NodeLinks", input_.links) if edge.from_socket == output), None)
        if existing is not None:
            continue
        if (input_intent_key(input_) in input_intents or input_.as_pointer() in supplied
                or (input_.is_linked and not input_.is_multi_input)):
            skipped += 1
            continue
        restored = working.links.new(output, input_)
        restored.is_muted = link.is_muted
        if input_.is_multi_input:
            restored_multi[input_.as_pointer()] = (cast("NodeSocket", link.to_socket), input_)
    return skipped, restored_multi


def _reconcile_multi_input_order(
    restored_multi: Mapping[int, tuple[NodeSocket, NodeSocket]],
    matched: Mapping[int, Node], obsolete_input_ids: frozenset[str],
) -> None:
    """Restore native edge order only when the entire eligible set matches."""
    # Native copies already preserve order. If rebinding required missing
    # multi-input edges to be restored, reorder only an exact eligible set.
    for old_input, new_input in restored_multi.values():
        desired = []
        for edge in sorted(cast("NodeLinks", old_input.links), key=lambda link: link.multi_input_sort_id):
            if cast("Node", edge.from_node).bl_idname == "NodeGroupInput" and cast("NodeSocket", edge.from_socket).identifier in obsolete_input_ids:
                continue
            src = matched.get(cast("Node", edge.from_node).as_pointer())
            if src is None:
                continue
            socket = _matching_instance_socket(cast("Node", edge.from_node), cast("NodeSocket", edge.from_socket), src, output=True)
            candidate = next((link for link in cast("NodeLinks", new_input.links) if link.from_socket == socket), None)
            if candidate is not None:
                desired.append(candidate)
        if len(desired) != len(cast("NodeLinks", new_input.links)):
            continue
        for index, wanted in enumerate(desired):
            ordered = sorted(cast("NodeLinks", new_input.links), key=lambda link: link.multi_input_sort_id)
            if wanted != ordered[index]:
                wanted.swap_multi_input_sort_id(ordered[index])


def _place_reconciled_entries(
    original: NodeTree, working: NodeTree, mode: str, created_entries: Sequence[Node],
    created_entry_ids: set[int], *, authored_output: bool,
) -> None:
    """Place a new authored output and definition entries after link reconciliation."""
    if authored_output and not any(node.bl_idname == "NodeGroupOutput" for node in original.nodes):
        output = next(node for node in working.nodes if node.bl_idname == "NodeGroupOutput")
        output.location = (
            max((_point(node)[0] + max(node.width, node.dimensions.x)
                 for node in working.nodes if node != output
                 and node.as_pointer() not in created_entry_ids), default=0) + 80, 0,
        )

    if created_entries:
        x = 0
        if mode == "ROOT_REPLACEMENT":
            right = max((_point(node)[0] + max(node.width, node.dimensions.x)
                         for node in working.nodes if node.as_pointer() not in created_entry_ids), default=-80)
            x = right + 80
        for node in created_entries:
            node.location = (x, 0)
            x += node.width + 80


def reconcile_working_root(
    original: NodeTree, working: NodeTree, mode: str, input_intents: _InputIntents,
    created_entries: Sequence[Node], *, authored_output: bool = False,
    obsolete_input_ids: frozenset[str] = frozenset(),
) -> int:
    """Reconcile only eligible local state from the intact original before remap."""
    matched = _root_correspondence(original, working, mode)
    created_entry_ids = {node.as_pointer() for node in created_entries}
    surviving = _reconcile_captured_nodes(original, matched, mode, input_intents, created_entry_ids)
    skipped, restored_multi = _reconcile_manual_links(
        original, working, matched, mode, input_intents,
        authored_output=authored_output, obsolete_input_ids=obsolete_input_ids,
    )
    _reconcile_multi_input_order(restored_multi, matched, obsolete_input_ids)
    _place_reconciled_entries(
        original, working, mode, created_entries, created_entry_ids, authored_output=authored_output,
    )
    select_new_nodes(working, [node for node in working.nodes if node.as_pointer() not in surviving])
    return skipped


def _retained_root_manifest(
    target: NodeTree, previous: ResourceManifest | None, resources: GeneratedResourceTransaction,
) -> ResourceManifest:
    """Union exact registrations when existing ordinary nodes remain authoritative."""

    if previous is None:
        if GROUP_MANIFEST_PROP in target:
            raise CompileError("Cannot extend an unreadable root resource manifest")
        return resources.manifest()
    if previous["owner_group_uuid"] != resources.owner_group_uuid:
        raise CompileError("Cannot extend a root resource manifest with a different owner")
    records = {}
    for ref in (*previous["resources"], *(ref.to_dict() for ref in resources.resources)):
        key = tuple(ref[field] for field in ("kind", "name", "owner_group_uuid", "generation_uuid"))
        if key in records and records[key] != ref:
            raise CompileError("Conflicting root resource registrations")
        records[key] = ref
    return build_manifest(previous["owner_group_uuid"], list(records.values()),
                          generation_uuid=previous["generation_uuid"])


def publish_prepared_root(prepared: SemanticGroupCompilation, target: NodeTree, backend: BlenderGroupBackend,
                          session: SourceCallableSession, *, entries: Sequence[PreparedDefinitionEntry],
                          root_owner_uuid: str, mode: str) -> RootUpdateResult:
    """Build root and all child groups in one attempt, then publish native IDs."""

    validate_base_target(target)
    validate_prepared_direct(prepared)
    if mode not in {"ROOT_REPLACEMENT", "GROUPS_ONLY"}:
        raise CompileError("Unsupported prepared root mode")
    transaction = BlenderGroupBuildTransaction()
    created = []
    working = target
    input_intents = {}
    skipped = 0
    manifest = read_group_manifest(target)
    authored_output = has_root_outputs(prepared.body)
    output_plan = None
    input_plan = None
    output_values = ()
    try:
        if mode == "ROOT_REPLACEMENT" or authored_output or prepared.body.root_input_authored:
            resources = GeneratedResourceTransaction(owner_group_uuid=root_owner_uuid)
            working, context, output_plan, output_values, input_plan = build_working_root(
                prepared, target, backend, session, transaction=transaction,
                root_owner_uuid=root_owner_uuid, resource_transaction=resources, mode=mode,
            )
            input_intents = cast(InputIntents, context.input_intents)
            materializer = cast(FunctionMaterializer, context.function_materializer)
            materialization = cast(FunctionMaterializationContext, context.function_materialization_context)
            groups = materialize_definition_entries(entries, materializer, materialization)
            if mode == "ROOT_REPLACEMENT":
                manifest = resources.manifest()
                write_group_manifest(working, manifest)
            elif resources.resources:
                _validate_composition_root_owner_id(target, root_owner_uuid)
                manifest = _retained_root_manifest(target, manifest, resources)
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
            current = {transaction.working_for(cast("NodeTree", cast("GeometryNodeGroup", node).node_tree)).as_pointer()
                       for node in target.nodes if node.bl_idname == "GeometryNodeGroup"
                       and cast("GeometryNodeGroup", node).node_tree is not None}
            rebinding = any(transaction.working_for(cast("NodeTree", cast("GeometryNodeGroup", node).node_tree)) is not cast("GeometryNodeGroup", node).node_tree
                            for node in target.nodes if node.bl_idname == "GeometryNodeGroup"
                            and cast("GeometryNodeGroup", node).node_tree is not None)
            if rebinding or any(group.as_pointer() not in current for group in groups):
                working = transaction.allocate_working(original=target)

        if working is not target:
            for node in working.nodes:
                if node.bl_idname == "GeometryNodeGroup" and cast("GeometryNodeGroup", node).node_tree is not None:
                    child = transaction.working_for(cast("NodeTree", cast("GeometryNodeGroup", node).node_tree))
                    if child is not cast("GeometryNodeGroup", node).node_tree:
                        cast("GeometryNodeGroup", node).node_tree = cast("GeometryNodeTree", child)
            create_definition_entries(working, groups, created_nodes=created)
            if output_plan is not None:
                bind_root_outputs(working, output_plan, output_values)
            elif input_plan is None and _interface_signature(working) != _interface_signature(target):
                raise CompileError("Native working root changed the existing interface")

            skipped = reconcile_working_root(target, working, mode, input_intents, created,
                                             authored_output=output_plan is not None,
                                             obsolete_input_ids=input_plan.removed_ids if input_plan else frozenset())
            if input_plan is not None:
                verify_root_input_schema(working, input_plan, output_authored=output_plan is not None)
            if output_plan is not None:
                verify_root_outputs(working, output_plan, output_values)
            transaction.complete_working(working, new_manifest=manifest)
        transaction.commit()
        return RootUpdateResult(working, skipped, tuple(cast("NodeTree", cast("GeometryNodeGroup", node).node_tree).name for node in created))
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
