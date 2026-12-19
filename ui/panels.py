"""Node Editor and Text Editor panels and shared drawing helpers."""

from pathlib import Path

from bpy.types import Panel

from ..blender.storage import _extract_group_source
from ..blender.source_workflow import current_text_or_none
from .context import _selected_group_node
from . import lists
from .lists import NODEFORGE_UL_function_library, NODEFORGE_UL_packages, _selected_catalog_item, _selected_package_item
from .operators_compile import (
    GNSCRIPT_MVP_OT_compile_expression, GNSCRIPT_MVP_OT_load_selected_group_source,
    NODEFORGE_OT_install_mesh_compute_modifier, NODEFORGE_OT_reload_mesh_compute_modifier,
    NODEFORGE_OT_detach_selected_source_owner, NODEFORGE_OT_reload_selected_library_group,
)
from .operators_files import (
    NODEFORGE_OT_compile_catalog_script, NODEFORGE_OT_install_catalog_mesh_compute,
    NODEFORGE_OT_open_catalog_script, _is_catalog_script,
)
from .operators_packages import (
    NODEFORGE_OT_refresh_function_library, NODEFORGE_OT_refresh_packages,
    NODEFORGE_OT_import_package, NODEFORGE_OT_uninstall_package,
)
from .operators_local import (
    NODEFORGE_OT_delete_local_file, NODEFORGE_OT_delete_local_folder,
    NODEFORGE_OT_remove_local_source, NODEFORGE_OT_create_local_folder,
    NODEFORGE_OT_import_local, NODEFORGE_OT_local_browser_back, NODEFORGE_OT_save_to_local,
)


def _draw_local_selected_action(layout, item) -> None:
    """Draw the ownership-specific destructive action for one selected Local row."""
    if item is None:
        return
    kind = getattr(item, "kind", "")
    managed = bool(getattr(item, "managed", False))
    path = getattr(item, "path", "")
    if kind == "script" and managed:
        op = layout.operator(NODEFORGE_OT_delete_local_file.bl_idname, text="Delete File", icon='TRASH')
        op.path = path
    elif kind == "folder" and managed:
        op = layout.operator(NODEFORGE_OT_delete_local_folder.bl_idname, text="Delete Folder", icon='TRASH')
        op.path = path
    elif kind in {"linked_folder", "missing_linked_folder"}:
        op = layout.operator(NODEFORGE_OT_remove_local_source.bl_idname, text="Remove from Local", icon='X')
        op.path = path
        op.kind = "folder"
    elif kind in {"linked_script", "missing_linked_script"}:
        op = layout.operator(NODEFORGE_OT_remove_local_source.bl_idname, text="Remove from Local", icon='X')
        op.path = path
        op.kind = "file"


def _draw_library_catalog_panel(layout, context, namespace: str, collection_name: str, index_name: str, rows: int):
    """Draw one collapsible library catalog panel body."""
    props = context.scene.gn_script_mvp
    row = layout.row(align=True)
    op = row.operator(NODEFORGE_OT_refresh_function_library.bl_idname, text="Refresh", icon='FILE_REFRESH')
    op.namespace = namespace
    items = getattr(props, collection_name)
    if not items:
        layout.label(text="Click Refresh to scan this catalog", icon='INFO')
    layout.template_list(
        NODEFORGE_UL_function_library.__name__,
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
    op = row.operator(NODEFORGE_OT_compile_catalog_script.bl_idname, text="Compile", icon='NODETREE')
    op.namespace = namespace
    open_row = layout.row()
    open_row.enabled = selected_script
    op = open_row.operator(NODEFORGE_OT_open_catalog_script.bl_idname, text="Open Script", icon='FILE_FOLDER')
    op.namespace = namespace
    runtime_row = layout.row()
    owner = getattr(context, 'active_object', None)
    runtime_row.enabled = selected_script and getattr(owner, 'type', None) == 'MESH'
    op = runtime_row.operator(NODEFORGE_OT_install_catalog_mesh_compute.bl_idname,
                              text="Install Mesh Compute", icon='NODETREE')
    op.namespace = namespace
    if namespace == "local":
        _draw_local_selected_action(layout, item)


def _draw_compile_panel(layout, context):
    """Draw ordinary compilation and Mesh Compute installation actions."""
    text = current_text_or_none(context)
    row = layout.row(align=True)
    row.enabled = text is not None
    op = row.operator(GNSCRIPT_MVP_OT_compile_expression.bl_idname, text="Compile Script")
    op.expression = ""
    owner = getattr(context, "active_object", None)
    if owner is not None and getattr(owner, "type", None) == "MESH":
        row = layout.row()
        row.enabled = text is not None
        row.operator(NODEFORGE_OT_install_mesh_compute_modifier.bl_idname,
                     text="Install Mesh Compute", icon='NODETREE')


def _draw_mesh_compute_status(layout, context):
    """Draw status and Reload only for an installed Mesh Compute binding."""
    owner = getattr(context, "active_object", None)
    if owner is not None and getattr(owner, "type", None) == "MESH" and owner.modifiers:
        from ..blender.mesh_compute_runtime import get_modifier_binding
        try:
            stage = get_modifier_binding(owner)
        except ValueError:
            stage = None
        if stage is None:
            from ..blender.mesh_compute_runtime import saved_runtime_status
            saved = saved_runtime_status(owner)
            if saved:
                layout = layout.box()
                layout.label(text=f"Mesh Compute: {saved}", icon='ERROR')
                layout.label(text='Python callback requires trusted Reload', icon='INFO')
                layout.operator(NODEFORGE_OT_reload_mesh_compute_modifier.bl_idname,
                                text='Reload Compute', icon='FILE_REFRESH')
        if stage is not None:
            layout = layout.box()
            layout.label(text=f"Mesh Compute: {stage.status}", icon='CHECKMARK' if stage.status == 'READY' else 'ERROR')
            layout.operator(NODEFORGE_OT_reload_mesh_compute_modifier.bl_idname,
                            text="Reload Compute", icon='FILE_REFRESH')
            if stage.last_error:
                layout.label(text=stage.last_error[:100], icon='ERROR')


def _draw_selected_group_tools(layout, context):
    """Keep source ownership, Reload and recovery actions exclusive to Geometry Nodes."""
    selected_group = _selected_group_node(context)
    row = layout.row()
    row.enabled = selected_group is not None
    row.operator(NODEFORGE_OT_reload_selected_library_group.bl_idname, text="Reload Function from Source", icon='FILE_REFRESH')
    embedded_source = _extract_group_source(selected_group.node_tree) if selected_group is not None else ""
    row = layout.row()
    row.enabled = bool(embedded_source)
    row.operator(GNSCRIPT_MVP_OT_load_selected_group_source.bl_idname, text="Load Script From Selected NodeGroup")
    row = layout.row()
    row.enabled = selected_group is not None
    row.operator(NODEFORGE_OT_detach_selected_source_owner.bl_idname, text="Detach Source Ownership")
    if selected_group is None:
        layout.label(text="Select a Group node to update/load", icon='INFO')
    elif not embedded_source:
        layout.label(text="Selected Group has no embedded NodeForge source", icon='INFO')


class GNSCRIPT_MVP_PT_panel(Panel):
    """Class `GNSCRIPT_MVP_PT_panel` used by the NodeForge addon."""
    bl_label = "NodeForge"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"

    @classmethod
    def poll(cls, context):
        """Function `poll` used by the NodeForge addon."""
        space = getattr(context, "space_data", None)
        return bool(space and getattr(space, "type", None) == 'NODE_EDITOR'
                    and getattr(space, 'tree_type', None) == 'GeometryNodeTree')

    def draw(self, context):
        """Draw both shared compilation and GN-specific selected-group controls."""
        _draw_compile_panel(self.layout, context)
        _draw_mesh_compute_status(self.layout, context)
        _draw_selected_group_tools(self.layout, context)


def _draw_library_header(layout, context):
    """Describe the shared script catalog workflow."""
    layout.label(text="Browse, open, and compile scripts.", icon='ASSET_MANAGER')


def _draw_local_panel(layout, context):
    """Draw Local navigation and its ownership-aware actions."""
    props = context.scene.gn_script_mvp
    nav = layout.row(align=True)
    back = nav.operator(NODEFORGE_OT_local_browser_back.bl_idname, text="", icon='BACK')
    nav.enabled = bool(props.local_browser_path)
    current = Path(props.local_browser_path).name if props.local_browser_path else "Local"
    nav.label(text=current, icon='FILE_FOLDER')
    row = layout.row(align=True)
    row.operator(NODEFORGE_OT_create_local_folder.bl_idname, text="New Folder", icon='NEWFOLDER')
    row.operator(NODEFORGE_OT_save_to_local.bl_idname, text="Save", icon='FILE_TICK')
    row.operator(NODEFORGE_OT_import_local.bl_idname, text="Add Folder...", icon='NEWFOLDER')
    _draw_library_catalog_panel(layout, context, "local", "local_items", "local_index", rows=7)


def _draw_examples_panel(layout, context):
    """Draw installed and bundled examples."""
    _draw_library_catalog_panel(layout, context, "examples", "example_items", "example_index", rows=3)


def _draw_packages_panel(layout, context):
    """Draw package inventory and canonical management actions."""
    props = getattr(context.scene, "gn_script_mvp", None)
    if props is None:
        layout.label(text="NodeForge properties unavailable", icon='ERROR')
        return
    row = layout.row(align=True)
    row.operator(NODEFORGE_OT_refresh_packages.bl_idname, text="Refresh", icon='FILE_REFRESH')
    row.operator(NODEFORGE_OT_import_package.bl_idname, text="Import", icon='IMPORT')
    layout.template_list(NODEFORGE_UL_packages.__name__, "", props, "package_items", props, "package_index", rows=3)
    if lists._PACKAGE_BOOTSTRAP_ERRORS:
        layout.label(text="Package initialization failed; see console", icon='ERROR')
    selected = _selected_package_item(props)
    if selected is not None and selected.invalid_reason:
        layout.label(text=selected.invalid_reason, icon='ERROR')
    if selected is not None and selected.compatibility_warning:
        layout.label(text=selected.compatibility_warning, icon='INFO')
    row = layout.row(align=True)
    op = row.operator(NODEFORGE_OT_uninstall_package.bl_idname, text="Uninstall", icon='TRASH')
    op.package_id = selected.package_id if selected is not None else ""


class NODEFORGE_PT_library(Panel):
    """Top-level collapsible panel for NodeForge catalog libraries."""
    bl_label = "Library"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 10

    @classmethod
    def poll(cls, context):
        return GNSCRIPT_MVP_PT_panel.poll(context)

    def draw(self, context):
        _draw_library_header(self.layout, context)


class NODEFORGE_PT_library_local(Panel):
    """Collapsible Local catalog panel."""
    bl_label = "Local"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_parent_id = "NODEFORGE_PT_library"
    bl_order = 0
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return GNSCRIPT_MVP_PT_panel.poll(context)

    def draw(self, context):
        """Draw the shared Local browser."""
        _draw_local_panel(self.layout, context)


class NODEFORGE_PT_library_examples(Panel):
    """Collapsible Examples catalog panel."""
    bl_label = "Examples"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_parent_id = "NODEFORGE_PT_library"
    bl_order = 1
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return GNSCRIPT_MVP_PT_panel.poll(context)

    def draw(self, context):
        _draw_examples_panel(self.layout, context)


class NODEFORGE_PT_library_packages(Panel):
    """Collapsible installed packages panel."""

    bl_label = "Packages"
    bl_space_type = 'NODE_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_parent_id = "NODEFORGE_PT_library"
    bl_order = 2
    bl_options = {'DEFAULT_CLOSED'}

    @classmethod
    def poll(cls, context):
        return GNSCRIPT_MVP_PT_panel.poll(context)

    def draw(self, context):
        """Draw the shared package manager."""
        _draw_packages_panel(self.layout, context)


class NODEFORGE_PT_text_compile(Panel):
    """Expose NodeForge in the Text Editor sidebar."""

    bl_label = "NodeForge"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 0


    @classmethod
    def poll(cls, context):
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context):
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_compile_panel(self.layout, context)
        _draw_mesh_compute_status(self.layout, context)


class NODEFORGE_PT_text_library(Panel):
    """Expose Library in the Text Editor sidebar."""

    bl_label = "Library"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 10


    @classmethod
    def poll(cls, context):
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context):
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_library_header(self.layout, context)


class NODEFORGE_PT_text_library_local(Panel):
    """Expose Local in the Text Editor sidebar."""

    bl_label = "Local"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 0
    bl_parent_id = "NODEFORGE_PT_text_library"
    bl_options = {'DEFAULT_CLOSED'}


    @classmethod
    def poll(cls, context):
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context):
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_local_panel(self.layout, context)


class NODEFORGE_PT_text_library_examples(Panel):
    """Expose Examples in the Text Editor sidebar."""

    bl_label = "Examples"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 1
    bl_parent_id = "NODEFORGE_PT_text_library"
    bl_options = {'DEFAULT_CLOSED'}


    @classmethod
    def poll(cls, context):
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context):
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_examples_panel(self.layout, context)


class NODEFORGE_PT_text_library_packages(Panel):
    """Expose Packages in the Text Editor sidebar."""

    bl_label = "Packages"
    bl_space_type = 'TEXT_EDITOR'
    bl_region_type = 'UI'
    bl_category = "NodeForge"
    bl_order = 2
    bl_parent_id = "NODEFORGE_PT_text_library"
    bl_options = {'DEFAULT_CLOSED'}


    @classmethod
    def poll(cls, context):
        """Restrict the shared panel to the Text Editor."""
        return getattr(getattr(context, 'space_data', None), 'type', None) == 'TEXT_EDITOR'

    def draw(self, context):
        """Reuse the same content as the Geometry Nodes sidebar."""
        _draw_packages_panel(self.layout, context)
