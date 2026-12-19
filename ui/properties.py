"""Blender preferences and Scene-owned UI property declarations."""

from bpy.types import AddonPreferences, PropertyGroup
from bpy.props import StringProperty, CollectionProperty, IntProperty, BoolProperty


class NODEFORGE_AddonPreferences(AddonPreferences):
    """Preferences shown under Edit > Preferences > Add-ons > NodeForge."""
    bl_idname = __package__.rsplit(".", 1)[0]

    def draw(self, context):
        layout = self.layout
        layout.label(text="Development")
        layout.operator("nodeforge.reload_addon", text="Reload NodeForge", icon='FILE_REFRESH')
        layout.label(text="Use a symlinked addon folder for reliable development reloads.", icon='INFO')


class NODEFORGE_FunctionItem(PropertyGroup):
    """One row in a NodeForge catalog-library UI list."""
    name: StringProperty(name="Name", default="")
    kind: StringProperty(name="Kind", default="")
    path: StringProperty(name="Path", default="")
    folder_path: StringProperty(name="Folder", default="")
    package_id: StringProperty(name="Package ID", default="")
    package_name: StringProperty(name="Package", default="")
    root_path: StringProperty(name="Source Root", default="")
    source_label: StringProperty(name="Source", default="")
    managed: BoolProperty(name="Managed", default=False)


class NODEFORGE_PackageItem(PropertyGroup):
    """One installed NodeForge package row shown in the UI."""

    id: StringProperty(name="ID", default="")
    package_id: StringProperty(name="Package ID", default="")
    name: StringProperty(name="Name", default="")
    version: StringProperty(name="Version", default="")
    origin: StringProperty(name="Origin", default="")
    status: StringProperty(name="Status", default="active")
    path: StringProperty(name="Path", default="")
    invalid_reason: StringProperty(name="Invalid Reason", default="")
    compatibility_warning: StringProperty(name="Compatibility Warning", default="")


class GNSCRIPT_MVP_Properties(PropertyGroup):
    """Properties stored on the current Scene for NodeForge UI state."""
    example_items: CollectionProperty(type=NODEFORGE_FunctionItem)
    example_index: IntProperty(name="Example", default=0)
    local_items: CollectionProperty(type=NODEFORGE_FunctionItem)
    local_index: IntProperty(name="Local", default=0)
    package_items: CollectionProperty(type=NODEFORGE_PackageItem)
    package_index: IntProperty(name="Package", default=0)
    package_archive_path: StringProperty(name="Package Archive", default="", subtype="FILE_PATH")
    local_browser_path: StringProperty(name="Local Browser Path", default="", options={'HIDDEN'})
    local_browser_managed: BoolProperty(name="Managed browser directory", default=False,
                                        options={'HIDDEN', 'SKIP_SAVE'})
    local_script_name: StringProperty(name="Script Name", default="")
    local_overwrite: BoolProperty(name="Overwrite", default=False)
