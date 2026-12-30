"""Primitive native node allocation and typed scalar constant producers."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bpy.types import Node, NodeTree

from ..core.errors import CompileError
from ..core.value_defaults import (
    normalize_float_constant, normalize_int_constant, canonicalize_color_components,
)
from ..semantic.constants import TYPE_BOOL, TYPE_COLOR, TYPE_FLOAT, TYPE_INT, TYPE_ROTATION, TYPE_STRING
from .values import Value



def _new_node(group: NodeTree, bl_idname: str, x: float = 0, y: float = 0) -> Node:
    """Allocate a native node at the requested editor coordinates."""
    node = group.nodes.new(bl_idname)
    node.location = (x, y)
    return node

def _int_value(group, value, x=0, y=0):
    """Create an integer constant node for one validated NodeForge Int value."""
    value = normalize_int_constant(value)
    node = _new_node(group, "FunctionNodeInputInt", x, y)
    node.label = str(value)
    node.integer = value
    return Value(node.outputs[0], TYPE_INT)

def _value(group, value, x=0, y=0):
    """Create a Float constant node from one canonical NodeForge Float value."""
    value = normalize_float_constant(value)
    node = _new_node(group, "ShaderNodeValue", x, y)
    node.label = str(value)
    node.outputs[0].default_value = value
    return Value(node.outputs[0], TYPE_FLOAT)

def _string_value(group, value, x=0, y=0):
    """Create a runtime String value from a compile-time Python string."""
    node = _new_node(group, "FunctionNodeInputString", x, y)
    node.string = str(value)
    return Value(node.outputs[0], TYPE_STRING)

def _bool_value(group, value, x=0, y=0):
    """Create a native Bool constant node for one compile-time Bool input."""
    if type(value) is not bool:
        raise CompileError("Bool constant requires a Bool value")
    node = _new_node(group, "FunctionNodeInputBool", x, y)
    node.boolean = value
    return Value(node.outputs[0], TYPE_BOOL)

def _color_value(group, rgba, x=0, y=0):
    """Create a Blender Color input node preserving all four RGBA components."""

    node = _new_node(group, "FunctionNodeInputColor", x, y)
    node.value = canonicalize_color_components(rgba)
    return Value(node.outputs[0], TYPE_COLOR)

def _rotation_value(group, angles, x=0, y=0):
    """Create a native Rotation constant from canonical XYZ Euler angles."""
    node = _new_node(group, "FunctionNodeInputRotation", x, y)
    node.rotation_euler = angles
    return Value(node.outputs["Rotation"], TYPE_ROTATION)

def _is_number_type(typ):
    """Return whether a type is an ordinary Float or Int runtime scalar."""
    return typ in {TYPE_FLOAT, TYPE_INT}
