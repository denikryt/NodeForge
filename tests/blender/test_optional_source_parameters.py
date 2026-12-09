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
