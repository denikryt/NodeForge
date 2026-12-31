"""Live UI-event-loop acceptance for root Update, Undo/Redo and partial-error Undo.

Run with xvfb-run and Blender's normal window mode; Undo requires a UI timer.
Set NODEFORGE_ROOT_UPDATE_HISTORY_REPORT to collect a JSON report.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from NodeForge import ui
from NodeForge.blender import group_backend


def _types(name):
    """Inspect ordinary physical node families after restoring undo history."""
    root = bpy.data.node_groups[name]
    return [node.bl_idname for node in root.nodes
            if node.bl_idname not in {'NodeGroupInput', 'NodeGroupOutput'}]


def _run_history():
    """Exercise registered operators via the live Blender editor and Undo stack."""
    ui.register()
    bpy.ops.ed.undo_push(message='Initial UI history anchor')
    name = 'NF_Root_Update_History'
    screen = bpy.context.screen
    area = next(area for area in screen.areas if area.type == 'VIEW_3D')
    second = next(area for area in screen.areas if area.type == 'PROPERTIES')
    unrelated = next(area for area in screen.areas if area.type == 'OUTLINER')
    obj = bpy.data.objects.new('NF_Root_Update_History_Owner', bpy.data.meshes.new('NF_Root_Update_History_Mesh'))
    bpy.context.collection.objects.link(obj)
    for selected in bpy.context.selected_objects:
        selected.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    root = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    root.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    root.nodes.new('NodeGroupOutput')
    root.nodes.new('GeometryNodeMeshCube')
    mod = obj.modifiers.new('Nodes', 'NODES')
    mod.node_group = root
    other = bpy.data.node_groups.new('Unrelated pin', 'GeometryNodeTree')
    other.use_fake_user = True
    text = bpy.data.texts.new('NF_Root_Update_History.nf')
    authored_output = os.environ.get('NODEFORGE_ROOT_UPDATE_HISTORY_OUTPUT') == '1'
    authored_input = os.environ.get('NODEFORGE_ROOT_UPDATE_HISTORY_INPUT') == '1'
    if authored_input:
        authored_output = True
        root.interface.new_socket(name='Old', in_out='INPUT', socket_type='NodeSocketInt')
    text.from_string('size=input(2.0)\na=cube(size)\nb=cube(3)\noutput(a,b)' if authored_input else 'a = cube(2)\nb = cube(3)\noutput(a, b)' if authored_output else 'a = cube(2)\nb = cube(3)')
    text_area = next(candidate for candidate in screen.areas if candidate not in (area, second, unrelated) and candidate.type not in {'TOPBAR', 'STATUSBAR'})
    text_area.type = 'TEXT_EDITOR'
    text_area.spaces.active.text = text
    for editor, target in ((area, root), (second, root), (unrelated, other)):
        editor.type = 'NODE_EDITOR'
        editor.ui_type = 'GeometryNodeTree'
        editor.spaces.active.node_tree = target
        editor.spaces.active.pin = True

    def assert_current(count):
        live = bpy.data.node_groups[name]
        expected = ['GeometryNodeMeshCube'] * count
        if authored_input and count == 2:
            expected.append('ShaderNodeCombineXYZ')
        assert sorted(_types(name)) == sorted(expected)
        if authored_output:
            labels = [item.name for item in live.interface.items_tree
                      if item.item_type == 'SOCKET' and item.in_out == 'OUTPUT']
            assert labels == (['a', 'b'] if count == 2 else ['Geometry'])
            assert len(live.links) == ((6 if authored_input else 2) if count == 2 else 0)
        if authored_input:
            labels = [item.name for item in live.interface.items_tree
                      if item.item_type == 'SOCKET' and item.in_out == 'INPUT']
            assert labels == (['size'] if count == 2 else ['Old'])
        assert area.spaces.active.node_tree == live
        assert second.spaces.active.node_tree == live
        for editor in (area, second):
            space = editor.spaces.active
            assert space.pin and space.edit_tree == live
            assert len(space.path) == 1 and space.path[0].node_tree == live
        assert unrelated.spaces.active.node_tree == bpy.data.node_groups['Unrelated pin']
        assert bpy.data.objects['NF_Root_Update_History_Owner'].modifiers[0].node_group == live

    with bpy.context.temp_override(area=area):
        assert bpy.ops.ed.undo_push(message='Before root Compile') == {'FINISHED'}
        # Explicit Python operator calls must request an Undo step.
        assert bpy.ops.nf.compile_expression('EXEC_DEFAULT', True) == {'FINISHED'}
        assert_current(2)
        assert bpy.ops.ed.undo() == {'FINISHED'}
        assert_current(1)
        assert bpy.ops.ed.redo() == {'FINISHED'}
        assert_current(2)
        assert bpy.ops.nf.compile_expression('EXEC_DEFAULT', True) == {'FINISHED'}
        assert_current(2)

    # Preserve an actual partial publication for Blender Undo rather than reverse remap.
    previous_remap = group_backend.BlenderGroupBuildTransaction._remap_native
    def fail_after_remap(self, original, working):
        previous_remap(self, original, working)
        raise RuntimeError('injected partial publication')
    group_backend.BlenderGroupBuildTransaction._remap_native = fail_after_remap
    try:
        with bpy.context.temp_override(area=area):
            try:
                bpy.ops.nf.compile_expression('EXEC_DEFAULT', True)
            except RuntimeError as error:
                assert 'injected partial publication' in str(error)
            else:
                raise AssertionError('An ERROR report must propagate through bpy.ops')
            assert bpy.ops.ed.undo() == {'FINISHED'}
            assert_current(2)
    finally:
        group_backend.BlenderGroupBuildTransaction._remap_native = previous_remap

    return {'pass': True, 'normal_undo': True, 'normal_redo': True,
            'partial_error_undo': True}


def _on_timer():
    """Run after the window manager loads, write results and close Blender."""
    try:
        report = _run_history()
        print('ROOT_UPDATE_UNDO_REDO_UI_PASS', flush=True)
    except BaseException as exc:
        report = {'pass': False, 'error': f'{type(exc).__name__}: {exc}',
                  'traceback': traceback.format_exc()}
        traceback.print_exc()
    filename = os.environ.get('NODEFORGE_ROOT_UPDATE_HISTORY_REPORT')
    if filename:
        Path(filename).write_text(json.dumps(report, indent=2), encoding='utf-8')
    bpy.ops.wm.quit_blender()
    return None


bpy.app.timers.register(_on_timer, first_interval=0.3)
