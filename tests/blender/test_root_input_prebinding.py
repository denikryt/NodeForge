"""Native prebinding of an accepted hidden incoming Geometry declaration."""

import bpy
import pytest

from NodeForge.blender.ir_lowering import BlenderIRLoweringContext, lower_body
from NodeForge.blender.values import make_value
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.tests.unit.test_root_input_semantics import _prepare


def test_geometry_uses_prebound_socket_without_creating_nodes():
    """Both reads consume one real working-tree socket; incompatible bindings fail."""
    tree = bpy.data.node_groups.new("RootInputPrebinding", "GeometryNodeTree")
    try:
        tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        tree.interface.new_socket(name="Float", in_out="INPUT", socket_type="NodeSocketFloat")
        node = tree.nodes.new("NodeGroupInput")
        body = _prepare("a=input(Geometry)\nb=input(Geometry)").body
        declaration = body.statements[0]
        context = BlenderIRLoweringContext(tree, {})
        with pytest.raises(CompileError, match="prebound"):
            lower_body(context, body, {})
        with pytest.raises(CompileError, match="prebound"):
            lower_body(context, body, {declaration.target_binding_id: make_value(node.outputs[1], NFType.FLOAT)})
        result = lower_body(context, body, {declaration.target_binding_id: make_value(node.outputs[0], NFType.GEOMETRY)})
        assert result.runtime_bindings[body.statements[1].binding_id].socket == node.outputs[0]
        assert result.runtime_bindings[body.statements[2].binding_id].socket == node.outputs[0]
        assert len(tree.nodes) == 1
    finally:
        bpy.data.node_groups.remove(tree)
