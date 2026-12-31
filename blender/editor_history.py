"""Repair only empty pinned base editor paths after Blender Undo/Redo."""

from __future__ import annotations

from dataclasses import dataclass, field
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


@dataclass
class _EditorHistoryState:
    """Retain root names/UUIDs and pinned editor identities between history callbacks."""

    compiled_roots: dict[str, str] = field(default_factory=dict)
    pending: tuple[_HistoryRow, ...] = ()
    failed_compile: tuple[tuple[_HistoryRow, tuple[int, ...]], ...] = ()


_history = _EditorHistoryState()


def remember_compiled_root(tree: NodeTree) -> None:
    """Remember a recently compiled logical root, not an RNA object or editor."""
    _history.compiled_roots[tree.name] = str(tree.get(COMPOSITION_ROOT_ID_PROP) or "")


def _eligible(tree: NodeTree | None) -> TypeGuard[NodeTree]:
    """Accept only current local editable base roots."""
    if tree is None:
        return False
    try:
        validate_base_target(tree)
    except (CompileError, ReferenceError):
        return False
    return True


def _capture_rows(root_name: str | None = None) -> tuple[_HistoryRow, ...]:
    """Snapshot pinned base identities for remembered roots or one compile target."""
    rows = []
    for screen in bpy.data.screens:
        for area in screen.areas:
            if area.type != "NODE_EDITOR":
                continue
            space = cast("SpaceNodeEditor", area.spaces.active)
            root = space.node_tree
            if (not space.pin or root is None or space.edit_tree != root
                    or len(space.path) != 1 or not _eligible(root)
                    or (root.name != root_name and root.name not in _history.compiled_roots)):
                continue
            uuid = str(root.get(COMPOSITION_ROOT_ID_PROP) or "")
            known = _history.compiled_roots.get(root.name, "")
            if uuid and known and uuid != known:
                continue
            rows.append((screen.name, area.as_pointer(), space.as_pointer(), root.name, uuid or known))
    return tuple(rows)


def capture_compile_history(tree: NodeTree | None) -> tuple[_HistoryRow, ...]:
    """Start a new compile, expiring recovery from any earlier failed invocation."""
    _history.failed_compile = ()
    if tree is None:
        return ()
    return tuple(row for row in _capture_rows(tree.name) if row[3] == tree.name)


def remember_failed_compile(rows: tuple[_HistoryRow, ...]) -> None:
    """Pair pre-publication roots with exact failed paths for the next Undo.

    Native session IDs detect intervening path changes without retaining RNA objects.
    """
    _history.failed_compile = tuple(
        (row, _path_identity(space)) for row in rows
        if (space := _captured_space(row)) is not None and len(space.path) <= 1
    )


def _captured_space(row: _HistoryRow) -> SpaceNodeEditor | None:
    """Resolve the same surviving screen, area and pinned editor without RNA retention."""
    screen_name, area_id, space_id, _root_name, _uuid = row
    # The collection.get stub infers None; the native lookup also returns Screen.
    screen = cast("Screen | None", bpy.data.screens.get(screen_name))
    if screen is None:
        return None
    area = next((area for area in screen.areas if area.as_pointer() == area_id), None)
    if area is None or area.type != "NODE_EDITOR":
        return None
    space = cast("SpaceNodeEditor", area.spaces.active)
    return space if space.as_pointer() == space_id and space.pin else None


def _captured_root(row: _HistoryRow) -> NodeTree | None:
    """Resolve an eligible root with the captured name and unambiguous ownership."""
    root_name, uuid = row[3:]
    root = cast("NodeTree | None", bpy.data.node_groups.get(root_name))
    if not _eligible(root):
        return None
    current_uuid = str(root.get(COMPOSITION_ROOT_ID_PROP) or "")
    if uuid and current_uuid and current_uuid != uuid:
        return None
    if current_uuid and any(tree != root and _eligible(tree)
                            and str(tree.get(COMPOSITION_ROOT_ID_PROP) or "") == current_uuid
                            for tree in bpy.data.node_groups):
        return None
    return root


def _path_identity(space: SpaceNodeEditor) -> tuple[int, ...]:
    """Identify the failed publication's exact path using native session IDs only."""
    trees = (space.node_tree, space.edit_tree, *(entry.node_tree for entry in space.path))
    return tuple(tree.session_uid if tree is not None else 0 for tree in trees)


def _empty_base_path(space: SpaceNodeEditor) -> bool:
    """Accept an empty path or Blender's single cleared root entry after remapping."""
    return (space.node_tree is None and space.edit_tree is None
            and (not len(space.path) or (len(space.path) == 1 and space.path[0].node_tree is None)))


@persistent
def _capture_history(*args: object) -> None:
    """Consume failed-compile recovery once and capture the current live base paths."""
    failed, _history.failed_compile = _history.failed_compile, ()
    rows = _capture_rows()
    # A failed publication can clear editor paths before undo_pre runs.
    recovery = tuple(row for row, path in failed if row not in rows
                     and (space := _captured_space(row)) is not None and _path_identity(space) == path
                     and _captured_root(row) is not None)
    _history.pending = rows + recovery


@persistent
def _capture_redo_history(*args: object) -> None:
    """Discard failed-compile snapshots when history moves forward instead of back."""
    _history.failed_compile = ()
    _capture_history(*args)


@persistent
def _restore_history(*args: object) -> None:
    """Rebind only the same surviving empty pinned path to an unambiguous root."""

    rows, _history.pending = _history.pending, ()
    for row in rows:
        space = _captured_space(row)
        if space is None or not _empty_base_path(space):
            continue
        root = _captured_root(row)
        if root is None:
            continue
        space.node_tree = root


@persistent
def _clear_history(*args: object) -> None:
    """Clear transient root and editor history data at file boundaries."""

    _history.pending = ()
    _history.failed_compile = ()
    _history.compiled_roots.clear()


def _handlers() -> tuple[tuple[list[_HistoryCallback], _HistoryCallback], ...]:
    """Return exactly the handler registrations this feature owns."""
    handlers = bpy.app.handlers
    return ((handlers.undo_pre, _capture_history), (handlers.redo_pre, _capture_redo_history),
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
