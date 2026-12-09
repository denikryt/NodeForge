"""Normalized extension signature promotion, candidate selection and root effects."""

import ast
import inspect
from types import SimpleNamespace

import pytest

from NodeForge.errors import CompileError
from NodeForge.evaluation_modes import EvaluationMode
from NodeForge.extensions.contracts import ExtensionParameterSpec, TypeSpec
from NodeForge.nf_types import NFType
from NodeForge.semantic.extension_input_promotion import (
    PromotedArgument, bind_extension_candidate, prepare_extension_arguments,
)


MIXED = EvaluationMode.COMPILE_TIME_OR_RUNTIME
RUNTIME = EvaluationMode.RUNTIME_ONLY
STATIC = EvaluationMode.COMPILE_TIME_ONLY
EMPTY = inspect.Parameter.empty
POS = inspect.Parameter.POSITIONAL_OR_KEYWORD
KW = inspect.Parameter.KEYWORD_ONLY


def _parameter(name, types, *, mode=MIXED, default=EMPTY, default_type=None, kind=POS):
    """Construct a normalized test parameter with a detached NF_SET contract."""
    return ExtensionParameterSpec(name, kind, TypeSpec("NF_SET", frozenset(types)), mode, default, default_type)


def _spec(*parameters):
    """Expose the normalized signature protocol exercised by the adapter."""
    signature = inspect.Signature([inspect.Parameter(p.name, p.kind, default=p.default) for p in parameters])
    return SimpleNamespace(parameters=parameters, python_signature=lambda: signature)


def _bind(source, *parameters, authorized=True):
    """Bind a call against one signature without allocating any compiler effects."""
    call = ast.parse(source, mode="eval").body
    arguments = prepare_extension_arguments(call.args, call.keywords, "sample", object() if authorized else None, {})
    return bind_extension_candidate(_spec(*parameters), arguments, "sample")


@pytest.mark.parametrize("source,typ,default,evidence", [
    ("sample(input())", NFType.FLOAT, 1.5, None),
    ("sample(input(2))", NFType.FLOAT, 2.0, NFType.INT),
    ("sample(value=input(name='Width'))", NFType.FLOAT, 1.5, None),
    ("sample(**input())", NFType.FLOAT, 1.5, None),
])
def test_fixed_promotion(source, typ, default, evidence):
    """A fixed binding preserves its selected type and only override evidence."""
    bound = _bind(source, _parameter("value", [typ], default=1.5, default_type=typ))
    value = bound.arguments["value"]
    assert isinstance(value, PromotedArgument)
    assert (value.declaration.typ, value.declaration.default, value.evidence) == (typ, default, evidence)
    assert value.declaration.display_name == ("Width" if "Width" in source else "value")


def test_bulk_respects_explicit_values_parameter_order_and_defaults():
    """Bulk fills missing runtime slots but leaves static and variadic defaults alone."""
    bound = _bind("sample(5, **input())",
                  _parameter("first", [NFType.INT]), _parameter("second", [NFType.FLOAT]),
                  _parameter("rest", [NFType.FLOAT], mode=RUNTIME, kind=inspect.Parameter.VAR_POSITIONAL),
                  _parameter("mode", [NFType.STRING], mode=STATIC, default="EXACT", default_type=NFType.STRING, kind=KW),
                  _parameter("last", [NFType.OBJECT], mode=RUNTIME, default=None, kind=KW))
    assert list(bound.arguments) == ["first", "second", "rest", "mode", "last"]
    assert isinstance(bound.arguments["first"], ast.Constant)
    assert bound.arguments["second"].declaration.default is None
    assert bound.arguments["rest"] == ()
    assert bound.arguments["mode"] == "EXACT"
    assert bound.arguments["last"].declaration.default is None


@pytest.mark.parametrize("types,source,expected", [
    ([NFType.FLOAT, NFType.INT], "sample(input(2))", NFType.INT),
    ([NFType.FLOAT, NFType.INT], "sample(input(2.5))", NFType.FLOAT),
    ([NFType.ROTATION], "sample(input((1,2,3)))", NFType.ROTATION),
    ([NFType.COLOR], "sample(input((0.1,0.2,0.3,1)))", NFType.COLOR),
])
def test_override_selects_declared_type(types, source, expected):
    """Selection follows detached value inference, not declaration order."""
    assert _bind(source, _parameter("value", types)).arguments["value"].declaration.typ is expected


def test_union_default_selects_member_but_is_not_evidence():
    """Bare promotion inherits canonical default type without ranking overloads."""
    value = _bind("sample(input())", _parameter("value", [NFType.INT, NFType.FLOAT],
                 default=1.5, default_type=NFType.FLOAT)).arguments["value"]
    assert value.declaration.typ is NFType.FLOAT and value.evidence is None


@pytest.mark.parametrize("source,types,mode,match", [
    ("sample(input())", [NFType.FLOAT, NFType.INT], MIXED, "ambiguous"),
    ("sample(input((1,2,3)))", [NFType.VECTOR, NFType.ROTATION], MIXED, "Ambiguous"),
    ("sample(input(True))", [NFType.INT], MIXED, "not uniquely accepted"),
    ("sample(input())", [NFType.FLOAT], STATIC, "compile time"),
    ("sample(input())", [NFType.GEOMETRY], RUNTIME, "cannot be promoted"),
    ("sample(**input())", [NFType.BUNDLE], RUNTIME, "cannot be promoted"),
    ("sample(**input())", [NFType.FLOAT], STATIC, "supplied explicitly"),
    ("sample(input(1))", [NFType.MATERIAL], MIXED, "parameter"),
    ("sample(**input(1))", [NFType.FLOAT], MIXED, "empty"),
    ("sample(**input(), **input())", [NFType.FLOAT], MIXED, "one authorized"),
    ("sample(**{})", [NFType.FLOAT], MIXED, "does not support"),
])
def test_invalid_candidate(source, types, mode, match):
    """Invalid candidate requests fail at binding/normalization rather than lowering."""
    with pytest.raises(CompileError, match=match):
        _bind(source, _parameter("value", types, mode=mode))


def test_unauthorized_and_variadic_marker_rejected():
    """Promotion is never an ordinary general expression or variadic operand."""
    with pytest.raises(CompileError, match="authorized"):
        _bind("sample(input())", _parameter("value", [NFType.FLOAT]), authorized=False)
    with pytest.raises(CompileError, match="variadic"):
        _bind("sample(input())", _parameter("values", [NFType.FLOAT], mode=RUNTIME,
                                             kind=inspect.Parameter.VAR_POSITIONAL))
