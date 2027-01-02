"""Regression coverage for shared optional operand materialization and delivery."""

import bpy
import pytest

from helpers import compile_root
from NodeForge.blender.geometry import _points_geometry
from NodeForge.blender.constant_nodes import _int_value, _value
from NodeForge.blender.values import AbsentOperand, DeferredConstant
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType


@pytest.mark.parametrize("kind,expected", [
    ("negative", 0),
    ("fractional", 3),
    ("deferred", 4),
    ("runtime_int", "FunctionNodeInputInt"),
    ("runtime_float", "ShaderNodeValue"),
    ("absent_int", None),
    ("absent_float", None),
])
def test_points_count_uses_existing_native_delivery(kind, expected):
    """Count retains numeric normalization, native conversion and omission."""
    tree = bpy.data.node_groups.new("NF_points_count", "GeometryNodeTree")
    try:
        native_count = tree.nodes.new("GeometryNodeMeshLine").inputs[0].default_value
        intents = {}
        if kind == "runtime_int":
            count = _int_value(tree, 3)
        elif kind == "runtime_float":
            count = _value(tree, 3.5)
        elif kind.startswith("absent"):
            typ = NFType.INT if kind == "absent_int" else NFType.FLOAT
            count = AbsentOperand(typ, tree, intents)
        else:
            count = {"negative": -2, "fractional": 3.75,
                     "deferred": DeferredConstant(NFType.FLOAT, 4.5)}[kind]
        result = _points_geometry(tree, count)
        socket = result.socket.node.inputs[0]
        assert tuple(result.socket.node.inputs["Start Location"].default_value) == (0.0, 0.0, 0.0)
        assert tuple(result.socket.node.inputs["Offset"].default_value) == (0.0, 0.0, 0.0)
        if isinstance(expected, str):
            assert socket.is_linked
            assert socket.links[0].from_node.bl_idname == expected
        else:
            assert not socket.is_linked
            assert socket.default_value == (native_count if expected is None else expected)
        assert list(intents.values()) == (["absent"] if expected is None else [])
    finally:
        bpy.data.node_groups.remove(tree)


@pytest.mark.parametrize("count", ["bad", DeferredConstant(NFType.STRING, "bad")])
def test_points_count_keeps_invalid_argument_diagnostic(count):
    """Reusing integer delivery does not change the existing points diagnostic."""
    tree = bpy.data.node_groups.new("NF_points_invalid", "GeometryNodeTree")
    try:
        with pytest.raises(CompileError, match=r"points\(count\) expects an Int count"):
            _points_geometry(tree, count)
    finally:
        bpy.data.node_groups.remove(tree)


@pytest.mark.parametrize("annotation", ["Geometry", "Vector", "Float", "Int", "Bool", "Bundle", "Color"])
@pytest.mark.parametrize("present", [False, True])
def test_repeat_state_entry_and_exit_preserve_typed_absence(annotation, present):
    """Repeat keeps its native sockets and links only real state operands."""
    source = f"""def f(x: {annotation}=None, replacement: {annotation}=None, count: Int=None, __inline__=True):
    for i in repeat_range(count):
        x = replacement
    return x
"""
    actual = {
        "Geometry": "cube()", "Vector": "vector(1,2,3)", "Float": "2.0",
        "Int": "2", "Bool": "True", "Bundle": 'node("NodeCombineBundle", output="Bundle", typ=Bundle)',
        "Color": "input()",
    }[annotation]
    args = f"{actual}, {actual}, 2" if present else ""
    tree = bpy.data.node_groups.new("NF_optional_repeat", "GeometryNodeTree")
    tree = compile_root(source + f"a=f({args})", tree).published_tree
    entry, = [n for n in tree.nodes if n.bl_idname == "GeometryNodeRepeatInput"]
    exit_, = [n for n in tree.nodes if n.bl_idname == "GeometryNodeRepeatOutput"]
    assert entry.inputs[0].is_linked == present
    assert entry.inputs["x"].is_linked == present
    assert exit_.inputs["x"].is_linked == present
