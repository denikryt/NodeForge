"""Validate modifier targets and attach physical Mesh Compute transaction participants."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast
import warnings

if TYPE_CHECKING:
    from bpy.types import ID, NodeTree, Object, NodesModifier, Node, NodeSocket
    from ..group_backend import BlenderGroupBuildTransaction
    from ..generated_resources import GeneratedResourceRef, ResourceManifest
    from .runtime import RuntimeModifierBinding

import bpy

from ...core.errors import CompileError
from ..interface import _tree_interface
from .. import generated_resources
from .runtime import prepare_modifier_binding, release_modifier_binding, commit_modifier_binding, prepare_modifier_input_migration

def validate_install_target(owner: Object) -> NodesModifier | None:
    """Return an unused GN modifier only when its graph is Blender's default passthrough.

    Never edit the existing node group. Replacing its modifier reference is
    reversible, and other users of the original group remain unaffected.
    """
    if not owner.modifiers:
        return None
    if len(owner.modifiers) != 1:
        raise CompileError("Mesh Compute requires a Mesh Object without previous modifiers or with one empty Geometry Nodes modifier")
    modifier = owner.modifiers[0]
    if modifier.type != 'NODES':
        raise CompileError("Mesh Compute requires a Mesh Object without previous modifiers or with one empty Geometry Nodes modifier")
    modifier = cast("NodesModifier", modifier)
    group = modifier.node_group
    if group is None:
        return modifier
    nodes = tuple(group.nodes)
    sockets = tuple(_tree_interface(group).items_tree)
    if (group.bl_idname != 'GeometryNodeTree' or group.keys() or
            len(nodes) != 2 or
            {node.bl_idname for node in nodes} != {'NodeGroupInput', 'NodeGroupOutput'} or
            len(sockets) != 2 or
            {(item.item_type, getattr(item, "in_out"), getattr(item, "name"), getattr(item, "socket_type")) for item in sockets} != {
                ('SOCKET', 'INPUT', 'Geometry', 'NodeSocketGeometry'),
                ('SOCKET', 'OUTPUT', 'Geometry', 'NodeSocketGeometry'),
            } or len(group.links) != 1):
        raise CompileError("Mesh Compute requires a Mesh Object without previous modifiers or with one empty Geometry Nodes modifier")
    link = group.links[0]
    if (cast("Node", link.from_node).bl_idname != 'NodeGroupInput' or
            cast("Node", link.to_node).bl_idname != 'NodeGroupOutput' or
            cast("NodeSocket", link.from_socket).name != 'Geometry' or cast("NodeSocket", link.to_socket).name != 'Geometry'):
        raise CompileError("Mesh Compute requires a Mesh Object without previous modifiers or with one empty Geometry Nodes modifier")
    return modifier


def attach_install_candidate(
    group: NodeTree, owner: Object, target_modifier: NodesModifier | None,
    build_tx: BlenderGroupBuildTransaction, *, name: str,
) -> None:
    """Complete the modifier/runtime candidate and register exact rollback."""
    resources = build_tx.resources_for(group)
    stage = getattr(resources, "mesh_compute_stage", None)
    if stage is None or owner.type != "MESH":
        raise CompileError("Mesh Compute target or generated stage changed before finalization")
    # Revalidate after compilation: a user may have edited the target meanwhile.
    current = validate_install_target(owner)
    if (target_modifier is None and current is not None or
            target_modifier is not None and (current is None or
            current.as_pointer() != target_modifier.as_pointer())):
        raise CompileError("Mesh Compute target modifier changed before finalization")
    created = current is None
    modifier = cast("NodesModifier", owner.modifiers.new(name, "NODES") if created else current)
    previous_group = None if created else modifier.node_group
    binding = None

    def restore_modifier() -> None:
        """Undo only the modifier reference installed by this compilation."""
        if any(item.as_pointer() == modifier.as_pointer() for item in owner.modifiers):
            if created:
                owner.modifiers.remove(modifier)
            else:
                modifier.node_group = previous_group

    try:
        modifier.node_group = group
        binding = prepare_modifier_binding(owner, modifier, group, stage)
    except BaseException:
        if binding is not None:
            release_modifier_binding(binding)
        restore_modifier()
        raise

    def revert() -> None:
        """Restore the original modifier on a failed transaction."""
        restore_modifier()
        release_modifier_binding(binding)

    build_tx.register_external_cutover(rollback=revert, commit=lambda: commit_modifier_binding(binding))


def validate_reload_target(owner: Object, modifier: NodesModifier, old_group: NodeTree) -> None:
    """Require the exact first modifier and exclusive ownership of its previous root."""
    if (len(owner.modifiers) != 1 or owner.modifiers[0].as_pointer() != modifier.as_pointer() or
            cast("NodeTree", modifier.node_group).as_pointer() != old_group.as_pointer()):
        raise CompileError("Reload Compute requires the current trusted private first modifier")
    # A user-held root, copied runtime group or foreign GroupNode referencing
    # the old root is not eligible for exclusive replacement/retirement.
    owners = [(obj, m) for obj in bpy.data.objects for m in obj.modifiers
              if m.type == "NODES" and cast("NodesModifier", m).node_group is not None and
              cast("NodeTree", cast("NodesModifier", m).node_group).as_pointer() == old_group.as_pointer()]
    external_nodes = [node for group in bpy.data.node_groups for node in group.nodes
                      if getattr(node, "node_tree", None) is not None and
                      cast("NodeTree", getattr(node, "node_tree")).as_pointer() == old_group.as_pointer()]
    if (len(owners) != 1 or owners[0][0].as_pointer() != owner.as_pointer() or
            owners[0][1].as_pointer() != modifier.as_pointer() or
            external_nodes or old_group.use_fake_user or old_group.users != 1):
        raise CompileError("Reload Compute requires one exclusively owned root group")


def attach_reload_candidate(
    new_group: NodeTree, owner: Object, modifier: NodesModifier, old_group: NodeTree,
    build_tx: BlenderGroupBuildTransaction,
) -> None:
    """Migrate and validate all fallible inputs before runtime commit."""
    if (modifier.node_group is None or cast("NodeTree", modifier.node_group).as_pointer() != old_group.as_pointer() or
            owner.modifiers[0].as_pointer() != modifier.as_pointer()):
        raise CompileError("Mesh Compute modifier was replaced during Reload")
    resources = build_tx.resources_for(new_group)
    stage = getattr(resources, "mesh_compute_stage", None)
    if stage is None:
        raise CompileError("Reload Compute requires one candidate runtime stage")
    journal = prepare_modifier_input_migration(owner, modifier, old_group, new_group)
    candidate = None
    try:
        journal.install()
        candidate = prepare_modifier_binding(owner, modifier, new_group, stage)
    except BaseException:
        if candidate is not None:
            release_modifier_binding(candidate)
        journal.rollback()
        raise

    def revert() -> None:
        """Return to old modifier/FCurve values before deleting candidates."""
        journal.rollback()
        release_modifier_binding(candidate)

    build_tx.register_external_cutover(
        rollback=revert, commit=lambda: commit_modifier_binding(candidate),
    )


def retire_previous_root(
    previous: RuntimeModifierBinding | None, old_group: NodeTree, result: NodeTree,
    old_manifest: ResourceManifest | None, captured_old: tuple[tuple[GeneratedResourceRef, ID], ...],
) -> None:
    """Retire old native resources after commit, retaining failures as warnings."""
    try:
        if previous is not None:
            release_modifier_binding(previous)
        if any(group is old_group for group in bpy.data.node_groups):
            if old_group.users == 0:
                bpy.data.node_groups.remove(old_group)
            else:
                warnings.warn("Mesh Compute retained old root with external users", RuntimeWarning)
        if old_manifest is not None and not any(group is old_group for group in bpy.data.node_groups):
            new_manifest = generated_resources.read_group_manifest(result)
            generated_resources.cleanup_previous_after_commit(
                old_manifest, new_manifest or generated_resources.build_manifest(old_manifest["owner_group_uuid"], []),
                captured_ids=captured_old,
            )
    except Exception as exc:
        warnings.warn(f"Mesh Compute Reload committed; old resources retained: {exc}", RuntimeWarning)

