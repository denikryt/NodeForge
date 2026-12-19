"""Register and unregister the add-on UI and its startup catalog refresh."""

import logging
from collections.abc import Callable
from functools import partial
from pathlib import Path

import bpy
from bpy.props import PointerProperty

from .. import packages
from ..errors import CompileError, InternalCompilerError
from ..blender import generated_resources
from . import lists
from .context import _base_gn_tree
from .lists import _refresh_catalog_items, _refresh_package_items
from .properties import (
    NODEFORGE_AddonPreferences,
    NODEFORGE_FunctionItem,
    NODEFORGE_PackageItem,
    NF_Properties,
)
from .lists import (
    NODEFORGE_UL_function_library,
    NODEFORGE_UL_packages,
)
from .operators_compile import (
    NODEFORGE_OT_reload_addon,
    NF_OT_compile_expression,
    NODEFORGE_OT_install_mesh_compute_modifier,
    NODEFORGE_OT_reload_mesh_compute_modifier,
    NODEFORGE_OT_detach_selected_source_owner,
    NODEFORGE_OT_reload_selected_library_group,
    NF_OT_load_selected_group_source,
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
    NF_PT_panel,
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


_logger = logging.getLogger(__name__)


def menu_func(self, context):
    """Function `menu_func` used by the NodeForge addon."""
    space = getattr(context, "space_data", None)
    tree = _base_gn_tree(context)
    if tree is not None:
        self.layout.separator()
        op = self.layout.operator(NF_OT_compile_expression.bl_idname, text="NodeForge: Compile Script")
        op.expression = ""


classes = (
    NODEFORGE_OT_reload_addon,
    NODEFORGE_AddonPreferences,
    NODEFORGE_FunctionItem,
    NODEFORGE_PackageItem,
    NF_Properties,
    NODEFORGE_UL_function_library,
    NODEFORGE_UL_packages,
    NF_OT_compile_expression,
    NODEFORGE_OT_install_mesh_compute_modifier,
    NODEFORGE_OT_reload_mesh_compute_modifier,
    NODEFORGE_OT_detach_selected_source_owner,
    NODEFORGE_OT_reload_selected_library_group,
    NF_OT_load_selected_group_source,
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
    NF_PT_panel,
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
        props = getattr(scene, "nf_ui", None)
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
                _logger.warning("NodeForge %s catalog initialization: %s", namespace, exc,
                                exc_info=isinstance(exc, InternalCompilerError) or not isinstance(exc, CompileError))
    return None  # One-shot timer; every activation schedules a fresh refresh.


# None marks a completed activation. Without it, remaining actions belong to
# a failed activation or cleanup and must be retried before registering again.
_ROLLBACK_ACTIONS: list[Callable[[], None] | None] = []


def _cancel_startup_refresh():
    """Cancel the UI-owned one-shot timer if Blender has not run it yet."""
    if bpy.app.timers.is_registered(_refresh_startup_browser_items):
        bpy.app.timers.unregister(_refresh_startup_browser_items)


def register():
    """Install NodeForge UI once, undoing successful partial steps on failure."""
    if _ROLLBACK_ACTIONS:
        if _ROLLBACK_ACTIONS[-1] is None:
            return
        unregister()
    try:
        generated_resources.cleanup_restart_orphans_deferred()
        from ..blender.mesh_compute_runtime import (
            register_runtime_load_handler, shutdown_runtime_bindings, unregister_runtime_load_handler,
        )
        register_runtime_load_handler()
        _ROLLBACK_ACTIONS.extend((unregister_runtime_load_handler, shutdown_runtime_bindings))
        from ..blender.editor_history import register_history_handlers, unregister_history_handlers
        register_history_handlers()
        _ROLLBACK_ACTIONS.append(unregister_history_handlers)
        for cls in classes:
            bpy.utils.register_class(cls)
            _ROLLBACK_ACTIONS.append(partial(bpy.utils.unregister_class, cls))
        bpy.types.Scene.nf_ui = PointerProperty(type=NF_Properties)
        _ROLLBACK_ACTIONS.append(partial(delattr, bpy.types.Scene, "nf_ui"))
        bpy.types.NODE_MT_add.append(menu_func)
        _ROLLBACK_ACTIONS.append(partial(bpy.types.NODE_MT_add.remove, menu_func))
        try:
            lists._PACKAGE_BOOTSTRAP_ERRORS = packages.install_included_packages(Path(__file__).resolve().parents[1])
        except Exception as exc:
            lists._PACKAGE_BOOTSTRAP_ERRORS = (str(exc),)
            _logger.warning("NodeForge package initialization: %s", exc,
                            exc_info=isinstance(exc, InternalCompilerError) or not isinstance(exc, CompileError))
        else:
            for message in lists._PACKAGE_BOOTSTRAP_ERRORS:
                _logger.warning("NodeForge package initialization: %s", message)
        # Browser data is unavailable in some Blender registration contexts.
        if not bpy.app.timers.is_registered(_refresh_startup_browser_items):
            bpy.app.timers.register(_refresh_startup_browser_items, first_interval=0.0)
        _ROLLBACK_ACTIONS.append(_cancel_startup_refresh)
        from ..editor import blender_ui
        blender_ui.register()
        _ROLLBACK_ACTIONS.append(blender_ui.unregister)
        _ROLLBACK_ACTIONS.append(None)
    except BaseException as registration_error:
        try:
            unregister()
        except BaseException as cleanup_error:
            raise registration_error from cleanup_error
        raise


def unregister():
    """Release completed UI registrations, retaining failed actions for retry."""
    if not _ROLLBACK_ACTIONS:
        return
    if _ROLLBACK_ACTIONS[-1] is None:
        _ROLLBACK_ACTIONS.pop()
    # Stop history callbacks and the UI timer before dismantling the UI,
    # then release the remaining registrations in reverse acquisition order.
    from ..blender.editor_history import unregister_history_handlers
    for action in (_cancel_startup_refresh, unregister_history_handlers):
        if action in _ROLLBACK_ACTIONS:
            _ROLLBACK_ACTIONS.remove(action)
            _ROLLBACK_ACTIONS.append(action)
    failures = []
    for action in reversed(_ROLLBACK_ACTIONS.copy()):
        try:
            action()
        except BaseException as exc:
            failures.append(exc)
        else:
            _ROLLBACK_ACTIONS.remove(action)
    if failures:
        raise BaseExceptionGroup("NodeForge UI cleanup failed", failures)
