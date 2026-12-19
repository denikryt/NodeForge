"""Catalog Compile uses the exact disk source, full module and shared publisher."""
import bpy
import pytest

from NodeForge import catalog, local_sources
from NodeForge.ui import lists as ui_lists
from NodeForge.blender.source_workflow import open_file_script
from NodeForge.compiler_identities import TEXT_MODULE_CONTEXT_PROP
from NodeForge.tests.blender.test_text_compile_operator import text_editor


def select_script(namespace, path, package_id=''):
    """Select a physical script row without requiring any Text be open."""
    props = bpy.context.scene.gn_script_mvp
    items, index = ui_lists._items_for_namespace(props, namespace)
    items.clear()
    item = items.add()
    item.name = path.stem
    item.kind = 'script'
    item.path = str(path)
    item.package_id = package_id
    setattr(props, index, 0)


@pytest.mark.parametrize('namespace', ['local', 'examples'])
def test_catalog_compiles_full_module_and_uses_disk_not_dirty_text(text_editor, tmp_path, monkeypatch, namespace):
    """Independent definitions, helpers, root replacement and identity behave as ordinary Compile."""
    area, obj, old_text = text_editor
    path = tmp_path / 'module.nf'
    path.write_text('''def a() -> Geometry:
    return cube(1)
def helper() -> Geometry:
    return cube(2)
def preview() -> Geometry:
    return helper()
''', encoding='utf-8')
    if namespace == 'local':
        monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((tmp_path,), ()))
    else:
        original = catalog.catalog_dir
        monkeypatch.setattr(catalog, 'catalog_dir', lambda ns: tmp_path if ns == 'examples' else original(ns))
    select_script(namespace, path)
    with bpy.context.temp_override(area=area):
        dirty = open_file_script(bpy.context, path)
        dirty.clear()
        dirty.write('x = nonexistent()')
        for _ in range(2):
            assert bpy.ops.nodeforge.compile_catalog_script(namespace=namespace) == {'FINISHED'}
            root = obj.modifiers.active.node_group
            groups = [node for node in root.nodes if node.bl_idname == 'GeometryNodeGroup']
            assert [node.node_tree.get('nodeforge_module_name') for node in groups] == ['a', 'preview']
            assert all(namespace.upper() in str(node.node_tree.get('nodeforge_module_origin')) for node in groups)
            assert len(obj.modifiers) == 1
            assert TEXT_MODULE_CONTEXT_PROP not in dirty
        path.write_text('x = cube(3)\ny = cube(4)', encoding='utf-8')
        assert bpy.ops.nodeforge.compile_catalog_script(namespace=namespace) == {'FINISHED'}
        root = obj.modifiers.active.node_group
        assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in root.nodes) == 2
        assert dirty.as_string() == 'x = nonexistent()'
        name = root.name
        path.write_text('FLAG = False', encoding='utf-8')
        assert bpy.ops.nodeforge.compile_catalog_script(namespace=namespace) == {'FINISHED'}
        assert obj.modifiers.active.node_group.name == name
        assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in obj.modifiers.active.node_group.nodes) == 2
        bpy.data.texts.remove(dirty)


def test_stale_catalog_selection_fails_before_provision(text_editor, tmp_path, monkeypatch):
    """A stale selected file must not fall back to a similarly named source."""
    area, obj, _ = text_editor
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'module.nf').write_text('x = cube(2)')
    missing = tmp_path / 'module.nf'
    monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((tmp_path,), ()))
    select_script('local', missing)
    with bpy.context.temp_override(area=area), pytest.raises(RuntimeError, match='unavailable'):
        bpy.ops.nodeforge.compile_catalog_script(namespace='local')
    assert not obj.modifiers


def test_file_backed_text_and_disk_module_have_distinct_reload_origins(text_editor, tmp_path, monkeypatch):
    """Compiling a file in Text is an independent authoring source from disk Compile."""
    area, owner, old_text = text_editor
    path = tmp_path / 'distinct.nf'
    source = 'def shape() -> Geometry:\n    return cube(1)\n'
    path.write_text(source)
    monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((tmp_path,), ()))
    select_script('local', path)
    with bpy.context.temp_override(area=area):
        text = open_file_script(bpy.context, path)
        try:
            assert bpy.ops.nodeforge.compile_catalog_script(namespace='local') == {'FINISHED'}
            assert bpy.ops.gn_script_mvp.compile_expression() == {'FINISHED'}
            root = owner.modifiers.active.node_group
            nodes = [node for node in root.nodes if node.bl_idname == 'GeometryNodeGroup']
            assert len(nodes) == 2
            origins = {str(node.node_tree.get('nodeforge_module_origin')) for node in nodes}
            assert len(origins) == 2
            assert any(str(path) in origin for origin in origins)
            assert any(text[TEXT_MODULE_CONTEXT_PROP] in origin for origin in origins)
        finally:
            bpy.data.texts.remove(text)


@pytest.mark.parametrize('namespace', ['local', 'examples'])
def test_catalog_and_text_root_input_exact_source(text_editor, tmp_path, monkeypatch, namespace):
    """Disk and Text Compile author their respective INPUT and OUTPUT contracts."""
    area, obj, _ = text_editor
    path = tmp_path / 'root_inputs.nf'
    path.write_text('size=input(2.0,name="Size")\noutput(cube(size))', encoding='utf-8')
    if namespace == 'local':
        monkeypatch.setattr(local_sources, '_catalog_input_paths', lambda: ((tmp_path,), ()))
    else:
        original = catalog.catalog_dir
        monkeypatch.setattr(catalog, 'catalog_dir', lambda ns: tmp_path if ns == 'examples' else original(ns))
    select_script(namespace, path)
    with bpy.context.temp_override(area=area):
        dirty = open_file_script(bpy.context, path)
        try:
            dirty.clear()
            dirty.write('height=input(4.0,name="Height")\noutput(cube(height))')
            for operator, expected in (
                (lambda: bpy.ops.nodeforge.compile_catalog_script(namespace=namespace), "Size"),
                (lambda: bpy.ops.gn_script_mvp.compile_expression(), "Height"),
                (lambda: bpy.ops.nodeforge.compile_catalog_script(namespace=namespace), "Size"),
            ):
                assert operator() == {'FINISHED'}
                modifier = obj.modifiers.active
                root = modifier.node_group
                inputs = [i for i in root.interface.items_tree if i.item_type == 'SOCKET' and i.in_out == 'INPUT']
                assert [i.name for i in inputs] == [expected]
                assert getattr(modifier.properties.inputs, inputs[0].identifier).value == (2.0 if expected == "Size" else 4.0)
            assert 'Height' in dirty.as_string()
            assert 'Size' in path.read_text()
        finally:
            bpy.data.texts.remove(dirty)
