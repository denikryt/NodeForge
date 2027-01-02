"""Helpers for preserving Group-node links and visible input values during updates."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, Sequence, cast

if TYPE_CHECKING:
    from bpy.types import NodeTreeInterfaceSocket, NodeSocket, GeometryNodeGroup

from math import isfinite
from .input_delivery import _WritableDefaultSocket

from .interface import (
    _get_group_input_defaults,
    _set_socket_default,
)



def _apply_group_defaults_to_node(node: GeometryNodeGroup) -> None:
    """Apply declared defaults to a newly placed Group Node."""
    group = getattr(node, "node_tree", None)
    if group is None:
        return
    defaults = _get_group_input_defaults(group)
    for sock, key in _socket_keys(getattr(node, "inputs", []), "INPUT"):
        if not hasattr(sock, "default_value"):
            continue
        entry = defaults.get(key[1:])
        if isinstance(entry, dict) and entry.get("has_default", True) and "default" in entry:
            _set_socket_default(sock, entry.get("default"))

def _socket_type_name(socket: NodeSocket) -> str:
    """Return the Blender socket class name used for transient update matching."""
    return str(getattr(socket, "bl_idname", None) or getattr(socket, "bl_socket_idname", None) or "")


def _socket_keys(sockets: Iterable[NodeSocket], direction: str) -> list[tuple[NodeSocket, tuple[str, str, str, int]]]:
    """Return ordered ``(socket, key)`` pairs for one node socket collection."""
    counts = {}
    result = []
    for socket in sockets:
        signature = (str(direction), str(getattr(socket, "name", "")), _socket_type_name(socket))
        ordinal = counts.get(signature, 0)
        counts[signature] = ordinal + 1
        result.append((socket, signature + (ordinal,)))
    return result


def _copy_socket_default_value(socket: NodeSocket | NodeTreeInterfaceSocket | None) -> object:
    """Capture a readable socket value, preserving opaque Blender ID pointers."""
    if socket is None or not hasattr(socket, "default_value"):
        return None
    val = cast(_WritableDefaultSocket, socket).default_value
    if isinstance(val, (float, int, bool, str)):
        return val
    try:
        return tuple(float(v) for v in cast(Iterable[float], val))
    except Exception:
        return val


def _set_captured_socket_default(socket: NodeSocket | None, value: object) -> bool:
    """Restore a captured socket value, including Blender ID pointer values."""
    if socket is None or not hasattr(socket, "default_value"):
        return False
    try:
        cast(_WritableDefaultSocket, socket).default_value = value
        return True
    except Exception:
        return _set_socket_default(socket, value)


def _defaults_equal(a: object, b: object, eps: float = 1e-6) -> bool:
    """Function `_defaults_equal` used by the NodeForge addon."""
    if a is None or b is None:
        return False
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        try:
            if len(cast(Sequence[object], a)) != len(cast(Sequence[object], b)):
                return False
            return all(abs(float(x) - float(y)) <= eps for x, y in zip(cast(Sequence[float], a), cast(Sequence[float], b)))
        except Exception:
            return False
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    try:
        return abs(float(cast(float, a)) - float(cast(float, b))) <= eps
    except Exception:
        return a == b


def _rotation_defaults_equal(socket_value: object, stored_value: object) -> bool:
    """Compare the canonical binary32 Rotation triples without epsilon suppression.

    Blender exposes NodeSocketRotation values as Euler components; both the
    captured socket value and persisted declaration default are binary32.
    Malformed values count as edited, so update cannot silently lose an edit.
    """
    try:
        if len(cast(Sequence[object], socket_value)) != 3 or len(cast(Sequence[object], stored_value)) != 3:
            return False
        components = (*cast(Sequence[object], socket_value), *cast(Sequence[object], stored_value))
        if any(type(part) not in (float, int) or not isfinite(cast(float, part)) for part in components):
            return False
        return all(float(a) == float(b) for a, b in zip(cast(Sequence[float], socket_value), cast(Sequence[float], stored_value)))
    except (TypeError, ValueError, OverflowError):
        return False
