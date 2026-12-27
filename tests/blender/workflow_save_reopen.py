"""Background .blend round-trip for file-backed and internal workflow Texts.

Run with Blender's --factory-startup --python-exit-code 1 --python and an
absolute scratch directory after --.
"""
import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from NodeForge.workflow import compiler
from NodeForge import ui
from NodeForge.blender.interface import (
    _get_group_input_declarations, _get_group_input_defaults, _record_group_input_default,
)
from NodeForge.blender.storage import _extract_group_source, _store_group_source
from NodeForge.core.nf_types import NFType
from NodeForge.workflow.source_workflow import open_file_script, open_internal_script
from NodeForge.core.compiler_identities import TEXT_MODULE_CONTEXT_PROP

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
    assert bpy.ops.nf.compile_expression() == {'FINISHED'}
    identity = text[TEXT_MODULE_CONTEXT_PROP]
    text_name = text.name
    tree_name = obj.modifiers.active.node_group.name
    internal = open_internal_script(bpy.context, 'detached.nf', 'x = cube(3)')
    internal_name = internal.name
    area.spaces.active.text = text
# New Scene state and generated-group metadata must survive a .blend round-trip.
bpy.context.scene.nf_ui.local_script_name = 'roundtrip'
group_source = "def fixture(scale: Float['Scale'] = 2.5) -> Float:\n    return scale"
group = compiler.create_expression_group(group_source, 'NFMetadataRoundtrip')
group.use_fake_user = True
group_name = group.name
long_source = group_source + '\n# ' + 'long source ' * 200
_store_group_source(group, long_source)
assert group.description.endswith('...')
extra = group.interface.new_socket(name='Extra', in_out='INPUT', socket_type='NodeSocketFloat')
_record_group_input_default(group, 'Extra', NFType.FLOAT, 3.5, interface_item=extra)
defaults_before = _get_group_input_defaults(group)
declarations_before = _get_group_input_declarations(group)
assert {record['default'] for record in defaults_before.values()} == {2.5, 3.5}
assert len(declarations_before) == 1
assert {'nf_source', 'nf_source_version', 'nf_input_defaults', 'nf_input_declarations'} <= set(group.keys())
assert bpy.ops.wm.save_as_mainfile(filepath=str(blend_path)) == {'FINISHED'}
assert bpy.ops.wm.open_mainfile(filepath=str(blend_path)) == {'FINISHED'}
assert bpy.context.scene.nf_ui.local_script_name == 'roundtrip'
group = bpy.data.node_groups[group_name]
assert group['nf_source_version'] == '0.24'
assert _extract_group_source(group) == long_source
assert _get_group_input_defaults(group) == defaults_before
assert _get_group_input_declarations(group) == declarations_before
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
    assert bpy.ops.nf.compile_expression() == {'FINISHED'}
assert obj.modifiers.active.node_group.name == tree_name
assert text[TEXT_MODULE_CONTEXT_PROP] == identity
print('WORKFLOW_SAVE_REOPEN_PASS')
