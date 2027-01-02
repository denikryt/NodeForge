"""Text Editor ordinary compile entrypoint with native target and source resolution."""
from types import SimpleNamespace

import bpy
import pytest

from NodeForge.workflow import compiler
from NodeForge import ui
from NodeForge.core.errors import CompileError, InternalCompilerError
from NodeForge.ui import operators_compile
from NodeForge.ui import properties as ui_properties
from NodeForge.core.compiler_identities import TEXT_MODULE_CONTEXT_PROP


@pytest.fixture
def text_editor():
    """Expose a fresh selected mesh and unsaved Text in an actual Text Editor."""
    owns = not hasattr(bpy.types.Scene, 'nf_ui')
    if owns:
        ui.register()
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    prior_type, prior_ui = area.type, area.ui_type
    object_ = bpy.data.objects.new('Text Compile Object', bpy.data.meshes.new('Text Compile Mesh'))
    bpy.context.collection.objects.link(object_)
    object_.select_set(True)
    bpy.context.view_layer.objects.active = object_
    area.type = 'TEXT_EDITOR'
    text = bpy.data.texts.new('Unsaved')
    area.spaces.active.text = text
    try:
        yield area, object_, text
    finally:
        area.type = prior_type
        area.ui_type = prior_ui
        bpy.data.texts.remove(text)
        bpy.data.objects.remove(object_, do_unlink=True)
        if owns:
            ui.unregister()


def test_compile_from_text_without_gn_editor_and_completion(text_editor):
    """Header/shortcut operator compiles unsaved Text and reuses the same modifier."""
    area, owner, text = text_editor
    assert 'text_block' not in ui_properties.NF_Properties.bl_rna.properties
    text.from_string('x = cube(1)')
    for enabled in (False, True):
        bpy.context.window_manager.nodeforge_assist_enabled = enabled
        with bpy.context.temp_override(area=area):
            assert bpy.ops.nf.compile_expression() == {'FINISHED'}
        assert len(owner.modifiers) == 1
        assert any(node.bl_idname == 'GeometryNodeMeshCube' for node in owner.modifiers.active.node_group.nodes)
        assert TEXT_MODULE_CONTEXT_PROP in text
    bpy.context.window_manager.nodeforge_assist_enabled = False


def test_blank_text_and_invalid_script_create_nothing(text_editor):
    """Missing, blank and semantic-error inputs cause no native target or UUID writes."""
    area, owner, text = text_editor
    for source in ('', 'x = nonexistent()'):
        text.from_string(source)
        with bpy.context.temp_override(area=area), pytest.raises(RuntimeError):
            bpy.ops.nf.compile_expression()
        assert not owner.modifiers and TEXT_MODULE_CONTEXT_PROP not in text
    area.spaces.active.text = None
    with bpy.context.temp_override(area=area), pytest.raises(RuntimeError):
        bpy.ops.nf.compile_expression()
    assert not owner.modifiers

@pytest.mark.parametrize(
    'phase,error_type,expected_status,logged',
    [
        ('prepare', CompileError, 'CANCELLED', False),
        ('prepare', InternalCompilerError, 'CANCELLED', True),
        ('prepare', RuntimeError, 'CANCELLED', True),
        ('publish', InternalCompilerError, 'FINISHED', True),
    ],
)
def test_compile_failure_reports_and_logs_original_exception(
        text_editor, monkeypatch, caplog, phase, error_type, expected_status, logged):
    """Report normal diagnostics quietly and retain tracebacks and Undo for internal failures."""
    area, owner, text = text_editor
    text.from_string('x = cube(1)')
    error = error_type('injected compilation failure')

    def fail(*args, **kwargs):
        raise error

    entrypoint = 'prepare_direct_source' if phase == 'prepare' else 'publish_prepared_source'
    monkeypatch.setattr(compiler, entrypoint, fail)
    reports = []
    operator = SimpleNamespace(expression='', report=lambda severity, message: reports.append((severity, message)))
    with bpy.context.temp_override(area=area):
        result = operators_compile.NF_OT_compile_expression.execute(operator, bpy.context)
    assert result == {expected_status}
    assert reports == [({'ERROR'}, str(error))]
    assert bool(owner.modifiers) == (phase == 'publish')
    records = [record for record in caplog.records if record.name == operators_compile.__name__]
    if logged:
        assert len(records) == 1
        assert records[0].exc_info == (error_type, error, error.__traceback__)
        assert 'injected compilation failure' in caplog.text
    else:
        assert not records


def test_unexpected_error_before_outcome_is_logged(text_editor, monkeypatch, caplog):
    """Failures before the compile service retain the same report and cancellation contract."""
    area, owner, _text = text_editor
    error = RuntimeError('injected source capture failure')

    def fail(context):
        raise error

    monkeypatch.setattr(operators_compile, 'capture_editor_source', fail)
    reports = []
    operator = SimpleNamespace(expression='', report=lambda severity, message: reports.append((severity, message)))
    with bpy.context.temp_override(area=area):
        assert operators_compile.NF_OT_compile_expression.execute(operator, bpy.context) == {'CANCELLED'}
    assert not owner.modifiers
    assert reports == [({'ERROR'}, str(error))]
    records = [record for record in caplog.records if record.name == operators_compile.__name__]
    assert len(records) == 1
    assert records[0].exc_info == (type(error), error, error.__traceback__)
