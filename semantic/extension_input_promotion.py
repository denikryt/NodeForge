"""Candidate-local binding and input promotion for normalized extension contracts."""

import ast
from dataclasses import dataclass
import inspect

from ..errors import CompileError
from ..evaluation_modes import EvaluationMode
from ..extensions.values import select_declared_nf_type, static_nf_type
from ..nf_types import NFType
from .root_inputs import (
    InputDeclarationSemantics, PromotionRequest, is_geometry_request, is_input_call,
    normalize_promotion, parse_promotion_request,
)


@dataclass(frozen=True)
class PromotedArgument:
    """A candidate's normalized declaration and independent override type evidence."""

    marker: ast.Call
    declaration: InputDeclarationSemantics
    evidence: NFType | None


@dataclass(frozen=True)
class ExtensionArguments:
    """Prepared operands and marker requests shared by all candidates."""

    args: tuple
    keywords: dict
    bulk: PromotionRequest | None

    @property
    def ordinary_nodes(self):
        """Return explicit non-marker occurrences for ordinary operand acquisition."""
        return tuple(value for value in (*self.args, *self.keywords.values())
                     if isinstance(value, ast.AST))


def prepare_extension_arguments(args, keywords, name, effects, consts):
    """Extract authorized markers once without evaluating any ordinary operand."""
    keyword_values = {}
    bulk = None
    for keyword in keywords:
        if keyword.arg is None:
            marker = keyword.value
            if not is_input_call(marker):
                raise CompileError(f"{name}() does not support caller-side ** argument expansion")
            if effects is None or marker.args or marker.keywords or bulk is not None:
                raise CompileError(f"{name}() expected one authorized empty **input() marker")
            bulk = marker
        else:
            if keyword.arg in keyword_values:
                raise CompileError(f"{name}() got multiple values for keyword argument {keyword.arg!r}")
            keyword_values[keyword.arg] = keyword.value

    def prepare_value(value):
        """Replace an explicit promotion marker with its detached request."""
        if is_input_call(value) and not is_geometry_request(value):
            if effects is None:
                raise CompileError("input() promotion requires an authorized root body")
            return parse_promotion_request(value, consts)
        return value

    prepared_args = tuple(prepare_value(value) for value in args)
    prepared_keywords = {key: prepare_value(value) for key, value in keyword_values.items()}
    if bulk is not None:
        bulk = parse_promotion_request(bulk, consts)
    return ExtensionArguments(prepared_args, prepared_keywords, bulk)


def _normalize_parameter(request, parameter, name):
    """Resolve a fixed runtime NF_SET parameter without touching declaration identities."""
    prefix = f"{name}() parameter {parameter.name!r}"
    if parameter.kind in {inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}:
        raise CompileError(f"{prefix} cannot promote variadic arguments")
    spec = parameter.type_spec
    if spec.kind != "NF_SET":
        raise CompileError(f"{prefix} cannot promote structured or semantic arguments")
    if parameter.evaluation_mode not in {EvaluationMode.RUNTIME_ONLY, EvaluationMode.COMPILE_TIME_OR_RUNTIME}:
        raise CompileError(f"{prefix} cannot be promoted: requires compile time")
    try:
        evidence = None
        if request.has_override:
            evidence = static_nf_type(request.value, declared=spec)
            typ = select_declared_nf_type(spec, evidence)
        elif len(spec.nf_types) == 1:
            typ = next(iter(spec.nf_types))
        elif parameter.default_type is not None:
            typ = parameter.default_type
        else:
            raise CompileError("ambiguous promotion type; supply an unambiguous override")
        default = None if parameter.default is inspect.Parameter.empty else parameter.default
        declaration = normalize_promotion(request, parameter.name, parameter.name, typ, default)
    except CompileError as exc:
        raise CompileError(f"{prefix}: {exc}") from exc
    return PromotedArgument(request.marker, declaration, evidence)


def bind_extension_candidate(spec, arguments, name):
    """Bind one signature, replacing only promoted fixed slots with pure plans."""
    signature = spec.python_signature()
    bind = signature.bind if arguments.bulk is None else signature.bind_partial
    bound = bind(*arguments.args, **arguments.keywords)
    for parameter in spec.parameters:
        if parameter.name in bound.arguments:
            value = bound.arguments[parameter.name]
            if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
                if any(isinstance(item, PromotionRequest) for item in value):
                    raise CompileError(f"{name}() parameter {parameter.name!r} cannot promote variadic arguments")
            elif isinstance(value, PromotionRequest):
                bound.arguments[parameter.name] = _normalize_parameter(value, parameter, name)
            continue
        if arguments.bulk is None or parameter.kind in {inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD}:
            continue
        if parameter.type_spec.kind == "NF_SET" and parameter.evaluation_mode is not EvaluationMode.COMPILE_TIME_ONLY:
            bound.arguments[parameter.name] = _normalize_parameter(
                arguments.bulk, parameter, name,
            )
        elif parameter.default is inspect.Parameter.empty:
            raise CompileError(f"{name}() parameter {parameter.name!r} must be supplied explicitly with **input()")
    bound.apply_defaults()
    return bound
