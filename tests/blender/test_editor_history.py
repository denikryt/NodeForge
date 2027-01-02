"""Pinned editor history selection using native roots and captured editor identities."""

from types import SimpleNamespace

import bpy
import pytest

from NodeForge.blender import editor_history as history
from NodeForge.semantic.function_instances import COMPOSITION_ROOT_ID_PROP

pytestmark = pytest.mark.blender


class _Screens(list):
    """Expose the named lookup used by restoration over captured screen rows."""

    def get(self, name):
        """Find a surviving captured screen by its exact name."""
        return next((screen for screen in self if screen.name == name), None)


@pytest.fixture
def pinned_history(monkeypatch):
    """Isolate transient history state and retain real native root eligibility."""
    root = bpy.data.node_groups.new('NFTest_history_root', 'GeometryNodeTree')
    other = bpy.data.node_groups.new('NFTest_history_other', 'GeometryNodeTree')
    root_name, other_name = root.name, other.name
    root[COMPOSITION_ROOT_ID_PROP] = 'history-owner'
    space = SimpleNamespace(pin=True, node_tree=root, edit_tree=root, path=[SimpleNamespace(node_tree=root)], as_pointer=lambda: 101)
    area = SimpleNamespace(type='NODE_EDITOR', spaces=SimpleNamespace(active=space), as_pointer=lambda: 201)
    screens = _Screens([SimpleNamespace(name='Captured screen', areas=[area])])
    monkeypatch.setattr(history, 'bpy', SimpleNamespace(data=SimpleNamespace(
        screens=screens, node_groups=bpy.data.node_groups,
    ), app=SimpleNamespace(handlers=SimpleNamespace(
        undo_pre=[], redo_pre=[], undo_post=[], redo_post=[], load_pre=[],
    ))))
    monkeypatch.setattr(history._history, 'compiled_roots', {})
    monkeypatch.setattr(history._history, 'pending', ())
    monkeypatch.setattr(history._history, 'failed_compile', ())
    history.remember_compiled_root(root)
    try:
        yield root, other, space, area, screens
    finally:
        for tree, name in ((other, other_name), (root, root_name)):
            if bpy.data.node_groups.get(name) is tree:
                bpy.data.node_groups.remove(tree)


def test_history_restores_only_the_captured_empty_pin(pinned_history):
    """Consume captured identities once and restore the same live logical root."""
    root, _other, space, _area, _screens = pinned_history
    history._capture_history()
    assert history._history.pending == (('Captured screen', 201, 101, root.name, 'history-owner'),)
    space.node_tree = space.edit_tree = None
    space.path.clear()
    history._restore_history()
    assert space.node_tree is root
    assert history._history.pending == ()
    history._restore_history()
    assert space.node_tree is root


@pytest.mark.parametrize('change', ['screen', 'area', 'space', 'unpinned', 'occupied', 'nested', 'owner', 'duplicate', 'missing-root'])
def test_history_preserves_editors_when_capture_no_longer_matches(pinned_history, change):
    """Stale editor identities, changed ownership and occupied paths cannot be adopted."""
    root, other, space, area, screens = pinned_history
    history._capture_history()
    space.node_tree = space.edit_tree = None
    space.path.clear()
    if change == 'screen':
        screens.clear()
    elif change == 'area':
        area.as_pointer = lambda: 202
    elif change == 'space':
        space.as_pointer = lambda: 102
    elif change == 'unpinned':
        space.pin = False
    elif change == 'occupied':
        space.node_tree = other
    elif change == 'nested':
        space.path.append(SimpleNamespace(node_tree=other))
    elif change == 'owner':
        root[COMPOSITION_ROOT_ID_PROP] = 'changed-owner'
    elif change == 'duplicate':
        other[COMPOSITION_ROOT_ID_PROP] = root[COMPOSITION_ROOT_ID_PROP]
    elif change == 'missing-root':
        bpy.data.node_groups.remove(root)
    before = space.node_tree
    history._restore_history()
    assert space.node_tree is before
    assert history._history.pending == ()


@pytest.mark.parametrize('change', ['unpinned', 'nested', 'uncompiled', 'changed-owner'])
def test_history_ignores_ineligible_capture(pinned_history, change):
    """Capture only remembered, unmodified logical roots at their pinned base path."""
    root, _other, space, _area, _screens = pinned_history
    if change == 'unpinned':
        space.pin = False
    elif change == 'nested':
        space.path.append(SimpleNamespace(node_tree=root))
    elif change == 'uncompiled':
        history._history.compiled_roots.clear()
    elif change == 'changed-owner':
        root[COMPOSITION_ROOT_ID_PROP] = 'changed-owner'
    history._capture_history()
    assert history._history.pending == ()


def test_history_consumes_pending_before_reentrant_lookup(pinned_history, monkeypatch):
    """A history callback reentered during lookup cannot replay the captured rows."""
    root, _other, space, _area, screens = pinned_history
    history._capture_history()
    space.node_tree = space.edit_tree = None
    space.path.clear()
    lookup = screens.get
    calls = []

    def reentrant_lookup(name: str) -> SimpleNamespace | None:
        """Observe consumption before simulating nested callback dispatch."""
        calls.append(name)
        assert history._history.pending == ()
        history._restore_history()
        return lookup(name)

    monkeypatch.setattr(screens, 'get', reentrant_lookup)
    history._restore_history()
    assert calls == ['Captured screen']
    assert space.node_tree is root


def test_file_boundary_discards_roots_and_pending_paths(pinned_history):
    """Load invalidation prevents captured editor paths from leaking into a new file."""
    root, _other, space, _area, _screens = pinned_history
    history._capture_history()
    assert history._history.compiled_roots[root.name] == 'history-owner'
    assert history._history.pending
    history._clear_history()
    assert history._history.compiled_roots == {}
    assert history._history.pending == ()
    space.node_tree = space.edit_tree = None
    space.path.clear()
    history._restore_history()
    assert space.node_tree is None


@pytest.mark.parametrize('path_kind', ['empty', 'dead-root'])
def test_history_restores_cleared_native_base_path(pinned_history, path_kind):
    """Native Undo can retain one path entry whose tree pointer was cleared."""
    root, _other, space, _area, _screens = pinned_history
    history._capture_history()
    space.node_tree = space.edit_tree = None
    space.path[:] = [] if path_kind == 'empty' else [SimpleNamespace(node_tree=None)]
    history._restore_history()
    assert space.node_tree is root


@pytest.mark.parametrize('change', [None, 'screen', 'area', 'space', 'unpinned', 'occupied',
                                    'live-path', 'nested-dead', 'owner', 'duplicate', 'missing-root'])
def test_failed_compile_recovers_only_unchanged_empty_editor(pinned_history, change):
    """A pre-publication snapshot is checked both before and after the next Undo."""
    root, other, space, area, screens = pinned_history
    rows = history.capture_compile_history(root)
    assert rows
    space.node_tree = space.edit_tree = None
    space.path[:] = [SimpleNamespace(node_tree=None)]
    history.remember_failed_compile(rows)
    if change == 'screen':
        screens.clear()
    elif change == 'area':
        area.as_pointer = lambda: 202
    elif change == 'space':
        space.as_pointer = lambda: 102
    elif change == 'unpinned':
        space.pin = False
    elif change == 'occupied':
        space.node_tree = other
    elif change == 'live-path':
        space.path[0].node_tree = other
    elif change == 'nested-dead':
        space.path.append(SimpleNamespace(node_tree=None))
    elif change == 'owner':
        root[COMPOSITION_ROOT_ID_PROP] = 'replacement'
    elif change == 'duplicate':
        other[COMPOSITION_ROOT_ID_PROP] = 'history-owner'
    elif change == 'missing-root':
        bpy.data.node_groups.remove(root)
    history._capture_history()
    assert history._history.failed_compile == ()
    if change is not None:
        # Even if Undo clears a newly occupied path, rejected rows stay rejected.
        space.node_tree = space.edit_tree = None
        space.path.clear()
    history._restore_history()
    assert space.node_tree is (root if change is None else None)
    space.node_tree = None
    history._capture_history()
    history._restore_history()
    assert space.node_tree is None


@pytest.mark.parametrize('boundary', ['compile', 'redo', 'load', 'unregister'])
def test_failed_compile_snapshot_expires_at_boundaries(pinned_history, boundary):
    """Recovery belongs to one failed invocation and cannot cross lifecycle boundaries."""
    root, _other, space, _area, _screens = pinned_history
    rows = history.capture_compile_history(root)
    history.remember_failed_compile(rows)
    space.node_tree = space.edit_tree = None
    space.path[:] = [SimpleNamespace(node_tree=None)]
    if boundary == 'compile':
        assert history.capture_compile_history(None) == ()
    elif boundary == 'redo':
        history._capture_redo_history()
    elif boundary == 'load':
        history._clear_history()
    else:
        history.unregister_history_handlers()
    assert history._history.failed_compile == ()
    history._capture_history()
    history._restore_history()
    assert space.node_tree is None


def test_failed_first_compile_captures_unremembered_root(pinned_history):
    """The first durable compile failure also retains the original pinned target."""
    root, _other, space, _area, _screens = pinned_history
    history._history.compiled_roots.clear()
    rows = history.capture_compile_history(root)
    assert len(rows) == 1
    space.node_tree = space.edit_tree = None
    space.path[:] = [SimpleNamespace(node_tree=None)]
    history.remember_failed_compile(rows)
    history._capture_history()
    history._restore_history()
    assert space.node_tree is root


@pytest.mark.parametrize('replace_path', [False, True])
def test_failed_compile_matches_exact_live_path_before_undo(pinned_history, replace_path):
    """A failed remap may leave live candidate pointers which Undo subsequently clears."""
    root, candidate, space, _area, _screens = pinned_history
    rows = history.capture_compile_history(root)
    space.node_tree = space.edit_tree = candidate
    space.path[:] = [SimpleNamespace(node_tree=candidate)]
    history.remember_failed_compile(rows)
    if replace_path:
        space.node_tree = space.edit_tree = root
        space.path[0].node_tree = root
        # A different unremembered root would otherwise be picked up as live history.
        history._history.compiled_roots.clear()
    history._capture_history()
    space.node_tree = space.edit_tree = None
    space.path[:] = [SimpleNamespace(node_tree=None)]
    history._restore_history()
    assert space.node_tree is (None if replace_path else root)
