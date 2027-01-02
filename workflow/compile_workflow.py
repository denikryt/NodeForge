"""Resolve an ordinary compile target, prepare once, then provision and publish."""
from __future__ import annotations

from typing import TYPE_CHECKING, Callable, cast

if TYPE_CHECKING:
    from bpy.types import Context, NodeTree, Object, NodesModifier, GeometryNodeTree, NodeGroupOutput, Text
    from .source_workflow import SourceInput

from ..blender.interface import _new_interface_socket
from ..blender.socket_types import node_inputs, node_outputs

from dataclasses import dataclass

import bpy

from . import compiler
from ..core.compiler_identities import TEXT_MODULE_CONTEXT_PROP
from ..core.errors import CompileError
from .root_update import RootUpdateError
from ..blender.group_authority import validate_base_target


_MODIFIER_OBJECT_TYPES = frozenset({
    'MESH', 'POINTCLOUD', 'VOLUME', 'CURVE', 'FONT', 'CURVES', 'GREASEPENCIL', 'EMPTY',
})


@dataclass(frozen=True)
class TargetPlan:
    """Exact invocation-local base or modifier target, including required provisioning."""

    tree: NodeTree | None = None
    owner: Object | None = None
    modifier: NodesModifier | None = None


@dataclass(frozen=True)
class CompileOutcome:
    """Publication result or diagnostic, with durable-change status for operator Undo."""

    result: compiler.RootCompileResult | None = None
    error: str | None = None
    may_have_mutated: bool = False
    exception: Exception | None = None


def resolve_compile_target(context: Context) -> TargetPlan:
    """Resolve the exact editor base or selected object's active GN modifier, read-only."""
    space = getattr(context, 'space_data', None)
    if getattr(space, 'type', None) == 'NODE_EDITOR':
        if getattr(space, 'tree_type', None) != 'GeometryNodeTree':
            raise CompileError('Open a base Geometry Nodes tree in the Node Editor')
        target = validate_base_target(getattr(space, 'node_tree', None))
        edited = getattr(space, 'edit_tree', None)
        if edited is not None and edited != target:
            raise CompileError('Return to the base Geometry Nodes tree before running Compile')
        return TargetPlan(tree=target)
    if getattr(space, 'type', None) != 'TEXT_EDITOR':
        raise CompileError('Compile from a Text Editor or Geometry Nodes Editor')
    view_layer = getattr(context, 'view_layer', None)
    obj = None if view_layer is None else view_layer.objects.active
    if obj is None or not obj.select_get(view_layer=view_layer):
        raise CompileError('Select an active object to compile Geometry Nodes')
    if obj.mode != 'OBJECT':
        raise CompileError('Switch the active object to Object Mode')
    if obj.library or obj.is_library_indirect or not obj.is_editable:
        raise CompileError('The active object is linked or read-only')
    if obj.type not in _MODIFIER_OBJECT_TYPES:
        raise CompileError(f'{obj.type} objects do not support Geometry Nodes modifiers')
    modifier = obj.modifiers.active
    if modifier is not None and modifier.type == 'NODES':
        tree = modifier.node_group
        if tree is not None:
            validate_base_target(tree)
        return TargetPlan(tree=tree, owner=obj, modifier=modifier)
    if any(item.type == 'NODES' for item in obj.modifiers):
        raise CompileError('Activate a Geometry Nodes modifier before compiling')
    return TargetPlan(owner=obj)


def _populate_scaffold(tree: NodeTree) -> None:
    """Create Blender's conventional pass-through modifier scaffold."""
    cast("GeometryNodeTree", tree).is_modifier = True
    _new_interface_socket(tree, name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    _new_interface_socket(tree, name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    inp = tree.nodes.new('NodeGroupInput')
    out = cast('NodeGroupOutput', tree.nodes.new('NodeGroupOutput'))
    out.is_active_output = True
    inp.location = (-340, 0)
    out.location = (200, 0)
    tree.links.new(node_outputs(inp)[0], node_inputs(out)[0])


class _ProvisionError(CompileError):
    """An incomplete target allocation, including whether cleanup succeeded."""

    def __init__(self, message: str, *, may_have_mutated: bool) -> None:
        """Carry the cleanup result without relying on exception text."""
        super().__init__(message)
        self.may_have_mutated = may_have_mutated


def provision_target(plan: TargetPlan) -> NodeTree:
    """Create and attach a pass-through tree, cleaning only incomplete allocations."""
    if plan.tree is not None:
        return plan.tree
    # A tree-less plan comes from the resolved object/modifier target branch.
    obj = cast("Object", plan.owner)
    modifier = plan.modifier
    previous_active = obj.modifiers.active
    tree = None
    created_modifier = None
    try:
        tree = bpy.data.node_groups.new('NodeForge', 'GeometryNodeTree')
        _populate_scaffold(tree)
        if modifier is None:
            created_modifier = cast('NodesModifier', obj.modifiers.new('NodeForge', 'NODES'))
            modifier = created_modifier
        modifier.node_group = tree
        if created_modifier is not None:
            obj.modifiers.active = created_modifier
        return tree
    except Exception as exc:
        cleanup_errors = []
        def cleanup(action: Callable[[], None]) -> None:
            """Attempt every bounded cleanup even after another cleanup fails."""
            try:
                action()
            except Exception as error:
                cleanup_errors.append(str(error))
        if created_modifier is not None:
            cleanup(lambda: obj.modifiers.remove(created_modifier))
        elif modifier is not None:
            cleanup(lambda: setattr(modifier, 'node_group', None))
        if tree is not None:
            def remove_tree() -> None:
                """Remove the attempt-owned tree only after its binding is removed."""
                if tree.users:
                    raise CompileError('Incomplete target tree is still in use')
                bpy.data.node_groups.remove(tree)
            cleanup(remove_tree)
        cleanup(lambda: setattr(obj.modifiers, 'active', previous_active))
        message = f'Could not create Geometry Nodes target: {exc}'
        if cleanup_errors:
            message += '; target cleanup: ' + '; '.join(cleanup_errors)
        raise _ProvisionError(message, may_have_mutated=bool(cleanup_errors)) from exc


def compile_to_target(source_input: SourceInput, target_plan: TargetPlan) -> CompileOutcome:
    """Prepare before mutation and consume the same attempt exactly once."""
    try:
        attempt = compiler.prepare_direct_source(
            source_input.source, target_plan.tree,
            module_context=source_input.module_context, source_module_id=source_input.source_module_id,
            resolved_environment=source_input.resolved_environment)
    except Exception as exc:
        return CompileOutcome(error=str(exc), exception=exc)

    try:
        target = provision_target(target_plan)
    except _ProvisionError as exc:
        return CompileOutcome(error=str(exc), may_have_mutated=exc.may_have_mutated, exception=exc)

    created = target_plan.tree is None
    # Only Text-backed inputs can request tentative identity publication.
    text = cast("Text", source_input.text)
    identity_written = False
    previous_identity = None
    had_identity = False
    try:
        if source_input.tentative_identity:
            # Mark before assignment, since a failing RNA setter may have written.
            had_identity = TEXT_MODULE_CONTEXT_PROP in text
            previous_identity = text.get(TEXT_MODULE_CONTEXT_PROP)
            identity_written = True
            text[TEXT_MODULE_CONTEXT_PROP] = source_input.module_context
        result = compiler.publish_prepared_source(attempt, target)
    except Exception as exc:
        dirty = isinstance(exc, RootUpdateError) and exc.may_have_mutated
        message = str(exc)
        if identity_written and not dirty:
            try:
                if had_identity:
                    text[TEXT_MODULE_CONTEXT_PROP] = previous_identity
                elif TEXT_MODULE_CONTEXT_PROP in text:
                    del text[TEXT_MODULE_CONTEXT_PROP]
            except Exception as cleanup_error:
                dirty = True
                message += f'; Text identity cleanup: {cleanup_error}'
        return CompileOutcome(error=message, may_have_mutated=dirty or created, exception=exc)

    return CompileOutcome(result=result, may_have_mutated=True)
