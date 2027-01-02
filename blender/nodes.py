"""Low-level helpers for creating and wiring Blender nodes."""

from __future__ import annotations

import typing
from typing import TYPE_CHECKING, Sequence, cast

if TYPE_CHECKING:
    from bpy.stub_internal.rna_enums import NodeMathItems as ShaderNodeMathOperation
    from bpy.stub_internal.rna_enums import NodeIntegerMathItems as FunctionNodeIntegerMathOperation
    from bpy.stub_internal.rna_enums import NodeVecMathItems as ShaderNodeVectorMathOperation
    from bpy.stub_internal.rna_enums import NodeCompareOperationItems as FunctionNodeCompareOperation
    from bpy.stub_internal.rna_enums import NodeBooleanMathItems as FunctionNodeBooleanMathOperation
    from bpy.stub_internal.rna_enums import NodeSocketDataTypeItems
    from bpy.types import (
        NodeTree,
        NodeSocketFloat,
        FunctionNodeBooleanMath,
        FunctionNodeCompare,
        FunctionNodeIntegerMath,
        GeometryNodeInputID,
        GeometryNodeInputIndex,
        GeometryNodeInputNormal,
        GeometryNodeInputPosition,
        GeometryNodeSwitch,
        ShaderNodeMath,
        ShaderNodeSeparateXYZ,
        ShaderNodeVectorMath,
    )

from ..semantic.constants import *
from ..core.type_capabilities import SWITCH_INPUT_TYPES
from ..core.class_types import RuntimeType, physical_type
from .socket_types import socket_type_for_nf_type
from .constant_nodes import _new_node, _is_number_type
from .socket_types import node_inputs, node_outputs
from ..core.errors import CompileError
from .values import Value, DeferredConstant, AbsentOperand, BackendOperand
from .input_delivery import deliver_input, _combine_xyz_mixed
from .socket_types import runtime_socket_nf_type, runtime_socket_owner_tree



def _socket_type_for(typ: RuntimeType) -> str:
    """Function `_socket_type_for` used by the NodeForge addon."""
    return socket_type_for_nf_type(typ)

def _math(
    group: NodeTree, operation: ShaderNodeMathOperation, args: Sequence[BackendOperand], x: float = 0, y: float = 0
) -> Value:
    """Create one Float Math node for already-typed numeric operands."""
    node = cast("ShaderNodeMath", _new_node(group, "ShaderNodeMath", x, y))
    node.operation = operation
    for i, arg in enumerate(args):
        if not _is_number_type(arg.typ):
            raise CompileError(f"Math operation {operation} expects numeric input")
        deliver_input(group, node_inputs(node)[i], arg, context=f"{operation} input {i}")
    return Value(node_outputs(node)[0], TYPE_FLOAT)


def _integer_math(
    group: NodeTree,
    operation: FunctionNodeIntegerMathOperation,
    args: Sequence[BackendOperand],
    x: float = 0,
    y: float = 0,
) -> Value:
    """Create one Integer Math node for already-typed NodeForge Int operands."""
    node = cast("FunctionNodeIntegerMath", _new_node(group, "FunctionNodeIntegerMath", x, y))
    node.operation = operation
    for i, arg in enumerate(args):
        if arg.typ is not TYPE_INT:
            raise CompileError(f"Integer Math operation {operation} expects Int input")
        deliver_input(group, node_inputs(node)[i], arg, context=f"{operation} input {i}")
    return Value(node_outputs(node)[0], TYPE_INT)

def _vector_math(
    group: NodeTree,
    operation: ShaderNodeVectorMathOperation,
    args: Sequence[BackendOperand],
    out_type: RuntimeType = TYPE_VECTOR,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Function `_vector_math` used by the NodeForge addon."""
    node = cast("ShaderNodeVectorMath", _new_node(group, "ShaderNodeVectorMath", x, y))
    node.operation = operation
    vi = 0
    for arg in args:
        if arg.typ == TYPE_VECTOR:
            if isinstance(arg, Value) and runtime_socket_nf_type(arg.socket) is TYPE_ROTATION:
                # Object Info exposes Rotation as a physical Rotation socket,
                # while its established NodeForge object property is Vector.
                # Preserve Blender's existing Rotation -> Vector field link.
                if runtime_socket_owner_tree(arg.socket) is not group or not getattr(arg.socket, "is_output", False):
                    raise CompileError(f"{operation} Vector input: foreign or non-output Rotation socket")
                group.links.new(arg.socket, node_inputs(node)[vi])
            else:
                deliver_input(group, node_inputs(node)[vi], arg, context=f"{operation} Vector input")
            vi += 1
        elif _is_number_type(arg.typ):
            deliver_input(group, node_inputs(node)[3], arg, context=f"{operation} scalar input")
        else:
            raise CompileError(f"Vector Math {operation} got unsupported type {arg.typ}")
    return Value(node_outputs(node)[1 if out_type == TYPE_FLOAT else 0], out_type)

def _combine_xyz(
    group: NodeTree,
    xval: BackendOperand | int | float,
    yval: BackendOperand | int | float,
    zval: BackendOperand | int | float,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Function `_combine_xyz` used by the NodeForge addon."""
    return _combine_xyz_mixed(group, [xval, yval, zval], x, y)

def _separate_xyz(group: NodeTree, val: BackendOperand, component: str, x: float = 0, y: float = 0) -> Value:
    """Function `_separate_xyz` used by the NodeForge addon."""
    if val.typ != TYPE_VECTOR:
        raise CompileError(".x/.y/.z can only be used on Vector values")
    node = cast("ShaderNodeSeparateXYZ", _new_node(group, "ShaderNodeSeparateXYZ", x, y))
    deliver_input(group, node_inputs(node)[0], val, context="separate xyz")
    return Value(node_outputs(node)[{"x": 0, "y": 1, "z": 2}[component]], TYPE_FLOAT)

def _compare(
    group: NodeTree,
    operation: FunctionNodeCompareOperation,
    left: BackendOperand,
    right: BackendOperand,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Create one typed Compare node from already-resolved semantic operand types."""
    if left.typ is TYPE_INT and right.typ is TYPE_INT:
        data_type = "INT"
    elif _is_number_type(left.typ) and _is_number_type(right.typ):
        data_type = "FLOAT"
    elif left.typ == right.typ and left.typ in {TYPE_BOOL, TYPE_VECTOR}:
        data_type = {TYPE_BOOL: "INT", TYPE_VECTOR: "VECTOR"}[left.typ]
    else:
        raise CompileError("Comparison inputs must both be numeric, both Bool, or both Vector")
    node = cast("FunctionNodeCompare", _new_node(group, "FunctionNodeCompare", x, y))
    node.operation = operation
    node.data_type = cast("typing.Literal[NodeSocketDataTypeItems]", data_type)
    if data_type == "FLOAT" and operation in {"EQUAL", "NOT_EQUAL"}:
        for socket in node_inputs(node):
            if getattr(socket, "name", None) == "Epsilon":
                cast("NodeSocketFloat", socket).default_value = 0.0
                break
    for index, value in enumerate((left, right)):
        if data_type == "INT" and value.typ is TYPE_BOOL and isinstance(value, DeferredConstant):
            # Blender represents Bool comparisons with integer inputs; this
            # conversion is specific to Compare, not a general raw socket cast.
            value = DeferredConstant(TYPE_INT, int(cast(bool, value.value)))
        if data_type == "INT" and value.typ is TYPE_BOOL and isinstance(value, AbsentOperand):
            value = value.copy(TYPE_INT)
        if data_type == "INT" and value.typ is TYPE_BOOL and isinstance(value, Value):
            group.links.new(value.socket, node_inputs(node)[index])
        else:
            deliver_input(group, node_inputs(node)[index], value, context="Compare input")
    return Value(node_outputs(node)[0], TYPE_BOOL)

def _boolean_math(
    group: NodeTree,
    operation: FunctionNodeBooleanMathOperation,
    args: Sequence[BackendOperand],
    x: float = 0,
    y: float = 0,
) -> Value:
    """Function `_boolean_math` used by the NodeForge addon."""
    node = cast("FunctionNodeBooleanMath", _new_node(group, "FunctionNodeBooleanMath", x, y))
    node.operation = operation
    for i, arg in enumerate(args):
        if arg.typ != TYPE_BOOL:
            raise CompileError("Boolean operations expect Bool values")
        deliver_input(group, node_inputs(node)[i], arg, context=f"{operation} input {i}")
    return Value(node_outputs(node)[0], TYPE_BOOL)

def _switch(
    group: NodeTree,
    cond: BackendOperand,
    false_val: BackendOperand,
    true_val: BackendOperand,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Function `_switch` used by the NodeForge addon."""
    if cond.typ != TYPE_BOOL:
        raise CompileError("select(cond, true, false): cond must be Bool")
    if false_val.typ != true_val.typ:
        raise CompileError("select() true/false values must have same type")
    input_type = SWITCH_INPUT_TYPES.get(physical_type(false_val.typ))
    if input_type is None:
        raise CompileError("select() result type is not supported")
    node = cast("GeometryNodeSwitch", _new_node(group, "GeometryNodeSwitch", x, y))
    node.input_type = cast("typing.Literal[NodeSocketDataTypeItems]", input_type)
    deliver_input(group, node_inputs(node)[0], cond, context="Switch condition")
    deliver_input(group, node_inputs(node)[1], false_val, context="Switch false input")
    deliver_input(group, node_inputs(node)[2], true_val, context="Switch true input")
    return Value(node_outputs(node)[0], false_val.typ)

def _position(group: NodeTree, x: float = 0, y: float = 0) -> Value:
    """Function `_position` used by the NodeForge addon."""
    node = cast("GeometryNodeInputPosition", _new_node(group, "GeometryNodeInputPosition", x, y))
    return Value(node_outputs(node)[0], TYPE_VECTOR)

def _normal(group: NodeTree, x: float = 0, y: float = 0) -> Value:
    """Function `_normal` used by the NodeForge addon."""
    node = cast("GeometryNodeInputNormal", _new_node(group, "GeometryNodeInputNormal", x, y))
    return Value(node_outputs(node)[0], TYPE_VECTOR)

def _index(group: NodeTree, x: float = 0, y: float = 0) -> Value:
    """Function `_index` used by the NodeForge addon."""
    node = cast("GeometryNodeInputIndex", _new_node(group, "GeometryNodeInputIndex", x, y))
    return Value(node_outputs(node)[0], TYPE_INT)

def _id(group: NodeTree, x: float = 0, y: float = 0) -> Value:
    """Function `_id` used by the NodeForge addon."""
    node = cast("GeometryNodeInputID", _new_node(group, "GeometryNodeInputID", x, y))
    return Value(node_outputs(node)[0], TYPE_INT)

__all__ = ['_socket_type_for', '_new_node', '_is_number_type', '_math', '_integer_math', '_vector_math', '_combine_xyz', '_combine_xyz_mixed', '_separate_xyz', '_compare', '_boolean_math', '_switch', '_position', '_normal', '_index', '_id']
