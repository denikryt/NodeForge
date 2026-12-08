"""Helpers for preserving Group-node links and visible input values during updates."""

from math import isfinite

from .interface import (
    _get_group_input_defaults,
    _set_socket_default,
)



def _apply_group_defaults_to_node(node):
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

def _socket_type_name(socket):
    """Return the Blender socket class name used for transient update matching."""
    return str(getattr(socket, "bl_idname", None) or getattr(socket, "bl_socket_idname", None) or "")


def _socket_keys(sockets, direction):
    """Return ordered ``(socket, key)`` pairs for one node socket collection."""
    counts = {}
    result = []
    for socket in sockets:
        signature = (str(direction), str(getattr(socket, "name", "")), _socket_type_name(socket))
        ordinal = counts.get(signature, 0)
        counts[signature] = ordinal + 1
        result.append((socket, signature + (ordinal,)))
    return result


def _copy_socket_default_value(socket):
    """Function `_copy_socket_default_value` used by the NodeForge addon."""
    if socket is None or not hasattr(socket, "default_value"):
        return None
    try:
        val = socket.default_value
        if isinstance(val, (float, int, bool, str)):
            return val
        try:
            return tuple(float(v) for v in val)
        except Exception:
            return val
    except Exception:
        return None


def _set_captured_socket_default(socket, value):
    """Restore a captured socket value, including Blender ID pointer values."""
    if socket is None or not hasattr(socket, "default_value"):
        return False
    try:
        socket.default_value = value
        return True
    except Exception:
        return _set_socket_default(socket, value)


def _defaults_equal(a, b, eps=1e-6):
    """Function `_defaults_equal` used by the NodeForge addon."""
    if a is None or b is None:
        return False
    if isinstance(a, (tuple, list)) or isinstance(b, (tuple, list)):
        try:
            if len(a) != len(b):
                return False
            return all(abs(float(x) - float(y)) <= eps for x, y in zip(a, b))
        except Exception:
            return False
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    try:
        return abs(float(a) - float(b)) <= eps
    except Exception:
        return a == b


def _rotation_defaults_equal(socket_value, stored_value):
    """Compare the canonical binary32 Rotation triples without epsilon suppression.

    Blender exposes NodeSocketRotation values as Euler components; both the
    captured socket value and persisted declaration default are binary32.
    Malformed values count as edited, so update cannot silently lose an edit.
    """
    try:
        if len(socket_value) != 3 or len(stored_value) != 3:
            return False
        components = (*socket_value, *stored_value)
        if any(type(part) not in (float, int) or not isfinite(part) for part in components):
            return False
        return all(float(a) == float(b) for a, b in zip(socket_value, stored_value))
    except (TypeError, ValueError, OverflowError):
        return False
