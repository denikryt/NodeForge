"""Node Editor and Text Editor panels and shared drawing helpers."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bpy.types import Context, UILayout
    from .properties import NF_FunctionItem

from pathlib import Path

from bpy.types import Panel

from ..blender.storage import _extract_group_source
from ..workflow.source_workflow import current_text_or_none
from .context import _selected_group_node
from . import lists
from .lists import NF_UL_function_library, NF_UL_packages, _selected_catalog_item, _selected_package_item
from .operators_compile import (
    NF_OT_compile_expression, NF_OT_load_selected_group_source,
    NF_OT_install_mesh_compute_modifier, NF_OT_reload_mesh_compute_modifier,
    NF_OT_detach_selected_source_owner, NF_OT_reload_selected_library_group,
)
from .operators_files import (
    NF_OT_compile_catalog_script, NF_OT_install_catalog_mesh_compute,
    NF_OT_open_catalog_script, _is_catalog_script,
)
from .operators_packages import (
    NF_OT_refresh_function_library, NF_OT_refresh_packages,
    NF_OT_import_package, NF_OT_uninstall_package,
)
from .operators_local import (
    NF_OT_delete_local_file, NF_OT_delete_local_folder,
    NF_OT_remove_local_source, NF_OT_create_local_folder,
    NF_OT_import_local, NF_OT_local_browser_back, NF_OT_save_to_local,
)

from ..blender.mesh_compute.runtime import get_modifier_binding, saved_runtime_status


def _draw_local_selected_action(layout: "UILayout", item: "NF_FunctionItem | None") -> None:
    """Draw the ownership-specific destructive action for one selected Local row."""
    if item is None:
        return
    kind = getattr(item, "kind", "")
    managed = bool(getattr(item, "managed", False))
    path = getattr(item, "path", "")
    if kind == "script" and managed:
        op = layout.operator(NF_OT_delete_local_file.bl_idname, text="Delete File", icon='TRASH')
        op.path = path
    elif kind == "folder" and managed:
        op = layout.operator(NF_OT_delete_local_folder.bl_idname, text="Delete Folder", icon='TRASH')
        op.path = path
    elif kind in {"linked_folder", "missing_linked_folder"}:
        op = layout.operator(NF_OT_remove_local_source.bl_idname, text="Remove from Local", icon='X')
        op.path = path
        op.kind = "folder"
    elif kind in {"linked_script", "missing_linked_script"}:
        op = layout.operator(NF_OT_remove_local_source.bl_idname, text="Remove from Local", icon='X')
        op.path = path
        op.kind = "file"


def _draw_library_catalog_panel(
    layout: "UILayout", context: "Context", namespace: str, collection_name: str, index_name: str, rows: int,
) -> None:
    """Draw one collapsible library catalog panel body."""
    props = context.scene.nf_ui
    row = layout.row(align=True)
    op = row.operator(NF_OT_refresh_function_library.bl_idname, text="Refresh", icon='FILE_REFRESH')
    op.namespace = namespace
    items = getattr(props, collection_name)
    if not items:
        layout.label(text="Click Refresh to scan this catalog", icon='INFO')
    layout.template_list(
        NF_UL_function_library.__name__,
        namespace,
        props,
        collection_name,
        props,
        index_name,
        rows=rows,
    )
    item = _selected_catalog_item(props, namespace)
    selected_script = _is_catalog_script(item)
    row = layout.row(align=True)
    row.enabled = selected_script
    op = row.operator(NF_OT_compile_catalog_script.bl_idname, text="Compile", icon='NODETREE')
    op.namespace = namespace
    open_row = layout.row()
    open_row.enabled = selected_script
    op = open_row.operator(NF_OT_open_catalog_script.bl_idname, text="Open Script", icon='FILE_FOLDER')
    op.namespace = namespace
    runtime_row = layout.row()
    owner = getattr(context, 'active_object', None)
    runtime_row.enabled = selected_script and getattr(owner, 'type', None) == 'MESH'
    op = runtime_row.operator(NF_OT_install_catalog_mesh_compute.bl_idname,
                              text="Install Mesh Compute", icon='NODETREE')
    op.namespace = namespace
    if namespace == "local":
        _draw_local_selected_action(layout, item)


def _draw_compile_panel(layout: "UILayout", context: "Context") -> None:
    """Draw ordinary compilation and Mesh Compute installation actions."""
    text = current_text_or_none(context)
    row = layout.row(align=True)
    row.enabled = text is not None
    op = row.operator(NF_OT_compile_expression.bl_idname, text="Compile Script")
    op.expression = ""
    owner = getattr(context, "active_object", None)
    if owner is not None and getattr(owner, "type", None) == "MESH":
        row = layout.row()
        row.enabled = text is not None
        row.operator(NF_OT_install_mesh_compute_modifier.bl_idname,
                     text="Install Mesh Compute", icon='NODETREE')


def _draw_mesh_compute_status(layout: "UILayout", context: "Context") -> None:
    """Draw status and Reload only for an installed Mesh Compute binding."""
    owner = getattr(context, "active_object", None)
    if owner is not None and getattr(owner, "type", None) == "MESH" and owner.modifiers:
        try:
            stage = get_modifier_binding(owner)
        except ValueError:
            stage = None
        if stage is None:
            saved = saved_runtime_status(owner)
            if saved:
                layout = layout.box()
                layout.label(text=f"Mesh Compute: {saved}", icon='ERROR')
                layout.label(text='Python callback requires trusted Reload', icon='INFO')
                layout.operator(NF_OT_reload_mesh_compute_modifier.bl_idname,
                                text='Reload Compute', icon='FILE_REFRESH')
        if stage is not None:
            layout = layout.box()
            layout.label(text=f"Mesh Compute: {stage.status}", icon='CHECKMARK' if stage.status == 'READY' else 'ERROR')
            layout.operator(NF_OT_reload_mesh_compute_modifier.bl_idname,
                            text="Reload Compute", icon='FILE_REFRESH')
            if stage.last_error:
                layout.label(text=stage.last_error[:100], icon='ERROR')


def _draw_selected_group_tools(layout: "UILayout", context: "Context") -> None:
    """Keep source ownership, Reload and recovery actions exclusive to Geometry Nodes."""
    selected_group = _selected_group_node(context)
    row = layout.row()
    row.enabled = selected_group is not None
    row.operator(NF_OT_reload_selected_library_group.bl_idname, text="Reload Function from Source", icon='FILE_REFRESH')
    embedded_source = _extract_group_source(selected_group.node_tree) if selected_group is not None else ""
    row = layout.row()
    row.enabled = bool(embedded_source)
    row.operator(NF_OT_load_selected_group_source.bl_idname, text="Load Script From Selected NodeGroup")
    row = layout.row()
    row.enabled = selected_group is not None
    row.operator(NF_OT_detach_selected_source_owner.bl_idname, text="Detach Source Ownership")
    if selected_group is None:
        layout.label(text="Select a Group node to update/load", icon='INFO')
    elif not embedded_source:
        layout.label(text="Selected Group has no embedded NodeForge source", icon='INFO')


class NF_PT_panel(Panel):
    """Class `NF_PT_panel` used by the NodeForge addon."""
    bl_label = "NodeForge"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"

    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Function `poll` used by the NodeForge addon."""
        space = getattr(context, "space_data", None)
        return bool(space and getattr(space, "type", None) == 'NODE_EDITOR'
                    and getattr(space, 'tree_type', None) == 'GeometryNodeTree')

    def draw(self, context: "Context") -> None:
        """Draw both shared compilation and GN-specific selected-group controls."""
        _draw_compile_panel(self.layout, context)
        _draw_mesh_compute_status(self.layout, context)
        _draw_selected_group_tools(self.layout, context)


def _draw_library_header(layout: "UILayout", context: "Context") -> None:
    """Describe the shared script catalog workflow."""
    layout.label(text="Browse, open, and compile scripts.", icon='ASSET_MANAGER')


def _draw_local_panel(layout: "UILayout", context: "Context") -> None:
    """Draw Local navigation and its ownership-aware actions."""
    props = context.scene.nf_ui
    nav = layout.row(align=True)
    back = nav.operator(NF_OT_local_browser_back.bl_idname, text="", icon='BACK')
    nav.enabled = bool(props.local_browser_path)
    current = Path(props.local_browser_path).name if props.local_browser_path else "Local"
    nav.label(text=current, icon='FILE_FOLDER')
    row = layout.row(align=True)
    row.operator(NF_OT_create_local_folder.bl_idname, text="New Folder", icon='NEWFOLDER')
    row.operator(NF_OT_save_to_local.bl_idname, text="Save", icon='FILE_TICK')
    row.operator(NF_OT_import_local.bl_idname, text="Add Folder...", icon='NEWFOLDER')
    _draw_library_catalog_panel(layout, context, "local", "local_items", "local_index", rows=7)


def _draw_examples_panel(layout: "UILayout", context: "Context") -> None:
    """Draw installed and bundled examples."""
    _draw_library_catalog_panel(layout, context, "examples", "example_items", "example_index", rows=3)


def _draw_packages_panel(layout: "UILayout", context: "Context") -> None:
    """Draw package inventory and canonical management actions."""
    props = getattr(context.scene, "nf_ui", None)
    if props is None:
        layout.label(text="NodeForge properties unavailable", icon='ERROR')
        return
    row = layout.row(align=True)
    row.operator(NF_OT_refresh_packages.bl_idname, text="Refresh", icon='FILE_REFRESH')
    row.operator(NF_OT_import_package.bl_idname, text="Import", icon='IMPORT')
    layout.template_list(NF_UL_packages.__name__, "", props, "package_items", props, "package_index", rows=3)
    if lists._PACKAGE_BOOTSTRAP_ERRORS:
        layout.label(text="Package initialization failed; see console", icon='ERROR')
    selected = _selected_package_item(props)
    if selected is not None and selected.invalid_reason:
        layout.label(text=selected.invalid_reason, icon='ERROR')
    if selected is not None and selected.compatibility_warning:
        layout.label(text=selected.compatibility_warning, icon='INFO')
    row = layout.row(align=True)
    op = row.operator(NF_OT_uninstall_package.bl_idname, text="Uninstall", icon='TRASH')
    op.package_id = selected.package_id if selected is not None else ""


class NF_PT_library(Panel):
    """Top-level collapsible panel for NodeForge catalog libraries."""
    bl_label = "Library"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 10

    @classmethod
    def poll(cls, context: "Context") -> bool:
        return NF_PT_panel.poll(context)

    def draw(self, context: "Context") -> None:
        _draw_library_header(self.layout, context)


class NF_PT_library_local(Panel):
    """Collapsible Local catalog panel."""
    bl_label = "Local"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_parent_id = "NF_PT_library"
    bl_order = 0
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        return NF_PT_panel.poll(context)

    def draw(self, context: "Context") -> None:
        """Draw the shared Local browser."""
        _draw_local_panel(self.layout, context)


class NF_PT_library_examples(Panel):
    """Collapsible Examples catalog panel."""
    bl_label = "Examples"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_parent_id = "NF_PT_library"
    bl_order = 1
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        return NF_PT_panel.poll(context)

    def draw(self, context: "Context") -> None:
        _draw_examples_panel(self.layout, context)


class NF_PT_library_packages(Panel):
    """Collapsible installed packages panel."""

    bl_label = "Packages"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_parent_id = "NF_PT_library"
    bl_order = 2
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        return NF_PT_panel.poll(context)

    def draw(self, context: "Context") -> None:
        """Draw the shared package manager."""
        _draw_packages_panel(self.layout, context)


class NF_PT_text_compile(Panel):
    """Expose NodeForge in the Text Editor sidebar."""

    bl_label = "NodeForge"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 0


    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context: "Context") -> None:
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_compile_panel(self.layout, context)
        _draw_mesh_compute_status(self.layout, context)


class NF_PT_text_library(Panel):
    """Expose Library in the Text Editor sidebar."""

    bl_label = "Library"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 10


    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context: "Context") -> None:
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_library_header(self.layout, context)


class NF_PT_text_library_local(Panel):
    """Expose Local in the Text Editor sidebar."""

    bl_label = "Local"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 0
    bl_parent_id = "NF_PT_text_library"
    bl_options = {'DEFAULT_CLOSED'}


    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context: "Context") -> None:
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_local_panel(self.layout, context)


class NF_PT_text_library_examples(Panel):
    """Expose Examples in the Text Editor sidebar."""

    bl_label = "Examples"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 1
    bl_parent_id = "NF_PT_text_library"
    bl_options = {'DEFAULT_CLOSED'}


    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context: "Context") -> None:
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_examples_panel(self.layout, context)


class NF_PT_text_library_packages(Panel):
    """Expose Packages in the Text Editor sidebar."""

    bl_label = "Packages"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 2
    bl_parent_id = "NF_PT_text_library"
    bl_options = {'DEFAULT_CLOSED'}


    @classmethod
    def poll(cls, context: "Context") -> bool:
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context: "Context") -> None:
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_packages_panel(self.layout, context)
