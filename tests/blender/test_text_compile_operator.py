"""Text Editor ordinary compile entrypoint with native target and source resolution."""
import bpy
import pytest

from NodeForge import ui
from NodeForge.ui import properties as ui_properties
from NodeForge.compiler_identities import TEXT_MODULE_CONTEXT_PROP


@pytest.fixture
def text_editor():
    """Expose a fresh selected mesh and unsaved Text in an actual Text Editor."""
    owns = not hasattr(bpy.types.Scene, 'gn_script_mvp')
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
    assert 'text_block' not in ui_properties.GNSCRIPT_MVP_Properties.bl_rna.properties
    text.from_string('x = cube(1)')
    for enabled in (False, True):
        bpy.context.window_manager.nodeforge_assist_enabled = enabled
        with bpy.context.temp_override(area=area):
            assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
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
            bpy.ops.gn_script_mvp.compile_expression()
        assert not owner.modifiers and TEXT_MODULE_CONTEXT_PROP not in text
    area.spaces.active.text = None
    with bpy.context.temp_override(area=area), pytest.raises(RuntimeError):
        bpy.ops.gn_script_mvp.compile_expression()
    assert not owner.modifiers
