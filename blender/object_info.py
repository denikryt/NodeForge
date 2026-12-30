"""Blender backend helpers for Object Info property materialization."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, Literal, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree, NodeSocket, NodeInputs, NodeOutputs, NodeSocketBool, GeometryNodeObjectInfo


from ..semantic.constants import OBJECT_PROPERTY_TYPES
from .socket_types import node_inputs, node_outputs
from ..core.errors import CompileError, InternalCompilerError
from .constant_nodes import _new_node
from .values import Value, ObjectValue, AbsentOperand
from .input_delivery import deliver_input

_PROPERTY_OUTPUT_NAMES = {
    "geometry": "Geometry",
    "location": "Location",
    "rotation": "Rotation",
    "scale": "Scale",
}


def _socket(sockets: NodeInputs | NodeOutputs, name: str, context: str) -> NodeSocket:
    """Return one Blender socket by name with a controlled backend diagnostic."""
    try:
        return sockets[name]
    except Exception as exc:
        raise CompileError(f"Object Info node is missing expected {context} socket {name!r}") from exc


def resolve_object_property_explicit(
    group: NodeTree,
    obj: ObjectValue | AbsentOperand,
    name: str,
    *,
    transform_space: str,
    as_instance: bool,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Materialize one Object property using explicit frontend-owned configuration."""
    if name not in OBJECT_PROPERTY_TYPES:
        raise CompileError("Object values support only .geometry, .location, .rotation and .scale")
    if transform_space not in {"ORIGINAL", "RELATIVE"}:
        raise InternalCompilerError("Internal error: invalid Object Info transform-space configuration")
    if not isinstance(as_instance, bool):
        raise InternalCompilerError("Internal error: invalid Object Info as-instance configuration")
    config = (transform_space, as_instance)
    if obj._object_info_outputs is None:
        try:
            node = cast("GeometryNodeObjectInfo", _new_node(group, "GeometryNodeObjectInfo", x, y))
            node.transform_space = cast(Literal["ORIGINAL", "RELATIVE"], transform_space)
            object_input = _socket(node_inputs(node), "Object", "input")
            as_instance_socket = _socket(node_inputs(node), "As Instance", "input")
            cast("NodeSocketBool", as_instance_socket).default_value = as_instance
            deliver_input(group, object_input, obj, context="Object Info Object")
            outputs = {
                prop: Value(_socket(node_outputs(node), _PROPERTY_OUTPUT_NAMES[prop], "output"), typ)
                for prop, typ in OBJECT_PROPERTY_TYPES.items()
            }
        except CompileError:
            raise
        except Exception as exc:
            raise CompileError(f"Failed to create Object Info node: {exc}") from exc
        obj._object_info_outputs = outputs
        obj._object_info_cache_config = config
    elif obj._object_info_cache_config != config:
        raise InternalCompilerError("Internal error: Object Info backend cache configuration mismatch")
    return obj._object_info_outputs[name]


__all__ = ["resolve_object_property_explicit"]
