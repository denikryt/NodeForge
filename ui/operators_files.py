"""File and catalog script operators."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bpy.types import Context, Event
    from .properties import NF_FunctionItem

import bpy
from bpy.types import Operator
from bpy.props import StringProperty
from bpy_extras.io_utils import ImportHelper, ExportHelper

from ..core.errors import CompileError
from ..workflow.source_workflow import capture_catalog_source, open_catalog_script, open_file_script
from ..workflow.compile_workflow import compile_to_target, resolve_compile_target
from .lists import _selected_catalog_item
from .operators_compile import _log_compile_exception, _report_compile_outcome, _report_mesh_compute_evaluation

from ..workflow.compiler import resolve_catalog_script, create_mesh_compute_modifier


class NF_OT_open_catalog_script(Operator):
    """Open the selected ordinary script without compiling it."""

    bl_idname = "nf.open_catalog_script"
    bl_label = "Open Script"
    bl_options = {'REGISTER', 'UNDO'}
    namespace: StringProperty(default="local")

    def execute(self, context: "Context") -> set[str]:
        """Read the exact current catalog selection and reveal its Text."""
        try:
            item = _selected_script_item(context, self.namespace)
            open_catalog_script(context, self.namespace, item.path, item.package_id)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class NF_OT_open_nf_file(Operator, ImportHelper):
    """Open a NodeForge .nf file through its dedicated file filter."""

    bl_idname = "nf.open_nf_file"
    bl_label = "Open NodeForge Script..."
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = ".nf"
    filter_glob: StringProperty(default="*.nf", options={'HIDDEN'})

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Limit the file-browser action to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def execute(self, context: "Context") -> set[str]:
        """Validate and open the selected file without executing it."""
        try:
            open_file_script(context, self.filepath)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return {'FINISHED'}


class NF_OT_save_nf_file(Operator, ExportHelper):
    """Save the active Text as an .nf file using Blender's native text writer."""

    bl_idname = "nf.save_nf_file"
    bl_label = "Save NodeForge Script As..."
    filename_ext = ".nf"
    filter_glob: StringProperty(default="*.nf", options={'HIDDEN'})

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Require an editable Text in the invoking editor."""
        space = getattr(context, 'space_data', None)
        text = getattr(space, 'text', None)
        return getattr(space, 'type', None) == 'TEXT_EDITOR' and text is not None and text.is_editable

    def invoke(self, context: "Context", event: "Event") -> set[str]:
        """Suggest the current path, or the Text name with an .nf extension."""
        text = context.space_data.text
        if not self.filepath:
            self.filepath = text.filepath or text.name
            self.filepath = bpy.path.ensure_ext(self.filepath, self.filename_ext)
        return ExportHelper.invoke(self, context, event)

    def execute(self, context: "Context") -> set[str]:
        """Delegate saving, file binding and dirty-state changes to native Save As."""
        if not self.filepath:
            self.report({'ERROR'}, "Choose an .nf destination")
            return {'CANCELLED'}
        path = bpy.path.ensure_ext(self.filepath, self.filename_ext)
        try:
            result = bpy.ops.text.save_as(filepath=path, check_existing=self.check_existing)
        except RuntimeError as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return result


def _is_catalog_script(item: "NF_FunctionItem | None") -> bool:
    """Check row eligibility without reading files or resolving package environments."""
    return bool(item is not None and item.kind in {"script", "linked_script"}
                and item.path.endswith(".nf"))


def _selected_script_item(context: "Context", namespace: str) -> "NF_FunctionItem":
    """Require an ordinary Local/Examples row before exact disk admission."""
    if namespace not in {"local", "examples"}:
        raise CompileError("Select a Local or Examples .nf script")
    props = getattr(getattr(context, 'scene', None), 'nf_ui', None)
    item = _selected_catalog_item(props, namespace)
    if not _is_catalog_script(item):
        raise CompileError("Select a Local or Examples .nf script")
    return item


class NF_OT_compile_catalog_script(Operator):
    """Compile every statement and eligible definition in an exact selected disk module."""

    bl_idname = "nf.compile_catalog_script"
    bl_label = "Compile"
    bl_description = "Compile the selected .nf file; graph-building statements can replace ordinary nodes (Undo available)"
    bl_options = {'REGISTER', 'UNDO'}
    namespace: StringProperty(default="local")

    def execute(self, context: "Context") -> set[str]:
        """Use the same ordinary compilation service as Compile Script."""
        try:
            item = _selected_script_item(context, self.namespace)
            source = capture_catalog_source(self.namespace, item.path, item.package_id)
            target = resolve_compile_target(context)
            outcome = compile_to_target(source, target)
        except Exception as exc:
            _log_compile_exception(exc)
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        return _report_compile_outcome(self, outcome)


class NF_OT_install_catalog_mesh_compute(Operator):
    """Explicitly install the selected disk script through Mesh Compute's runtime contract."""

    bl_idname = "nf.install_catalog_mesh_compute"
    bl_label = "Install Mesh Compute"
    bl_description = "Install a trusted selected .nf Mesh Compute entry as a private modifier"
    bl_options = {'REGISTER', 'UNDO'}
    namespace: StringProperty(default="local")

    def execute(self, context: "Context") -> set[str]:
        """Resolve only the selected script, then use the existing runtime installation."""
        try:
            item = _selected_script_item(context, self.namespace)
            record, source, environment = resolve_catalog_script(self.namespace, item.path, item.package_id)
            owner = getattr(context, 'active_object', None)
            if (owner is None or owner.type != 'MESH'
                    or not owner.select_get() or owner.mode != 'OBJECT' or not owner.is_editable or owner.library):
                raise CompileError('Select an editable Mesh Object in Object Mode')
            group = create_mesh_compute_modifier(source, owner, name=record.name,
                                                 resolved_environment=environment)
        except Exception as exc:
            _log_compile_exception(exc)
            self.report({'ERROR'}, str(exc))
            return {'FINISHED'} if getattr(exc, 'may_have_mutated', False) else {'CANCELLED'}
        _report_mesh_compute_evaluation(self, context, group)
        return {'FINISHED'}
