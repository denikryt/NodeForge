"""Pure semantic analysis for compiler-owned NodeForge builtin calls.

The module classifies compiler-owned callable builtins and input declarations.
It normalizes source call syntax and compile-time options without importing
Blender-facing builtin implementations.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from typing import Never

import ast
from dataclasses import dataclass
from typing import Callable

from ..core.type_capabilities import ATTRIBUTE_DATA_TYPES, CAPTURE_ITEM_TYPES
from .builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from .attribute_domains import normalize_attribute_domain
from .call_resolution import (
    AnalyzedCallOperand,
    ContextReadCallResult,
    NamedOutputsCallResult,
    ProjectedCallResult,
    RuntimeCallResult,
    TupleCallResult,
)
from .constants import (
    TYPE_BOOL,
    TYPE_FLOAT,
    TYPE_GEOMETRY,
    TYPE_INT,
    TYPE_MATERIAL,
    TYPE_STRING,
    TYPE_TOKEN_NAMES,
    TYPE_VECTOR,
    _VECTOR_MATH_FLOAT_OUTPUT,
    _VECTOR_MATH_VECTOR_OUTPUT_1,
    _VECTOR_MATH_VECTOR_OUTPUT_2,
)
from ..core.value_defaults import ConstVector
from .compile_time import _as_float_const, _is_const_number, _is_const_vector, _is_const_vector_like
from .consteval import (
    ConstEvalUnavailable,
    _const_eval,
)
from ..core.errors import CompileError, InternalCompilerError
from ..core.evaluation_modes import EvaluationMode
from .evaluation_resolution import (
    CompileTimeSelection,
    RuntimeRequired,
    resolve_argument_evaluation,
)
from ..core.nf_types import NFType, NUMERIC_NF_TYPES
from ..core.value_defaults import normalize_int_constant
from .group_context import GroupContextSlot


# Detached metadata preserves scalar kinds and recursively frozen container values.
type _DetachedLiteral = bool | int | float | str | None | tuple[_DetachedLiteral, ...]
type _RawLiteral = bool | int | float | str | tuple[_RawLiteral, ...]
type _SocketSelector = str | int | tuple[str, str]

_COMPILE_TIME_ONLY = EvaluationMode.COMPILE_TIME_ONLY
_COMPILE_TIME_OR_RUNTIME = EvaluationMode.COMPILE_TIME_OR_RUNTIME


@dataclass(frozen=True)
class BuiltinCallSemantics:
    """AST-free normalized builtin payload plus concrete semantic result contract."""

    operands: tuple[AnalyzedCallOperand, ...]
    options: tuple[tuple[str, object], ...]
    result: RuntimeCallResult | TupleCallResult | NamedOutputsCallResult | ProjectedCallResult | ContextReadCallResult




RuntimeAnalyzer = Callable[[ast.expr, str | None, str], NFType]


def _freeze(value: object) -> _DetachedLiteral:
    """Convert supported compile-time containers to immutable detached values."""
    if isinstance(value, ConstVector):
        return tuple(float(item) for item in value)
    if _is_const_vector(value):
        return tuple(float(item) for item in value)
    if isinstance(value, list):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, tuple):
        return tuple(_freeze(item) for item in value)
    if isinstance(value, dict):
        return tuple((str(key), _freeze(item)) for key, item in value.items())
    if isinstance(value, (bool, int, float, str)) or value is None:
        return value
    raise CompileError(f"Unsupported compile-time call value: {type(value).__name__}")


def _const(expr: ast.expr, consts: Mapping[str, object], context: str) -> _DetachedLiteral:
    """Evaluate and detach one compile-time-only call expression."""
    try:
        selection = resolve_argument_evaluation(expr, consts, _COMPILE_TIME_ONLY)
    except ConstEvalUnavailable as exc:
        raise CompileError(context) from exc
    if not isinstance(selection, CompileTimeSelection):
        raise TypeError("compile-time-only evaluation unexpectedly selected runtime")
    return _freeze(selection.value)


def _literal_string(expr: ast.expr | None, consts: Mapping[str, object], context: str) -> str:
    """Return a non-empty detached compile-time string with established diagnostics."""
    try:
        selection = resolve_argument_evaluation(expr, consts, _COMPILE_TIME_ONLY)
    except ConstEvalUnavailable as exc:
        raise CompileError(f"Expected a non-empty compile-time string for {context}") from exc
    if not isinstance(selection, CompileTimeSelection):
        raise TypeError("compile-time-only string evaluation unexpectedly selected runtime")
    value = selection.value
    if isinstance(value, str) and value:
        return value
    raise CompileError(f"Expected a non-empty compile-time string for {context}")


def _node_literal_string(expr: ast.expr | None, consts: Mapping[str, object], context: str) -> str:
    """Return a raw-node compile-time string using raw-node diagnostics."""
    try:
        selection = resolve_argument_evaluation(expr, consts, _COMPILE_TIME_ONLY)
    except ConstEvalUnavailable as exc:
        raise CompileError(f"node(...) {context} must be a non-empty compile-time string") from exc
    if not isinstance(selection, CompileTimeSelection):
        raise TypeError("compile-time-only node string evaluation unexpectedly selected runtime")
    value = selection.value
    if isinstance(value, str) and value:
        return value
    raise CompileError(f"node(...) {context} must be a non-empty compile-time string")


def _node_socket_selector(expr: ast.expr | None, consts: Mapping[str, object], context: str) -> _SocketSelector:
    """Normalize one contextual raw-node socket selector without Blender access."""
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "ID":
        if expr.keywords:
            raise CompileError(f"node(...) {context} ID() does not accept keyword arguments")
        if len(expr.args) != 1:
            raise CompileError(f"node(...) {context} ID() expects exactly one positional identifier argument")
        identifier = _node_literal_string(expr.args[0], consts, f"{context} ID() identifier")
        return ("identifier", identifier)

    try:
        selection = resolve_argument_evaluation(expr, consts, _COMPILE_TIME_ONLY)
    except ConstEvalUnavailable as exc:
        raise CompileError(
            f"node(...) {context} must be a non-empty compile-time string, "
            "non-negative integer, or ID(non-empty compile-time string)"
        ) from exc
    if not isinstance(selection, CompileTimeSelection):
        raise TypeError("compile-time-only node selector evaluation unexpectedly selected runtime")
    value = selection.value
    if isinstance(value, str) and value:
        return value
    if type(value) is int and value >= 0:
        return value
    raise CompileError(
        f"node(...) {context} must be a non-empty compile-time string, "
        "non-negative integer, or ID(non-empty compile-time string)"
    )


def _raw_selector_label(selector: _SocketSelector) -> str:
    """Return a stable diagnostic/runtime-operand label for one normalized selector."""
    if isinstance(selector, str):
        return selector
    if type(selector) is int:
        return f"position {selector}"
    if (
        isinstance(selector, tuple)
        and len(selector) == 2
        and selector[0] == "identifier"
        and isinstance(selector[1], str)
    ):
        return f"ID({selector[1]!r})"
    return repr(selector)


def _kw_dict(expr: ast.Call) -> dict[str, ast.expr]:
    """Build the shared keyword map and preserve duplicate/**kwargs diagnostics."""
    out = {}
    for kw in expr.keywords:
        if kw.arg is None:
            raise CompileError("**kwargs are not supported")
        if kw.arg in out:
            raise CompileError(f"Duplicate keyword argument: {kw.arg}")
        out[kw.arg] = kw.value
    return out


def _check_extra(kws: Mapping[str, ast.expr], allowed: Collection[str]) -> None:
    """Apply the shared unsupported-keyword diagnostic."""
    extra = set(kws) - set(allowed)
    if extra:
        raise CompileError("Unsupported keyword argument(s): " + ", ".join(sorted(extra)))


def _require_type(typ: NFType, expected: Collection[NFType], message: str) -> None:
    """Require one canonical runtime type or raise the supplied public diagnostic."""
    if typ not in expected:
        raise CompileError(message)


def _ordered_vector_args(expr: ast.Call) -> list[ast.expr]:
    """Return vector component expressions after shared keyword binding."""
    names = ["x", "y", "z"]
    if len(expr.args) > 3:
        raise CompileError("vector(x, y, z) expects 3 arguments")
    out = list(expr.args)
    used = set(names[:len(expr.args)])
    by_name = {}
    for kw in expr.keywords:
        if kw.arg is None:
            raise CompileError("vector() does not support **kwargs")
        if kw.arg not in names:
            raise CompileError(f"vector() got unknown keyword argument {kw.arg!r}")
        if kw.arg in used or kw.arg in by_name:
            raise CompileError(f"vector() got multiple values for argument {kw.arg!r}")
        by_name[kw.arg] = kw.value
    for param in names[len(expr.args):]:
        if param not in by_name:
            raise CompileError(f"vector() missing argument: {param}")
        out.append(by_name[param])
    return out


def _ordered_vector_helper_args(name: str, expr: ast.Call) -> tuple[list[ast.expr], Sequence[str | None]]:
    """Return positionalized vector-helper arguments with current keyword rules."""
    specs = {
        "rotate2d": ["v", "angle"],
        "polar": ["radius", "angle"],
        "angle_between": ["a", "b"],
        "rotate_around_axis": ["v", "axis", "angle"],
    }
    if not expr.keywords:
        return list(expr.args), [None] * len(expr.args)
    if name not in specs:
        raise CompileError(f"{name}() does not support keyword arguments")
    names = specs[name]
    if len(expr.args) > len(names):
        raise CompileError(f"{name}() got too many positional arguments")
    out = list(expr.args)
    used = set(names[:len(expr.args)])
    by_name = {}
    for kw in expr.keywords:
        if kw.arg is None:
            raise CompileError(f"{name}() does not support **kwargs")
        if kw.arg not in names:
            raise CompileError(f"{name}() got unknown keyword argument {kw.arg!r}")
        if kw.arg in used or kw.arg in by_name:
            raise CompileError(f"{name}() got multiple values for argument {kw.arg!r}")
        by_name[kw.arg] = kw.value
    for param in names[len(expr.args):]:
        if param not in by_name:
            raise CompileError(f"{name}() missing argument: {param}")
        out.append(by_name[param])
    return out, names


def _normalize_polyline_points(value: object) -> tuple[tuple[float, ...], ...]:
    """Validate and freeze the existing compile-time polyline point contract."""
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        raise CompileError("polyline(points) expects a compile-time list with at least 2 vector points")
    out = []
    for point in value:
        if _is_const_vector(point):
            out.append(tuple(float(component) for component in point))
        elif isinstance(point, (tuple, list)) and len(point) == 3:
            out.append(tuple(_as_float_const(component, "point component") for component in point))
        else:
            raise CompileError("polyline(points) expects vector(x,y,z) points")
    return tuple(out)


def _raw_json_value(value: object, context: str = "value") -> _RawLiteral:
    """Normalize one raw-node metadata value to immutable JSON-compatible data."""
    if _is_const_vector(value):
        return tuple(float(v) for v in value)
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return tuple(_raw_json_value(v, context) for v in value)
    raise CompileError(f"{context}: value is not supported by raw-node metadata")


def _raw_input_literal(value: object, context: str, socket_name: str) -> bool | int | float | str | tuple[float, ...]:
    """Normalize one compile-time raw-node input default using current rules."""
    if _is_const_vector(value):
        return tuple(float(v) for v in value)
    if isinstance(value, tuple):
        if len(value) in {3, 4} and all(type(v) in {int, float} for v in value):
            return tuple(float(v) for v in value)
        raise CompileError(f"{context}: input {socket_name!r} tuple defaults must be numeric 3-/4-tuples")
    if isinstance(value, list):
        raise CompileError(f"{context}: input {socket_name!r} list syntax is reserved for multi-input fanout")
    if isinstance(value, (bool, int, float, str)):
        if isinstance(value, str) and not value:
            raise CompileError(f"{context}: input {socket_name!r} string defaults must be non-empty")
        return value
    raise CompileError(f"{context}: unsupported literal default for input {socket_name!r}")


def _raw_node_keywords(expr):
    """Validate the raw-node call shape and preserve keyword error precedence."""
    if len(expr.args) != 1:
        raise CompileError("node(...) expects exactly one positional bl_idname argument")
    if any(kw.arg is None for kw in expr.keywords):
        raise CompileError("node(...) does not support **kwargs")
    kws = {}
    for kw in expr.keywords:
        if kw.arg in kws:
            raise CompileError(f"Duplicate keyword argument: {kw.arg}")
        kws[kw.arg] = kw.value
    allowed = {"props", "inputs", "output", "typ", "outputs"}
    extra = set(kws) - allowed
    if extra:
        raise CompileError("node(...) got unsupported keyword argument(s): " + ", ".join(sorted(extra)))

    return kws


def _raw_named_outputs(raw: ast.expr, consts: Mapping[str, object]) -> tuple[tuple[str, _SocketSelector, NFType], ...]:
    """Normalize ordered output aliases, selectors and canonical type tokens."""
    if not isinstance(raw, ast.Dict):
        raise CompileError("node(...) outputs= must be written as a literal dict")
    if not raw.keys:
        raise CompileError("node(...) outputs= cannot be empty")
    items = []
    seen_aliases = set()
    seen_selectors = set()
    for key_expr, value_expr in zip(raw.keys, raw.values):
        alias = _node_literal_string(key_expr, consts, "outputs key")
        if alias in seen_aliases:
            raise CompileError(f"node(...) outputs= has duplicate alias {alias!r}")
        seen_aliases.add(alias)
        if isinstance(value_expr, ast.Name) and value_expr.id in TYPE_TOKEN_NAMES:
            selector = alias
            out_typ = TYPE_TOKEN_NAMES[value_expr.id]
        elif isinstance(value_expr, ast.Tuple) and len(value_expr.elts) == 2:
            selector = _node_socket_selector(value_expr.elts[0], consts, f"outputs[{alias!r}] selector")
            token = value_expr.elts[1]
            if not isinstance(token, ast.Name) or token.id not in TYPE_TOKEN_NAMES:
                raise CompileError(
                    f"node(...) outputs[{alias!r}] type must be one of: {', '.join(sorted(TYPE_TOKEN_NAMES))}"
                )
            out_typ = TYPE_TOKEN_NAMES[token.id]
        else:
            raise CompileError(
                f"node(...) outputs[{alias!r}] must be a type token or (selector, TypeToken)"
            )
        if selector in seen_selectors:
            raise CompileError(f"node(...) outputs= has duplicate selector {_raw_selector_label(selector)!r}")
        seen_selectors.add(selector)
        items.append((alias, selector, out_typ))
    return tuple(items)


def _raw_output_contract(kws, consts):
    """Validate single versus named output syntax before other raw-node fields."""
    output = _node_socket_selector(kws["output"], consts, "output=") if "output" in kws else None
    typ = None
    if "typ" in kws:
        token = kws["typ"]
        if not isinstance(token, ast.Name) or token.id not in TYPE_TOKEN_NAMES:
            raise CompileError(f"node(...) typ= must be one of: {', '.join(sorted(TYPE_TOKEN_NAMES))}")
        typ = TYPE_TOKEN_NAMES[token.id]

    outputs = None
    if "outputs" in kws:
        outputs = _raw_named_outputs(kws["outputs"], consts)

    has_single = output is not None or typ is not None
    has_named = outputs is not None
    if has_single and has_named:
        raise CompileError("node(...) accepts either output=/typ= or outputs=, not both")
    if has_single and (output is None or typ is None):
        raise CompileError("node(...) single-output mode requires both output= and typ=")
    if not has_single and not has_named:
        raise CompileError("node(...) requires output=/typ= or outputs=")

    return output, typ, outputs, has_single


def _raw_properties(kws, consts):
    """Detach literal properties in their declared order."""
    props = ()
    if "props" in kws:
        raw = kws["props"]
        if not isinstance(raw, ast.Dict):
            raise CompileError("node(...) props= must be written as a literal dict")
        prop_items = []
        seen = set()
        for key_expr, value_expr in zip(raw.keys, raw.values):
            key = _node_literal_string(key_expr, consts, "props= key")
            if key in seen:
                raise CompileError(f"node(...) props= has duplicate key {key!r}")
            seen.add(key)
            value = _const(value_expr, consts, "node(...) props= values must be compile-time literals")
            prop_items.append((key, _raw_json_value(value, f"node(...) props={key!r}")))
        props = tuple(prop_items)

    return props


def _raw_input_source(
    value_expr: ast.expr, parameter_name: str, consts: Mapping[str, object], add_runtime: RuntimeAnalyzer,
    runtime_binding_names: Collection[str], operands: list[AnalyzedCallOperand],
) -> tuple[str, _RawLiteral]:
    """Select one literal or runtime raw input while honoring runtime-name shadowing."""
    # Runtime names shadow compile-time snapshots at ordinary expression
    # sites. Raw input evaluation must honor the same binding precedence;
    # otherwise named Vector producers become orphaned while their
    # consumers silently receive copied static defaults.
    runtime_expression = any(
        isinstance(child, ast.Name) and child.id in runtime_binding_names
        for child in ast.walk(value_expr)
    )
    if not runtime_expression:
        try:
            literal = _const_eval(value_expr, consts)
        except ConstEvalUnavailable:
            pass
        else:
            return ("literal", _raw_input_literal(literal, "node()", parameter_name))
    typ_i = add_runtime(value_expr, parameter_name, f"node() input {parameter_name!r}")
    ref = len(operands)
    operands.append(AnalyzedCallOperand(parameter_name, typ_i))
    return ("runtime", ref)


def _raw_inputs(
    kws: Mapping[str, ast.expr], consts: Mapping[str, object], add_runtime: RuntimeAnalyzer,
    runtime_binding_names: Collection[str],
) -> tuple[tuple[AnalyzedCallOperand, ...], tuple[tuple[_SocketSelector, tuple[str, _RawLiteral]], ...]]:
    """Normalize input selectors and acquire each runtime or multi-input leaf once."""
    operands = []
    input_specs = []
    if "inputs" in kws:
        raw = kws["inputs"]
        if not isinstance(raw, ast.Dict):
            raise CompileError("node(...) inputs= must be written as a literal dict")
        seen = set()
        for key_expr, value_expr in zip(raw.keys, raw.values):
            selector = _node_socket_selector(key_expr, consts, "inputs key")
            if selector in seen:
                raise CompileError(f"node(...) inputs= has duplicate selector {_raw_selector_label(selector)!r}")
            seen.add(selector)
            parameter_name = _raw_selector_label(selector)
            if isinstance(value_expr, ast.List):
                if not value_expr.elts:
                    raise CompileError(f"node(...) input {parameter_name!r} list cannot be empty")
                refs = []
                for item in value_expr.elts:
                    typ_i = add_runtime(item, parameter_name, f"node() multi-input {parameter_name!r}")
                    refs.append(len(operands))
                    operands.append(AnalyzedCallOperand(parameter_name, typ_i))
                input_specs.append((selector, ("multi", tuple(refs))))
                continue
            input_specs.append((selector, _raw_input_source(
                value_expr, parameter_name, consts, add_runtime, runtime_binding_names, operands,
            )))
    return tuple(operands), tuple(input_specs)


def _analyze_raw_node(
    expr: ast.Call, consts: Mapping[str, object], add_runtime: RuntimeAnalyzer,
    runtime_binding_names: Collection[str] = frozenset(),
) -> BuiltinCallSemantics:
    """Normalize raw-node contracts, properties and ordered input operands."""
    kws = _raw_node_keywords(expr)
    output, typ, outputs, has_single = _raw_output_contract(kws, consts)
    bl_idname = _node_literal_string(expr.args[0], consts, "bl_idname")
    props = _raw_properties(kws, consts)
    operands, input_specs = _raw_inputs(kws, consts, add_runtime, runtime_binding_names)
    options = (
        ("bl_idname", bl_idname),
        ("props", props),
        ("inputs", input_specs),
        ("raw_output_mode", "SINGLE_OUTPUT" if has_single else "NAMED_OUTPUTS"),
        ("output", output),
        ("typ", typ),
        ("outputs", outputs),
    )
    result = RuntimeCallResult(typ) if has_single else NamedOutputsCallResult(
        tuple((alias, out_typ) for alias, _selector, out_typ in outputs)
    )
    return BuiltinCallSemantics(operands, options, result)


class _BuiltinCallAnalyzer:
    """Normalize one builtin using call-local runtime acquisition and ordered operands."""

    def __init__(
        self, name: str, expr: ast.Call, consts: Mapping[str, object], add_runtime: RuntimeAnalyzer,
        runtime_binding_names: Collection[str],
    ) -> None:
        """Own one builtin call and its source-ordered runtime operand records."""
        self.name = name
        self.expr = expr
        self.compile_time_values = consts
        self.add_runtime = add_runtime
        self.runtime_binding_names = runtime_binding_names
        self.operands: list[AnalyzedCallOperand] = []

    def runtime(self, node: ast.expr, parameter_name: str | None, context: str) -> NFType:
        """Acquire one explicit runtime operand and record its canonical type."""
        typ = self.add_runtime(node, parameter_name, context)
        self.operands.append(AnalyzedCallOperand(parameter_name, typ))
        return typ

    def _sample_index(self) -> BuiltinCallSemantics:
        """Normalize sample index arguments and preserve its result contract."""
        return _analyze_sample_index_operation(self.expr, self.compile_time_values, self.add_runtime)

    def _geometry_builder(self) -> Never:
        """Normalize geometry builder arguments and preserve its result contract."""
        if self.expr.args or self.expr.keywords:
            raise CompileError("geometry_builder() accepts no arguments")
        raise CompileError("geometry_builder() must be assigned to a simple name")

    def _field(self) -> BuiltinCallSemantics:
        """Normalize field arguments and preserve its result contract."""
        if self.expr.keywords:
            raise CompileError(f"{self.name}() does not support keyword arguments")
        if self.expr.args:
            raise CompileError(f"{self.name}() expects no arguments")
        typ = TYPE_VECTOR if self.name in {"position", "normal"} else TYPE_INT
        return BuiltinCallSemantics((), (), RuntimeCallResult(typ))

    def _vector(self) -> BuiltinCallSemantics:
        """Normalize vector arguments and preserve its result contract."""
        components = []
        runtime_component_types = []
        for index, child in enumerate(_ordered_vector_args(self.expr)):
            try:
                raw_value = _const_eval(child, self.compile_time_values)
            except ConstEvalUnavailable:
                typ = self.runtime(child, ("x", "y", "z")[index], "vector() component")
                runtime_component_types.append(typ)
                components.append(("runtime", len(self.operands) - 1))
            else:
                try:
                    value = _as_float_const(raw_value, "vector component")
                except CompileError:
                    typ = self.runtime(child, ("x", "y", "z")[index], "vector() component")
                    runtime_component_types.append(typ)
                    components.append(("runtime", len(self.operands) - 1))
                else:
                    components.append(("const", float(value)))
        for typ in runtime_component_types:
            _require_type(typ, NUMERIC_NF_TYPES, "vector(x, y, z) expects numeric arguments")
        return BuiltinCallSemantics(tuple(self.operands), (("components", tuple(components)),), RuntimeCallResult(TYPE_VECTOR))

    def _vector_math(self) -> BuiltinCallSemantics:
        """Normalize vector math arguments and preserve its result contract."""
        args, parameter_names = _ordered_vector_helper_args(self.name, self.expr)
        if self.name in _VECTOR_MATH_FLOAT_OUTPUT:
            expected = 2 if self.name in {"distance", "dot"} else 1
            result_type = TYPE_FLOAT
        elif self.name in _VECTOR_MATH_VECTOR_OUTPUT_1:
            expected = 1
            result_type = TYPE_VECTOR
        else:
            expected = 2
            result_type = TYPE_VECTOR
        argument_types = []
        for index, child in enumerate(args):
            param = parameter_names[index] if index < len(parameter_names) else None
            argument_types.append(self.runtime(child, param, f"{self.name}() arguments"))
        if len(args) != expected:
            suffix = "argument" if expected == 1 and self.name not in _VECTOR_MATH_FLOAT_OUTPUT else "argument(s)"
            raise CompileError(f"{self.name}() expects {expected} {suffix}")
        for typ in argument_types:
            if typ not in NUMERIC_NF_TYPES and typ != TYPE_VECTOR:
                raise CompileError(f"Vector Math {_vector_operation(self.name)} got unsupported type {typ}")
        return BuiltinCallSemantics(
            tuple(self.operands),
            (("vector_operation", _vector_operation(self.name)),),
            RuntimeCallResult(result_type),
        )

    def _grid(self) -> BuiltinCallSemantics:
        """Normalize grid arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("grid() does not support keyword arguments")
        if len(self.expr.args) != 2:
            raise CompileError("grid(width, height) expects two Int arguments")
        slots = []
        for child, label in zip(self.expr.args, ("width", "height")):
            diagnostic = f"grid() {label} expects Float/Int"
            try:
                value = _const_eval(child, self.compile_time_values)
            except ConstEvalUnavailable:
                typ = self.runtime(child, label, f"grid() {label}")
                _require_type(typ, NUMERIC_NF_TYPES, diagnostic)
                slots.append(("runtime", len(self.operands) - 1))
            else:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise CompileError(diagnostic)
                slots.append(("const", value))
        return BuiltinCallSemantics(
            tuple(self.operands),
            (("slots", tuple(slots)),),
            ProjectedCallResult(
                (TYPE_GEOMETRY, TYPE_VECTOR),
                0,
                ((GroupContextSlot.GRID_UV, 1),),
            ),
        )

    def _grid_uv(self) -> BuiltinCallSemantics:
        """Normalize grid uv arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("grid_uv() does not support keyword arguments")
        if self.expr.args:
            raise CompileError("grid_uv() expects no arguments")
        return BuiltinCallSemantics((), (), ContextReadCallResult(GroupContextSlot.GRID_UV, TYPE_VECTOR))

    def _empty_geometry(self) -> BuiltinCallSemantics:
        """Normalize empty geometry arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("empty_geometry() does not support keyword arguments")
        if self.expr.args:
            raise CompileError("empty_geometry() expects no arguments")
        return BuiltinCallSemantics((), (), RuntimeCallResult(TYPE_GEOMETRY))

    def _point_line(self) -> BuiltinCallSemantics:
        """Normalize point line arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError(f"{self.name}() does not support keyword arguments")
        expected = 1 if self.name == "point" else 2
        if len(self.expr.args) != expected:
            raise CompileError("point(position) expects one Vector argument" if self.name == "point" else "line(start, end) expects two Vector arguments")
        slots = []
        runtime_slot_types = []
        labels = ("position",) if self.name == "point" else ("start", "end")
        for child, label in zip(self.expr.args, labels):
            try:
                value = _freeze(_const_eval(child, self.compile_time_values))
            except ConstEvalUnavailable:
                typ = self.runtime(child, label, f"{self.name}() {label}")
                runtime_slot_types.append((label, typ))
                slots.append(("runtime", len(self.operands) - 1))
            else:
                slots.append(("const", value))
        for label, typ in runtime_slot_types:
            _require_type(typ, {TYPE_VECTOR}, f"{self.name}() {label} expects Vector")
        return BuiltinCallSemantics(tuple(self.operands), (("slots", tuple(slots)),), RuntimeCallResult(TYPE_GEOMETRY))

    def _points(self) -> BuiltinCallSemantics:
        """Normalize points arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("points() does not support keyword arguments")
        if len(self.expr.args) != 1:
            raise CompileError("points(count) expects one Int argument")
        try:
            value = _freeze(_const_eval(self.expr.args[0], self.compile_time_values))
        except ConstEvalUnavailable:
            typ = self.runtime(self.expr.args[0], "count", "points() count")
            _require_type(typ, NUMERIC_NF_TYPES, "points(count) expects an Int count")
            slot = ("runtime", 0)
        else:
            slot = ("const", value)
        return BuiltinCallSemantics(tuple(self.operands), (("count", slot),), RuntimeCallResult(TYPE_GEOMETRY))

    def _set_position(self) -> BuiltinCallSemantics:
        """Normalize set position arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        _check_extra(kws, {"selection"})
        if len(self.expr.args) != 2:
            raise CompileError("set_position(geo, position, selection=...) expects Geometry and Vector")
        return _analyze_set_position_operation(
            self.expr.args[0],
            self.expr.args[1],
            list(self.expr.keywords),
            self.add_runtime,
            geometry_error=CompileError("set_position(geo, position) first argument must be Geometry"),
            position_error="set_position(geo, position) second argument must be Vector",
            selection_error="set_position(..., selection=...) expects Bool selection",
        )

    def _store_named_attribute(self) -> BuiltinCallSemantics:
        """Normalize store named attribute arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        _check_extra(kws, {"selection", "domain", "type"})
        if len(self.expr.args) != 3:
            raise CompileError('store_named_attribute(geometry, name, value, selection=..., domain="POINT", type=...) expects 3 positional arguments')
        return _analyze_store_operation(
            self.expr.args[0],
            self.expr.args[1],
            self.expr.args[2],
            list(self.expr.keywords),
            self.compile_time_values,
            self.add_runtime,
            call_name="store_named_attribute",
            name_context="store_named_attribute() name",
            value_context="store_named_attribute() value",
            geometry_type_error=CompileError("store_named_attribute() first argument must be Geometry"),
        )

    def _capture_attribute(self) -> BuiltinCallSemantics:
        """Normalize capture attribute arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        _check_extra(kws, {"selection", "domain", "type"})
        if len(self.expr.args) != 2:
            raise CompileError('capture_attribute(geometry, value, selection=..., domain="POINT", type=...) expects 2 positional arguments')
        geo_typ = self.runtime(self.expr.args[0], "geometry", "capture_attribute() geometry")
        options = []
        value_typ = self.runtime(self.expr.args[1], "value", "capture_attribute() value")
        if "selection" in kws:
            selection_typ = self.runtime(kws["selection"], "selection", "selection= expression")
            if selection_typ != TYPE_BOOL:
                raise CompileError("selection= must be a Bool expression")
        domain = "POINT"
        if "domain" in kws:
            domain = normalize_attribute_domain(
                _literal_string(kws["domain"], self.compile_time_values, "domain="),
                "capture_attribute()",
            )
        data_type = None
        if "type" in kws:
            data_type = _literal_string(kws["type"], self.compile_time_values, "type=")
        options.extend((("domain", domain), ("data_type", data_type)))
        if geo_typ != TYPE_GEOMETRY:
            raise CompileError("capture_attribute() expects Geometry")
        result_typ = _capture_result_type(value_typ, data_type)
        return BuiltinCallSemantics(tuple(self.operands), tuple(options), TupleCallResult((TYPE_GEOMETRY, result_typ)))

    def _set_material(self) -> BuiltinCallSemantics:
        """Normalize set material arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("set_material() does not support keyword arguments")
        if len(self.expr.args) != 2:
            raise CompileError('set_material(geometry, material) expects Geometry and Material or a compile-time material name')
        geo_typ = self.runtime(self.expr.args[0], "geometry", "set_material() geometry")
        try:
            material = _const_eval(self.expr.args[1], self.compile_time_values)
        except ConstEvalUnavailable:
            material_typ = self.runtime(self.expr.args[1], "material", "set_material() material")
            if material_typ != TYPE_MATERIAL:
                raise CompileError("set_material() second argument must be Material or a compile-time material name")
            mode = ("runtime", len(self.operands) - 1)
        else:
            if isinstance(material, str) and material:
                mode = ("const", material)
            else:
                material_typ = self.runtime(self.expr.args[1], "material", "set_material() material")
                if material_typ != TYPE_MATERIAL:
                    raise CompileError("set_material() second argument must be Material or a compile-time material name")
                mode = ("runtime", len(self.operands) - 1)
        if geo_typ != TYPE_GEOMETRY:
            raise CompileError("set_material() first argument must be Geometry")
        return BuiltinCallSemantics(tuple(self.operands), (("material", mode),), RuntimeCallResult(TYPE_GEOMETRY))

    def _cube(self) -> BuiltinCallSemantics:
        """Normalize cube arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        _check_extra(kws, {"size"})
        if len(self.expr.args) > 1:
            raise CompileError("cube(size) expects 0 or 1 positional argument")
        if self.expr.args and "size" in kws:
            # The current _kw_dict + selection logic effectively prefers positional size;
            # preserve that behavior rather than introducing generic duplicate binding.
            size_expr = self.expr.args[0]
        elif self.expr.args:
            size_expr = self.expr.args[0]
        elif "size" in kws:
            size_expr = kws["size"]
        else:
            return BuiltinCallSemantics((), (("size", ("const", 1.0)),), RuntimeCallResult(TYPE_GEOMETRY))
        try:
            value = _freeze(_const_eval(size_expr, self.compile_time_values))
            slot = ("const", value)
        except ConstEvalUnavailable:
            typ = self.runtime(size_expr, "size", "cube() size")
            if typ not in NUMERIC_NF_TYPES and typ != TYPE_VECTOR:
                raise CompileError("cube(size) expects Float/Int or Vector size")
            slot = ("runtime", len(self.operands) - 1)
        return BuiltinCallSemantics(tuple(self.operands), (("size", slot),), RuntimeCallResult(TYPE_GEOMETRY))

    def _join(self) -> BuiltinCallSemantics:
        """Normalize join arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("join() does not support keyword arguments")
        if len(self.expr.args) < 1:
            raise CompileError("join([geo_a, geo_b, ...]) or join(geo_a, geo_b, ...) expects Geometry")
        source_args = list(self.expr.args[0].elts) if len(self.expr.args) == 1 and isinstance(self.expr.args[0], (ast.List, ast.Tuple)) else list(self.expr.args)
        geometry_types = [self.runtime(child, "geometry", "join() argument") for child in source_args]
        for typ in geometry_types:
            if typ != TYPE_GEOMETRY:
                raise CompileError("join() expects Geometry arguments")
        return BuiltinCallSemantics(tuple(self.operands), (), RuntimeCallResult(TYPE_GEOMETRY))

    def _transform_options(
        self, kws: Mapping[str, ast.expr],
    ) -> tuple[list[tuple[str, tuple[str, _DetachedLiteral] | None]], list[tuple[str, NFType]]]:
        """Select static or runtime transform slots in their established order."""
        entries = []
        runtime_option_types = []
        source_options = {
            "translation": kws.get("translation", self.expr.args[1] if len(self.expr.args) > 1 else None),
            "scale": kws.get("scale", self.expr.args[2] if len(self.expr.args) > 2 else None),
            "rotation": kws.get("rotation", None),
        }
        for key, child in source_options.items():
            if child is None:
                entries.append((key, None))
                continue
            selection = resolve_argument_evaluation(child, self.compile_time_values, _COMPILE_TIME_OR_RUNTIME)
            if isinstance(selection, CompileTimeSelection):
                value = selection.value
                if key == "translation" and not _is_const_vector_like(value):
                    raise CompileError("translation= must be Vector")
                if key == "rotation" and not _is_const_vector_like(value):
                    raise CompileError("rotation= must be Vector in radians")
                if key == "scale" and not (_is_const_number(value) or _is_const_vector_like(value)):
                    raise CompileError("scale= must be Float/Int or Vector")
                entries.append((key, ("const", _freeze(value))))
                continue
            if not isinstance(selection, RuntimeRequired):
                raise TypeError("mixed transform evaluation returned an unknown selection")
            typ = self.runtime(child, key, f"transform() {key}")
            runtime_option_types.append((key, typ))
            entries.append((key, ("runtime", len(self.operands) - 1)))
        return entries, runtime_option_types

    def _transform(self) -> BuiltinCallSemantics:
        """Normalize transform arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        _check_extra(kws, {"translation", "scale", "rotation"})
        if not self.expr.args or len(self.expr.args) > 3:
            raise CompileError("transform(geo, translation=..., scale=..., rotation=...) expects Geometry")
        geo_typ = self.runtime(self.expr.args[0], "geometry", "transform() geometry")
        if geo_typ != TYPE_GEOMETRY:
            raise CompileError("transform() first argument must be Geometry")
        entries, runtime_option_types = self._transform_options(kws)
        runtime_option_type_map = dict(runtime_option_types)
        translation_typ = runtime_option_type_map.get("translation")
        if translation_typ is not None and translation_typ != TYPE_VECTOR:
            raise CompileError("translation= must be Vector")
        rotation_typ = runtime_option_type_map.get("rotation")
        if rotation_typ is not None and rotation_typ != TYPE_VECTOR:
            raise CompileError("rotation= must be Vector in radians")
        scale_typ = runtime_option_type_map.get("scale")
        if scale_typ is not None and scale_typ not in NUMERIC_NF_TYPES and scale_typ != TYPE_VECTOR:
            raise CompileError("scale= must be Float/Int or Vector")
        return BuiltinCallSemantics(tuple(self.operands), tuple(entries), RuntimeCallResult(TYPE_GEOMETRY))

    def _polyline(self) -> BuiltinCallSemantics:
        """Normalize polyline arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("polyline() does not support keyword arguments")
        if len(self.expr.args) != 1:
            raise CompileError("polyline(points) expects one compile-time list of vector points")
        raw = _const(self.expr.args[0], self.compile_time_values, "polyline(points) expects one compile-time list of vector points")
        points = _normalize_polyline_points(raw)
        return BuiltinCallSemantics((), (("points", points),), RuntimeCallResult(TYPE_GEOMETRY))

    def _instancing_slots(
        self, kws: Mapping[str, ast.expr], options: list[tuple[str, object]],
    ) -> list[tuple[str, NFType]]:
        """Append scale and rotation slots while preserving explicit omission."""
        runtime_option_types = []
        for key in ("scale", "rotation"):
            if key not in kws:
                options.append((key, None))
                continue
            child = kws[key]
            selection = resolve_argument_evaluation(child, self.compile_time_values, _COMPILE_TIME_OR_RUNTIME)
            if isinstance(selection, CompileTimeSelection):
                value = selection.value
                if key == "scale" and not (_is_const_number(value) or _is_const_vector_like(value)):
                    raise CompileError("instance_on_points scale= expects Float/Int or Vector")
                if key == "rotation" and not _is_const_vector_like(value):
                    raise CompileError("instance_on_points rotation= expects Vector in radians")
                options.append((key, ("const", _freeze(value))))
                continue
            if not isinstance(selection, RuntimeRequired):
                raise TypeError("mixed instance_on_points evaluation returned an unknown selection")
            typ = self.runtime(child, key, "instancing builtin argument")
            runtime_option_types.append((key, typ))
            options.append((key, ("runtime", len(self.operands) - 1)))
        return runtime_option_types

    def _instance_on_points(self) -> BuiltinCallSemantics:
        """Normalize instance on points arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        _check_extra(kws, {"selection", "scale", "rotation", "realize"})
        if len(self.expr.args) != 2:
            raise CompileError("instance_on_points(instance, points, ...) expects two Geometry arguments")
        first = self.runtime(self.expr.args[0], "instance", "instance_on_points() instance")
        second = self.runtime(self.expr.args[1], "points", "instance_on_points() points")
        if first != TYPE_GEOMETRY or second != TYPE_GEOMETRY:
            raise CompileError("instance_on_points(instance, points, ...) expects two Geometry arguments")
        options = []
        if "selection" in kws:
            typ = self.runtime(kws["selection"], "selection", "selection= expression")
            if typ != TYPE_BOOL:
                raise CompileError("selection= must be a Bool expression")
        runtime_option_types = self._instancing_slots(kws, options)
        realize = True
        if "realize" in kws:
            realize = _const(
                kws["realize"],
                self.compile_time_values,
                "instance_on_points realize= must be a compile-time bool",
            )
            if type(realize) is not bool:
                raise CompileError("instance_on_points realize= must be a compile-time bool")
        for key, typ in runtime_option_types:
            if key == "rotation" and typ != TYPE_VECTOR:
                raise CompileError("rotation= must be Vector in radians")
            if key == "scale" and typ not in NUMERIC_NF_TYPES and typ != TYPE_VECTOR:
                raise CompileError("scale= must be Float/Int or Vector")
        options.append(("realize", realize))
        return BuiltinCallSemantics(tuple(self.operands), tuple(options), RuntimeCallResult(TYPE_GEOMETRY))

    def _realize_instances(self) -> BuiltinCallSemantics:
        """Normalize realize instances arguments and preserve its result contract."""
        kws = _kw_dict(self.expr)
        if kws:
            raise CompileError("realize_instances() does not support keyword arguments")
        if len(self.expr.args) != 1:
            raise CompileError("realize_instances(geo) expects one Geometry")
        typ = self.runtime(self.expr.args[0], "geometry", "realize_instances() geometry")
        if typ != TYPE_GEOMETRY:
            raise CompileError("realize_instances() expects Geometry")
        return BuiltinCallSemantics(tuple(self.operands), (), RuntimeCallResult(TYPE_GEOMETRY))

    def _node(self) -> BuiltinCallSemantics:
        """Normalize node arguments and preserve its result contract."""
        return _analyze_raw_node(self.expr, self.compile_time_values, self.add_runtime, self.runtime_binding_names)

    def run(self) -> BuiltinCallSemantics:
        """Dispatch the selected inventory member to its semantic operation."""
        if self.name == 'sample_index':
            return self._sample_index()
        if self.name == 'geometry_builder':
            return self._geometry_builder()
        if self.name in {'position', 'normal', 'index', 'id'}:
            return self._field()
        if self.name == 'vector':
            return self._vector()
        if self.name in _VECTOR_MATH_FLOAT_OUTPUT or self.name in _VECTOR_MATH_VECTOR_OUTPUT_1 or self.name in _VECTOR_MATH_VECTOR_OUTPUT_2:
            return self._vector_math()
        if self.name == 'grid':
            return self._grid()
        if self.name == 'grid_uv':
            return self._grid_uv()
        if self.name == 'empty_geometry':
            return self._empty_geometry()
        if self.name in {'point', 'line'}:
            return self._point_line()
        if self.name == 'points':
            return self._points()
        if self.name == 'set_position':
            return self._set_position()
        if self.name == 'store_named_attribute':
            return self._store_named_attribute()
        if self.name == 'capture_attribute':
            return self._capture_attribute()
        if self.name == 'set_material':
            return self._set_material()
        if self.name == 'cube':
            return self._cube()
        if self.name == 'join':
            return self._join()
        if self.name == 'transform':
            return self._transform()
        if self.name == 'polyline':
            return self._polyline()
        if self.name == 'instance_on_points':
            return self._instance_on_points()
        if self.name == 'realize_instances':
            return self._realize_instances()
        if self.name == 'node':
            return self._node()
        raise InternalCompilerError(f"Internal error: missing semantic builtin analyzer for {self.name}")


def analyze_builtin_call(name: str, expr: ast.Call, consts, add_runtime: RuntimeAnalyzer, *, runtime_binding_names=frozenset()) -> BuiltinCallSemantics:
    """Normalize one IR-capable builtin call using detached compile-time state."""
    if name not in IR_CAPABLE_BUILTIN_NAMES:
        raise KeyError(name)
    return _BuiltinCallAnalyzer(name, expr, consts, add_runtime, runtime_binding_names).run()



def _sample_index_options(kws: Mapping[str, ast.expr], consts: Mapping[str, object]) -> tuple[str, bool]:
    """Validate static domain and clamp before acquiring runtime operands."""
    domain = "POINT"
    if "domain" in kws:
        raw_domain = _const(
            kws["domain"],
            consts,
            "sample_index() domain= must be a compile-time string",
        )
        if type(raw_domain) is not str:
            raise CompileError("sample_index() domain= must be a compile-time string")
        if raw_domain == "":
            raise CompileError("sample_index() domain= must be a non-empty compile-time string")
        domain = normalize_attribute_domain(raw_domain, "sample_index()")

    clamp = False
    if "clamp" in kws:
        clamp = _const(
            kws["clamp"],
            consts,
            "sample_index() clamp= must be a compile-time Bool",
        )
        if type(clamp) is not bool:
            raise CompileError("sample_index() clamp= must be a compile-time Bool")

    return domain, clamp


def _sample_index_selection(expr: ast.Call, consts: Mapping[str, object]) -> tuple[tuple[str, int] | None, bool]:
    """Select the static index or defer exactly one runtime Int operand."""
    index_selection = resolve_argument_evaluation(
        expr.args[2],
        consts,
        _COMPILE_TIME_OR_RUNTIME,
    )
    if isinstance(index_selection, CompileTimeSelection):
        if type(index_selection.value) is not int:
            raise CompileError("sample_index() index must be Int")
        index_slot = ("const", normalize_int_constant(index_selection.value))
        runtime_index = False
    elif isinstance(index_selection, RuntimeRequired):
        index_slot = None
        runtime_index = True
    else:
        raise TypeError("mixed sample_index evaluation returned an unknown selection")

    return index_slot, runtime_index


def _sample_index_result(
    expr: ast.Call, add_runtime: RuntimeAnalyzer, index_slot: tuple[str, int] | None, runtime_index: bool,
    domain: str, clamp: bool,
) -> BuiltinCallSemantics:
    """Acquire typed inputs in order and construct the sampling result."""
    operands: list[AnalyzedCallOperand] = []

    def runtime(child: ast.expr, parameter_name: str | None, context: str) -> NFType:
        typ = add_runtime(child, parameter_name, context)
        operands.append(AnalyzedCallOperand(parameter_name, typ))
        return typ

    geometry_typ = runtime(expr.args[0], "geometry", "sample_index() geometry")
    _require_type(
        geometry_typ,
        {TYPE_GEOMETRY},
        "sample_index() first argument must be Geometry",
    )

    value_typ = runtime(expr.args[1], "value", "sample_index() value")
    _require_type(
        value_typ,
        ATTRIBUTE_DATA_TYPES,
        "sample_index() value supports Float, Int, Bool and Vector (also Color)",
    )

    if runtime_index:
        index_typ = runtime(expr.args[2], "index", "sample_index() index")
        _require_type(index_typ, {TYPE_INT}, "sample_index() index must be Int")
        index_slot = ("runtime", len(operands) - 1)

    return BuiltinCallSemantics(
        tuple(operands),
        (
            ("index", index_slot),
            ("domain", domain),
            ("clamp", clamp),
        ),
        RuntimeCallResult(value_typ),
    )


def _analyze_sample_index_operation(
    expr: ast.Call,
    consts,
    add_runtime: RuntimeAnalyzer,
) -> BuiltinCallSemantics:
    """Normalize sample binding, static evaluation and runtime result phases."""
    kws = _kw_dict(expr)
    _check_extra(kws, {"domain", "clamp"})
    if len(expr.args) != 3:
        raise CompileError(
            'sample_index(geometry, value, index, domain="POINT", clamp=False) '
            'expects 3 positional arguments'
        )

    domain, clamp = _sample_index_options(kws, consts)
    index_slot, runtime_index = _sample_index_selection(expr, consts)
    return _sample_index_result(expr, add_runtime, index_slot, runtime_index, domain, clamp)

def _vector_operation(name: str) -> str:
    """Return the existing Blender Vector Math operation for one helper name."""
    if name in _VECTOR_MATH_FLOAT_OUTPUT:
        return _VECTOR_MATH_FLOAT_OUTPUT[name]
    if name in _VECTOR_MATH_VECTOR_OUTPUT_1:
        return _VECTOR_MATH_VECTOR_OUTPUT_1[name]
    return _VECTOR_MATH_VECTOR_OUTPUT_2[name]


def _capture_result_type(value_typ: NFType, data_type: str | None) -> NFType:
    """Return Capture Attribute's exact result type or preserve its diagnostic."""
    if data_type is None:
        result = value_typ if value_typ in CAPTURE_ITEM_TYPES else None
    else:
        result = {token: typ for typ, token in CAPTURE_ITEM_TYPES.items()}.get(data_type.upper())
    if result is None:
        raise CompileError("capture_attribute() supports Float, Int, Bool and Vector values (also Color and Rotation)")
    return result


def _store_name_mode(
    name_expr: ast.expr, consts: Mapping[str, object], runtime: RuntimeAnalyzer,
    operands: list[AnalyzedCallOperand], name_context: str,
) -> tuple[str, str | int]:
    """Resolve a literal attribute name or acquire its runtime String exactly once."""
    try:
        attr_name = _const_eval(name_expr, consts)
    except ConstEvalUnavailable:
        attr_typ = runtime(name_expr, "name", name_context)
        if attr_typ != TYPE_STRING:
            raise CompileError(f"{name_context} must be a compile-time string or runtime String, got {attr_typ}")
        return ("runtime", len(operands) - 1)
    else:
        if isinstance(attr_name, str) and attr_name:
            return ("const", attr_name)
        else:
            attr_typ = runtime(name_expr, "name", name_context)
            if attr_typ != TYPE_STRING:
                raise CompileError(f"{name_context} must be a compile-time string or runtime String, got {attr_typ}")
            return ("runtime", len(operands) - 1)


def _store_options(kws: Mapping[str, ast.expr], consts: Mapping[str, object]) -> tuple[tuple[str, str | None], ...]:
    """Normalize store domain and optional data type after runtime operand checks."""
    domain = "POINT"
    if "domain" in kws:
        domain = normalize_attribute_domain(
            _literal_string(kws["domain"], consts, "domain="),
            "store()",
        )
    data_type = None
    if "type" in kws:
        data_type = _literal_string(kws["type"], consts, "type=")
    return (("domain", domain), ("data_type", data_type))


def _analyze_store_operation(
    geometry_expr: ast.expr,
    name_expr: ast.expr,
    value_expr: ast.expr,
    keywords: list[ast.keyword],
    consts,
    add_runtime: RuntimeAnalyzer,
    *,
    call_name: str,
    name_context: str,
    value_context: str,
    geometry_type_error: CompileError,
) -> BuiltinCallSemantics:
    """Normalize store binding, name evaluation and result construction in order."""
    operands: list[AnalyzedCallOperand] = []

    def runtime(child: ast.expr, parameter_name: str | None, context: str) -> NFType:
        typ = add_runtime(child, parameter_name, context)
        operands.append(AnalyzedCallOperand(parameter_name, typ))
        return typ

    kws = _kw_dict(ast.Call(func=ast.Name(id=call_name, ctx=ast.Load()), args=[], keywords=keywords))
    _check_extra(kws, {"selection", "domain", "type"})
    geo_typ = runtime(geometry_expr, "geometry", f"{call_name}() geometry")
    options = []
    options.append(("name_mode", _store_name_mode(name_expr, consts, runtime, operands, name_context)))
    runtime(value_expr, "value", value_context)
    if "selection" in kws:
        selection_typ = runtime(kws["selection"], "selection", "selection= expression")
        if selection_typ != TYPE_BOOL:
            raise CompileError("selection= must be a Bool expression")
    options.extend(_store_options(kws, consts))
    if geo_typ != TYPE_GEOMETRY:
        raise geometry_type_error
    return BuiltinCallSemantics(tuple(operands), tuple(options), RuntimeCallResult(TYPE_GEOMETRY))


def _analyze_set_position_operation(
    geometry_expr: ast.expr,
    position_expr: ast.expr,
    keywords: list[ast.keyword],
    add_runtime: RuntimeAnalyzer,
    *,
    geometry_error: CompileError,
    position_error: str,
    selection_error: str,
) -> BuiltinCallSemantics:
    """Normalize one set-position operation while preserving caller-specific diagnostics."""
    operands: list[AnalyzedCallOperand] = []

    def runtime(child: ast.expr, parameter_name: str | None, context: str) -> NFType:
        typ = add_runtime(child, parameter_name, context)
        operands.append(AnalyzedCallOperand(parameter_name, typ))
        return typ

    kws = _kw_dict(ast.Call(func=ast.Name(id="set_position", ctx=ast.Load()), args=[], keywords=keywords))
    _check_extra(kws, {"selection"})
    geo = runtime(geometry_expr, "geometry", "set_position() geometry")
    pos = runtime(position_expr, "position", "set_position() position")
    selection = runtime(kws["selection"], "selection", "selection= expression") if "selection" in kws else None
    if geo not in {TYPE_GEOMETRY}:
        raise geometry_error
    _require_type(pos, {TYPE_VECTOR}, position_error)
    if selection is not None:
        _require_type(selection, {TYPE_BOOL}, selection_error)
    return BuiltinCallSemantics(tuple(operands), (), RuntimeCallResult(TYPE_GEOMETRY))


def analyze_contextual_store_call(expr: ast.Call, consts, add_runtime: RuntimeAnalyzer) -> BuiltinCallSemantics:
    """Normalize statement-form ``store`` while preserving its public diagnostics."""
    if len(expr.args) != 2:
        raise CompileError('store(attribute_name, value, selection=..., domain="POINT", type="FLOAT") expects 2 positional arguments')
    return _analyze_store_operation(
        ast.Name(id="__nodeforge_current_geometry__", ctx=ast.Load()),
        expr.args[0],
        expr.args[1],
        list(expr.keywords),
        consts,
        add_runtime,
        call_name="store",
        name_context="store() attribute name",
        value_context="store() value",
        geometry_type_error=InternalCompilerError("Internal error: store() requires Geometry context"),
    )


def analyze_contextual_set_position_call(expr: ast.Call, consts, add_runtime: RuntimeAnalyzer) -> BuiltinCallSemantics:
    """Normalize statement-form ``set_position`` while preserving its public diagnostics."""
    if len(expr.args) != 1:
        raise CompileError("set_position(position_vector, selection=...) expects exactly one positional argument")
    return _analyze_set_position_operation(
        ast.Name(id="__nodeforge_current_geometry__", ctx=ast.Load()),
        expr.args[0],
        list(expr.keywords),
        add_runtime,
        geometry_error=InternalCompilerError("Internal error: set_position() requires Geometry context"),
        position_error="set_position() expects a Vector argument",
        selection_error="selection= must be a Bool expression",
    )


__all__ = [
    "BuiltinCallSemantics",
    "IR_CAPABLE_BUILTIN_NAMES",
    "analyze_builtin_call",
    "analyze_contextual_store_call",
    "analyze_contextual_set_position_call",
]
