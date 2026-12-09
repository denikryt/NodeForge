"""Background .blend round-trip for file-backed and internal workflow Texts.

Run with Blender's --factory-startup --python-exit-code 1 --python and an
absolute scratch directory after --.
"""
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from NodeForge import ui
from NodeForge.blender.source_workflow import open_file_script, open_internal_script
from NodeForge.compiler_identities import TEXT_MODULE_CONTEXT_PROP

directory = Path(sys.argv[sys.argv.index('--') + 1]).resolve()
directory.mkdir(parents=True, exist_ok=True)
source_path = directory / 'roundtrip.nf'
source_path.write_text('x = cube(2)', encoding='utf-8')
blend_path = directory / 'workflow.blend'
ui.register()
obj = bpy.data.objects.new('NFWorkflowRoundtrip', bpy.data.meshes.new('NFWorkflowRoundtrip'))
bpy.context.collection.objects.link(obj)
for selected in bpy.context.selected_objects:
    selected.select_set(False)
obj.select_set(True)
bpy.context.view_layer.objects.active = obj
area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
area.type = 'TEXT_EDITOR'
with bpy.context.temp_override(area=area):
    text = open_file_script(bpy.context, source_path)
    assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
    identity = text[TEXT_MODULE_CONTEXT_PROP]
    text_name = text.name
    tree_name = obj.modifiers.active.node_group.name
    internal = open_internal_script(bpy.context, 'detached.nf', 'x = cube(3)')
    internal_name = internal.name
    area.spaces.active.text = text
assert bpy.ops.wm.save_as_mainfile(filepath=str(blend_path)) == {'FINISHED'}
assert bpy.ops.wm.open_mainfile(filepath=str(blend_path)) == {'FINISHED'}
text = bpy.data.texts[text_name]
internal = bpy.data.texts[internal_name]
obj = bpy.data.objects['NFWorkflowRoundtrip']
assert text.as_string() == 'x = cube(2)' and text.use_fake_user
assert Path(bpy.path.abspath(text.filepath)).resolve() == source_path
assert text[TEXT_MODULE_CONTEXT_PROP] == identity
assert internal.as_string() == 'x = cube(3)' and not internal.filepath and internal.use_fake_user
assert obj.modifiers.active.node_group.name == tree_name
area = next(a for a in bpy.context.screen.areas if a.type == 'TEXT_EDITOR')
with bpy.context.temp_override(area=area):
    assert area.spaces.active.text == text
    assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
assert obj.modifiers.active.node_group.name == tree_name
assert text[TEXT_MODULE_CONTEXT_PROP] == identity
print('WORKFLOW_SAVE_REOPEN_PASS')
