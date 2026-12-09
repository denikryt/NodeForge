"""Windowed acceptance for the Text shortcut, file picker and compile Undo/Redo.

Run Blender with --factory-startup --enable-event-simulate --python this script.
Set NODEFORGE_TEXT_WORKFLOW_UI_REPORT to a path for the JSON result.
Requires a working display and the normal window manager event loop.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import time
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from NodeForge import ui
from NodeForge.compiler_identities import TEXT_MODULE_CONTEXT_PROP

TEXT_NAME = 'NF_Text_History.nf'
OWNER_NAME = 'NF_Text_History_Owner'
steps = {}
state = 'setup'
deadline = 0.0


def _owner():
    """Resolve fresh RNA after Undo/Redo."""
    return bpy.data.objects[OWNER_NAME]


def _editor():
    """Return the live Text area and its WINDOW region."""
    window = next(w for w in bpy.context.window_manager.windows
                  if any(a.type == 'TEXT_EDITOR' for a in w.screen.areas))
    area = next(a for a in window.screen.areas if a.type == 'TEXT_EDITOR')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return window, area, region


def _shortcut():
    """Queue the real key events in the Text editing region."""
    window, area, region = _editor()
    x, y = region.x + region.width // 2, region.y + region.height // 2
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    window.event_simulate(type='RET', value='PRESS', ctrl=True, shift=True, x=x, y=y)
    window.event_simulate(type='RET', value='RELEASE', ctrl=True, shift=True, x=x, y=y)


def _finish(error=None):
    """Write a machine-readable result, then close the GUI."""
    report = {'pass': error is None, 'checks': steps}
    if error is not None:
        report['error'] = error
    filename = os.environ.get('NODEFORGE_TEXT_WORKFLOW_UI_REPORT')
    if filename:
        Path(filename).write_text(json.dumps(report, indent=2), encoding='utf-8')
    print('TEXT_WORKFLOW_UI_PASS' if error is None else report, flush=True)
    bpy.ops.wm.quit_blender()
    return None


def _tick():
    """Separate key dispatch and file browser checks by event-loop ticks."""
    global state, deadline
    try:
        if state == 'setup':
            ui.register()
            obj = bpy.data.objects.new(OWNER_NAME, bpy.data.meshes.new(OWNER_NAME))
            bpy.context.collection.objects.link(obj)
            for selected in bpy.context.selected_objects:
                selected.select_set(False)
            obj.select_set(True)
            bpy.context.view_layer.objects.active = obj
            area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
            area.type = 'TEXT_EDITOR'
            text = bpy.data.texts.new(TEXT_NAME)
            text.write('x = cube(2)')
            area.spaces.active.text = text
            bpy.ops.ed.undo_push(message='Before Text compile')
            state = 'dispatch'
            return 0.5
        if state == 'dispatch':
            _shortcut()
            deadline = time.monotonic() + 10
            state = 'compiled'
            return 0.2
        if state == 'compiled':
            if not _owner().modifiers:
                if time.monotonic() > deadline:
                    raise AssertionError('Compile shortcut did not dispatch')
                return 0.2
            root = _owner().modifiers.active.node_group
            name = root.name
            assert any(n.bl_idname == 'GeometryNodeMeshCube' for n in root.nodes)
            identity = bpy.data.texts[TEXT_NAME][TEXT_MODULE_CONTEXT_PROP]
            steps['shortcut'] = True
            window, area, region = _editor()
            with bpy.context.temp_override(window=window, area=area, region=region):
                assert bpy.ops.ed.undo() == {'FINISHED'}
            assert not _owner().modifiers
            steps['undo_provisioning'] = True
            window, area, region = _editor()
            with bpy.context.temp_override(window=window, area=area, region=region):
                assert bpy.ops.ed.redo() == {'FINISHED'}
            assert _owner().modifiers.active.node_group.name == name
            assert bpy.data.texts[TEXT_NAME][TEXT_MODULE_CONTEXT_PROP] == identity
            steps['redo'] = True
            window, area, region = _editor()
            with bpy.context.temp_override(window=window, area=area, region=region):
                assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
                assert len(_owner().modifiers) == 1
                assert _owner().modifiers.active.node_group.name == name
                assert bpy.ops.nodeforge.open_nf_file('INVOKE_DEFAULT') == {'RUNNING_MODAL'}
            steps['repeat_compile'] = True
            deadline = time.monotonic() + 10
            state = 'file_browser'
            return 0.2
        if state == 'file_browser':
            for window in bpy.context.window_manager.windows:
                for area in window.screen.areas:
                    if area.type == 'FILE_BROWSER':
                        space = area.spaces.active
                        if space.active_operator is None or space.params is None:
                            continue
                        assert space.active_operator.properties.filter_glob == '*.nf'
                        assert space.params.filter_glob == '*.nf'
                        steps['nf_file_browser'] = True
                        return _finish()
            if time.monotonic() > deadline:
                raise AssertionError('No live .nf file browser opened')
            return 0.2
        raise AssertionError(f'Unexpected state: {state}')
    except BaseException:
        return _finish(traceback.format_exc())


bpy.app.timers.register(_tick, first_interval=1.0)
