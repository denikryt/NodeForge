"""Declarative namespace inventory for NodeForge DSL builtins."""

from .constants import (
    _VECTOR_MATH_FLOAT_OUTPUT,
    _VECTOR_MATH_VECTOR_OUTPUT_1,
    _VECTOR_MATH_VECTOR_OUTPUT_2,
)

IR_CAPABLE_BUILTIN_NAMES = frozenset(
    {"vector"}
    | set(_VECTOR_MATH_FLOAT_OUTPUT)
    | set(_VECTOR_MATH_VECTOR_OUTPUT_1)
    | set(_VECTOR_MATH_VECTOR_OUTPUT_2)
    | {"position", "normal", "index", "id"}
    | {
        "grid",
        "grid_uv",
        "empty_geometry",
        "points",
        "point",
        "line",
        "set_position",
        "store_named_attribute",
        "capture_attribute",
        "sample_index",
        "set_material",
        "cube",
        "join",
        "transform",
        "polyline",
        "instance_on_points",
        "realize_instances",
        "node",
        "geometry_builder",
    }
)


CALLABLE_BUILTIN_NAMES = IR_CAPABLE_BUILTIN_NAMES
RUNTIME_BUILTIN_NAMES = frozenset({"range", "repeat_range"})
BUILTIN_NAMES = frozenset(CALLABLE_BUILTIN_NAMES | RUNTIME_BUILTIN_NAMES)




__all__ = [
    "IR_CAPABLE_BUILTIN_NAMES",
    "BUILTIN_NAMES",
    "CALLABLE_BUILTIN_NAMES",
    "RUNTIME_BUILTIN_NAMES",
]
