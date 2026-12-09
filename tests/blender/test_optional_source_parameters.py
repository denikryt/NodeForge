"""Physical native omission and publication contracts for typed source parameters."""

import bpy
import pytest

from helpers import compile_root
from NodeForge.blender.interface import _get_group_input_declarations
from NodeForge.semantic.constants import TYPE_TOKEN_NAMES
from NodeForge.blender.nodes import _socket_type_for


def _compile(source, tree=None):
    """Publish source into a fresh or existing physical root."""
    if tree is None:
        tree = bpy.data.node_groups.new("NF_optional_test", "GeometryNodeTree")
    return compile_root(source, tree).published_tree


def _nodes(tree, kind):
    """Select nodes by native RNA class."""
    return [node for node in tree.nodes if node.bl_idname == kind]


@pytest.mark.parametrize("annotation,typ", TYPE_TOKEN_NAMES.items())
def test_grouped_omission_has_native_interface_and_real_output(annotation, typ):
    """No concrete default or external link is invented for any optional type."""
    tree = _compile(f"def f(x: {annotation}=None):\n    return x\na=f()")
    node, = _nodes(tree, "GeometryNodeGroup")
    item, = [item for item in node.node_tree.interface.items_tree
             if item.item_type == "SOCKET" and item.in_out == "INPUT"]
    assert item.socket_type == _socket_type_for(typ)
    assert not node.inputs[0].is_linked
    assert node.outputs[0].bl_idname == item.socket_type
    assert len(node.node_tree.links) == 1
    record, = _get_group_input_declarations(node.node_tree).values()
    assert record["has_default"] is False
    if annotation in {"Geometry", "Bundle"}:
        assert not hasattr(item, "default_value")
    elif annotation in {"Object", "Material"}:
        assert item.default_value is None and node.inputs[0].default_value is None


def test_group_interface_default_transition_preserves_socket_identity():
    """Concrete-to-native-to-concrete transitions keep physical metadata semantics."""
    prefix = "def f(x: Float={}):\n    return x\na=f()"
    tree = _compile(prefix.format("2.0"))
    node, = _nodes(tree, "GeometryNodeGroup")
    identifier = node.inputs[0].identifier
    for default, expected, authored in [("None", 0.0, False), ("4.0", 4.0, True)]:
        tree = _compile(prefix.format(default), tree)
        node, = _nodes(tree, "GeometryNodeGroup")
        assert node.inputs[0].identifier == identifier
        item, = [i for i in node.node_tree.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"]
        assert item.default_value == expected
        assert node.inputs[0].default_value == expected
        record, = _get_group_input_declarations(node.node_tree).values()
        assert record["has_default"] is authored


@pytest.mark.parametrize("call", ["f()", "f(None)"])
def test_grouped_omission_blocks_old_input_edge(call):
    """Rebuilding with no argument suppresses old boundary replay."""
    prefix = "def f(x: Geometry=None):\n    return x\n"
    tree = _compile(prefix + "output(f(input(Geometry)))")
    assert _nodes(tree, "GeometryNodeGroup")[0].inputs[0].is_linked
    tree = _compile(prefix + "output(" + call + ")", tree)
    assert not _nodes(tree, "GeometryNodeGroup")[0].inputs[0].is_linked
    tree = _compile(prefix + "output(f(input(Geometry)))", tree)
    assert _nodes(tree, "GeometryNodeGroup")[0].inputs[0].is_linked


def test_inline_optional_identity_output_preserves_ordinary_nodes():
    """A direct absent return preserves output schema and manual ordinary nodes."""
    prefix = "def f(x: Geometry=None, __inline__=True):\n    return join(x)\n"
    tree = _compile(prefix + "output(f(input(Geometry)))")
    manual = tree.nodes.new("GeometryNodeMeshCube")
    name = manual.name
    tree = _compile(prefix + "output(f())", tree)
    assert name in tree.nodes
    assert not _nodes(tree, "NodeGroupOutput")[0].inputs[0].is_linked
    assert len(_nodes(tree, "GeometryNodeMeshCube")) == 1
    assert not _nodes(tree, "GeometryNodeGroup")


def test_inline_multi_join_preserves_real_outputs_and_omits_links():
    """Arity controls Join node creation independently of physical absence."""
    prefix = "def f(x: Geometry=None, y: Geometry=None, __inline__=True):\n    return join(x,y)\n"
    tree = _compile(prefix + "output(f())")
    node, = _nodes(tree, "GeometryNodeJoinGeometry")
    assert not node.inputs[0].is_linked
    assert _nodes(tree, "NodeGroupOutput")[0].inputs[0].is_linked
    tree = _compile(prefix + "output(f(input(Geometry), cube()))", tree)
    assert len(_nodes(tree, "GeometryNodeJoinGeometry")[0].inputs[0].links) == 2
    tree = _compile(prefix + "output(f(None, cube()))", tree)
    node, = _nodes(tree, "GeometryNodeJoinGeometry")
    assert len(node.inputs[0].links) == 1
    assert node.inputs[0].links[0].from_node.bl_idname == "GeometryNodeMeshCube"


def test_nested_inline_actual_overrides_old_manual_default():
    """Inline contexts share explicit argument reconciliation intent."""
    prefix = "def g(x: Float=1.0):\n    return cube(x)\ndef f(__inline__=True):\n    return g({})\noutput(f())"
    tree = _compile(prefix.format("2.0"))
    _nodes(tree, "GeometryNodeGroup")[0].inputs[0].default_value = 7.0
    tree = _compile(prefix.format("4.0"), tree)
    assert _nodes(tree, "GeometryNodeGroup")[0].inputs[0].default_value == 4.0


@pytest.mark.parametrize("items,count", [("[x,y]", 1), ("[y,x]", 1), ("[x,x]", 0)])
def test_raw_multi_input_omits_only_absent_links(items, count):
    """Raw metadata records actual links rather than authored absent items."""
    from NodeForge.blender.raw_nodes import raw_node_spec
    tree = _compile(
        "def f(x: Geometry=None, y: Geometry=None, __inline__=True):\n"
        f"    return node('GeometryNodeJoinGeometry', inputs={{'Geometry':{items}}}, output='Geometry', typ=Geometry)\n"
        "output(f(y=cube()))"
    )
    node, = _nodes(tree, "GeometryNodeJoinGeometry")
    assert len(node.inputs[0].links) == count
    records = raw_node_spec(node)["inputs"]
    assert len(records) == bool(count)
    if count:
        assert records[0]["mode"] == "multi_link" and records[0]["links"] == count


def test_mixed_named_inline_results_preserve_exact_output_links():
    """Absent aliases traverse required parameters, named results and direct outputs."""
    tree = _compile('''def inner(x: Geometry, __inline__=True):
    alias=x
    return {"empty":alias,"real":cube()}
def outer(x: Geometry=None, __inline__=True):
    r=inner(x)
    return {"empty":r.empty,"real":r.real}
r=outer()
output({"Missing":r.empty,"Present":r.real})''')
    node, = _nodes(tree, "NodeGroupOutput")
    assert not node.inputs["Missing"].is_linked
    assert node.inputs["Present"].is_linked
    assert not _nodes(tree, "GeometryNodeGroup")


def test_forward_absence_into_required_grouped_parameter():
    """A typed supplied expression remains legal even with no producer."""
    tree = _compile('''def inner(x: Geometry):
    return x
def outer(x: Geometry=None, __inline__=True):
    return inner(x)
output(outer())''')
    node, = _nodes(tree, "GeometryNodeGroup")
    assert not node.inputs[0].is_linked
    assert node.outputs[0].is_linked
    assert len(node.node_tree.links) == 1
