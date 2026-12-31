"""Repair only empty pinned base editor paths after Blender Undo/Redo."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, TypeAlias, TypeGuard, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree, SpaceNodeEditor, Screen

import bpy
from bpy.app.handlers import persistent

from ..semantic.function_instances import COMPOSITION_ROOT_ID_PROP
from ..core.errors import CompileError
from .group_authority import validate_base_target

_HistoryRow: TypeAlias = tuple[str, int, int, str, str]
_HistoryCallback: TypeAlias = Callable[..., None]

_compiled_roots: dict[str, str] = {}
_pending: tuple[_HistoryRow, ...] = ()


def remember_compiled_root(tree: NodeTree) -> None:
    """Remember a recently compiled logical root, not an RNA object or editor."""
    _compiled_roots[tree.name] = str(tree.get(COMPOSITION_ROOT_ID_PROP) or "")


def _eligible(tree: NodeTree | None) -> TypeGuard[NodeTree]:
    """Accept only current local editable base roots."""
    if tree is None:
        return False
    try:
        validate_base_target(tree)
    except (CompileError, ReferenceError):
        return False
    return True


@persistent
def _capture_history(*args: object) -> None:
    """Capture relevant live pinned base paths just before history changes."""
    global _pending
    rows = []
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "NODE_EDITOR":
                continue
            space = cast("SpaceNodeEditor", area.spaces.active)
            root = space.node_tree
            if (not space.pin or root is None or space.edit_tree != root
                    or len(space.path) != 1 or not _eligible(root)
                    or root.name not in _compiled_roots):
                continue
            uuid = str(root.get(COMPOSITION_ROOT_ID_PROP) or "")
            known = _compiled_roots[root.name]
            if uuid and known and uuid != known:
                continue
            rows.append((screen.name, area.as_pointer(), space.as_pointer(), root.name, uuid or known))
    _pending = tuple(rows)


@persistent
def _restore_history(*args: object) -> None:
    """Rebind only the same surviving empty pinned path to an unambiguous root."""
    global _pending
    rows, _pending = _pending, ()
    for screen_name, area_id, space_id, root_name, uuid in rows:
        # The collection.get stub infers None; the native lookup also returns Screen.
        screen = cast("Screen | None", bpy.data.screens.get(screen_name))
        if screen is None:
            continue
        area = next((area for area in screen.areas if area.as_pointer() == area_id), None)
        if area is None or area.type != "NODE_EDITOR":
            continue
        space = cast("SpaceNodeEditor", area.spaces.active)
        if (space.as_pointer() != space_id or not space.pin or space.node_tree is not None
                or space.edit_tree is not None or len(space.path)):
            continue
        root = cast("NodeTree | None", bpy.data.node_groups.get(root_name))
        if not _eligible(root):
            continue
        current_uuid = str(root.get(COMPOSITION_ROOT_ID_PROP) or "")
        if uuid and current_uuid and current_uuid != uuid:
            continue
        if current_uuid and any(tree != root and _eligible(tree)
                                and str(tree.get(COMPOSITION_ROOT_ID_PROP) or "") == current_uuid
                                for tree in bpy.data.node_groups):
            continue
        space.node_tree = root


@persistent
def _clear_history(*args: object) -> None:
    """Clear transient root and editor history data at file boundaries."""
    global _pending
    _pending = ()
    _compiled_roots.clear()


def _handlers() -> tuple[tuple[list[_HistoryCallback], _HistoryCallback], ...]:
    """Return exactly the handler registrations this feature owns."""
    handlers = bpy.app.handlers
    return ((handlers.undo_pre, _capture_history), (handlers.redo_pre, _capture_history),
            (handlers.undo_post, _restore_history), (handlers.redo_post, _restore_history),
            (handlers.load_pre, _clear_history))


def register_history_handlers() -> None:
    """Install idempotent targeted editor history callbacks."""
    for collection, callback in _handlers():
        if callback not in collection:
            collection.append(callback)


def unregister_history_handlers() -> None:
    """Remove only owned callbacks and clear remembered history."""
    for collection, callback in _handlers():
        if callback in collection:
            collection.remove(callback)
    _clear_history()
