"""Generic geometry helpers such as cube(), transform(), join(), and polyline()."""

from __future__ import annotations

import logging

import typing
from typing import TYPE_CHECKING, Sequence, Iterable, Mapping, MutableSequence, cast

if TYPE_CHECKING:
    from bpy.stub_internal import rna_enums
    from bpy.types import (
        NodeTree,
        Node,
        NodeSocket,
        NodeSocketBool,
        NodeSocketInt,
        NodeSocketMaterial,
        NodeSocketVector,
        NodeSocketRotation,
        FunctionNodeEulerToRotation,
        GeometryNodeCaptureAttribute,
        GeometryNodeCurvePrimitiveLine,
        GeometryNodeInstanceOnPoints,
        GeometryNodeJoinGeometry,
        GeometryNodeMeshCube,
        GeometryNodeMeshGrid,
        GeometryNodeMeshLine,
        GeometryNodeRealizeInstances,
        GeometryNodeSampleIndex,
        GeometryNodeSetMaterial,
        GeometryNodeSetPosition,
        GeometryNodeStoreNamedAttribute,
        GeometryNodeTransform,
    )

from ..core.class_types import RuntimeType
from ..semantic.constants import *
from ..core.type_capabilities import ATTRIBUTE_DATA_TYPES, CAPTURE_ITEM_TYPES
from ..semantic.attribute_domains import normalize_attribute_domain
from .socket_types import node_inputs, node_outputs
from ..core.errors import CompileError
from .values import Value, DeferredConstant, AbsentOperand, BackendOperand
from .input_delivery import deliver_input, _WritableDefaultSocket
from .socket_types import runtime_socket_nf_type
from .constant_nodes import _new_node, _is_number_type
from .nodes import _combine_xyz
from ..semantic.compile_time import _as_float_const, _is_const_number, _is_const_vector, _is_const_vector_like
from ..core.value_defaults import normalize_int_constant
from ..semantic.value_materialization import join_is_identity



_ALLOWED_STORE_TYPES = {
    "FLOAT": "FLOAT",
    "INT": "INT",
    "INTEGER": "INT",
    "VECTOR": "FLOAT_VECTOR",
    "FLOAT_VECTOR": "FLOAT_VECTOR",
    "COLOR": "FLOAT_COLOR",
    "RGBA": "FLOAT_COLOR",
    "FLOAT_COLOR": "FLOAT_COLOR",
    "BOOL": "BOOLEAN",
    "BOOLEAN": "BOOLEAN",
}
_logger = logging.getLogger(__name__)


def _attribute_data_type(typ: RuntimeType) -> str | None:
    """Map one supported NodeForge field type to Blender attribute data type."""
    return cast(Mapping[RuntimeType, str], ATTRIBUTE_DATA_TYPES).get(typ)


def _store_named_attribute(
    group: NodeTree,
    geometry: BackendOperand,
    attr_name: object,
    value: BackendOperand,
    *,
    selection: BackendOperand | None,
    domain: str,
    data_type_override: str | None,
    x: float = 0,
    y: float = 0,
) -> NodeSocket:
    """Build the physical Store Named Attribute primitive from typed backend values."""
    if data_type_override:
        data_type = _ALLOWED_STORE_TYPES.get(data_type_override.upper())
        if data_type is None:
            raise CompileError("Unsupported store() type. Use FLOAT, INT, VECTOR, COLOR or BOOLEAN")
    else:
        data_type = _attribute_data_type(value.typ)
    if data_type is None:
        raise CompileError("store(name, value) supports Float, Int, Vector and Bool values (also Color)")
    domain = normalize_attribute_domain(domain, "store()")
    node = cast("GeometryNodeStoreNamedAttribute", _new_node(group, "GeometryNodeStoreNamedAttribute", x, y))
    node.data_type = cast("typing.Literal[rna_enums.AttributeTypeItems]", data_type)
    node.domain = cast("typing.Literal[rna_enums.AttributeDomainItems]", domain)
    cast("NodeSocketBool", node_inputs(node)["Selection"]).default_value = True
    deliver_input(group, node_inputs(node)["Name"], attr_name, context="store() Name")
    deliver_input(group, node_inputs(node)["Geometry"], geometry, context="store() Geometry")
    if selection is not None:
        deliver_input(group, node_inputs(node)["Selection"], selection, context="attribute Selection")
    if isinstance(value, Value) and _attribute_data_type(value.typ) != data_type:
        # An explicit store data_type override intentionally uses Blender's
        # physical socket conversion; strict literal delivery must not erase it.
        group.links.new(value.socket, node_inputs(node)["Value"])
    else:
        if isinstance(value, AbsentOperand):
            value = value.copy(runtime_socket_nf_type(node_inputs(node)["Value"]))
        deliver_input(group, node_inputs(node)["Value"], value, context="attribute Value")
    return node_outputs(node)["Geometry"]



def _set_int_like_socket(
    group: NodeTree,
    socket: NodeSocket,
    value: object,
    label: str = "value",
    minimum: float | None = None,
    *,
    type_error: str | None = None,
) -> None:
    """Write or link a numeric value into an integer-like Blender node socket."""
    if isinstance(value, AbsentOperand) and _is_number_type(value.typ):
        deliver_input(group, socket, value.copy(TYPE_INT), context=label)
        return
    if isinstance(value, DeferredConstant):
        if not _is_number_type(value.typ):
            raise CompileError(type_error or f"{label} expects Float/Int")
        value = value.value
    if _is_const_number(value):
        intval = int(cast(int | float, value))
        if minimum is not None:
            intval = max(int(minimum), intval)
        deliver_input(group, socket, intval, context=label)
        return
    if isinstance(value, Value) and _is_number_type(value.typ):
        if value.typ == TYPE_FLOAT:
            # Existing numeric geometry helper permits physical Float→Int links.
            group.links.new(value.socket, socket)
        else:
            deliver_input(group, socket, value, context=label)
        return
    raise CompileError(type_error or f"{label} expects Float/Int")


def _set_float_like_socket(
    group: NodeTree, socket: NodeSocket, value: object, label: str = "value", minimum: float | None = None
) -> None:
    """Write or link a numeric value into a float-like Blender node socket."""
    if isinstance(value, DeferredConstant):
        if not _is_number_type(value.typ):
            raise CompileError(f"{label} expects Float/Int")
        value = value.value
    if _is_const_number(value):
        fval = float(cast(int | float, value))
        if minimum is not None:
            fval = max(float(minimum), fval)
        deliver_input(group, socket, fval, context=label)
        return
    if isinstance(value, (Value, AbsentOperand)) and _is_number_type(value.typ):
        deliver_input(group, socket, value, context=label)
        return
    raise CompileError(f"{label} expects Float/Int")


def _grid_geometry(group: NodeTree, width: object, height: object, x: float = 0, y: float = 0) -> tuple[Value, Value]:
    """Create one rectangular mesh grid and return its geometry plus UV field.

    The DSL-level grid(width, height) represents a real surface, not a
    point cloud. Blender's Mesh Grid node creates a single mesh datablock with
    shared vertices and quad faces, so one material can shade the whole grid
    through generic geometry attributes.
    """
    node = cast("GeometryNodeMeshGrid", _new_node(group, "GeometryNodeMeshGrid", x, y))
    _set_float_like_socket(group, node_inputs(node)[0], width, label="grid() width", minimum=1)
    _set_float_like_socket(group, node_inputs(node)[1], height, label="grid() height", minimum=1)
    _set_int_like_socket(group, node_inputs(node)[2], width, label="grid() width", minimum=2)
    _set_int_like_socket(group, node_inputs(node)[3], height, label="grid() height", minimum=2)
    return Value(node_outputs(node)[0], TYPE_GEOMETRY), Value(node_outputs(node)[1], TYPE_VECTOR)

def _store_named_attribute_geometry(
    group: NodeTree,
    geo: BackendOperand,
    attr_name: object,
    value: BackendOperand,
    *,
    selection: BackendOperand | None,
    domain: str,
    data_type_override: str | None,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Expression-form Store Named Attribute returning Geometry."""
    if geo.typ != TYPE_GEOMETRY:
        raise CompileError("store_named_attribute() first argument must be Geometry")
    socket = _store_named_attribute(
        group,
        geo,
        attr_name,
        value,
        selection=selection,
        domain=domain,
        data_type_override=data_type_override,
        x=x,
        y=y,
    )
    return Value(socket, TYPE_GEOMETRY)


def _set_material_geometry(
    group: NodeTree, geo: BackendOperand, material: BackendOperand | str, x: float = 0, y: float = 0
) -> Value:
    """Assign a runtime Material value or named Blender material to geometry."""
    if geo.typ != TYPE_GEOMETRY:
        raise CompileError("set_material() first argument must be Geometry")
    node = cast("GeometryNodeSetMaterial", _new_node(group, "GeometryNodeSetMaterial", x, y))
    deliver_input(group, node_inputs(node)[0], geo, context="Geometry input")
    cast("NodeSocketBool", node_inputs(node)[1]).default_value = True
    if isinstance(material, (Value, AbsentOperand)):
        if material.typ != TYPE_MATERIAL:
            raise CompileError("set_material() second argument must be Material or a compile-time material name")
        deliver_input(group, node_inputs(node)[2], material, context="set_material() Material")
    elif isinstance(material, str):
        import bpy
        mat = bpy.data.materials.get(material)
        if mat is None:
            mat = bpy.data.materials.new(material)
        cast("NodeSocketMaterial", node_inputs(node)[2]).default_value = mat
    else:
        raise CompileError("set_material() second argument must be Material or a compile-time material name")
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _set_vector_socket_default(socket: NodeSocket, vec: Sequence[float]) -> None:
    """Function `_set_vector_socket_default` used by the NodeForge addon."""
    native = cast(_WritableDefaultSocket, socket)
    try:
        native.default_value = (float(vec[0]), float(vec[1]), float(vec[2]))
    except Exception:
        cast(MutableSequence[float], native.default_value)[0] = float(vec[0]); cast(MutableSequence[float], native.default_value)[1] = float(vec[1]); cast(MutableSequence[float], native.default_value)[2] = float(vec[2])

def _set_rotation_socket_default(socket: NodeSocket, vec: Sequence[float]) -> None:
    """Set a Rotation/Euler socket default from a 3-component radians vector."""
    native = cast(_WritableDefaultSocket, socket)
    try:
        native.default_value = (float(vec[0]), float(vec[1]), float(vec[2]))
    except Exception:
        cast(MutableSequence[float], native.default_value)[0] = float(vec[0]); cast(MutableSequence[float], native.default_value)[1] = float(vec[1]); cast(MutableSequence[float], native.default_value)[2] = float(vec[2])

def _euler_to_rotation(group: NodeTree, euler_vec: Value, x: float = 0, y: float = 0) -> Value:
    """Convert a Vector/Euler value into a Rotation socket value for Transform Geometry."""
    if not isinstance(euler_vec, Value) or euler_vec.typ != TYPE_VECTOR:
        raise CompileError("rotation= must be Vector")
    node = cast("FunctionNodeEulerToRotation", _new_node(group, "FunctionNodeEulerToRotation", x, y))
    group.links.new(euler_vec.socket, node_inputs(node)[0])
    return Value(node_outputs(node)[0], TYPE_ROTATION)

def _cube_geometry(group: NodeTree, size: object, x: float = 0, y: float = 0) -> Value:
    """Create Mesh Cube with direct scalar/vector defaults or existing runtime links."""
    node = cast("GeometryNodeMeshCube", _new_node(group, "GeometryNodeMeshCube", x, y))
    for index in (1, 2, 3):
        cast("NodeSocketInt", node_inputs(node)[index]).default_value = 2
    _deliver_scale(
        group, node_inputs(node)[0], size, x=x, y=y, label="cube() size",
        error="cube(size) expects Float/Int or Vector size", combine_y=-60,
    )
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _empty_geometry(group: NodeTree, x: float = 0, y: float = 0) -> Value:
    """Create a valid Geometry value with zero elements.

    Empty geometry intentionally uses the same Mesh Line point-source contract as
    points(count), with Count fixed to 0 and no offset. This creates an ordinary
    Geometry socket without depending on implicit no-input join behavior.
    """
    node = cast("GeometryNodeMeshLine", _new_node(group, "GeometryNodeMeshLine", x, y))
    cast("NodeSocketInt", node_inputs(node)[0]).default_value = 0
    _set_vector_socket_default(node_inputs(node)[2], (0, 0, 0))
    _set_vector_socket_default(node_inputs(node)[3], (0, 0, 0))
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _set_vector_socket_value(group: NodeTree, socket: NodeSocket, value: object, label: str = "value") -> None:
    """Deliver a Vector to its resolved Blender consumer and respect implicit fields."""
    if _is_const_vector_like(value):
        deliver_input(group, socket, tuple(cast(Iterable[float], value)), context=label)
    elif isinstance(value, BackendOperand) and value.typ == TYPE_VECTOR:
        deliver_input(group, socket, value, context=label)
    else:
        raise CompileError(f"{label} expects Vector")


def _deliver_scale(
    group: NodeTree, socket: NodeSocket, scale: object, *, x: float, y: float, label: str, error: str, combine_y: float
) -> None:
    """Deliver a scalar-uniform or Vector scale to the resolved Blender input."""
    if isinstance(scale, AbsentOperand) and _is_number_type(scale.typ):
        deliver_input(group, socket, scale.copy(TYPE_VECTOR), context=label)
        return
    if isinstance(scale, DeferredConstant) and _is_number_type(scale.typ):
        scale = (scale.value,) * 3
    elif _is_const_number(scale):
        scale = (scale,) * 3
    if _is_const_vector_like(scale) or (
        isinstance(scale, BackendOperand) and scale.typ == TYPE_VECTOR
    ):
        _set_vector_socket_value(group, socket, scale, label=label)
    elif isinstance(scale, Value) and _is_number_type(scale.typ):
        combined = _combine_xyz(group, scale, scale, scale, x - 180, y + combine_y)
        deliver_input(group, socket, combined, context=label)
    else:
        raise CompileError(error)


def _deliver_euler_rotation(
    group: NodeTree, socket: NodeSocket, rotation: object, *, x: float, y: float, label: str, error: str
) -> None:
    """Convert a Vector Euler argument to Rotation at its resolved input."""
    if isinstance(rotation, AbsentOperand) and rotation.typ == TYPE_VECTOR:
        rotation = rotation.copy(TYPE_ROTATION)
    elif isinstance(rotation, DeferredConstant) and rotation.typ == TYPE_VECTOR:
        rotation = DeferredConstant(TYPE_ROTATION, rotation.value)
    elif _is_const_vector_like(rotation):
        rotation = DeferredConstant(TYPE_ROTATION, tuple(cast(Iterable[float], rotation)))
    elif isinstance(rotation, Value) and rotation.typ == TYPE_VECTOR:
        rotation = _euler_to_rotation(group, rotation, x - 180, y - 120)
    else:
        raise CompileError(error)
    deliver_input(group, socket, rotation, context=label)


def _socket_by_name_or_index(node: Node, name: str, index: int) -> NodeSocket:
    """Return a node input by stable name, falling back to Blender's index order."""
    socket = node_inputs(node).get(name) if hasattr(node_inputs(node), "get") else None
    return socket if socket is not None else node_inputs(node)[index]


def _point_geometry(group: NodeTree, position: object, x: float = 0, y: float = 0) -> Value:
    """Create one point and set its position from a const or runtime Vector."""
    geo = _points_geometry(group, 1, x, y)
    node = cast("GeometryNodeSetPosition", _new_node(group, "GeometryNodeSetPosition", x + 220, y))
    deliver_input(group, node_inputs(node)[0], geo, context="Geometry input")
    _set_vector_socket_value(group, node_inputs(node)[2], position, label="point() position")
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _line_geometry(group: NodeTree, start: object, end: object, x: float = 0, y: float = 0) -> Value:
    """Create a Curve Primitive Line from const or runtime Vector endpoints."""
    node = cast("GeometryNodeCurvePrimitiveLine", _new_node(group, "GeometryNodeCurvePrimitiveLine", x, y))
    if hasattr(node, "mode"):
        try:
            node.mode = "POINTS"
        except Exception:
            _logger.debug("Could not set Curve Primitive Line mode to POINTS; using current mode", exc_info=True)
    start_socket = _socket_by_name_or_index(node, "Start", 0)
    end_socket = _socket_by_name_or_index(node, "End", 1)
    _set_vector_socket_value(group, start_socket, start, label="line() start")
    _set_vector_socket_value(group, end_socket, end, label="line() end")
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _join_geometry(group: NodeTree, geos: Sequence[BackendOperand], x: float = 0, y: float = 0) -> BackendOperand:
    """Join Geometry values, using empty_geometry as the identity for empty lists."""
    if len(geos) == 0:
        return _empty_geometry(group, x, y)
    for geo in geos:
        if not isinstance(geo, (Value, AbsentOperand)) or geo.typ != TYPE_GEOMETRY:
            raise CompileError("join() expects Geometry arguments")
    if join_is_identity(len(geos)):
        return geos[0]
    node = cast("GeometryNodeJoinGeometry", _new_node(group, "GeometryNodeJoinGeometry", x, y))
    for geo in geos:
        deliver_input(group, node_inputs(node)[0], geo, context="join()")
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)

def _normalize_points(points: object) -> list[tuple[float, ...]]:
    """Return a compile-time list of 3D point tuples for polyline()."""
    if not isinstance(points, list) or len(points) < 2:
        raise CompileError("polyline(points) expects a compile-time list with at least 2 vector points")
    out = []
    for p in points:
        if _is_const_vector(p):
            out.append(tuple(float(c) for c in p))
        elif isinstance(p, (tuple, list)) and len(p) == 3:
            out.append(tuple(_as_float_const(c, "point component") for c in p))
        else:
            raise CompileError("polyline(points) expects vector(x,y,z) points")
    return out

def _polyline_geometry(group: NodeTree, points: object, x: float = 0, y: float = 0) -> Value:
    """Build a curve polyline as joined Curve Primitive Line segments."""
    points = _normalize_points(points)
    segments = []
    for idx, (a, b) in enumerate(zip(points, points[1:])):
        node = cast("GeometryNodeCurvePrimitiveLine", _new_node(group, "GeometryNodeCurvePrimitiveLine", x, y - idx * 90))
        _set_vector_socket_value(group, node_inputs(node)[0], a, label="polyline() start")
        _set_vector_socket_value(group, node_inputs(node)[1], b, label="polyline() end")
        segments.append(Value(node_outputs(node)[0], TYPE_GEOMETRY))
    return cast(Value, _join_geometry(group, segments, x + 280, y))



def _transform_geometry(
    group: NodeTree,
    geo: BackendOperand,
    *,
    translation: object,
    scale: object,
    rotation: object,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Apply translation, Euler rotation and scale with resolved input semantics."""
    if geo.typ != TYPE_GEOMETRY:
        raise CompileError("transform() expects Geometry")
    node = cast("GeometryNodeTransform", _new_node(group, "GeometryNodeTransform", x, y))
    deliver_input(group, node_inputs(node)[0], geo, context="Geometry input")
    if translation is not None:
        _set_vector_socket_value(group, node_inputs(node)[2], translation, label="translation=")
    if rotation is not None:
        _deliver_euler_rotation(
            group, node_inputs(node)[3], rotation, x=x, y=y,
            label="transform() rotation", error="rotation= must be Vector in radians",
        )
    if scale is not None:
        _deliver_scale(
            group, node_inputs(node)[4], scale, x=x, y=y, label="scale=",
            error="scale= must be Float/Int or Vector", combine_y=-80,
        )
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _realize_instances(group: NodeTree, geo: BackendOperand, x: float = 0, y: float = 0) -> Value:
    """Function `_realize_instances` used by the NodeForge addon."""
    if geo.typ != TYPE_GEOMETRY:
        raise CompileError("realize_instances() expects Geometry")
    node = cast("GeometryNodeRealizeInstances", _new_node(group, "GeometryNodeRealizeInstances", x, y))
    deliver_input(group, node_inputs(node)[0], geo, context="Geometry input")
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _points_geometry(group: NodeTree, count: object, x: float = 0, y: float = 0) -> Value:
    """Create a runtime point/vertex geometry with Count controlled by an Int value.

    This uses Mesh Line as a compact point source. Positions are normally set later
    with set_position(points, vector_field).
    """
    node = cast("GeometryNodeMeshLine", _new_node(group, "GeometryNodeMeshLine", x, y))
    _set_int_like_socket(
        group, node_inputs(node)[0], count, label="points() Count", minimum=0,
        type_error="points(count) expects an Int count",
    )
    # Start at origin and use zero offset; set_position() can place points by Index.
    _set_vector_socket_default(node_inputs(node)[2], (0, 0, 0))
    _set_vector_socket_default(node_inputs(node)[3], (0, 0, 0))
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)


def _set_position_geometry(
    group: NodeTree,
    geo: BackendOperand,
    pos: BackendOperand,
    *,
    selection: BackendOperand | None,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Expression-form set_position(geometry, position, selection=...)."""
    if geo.typ != TYPE_GEOMETRY:
        raise CompileError("set_position(geo, position) first argument must be Geometry")
    if pos.typ != TYPE_VECTOR:
        raise CompileError("set_position(geo, position) second argument must be Vector")
    if selection is not None and (not isinstance(selection, BackendOperand) or selection.typ != TYPE_BOOL):
        raise CompileError("set_position(..., selection=...) expects Bool selection")
    node = cast("GeometryNodeSetPosition", _new_node(group, "GeometryNodeSetPosition", x, y))
    deliver_input(group, node_inputs(node)[0], geo, context="Geometry input")
    cast("NodeSocketBool", node_inputs(node)[1]).default_value = True
    if selection is not None:
        deliver_input(group, node_inputs(node)[1], selection, context="selection field")
    deliver_input(group, node_inputs(node)[2], pos, context="set_position() Position")
    return Value(node_outputs(node)[0], TYPE_GEOMETRY)




def _instance_on_points(
    group: NodeTree,
    instance: BackendOperand,
    points: BackendOperand,
    *,
    selection: BackendOperand | None,
    scale: object,
    rotation: object,
    realize: bool,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Place instance geometry on point geometry and optionally realize instances."""
    if instance.typ != TYPE_GEOMETRY:
        raise CompileError("instance_on_points(instance, points) first argument must be Geometry")
    if points.typ != TYPE_GEOMETRY:
        raise CompileError("instance_on_points(instance, points) second argument must be Geometry")
    if selection is not None and (not isinstance(selection, BackendOperand) or selection.typ != TYPE_BOOL):
        raise CompileError("instance_on_points selection= expects Bool")
    node = cast("GeometryNodeInstanceOnPoints", _new_node(group, "GeometryNodeInstanceOnPoints", x, y))
    deliver_input(group, node_inputs(node)[0], points, context="instance_on_points() Points")
    cast("NodeSocketBool", node_inputs(node)[1]).default_value = True
    if selection is not None:
        deliver_input(group, node_inputs(node)[1], selection, context="selection field")
    deliver_input(group, node_inputs(node)[2], instance, context="instance_on_points() Instance")
    if scale is not None:
        _deliver_scale(
            group, node_inputs(node)[6], scale, x=x, y=y, label="instance_on_points scale",
            error="instance_on_points scale= expects Float/Int or Vector", combine_y=-80,
        )
    if rotation is not None:
        _deliver_euler_rotation(
            group, node_inputs(node)[5], rotation, x=x, y=y,
            label="instance_on_points rotation",
            error="instance_on_points rotation= expects Vector in radians",
        )
    out = Value(node_outputs(node)[0], TYPE_GEOMETRY)
    if realize:
        return _realize_instances(group, out, x + 240, y)
    return out


def _sample_index_geometry(
    group: NodeTree,
    geometry: BackendOperand,
    value: BackendOperand,
    index: object,
    *,
    domain: str,
    clamp: bool,
    x: float = 0,
    y: float = 0,
) -> Value:
    """Build one typed Geometry Nodes Sample Index operation from normalized inputs."""
    if not isinstance(geometry, (Value, AbsentOperand)) or geometry.typ != TYPE_GEOMETRY:
        raise CompileError("sample_index() first argument must be Geometry")
    if not isinstance(value, (Value, AbsentOperand)):
        raise CompileError("sample_index() value must be a runtime field")
    data_type = _attribute_data_type(value.typ)
    if data_type is None:
        raise CompileError("sample_index() value supports Float, Int, Bool and Vector (also Color)")
    domain = normalize_attribute_domain(domain, "sample_index()")
    if type(clamp) is not bool:
        raise CompileError("sample_index() clamp= must be a compile-time Bool")
    if isinstance(index, BackendOperand):
        if index.typ != TYPE_INT:
            raise CompileError("sample_index() index must be Int")
        constant_index = None
    else:
        constant_index = normalize_int_constant(cast(int, index))

    node = cast("GeometryNodeSampleIndex", _new_node(group, "GeometryNodeSampleIndex", x, y))
    node.data_type = cast("typing.Literal[rna_enums.AttributeTypeItems]", data_type)
    node.domain = cast("typing.Literal[rna_enums.AttributeDomainItems]", domain)
    node.clamp = clamp
    deliver_input(group, node_inputs(node)["Geometry"], geometry, context="Geometry input")
    deliver_input(group, node_inputs(node)["Value"], value, context="attribute Value")
    if constant_index is None:
        deliver_input(group, node_inputs(node)["Index"], index, context="sample_index() Index")
    else:
        deliver_input(group, node_inputs(node)["Index"], constant_index, context="sample_index() Index")
    return Value(node_outputs(node)["Value"], value.typ)


__all__ = ['_set_int_like_socket', '_set_float_like_socket', '_grid_geometry', '_store_named_attribute_geometry', '_set_material_geometry', '_set_vector_socket_default', '_set_rotation_socket_default', '_euler_to_rotation', '_is_const_number', '_is_const_vector_like', '_cube_geometry', '_join_geometry', '_normalize_points', '_polyline_geometry', '_transform_geometry', '_realize_instances', '_points_geometry', '_set_position_geometry', '_instance_on_points', '_capture_attribute_geometry', '_sample_index_geometry']


def _capture_attribute_geometry(
    group: NodeTree,
    geometry: BackendOperand,
    value: BackendOperand,
    *,
    selection: BackendOperand | None,
    domain: str,
    data_type: str | None,
    x: float = 0,
    y: float = 0,
) -> tuple[Value, Value]:
    """Capture a field on geometry and return (geometry, anonymous attribute field)."""
    if not isinstance(geometry, (Value, AbsentOperand)) or geometry.typ != TYPE_GEOMETRY:
        raise CompileError("capture_attribute() expects Geometry")
    if not isinstance(value, (Value, AbsentOperand)):
        raise CompileError("capture_attribute() value must be a runtime field")
    socket_type_to_value_type = {token: typ for typ, token in CAPTURE_ITEM_TYPES.items()}
    socket_type = (data_type.upper() if data_type else cast(Mapping[RuntimeType, str], CAPTURE_ITEM_TYPES).get(value.typ))
    if socket_type not in socket_type_to_value_type:
        raise CompileError("capture_attribute() supports Float, Int, Bool and Vector values (also Color and Rotation)")
    domain = normalize_attribute_domain(domain, "capture_attribute()")
    if selection is not None and (not isinstance(selection, BackendOperand) or selection.typ != TYPE_BOOL):
        raise CompileError("capture_attribute() selection= must be a Bool expression")
    node = cast("GeometryNodeCaptureAttribute", _new_node(group, "GeometryNodeCaptureAttribute", x, y))
    node.domain = cast("typing.Literal[rna_enums.AttributeDomainItems]", domain)
    node.capture_items.new(cast("rna_enums.NodeSocketDataTypeItems", socket_type), "Value")
    deliver_input(group, node_inputs(node)["Geometry"], geometry, context="Geometry input")
    if selection is None:
        cast("NodeSocketBool", node_inputs(node)["Selection"]).default_value = True
    else:
        deliver_input(group, node_inputs(node)["Selection"], selection, context="attribute Selection")
    if isinstance(value, Value) and cast(Mapping[RuntimeType, str], CAPTURE_ITEM_TYPES).get(value.typ) != socket_type:
        # Existing explicit capture type overrides allow Blender to convert a
        # linked field; this is not an implicit raw constant conversion.
        group.links.new(value.socket, node_inputs(node)["Value"])
    else:
        if isinstance(value, AbsentOperand):
            value = value.copy(runtime_socket_nf_type(node_inputs(node)["Value"]))
        deliver_input(group, node_inputs(node)["Value"], value, context="attribute Value")
    return Value(node_outputs(node)["Geometry"], TYPE_GEOMETRY), Value(node_outputs(node)["Value"], socket_type_to_value_type[socket_type])
