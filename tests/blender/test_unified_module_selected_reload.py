"""Selected MODULE_DEF source Reload preserves canonical owners and physical datablocks."""

from helpers import *

from NodeForge.blender.group_authority import detach_selected_source_owner
from NodeForge.core.compiler_identities import parse_module_definition_function_id
from NodeForge.semantic.function_instances import (
    FUNCTION_DEFINITION_OWNER_PROP, FUNCTION_INSTANCE_KEY_PROP, module_definition_owner_scope,
)


_CONTEXT = 'selected-module-reload-context'
_SOURCE = '''def inc(x: Float) -> Float:
    return x + 1

a = inc(1)
b = inc(2, __unique__=True)
c = inc(3, __unique__=True)
'''


def _materialized(source=_SOURCE):
    """Return one shared and two unique instances in one existing target tree."""
    target = bpy.data.node_groups.new('NFTest-selected-module-root', 'GeometryNodeTree')
    target = compile_root(source, target, module_context=_CONTEXT).published_tree
    nodes = [node for node in target.nodes if node.bl_idname == 'GeometryNodeGroup']
    groups = [node.node_tree for node in nodes]
    assert len(groups) == 3 and len({group.as_pointer() for group in groups}) == 3
    return target, groups


def _identity(group):
    """Capture complete canonical owner fields for before/after verification."""
    fid = parse_module_definition_function_id(group['nodeforge_module_definition'])
    key = str(group.get(FUNCTION_INSTANCE_KEY_PROP) or '')
    assert group.get(FUNCTION_DEFINITION_OWNER_PROP) == fid.stable_key()
    return fid, key, module_definition_owner_scope(fid, instance_key=key), group.as_pointer()


def test_selected_module_unique_reload_preserves_all_instances():
    """Reload a unique instance without changing another unique or shared owner."""
    _target, (shared, first, second) = _materialized()
    original = [_identity(group) for group in (shared, first, second)]
    assert original[0][1] == ''
    assert len(original[1][1]) == len(original[2][1]) == 32
    assert original[1][1] != original[2][1]

    # Both the equivalent/no-op path and a changed definition retain identity.
    assert compiler.update_library_catalog_group(first, source=_SOURCE, module_context=_CONTEXT) is first
    assert _identity(first) == original[1]
    updated = _SOURCE.replace('x + 1', 'x + 4')
    first = compiler.update_library_catalog_group(first, source=updated, module_context=_CONTEXT)
    assert first.as_pointer() != original[1][-1]
    original[1] = (*original[1][:-1], first.as_pointer())
    assert [_identity(group) for group in (shared, first, second)] == original


def test_selected_module_copy_collision_and_explicit_detach():
    """Copied metadata blocks Selected Reload before detachment and remains independent."""
    _target, (shared, first, second) = _materialized()
    copied = first.copy()
    before = [_identity(group) for group in (shared, first, second)]
    copied_pointer = copied.as_pointer()
    with pytest.raises(CompileError, match='Duplicate authoritative source owners'):
        first = compiler.update_library_catalog_group(first, source=_SOURCE, module_context=_CONTEXT)
    assert [_identity(group) for group in (shared, first, second)] == before
    detach_selected_source_owner(copied)
    assert copied.as_pointer() == copied_pointer
    assert copied.get(FUNCTION_DEFINITION_OWNER_PROP) is None
    assert compiler.update_library_catalog_group(first, source=_SOURCE, module_context=_CONTEXT) is first
    with pytest.raises(CompileError, match='metadata is incomplete|detached'):
        copied = compiler.update_library_catalog_group(copied, source=_SOURCE, module_context=_CONTEXT)
    assert [_identity(group) for group in (shared, first, second)] == before


def test_selected_module_reload_fails_when_source_disappears_or_changes_signature():
    """Missing declaration, invalid context and type change leave selected group intact."""
    _target, (_shared, first, _second) = _materialized()
    before = _identity(first)
    with pytest.raises(CompileError, match='no longer declares'):
        first = compiler.update_library_catalog_group(first, source='def other(x: Float) -> Float:\n    return x',
                                              module_context=_CONTEXT)
    with pytest.raises(CompileError, match='original module context'):
        first = compiler.update_library_catalog_group(first, source=_SOURCE, module_context='wrong')
    with pytest.raises(CompileError, match='incompatible|conflicts'):
        first = compiler.update_library_catalog_group(first, source=_SOURCE.replace('x: Float', 'x: Int'),
                                              module_context=_CONTEXT)
    assert _identity(first) == before


def test_module_selected_reload_persists_identity_after_save_reopen(tmp_path):
    """A saved unique owner remains selected-reloadable with explicit source context."""
    _target, (shared, first, second) = _materialized()
    identities = [_identity(group) for group in (shared, first, second)]
    names = [group.name for group in (shared, first, second)]
    filename = str(tmp_path / 'selected-module-reload.blend')
    bpy.ops.wm.save_as_mainfile(filepath=filename)
    bpy.ops.wm.open_mainfile(filepath=filename)
    groups = [bpy.data.node_groups[name] for name in names]
    assert [group.get(FUNCTION_INSTANCE_KEY_PROP) for group in groups] == [item[1] for item in identities]
    target = groups[1]
    pointer = target.as_pointer()
    assert compiler.update_library_catalog_group(target, source=_SOURCE, module_context=_CONTEXT) is target
    assert target.as_pointer() == pointer
    assert target.get(FUNCTION_DEFINITION_OWNER_PROP) == identities[1][0].stable_key()


def test_selected_module_reload_rolls_back_before_backend_commit():
    """A cutover failure restores the existing body and canonical metadata."""
    from NodeForge.blender import group_backend
    _target, (_shared, first, _second) = _materialized()
    previous = _identity(first)
    nodes_before = [(node.bl_idname, node.name) for node in first.nodes]
    source_before = str(first['nodeforge_library_source'])
    try:
        original_complete_working = group_backend.BlenderGroupBuildTransaction.complete_working
        def fail_complete_working(*args, **kwargs):
            raise RuntimeError("Injected NodeForge cutover failure")
        group_backend.BlenderGroupBuildTransaction.complete_working = fail_complete_working
        with pytest.raises(Exception, match='[Ff]ault|[Ii]njected|[Cc]utover|[Ff]ail'):
            first = compiler.update_library_catalog_group(
                first, source=_SOURCE.replace('x + 1', 'x + 15'), module_context=_CONTEXT,
            )
    finally:
        group_backend.BlenderGroupBuildTransaction.complete_working = original_complete_working
    assert _identity(first) == previous
    assert [(node.bl_idname, node.name) for node in first.nodes] == nodes_before
    assert str(first['nodeforge_library_source']) == source_before


def test_selected_module_reload_resolves_exact_local_source(tmp_path, monkeypatch):
    """Standalone Local Add and selected Reload share canonical file identity."""
    from NodeForge.environment import local_sources
    from NodeForge.core.source_catalog import _path_key
    folder = tmp_path / 'local'
    folder.mkdir()
    path = folder / 'tools.nf'
    original = 'def alpha(x: Float) -> Float:\n    return x + 1\n'
    path.write_text(original, encoding='utf-8')
    monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((folder,), ()))
    group, modifier = compiler.create_selected_library_group_auto('local', _path_key(path))
    assert not modifier
    pointer = group.as_pointer()
    assert compiler.update_library_catalog_group(group) is group
    path.write_text(original.replace('+ 1', '+ 8'), encoding='utf-8')
    group = compiler.update_library_catalog_group(group)
    assert group.as_pointer() != pointer
    pointer = group.as_pointer()
    assert 'x + 8' in str(group.get('nodeforge_library_source') or '')
    path.unlink()
    with pytest.raises(CompileError, match='unavailable|no longer'):
        group = compiler.update_library_catalog_group(group)
    assert group.as_pointer() == pointer


def test_reload_does_not_recover_missing_annotation_from_saved_identity():
    """Selected Reload cannot use its serialized parameter types as source defaults."""
    _target, (_shared, selected, _second) = _materialized()
    before = _identity(selected)
    old_source = str(selected['nodeforge_library_source'])
    with pytest.raises(CompileError, match='requires an explicit type annotation'):
        selected = compiler.update_library_catalog_group(
            selected, source=_SOURCE.replace('x: Float', 'x'), module_context=_CONTEXT,
        )
    assert _identity(selected) == before
    assert str(selected['nodeforge_library_source']) == old_source


@pytest.mark.parametrize('binding', ['unique', 'duplicate', 'missing', 'non-text'])
def test_selected_module_reload_reads_only_unique_live_text(binding):
    """Live bindings select by stored Text identity, never by display name."""
    from NodeForge.core.compiler_identities import TEXT_MODULE_CONTEXT_PROP

    text = bpy.data.texts.new('NFTest-selected-text')
    duplicate = None
    try:
        text.write(_SOURCE)
        context = compiler.ensure_source_text_context(text)
        if binding == 'non-text':
            context = 'not-a-text-origin'
            text[TEXT_MODULE_CONTEXT_PROP] = context
        target = bpy.data.node_groups.new('NFTest-selected-text-root', 'GeometryNodeTree')
        target = compile_root(_SOURCE, target, module_context=context).published_tree
        selected = next(node.node_tree for node in target.nodes if node.bl_idname == 'GeometryNodeGroup')
        before = _identity(selected)
        previous_source = str(selected['nodeforge_library_source'])
        updated = _SOURCE.replace('x + 1', 'x + 7')
        text.clear()
        text.write(updated)
        if binding == 'unique':
            text.name = 'NFTest-renamed-live-text'
            selected = compiler.update_library_catalog_group(selected)
            assert 'x + 7' in str(selected['nodeforge_library_source'])
            assert _identity(selected)[:-1] == before[:-1]
            return
        if binding == 'duplicate':
            duplicate = bpy.data.texts.new('NFTest-duplicate-text')
            duplicate[TEXT_MODULE_CONTEXT_PROP] = context
            duplicate.write(updated)
        elif binding == 'missing':
            bpy.data.texts.remove(text)
            text = None
        with pytest.raises(CompileError) as error:
            compiler.update_library_catalog_group(selected)
        assert str(error.value) == ('Selected source has no unique live Text binding; '
                                    'supply new source with its original module context')
        assert _identity(selected) == before
        assert str(selected['nodeforge_library_source']) == previous_source
    finally:
        if duplicate is not None:
            bpy.data.texts.remove(duplicate)
        if text is not None:
            bpy.data.texts.remove(text)


def test_selected_module_metadata_failure_preserves_all_authorities_and_users(monkeypatch):
    """A finalization failure leaves the selected source and all external instances untouched."""
    from NodeForge.blender import function_materializer

    target, groups = _materialized()
    shared, first, second = groups
    before = [_identity(group) for group in groups]
    sources = [str(group['nodeforge_library_source']) for group in groups]
    users = [node.node_tree.as_pointer() for node in target.nodes if node.bl_idname == 'GeometryNodeGroup']
    all_groups = {group.as_pointer() for group in bpy.data.node_groups}
    original = function_materializer.stamp_function_metadata
    failure = RuntimeError('selected module metadata failure')
    stamped = []

    def fail(group, **kwargs):
        """Fail after metadata stamping inside the existing backend finalization callback."""
        original(group, **kwargs)
        stamped.append(group.as_pointer())
        raise failure

    monkeypatch.setattr(function_materializer, 'stamp_function_metadata', fail)
    with pytest.raises(RuntimeError) as caught:
        compiler.update_library_catalog_group(first, source=_SOURCE.replace('x + 1', 'x + 17'), module_context=_CONTEXT)
    assert caught.value is failure and len(stamped) == 1
    assert [_identity(group) for group in (shared, first, second)] == before
    assert [str(group['nodeforge_library_source']) for group in groups] == sources
    assert [node.node_tree.as_pointer() for node in target.nodes if node.bl_idname == 'GeometryNodeGroup'] == users
    assert {group.as_pointer() for group in bpy.data.node_groups} == all_groups


@pytest.mark.parametrize('failure', ['owner', 'duplicate'])
def test_selected_authority_rejects_before_source_capture(monkeypatch, failure):
    """Invalid physical authority must fail before a session can read any revision."""
    from NodeForge.semantic.source_callable_session import SourceCallableSession

    _target, (_shared, selected, _second) = _materialized()
    copied = None
    if failure == 'owner':
        selected[FUNCTION_DEFINITION_OWNER_PROP] = 'foreign-owner'
        message = 'Selected MODULE_DEF metadata is incomplete, detached or inconsistent'
    else:
        copied = selected.copy()
        message = 'Duplicate authoritative source owners'
    before = tuple(group.as_pointer() for group in bpy.data.node_groups)
    source = str(selected['nodeforge_library_source'])

    def forbidden_capture(*args, **kwargs):
        """Fail if source capture is reached before authority rejection."""
        pytest.fail('Source capture must follow unique authority validation')

    monkeypatch.setattr(SourceCallableSession, 'snapshot_for_selected_definition', forbidden_capture)
    try:
        with pytest.raises(CompileError, match=message):
            compiler.update_library_catalog_group(selected, source=_SOURCE, module_context=_CONTEXT)
        assert tuple(group.as_pointer() for group in bpy.data.node_groups) == before
        assert str(selected['nodeforge_library_source']) == source
    finally:
        if copied is not None:
            bpy.data.node_groups.remove(copied)
