"""Native exact-copy regression independent of generated Nodes or owner sessions."""

import gzip
import json
from pathlib import Path

import bpy
import pytest

from NodeForge.environment import packages
from NodeForge.tests.raw_metadata_assertions import validate_raw_node_after_cutover
from NodeForge.blender import group_backend as backend
from NodeForge.blender.group_authority import is_authority_ineligible_group
from NodeForge.core.errors import CompileError


@pytest.fixture
def trees(tmp_path):
    """Use the empty test package inventory and clean up only fixture trees."""
    assert not list((tmp_path / 'packages').glob('*'))
    assert not packages.active_package_manifests()
    before = {group.as_pointer() for group in bpy.data.node_groups}
    def new(name):
        return bpy.data.node_groups.new(name, 'GeometryNodeTree')
    try:
        yield new
    finally:
        for group in list(bpy.data.node_groups):
            if group.as_pointer() not in before:
                bpy.data.node_groups.remove(group, do_unlink=True)


def _socket_rows(node, *, physical=True):
    """Snapshot actual native sockets, not a copier-produced expectation."""
    def value(socket):
        v = getattr(socket, 'default_value', None)
        return tuple(v) if hasattr(v, '__iter__') and not isinstance(v, str) else v
    return tuple(tuple((s.identifier if physical else None, s.name, s.bl_idname,
                        bool(s.is_output), bool(s.hide), value(s)) for s in sockets)
                 for sockets in (node.inputs, node.outputs))


def _links(tree):
    """Compare actual logical endpoint positions and native link validity."""
    return sorted((link.from_node.name, list(link.from_node.outputs).index(link.from_socket),
                   link.to_node.name, list(link.to_node.inputs).index(link.to_socket), bool(link.is_valid))
                  for link in tree.links)


def _populate(node, family, count):
    """Create independent native cases, with gapped/reordered physical IDs."""
    col = getattr(node, family)
    col.clear()
    if family in {'index_switch_items', 'enum_items'}:
        node.data_type = 'FLOAT'
    if family == 'capture_items':
        args = [('FLOAT', 'Geometry'), ('BOOLEAN', 'Selection'), ('INT', 'Count'),
                ('VECTOR', 'Position'), ('RGBA', 'Tint'), ('ROTATION', 'Rotation')][:count]
        col.new('FLOAT', 'Discard')
    elif family == 'enum_items':
        args = [(f'Choice {i}',) for i in range(count)]
        col.new('Discard')
    elif family == 'index_switch_items':
        args = [()] * count
        col.new()
    else:
        args = [('FLOAT', 'A'), ('FLOAT', 'A'), ('INT', 'B'), ('STRING', 'C')][:count]
        col.new('FLOAT', 'Discard')
    for arg in args:
        col.new(*arg)
    col.remove(col[0])
    if count > 1:
        col.move(count - 1, 0)
    if family == 'enum_items':
        for i, item in enumerate(col):
            item.description = f'Description {i}'
        if col:
            node.inputs[0].default_value = col[-1].name
    for i, socket in enumerate(node.inputs):
        values = {'NodeSocketFloat': i + .25, 'NodeSocketInt': i, 'NodeSocketBool': True,
                  'NodeSocketVector': (i, 2, 3), 'NodeSocketColor': (.1, .2, .3, .4),
                  'NodeSocketRotation': (.1, .2, .3), 'NodeSocketString': 'value'}
        if socket.bl_idname in values:
            socket.default_value = values[socket.bl_idname]
    return col


_CASES = [
    ('GeometryNodeCaptureAttribute', 'capture_items', n) for n in (0, 6)
] + [
    ('GeometryNodeMenuSwitch', 'enum_items', n) for n in (1, 3, 32)
] + [
    ('GeometryNodeIndexSwitch', 'index_switch_items', n) for n in (0, 1, 3, 32)
] + [('FunctionNodeFormatString', 'format_items', 4)]


def _item_snapshot(col):
    """Independently read observable native item fields and order."""
    return tuple(tuple(getattr(item, key, None) for key in ('name', 'description', 'socket_type', 'data_type'))
                 for item in col)


@pytest.mark.parametrize('kind,family,count', _CASES)
def test_native_collection_group_copy(trees, kind, family, count):
    """All admitted families retain actual defaults, flags, items and topology."""
    src, dst = trees('Native source'), trees('Native destination')
    node = src.nodes.new(kind)
    col = _populate(node, family, count)
    values = src.nodes.new('ShaderNodeValue')
    floats = [s for s in node.inputs if s.bl_idname == 'NodeSocketFloat']
    if floats:
        src.links.new(values.outputs[0], floats[0])
        if len(floats) > 1:
            floats[-1].hide = True
    output = src.nodes.new('NodeGroupOutput')
    for i, socket in enumerate(node.outputs):
        if socket.bl_idname != 'NodeSocketVirtual':
            name = f'out{i}'
            src.interface.new_socket(name=name, in_out='OUTPUT', socket_type=socket.bl_idname)
            src.links.new(socket, output.inputs[name])
    original = _socket_rows(node)
    expected = _socket_rows(node, physical=False)
    items = _item_snapshot(col)
    edges = _links(src)
    inventory = {g.as_pointer() for g in bpy.data.node_groups}
    tx = backend.BlenderGroupBuildTransaction()
    dst = tx.allocate_working(original=src)
    copied = dst.nodes[node.name]
    assert _item_snapshot(getattr(copied, family)) == items
    assert _socket_rows(copied) == original
    assert _links(dst) == edges
    assert _socket_rows(node) == original and _links(src) == edges
    tx.rollback()
    assert {g.as_pointer() for g in bpy.data.node_groups} == inventory






















@pytest.mark.parametrize("raw_metadata", [False, True])
def test_native_index_copy_evaluates_same_geometry(trees, raw_metadata):
    """A reordered Index result must actually displace geometry by the intended value."""
    from test_bundle_runtime import _evaluate_single_vertex
    src, dst = trees('Index evaluation'), trees('Index copied evaluation')
    src.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    src.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    entry, output = src.nodes.new('NodeGroupInput'), src.nodes.new('NodeGroupOutput')
    node = src.nodes.new('GeometryNodeIndexSwitch')
    node.data_type = 'FLOAT'
    node.inputs[1].default_value = 11
    node.inputs[2].default_value = 12
    node.index_switch_items.move(0, 1)
    node.inputs[0].default_value = 0
    combine = src.nodes.new('ShaderNodeCombineXYZ')
    move = src.nodes.new('GeometryNodeSetPosition')
    src.links.new(node.outputs[0], combine.inputs[0])
    src.links.new(combine.outputs[0], move.inputs['Offset'])
    src.links.new(entry.outputs[0], move.inputs['Geometry'])
    src.links.new(move.outputs[0], output.inputs[0])
    if raw_metadata:
        from NodeForge.blender import raw_nodes as raw
        _raw_contract(node, [(node.inputs[2], raw.INPUT_LITERAL)], [node.outputs[0]])
    dst = src.copy()
    assert _evaluate_single_vertex(src, 'Original Index') == pytest.approx((12, 0, 0))
    assert _evaluate_single_vertex(dst, 'Copied Index') == pytest.approx((12, 0, 0))










def _raw_contract(node, declarations, outputs):
    """Tag an actual native graph using its current physical endpoints."""
    from NodeForge.blender import raw_nodes as raw
    def locator(socket):
        return {'identifier': socket.identifier, 'socket_type': socket.bl_idname}
    inputs = []
    for socket, mode in declarations:
        record = {'socket': locator(socket), 'mode': mode}
        if mode == raw.INPUT_LITERAL:
            record['default'] = socket.default_value
        inputs.append(record)
    raw._write_raw_metadata(node, node.bl_idname, {'data_type': node.data_type} if hasattr(node, 'data_type') else {}, inputs,
                            [raw.RawPhysicalSocketRef(**locator(s)) for s in outputs], raw.RAW_SINGLE_MODE)
    node['user_metadata'] = {'value': 42, 'name': 'preserve'}


















def test_collection_multi_input_native_order(trees):
    """Preserve real native sort order including ordinary producers of a mixed input."""
    src, dst = trees('Multi source'), trees('Multi copy')
    node = src.nodes.new('GeometryNodeIndexSwitch')
    node.data_type = 'GEOMETRY'
    node.index_switch_items.move(0, 1)
    join = src.nodes.new('GeometryNodeJoinGeometry')
    a, b = [src.nodes.new('GeometryNodeMeshCube') for _ in range(2)]
    for producer in (a, node, b):
        src.links.new(producer.outputs[0], join.inputs[0])
    src.links[0].swap_multi_input_sort_id(src.links[2])
    order = [link.from_node.name for link in sorted(join.inputs[0].links, key=lambda l: l.multi_input_sort_id)]
    dst = src.copy()
    assert [link.from_node.name for link in sorted(dst.nodes[join.name].inputs[0].links, key=lambda l: l.multi_input_sort_id)] == order


def test_raw_capture_dynamic_output_and_manual_edges(trees):
    """Both raw directions and undeclared edges use the final logical ownership proof."""
    from NodeForge.blender import raw_nodes as raw
    src, dst = trees('Capture raw source'), trees('Capture raw copy')
    node = src.nodes.new('GeometryNodeCaptureAttribute')
    _populate(node, 'capture_items', 6)
    cube = src.nodes.new('GeometryNodeMeshCube')
    src.links.new(cube.outputs[0], node.inputs[0])
    val = next(s for s in node.inputs if s.bl_idname == 'NodeSocketFloat')
    out = next(s for s in node.outputs if s.bl_idname == 'NodeSocketFloat')
    consumer = src.nodes.new('ShaderNodeMath')
    src.links.new(out, consumer.inputs[0])
    other = src.nodes.new('GeometryNodeTransform')
    src.links.new(node.outputs[0], other.inputs[0])
    _raw_contract(node, [(val, raw.INPUT_LITERAL)], [out])
    entries = json.loads(node[raw.RAW_INPUTS_JSON_PROP])
    entries[0]['socket']['user_field'] = 'preserve'
    node[raw.RAW_INPUTS_JSON_PROP] = json.dumps(entries)
    outputs = json.loads(node[raw.RAW_OUTPUTS_JSON_PROP])
    outputs[0]['user_field'] = 42
    node[raw.RAW_OUTPUTS_JSON_PROP] = json.dumps(outputs)
    validate_raw_node_after_cutover(node, src)
    dst = src.copy()
    copied = dst.nodes[node.name]
    assert _socket_rows(copied, physical=False) == _socket_rows(node, physical=False)
    assert _links(dst) == _links(src)
    target_val = copied.inputs[list(node.inputs).index(val)]
    target_out = copied.outputs[list(node.outputs).index(out)]
    spec = raw.raw_node_spec(copied)
    assert spec['inputs'][0]['socket'].identifier == target_val.identifier
    assert spec['outputs'][0].identifier == target_out.identifier
    assert json.loads(copied[raw.RAW_INPUTS_JSON_PROP])[0]['socket']['user_field'] == 'preserve'
    assert json.loads(copied[raw.RAW_OUTPUTS_JSON_PROP])[0]['user_field'] == 42
    validate_raw_node_after_cutover(copied, dst)






def test_native_previously_evaluated_simulation_preserved_then_replaced(trees):
    """A live evaluated Simulation zone survives GROUPS_ONLY, not root replacement."""
    from NodeForge.workflow import compiler
    root = trees('NF_native_simulation')
    root.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    outlet = root.nodes.new('NodeGroupOutput')
    cube = root.nodes.new('GeometryNodeMeshCube')
    start = root.nodes.new('GeometryNodeSimulationInput')
    end = root.nodes.new('GeometryNodeSimulationOutput')
    start.pair_with_output(end)
    root.links.new(cube.outputs['Mesh'], start.inputs['Geometry'])
    root.links.new(start.outputs['Geometry'], end.inputs['Geometry'])
    root.links.new(end.outputs['Geometry'], outlet.inputs['Geometry'])
    mesh = bpy.data.meshes.new('NF_live_simulation_mesh')
    obj = bpy.data.objects.new('NF_live_simulation_object', mesh)
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new('Simulation', 'NODES')
    modifier.node_group = root

    def evaluate():
        """Read actual evaluated modifier geometry while keeping its owner alive."""
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        evaluated = obj.evaluated_get(depsgraph)
        result = evaluated.to_mesh()
        try:
            return [tuple(v.co) for v in result.vertices]
        finally:
            evaluated.to_mesh_clear()

    try:
        initial = evaluate()
        assert len(initial) == 8
        names = start.name, end.name
        old = root.as_pointer()
        source = 'def preview() -> Float:\n    return 1.0\n'
        root = compiler.compile_source_in_tree(source, root, module_context='test:native_simulation').published_tree
        assert root.as_pointer() != old and modifier.node_group == root
        assert root.nodes[names[0]].paired_output == root.nodes[names[1]]
        assert evaluate() == initial
        root = compiler.compile_source_in_tree('x = cube(2)', root).published_tree
        assert modifier.node_group == root
        assert not any(n.bl_idname.startswith('GeometryNodeSimulation') for n in root.nodes)
        assert sum(n.bl_idname == 'GeometryNodeMeshCube' for n in root.nodes) == 1
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
