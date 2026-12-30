"""Consumer-aware delivery of typed values to resolved Blender input sockets.

A socket default is a physical representation only for a conventional visible
input. Hidden, contextual, unsupported and multi-input destinations require
explicit producers and links rather than assuming Blender's unconnected state.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable, Protocol, Sequence, cast

if TYPE_CHECKING:
    from bpy.types import Node, NodeSocket, NodeTree

from ..core.errors import CompileError
from ..core.nf_types import NFType
from ..core.class_types import RuntimeType, physical_type
from ..core.value_defaults import canonicalize_group_input_default, normalize_float_constant
from ..semantic.constants import TYPE_VECTOR
from .socket_types import runtime_socket_nf_type, runtime_socket_owner_tree, validate_runtime_value_socket
from .values import AbsentOperand, BackendOperand, ConstantPayload, DeferredConstant, Value, InputIntentKey
from .constant_nodes import (
    _new_node, _is_number_type, _bool_value, _color_value, _int_value, _rotation_value,
    _string_value, _value,
)


class _WritableDefaultSocket(Protocol):
    """Borrow the heterogeneous RNA default property after input/type/default preflight."""

    default_value: object


@dataclass(frozen=True)
class MenuLiteral:
    """An enum-backed Blender input without a general runtime producer."""

    value: str


@dataclass(frozen=True)
class InputRealization:
    """Report the actual physical realization for raw metadata and tests."""

    mode: str
    default: object | None = None
    links: int = 0


def _same_value(expected: object, actual: object) -> bool:
    """Compare a canonical numeric/tuple default with Blender's RNA readback."""
    if isinstance(expected, tuple):
        try:
            actual_parts = tuple(cast(Iterable[object], actual))
        except TypeError:
            return False
        return len(expected) == len(actual_parts) and all(
            _same_value(a, b) for a, b in zip(expected, actual_parts)
        )
    if type(expected) is bool:
        return type(actual) is bool and expected == actual
    if type(expected) is int:
        return type(actual) is int and expected == actual
    if type(expected) is float:
        return type(actual) in {int, float} and abs(float(cast(int | float, actual)) - expected) <= 1e-6
    return expected == actual


def _input_type(socket: NodeSocket) -> NFType | None:
    """Return the physical input type without guessing from display labels."""
    return runtime_socket_nf_type(socket)


def _interface_has_contextual_fallback(socket: NodeSocket) -> bool:
    """Detect non-VALUE defaults of a physical GeometryNodeGroup call input."""
    node = getattr(socket, "node", None)
    if getattr(node, "bl_idname", None) != "GeometryNodeGroup":
        return False
    tree = getattr(node, "node_tree", None)
    interface = getattr(tree, "interface", None)
    if interface is None:
        return True
    identifier = getattr(socket, "identifier", None)
    for item in interface.items_tree:
        if (
            getattr(item, "item_type", None) == "SOCKET"
            and getattr(item, "in_out", None) == "INPUT"
            and getattr(item, "identifier", None) == identifier
        ):
            return getattr(item, "default_input", "VALUE") != "VALUE"
    # The physical input is not reliably backed by a visible interface item.
    return True


def _is_safe_default(socket: NodeSocket) -> bool:
    """Conservatively recognize ordinary visible writable scalar input defaults."""
    if bool(getattr(socket, "is_multi_input", False)):
        return False
    if bool(getattr(socket, "is_unavailable", False)) or not bool(getattr(socket, "enabled", True)):
        return False
    if bool(getattr(socket, "hide_value", False)) or _interface_has_contextual_fallback(socket):
        return False
    return hasattr(socket, "default_value")


def _constant_from(operand: object, socket: NodeSocket, context: str) -> DeferredConstant:
    """Normalize a deferred carrier or raw literal against one resolved input."""
    if isinstance(operand, DeferredConstant):
        return operand
    if isinstance(operand, ConstantPayload):
        return DeferredConstant(operand.typ, operand.value)
    typ = _input_type(socket)
    if typ is None:
        raise CompileError(f"{context}: unsupported input socket type {getattr(socket, 'bl_idname', None)!r}")
    return DeferredConstant(typ, operand)


def _validate_type(socket: NodeSocket, typ: RuntimeType, context: str) -> None:
    """Require exact typing except for the preexisting Int→Float widening."""
    typ = physical_type(typ)
    physical = _input_type(socket)
    if physical is None:
        raise CompileError(f"{context}: unsupported input socket type {getattr(socket, 'bl_idname', None)!r}")
    if typ != physical and not (typ is NFType.INT and physical is NFType.FLOAT):
        raise CompileError(f"{context}: input expects {physical.value}, got {typ.value}")


def input_intent_key(socket: NodeSocket) -> InputIntentKey:
    """Identify a working destination; group sockets survive native child rebinds."""
    # Intent is recorded only for bound inputs validated by delivery or created by lowering.
    node = cast("Node", socket.node)
    return (node.as_pointer(), socket.identifier, socket.bl_idname,
            None if node.bl_idname == "GeometryNodeGroup" else socket.as_pointer())


def validate_input(
    group: NodeTree, socket: NodeSocket, operand: object, *, context: str = "node input",
) -> Value | DeferredConstant | AbsentOperand | MenuLiteral:
    """Preflight a resolved socket/operand without adding links or default values."""
    if getattr(socket, "is_output", False):
        raise CompileError(f"{context}: destination must be an input socket")
    node = getattr(socket, "node", None)
    if getattr(node, "id_data", None) is not group:
        raise CompileError(f"{context}: input belongs to a different node tree")
    if bool(getattr(socket, "is_unavailable", False)) or not bool(getattr(socket, "enabled", True)):
        raise CompileError(f"{context}: input socket is unavailable")
    if isinstance(operand, AbsentOperand):
        operand.bind_group(group)
        if getattr(socket, "bl_idname", "") == "NodeSocketMenu":
            if operand.typ is not NFType.STRING:
                raise CompileError(f"{context}: Menu input requires a String enum literal")
        else:
            _validate_type(socket, operand.typ, context)
        return operand
    if getattr(socket, "bl_idname", "") == "NodeSocketMenu":
        if isinstance(operand, DeferredConstant):
            # An inline String default is still a known enum literal, not a
            # String output socket. Menu inputs have no runtime String link.
            if operand.typ is not NFType.STRING:
                raise CompileError(f"{context}: Menu input requires a String enum literal")
            operand.bind_group(group)
            literal = operand.value
        elif type(operand) is str:
            literal = operand
        else:
            raise CompileError(f"{context}: Menu input requires a compile-time String enum literal")
        if not literal:
            raise CompileError(f"{context}: Menu input requires a non-empty enum literal")
        if not hasattr(socket, "default_value"):
            raise CompileError(f"{context}: Menu input has no supported literal default")
        return MenuLiteral(cast(str, literal))
    if isinstance(operand, Value):
        _validate_type(socket, operand.typ, context)
        validate_runtime_value_socket(operand.socket, operand.typ, group, context=context)
        return operand
    constant = _constant_from(operand, socket, context)
    _validate_type(socket, constant.typ, context)
    if constant.typ is NFType.INT and _input_type(socket) is NFType.FLOAT:
        # Widen only for the physical input, preserving the source carrier type.
        canonicalize_group_input_default(NFType.FLOAT, constant.value)
    return constant


def require_output(group: NodeTree, operand: BackendOperand, *, context: str = "constant", allow_native_conversion: bool = False) -> Value:
    """Return a physical output, allocating one typed producer per deferred owner."""
    if isinstance(operand, Value):
        if allow_native_conversion:
            # Group outputs have historically accepted Blender's native links
            # (notably Object Info Rotation -> NodeForge Vector). Preserve the
            # physical source's output/owner invariants without changing types.
            source = operand.socket
            physical = runtime_socket_nf_type(source)
            if (runtime_socket_owner_tree(source) is not group
                    or not getattr(source, "is_output", False)
                    or physical is None
                    or physical is not physical_type(operand.typ) and not (
                        operand.typ is NFType.VECTOR and physical is NFType.ROTATION
                    )):
                # Object Info's Rotation output has an existing Blender-native
                # Rotation->Vector conversion. Reject every other typed mismatch.
                raise CompileError(f"{context}: invalid physical output socket for native group conversion")
        else:
            validate_runtime_value_socket(operand.socket, operand.typ, group, context=context)
        return operand
    if isinstance(operand, AbsentOperand):
        raise CompileError(f"{context}: absent operand requires a real physical output")
    if not isinstance(operand, DeferredConstant):
        raise CompileError(f"{context}: expected a typed backend operand")
    operand.bind_group(group)
    if operand._materialized is not None:
        return operand._materialized
    producers = {
        NFType.FLOAT: _value,
        NFType.INT: _int_value,
        NFType.BOOL: _bool_value,
        NFType.VECTOR: _vector_value,
        NFType.COLOR: _color_value,
        NFType.ROTATION: _rotation_value,
        NFType.STRING: _string_value,
    }
    producer = producers.get(operand.typ)
    if producer is None:
        raise CompileError(f"{context}: cannot materialize {operand.typ.value} constant")
    value = producer(group, operand.value)
    operand._materialized = value
    return value



def materialize_if_present(
    group: NodeTree, operand: BackendOperand, *, context: str = "constant", allow_native_conversion: bool = False,
) -> Value | AbsentOperand:
    """Materialize a present operand and preserve absence for the eventual consumer."""
    if isinstance(operand, AbsentOperand):
        return operand
    return require_output(group, operand, context=context,
                          allow_native_conversion=allow_native_conversion)


def deliver_input(group: NodeTree, socket: NodeSocket, operand: object, *, context: str = "node input") -> InputRealization:
    """Write an eligible default or connect a validated physical producer to an input."""
    checked = validate_input(group, socket, operand, context=context)
    if isinstance(checked, AbsentOperand):
        checked.input_intents[input_intent_key(socket)] = "absent"
        return InputRealization("unconnected")
    if isinstance(checked, MenuLiteral):
        # validate_input has checked the Menu type and default property.
        default_socket = cast(_WritableDefaultSocket, socket)
        try:
            default_socket.default_value = checked.value
        except Exception as exc:
            raise CompileError(f"{context}: failed to assign Menu input: {exc}") from exc
        if default_socket.default_value != checked.value:
            raise CompileError(f"{context}: Menu input did not store the requested literal")
        return InputRealization("literal_default", default=checked.value)
    if isinstance(checked, Value):
        try:
            group.links.new(checked.socket, socket)
        except Exception as exc:
            raise CompileError(f"{context}: failed to link runtime input: {exc}") from exc
        return InputRealization("single_link", links=1)
    checked.bind_group(group)
    if _is_safe_default(socket) and not checked._shared_runtime:
        # Safe-default preflight has checked this RNA property; its value type depends on the socket.
        default_socket = cast(_WritableDefaultSocket, socket)
        default = checked.value
        if checked.typ is NFType.INT and _input_type(socket) is NFType.FLOAT:
            default = canonicalize_group_input_default(NFType.FLOAT, default)
        try:
            default_socket.default_value = default
        except Exception as exc:
            raise CompileError(f"{context}: failed to assign socket default: {exc}") from exc
        actual = default_socket.default_value
        if not _same_value(default, actual):
            raise CompileError(f"{context}: Blender did not store an equivalent socket default")
        return InputRealization("literal_default", default=default)
    value = require_output(group, checked, context=context)
    try:
        group.links.new(value.socket, socket)
    except Exception as exc:
        raise CompileError(f"{context}: failed to link constant input: {exc}") from exc
    return InputRealization("single_link", links=1)


def _vector_value(group: NodeTree, components: object, x: float = 0, y: float = 0) -> Value:
    """Create a native Vector value with canonical component defaults."""

    values = cast(tuple[float, float, float], canonicalize_group_input_default(TYPE_VECTOR, components))
    return _combine_xyz_mixed(group, list(values), x, y)


def _combine_xyz_mixed(
    group: NodeTree, comps: Sequence[BackendOperand | int | float], x: float = 0, y: float = 0,
) -> Value:
    """Create a vector from numeric Values and/or compile-time numeric constants.

    Static components are written into the Combine XYZ socket defaults instead of
    creating separate Value nodes. This matters for scale=vector(scale, scale, 1)
    and similar per-axis copy_by_offsets controls.
    """
    if len(comps) != 3:
        raise CompileError("vector(x, y, z) expects 3 arguments")
    node = _new_node(group, "ShaderNodeCombineXYZ", x, y)
    for i, val in enumerate(comps):
        if isinstance(val, BackendOperand):
            if not _is_number_type(val.typ):
                raise CompileError("vector(x, y, z) expects numeric arguments")
            deliver_input(group, node.inputs[i], val, context=f"vector component {i}")
        elif type(val) in {int, float}:
            deliver_input(group, node.inputs[i], normalize_float_constant(val), context=f"vector component {i}")
        else:
            raise CompileError("vector(x, y, z) expects numeric arguments")
    return Value(node.outputs[0], TYPE_VECTOR)


__all__ = ["InputRealization", "validate_input", "deliver_input", "require_output"]
