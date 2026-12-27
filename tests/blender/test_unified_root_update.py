"""Rev5 root replacement invariants on Blender 5.2 physical datablocks."""

from helpers import *

from NodeForge.blender import root_candidate
from NodeForge.workflow import root_update
from NodeForge.blender.interface import _interface_signature


def _root(name):
    """Create an eligible root with a real geometry interface and structural I/O."""
    tree = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    tree.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    output = tree.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    tree.interface.new_socket(name='Strength', in_out='INPUT', socket_type='NodeSocketFloat').default_value = 2.5
    inlet = tree.nodes.new('NodeGroupInput')
    outlet = tree.nodes.new('NodeGroupOutput')
    outlet.is_active_output = True
    inlet.location = (-800, 60)
    outlet.location = (800, 60)
    return tree, inlet, outlet


def _interface(tree):
    """Return socket contract preserving identifiers, order and default values."""
    return _interface_signature(tree)


def test_update_preserves_root_interface_io_custom_props_and_replaces_manual_group_chain():
    """Root users/structural I/O survive while every old ordinary node is replaced."""
    tree, inlet, outlet = _root('NFR5_base_manual_chain')
    tree['user_marker'] = 'keep me'
    cube = tree.nodes.new('GeometryNodeMeshCube')
    sub = bpy.data.node_groups.new('NFR5_manual_sub', 'GeometryNodeTree')
    sub.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    sub.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    manual = tree.nodes.new('GeometryNodeGroup')
    manual.node_tree = sub
    transform = tree.nodes.new('GeometryNodeTransform')
    tree.links.new(cube.outputs['Mesh'], manual.inputs['Geometry'])
    tree.links.new(manual.outputs['Geometry'], transform.inputs['Geometry'])
    tree.links.new(transform.outputs['Geometry'], outlet.inputs['Geometry'])
    old = {node.as_pointer() for node in (cube, manual, transform)}
    io = {inlet.name, outlet.name}
    signature = _interface(tree)
    ptr = tree.as_pointer()
    obj = bpy.data.objects.new('NFR5_modifier_obj', bpy.data.meshes.new('NFR5_modifier_mesh'))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('Geometry', 'NODES')
    mod.node_group = tree
    input_item = next(item for item in tree.interface.items_tree if item.item_type == 'SOCKET' and item.in_out == 'INPUT' and item.name == 'Strength')
    input_identifier = input_item.identifier
    # Some background Blender builds disallow ID properties on a bare NodesModifier.
    try:
        mod[input_identifier] = 7.0
        input_value_supported = True
    except TypeError:
        input_value_supported = False
    outer = bpy.data.node_groups.new('NFR5_outer', 'GeometryNodeTree')
    external = outer.nodes.new('GeometryNodeGroup')
    external.node_tree = tree
    result = compile_root('a = cube(2)\n', tree)
    tree = result.published_tree
    inlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupInput")
    outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
    assert result.target is tree
    assert tree.as_pointer() != ptr and tree['user_marker'] == 'keep me'
    assert _interface(tree) == signature
    assert {node.name for node in tree.nodes if node.bl_idname in {'NodeGroupInput', 'NodeGroupOutput'}} == io
    assert not old.intersection(node.as_pointer() for node in tree.nodes)
    assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in tree.nodes) == 1
    assert all(node.bl_idname != 'GeometryNodeGroup' for node in tree.nodes)
    assert mod.node_group.as_pointer() == tree.as_pointer()
    if input_value_supported:
        assert mod[input_identifier] == 7.0
    assert external.node_tree is tree
    assert result.skipped_boundary_links == 1  # Removed Transform cannot match Cube.
    bpy.data.objects.remove(obj, do_unlink=True)


def test_update_keeps_direct_io_link_and_frame_parented_io_absolute_position():
    """Detaching structural I/O from deleted Frames preserves position and I/O edges."""
    tree, inlet, outlet = _root('NFR5_frame_io')
    frame = tree.nodes.new('NodeFrame')
    frame.location = (120, 100)
    outlet.parent = frame
    outlet.location = (350, -100)
    before = tuple(root_update._point(node) for node in (inlet, outlet))
    tree.links.new(inlet.outputs['Geometry'], outlet.inputs['Geometry'])
    result = compile_root('a = cube(1)\n', tree)
    tree = result.published_tree
    inlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupInput")
    outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
    assert result.skipped_boundary_links == 0
    assert outlet.parent is None
    assert tuple(root_update._point(node) for node in (inlet, outlet)) == before
    assert any(link.from_node.as_pointer() == inlet.as_pointer() and link.to_node.as_pointer() == outlet.as_pointer() for link in tree.links)
    assert all(node.bl_idname != 'NodeFrame' for node in tree.nodes)


def test_update_reconnects_unique_compatible_boundary_and_reuses_position():
    """A uniquely matched ordinary Cube retains I/O wiring and its absolute position."""
    tree, inlet, outlet = _root('NFR5_link_match')
    old = tree.nodes.new('GeometryNodeMeshCube')
    old.location = (333, 177)
    tree.links.new(old.outputs['Mesh'], outlet.inputs['Geometry'])
    result = compile_root('a = cube(3)\n', tree)
    tree = result.published_tree
    inlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupInput")
    outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
    cube, = [node for node in tree.nodes if node.bl_idname == 'GeometryNodeMeshCube']
    assert root_update._point(cube) == (333, 177)
    assert result.skipped_boundary_links == 0
    assert any(link.from_node.as_pointer() == cube.as_pointer() and link.to_node.as_pointer() == outlet.as_pointer() for link in tree.links)


def test_update_skips_ambiguous_old_boundary_without_guessing():
    """A shape with two competing Cubes does not assign a previous Cube's I/O edge."""
    tree, inlet, outlet = _root('NFR5_skip_ambiguous')
    old = tree.nodes.new('GeometryNodeMeshCube')
    tree.links.new(old.outputs['Mesh'], outlet.inputs['Geometry'])
    result = compile_root('a = cube(1)\nb = cube(2)\n', tree)
    tree = result.published_tree
    inlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupInput")
    outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
    assert result.skipped_boundary_links == 1
    assert not outlet.inputs['Geometry'].is_linked
    assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in tree.nodes) == 2


def test_compile_twice_no_accumulation():
    """Two Updates overwrite ordinary nodes; Compile alone remains append-only."""
    tree, _, _ = _root('NFR5_repeat_update')
    tree = compile_root('a = cube(1)\nb = cube(2)', tree).published_tree
    tree = compile_root('a = cube(7)\nb = cube(8)', tree).published_tree
    assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in tree.nodes) == 2
    tree = compile_root('a = cube(1)', tree).published_tree
    assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in tree.nodes) == 1


def test_compile_definition_only_and_zero_node_source_preserves_manual_root():
    """Group-only Compile publishes definitions without clearing ordinary root nodes."""
    tree, inlet, outlet = _root('NFR5_definitions')
    old = tree.nodes.new('GeometryNodeMeshCube')
    tree = compile_root('def make_cube() -> Geometry:\n    return cube(1)\n', tree).published_tree
    inlet, outlet, old = (next(n for n in tree.nodes if n.bl_idname == typ) for typ in ("NodeGroupInput", "NodeGroupOutput", "GeometryNodeMeshCube"))
    placed, = [node for node in tree.nodes if node.bl_idname == 'GeometryNodeGroup']
    assert placed.node_tree == published_entry(tree, 'make_cube')
    tree = compile_root('FLAG = False\n', tree).published_tree
    assert {node.as_pointer() for node in tree.nodes} == {node.as_pointer() for node in (inlet, outlet, old, placed)}


@pytest.mark.parametrize('source', ['', '  \n  ', 'x = unknown(1)', 'output(value=1)', 'x = input_float("x")'])
def test_update_rejects_invalid_source_before_root_mutation(source):
    """Missing, semantic-invalid or unsupported direct syntax cannot change any root node."""
    tree, inlet, outlet = _root('NFR5_invalid_source')
    old = tree.nodes.new('GeometryNodeMeshCube')
    ids = {node.as_pointer() for node in tree.nodes}
    with pytest.raises(CompileError):
        tree = compile_root(source, tree).published_tree
    assert ids == {node.as_pointer() for node in tree.nodes}
    assert len(bpy.data.node_groups.get(tree.name).nodes) == 3


def test_update_rejects_function_private_and_mesh_compute_root_before_mutation():
    """Direct API rejects authoritative function, transaction and compute ownership."""
    from NodeForge.blender.group_authority import mark_transaction_private
    for name, key, value in (
        ('NFR5_function', 'nodeforge_function_root_owner_id', 'owner'),
        ('NFR5_compute', 'nodeforge_mesh_compute_stage_v1', 'stage'),
    ):
        tree, inlet, outlet = _root(name)
        tree[key] = value
        with pytest.raises(CompileError):
            tree = compile_root('a = cube(1)', tree).published_tree
        assert {node.as_pointer() for node in tree.nodes} == {inlet.as_pointer(), outlet.as_pointer()}
    tree, inlet, outlet = _root('NFR5_private')
    mark_transaction_private(tree)
    with pytest.raises(CompileError):
        tree = compile_root('a = cube(1)', tree).published_tree
    assert len(tree.nodes) == 2


def test_staging_error_preserves_old_graph_and_removes_private_backup(monkeypatch):
    """A second-node lowering fault removes only staged root nodes and copy."""
    from NodeForge.blender import ir_lowering
    tree, inlet, outlet = _root('NFR5_stage_failure')
    old = tree.nodes.new('GeometryNodeMeshCube')
    tree.links.new(old.outputs['Mesh'], outlet.inputs['Geometry'])
    pointers = {node.as_pointer() for node in tree.nodes}
    groups = {g.as_pointer() for g in bpy.data.node_groups}
    original = ir_lowering._cube_geometry
    count = 0

    def injected(*args, **kwargs):
        """Fail the second generated Cube after its physical insertion."""
        nonlocal count
        result = original(*args, **kwargs)
        count += 1
        if count == 2:
            raise RuntimeError('NFR5 stage failure')
        return result

    monkeypatch.setattr(ir_lowering, '_cube_geometry', injected)
    with pytest.raises(root_update.RootUpdateError, match='NFR5 stage failure') as info:
        tree = compile_root('a = cube(1)\nb = cube(2)\n', tree).published_tree
    assert not info.value.may_have_mutated
    assert pointers == {node.as_pointer() for node in tree.nodes}
    assert len(tree.links) == 1 and tree.links[0].from_node.as_pointer() == old.as_pointer()
    assert {g.as_pointer() for g in bpy.data.node_groups} == groups


def test_update_frame_and_distinct_type_layout_without_guessing():
    """A sole matching type moves; duplicated types in changed shapes keep new layout."""
    tree, _, _ = _root('NFR5_layout')
    first = tree.nodes.new('GeometryNodeMeshCube')
    first.location = (901, 901)
    second = tree.nodes.new('GeometryNodeTransform')
    second.location = (432, 211)
    tree = compile_root('a = cube(1)\nb = cube(2)\nc = transform(a)', tree).published_tree
    transforms = [node for node in tree.nodes if node.bl_idname == 'GeometryNodeTransform']
    assert len(transforms) == 1 and root_update._point(transforms[0]) == (432, 211)
    assert all(root_update._point(node) != (901, 901)
               for node in tree.nodes if node.bl_idname == 'GeometryNodeMeshCube')


def test_directed_boundary_preserves_output_and_skips_occupied_input():
    """Only the old incoming I/O edge conflicts with a new compiler-owned input."""
    tree, inlet, outlet = _root('NFR5_directed_boundary')
    old = tree.nodes.new('GeometryNodeTransform')
    tree.links.new(inlet.outputs['Geometry'], old.inputs['Geometry'])
    tree.links.new(old.outputs['Geometry'], outlet.inputs['Geometry'])
    result = compile_root('a = cube(1)\nb = transform(a)', tree)
    tree = result.published_tree
    inlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupInput")
    outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
    transform, = (n for n in tree.nodes if n.bl_idname == 'GeometryNodeTransform')
    assert result.skipped_boundary_links == 1
    assert any(link.from_node.bl_idname == 'GeometryNodeMeshCube'
               and link.to_node.as_pointer() == transform.as_pointer() for link in tree.links)
    assert any(link.from_node.as_pointer() == transform.as_pointer()
               and link.to_node.as_pointer() == outlet.as_pointer() for link in tree.links)
    assert not any(link.from_node.as_pointer() == inlet.as_pointer()
                   and link.to_node.as_pointer() == transform.as_pointer() for link in tree.links)


def test_layout_identical_shapes_reuses_ordered_duplicate_positions():
    """Positional duplicate mapping is valid only when the entire old/new shape agrees."""
    tree, _, _ = _root('NFR5_ordered_duplicate')
    a, b = (tree.nodes.new('GeometryNodeMeshCube') for _ in range(2))
    a.location, b.location = (25, 55), (625, -75)
    tree = compile_root('a = cube(1)\nb = cube(2)', tree).published_tree
    positions = [root_update._point(n) for n in tree.nodes if n.bl_idname == 'GeometryNodeMeshCube']
    assert positions == [(25, 55), (625, -75)]


def test_root_update_preserves_function_identity_body_reload_and_signature_change():
    """Nested functions share existing canonical materialization semantics."""
    tree, _, _ = _root('NFR5_nested_function_updates')
    context = 'NFR5_function_source_owner'
    def source(scalar_type, body):
        """Build a canonical definition with controlled type and body changes."""
        return (f'def change(value: {scalar_type}) -> Float:\n'
                f'    return {body}\n'
                'y = change(2)\n')

    tree = compile_root(source('Float', 'value + 1'), tree, module_context=context).published_tree
    old_group = next(n.node_tree for n in tree.nodes if n.bl_idname == 'GeometryNodeGroup')
    group_pointer = old_group.as_pointer()
    tree = compile_root(source('Float', 'value * 3'), tree, module_context=context).published_tree
    new_group = next(n.node_tree for n in tree.nodes if n.bl_idname == 'GeometryNodeGroup')
    assert new_group.as_pointer() != group_pointer
    tree = compile_root(source('Int', 'value + 5'), tree, module_context=context).published_tree
    new_group = next(n.node_tree for n in tree.nodes if n.bl_idname == 'GeometryNodeGroup')
    assert new_group is not None and len([n for n in tree.nodes if n.bl_idname == 'GeometryNodeGroup']) == 1
    assert any(item.item_type == "SOCKET" and item.in_out == "INPUT"
               and item.socket_type == "NodeSocketInt" for item in new_group.interface.items_tree)


def test_raw_math_staged_once_and_retained_without_copying():
    """A raw ShaderNodeMath remains the physical staged node after old cutover."""
    tree, _, _ = _root('NFR5_raw_math')
    tree.nodes.new('GeometryNodeMeshCube')
    src = ('x = node("ShaderNodeMath", props={"operation": "ADD"}, '
           'inputs={ID("Value_001"): 2.0}, output=ID("Value"), typ=Float)\n')
    tree = compile_root(src, tree).published_tree
    math_nodes = [n for n in tree.nodes if n.bl_idname == 'ShaderNodeMath']
    assert len(math_nodes) == 1
    assert math_nodes[0].operation == 'ADD'
    first_pointer = math_nodes[0].as_pointer()
    tree = compile_root(src, tree).published_tree
    math_nodes = [n for n in tree.nodes if n.bl_idname == 'ShaderNodeMath']
    assert len(math_nodes) == 1 and math_nodes[0].as_pointer() != first_pointer


def test_raw_socket_availability_failure_preserves_original_root(monkeypatch):
    """An unreadable disabled socket must not shift a later raw positional input."""
    from NodeForge.blender import raw_nodes

    tree, _, _ = _root('NFR5_raw_availability_failure')
    source = ('x = node("ShaderNodeTexNoise", props={"noise_dimensions": "2D"}, '
              'inputs={2: 3.5}, output="Factor", typ=Float)\n')
    tree = compile_root(source, tree).published_tree
    name = tree.name
    original_pointer = tree.as_pointer()
    node, = [item for item in tree.nodes if item.bl_idname == 'ShaderNodeTexNoise']
    disabled = next(socket for socket in node.inputs if socket.identifier == 'W')
    assert disabled.is_unavailable
    assert node.inputs['Detail'].default_value == 3.5
    scale = node.inputs['Scale'].default_value
    original_spec = raw_nodes.raw_node_spec(node)
    assert original_spec['inputs'][0]['socket'].identifier == 'Detail'
    before = {group.as_pointer() for group in bpy.data.node_groups}
    fault = RuntimeError('injected raw socket availability read failure')
    socket_type = type(disabled)
    real_get = socket_type.__getattribute__
    reads = 0

    def fail_read(socket, attr):
        """Fail availability only on the disabled W socket in a new candidate."""
        nonlocal reads
        if (attr == 'is_unavailable' and socket.identifier == 'W'
                and socket.node.bl_idname == 'ShaderNodeTexNoise'
                and socket.node.id_data.as_pointer() != original_pointer):
            reads += 1
            raise fault
        return real_get(socket, attr)

    try:
        changed = source.replace('3.5', '4.5')
        with monkeypatch.context() as patch:
            patch.setattr(socket_type, '__getattribute__', fail_read)
            with pytest.raises(root_update.RootUpdateError, match=str(fault)) as caught:
                compile_root(changed, tree)
        assert caught.value.__cause__ is fault
        assert not caught.value.may_have_mutated
        assert reads
        assert {group.as_pointer() for group in bpy.data.node_groups} == before
        assert bpy.data.node_groups[name].as_pointer() == original_pointer
        assert raw_nodes.raw_node_spec(node) == original_spec
        assert node.inputs['Detail'].default_value == 3.5
        assert node.inputs['Scale'].default_value == scale
        tree = compile_root(changed, tree).published_tree
        node, = [item for item in tree.nodes if item.bl_idname == 'ShaderNodeTexNoise']
        assert node.inputs['Detail'].default_value == 4.5
        assert node.inputs['Scale'].default_value == scale
    finally:
        bpy.data.node_groups.remove(bpy.data.node_groups[name])


def test_private_root_staging_preserves_manual_group_chain(monkeypatch):
    """Private lowering sees an isolated stage; old manual graph remains unchanged."""
    from NodeForge.blender import direct_composition
    tree, _, outlet = _root('NFR5_manual_group_staging')
    manual = bpy.data.node_groups.new('NFR5_manual_nested', 'GeometryNodeTree')
    manual.interface.new_socket(name='Geometry', in_out='INPUT', socket_type='NodeSocketGeometry')
    manual.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    cube = tree.nodes.new('GeometryNodeMeshCube')
    nested = tree.nodes.new('GeometryNodeGroup')
    nested.node_tree = manual
    moved = tree.nodes.new('GeometryNodeTransform')
    tree.links.new(cube.outputs['Mesh'], nested.inputs['Geometry'])
    tree.links.new(nested.outputs['Geometry'], moved.inputs['Geometry'])
    tree.links.new(moved.outputs['Geometry'], outlet.inputs['Geometry'])
    old_ptrs = {node.as_pointer() for node in (cube, nested, moved)}
    old_links = len(tree.links)
    original = direct_composition.lower_prepared_root_body
    seen = False

    def observe(*args, **kwargs):
        """Inspect the root during the successful staging boundary."""
        nonlocal seen
        result = original(*args, **kwargs)
        stage = args[1]
        seen = (stage is not tree and old_ptrs.issubset({node.as_pointer() for node in tree.nodes})
                and len(tree.links) == old_links)
        assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in tree.nodes) == 1
        assert sum(node.bl_idname == 'GeometryNodeMeshCube' for node in stage.nodes) == 1
        return result

    monkeypatch.setattr(root_candidate, 'lower_prepared_root_body', observe)
    tree = compile_root('a = cube(9)\n', tree).published_tree
    assert seen
    assert not old_ptrs.intersection(node.as_pointer() for node in tree.nodes)


def test_direct_lowering_with_caller_transaction_does_not_commit(monkeypatch):
    """An externally owned transaction remains open after successful direct lowering."""
    from NodeForge.blender.group_backend import BlenderGroupBuildTransaction
    from NodeForge.blender.direct_composition import lower_prepared_root_body
    from NodeForge.blender.ir_lowering import RootInputEndpoint
    target, _, _ = _root('NFR5_owned_lowering')
    attempt = compiler.prepare_direct_source('a = cube(4)', target)
    tx = BlenderGroupBuildTransaction()
    lower_prepared_root_body(attempt.prepared, target, attempt.backend, attempt.session,
                             transaction=tx, root_input_endpoint=RootInputEndpoint())
    assert not tx._closed
    assert sum(n.bl_idname == 'GeometryNodeMeshCube' for n in target.nodes) == 1
    tx.rollback()
    assert tx._closed


def test_repeat_pair_stages_and_survives_physical_cutover_twice():
    """Paired Repeat input/output nodes remain functional without copying on success."""
    tree, _, _ = _root('NFR5_runtime_repeat')
    tree.nodes.new('GeometryNodeMeshCube')
    source = ('x = 0\n'
              'for i in repeat_range(3):\n'
              '    x = x + 1\n')
    tree = compile_root(source, tree).published_tree
    pair = [node for node in tree.nodes if node.bl_idname in
            {'GeometryNodeRepeatInput', 'GeometryNodeRepeatOutput'}]
    assert len(pair) == 2
    start, = (n for n in pair if n.bl_idname == 'GeometryNodeRepeatInput')
    end, = (n for n in pair if n.bl_idname == 'GeometryNodeRepeatOutput')
    assert start.paired_output.as_pointer() == end.as_pointer()
    tree = compile_root(source, tree).published_tree
    pair = [node for node in tree.nodes if node.bl_idname in
            {'GeometryNodeRepeatInput', 'GeometryNodeRepeatOutput'}]
    assert len(pair) == 2
    start, = (n for n in pair if n.bl_idname == 'GeometryNodeRepeatInput')
    end, = (n for n in pair if n.bl_idname == 'GeometryNodeRepeatOutput')
    assert start.paired_output.as_pointer() == end.as_pointer()


def test_update_accepts_import_and_rejects_missing_import_without_root_change(tmp_path, monkeypatch):
    """Update reuses the Local module resolver and preflights unresolved imports."""
    from NodeForge.environment import local_sources
    monkeypatch.setattr(local_sources, '_default_local_catalog_dir', lambda: tmp_path)
    monkeypatch.setattr(local_sources, '_local_sources_registry_path', lambda: tmp_path / 'registry.json')
    (tmp_path / 'shapes.nf').write_text('def model() -> Geometry:\n    return cube(2)\n')
    tree, _, _ = _root('NFR5_import_source')
    tree = compile_root('from local import shapes\nx = shapes.model()\n', tree).published_tree
    assert sum(n.bl_idname == 'GeometryNodeGroup' for n in tree.nodes) == 1
    before = {n.as_pointer() for n in tree.nodes}
    with pytest.raises(CompileError):
        tree = compile_root('from local import missing_module\nx = missing_module.model()', tree).published_tree
    assert before == {n.as_pointer() for n in tree.nodes}


def test_linked_root_rejected_before_materialization(tmp_path):
    """Blender library-linked GeometryNodeTree is not an editable root target."""
    tree, _, _ = _root('NFR5_library_source')
    tree.use_fake_user = True
    pathname = tmp_path / 'external_root.blend'
    assert bpy.ops.wm.save_as_mainfile(filepath=str(pathname), copy=True) == {'FINISHED'}
    with bpy.data.libraries.load(str(pathname), link=True) as (src, dst):
        dst.node_groups = [tree.name]
    linked = dst.node_groups[0]
    assert linked is not None and linked.library is not None
    with pytest.raises(CompileError, match='linked or read-only'):
        linked = compile_root('a = cube(1)', linked).published_tree
    assert len(linked.nodes) == 2


def test_root_update_owns_one_transaction_and_cleans_failed_lowering(monkeypatch):
    """A lowering failure is cleaned and rolled back once by the outer root owner."""
    from NodeForge.blender import direct_composition
    from NodeForge.blender.group_backend import BlenderGroupBuildTransaction

    tree, _, outlet = _root('NFR5_single_attempt_owner')
    old = tree.nodes.new('GeometryNodeMeshCube')
    tree.links.new(old.outputs['Mesh'], outlet.inputs['Geometry'])
    old_pointers = {node.as_pointer() for node in tree.nodes}
    old_groups = {group.as_pointer() for group in bpy.data.node_groups}
    transactions = []
    rollbacks = []
    commits = []

    class ObservedTransaction(BlenderGroupBuildTransaction):
        """Count the transaction transitions for one root-producing attempt."""

        def __init__(self):
            super().__init__()
            transactions.append(self)

        def rollback(self):
            rollbacks.append(self)
            return super().rollback()

        def commit(self):
            commits.append(self)
            return super().commit()

    original_lower = direct_composition.lower_body

    def fail_after_lowering(*args, **kwargs):
        """Raise only after the real lowerer has inserted its ordinary node."""
        original_lower(*args, **kwargs)
        raise RuntimeError('single-owner staged failure')

    monkeypatch.setattr(root_update, 'BlenderGroupBuildTransaction', ObservedTransaction)
    monkeypatch.setattr(direct_composition, 'lower_body', fail_after_lowering)
    with pytest.raises(root_update.RootUpdateError, match='single-owner staged failure') as info:
        tree = compile_root('a = cube(2)\n', tree).published_tree
    assert info.value.may_have_mutated is False
    assert len(transactions) == 1
    assert rollbacks == transactions and commits == []
    assert transactions[0]._closed
    assert {node.as_pointer() for node in tree.nodes} == old_pointers
    assert len(tree.links) == 1 and tree.links[0].from_node.as_pointer() == old.as_pointer()
    assert {group.as_pointer() for group in bpy.data.node_groups} == old_groups


def test_root_lowerer_propagates_without_owning_node_or_transaction_cleanup(monkeypatch):
    """Direct lowering leaves both failure cleanup and transaction closure to its caller."""
    from NodeForge.blender import direct_composition
    from NodeForge.blender.group_backend import BlenderGroupBuildTransaction
    from NodeForge.blender.ir_lowering import RootInputEndpoint

    tree, _, _ = _root('NFR5_lowering_delegates_failures')
    attempt = compiler.prepare_direct_source('a = cube(3)', tree)
    tx = BlenderGroupBuildTransaction()
    old_pointers = {node.as_pointer() for node in tree.nodes}

    def fail_with_created_node(context, *_args, **_kwargs):
        """Simulate a backend failure after inserting a physical node."""
        context.group.nodes.new('GeometryNodeMeshCube')
        raise RuntimeError('caller must clean this node')

    monkeypatch.setattr(direct_composition, 'lower_body', fail_with_created_node)
    with pytest.raises(RuntimeError, match='caller must clean this node'):
        direct_composition.lower_prepared_root_body(
            attempt.prepared, tree, attempt.backend, attempt.session,
            transaction=tx, root_input_endpoint=RootInputEndpoint(),
        )
    assert tx._closed is False
    assert len([node for node in tree.nodes if node.as_pointer() not in old_pointers]) == 1
    # Explicitly emulate the only supported caller's cleanup policy in this test.
    for node in tuple(tree.nodes):
        if node.as_pointer() not in old_pointers:
            tree.nodes.remove(node)
    tx.rollback()
    assert tx._closed
    assert {node.as_pointer() for node in tree.nodes} == old_pointers


def test_update_preserves_contextual_position_link_vs_true_omission_and_schema_v2():
    """A replaced raw node retains the precise present/absent input contract."""
    from NodeForge.blender import raw_nodes

    tree, _, outlet = _root('NFR5_constant_position_update')
    explicit = ('base = cube(2)\n'
                'result = node("GeometryNodeSetPosition", '
                'inputs={"Geometry": base, "Position": vector(0, 0, 0)}, '
                'output="Geometry", typ=Geometry)\n')
    omitted = ('base = cube(2)\n'
               'result = node("GeometryNodeSetPosition", '
               'inputs={"Geometry": base}, output="Geometry", typ=Geometry)\n')

    def contract(node, identifier):
        spec = raw_nodes.raw_node_spec(node)
        assert spec['schema_version'] == raw_nodes.RAW_SCHEMA_VERSION == 2
        return next((row for row in spec['inputs']
                     if row['socket'].identifier == identifier), None)

    def setpos():
        nodes = [node for node in tree.nodes if node.bl_idname == 'GeometryNodeSetPosition']
        assert len(nodes) == 1
        return nodes[0]

    def vertices(obj):
        bpy.context.view_layer.update()
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh = evaluated.to_mesh()
        try:
            return [tuple(round(float(x), 4) for x in v.co) for v in mesh.vertices]
        finally:
            evaluated.to_mesh_clear()

    obj = bpy.data.objects.new('NFR5_position_obj', bpy.data.meshes.new('NFR5_position_mesh'))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('Nodes', 'NODES')
    mod.node_group = tree
    try:
        tree = compile_root(explicit, tree).published_tree
        outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
        node = setpos()
        tree.links.new(node.outputs['Geometry'], outlet.inputs['Geometry'])
        assert node.inputs['Position'].is_linked
        assert contract(node, 'Position')['mode'] == raw_nodes.INPUT_SINGLE_LINK
        assert set(vertices(obj)) == {(0.0, 0.0, 0.0)}
        tree = compile_root(omitted, tree).published_tree
        outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
        node = setpos()
        assert not node.inputs['Position'].is_linked
        assert contract(node, 'Position') is None
        assert outlet.inputs['Geometry'].is_linked
        assert len(set(vertices(obj))) == 8
        tree = compile_root(explicit, tree).published_tree
        outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
        node = setpos()
        assert node.inputs['Position'].is_linked
        assert contract(node, 'Position')['mode'] == raw_nodes.INPUT_SINGLE_LINK
        assert set(vertices(obj)) == {(0.0, 0.0, 0.0)}
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)


def test_update_failed_constant_delivery_keeps_published_nodes_and_realization(monkeypatch):
    """An adapter failure in a staged candidate must not alter the old tree."""
    from NodeForge.blender import raw_nodes

    tree, _, outlet = _root('NFR5_constant_failure_update')
    old = ('base = cube(2)\n'
           'result = node("GeometryNodeSetPosition", '
           'inputs={"Geometry": base, "Position": vector(0, 0, 0)}, '
           'output="Geometry", typ=Geometry)\n')
    tree = compile_root(old, tree).published_tree
    outlet = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
    node, = [item for item in tree.nodes if item.bl_idname == 'GeometryNodeSetPosition']
    tree.links.new(node.outputs['Geometry'], outlet.inputs['Geometry'])
    ids = {item.as_pointer() for item in tree.nodes}
    links = {(link.from_socket.as_pointer(), link.to_socket.as_pointer()) for link in tree.links}
    spec_before = raw_nodes.raw_node_spec(node)
    group_refs = {g.as_pointer() for g in bpy.data.node_groups}
    real_deliver = raw_nodes.deliver_input

    def failing_delivery(group, socket, operand, *, context='node input'):
        result = real_deliver(group, socket, operand, context=context)
        if socket.identifier == 'Position' and socket.node.bl_idname == 'GeometryNodeSetPosition':
            raise RuntimeError('injected deferred constant candidate failure')
        return result

    monkeypatch.setattr(raw_nodes, 'deliver_input', failing_delivery)
    with pytest.raises(root_update.RootUpdateError, match='injected deferred constant candidate failure'):
        tree = compile_root(old.replace('cube(2)', 'cube(3)'), tree).published_tree
    node, = [item for item in tree.nodes if item.bl_idname == 'GeometryNodeSetPosition']
    assert ids == {item.as_pointer() for item in tree.nodes}
    assert links == {(link.from_socket.as_pointer(), link.to_socket.as_pointer()) for link in tree.links}
    assert raw_nodes.raw_node_spec(node) == spec_before
    assert group_refs == {g.as_pointer() for g in bpy.data.node_groups}
