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
    space = SimpleNamespace(pin=True, node_tree=root, edit_tree=root, path=[root], as_pointer=lambda: 101)
    area = SimpleNamespace(type='NODE_EDITOR', spaces=SimpleNamespace(active=space), as_pointer=lambda: 201)
    screens = _Screens([SimpleNamespace(name='Captured screen', areas=[area])])
    monkeypatch.setattr(history, 'bpy', SimpleNamespace(data=SimpleNamespace(
        screens=screens, node_groups=bpy.data.node_groups,
    )))
    monkeypatch.setattr(history, '_compiled_roots', {})
    monkeypatch.setattr(history, '_pending', ())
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
    assert history._pending == (('Captured screen', 201, 101, root.name, 'history-owner'),)
    space.node_tree = space.edit_tree = None
    space.path.clear()
    history._restore_history()
    assert space.node_tree is root
    assert history._pending == ()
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
        space.path.append(other)
    elif change == 'owner':
        root[COMPOSITION_ROOT_ID_PROP] = 'changed-owner'
    elif change == 'duplicate':
        other[COMPOSITION_ROOT_ID_PROP] = root[COMPOSITION_ROOT_ID_PROP]
    elif change == 'missing-root':
        bpy.data.node_groups.remove(root)
    before = space.node_tree
    history._restore_history()
    assert space.node_tree is before
    assert history._pending == ()


@pytest.mark.parametrize('change', ['unpinned', 'nested', 'uncompiled', 'changed-owner'])
def test_history_ignores_ineligible_capture(pinned_history, change):
    """Capture only remembered, unmodified logical roots at their pinned base path."""
    root, _other, space, _area, _screens = pinned_history
    if change == 'unpinned':
        space.pin = False
    elif change == 'nested':
        space.path.append(root)
    elif change == 'uncompiled':
        history._compiled_roots.clear()
    elif change == 'changed-owner':
        root[COMPOSITION_ROOT_ID_PROP] = 'changed-owner'
    history._capture_history()
    assert history._pending == ()
