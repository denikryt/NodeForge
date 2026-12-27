"""Low-level helpers for creating and wiring Blender nodes."""

from ..semantic.constants import *
from ..core.type_capabilities import SWITCH_INPUT_TYPES
from ..core.class_types import physical_type
from .socket_types import socket_type_for_nf_type
from .constant_nodes import _new_node, _is_number_type
from ..core.errors import CompileError
from .values import Value, DeferredConstant, AbsentOperand, BackendOperand
from .input_delivery import deliver_input, _combine_xyz_mixed
from .socket_types import runtime_socket_nf_type, runtime_socket_owner_tree



def _socket_type_for(typ):
    """Function `_socket_type_for` used by the NodeForge addon."""
    return socket_type_for_nf_type(typ)

def _math(group, operation, args, x=0, y=0):
    """Create one Float Math node for already-typed numeric operands."""
    node = _new_node(group, "ShaderNodeMath", x, y)
    node.operation = operation
    for i, arg in enumerate(args):
        if not _is_number_type(arg.typ):
            raise CompileError(f"Math operation {operation} expects numeric input")
        deliver_input(group, node.inputs[i], arg, context=f"{operation} input {i}")
    return Value(node.outputs[0], TYPE_FLOAT)


def _integer_math(group, operation, args, x=0, y=0):
    """Create one Integer Math node for already-typed NodeForge Int operands."""
    node = _new_node(group, "FunctionNodeIntegerMath", x, y)
    node.operation = operation
    for i, arg in enumerate(args):
        if arg.typ is not TYPE_INT:
            raise CompileError(f"Integer Math operation {operation} expects Int input")
        deliver_input(group, node.inputs[i], arg, context=f"{operation} input {i}")
    return Value(node.outputs[0], TYPE_INT)

def _vector_math(group, operation, args, out_type=TYPE_VECTOR, x=0, y=0):
    """Function `_vector_math` used by the NodeForge addon."""
    node = _new_node(group, "ShaderNodeVectorMath", x, y)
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
                group.links.new(arg.socket, node.inputs[vi])
            else:
                deliver_input(group, node.inputs[vi], arg, context=f"{operation} Vector input")
            vi += 1
        elif _is_number_type(arg.typ):
            deliver_input(group, node.inputs[3], arg, context=f"{operation} scalar input")
        else:
            raise CompileError(f"Vector Math {operation} got unsupported type {arg.typ}")
    return Value(node.outputs[1 if out_type == TYPE_FLOAT else 0], out_type)

def _combine_xyz(group, xval, yval, zval, x=0, y=0):
    """Function `_combine_xyz` used by the NodeForge addon."""
    return _combine_xyz_mixed(group, [xval, yval, zval], x, y)

def _separate_xyz(group, val, component, x=0, y=0):
    """Function `_separate_xyz` used by the NodeForge addon."""
    if val.typ != TYPE_VECTOR:
        raise CompileError(".x/.y/.z can only be used on Vector values")
    node = _new_node(group, "ShaderNodeSeparateXYZ", x, y)
    deliver_input(group, node.inputs[0], val, context="separate xyz")
    return Value(node.outputs[{"x": 0, "y": 1, "z": 2}[component]], TYPE_FLOAT)

def _compare(group, operation, left, right, x=0, y=0):
    """Create one typed Compare node from already-resolved semantic operand types."""
    if left.typ is TYPE_INT and right.typ is TYPE_INT:
        data_type = "INT"
    elif _is_number_type(left.typ) and _is_number_type(right.typ):
        data_type = "FLOAT"
    elif left.typ == right.typ and left.typ in {TYPE_BOOL, TYPE_VECTOR}:
        data_type = {TYPE_BOOL: "INT", TYPE_VECTOR: "VECTOR"}[left.typ]
    else:
        raise CompileError("Comparison inputs must both be numeric, both Bool, or both Vector")
    node = _new_node(group, "FunctionNodeCompare", x, y)
    node.operation = operation
    node.data_type = data_type
    if data_type == "FLOAT" and operation in {"EQUAL", "NOT_EQUAL"}:
        for socket in node.inputs:
            if getattr(socket, "name", None) == "Epsilon":
                socket.default_value = 0.0
                break
    for index, value in enumerate((left, right)):
        if data_type == "INT" and value.typ is TYPE_BOOL and isinstance(value, DeferredConstant):
            # Blender represents Bool comparisons with integer inputs; this
            # conversion is specific to Compare, not a general raw socket cast.
            value = DeferredConstant(TYPE_INT, int(value.value))
        if data_type == "INT" and value.typ is TYPE_BOOL and isinstance(value, AbsentOperand):
            value = value.copy(TYPE_INT)
        if data_type == "INT" and value.typ is TYPE_BOOL and isinstance(value, Value):
            group.links.new(value.socket, node.inputs[index])
        else:
            deliver_input(group, node.inputs[index], value, context="Compare input")
    return Value(node.outputs[0], TYPE_BOOL)

def _boolean_math(group, operation, args, x=0, y=0):
    """Function `_boolean_math` used by the NodeForge addon."""
    node = _new_node(group, "FunctionNodeBooleanMath", x, y)
    node.operation = operation
    for i, arg in enumerate(args):
        if arg.typ != TYPE_BOOL:
            raise CompileError("Boolean operations expect Bool values")
        deliver_input(group, node.inputs[i], arg, context=f"{operation} input {i}")
    return Value(node.outputs[0], TYPE_BOOL)

def _switch(group, cond, false_val, true_val, x=0, y=0):
    """Function `_switch` used by the NodeForge addon."""
    if cond.typ != TYPE_BOOL:
        raise CompileError("select(cond, true, false): cond must be Bool")
    if false_val.typ != true_val.typ:
        raise CompileError("select() true/false values must have same type")
    input_type = SWITCH_INPUT_TYPES.get(physical_type(false_val.typ))
    if input_type is None:
        raise CompileError("select() result type is not supported")
    node = _new_node(group, "GeometryNodeSwitch", x, y)
    node.input_type = input_type
    deliver_input(group, node.inputs[0], cond, context="Switch condition")
    deliver_input(group, node.inputs[1], false_val, context="Switch false input")
    deliver_input(group, node.inputs[2], true_val, context="Switch true input")
    return Value(node.outputs[0], false_val.typ)

def _position(group, x=0, y=0):
    """Function `_position` used by the NodeForge addon."""
    node = _new_node(group, "GeometryNodeInputPosition", x, y)
    return Value(node.outputs[0], TYPE_VECTOR)

def _normal(group, x=0, y=0):
    """Function `_normal` used by the NodeForge addon."""
    node = _new_node(group, "GeometryNodeInputNormal", x, y)
    return Value(node.outputs[0], TYPE_VECTOR)

def _index(group, x=0, y=0):
    """Function `_index` used by the NodeForge addon."""
    node = _new_node(group, "GeometryNodeInputIndex", x, y)
    return Value(node.outputs[0], TYPE_INT)

def _id(group, x=0, y=0):
    """Function `_id` used by the NodeForge addon."""
    node = _new_node(group, "GeometryNodeInputID", x, y)
    return Value(node.outputs[0], TYPE_INT)

__all__ = ['_socket_type_for', '_new_node', '_is_number_type', '_math', '_integer_math', '_vector_math', '_combine_xyz', '_combine_xyz_mixed', '_separate_xyz', '_compare', '_boolean_math', '_switch', '_position', '_normal', '_index', '_id']
