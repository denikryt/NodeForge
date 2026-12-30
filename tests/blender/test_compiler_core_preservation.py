"""Local preservation against the unchanged original after working construction."""

import bpy
import pytest

from NodeForge.workflow import compiler

SOURCE = """def entry(x: Float = 2.0, y: Float = 2.0, z: Float = 2.0) -> Geometry:
    return cube(x + y + z)
"""


def setup_root(name, source, origin):
    """Build a root with a manually positioned node, override, and output edge."""
    root = bpy.data.node_groups.new(name, "GeometryNodeTree")
    item = root.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    item_id = item.identifier
    root.nodes.new("NodeGroupOutput").is_active_output = True
    root = compiler.compile_source_in_tree(source, root, module_context=origin).published_tree
    call = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    for socket, value in zip(call.inputs, (9.0, 2.0, 10.0)):
        socket.default_value = value
    call.location = (123, -456)
    output = next(node for node in root.nodes if node.bl_idname == "NodeGroupOutput")
    link = root.links.new(call.outputs[0], output.inputs[item_id])
    link.is_muted = True
    return root


@pytest.mark.parametrize("mode", ["ROOT_REPLACEMENT", "GROUPS_ONLY"])
def test_local_prior_defaults_after_working_child_rebinding(mode):
    """Manual overrides win over defaulted arguments; current explicit input wins."""
    origin = "text:core-preservation-" + mode
    source = SOURCE + ("result = entry()\n" if mode == "ROOT_REPLACEMENT" else "")
    root = setup_root("Core local " + mode, source, origin)
    source = SOURCE.replace("2.0", "5.0") + ("result = entry(z=4.0)\n" if mode == "ROOT_REPLACEMENT" else "")
    result = compiler.compile_source_in_tree(source, root, module_context=origin)
    root = result.published_tree
    call = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    assert [socket.default_value for socket in call.inputs] == [9.0, 5.0, 4.0 if mode == "ROOT_REPLACEMENT" else 10.0]
    assert tuple(call.location) == (123, -456)
    assert len(root.links) == 1 and root.links[0].from_node == call and root.links[0].is_muted


def test_local_signature_change_keeps_output_boundary():
    """Match a uniquely corresponding call independently of its specialization."""
    origin = "text:core-signature-preservation"
    source = SOURCE + "result = entry()\n"
    root = setup_root("Core signature", source, origin)
    old_child = next(node.node_tree for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    outside = bpy.data.node_groups.new("Core signature outside", "GeometryNodeTree")
    other = outside.nodes.new("GeometryNodeGroup")
    other.node_tree = old_child
    updated = """def entry(x: Float = 5.0, extra: Float = 3.0) -> Geometry:
    return cube(x + extra)
result = entry()
"""
    result = compiler.compile_source_in_tree(updated, root, module_context=origin)
    root = result.published_tree
    call = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    assert call.node_tree != old_child and other.node_tree == old_child
    assert [socket.default_value for socket in call.inputs] == [9.0, 3.0]
    assert len(root.links) == 1 and root.links[0].from_node == call


def test_ambiguous_calls_do_not_receive_guessed_overrides():
    """Two indistinguishable shared calls are not paired by accidental node order."""
    root = bpy.data.node_groups.new("Core ambiguous calls", "GeometryNodeTree")
    origin = "text:core-ambiguous"
    source = SOURCE + "a = entry()\nb = entry()\n"
    root = compiler.compile_source_in_tree(source, root, module_context=origin).published_tree
    calls = [node for node in root.nodes if node.bl_idname == "GeometryNodeGroup"]
    calls[0].inputs[0].default_value = 9
    calls[1].inputs[0].default_value = 7
    root = compiler.compile_source_in_tree(source.replace("2.0", "5.0"), root, module_context=origin).published_tree
    assert [node.inputs[0].default_value for node in root.nodes if node.bl_idname == "GeometryNodeGroup"] == [5.0, 5.0]


def test_discard_after_final_reconciliation_leaves_prior_state(monkeypatch):
    """Final local reconciliation touches only working IDs, including selection."""
    from NodeForge.workflow import root_update
    root = setup_root("Core discard reconciled", SOURCE + "result = entry()\n", "text:core-discard-reconciled")
    old = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    before = tuple(socket.default_value for socket in old.inputs)
    old.select = False
    root.nodes.active = None
    original = root_update.reconcile_working_root
    def fail(*args, **kwargs):
        result = original(*args, **kwargs)
        assert tuple(socket.default_value for socket in old.inputs) == before
        assert root.links[0].is_muted
        assert root.nodes.active is None and not old.select
        raise RuntimeError("after final reconciliation")
    monkeypatch.setattr(root_update, "reconcile_working_root", fail)
    with pytest.raises(root_update.RootUpdateError, match="after final reconciliation") as caught:
        compiler.compile_source_in_tree(SOURCE.replace("2.0", "5.0") + "result = entry(z=4.0)\n",
                                        root, module_context="text:core-discard-reconciled")
    assert not caught.value.may_have_mutated
    assert tuple(socket.default_value for socket in old.inputs) == before
    assert root.links[0].is_muted and root.nodes.active is None


def test_local_overrides_compare_script_default_not_edited_interface():
    """Changing the physical interface default cannot redefine the previous source declaration."""
    root = setup_root("Core declared default", SOURCE, "text:core-declared-default")
    call = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    item = next(item for item in call.node_tree.interface.items_tree
                if item.item_type == "SOCKET" and item.in_out == "INPUT" and item.identifier == call.inputs[0].identifier)
    item.default_value = 9.0
    assert call.inputs[0].default_value == 9.0
    root = compiler.compile_source_in_tree(SOURCE.replace("2.0", "5.0"), root,
                                           module_context="text:core-declared-default").published_tree
    call = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    assert [socket.default_value for socket in call.inputs] == [9.0, 5.0, 10.0]


def test_ordinary_animated_node_does_not_reject_compilation():
    """Animation has no special compiler contract and cannot block root replacement."""
    root = bpy.data.node_groups.new('Core animated ordinary node', 'GeometryNodeTree')
    manual = root.nodes.new('ShaderNodeMath')
    assert manual.inputs[0].keyframe_insert(data_path='default_value', frame=1)
    assert root.animation_data is not None
    result = compiler.compile_source_in_tree('a = cube(2)', root)
    assert result.outcome == 'ROOT_REPLACEMENT'
    assert len(result.published_tree.nodes) == 1
    assert result.published_tree.nodes[0].bl_idname == 'GeometryNodeMeshCube'


def test_rebound_manual_multi_input_links_keep_native_order_and_muting():
    """Replayed links retain their original order after both child groups rebind."""
    from NodeForge.workflow.root_update import reconcile_working_root

    child = bpy.data.node_groups.new('Manual multi child', 'GeometryNodeTree')
    child.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    original = bpy.data.node_groups.new('Manual multi root', 'GeometryNodeTree')
    join = original.nodes.new('GeometryNodeJoinGeometry')
    for name in ('First', 'Second'):
        node = original.nodes.new('GeometryNodeGroup')
        node.name = name
        node.node_tree = child
        original.links.new(node.outputs[0], join.inputs[0])
    original.links[0].is_muted = True
    original.links[0].swap_multi_input_sort_id(original.links[1])
    expected = [(edge.from_node.name, edge.is_muted) for edge in
                sorted(join.inputs[0].links, key=lambda edge: edge.multi_input_sort_id)]
    replacement = child.copy()
    working = original.copy()
    try:
        for node in working.nodes:
            if node.bl_idname == 'GeometryNodeGroup':
                node.node_tree = replacement
        working.links.clear()
        assert reconcile_working_root(original, working, 'GROUPS_ONLY', {}, []) == 0
        actual = [(edge.from_node.name, edge.is_muted) for edge in sorted(
            working.nodes[join.name].inputs[0].links, key=lambda edge: edge.multi_input_sort_id,
        )]
        assert actual == expected
        assert [(edge.from_node.name, edge.is_muted) for edge in sorted(
            join.inputs[0].links, key=lambda edge: edge.multi_input_sort_id,
        )] == expected
    finally:
        for tree in (working, original, replacement, child):
            bpy.data.node_groups.remove(tree)
