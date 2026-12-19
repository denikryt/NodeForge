"""Register and unregister the add-on UI and its startup catalog refresh."""

from pathlib import Path

import bpy
from bpy.props import PointerProperty

from .. import packages
from ..blender import generated_resources
from . import lists
from .context import _base_gn_tree
from .lists import _refresh_catalog_items, _refresh_package_items
from .properties import (
    NODEFORGE_AddonPreferences,
    NODEFORGE_FunctionItem,
    NODEFORGE_PackageItem,
    GNSCRIPT_MVP_Properties,
)
from .lists import (
    NODEFORGE_UL_function_library,
    NODEFORGE_UL_packages,
)
from .operators_compile import (
    NODEFORGE_OT_reload_addon,
    GNSCRIPT_MVP_OT_compile_expression,
    NODEFORGE_OT_install_mesh_compute_modifier,
    NODEFORGE_OT_reload_mesh_compute_modifier,
    NODEFORGE_OT_detach_selected_source_owner,
    NODEFORGE_OT_reload_selected_library_group,
    GNSCRIPT_MVP_OT_load_selected_group_source,
)
from .operators_files import (
    NODEFORGE_OT_open_catalog_script,
    NODEFORGE_OT_open_nf_file,
    NODEFORGE_OT_save_nf_file,
    NODEFORGE_OT_compile_catalog_script,
    NODEFORGE_OT_install_catalog_mesh_compute,
)
from .operators_packages import (
    NODEFORGE_OT_refresh_function_library,
    NODEFORGE_OT_refresh_packages,
    NODEFORGE_OT_import_package,
    NODEFORGE_OT_uninstall_package,
)
from .operators_local import (
    NODEFORGE_OT_open_local_folder,
    NODEFORGE_OT_local_browser_back,
    NODEFORGE_OT_import_local,
    NODEFORGE_OT_delete_local_file,
    NODEFORGE_OT_delete_local_folder,
    NODEFORGE_OT_remove_local_source,
    NODEFORGE_OT_create_local_folder,
    NODEFORGE_OT_save_to_local,
)
from .panels import (
    GNSCRIPT_MVP_PT_panel,
    NODEFORGE_PT_library,
    NODEFORGE_PT_library_packages,
    NODEFORGE_PT_library_local,
    NODEFORGE_PT_library_examples,
    NODEFORGE_PT_text_compile,
    NODEFORGE_PT_text_library,
    NODEFORGE_PT_text_library_local,
    NODEFORGE_PT_text_library_examples,
    NODEFORGE_PT_text_library_packages,
)


def menu_func(self, context):
    """Function `menu_func` used by the NodeForge addon."""
    space = getattr(context, "space_data", None)
    tree = _base_gn_tree(context)
    if tree is not None:
        self.layout.separator()
        op = self.layout.operator(GNSCRIPT_MVP_OT_compile_expression.bl_idname, text="NodeForge: Compile Script")
        op.expression = ""


classes = (
    NODEFORGE_OT_reload_addon,
    NODEFORGE_AddonPreferences,
    NODEFORGE_FunctionItem,
    NODEFORGE_PackageItem,
    GNSCRIPT_MVP_Properties,
    NODEFORGE_UL_function_library,
    NODEFORGE_UL_packages,
    GNSCRIPT_MVP_OT_compile_expression,
    NODEFORGE_OT_install_mesh_compute_modifier,
    NODEFORGE_OT_reload_mesh_compute_modifier,
    NODEFORGE_OT_detach_selected_source_owner,
    NODEFORGE_OT_reload_selected_library_group,
    GNSCRIPT_MVP_OT_load_selected_group_source,
    NODEFORGE_OT_open_catalog_script,
    NODEFORGE_OT_open_nf_file,
    NODEFORGE_OT_save_nf_file,
    NODEFORGE_OT_refresh_function_library,
    NODEFORGE_OT_refresh_packages,
    NODEFORGE_OT_import_package,
    NODEFORGE_OT_uninstall_package,
    NODEFORGE_OT_compile_catalog_script,
    NODEFORGE_OT_install_catalog_mesh_compute,
    NODEFORGE_OT_open_local_folder,
    NODEFORGE_OT_local_browser_back,
    NODEFORGE_OT_import_local,
    NODEFORGE_OT_delete_local_file,
    NODEFORGE_OT_delete_local_folder,
    NODEFORGE_OT_remove_local_source,
    NODEFORGE_OT_create_local_folder,
    NODEFORGE_OT_save_to_local,
    GNSCRIPT_MVP_PT_panel,
    NODEFORGE_PT_library,
    NODEFORGE_PT_library_packages,
    NODEFORGE_PT_library_local,
    NODEFORGE_PT_library_examples,
    NODEFORGE_PT_text_compile,
    NODEFORGE_PT_text_library,
    NODEFORGE_PT_text_library_local,
    NODEFORGE_PT_text_library_examples,
    NODEFORGE_PT_text_library_packages,
)


def _refresh_startup_browser_items():
    """Fill Scene-owned browser lists after Blender releases registration restrictions."""
    for scene in bpy.data.scenes:
        props = getattr(scene, "gn_script_mvp", None)
        if props is None:
            continue
        for namespace in ("packages", "examples"):
            try:
                if namespace == "packages":
                    _refresh_package_items(props)
                else:
                    _refresh_catalog_items(props, namespace)
            except Exception as exc:
                # One broken catalog cannot prevent other lists from loading.
                print(f"NodeForge {namespace} catalog initialization: {exc}")
    return None  # One-shot timer; every activation schedules a fresh refresh.


# A process-local ledger covers only registrations made by this UI module;
# Blender datablocks are never add-on lifecycle ownership records.
_REGISTERED_CLASSES: list[type] = []
_SCENE_PROP_REGISTERED = False
_ADD_MENU_REGISTERED = False
_RUNTIME_LOAD_REGISTERED = False
_EDITOR_REGISTRATION_ATTEMPTED = False
_UI_ENABLED = False


def register():
    """Install NodeForge UI once, undoing successful partial steps on failure."""
    global _SCENE_PROP_REGISTERED
    global _ADD_MENU_REGISTERED, _RUNTIME_LOAD_REGISTERED
    global _EDITOR_REGISTRATION_ATTEMPTED, _UI_ENABLED
    if _UI_ENABLED:
        return
    try:
        generated_resources.cleanup_restart_orphans_deferred()
        from ..blender.mesh_compute_runtime import register_runtime_load_handler
        register_runtime_load_handler()
        _RUNTIME_LOAD_REGISTERED = True
        from ..blender.editor_history import register_history_handlers
        register_history_handlers()
        for cls in classes:
            bpy.utils.register_class(cls)
            _REGISTERED_CLASSES.append(cls)
        bpy.types.Scene.gn_script_mvp = PointerProperty(type=GNSCRIPT_MVP_Properties)
        _SCENE_PROP_REGISTERED = True
        bpy.types.NODE_MT_add.append(menu_func)
        _ADD_MENU_REGISTERED = True
        try:
            lists._PACKAGE_BOOTSTRAP_ERRORS = packages.install_included_packages(Path(__file__).resolve().parents[1])
        except Exception as exc:
            lists._PACKAGE_BOOTSTRAP_ERRORS = (str(exc),)
        for message in lists._PACKAGE_BOOTSTRAP_ERRORS:
            print(f"NodeForge package initialization: {message}")
        # Browser data is unavailable in some Blender registration contexts.
        if not bpy.app.timers.is_registered(_refresh_startup_browser_items):
            bpy.app.timers.register(_refresh_startup_browser_items, first_interval=0.0)
        from ..editor import blender_ui
        _EDITOR_REGISTRATION_ATTEMPTED = True
        blender_ui.register()
        _UI_ENABLED = True
    except BaseException:
        unregister()
        raise


def unregister():
    """Release only our UI registration state; preserve generated datablocks."""
    global _SCENE_PROP_REGISTERED, _ADD_MENU_REGISTERED
    global _RUNTIME_LOAD_REGISTERED, _EDITOR_REGISTRATION_ATTEMPTED, _UI_ENABLED
    if not (_UI_ENABLED or _REGISTERED_CLASSES or _SCENE_PROP_REGISTERED
            or _ADD_MENU_REGISTERED or _RUNTIME_LOAD_REGISTERED
            or _EDITOR_REGISTRATION_ATTEMPTED):
        return
    _UI_ENABLED = False
    from ..blender.editor_history import unregister_history_handlers
    unregister_history_handlers()
    if bpy.app.timers.is_registered(_refresh_startup_browser_items):
        bpy.app.timers.unregister(_refresh_startup_browser_items)
    if _EDITOR_REGISTRATION_ATTEMPTED:
        from ..editor import blender_ui
        blender_ui.unregister()
        _EDITOR_REGISTRATION_ATTEMPTED = False
    if _ADD_MENU_REGISTERED:
        bpy.types.NODE_MT_add.remove(menu_func)
        _ADD_MENU_REGISTERED = False
    if _SCENE_PROP_REGISTERED:
        del bpy.types.Scene.gn_script_mvp
        _SCENE_PROP_REGISTERED = False
    while _REGISTERED_CLASSES:
        cls = _REGISTERED_CLASSES[-1]
        bpy.utils.unregister_class(cls)
        _REGISTERED_CLASSES.pop()
    if _RUNTIME_LOAD_REGISTERED:
        from ..blender.mesh_compute_runtime import (
            shutdown_runtime_bindings, unregister_runtime_load_handler,
        )
        shutdown_runtime_bindings()
        unregister_runtime_load_handler()
        _RUNTIME_LOAD_REGISTERED = False
