"""Catalog and file opening preserve independent Text contents and native save behavior."""
from pathlib import Path

import bpy
import pytest

from NodeForge.environment import catalog, local_sources
from NodeForge import ui
from NodeForge.workflow import source_workflow as wf
from NodeForge.core.errors import CompileError


@pytest.fixture
def editor():
    """Provide a real visible Text area and restore the entire editor on exit."""
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    old_type, old_ui = area.type, area.ui_type
    old_texts = {text.as_pointer() for text in bpy.data.texts}
    area.type = 'TEXT_EDITOR'
    old = bpy.data.texts.new('Previous buffer')
    old.write('original')
    area.spaces.active.text = old
    try:
        yield area, old
    finally:
        area.type = old_type
        area.ui_type = old_ui
        for text in list(bpy.data.texts):
            if text.as_pointer() not in old_texts:
                bpy.data.texts.remove(text)


def test_managed_file_reuses_dirty_text_and_native_save(editor, tmp_path, monkeypatch):
    """Managed Local opens file-backed Text, reuses dirty changes and writes via native Save."""
    area, previous = editor
    path = tmp_path / 'managed.nf'
    path.write_text('x = cube(1)', encoding='utf-8')
    monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((tmp_path,), ()))
    monkeypatch.setattr(local_sources, 'ensure_local_catalog_dir', lambda: tmp_path)
    with bpy.context.temp_override(area=area):
        text = wf.open_catalog_script(bpy.context, 'local', str(path))
        assert text.filepath == str(path) and not text.is_in_memory
        assert text.name == 'managed' and area.spaces.active.is_syntax_highlight_supported()
        assert text.current_line_index == 0 and area.spaces.active.top == 0
        assert text.as_string() == 'x = cube(1)' and not text.use_module
        text.clear()
        text.write('x = cube(2)')
        position = (text.current_line_index, text.current_character)
        assert wf.open_catalog_script(bpy.context, 'local', str(path)) == text
        assert text.as_string() == 'x = cube(2)' and path.read_text() == 'x = cube(1)'
        assert (text.current_line_index, text.current_character) == position
        assert bpy.ops.text.save() == {'FINISHED'}
    assert path.read_text() == 'x = cube(2)'
    assert previous.as_string() == 'original'


def test_linked_open_is_internal_and_save_as_does_not_overwrite(editor, tmp_path, monkeypatch):
    """Linked Local is an internal copy; native Save As writes only the chosen destination."""
    area, previous = editor
    managed = tmp_path / 'managed'
    managed.mkdir()
    linked = tmp_path / 'linked'
    linked.mkdir()
    path = linked / 'script.nf'
    path.write_text('invalid arbitrary DSL', encoding='utf-8')
    monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((managed, linked), ()))
    monkeypatch.setattr(local_sources, 'ensure_local_catalog_dir', lambda: managed)
    with bpy.context.temp_override(area=area):
        text = wf.open_catalog_script(bpy.context, 'local', str(path))
        assert text.is_in_memory and not text.filepath and text.use_fake_user
        text.clear()
        text.write('changed')
        dest = tmp_path / 'copy.nf'
        assert bpy.ops.text.save_as(filepath=str(dest)) == {'FINISHED'}
        assert dest.read_text() == 'changed'
    assert path.read_text() == 'invalid arbitrary DSL'
    assert previous.as_string() == 'original'


def test_duplicate_invalid_and_missing_open_preserve_display(editor, tmp_path):
    """Invalid paths and ambiguous Text matches never replace the visible buffer."""
    area, previous = editor
    path = tmp_path / 'script.nf'
    path.write_text('x = cube(1)', encoding='utf-8')
    for _ in range(2):
        bpy.data.texts.load(str(path), internal=False)
    invalid = tmp_path / 'invalid.nf'
    invalid.write_bytes(b'\xff')
    wrong = tmp_path / 'wrong.py'
    wrong.write_text('print("no execution")')
    with bpy.context.temp_override(area=area):
        for candidate in (path, invalid, wrong, tmp_path / 'missing.nf'):
            before = {text.as_pointer() for text in bpy.data.texts}
            with pytest.raises(CompileError):
                wf.open_file_script(bpy.context, candidate)
            assert area.spaces.active.text == previous
            assert {text.as_pointer() for text in bpy.data.texts} == before
    assert previous.as_string() == 'original'


def test_gn_open_reveals_in_unique_text_area(editor):
    """GN opening targets the existing visible Text area, not its own base editor."""
    area, old = editor
    gn = next(a for a in bpy.context.screen.areas if a != area and a.type not in {'TOPBAR','STATUSBAR'})
    previous_type, previous_ui = gn.type, gn.ui_type
    gn.type = 'NODE_EDITOR'
    gn.ui_type = 'GeometryNodeTree'
    try:
        with bpy.context.temp_override(area=gn):
            text = wf.open_internal_script(bpy.context, 'recovered.nf', 'x = cube(1)')
        assert gn.type == 'NODE_EDITOR' and area.spaces.active.text == text
        assert old.as_string() == 'original'
    finally:
        gn.type = previous_type
        gn.ui_type = previous_ui


def test_nf_operator_uses_registered_filter_and_preserves_native(editor, tmp_path):
    """The dedicated .nf operator is registered separately from native Python Open."""
    area, old = editor
    path = tmp_path / 'file.nf'
    path.write_text('x = cube(1)', encoding='utf-8')
    owns = not hasattr(bpy.types.Scene, 'nf_ui')
    if owns:
        ui.register()
    try:
        with bpy.context.temp_override(area=area):
            assert bpy.ops.nf.open_nf_file(filepath=str(path)) == {'FINISHED'}
        assert area.spaces.active.text.as_string() == 'x = cube(1)'
        assert bpy.ops.nf.open_nf_file.get_rna_type().properties['filter_glob'].default == '*.nf'
        assert bpy.ops.text.open.get_rna_type()
    finally:
        if owns:
            ui.unregister()


def test_gn_without_text_converts_invoking_area_after_load(editor, tmp_path):
    """A GN editor is converted only after a successful file read."""
    area, previous = editor
    area.type = 'NODE_EDITOR'
    area.ui_type = 'GeometryNodeTree'
    with bpy.context.temp_override(area=area):
        with pytest.raises(CompileError):
            wf.open_file_script(bpy.context, tmp_path / 'missing.nf')
        assert area.type == 'NODE_EDITOR'
        path = tmp_path / 'valid.nf'
        path.write_text('x = cube(1)')
        opened = wf.open_file_script(bpy.context, path)
        assert area.type == 'TEXT_EDITOR' and area.spaces.active.text == opened
    assert previous.as_string() == 'original'


def test_reveal_failure_removes_only_new_text(editor, monkeypatch):
    """A failed reveal preserves prior Text IDs and contents."""
    area, previous = editor
    before = {text.as_pointer() for text in bpy.data.texts}
    def fail(*_args, **_kwargs):
        """Inject reveal failure after new Text creation."""
        raise RuntimeError('injected reveal failure')
    monkeypatch.setattr(wf, 'reveal_text', fail)
    with bpy.context.temp_override(area=area):
        with pytest.raises(RuntimeError, match='injected'):
            wf.open_internal_script(bpy.context, 'new.nf', 'source')
    assert {text.as_pointer() for text in bpy.data.texts} == before
    assert area.spaces.active.text == previous and previous.as_string() == 'original'


@pytest.mark.parametrize('legacy_scratch', [False, True])
def test_selected_group_source_recovery_opens_new_text_without_rebinding(editor, legacy_scratch):
    """Load Script creates an independent Text and leaves the original source identity intact."""
    from NodeForge.blender.storage import _store_group_source
    from NodeForge.workflow.compiler import ensure_source_text_context
    from NodeForge.core.compiler_identities import TEXT_MODULE_CONTEXT_PROP
    area, previous = editor
    assert bpy.data.texts.get('NodeForge_Current') is None
    if legacy_scratch:
        previous.name = 'NodeForge_Current'
    identity = ensure_source_text_context(previous)
    gn = next(a for a in bpy.context.screen.areas if a != area and a.type not in {'TOPBAR', 'STATUSBAR'})
    old_type, old_ui = gn.type, gn.ui_type
    root = bpy.data.node_groups.new('Recovered root', 'GeometryNodeTree')
    group = bpy.data.node_groups.new('Recovered function', 'GeometryNodeTree')
    source = 'def recovered() -> Geometry:\n    # ' + 'long source ' * 200 + '\n    return cube(1)'
    _store_group_source(group, source)
    assert group.description.endswith('...')
    node = root.nodes.new('GeometryNodeGroup')
    node.node_tree = group
    node.select = True
    root.nodes.active = node
    owns = not hasattr(bpy.types.Scene, 'nf_ui')
    if owns:
        ui.register()
    gn.type = 'NODE_EDITOR'
    gn.ui_type = 'GeometryNodeTree'
    gn.spaces.active.node_tree = root
    gn.spaces.active.pin = True
    try:
        with bpy.context.temp_override(area=gn):
            assert bpy.ops.nf.load_selected_group_source() == {'FINISHED'}
        recovered = area.spaces.active.text
        assert recovered != previous and recovered.is_in_memory
        assert recovered.as_string() == source
        assert TEXT_MODULE_CONTEXT_PROP not in recovered
        assert group["nf_source"] == source
        assert previous.as_string() == 'original'
        assert previous[TEXT_MODULE_CONTEXT_PROP] == identity
        assert bpy.data.texts.get('NodeForge_Current') == (previous if legacy_scratch else None)
    finally:
        gn.spaces.active.pin = False
        gn.type = old_type
        gn.ui_type = old_ui
        bpy.data.node_groups.remove(root)
        bpy.data.node_groups.remove(group)
        if owns:
            ui.unregister()



def test_new_internal_script_starts_at_top_and_has_native_highlighting(editor):
    """Writing a long source must not reveal its final line at the top."""
    area, previous = editor
    source = 'x = cube(1)\n' * 100
    with bpy.context.temp_override(area=area):
        first = wf.open_internal_script(bpy.context, 'airship.nf', source)
        second = wf.open_internal_script(bpy.context, 'airship.nf', source)
    assert first.name == 'airship' and second.name == 'airship.001'
    assert second.as_string() == source and not second.filepath
    assert second.current_line_index == second.current_character == 0
    assert area.spaces.active.top == 0 and area.spaces.active.is_syntax_highlight_supported()
    assert previous.as_string() == 'original'


def test_nf_save_as_delegates_to_native_file_binding(editor, tmp_path):
    """Save As appends .nf, binds the Text to disk and allows subsequent native Save."""
    area, _previous = editor
    owns = not hasattr(bpy.types.Scene, 'nf_ui')
    if owns:
        ui.register()
    try:
        with bpy.context.temp_override(area=area):
            text = wf.open_internal_script(bpy.context, 'airship.nf', 'x = cube(1)')
            dest = tmp_path / 'saved.nf'
            assert bpy.ops.nf.save_nf_file(filepath=str(dest.with_suffix(''))) == {'FINISHED'}
            assert text.filepath == str(dest) and not text.is_in_memory
            assert dest.read_text() == 'x = cube(1)'
            assert area.spaces.active.is_syntax_highlight_supported()
            text.clear()
            text.write('x = cube(2)')
            assert bpy.ops.text.save() == {'FINISHED'}
        assert dest.read_text() == 'x = cube(2)'
        assert bpy.ops.nf.save_nf_file.get_rna_type().properties['filter_glob'].default == '*.nf'
    finally:
        if owns:
            ui.unregister()
