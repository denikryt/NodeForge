"""Compile-time value evaluation and conservative runtime-fold probing."""

from collections.abc import Sequence
from typing import TypeGuard

import ast
import operator
from collections.abc import Callable
from typing import cast
from .constants import _ALLOWED_CONSTS, _BIN_OPS, _COMPARE_OPS
from ..core.errors import CompileError
from ..core.value_defaults import ConstVector
from .compile_time import _as_float_const, _is_const_vector
from ..core.nf_types import NFType
from ..core.value_defaults import INT_MIN, normalize_float_constant, normalize_int_constant
from .numeric_semantics import (
    evaluate_float_basic,
    evaluate_float_comparison,
    evaluate_float_divide,
    evaluate_float_floor_divide,
    evaluate_float_floored_modulo,
    evaluate_float_negate,
    evaluate_int_floor_divide,
    evaluate_int_floored_modulo,
    resolve_numeric_binary,
)


class ConstEvalUnavailable(Exception):
    """Signal that current compile-time evaluation cannot provide a value."""


NOT_FOLDABLE = object()


def _const_len(value: object) -> int:
    """Return the signed-32 NodeForge Int length of a compile-time sequence."""
    if isinstance(value, (list, tuple, str)):
        return normalize_int_constant(len(value))
    raise CompileError("len() expects a compile-time list/tuple/string")


def _is_compile_time_int(value: object) -> TypeGuard[int]:
    """Return True for integer compile-time range bounds, excluding booleans."""
    return type(value) is int


def _const_range(args: Sequence[object]) -> list[int]:
    """Evaluate range() for compile-time integer arguments only."""
    if len(args) not in {1, 2, 3}:
        raise CompileError("range() expects 1-3 arguments")
    if not all(_is_compile_time_int(arg) for arg in args):
        raise CompileError("range() arguments must be compile-time integers")
    normalized = [normalize_int_constant(arg) for arg in cast(Sequence[int], args)]
    if len(normalized) == 3 and normalized[2] == 0:
        raise CompileError("range() step must not be zero")
    return list(range(*normalized))


def _is_num(v: object) -> TypeGuard[int | float]:
    """Return True for compile-time scalar numbers, excluding booleans."""
    return type(v) in {int, float}


def _vec(v):
    """Normalize a compile-time vector-like value to canonical Float components."""
    if _is_const_vector(v):
        return ConstVector(tuple(normalize_float_constant(component) for component in v))
    if isinstance(v, (tuple, list)) and len(v) == 3 and all(_is_num(c) for c in v):
        return ConstVector(tuple(normalize_float_constant(component) for component in v))
    return None


def _numeric_type_for_value(value: object) -> NFType | None:
    """Return the semantic scalar numeric type encoded by one CT carrier."""
    if type(value) is int:
        return NFType.INT
    if type(value) is float:
        return NFType.FLOAT
    return None


def _float_result_or_unavailable(value: float | None, operation: str) -> float:
    """Return one finite target-equivalent Float result or signal CTFE unavailability."""
    if value is None:
        raise ConstEvalUnavailable(f"Compile-time {operation} overflow is unavailable")
    return value


def _eval_scalar_binary(operation, left, right):
    """Evaluate one typed scalar numeric binary operation with canonical NodeForge semantics."""
    left_type = _numeric_type_for_value(left)
    right_type = _numeric_type_for_value(right)
    result_type = resolve_numeric_binary(operation, left_type, right_type) if left_type and right_type else None
    if result_type is None:
        raise CompileError("Numeric operation expects Int or Float operands")

    if result_type is NFType.INT:
        a = normalize_int_constant(left)
        b = normalize_int_constant(right)
        if operation == "ADD":
            return normalize_int_constant(a + b)
        if operation == "SUBTRACT":
            return normalize_int_constant(a - b)
        if operation == "MULTIPLY":
            return normalize_int_constant(a * b)
        if operation == "FLOOR_DIVIDE":
            return evaluate_int_floor_divide(a, b)
        if operation == "MODULO":
            return evaluate_int_floored_modulo(a, b)
        raise CompileError(f"Unsupported Int operation: {operation}")

    if operation == "POWER":
        raise ConstEvalUnavailable("Compile-time POWER evaluation is unavailable")
    if operation in {"ADD", "SUBTRACT", "MULTIPLY"}:
        return _float_result_or_unavailable(
            evaluate_float_basic(operation, left, right),
            operation,
        )
    if operation == "DIVIDE":
        return _float_result_or_unavailable(evaluate_float_divide(left, right), operation)
    if operation == "FLOOR_DIVIDE":
        return _float_result_or_unavailable(evaluate_float_floor_divide(left, right), operation)
    if operation == "MODULO":
        return _float_result_or_unavailable(evaluate_float_floored_modulo(left, right), operation)
    raise ConstEvalUnavailable(f"Compile-time numeric operation {operation} is unavailable")


def _bin_add(a, b):
    """Evaluate compile-time addition, including canonical Vector addition."""
    av = _vec(a); bv = _vec(b)
    if av is not None and bv is not None:
        components = tuple(
            _float_result_or_unavailable(evaluate_float_basic("ADD", left, right), "Vector ADD")
            for left, right in zip(av, bv)
        )
        return ConstVector(components)
    if _is_num(a) and _is_num(b):
        return _eval_scalar_binary("ADD", a, b)
    if type(a) is bool or type(b) is bool:
        raise CompileError("Numeric operation expects Int or Float operands")
    return a + b


def _bin_sub(a, b):
    """Evaluate compile-time subtraction, including canonical Vector subtraction."""
    av = _vec(a); bv = _vec(b)
    if av is not None and bv is not None:
        components = tuple(
            _float_result_or_unavailable(evaluate_float_basic("SUBTRACT", left, right), "Vector SUBTRACT")
            for left, right in zip(av, bv)
        )
        return ConstVector(components)
    if _is_num(a) and _is_num(b):
        return _eval_scalar_binary("SUBTRACT", a, b)
    if type(a) is bool or type(b) is bool:
        raise CompileError("Numeric operation expects Int or Float operands")
    return a - b


def _bin_mul(a, b):
    """Evaluate compile-time multiplication, including canonical Vector scaling."""
    av = _vec(a); bv = _vec(b)
    if av is not None and _is_num(b):
        return ConstVector(tuple(
            _float_result_or_unavailable(evaluate_float_basic("MULTIPLY", component, b), "Vector MULTIPLY")
            for component in av
        ))
    if bv is not None and _is_num(a):
        return ConstVector(tuple(
            _float_result_or_unavailable(evaluate_float_basic("MULTIPLY", a, component), "Vector MULTIPLY")
            for component in bv
        ))
    if av is not None and bv is not None:
        return ConstVector(tuple(
            _float_result_or_unavailable(evaluate_float_basic("MULTIPLY", left, right), "Vector MULTIPLY")
            for left, right in zip(av, bv)
        ))
    if _is_num(a) and _is_num(b):
        return _eval_scalar_binary("MULTIPLY", a, b)
    if type(a) is bool or type(b) is bool:
        raise CompileError("Numeric operation expects Int or Float operands")
    return a * b


def _bin_div(a, b):
    """Evaluate division, mirroring Vector reciprocal-plus-SCALE runtime topology."""
    av = _vec(a)
    if av is not None and _is_num(b):
        inverse = _float_result_or_unavailable(evaluate_float_divide(1.0, b), "Vector DIVIDE")
        return ConstVector(tuple(
            _float_result_or_unavailable(
                evaluate_float_basic("MULTIPLY", component, inverse),
                "Vector DIVIDE",
            )
            for component in av
        ))
    if _is_num(a) and _is_num(b):
        return _eval_scalar_binary("DIVIDE", a, b)
    if type(a) is bool or type(b) is bool:
        raise CompileError("Numeric operation expects Int or Float operands")
    return a / b


def _const_sum(value):
    """Reduce a compile-time sequence left-to-right with NodeForge ADD semantics."""
    if not isinstance(value, (list, tuple)):
        raise CompileError("sum() expects one compile-time sequence")
    acc = 0
    for item in value:
        if type(item) is bool:
            raise CompileError("sum() does not accept Bool values")
        if type(item) not in {int, float}:
            raise CompileError("sum() expects one compile-time numeric sequence")
        acc = _eval_scalar_binary("ADD", acc, item)
    return acc


def _eval_joined_string(expr, env):
    """Evaluate an f-string whose interpolations are compile-time strings."""
    parts = []
    for item in expr.values:
        if isinstance(item, ast.Constant) and isinstance(item.value, str):
            parts.append(item.value)
            continue
        if isinstance(item, ast.FormattedValue):
            if item.conversion != -1 or item.format_spec is not None:
                raise CompileError("compile-time f-strings support only plain string interpolation")
            value = _const_eval(item.value, env)
            if not isinstance(value, str):
                raise CompileError("compile-time f-string interpolations must be strings")
            parts.append(value)
            continue
        raise CompileError("Unsupported compile-time f-string element")
    return "".join(parts)


def _require_compile_time_bool(value, message):
    """Return an exact compile-time Bool or raise the matching semantic error."""
    if type(value) is not bool:
        raise CompileError(message)
    return value


def _is_compile_time_owned_assignment_rhs(expr: ast.AST) -> bool:
    """Return whether an assignment root belongs to the compile-time metalayer."""
    if isinstance(expr, (ast.List, ast.Tuple, ast.JoinedStr)):
        return True
    return (
        isinstance(expr, ast.Call)
        and isinstance(expr.func, ast.Name)
        and expr.func.id in {"range", "len", "sum"}
    )


def is_negative_numeric_literal(expr: ast.AST) -> bool:
    """Recognize a signed numeric leaf, excluding Float -0.0 (0 - 0 is +0)."""
    return (
        isinstance(expr, ast.UnaryOp)
        and isinstance(expr.op, ast.USub)
        and isinstance(expr.operand, ast.Constant)
        and type(expr.operand.value) in {int, float}
        and not (type(expr.operand.value) is float and expr.operand.value == 0.0)
    )


def try_runtime_fold(expr, env):
    """Return a proven runtime replacement or ``NOT_FOLDABLE``.

    The policy remains intentionally closed-world. Compile-time value availability
    alone never authorizes removing Geometry Nodes computation.
    """
    if isinstance(expr, ast.Constant) and type(expr.value) in {bool, int, float, str}:
        return _const_eval(expr, env)
    if isinstance(expr, ast.Name) and expr.id in _ALLOWED_CONSTS:
        return _const_eval(expr, env)
    if is_negative_numeric_literal(expr):
        return _const_eval(expr, env)
    if isinstance(expr, (ast.BinOp, ast.Compare)) or (
        isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.UAdd, ast.USub))
    ):
        # Numeric runtime-capable expressions remain fail-closed for graph substitution.
        # Type-directed semantics defines their values here, but runtime folding is a separate
        # optimization. These expressions retain their runtime Geometry Nodes computation.
        return NOT_FOLDABLE
    return NOT_FOLDABLE

def _eval_constant(expr, env):
    """Normalize a supported scalar literal or signal unavailable CT evaluation."""
    if type(expr.value) is bool or isinstance(expr.value, str):
        return expr.value
    if type(expr.value) is int:
        return normalize_int_constant(expr.value)
    if type(expr.value) is float:
        return normalize_float_constant(expr.value)
    raise ConstEvalUnavailable(f"Unsupported compile-time constant: {type(expr.value).__name__}")


def _eval_name(expr, env):
    """Read the current environment while preserving numeric and Vector normalization."""
    if expr.id in env:
        value = env[expr.id]
        if type(value) is int:
            return normalize_int_constant(value)
        if type(value) is float:
            return normalize_float_constant(value)
        if _is_const_vector(value):
            return _vec(value)
        return value
    if expr.id in _ALLOWED_CONSTS:
        return normalize_float_constant(_ALLOWED_CONSTS[expr.id])
    raise ConstEvalUnavailable(f"No compile-time value for name: {expr.id}")


def _eval_subscript(expr, env):
    """Evaluate sequence then index and preserve indexing diagnostics."""
    seq = _const_eval(expr.value, env)
    idx = _const_eval(expr.slice, env)
    if type(idx) is not int:
        raise CompileError("compile-time list indexing requires an integer index")
    try:
        return cast(Callable[[object, int], object], operator.getitem)(seq, idx)
    except (IndexError, KeyError, TypeError) as exc:
        raise CompileError("compile-time list indexing failed") from exc


def _eval_attribute(expr, env):
    """Read an owned compile-time Vector component."""
    base = _const_eval(expr.value, env)
    v = _vec(base)
    if v is not None and expr.attr in {"x", "y", "z"}:
        return v[{"x": 0, "y": 1, "z": 2}[expr.attr]]
    raise CompileError(f"Unsupported compile-time attribute .{expr.attr}")


def _eval_unary(expr, env):
    """Preserve signed INT_MIN and scalar, Vector and Bool unary semantics."""
    if (
        isinstance(expr.op, ast.USub)
        and isinstance(expr.operand, ast.Constant)
        and type(expr.operand.value) is int
        and expr.operand.value == -INT_MIN
    ):
        return INT_MIN
    value = _const_eval(expr.operand, env)
    vector = _vec(value)
    if isinstance(expr.op, ast.USub):
        if vector is not None:
            return ConstVector(tuple(
                _float_result_or_unavailable(
                    evaluate_float_basic("MULTIPLY", component, -1.0),
                    "Vector NEGATE",
                )
                for component in vector
            ))
        if type(value) is int:
            return normalize_int_constant(-normalize_int_constant(value))
        if type(value) is float:
            return _float_result_or_unavailable(evaluate_float_negate(value), "Float NEGATE")
        raise CompileError("Unary minus expects Int, Float or Vector")
    if isinstance(expr.op, ast.UAdd):
        if vector is not None:
            return vector
        if type(value) is int:
            return normalize_int_constant(value)
        if type(value) is float:
            return normalize_float_constant(value)
        raise ConstEvalUnavailable("Compile-time unary plus is unavailable")
    if isinstance(expr.op, ast.Not):
        return not _require_compile_time_bool(value, "not expects Bool")
    raise ConstEvalUnavailable(f"Unsupported compile-time unary operator: {type(expr.op).__name__}")


def _eval_binary(expr, env):
    """Evaluate both operands in source order using the current numeric policy."""
    left = _const_eval(expr.left, env)
    right = _const_eval(expr.right, env)
    operation = _BIN_OPS.get(type(expr.op))
    if operation is None:
        raise ConstEvalUnavailable(f"Unsupported compile-time binary operator: {type(expr.op).__name__}")
    try:
        if operation == "ADD":
            return _bin_add(left, right)
        if operation == "SUBTRACT":
            return _bin_sub(left, right)
        if operation == "MULTIPLY":
            return _bin_mul(left, right)
        if operation == "DIVIDE":
            return _bin_div(left, right)
        if operation in {"FLOOR_DIVIDE", "MODULO", "POWER"}:
            return _eval_scalar_binary(operation, left, right)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError) as exc:
        raise ConstEvalUnavailable("Compile-time numeric operation is unavailable") from exc
    raise ConstEvalUnavailable(f"Unsupported compile-time numeric operation: {operation}")


def _eval_boolean(expr, env):
    """Evaluate every operand eagerly before validating exact Bool values."""
    vals = [_const_eval(v, env) for v in expr.values]
    if not all(type(value) is bool for value in vals):
        raise CompileError("Boolean operations expect Bool values")
    if isinstance(expr.op, ast.And):
        return all(vals)
    if isinstance(expr.op, ast.Or):
        return any(vals)
    raise ConstEvalUnavailable(f"Unsupported compile-time Boolean operator: {type(expr.op).__name__}")


def _eval_comparison(expr, env):
    """Defer chained comparisons and preserve typed single-comparison semantics."""
    if len(expr.ops) != 1 or len(expr.comparators) != 1:
        # Chained comparisons are a supported runtime-language form. CTFE
        # deliberately leaves their pairwise/runtime semantics to the frontend.
        raise ConstEvalUnavailable("Compile-time chained comparison evaluation is unavailable")
    left = _const_eval(expr.left, env)
    right = _const_eval(expr.comparators[0], env)
    op_node = expr.ops[0]
    operation = _COMPARE_OPS.get(type(op_node))
    if operation is None:
        raise ConstEvalUnavailable(f"Unsupported compile-time comparison: {type(op_node).__name__}")
    left_type = _numeric_type_for_value(left)
    right_type = _numeric_type_for_value(right)
    if left_type is not None or right_type is not None:
        if left_type is None or right_type is None:
            raise CompileError("Comparison inputs must both be numeric, both Bool, or both Vector")
        if left_type is NFType.INT and right_type is NFType.INT:
            a = normalize_int_constant(cast(int, left))
            b = normalize_int_constant(cast(int, right))
            if operation == "LESS_THAN": return a < b
            if operation == "LESS_EQUAL": return a <= b
            if operation == "GREATER_THAN": return a > b
            if operation == "GREATER_EQUAL": return a >= b
            if operation == "EQUAL": return a == b
            if operation == "NOT_EQUAL": return a != b
        return evaluate_float_comparison(operation, cast(int | float, left), cast(int | float, right))
    # Dynamic comparison protocols may reject heterogeneous CT carriers; their
    # TypeError remains owned by this fallback rather than by numeric dispatch.
    try:
        if isinstance(op_node, ast.Lt):
            return cast(Callable[[object, object], object], operator.lt)(left, right)
        if isinstance(op_node, ast.LtE):
            return cast(Callable[[object, object], object], operator.le)(left, right)
        if isinstance(op_node, ast.Gt):
            return cast(Callable[[object, object], object], operator.gt)(left, right)
        if isinstance(op_node, ast.GtE):
            return cast(Callable[[object, object], object], operator.ge)(left, right)
        if isinstance(op_node, ast.Eq): return left == right
        if isinstance(op_node, ast.NotEq): return left != right
    except (TypeError, ValueError, OverflowError) as exc:
        raise ConstEvalUnavailable("Compile-time comparison is unavailable") from exc
    raise ConstEvalUnavailable(f"Unsupported compile-time comparison: {type(op_node).__name__}")


def _eval_call(expr, env):
    """Evaluate only compiler-owned calls and their ordered positional operands."""
    if not isinstance(expr.func, ast.Name):
        raise ConstEvalUnavailable("Compile-time evaluation does not own this callable")
    name = expr.func.id
    if name not in {"vector", "range", "len", "sum"}:
        raise ConstEvalUnavailable(f"Compile-time evaluation does not own callable: {name}")
    if expr.keywords:
        if name == "vector":
            raise ConstEvalUnavailable("Compile-time vector evaluation supports positional arguments only")
        raise CompileError("compile-time calls do not support keyword arguments")
    args = [_const_eval(a, env) for a in expr.args]
    if name == "vector":
        if len(args) != 3:
            raise CompileError("compile-time vector(x,y,z) expects 3 arguments")
        return ConstVector(tuple(_as_float_const(value, "vector component") for value in args))
    if name == "range":
        return _const_range(args)
    if name == "len":
        if len(args) != 1:
            raise CompileError("len() expects one argument")
        return _const_len(args[0])
    if name == "sum":
        if len(args) != 1:
            raise CompileError("sum() expects one argument")
        return _const_sum(args[0])
    raise ConstEvalUnavailable(f"Unsupported compile-time expression: {type(expr).__name__}")


def _const_eval(expr, env) -> object:
    """Evaluate one expression when the compiler-owned compile-time layer can."""
    if isinstance(expr, ast.Constant):
        return _eval_constant(expr, env)
    if isinstance(expr, ast.JoinedStr):
        return _eval_joined_string(expr, env)
    if isinstance(expr, ast.Name):
        return _eval_name(expr, env)
    if isinstance(expr, ast.List):
        return [_const_eval(e, env) for e in expr.elts]
    if isinstance(expr, ast.Tuple):
        return tuple(_const_eval(e, env) for e in expr.elts)
    if isinstance(expr, ast.Subscript):
        return _eval_subscript(expr, env)
    if isinstance(expr, ast.Attribute):
        return _eval_attribute(expr, env)
    if isinstance(expr, ast.UnaryOp):
        return _eval_unary(expr, env)
    if isinstance(expr, ast.BinOp):
        return _eval_binary(expr, env)
    if isinstance(expr, ast.BoolOp):
        return _eval_boolean(expr, env)
    if isinstance(expr, ast.Compare):
        return _eval_comparison(expr, env)
    if isinstance(expr, ast.Call):
        return _eval_call(expr, env)
    raise ConstEvalUnavailable(f"Unsupported compile-time expression: {type(expr).__name__}")




__all__ = [
    "ConstEvalUnavailable",
    "NOT_FOLDABLE",
    "_is_compile_time_int",
    "_const_range",
    "_const_eval",
    "_is_compile_time_owned_assignment_rhs",
    "try_runtime_fold",
]
