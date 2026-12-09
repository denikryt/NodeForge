"""The ordinary entrypoints inherit Core's placement, selection and evaluation policy."""
import bpy
import pytest

from NodeForge import catalog, local_sources
from NodeForge.blender import compile_workflow as workflow
from NodeForge.tests.blender.test_catalog_script_workflow import select_script
from NodeForge.tests.blender.test_text_compile_operator import text_editor


@pytest.mark.parametrize('entrypoint', ['text', 'gn', 'local', 'examples'])
def test_group_only_anchor_batch_and_noop_selection(text_editor, tmp_path, monkeypatch, entrypoint):
    """Each batch starts at zero; retained nodes stay positioned and no-op keeps selection."""
    text_area, obj, text = text_editor
    with bpy.context.temp_override(area=text_area):
        root = workflow.provision_target(workflow.resolve_compile_target(bpy.context))
    manual = root.nodes.new('GeometryNodeMeshCube')
    manual.location = (700, 200)
    manual_name = manual.name
    path = tmp_path / 'placement.nf'
    area = text_area
    gn = None
    if entrypoint == 'gn':
        gn = next(candidate for candidate in bpy.context.screen.areas
                  if candidate != text_area and candidate.type not in {'TOPBAR', 'STATUSBAR'})
        original_type, original_ui = gn.type, gn.ui_type
        gn.type = 'NODE_EDITOR'
        gn.ui_type = 'GeometryNodeTree'
        gn.spaces.active.node_tree = root
        gn.spaces.active.pin = True
        area = gn
    if entrypoint == 'local':
        monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((tmp_path,), ()))
    elif entrypoint == 'examples':
        original = catalog.catalog_dir
        monkeypatch.setattr(catalog, 'catalog_dir', lambda ns: tmp_path if ns == 'examples' else original(ns))
    def compile_source(source):
        """Use only the chosen registered UI entrypoint and read the live result."""
        text.from_string(source)
        path.write_text(source, encoding='utf-8')
        with bpy.context.temp_override(area=area):
            if entrypoint in {'local', 'examples'}:
                select_script(entrypoint, path)
                assert bpy.ops.nodeforge.compile_catalog_script(namespace=entrypoint) == {'FINISHED'}
            else:
                assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
        return obj.modifiers.active.node_group
    try:
        first = 'def first() -> Geometry:\n    return cube(1)\n'
        root = compile_source(first)
        entry, = [n for n in root.nodes if n.bl_idname == 'GeometryNodeGroup']
        assert tuple(entry.location) == (0, 0)
        assert entry.select and root.nodes.active == entry
        assert {n.name for n in root.nodes if n.select} == {entry.name}
        entry.location = (1800, 300)
        entry_name = entry.name
        manual = root.nodes[manual_name]
        manual.select = True
        root.nodes.active = manual
        source = first + 'def second() -> Geometry:\n    return cube(2)\ndef third() -> Geometry:\n    return cube(3)\n'
        root = compile_source(source)
        entries = {n.node_tree.get('nodeforge_module_name'): n for n in root.nodes if n.bl_idname == 'GeometryNodeGroup'}
        second, third = entries['second'], entries['third']
        assert tuple(second.location) == (0, 0)
        assert tuple(third.location) == (second.width + 80, 0)
        assert tuple(root.nodes[entry_name].location) == (1800, 300)
        assert tuple(root.nodes[manual_name].location) == (700, 200)
        assert {n.name for n in root.nodes if n.select} == {second.name, third.name}
        assert root.nodes.active == second
        for node in root.nodes:
            if node.select:
                node.location.x += 140
        root.nodes[manual_name].select = True
        root.nodes.active = root.nodes[manual_name]
        expected = {n.name: (tuple(n.location), n.select) for n in root.nodes}
        root = compile_source(source)
        assert {n.name: (tuple(n.location), n.select) for n in root.nodes} == expected
        assert root.nodes.active.name == manual_name
    finally:
        if gn is not None:
            gn.spaces.active.pin = False
            gn.type = original_type
            gn.ui_type = original_ui


def test_generated_geometry_is_evaluated_when_connected_manually(text_editor):
    """Before Output support, the standard scaffold remains and explicit links display output."""
    area, owner, text = text_editor
    text.from_string('x = cube(2)')
    with bpy.context.temp_override(area=area):
        assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
    root = owner.modifiers.active.node_group
    source = next(node for node in root.nodes if node.bl_idname == 'GeometryNodeMeshCube')
    output = next(node for node in root.nodes if node.bl_idname == 'NodeGroupOutput')
    assert source.select and not output.select
    assert len(root.links) == 1
    root.links.new(source.outputs['Mesh'], output.inputs['Geometry'])
    bpy.context.view_layer.update()
    evaluated = owner.evaluated_get(bpy.context.evaluated_depsgraph_get())
    assert len(evaluated.data.vertices) == 8
