"""Canonical detached NodeForge values and scalar default normalization."""

from __future__ import annotations

import math
import struct

from .errors import CompileError
from .nf_types import NFType


INT_MIN = -2_147_483_648
INT_MAX = 2_147_483_647
FLOAT_MAX = 3.4028234663852886e38


class ConstVector(tuple):
    """Immutable three-component compile-time vector carrier."""


def normalize_int_constant(value: int) -> int:
    """Validate and return one statically known NodeForge signed-32 Int value."""
    if type(value) is not int or not INT_MIN <= value <= INT_MAX:
        raise CompileError(
            "NodeForge Int value must be in signed 32-bit range "
            "[-2147483648, 2147483647]"
        )
    return value


def _to_host_float(value: int | float) -> float:
    """Convert an exact numeric carrier to host float while rejecting Bool."""
    if type(value) not in {int, float}:
        raise CompileError("NodeForge Float value must be numeric")
    try:
        return float(value)
    except OverflowError as exc:
        raise CompileError("NodeForge Float value must be finite and binary32-representable") from exc


def normalize_float_constant(value: int | float) -> float:
    """Return the canonical finite binary32 carrier for a known NodeForge Float."""
    host = _to_host_float(value)
    if not math.isfinite(host) or abs(host) > FLOAT_MAX:
        raise CompileError("NodeForge Float value must be finite and binary32-representable")
    try:
        packed = struct.pack("!f", host)
    except (OverflowError, struct.error) as exc:
        raise CompileError("NodeForge Float value must be finite and binary32-representable") from exc
    result = struct.unpack("!f", packed)[0]
    if not math.isfinite(result):
        raise CompileError("NodeForge Float value must be finite and binary32-representable")
    return result


def canonicalize_color_components(value: object) -> tuple[float, float, float, float]:
    """Canonicalize detached RGBA defaults as four finite nonnegative binary32 values."""
    if type(value) not in {tuple, list} or len(value) != 4:
        raise CompileError("Color default must contain exactly four numeric RGBA components")
    components = []
    for index, item in enumerate(value):
        if type(item) not in {float, int} or item < 0:
            raise CompileError(f"Color default component {index} must be finite and nonnegative")
        try:
            component = normalize_float_constant(item)
        except CompileError as exc:
            raise CompileError(f"Color default component {index}: {exc}") from exc
        components.append(component)
    return tuple(components)


def canonicalize_group_input_default(typ: NFType, value: object) -> object:
    """Return the detached canonical default used for semantic/physical parity."""
    if typ is NFType.FLOAT:
        return normalize_float_constant(value)
    if typ is NFType.INT:
        return normalize_int_constant(value)
    if typ is NFType.BOOL:
        if type(value) is not bool:
            raise CompileError("Bool group input default must be Bool")
        return value
    if typ is NFType.COLOR:
        return canonicalize_color_components(value)
    if typ is NFType.ROTATION:
        if type(value) not in {tuple, list} or len(value) != 3:
            raise CompileError("Rotation default must contain exactly three numeric XYZ components")
        components = []
        for index, component in enumerate(value):
            if type(component) not in {int, float}:
                raise CompileError(f"Rotation default component {index} must be numeric (not Bool)")
            try:
                components.append(normalize_float_constant(component))
            except CompileError as exc:
                raise CompileError(f"Rotation default component {index}: {exc}") from exc
        return tuple(components)
    if typ is NFType.VECTOR:
        try:
            values = tuple(value)
        except TypeError as exc:
            raise CompileError("Vector group input default must contain three numeric components") from exc
        if len(values) != 3:
            raise CompileError("Vector group input default must contain three numeric components")
        return tuple(normalize_float_constant(component) for component in values)
    if typ is NFType.STRING:
        if not isinstance(value, str):
            raise CompileError("String group input default must be String")
        return value
    raise CompileError(f"{typ} does not own a semantic group input default")
