"""Package management and catalog refresh operators."""

from bpy.types import Operator
from bpy.props import StringProperty, BoolProperty

from .. import packages
from .lists import _refresh_catalog_items, _refresh_package_items, _selected_package_item


class NODEFORGE_OT_refresh_function_library(Operator):
    """Refresh one namespace in the NodeForge library UI."""
    bl_idname = "nodeforge.refresh_function_library"
    bl_label = "Refresh Library"
    bl_description = "Reload available catalog entries"
    bl_options = {'REGISTER'}

    namespace: StringProperty(default="local")

    def execute(self, context):
        """Reload catalog entries into the N-panel list."""
        props = getattr(context.scene, "gn_script_mvp", None)
        if props is None:
            self.report({'ERROR'}, "NodeForge properties are not available")
            return {'CANCELLED'}
        try:
            count = _refresh_catalog_items(props, self.namespace)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Found {count} {self.namespace} item(s)")
        return {'FINISHED'}


class NODEFORGE_OT_refresh_packages(Operator):
    """Refresh the installed NodeForge package list."""

    bl_idname = "nodeforge.refresh_packages"
    bl_label = "Refresh Packages"
    bl_description = "Reload installed NodeForge package records"
    bl_options = {'REGISTER'}

    def execute(self, context):
        """Reload package rows into the N-panel list."""
        props = getattr(context.scene, "gn_script_mvp", None)
        if props is None:
            self.report({'ERROR'}, "NodeForge properties are not available")
            return {'CANCELLED'}
        try:
            count = _refresh_package_items(props)
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Found {count} package item(s)")
        return {'FINISHED'}


class NODEFORGE_OT_import_package(Operator):
    """Install or replace a NodeForge package archive."""

    bl_idname = "nodeforge.import_package"
    bl_label = "Import NodeForge Package"
    bl_description = "Install a NodeForge package zip archive"
    bl_options = {'REGISTER'}

    filepath: StringProperty(name="Package Archive", subtype="FILE_PATH", default="")
    replace: BoolProperty(name="Replace existing package", default=False)

    def invoke(self, context, event):
        """Open Blender's file selector for zip package import."""
        props = getattr(context.scene, "gn_script_mvp", None)
        if props is not None:
            self.filepath = props.package_archive_path
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        """Install the selected package archive and refresh package/catalog UI."""
        props = getattr(context.scene, "gn_script_mvp", None)
        try:
            manifest = packages.install_package_zip(self.filepath, replace=self.replace)
            if props is not None:
                props.package_archive_path = self.filepath
                _refresh_package_items(props)
                _refresh_catalog_items(props, "examples")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Installed package: {manifest.package_id}")
        return {'FINISHED'}


class NODEFORGE_OT_uninstall_package(Operator):
    """Uninstall the selected NodeForge package."""

    bl_idname = "nodeforge.uninstall_package"
    bl_label = "Uninstall Package"
    bl_description = "Remove the selected package from future NodeForge library resolution"
    bl_options = {'REGISTER'}

    package_id: StringProperty(name="Package ID", default="")

    def execute(self, context):
        """Remove active package state and refresh package/catalog UI."""
        props = getattr(context.scene, "gn_script_mvp", None)
        item = _selected_package_item(props)
        package_id = self.package_id or (item.package_id if item is not None else "")
        if not package_id:
            self.report({'ERROR'}, "Select a package to uninstall")
            return {'CANCELLED'}
        try:
            packages.uninstall_package(package_id)
            if props is not None:
                _refresh_package_items(props)
                _refresh_catalog_items(props, "examples")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Uninstalled package: {package_id}")
        return {'FINISHED'}
