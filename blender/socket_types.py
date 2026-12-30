"""Shared physical Blender socket typing for compiler backends."""

from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from bpy.types import Node, NodeInputs, NodeOutputs, NodeSocket, NodeTree

from ..core.errors import CompileError
from ..core.nf_types import NFType
from ..core.class_types import RuntimeType, physical_type


_SOCKET_IDNAME_BY_NF_TYPE = {
    NFType.FLOAT: "NodeSocketFloat",
    NFType.VECTOR: "NodeSocketVector",
    NFType.COLOR: "NodeSocketColor",
    NFType.BOOL: "NodeSocketBool",
    NFType.GEOMETRY: "NodeSocketGeometry",
    NFType.INT: "NodeSocketInt",
    NFType.MATERIAL: "NodeSocketMaterial",
    NFType.OBJECT: "NodeSocketObject",
    NFType.STRING: "NodeSocketString",
    NFType.BUNDLE: "NodeSocketBundle",
    NFType.ROTATION: "NodeSocketRotation",
}


def socket_type_for_nf_type(typ: RuntimeType) -> str:
    """Return the canonical Blender interface/runtime socket idname for one NFType."""
    return _SOCKET_IDNAME_BY_NF_TYPE[physical_type(typ)]


def runtime_socket_nf_type(socket: NodeSocket | None) -> NFType | None:
    """Return the exact canonical runtime type represented by a Blender node socket."""
    bl_idname = getattr(socket, "bl_idname", "") or ""
    for typ, socket_idname in _SOCKET_IDNAME_BY_NF_TYPE.items():
        if bl_idname.startswith(socket_idname):
            return typ
    return None


def runtime_socket_owner_tree(socket: NodeSocket | None) -> NodeTree | None:
    """Return the owning node tree for an ordinary node socket, or ``None``."""
    node = getattr(socket, "node", None)
    if node is None:
        return None
    # RNA nodes are owned by NodeTree IDs; the base stub exposes only ID.
    return cast("NodeTree | None", getattr(node, "id_data", None))


def validate_runtime_value_socket(
    socket: NodeSocket | None,
    expected_type: RuntimeType,
    expected_group: NodeTree,
    *,
    context: str,
    require_output: bool = True,
) -> NodeSocket:
    """Validate one physical runtime-value socket at a compiler-owned boundary."""
    expected_type = physical_type(expected_type)
    actual_type = runtime_socket_nf_type(socket)
    if actual_type is None:
        bl_idname = getattr(socket, "bl_idname", "<unknown>")
        raise CompileError(f"{context}: unsupported Blender runtime socket type {bl_idname!r}")
    if actual_type is not expected_type:
        raise CompileError(
            f"{context}: physical socket type is {actual_type.value}, expected {expected_type.value}"
        )
    if require_output and getattr(socket, "is_output", None) is not True:
        raise CompileError(f"{context}: runtime values must reference ordinary output sockets")
    if runtime_socket_owner_tree(socket) is not expected_group:
        raise CompileError(f"{context}: runtime socket does not belong to the current Geometry Nodes group")
    # The existing type/output/owner guards above reject missing sockets.
    return cast("NodeSocket", socket)





def node_inputs(node: Node) -> NodeInputs:
    """Return the live input collection owned by a constructed native node.

    Specialized generated stubs mark it optional and restrict dynamic indices;
    the RNA Node contract always exposes its live NodeInputs collection.
    """
    return cast("NodeInputs", node.inputs)


def node_outputs(node: Node) -> NodeOutputs:
    """Return the live output collection owned by a constructed native node."""
    return cast("NodeOutputs", node.outputs)


__all__ = [
    "socket_type_for_nf_type",
    "runtime_socket_nf_type",
    "runtime_socket_owner_tree",
    "validate_runtime_value_socket",
]
