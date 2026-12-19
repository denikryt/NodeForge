"""Real Node Editor operator checks for Rev5 selected-source/root eligibility."""

import bpy
import pytest

from NodeForge import ui
from NodeForge.ui import operators_compile as ui_operators_compile
from NodeForge.ui import panels as ui_panels
from NodeForge.ui import registration as ui_registration
from NodeForge.blender import group_backend, root_update


@pytest.fixture
def root_editor():
    """Provide a registered addon with a real UI area and editable root."""
    registered_here = not hasattr(bpy.types.Scene, 'gn_script_mvp')
    if registered_here:
        ui.register()
    area = next(area for area in bpy.context.screen.areas if area.type == 'VIEW_3D')
    previous = area.type
    obj = bpy.data.objects.new('NFR5UI_mesh_obj', bpy.data.meshes.new('NFR5UI_mesh'))
    bpy.context.collection.objects.link(obj)
    for selected in bpy.context.selected_objects:
        selected.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    root = bpy.data.node_groups.new('NFR5UI_root', 'GeometryNodeTree')
    modifier = obj.modifiers.new('Geometry', 'NODES')
    modifier.node_group = root
    area.type = 'NODE_EDITOR'
    area.ui_type = 'GeometryNodeTree'
    area.spaces.active.node_tree = root
    text = bpy.data.texts.new('NFR5UI_a.nf')
    text_area = next(candidate for candidate in bpy.context.screen.areas
                     if candidate != area and candidate.type not in {'TOPBAR', 'STATUSBAR'})
    old_text_type, old_text_ui = text_area.type, text_area.ui_type
    text_area.type = 'TEXT_EDITOR'
    text_area.spaces.active.text = text
    root_name = root.name
    try:
        yield area, root, text
    finally:
        text_area.type = old_text_type
        text_area.ui_type = old_text_ui
        area.type = previous
        bpy.data.objects.remove(obj, do_unlink=True)
        if root_name in bpy.data.node_groups:
            bpy.data.node_groups.remove(bpy.data.node_groups[root_name], do_unlink=True)
        if text.name in bpy.data.texts:
            bpy.data.texts.remove(text)
        if registered_here:
            ui.unregister()


def test_operator_switches_selected_text_and_preserves_pinned_root(root_editor):
    """A→B Update reads the latest Text and targets pinned base datablock."""
    area, root, text_a = root_editor
    text_a.write('a = cube(1)\n')
    text_b = bpy.data.texts.new('NFR5UI_b.nf')
    try:
        name = root.name
        area.spaces.active.pin = True
        with bpy.context.temp_override(area=area):
            assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
        root = bpy.data.node_groups[name]
        assert area.spaces.active.node_tree == root
        assert sum(n.bl_idname == 'GeometryNodeMeshCube' for n in root.nodes) == 1
        next(a for a in bpy.context.screen.areas if a.type == "TEXT_EDITOR").spaces.active.text = text_b
        text_b.write('a = cube(3)\nb = cube(4)\n')
        with bpy.context.temp_override(area=area):
            assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
        root = bpy.data.node_groups[name]
        assert area.spaces.active.node_tree == root
        assert sum(n.bl_idname == 'GeometryNodeMeshCube' for n in root.nodes) == 2
        assert 'REGISTER' in ui_operators_compile.GNSCRIPT_MVP_OT_compile_expression.bl_options
        assert 'UNDO' in ui_operators_compile.GNSCRIPT_MVP_OT_compile_expression.bl_options
        assert not any(key.startswith('nodeforge_root_text') for key in root.keys())
    finally:
        area.spaces.active.pin = False
        bpy.data.texts.remove(text_b)


def test_operator_rejects_missing_or_blank_text_without_editing_root(root_editor):
    """Neither missing nor blank Text creates root contents or an Undo step."""
    area, root, text = root_editor
    old = root.nodes.new('GeometryNodeMeshCube')
    pointer = old.as_pointer()
    for selected in (None, text):
        next(a for a in bpy.context.screen.areas if a.type == "TEXT_EDITOR").spaces.active.text = selected
        with bpy.context.temp_override(area=area):
            with pytest.raises(RuntimeError, match='Compile from the Text Editor|nonblank Text source'):
                bpy.ops.gn_script_mvp.compile_expression()
        assert {node.as_pointer() for node in root.nodes} == {pointer}


def test_compile_and_update_both_reject_nested_edit_context(root_editor):
    """A nested editor target is never written even when base node_tree is valid."""
    from types import SimpleNamespace
    from NodeForge.errors import CompileError

    area, root, text = root_editor
    nested = bpy.data.node_groups.new('NFR5UI_nested', 'GeometryNodeTree')
    fake = SimpleNamespace(space_data=SimpleNamespace(type='NODE_EDITOR', tree_type='GeometryNodeTree', node_tree=root, edit_tree=nested))
    with pytest.raises(CompileError, match='base Geometry Nodes tree'):
        ui_operators_compile.resolve_compile_target(fake).tree
    fake.space_data.edit_tree = root
    assert ui_operators_compile.resolve_compile_target(fake).tree is root


def test_operator_late_error_retains_undo_compatible_finished(root_editor, monkeypatch):
    """A post-cutover exception returns FINISHED rather than unsafe CANCELLED."""
    area, root, text = root_editor
    text.write('a = cube(2)')
    root.nodes.new('GeometryNodeMeshCube')

    def fail(*args, **kwargs):
        """Force cutover failure after old node deletion."""
        raise RuntimeError('NFR5 UI late failure')

    monkeypatch.setattr(group_backend.BlenderGroupBuildTransaction, '_remap_native', fail)
    class OperatorReport:
        """Collect reports without Blender translating ERROR reports into Python exceptions."""
        def __init__(self):
            """Prepare an in-memory operator report ledger."""
            self.messages = []
            self.expression = ''

        def report(self, levels, message):
            """Record Blender-style error levels and messages."""
            self.messages.append((levels, message))

    operator = OperatorReport()
    with bpy.context.temp_override(area=area):
        assert ui_operators_compile.GNSCRIPT_MVP_OT_compile_expression.execute(operator, bpy.context) == {'FINISHED'}
    assert any('NFR5 UI late failure' in msg for levels, msg in operator.messages)
    assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in root.nodes) == 1


def test_operator_compile_is_append_only_and_updated_root_replaces(root_editor):
    """Compile and Update share target eligibility but keep separate semantics."""
    area, root, text = root_editor
    text.write('a = cube(2)\n')
    with bpy.context.temp_override(area=area):
        assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
        assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
    root = area.spaces.active.node_tree
    assert sum(n.bl_idname == 'GeometryNodeMeshCube' for n in root.nodes) == 1
    assert ui_operators_compile.NODEFORGE_OT_detach_selected_source_owner in ui_registration.classes
    assert ui_operators_compile.NODEFORGE_OT_reload_selected_library_group in ui_registration.classes
    assert ui_operators_compile.NODEFORGE_OT_reload_mesh_compute_modifier in ui_registration.classes


def test_wrong_node_editor_type_is_not_eligible(root_editor):
    """A GeometryNodeTree cached in a Shader editor cannot be compiled as a base."""
    from types import SimpleNamespace
    from NodeForge.errors import CompileError

    _, root, _ = root_editor
    fake = SimpleNamespace(space_data=SimpleNamespace(
        type='NODE_EDITOR', tree_type='ShaderNodeTree', node_tree=root, edit_tree=root,
    ))
    with pytest.raises(CompileError, match='Open a base Geometry Nodes tree'):
        ui_operators_compile.resolve_compile_target(fake).tree


def test_gn_panel_exposes_selected_group_actions_exclusively():
    """Shared Compile is in both editors; selected-group actions stay in GN."""
    import inspect

    gn = inspect.getsource(ui_panels.GNSCRIPT_MVP_PT_panel.draw)
    text = inspect.getsource(ui_panels.NODEFORGE_PT_text_compile.draw)
    shared = inspect.getsource(ui_panels._draw_compile_panel)
    selected = inspect.getsource(ui_panels._draw_selected_group_tools)
    assert '_draw_compile_panel' in gn and '_draw_compile_panel' in text
    assert '_draw_selected_group_tools' in gn and '_draw_selected_group_tools' not in text
    assert 'GNSCRIPT_MVP_OT_compile_expression.bl_idname' in shared
    assert 'GNSCRIPT_MVP_OT_update_expression.bl_idname' not in shared
    for action in ('NODEFORGE_OT_detach_selected_source_owner', 'NODEFORGE_OT_reload_selected_library_group',
                   'GNSCRIPT_MVP_OT_load_selected_group_source'):
        assert action + '.bl_idname' in selected
    assert ui_operators_compile.NODEFORGE_OT_detach_selected_source_owner in ui_registration.classes


def test_operator_invalid_semantics_does_not_leave_new_text_identity(root_editor):
    """A preflight-only cancellation must undo the Text source-identity stamp."""
    from NodeForge.compiler_identities import TEXT_MODULE_CONTEXT_PROP

    area, tree, text = root_editor
    text.write('x = not_defined()')
    old = tree.nodes.new('GeometryNodeMeshCube')
    assert TEXT_MODULE_CONTEXT_PROP not in text
    with bpy.context.temp_override(area=area):
        with pytest.raises(RuntimeError, match='not_defined'):
            bpy.ops.gn_script_mvp.compile_expression()
    assert TEXT_MODULE_CONTEXT_PROP not in text
    assert len(tree.nodes) == 1 and tree.nodes[0].as_pointer() == old.as_pointer()


def test_operator_clean_build_error_cancels(root_editor, monkeypatch):
    """S10: failing after I/O detach cannot return unsafe CANCELLED."""
    area, root, text = root_editor
    text.write('a = cube(2)')
    frame = root.nodes.new('NodeFrame')
    output = root.nodes.new('NodeGroupOutput')
    output.parent = frame
    root.nodes.new('GeometryNodeMeshCube')

    def fail_position(*args, **kwargs):
        """Stop after I/O is detached, and fail to restore its position."""
        raise RuntimeError('NFR5 UI detach failure')

    monkeypatch.setattr(root_update, 'reconcile_working_root', fail_position)

    class OperatorReport:
        """Capture error reports without Blender raising for bpy.ops ERROR."""

        def __init__(self):
            """Initialize report capture."""
            self.messages = []
            self.expression = ''

        def report(self, levels, message):
            """Record diagnostic and classification."""
            self.messages.append((levels, message))

    operator = OperatorReport()
    with bpy.context.temp_override(area=area):
        assert ui_operators_compile.GNSCRIPT_MVP_OT_compile_expression.execute(operator, bpy.context) == {'CANCELLED'}
    assert output.parent.as_pointer() == frame.as_pointer()
    assert any('NFR5 UI detach failure' in message for _, message in operator.messages)
