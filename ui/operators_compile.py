"""Compilation, selected-group, and Mesh Compute operators."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bpy.types import Context, Event, NodeTree
    from ..workflow.compile_workflow import CompileOutcome

import logging

import bpy

from bpy.types import Operator
from bpy.props import StringProperty

from ..workflow.compiler import (
    update_mesh_compute_modifier, update_library_catalog_group, create_mesh_compute_modifier,
)
from ..core.errors import CompileError, InternalCompilerError
from ..blender.storage import _extract_group_source
from ..workflow.source_workflow import (
    current_text_or_none, read_editor_source, capture_editor_source, SourceInput,
    open_internal_script,
)
from ..workflow.compile_workflow import compile_to_target, resolve_compile_target
from .context import _selected_group_node

from ..blender.editor_history import capture_compile_history, remember_failed_compile, remember_compiled_root
from ..blender.mesh_compute.runtime import (
    evaluate_modifier_binding, get_modifier_binding, saved_runtime_status,
)
from ..blender.group_authority import detach_selected_source_owner


_logger = logging.getLogger(__name__)


def _log_compile_exception(exc: Exception) -> None:
    """Log unexpected compiler failures, including exceptions retained by an outcome."""
    if isinstance(exc, InternalCompilerError) or not isinstance(exc, CompileError):
        _logger.error("Compilation failed: %s", exc, exc_info=(type(exc), exc, exc.__traceback__))


class NF_OT_reload_addon(Operator):
    """Reload Blender scripts for NodeForge development."""
    bl_idname = "nf.reload_addon"
    bl_label = "Reload NodeForge"
    bl_description = "Reload Blender scripts/addons from disk. Use this with a symlinked NodeForge folder."
    bl_options = {'REGISTER'}

    def execute(self, context: "Context") -> set[str]:
        """Use Blender's built-in script reload instead of manually unloading this addon."""
        try:
            bpy.ops.script.reload()
        except Exception as exc:
            self.report({'ERROR'}, f"Reload failed: {exc}")
            return {'CANCELLED'}
        self.report({'INFO'}, "Reloaded Blender scripts")
        return {'FINISHED'}


class NF_OT_compile_expression(Operator):
    """Compile the current Text into its exact editor or active modifier target."""
    bl_idname = "nf.compile_expression"
    bl_label = "Compile Script"
    bl_description = "Compile the current script; graph-building statements can replace ordinary nodes in the target (Undo available)"
    bl_options = {'REGISTER', 'UNDO'}

    expression: StringProperty(default="")

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Provide a precise target diagnostic during execute."""
        space = getattr(context, 'space_data', None)
        return (getattr(space, 'type', None) == 'TEXT_EDITOR'
                or (getattr(space, 'type', None) == 'NODE_EDITOR'
                    and getattr(space, 'tree_type', None) == 'GeometryNodeTree'))

    def execute(self, context: "Context") -> set[str]:
        """Compile through the one prepare/provision/publish service."""
        try:
            target = resolve_compile_target(context)
            if self.expression:
                if getattr(context.space_data, 'type', None) != 'NODE_EDITOR':
                    raise CompileError('Explicit expression compilation requires a Geometry Nodes editor')
                source = SourceInput(self.expression)
            else:
                source = capture_editor_source(context)
            history_rows = capture_compile_history(target.tree)
            outcome = compile_to_target(source, target)
            if outcome.error is not None and outcome.may_have_mutated:
                remember_failed_compile(history_rows)
        except Exception as exc:
            _log_compile_exception(exc)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return _report_compile_outcome(self, outcome)


def _report_compile_outcome(operator: "Operator", outcome: "CompileOutcome") -> set[str]:
    """Report the actual live Core result and retain Undo for durable failure state."""
    if outcome.error is not None:
        if outcome.exception is not None:
            _log_compile_exception(outcome.exception)
        operator.report({'ERROR'}, outcome.error)
        return {'FINISHED'} if outcome.may_have_mutated else {'CANCELLED'}
    result = outcome.result
    target = result.published_tree
    remember_compiled_root(target)
    if result.skipped_boundary_links:
        operator.report({'WARNING'},
                    f'Compiled {target.name}; skipped {result.skipped_boundary_links} incompatible or ambiguous boundary link(s)')
    elif result.placed_function_groups:
        names = ', '.join(result.placed_function_groups)
        operator.report({'INFO'}, f'Placed in {target.name}: {names}')
    elif result.outcome == 'GROUPS_ONLY':
        operator.report({'INFO'}, f'Updated function groups in: {target.name}')
    else:
        operator.report({'INFO'}, f'Compiled root graph in: {target.name}')
    return {'FINISHED'}


def _report_mesh_compute_evaluation(operator: "Operator", context: "Context", group: "NodeTree") -> None:
    """Evaluate a committed runtime modifier and report nonfatal callback failure."""

    try:
        evaluate_modifier_binding(context.active_object)
    except Exception as exc:
        operator.report({'WARNING'}, f"Compiled {group.name}; runtime error: {exc}")
    else:
        operator.report({'INFO'}, f"Mesh Compute modifier ready: {group.name}")


class NF_OT_install_mesh_compute_modifier(Operator):
    """Explicitly install a typed .nf Mesh Compute function as a private modifier."""

    bl_idname = "nf.install_mesh_compute_modifier"
    bl_label = "Install Mesh Compute"
    bl_description = "Compile the Text block's typed Mesh Compute entry into a private modifier"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        owner = getattr(context, "active_object", None)
        return bool(owner is not None and owner.type == "MESH"
                    and current_text_or_none(context) is not None)

    def execute(self, context: "Context") -> set[str]:

        try:
            group = create_mesh_compute_modifier(
                read_editor_source(context)[1], context.active_object,
            )
        except Exception as exc:
            _log_compile_exception(exc)
            self.report({'ERROR'}, str(exc))
            return {'FINISHED'} if getattr(exc, 'may_have_mutated', False) else {'CANCELLED'}
        _report_mesh_compute_evaluation(self, context, group)
        return {'FINISHED'}


class NF_OT_reload_mesh_compute_modifier(Operator):
    """Recompile the current runtime root with atomic socket/FCurve cutover."""

    bl_idname = "nf.reload_mesh_compute_modifier"
    bl_label = "Reload Compute"
    bl_description = "Reload Local Mesh Compute code while preserving modifier inputs and animation"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Offer Reload only when the exact active Object has a runtime binding."""

        owner = getattr(context, "active_object", None)
        if owner is None or owner.type != 'MESH' or current_text_or_none(context) is None:
            return False
        if saved_runtime_status(owner) == 'MISSING_RUNTIME':
            return True
        try:
            return get_modifier_binding(owner) is not None
        except (ValueError, ReferenceError):
            return False

    def execute(self, context: "Context") -> set[str]:
        """Attempt one committed runtime generation without accepting partial Reload."""

        owner = context.active_object
        try:
            group = update_mesh_compute_modifier(read_editor_source(context)[1], owner)
        except Exception as exc:
            _log_compile_exception(exc)
            self.report({'ERROR'}, str(exc))
            return {'FINISHED'} if getattr(exc, 'may_have_mutated', False) else {'CANCELLED'}
        try:
            evaluate_modifier_binding(owner)
        except Exception as exc:
            self.report({'WARNING'}, f"Reloaded {group.name}; runtime error: {exc}")
            return {'FINISHED'}
        self.report({'INFO'}, f"Reloaded Mesh Compute: {group.name}")
        return {'FINISHED'}


class NF_OT_detach_selected_source_owner(Operator):
    """Explicitly remove authoritative source stamps from a selected user copy."""
    bl_idname = "nf.detach_selected_source_owner"
    bl_label = "Detach Source Ownership"
    bl_description = "Detach the selected single-user copy from canonical NodeForge source updates"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Only a selected Group Node can nominate the exact copy to detach."""
        return _selected_group_node(context) is not None

    def execute(self, context: "Context") -> set[str]:
        """Fail closed if the selected datablock is not an eligible user copy."""

        node = _selected_group_node(context)
        if node is None:
            self.report({'ERROR'}, "Select one Geometry Node Group copy")
            return {'CANCELLED'}
        try:
            detach_selected_source_owner(node.node_tree)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Detached source ownership: {node.node_tree.name}")
        return {'FINISHED'}


class NF_OT_reload_selected_library_group(Operator):
    """Reload a selected source-backed Function Node Group in place."""
    bl_idname = "nf.reload_selected_library_group"
    bl_label = "Reload from Source"
    bl_description = "Rebuild the selected NodeForge function from its current source for all users"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Enable for a selected group that carries NodeForge library provenance.

        Keep catalog/source resolution out of this UI hot path. Blender may call
        operator polls repeatedly while redrawing the N-panel, so filesystem and
        package validation belongs in :meth:`execute` after the user clicks Reload.
        """
        node = _selected_group_node(context)
        if node is None:
            return False
        group = node.node_tree
        try:
            if str(group.get('nodeforge_module_definition') or ''):
                return True
            namespace = str(group.get("nodeforge_library_namespace") or "")
            name = str(group.get("nodeforge_library_name") or "")
        except Exception:
            return False
        return bool(namespace and name)

    def execute(self, context: "Context") -> set[str]:
        """Reload the selected logical group using its returned authoritative tree."""
        node = _selected_group_node(context)
        if node is None:
            self.report({'ERROR'}, "Select exactly one reloadable NodeForge library group")
            return {'CANCELLED'}
        try:
            result = update_library_catalog_group(node.node_tree)
        except Exception as exc:
            _log_compile_exception(exc)
            self.report({'ERROR'}, str(exc))
            return {'FINISHED'} if getattr(exc, "may_have_mutated", False) else {'CANCELLED'}
        self.report({'INFO'}, f"Reloaded node group: {result.name}")
        return {'FINISHED'}


class NF_OT_load_selected_group_source(Operator):
    """Class `NF_OT_load_selected_group_source` used by the NodeForge addon."""
    bl_idname = "nf.load_selected_group_source"
    bl_label = "Load Script From Selected NodeGroup"
    bl_description = "Open the embedded NodeForge source from the selected Geometry Node Group as a new Text"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Function `poll` used by the NodeForge addon."""
        node = _selected_group_node(context)
        return node is not None and bool(_extract_group_source(node.node_tree))

    def execute(self, context: "Context") -> set[str]:
        """Function `execute` used by the NodeForge addon."""
        node = _selected_group_node(context)
        if node is None:
            self.report({'ERROR'}, "Select exactly one Geometry Node Group node")
            return {'CANCELLED'}
        source = _extract_group_source(node.node_tree)
        if not source:
            self.report({'ERROR'}, "Selected node group has no embedded NodeForge source")
            return {'CANCELLED'}
        name = node.node_tree.name
        try:
            open_internal_script(context, name + ".nf", source)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Loaded script from: {name}")
        return {'FINISHED'}
