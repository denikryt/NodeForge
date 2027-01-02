"""Local catalog navigation and source management operators."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bpy.types import Context, Event
    from .properties import NF_Properties

from pathlib import Path

from bpy.types import Operator
from bpy.props import StringProperty, BoolProperty

from ..workflow.source_workflow import current_text_or_none, read_editor_source
from ..environment.local_sources import (
    local_source_roots, link_local_source_folder, unlink_local_source_folder,
    unlink_local_source_file, ensure_local_catalog_dir, create_local_folder,
    validate_new_local_name, delete_local_folder, save_local_source, delete_local_source,
)
from .lists import _managed_local_browser_directory, _refresh_catalog_items


def _managed_local_browser_poll(props: "NF_Properties | None") -> bool:
    """Use the refreshed browser state for UI eligibility; execute revalidates ownership."""
    return props is not None and (not getattr(props, "local_browser_path", "")
                                  or getattr(props, "local_browser_managed", False))


def _local_browser_source_root(path: Path) -> Path | None:
    """Return the configured Local source root containing *path*."""
    resolved = path.expanduser().resolve(strict=False)
    for record in local_source_roots(include_missing=True):
        root = Path(record["path"]).resolve(strict=False)
        try:
            resolved.relative_to(root)
            return root
        except ValueError:
            continue
    return None


class NF_OT_open_local_folder(Operator):
    """Navigate the Local mini file browser into one visible folder."""

    bl_idname = "nf.open_local_folder"
    bl_label = "Open Local Folder"
    bl_options = {'INTERNAL'}

    path: StringProperty(name="Folder", subtype="DIR_PATH", default="")

    def execute(self, context: "Context") -> set[str]:
        props = getattr(context.scene, "nf_ui", None)
        target = Path(self.path).expanduser().resolve(strict=False)
        if props is None or not target.is_dir() or _local_browser_source_root(target) is None:
            self.report({'ERROR'}, "Local folder is unavailable")
            return {'CANCELLED'}
        props.local_browser_path = str(target)
        _refresh_catalog_items(props, "local")
        return {'FINISHED'}


class NF_OT_local_browser_back(Operator):
    """Navigate the Local mini file browser to its parent directory."""

    bl_idname = "nf.local_browser_back"
    bl_label = "Back"
    bl_options = {'INTERNAL'}

    @classmethod
    def poll(cls, context: "Context") -> bool:
        props = getattr(getattr(context, "scene", None), "nf_ui", None)
        return props is not None and bool(getattr(props, "local_browser_path", ""))

    def execute(self, context: "Context") -> set[str]:
        props = context.scene.nf_ui
        current = Path(props.local_browser_path).expanduser().resolve(strict=False)
        root = _local_browser_source_root(current)
        if root is None or current == root:
            props.local_browser_path = ""
        else:
            parent = current.parent
            props.local_browser_path = "" if parent == ensure_local_catalog_dir().resolve() else str(parent)
        _refresh_catalog_items(props, "local")
        return {'FINISHED'}


class NF_OT_import_local(Operator):
    """Add one external directory as a read-only Local source root."""

    bl_idname = "nf.import_local"
    bl_label = "Add Folder"
    bl_description = "Add an external folder to Local without copying or modifying its contents"
    bl_options = {'REGISTER'}

    directory: StringProperty(subtype="DIR_PATH", default="")

    def invoke(self, context: "Context", event: "Event") -> set[str]:
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context: "Context") -> set[str]:
        props = getattr(context.scene, "nf_ui", None)
        folder = Path(self.directory).expanduser()
        try:
            if not folder.is_dir():
                raise ValueError("Select an existing folder")
            linked = link_local_source_folder(str(folder))
            if props is not None:
                props.local_browser_path = ""
                _refresh_catalog_items(props, "local")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Added Local folder: {linked.name}")
        return {'FINISHED'}


class NF_OT_delete_local_file(Operator):
    """Delete the concrete managed Local source selected in the browser."""

    bl_idname = "nf.delete_local_file"
    bl_label = "Delete File"
    bl_description = "Delete the selected file from NodeForge-managed Local storage"
    bl_options = {'REGISTER'}

    path: StringProperty(name="Path", default="", options={'HIDDEN'})

    def execute(self, context: "Context") -> set[str]:
        props = getattr(context.scene, "nf_ui", None)
        try:
            deleted = delete_local_source(self.path)
            if props is not None:
                _refresh_catalog_items(props, "local")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Deleted Local file: {deleted.name}")
        return {'FINISHED'}


class NF_OT_delete_local_folder(Operator):
    """Delete the concrete empty managed Local folder selected in the browser."""

    bl_idname = "nf.delete_local_folder"
    bl_label = "Delete Folder"
    bl_description = "Delete the selected empty folder from NodeForge-managed Local storage"
    bl_options = {'REGISTER'}

    path: StringProperty(name="Path", default="", options={'HIDDEN'})

    def execute(self, context: "Context") -> set[str]:
        props = getattr(context.scene, "nf_ui", None)
        try:
            deleted = delete_local_folder(self.path)
            if props is not None:
                _refresh_catalog_items(props, "local")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Deleted Local folder: {deleted.name}")
        return {'FINISHED'}


class NF_OT_remove_local_source(Operator):
    """Remove one imported Local root or legacy linked file without touching disk."""

    bl_idname = "nf.remove_local_source"
    bl_label = "Remove from Local"
    bl_description = "Remove the selected external source registration without deleting external files"
    bl_options = {'REGISTER'}

    path: StringProperty(name="Path", default="", options={'HIDDEN'})
    kind: StringProperty(name="Kind", default="folder", options={'HIDDEN'})

    def execute(self, context: "Context") -> set[str]:
        props = getattr(context.scene, "nf_ui", None)
        try:
            target = Path(self.path).expanduser().resolve(strict=False)
            if self.kind == "file":
                removed = unlink_local_source_file(target)
            else:
                removed = unlink_local_source_folder(target)
            if props is not None:
                current_raw = getattr(props, "local_browser_path", "")
                if current_raw:
                    current = Path(current_raw).expanduser().resolve(strict=False)
                    try:
                        current.relative_to(target)
                    except ValueError:
                        pass
                    else:
                        props.local_browser_path = ""
                _refresh_catalog_items(props, "local")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Removed from Local: {removed.name}")
        return {'FINISHED'}


class NF_OT_create_local_folder(Operator):
    """Create one folder inside the current managed Local directory."""

    bl_idname = "nf.create_local_folder"
    bl_label = "New Folder"
    bl_description = "Create a folder in the current Local directory"
    bl_options = {'REGISTER'}

    folder_name: StringProperty(name="Name", default="")

    @classmethod
    def poll(cls, context: "Context") -> bool:
        props = getattr(getattr(context, "scene", None), "nf_ui", None)
        return _managed_local_browser_poll(props)

    def invoke(self, context: "Context", event: "Event") -> set[str]:
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context: "Context") -> set[str]:
        props = context.scene.nf_ui
        current = _managed_local_browser_directory(props)
        if current is None:
            self.report({'ERROR'}, "External Local folders are read-only")
            return {'CANCELLED'}
        try:
            validate_new_local_name(self.folder_name, directory=True)
            root = ensure_local_catalog_dir().resolve()
            rel_parent = current.relative_to(root)
            folder_path = str(rel_parent / self.folder_name) if rel_parent.parts else self.folder_name
            created = create_local_folder(folder_path)
            _refresh_catalog_items(props, "local")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Created folder: {created.name}")
        return {'FINISHED'}


class NF_OT_save_to_local(Operator):
    """Save the selected Blender Text script into the current managed Local directory."""

    bl_idname = "nf.save_to_local"
    bl_label = "Save"
    bl_description = "Save the selected Blender Text script in the current Local directory"
    bl_options = {'REGISTER'}

    script_name: StringProperty(name="Name", default="")
    overwrite: BoolProperty(name="Overwrite", default=False)

    @classmethod
    def poll(cls, context: "Context") -> bool:
        props = getattr(getattr(context, "scene", None), "nf_ui", None)
        return current_text_or_none(context) is not None and _managed_local_browser_poll(props)

    def invoke(self, context: "Context", event: "Event") -> set[str]:
        props = context.scene.nf_ui
        text = current_text_or_none(context)
        if not self.script_name and text is not None:
            text_name = Path(text.name).name
            self.script_name = Path(text_name).stem if text_name.lower().endswith(".nf") else text_name
        self.overwrite = bool(getattr(props, "local_overwrite", False))
        return context.window_manager.invoke_props_dialog(self)

    def execute(self, context: "Context") -> set[str]:
        props = getattr(getattr(context, "scene", None), "nf_ui", None)
        if props is None:
            self.report({'ERROR'}, "NodeForge properties are unavailable")
            return {'CANCELLED'}
        current = _managed_local_browser_directory(props)
        if current is None:
            self.report({'ERROR'}, "External Local folders are read-only")
            return {'CANCELLED'}
        root = ensure_local_catalog_dir().resolve()
        try:
            _, source = read_editor_source(context)
            rel = current.relative_to(root)
            folder_path = str(rel) if rel.parts else ""
            path = save_local_source(self.script_name, source, folder_path=folder_path, overwrite=self.overwrite)
            props.local_script_name = self.script_name
            props.local_overwrite = self.overwrite
            _refresh_catalog_items(props, "local")
        except Exception as exc:
            self.report({'ERROR'}, str(exc))
            return {'CANCELLED'}
        self.report({'INFO'}, f"Saved Local script: {path.name}")
        return {'FINISHED'}
