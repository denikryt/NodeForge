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


def _analyze(owner, source, *, effects=True):
    """Analyze one authored occurrence with observable declaration allocation."""
    from dataclasses import replace
    from NodeForge.semantic.analysis import analyze_expression
    from NodeForge.semantic.body import _BodyIdentityAllocator
    from NodeForge.semantic.root_inputs import RootInputEffects
    from NodeForge.tests.unit.test_extension_dynamic_results import _dynamic_semantic_environment

    env, _ = _dynamic_semantic_environment(owner)
    ids = _BodyIdentityAllocator("scope", "scope", 6, {}, {}, {}, {})
    buffer = RootInputEffects(ids).expression()
    env = replace(env, root_input_effects=buffer if effects else None,
                  extension_call_site_allocator=ids.allocate_extension_call_site_id)
    root = ast.parse(source, mode="eval").body
    analysis = analyze_expression(root, env)
    return root, analysis, buffer


def _accepted(root, analysis, buffer):
    """Commit the exact runtime dependency set emitted by ordinary IR lowering."""
    from NodeForge.semantic.ir import IRBinding
    from NodeForge.semantic.lowering import lower_analyzed_expression

    nodes = set()
    program = lower_analyzed_expression(root, analysis, accepted_nodes=nodes)
    declarations = []
    buffer.commit({op.binding_id for op in program.operations if isinstance(op, IRBinding)}, declarations, nodes)
    return program, declarations


def test_backend_explicit_bulk_runtime_and_static_default(tmp_path):
    """Promoted None/default slots are runtime operands with real binding identities."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner, _BACKEND_INTERFACE
    from NodeForge.semantic.ir import IRCall

    owner = _owner(tmp_path, _BACKEND_INTERFACE)
    root, analysis, buffer = _analyze(owner, "sample(geo, runtime_optional=input(2,name='Depth'), **input(), __inline__=False)")
    program, declarations = _accepted(root, analysis, buffer)
    assert [(d.display_name, d.typ, d.default, d.has_default) for d in declarations] == [
        ("optional", NFType.INT, None, False), ("Depth", NFType.FLOAT, 2.0, True)]
    call, = [op for op in program.operations if isinstance(op, IRCall)]
    assert [arg.parameter_index for arg in call.arguments] == [0, 1, 3]
    assert [(arg.parameter_index, arg.value) for arg in call.static_arguments] == [(2, 1.5)]
    assert root in buffer.bulk_calls and buffer.owner.authored


_OVERLOADS = '''from typing import Annotated, overload
from NodeForge import Float, Int, Geometry, Vector, Rotation, EvaluationMode
EXTENSION_API = 2
EXTENSIONS = {"sample": ".backend:sample"}
@overload
def sample(value: Annotated[Int, EvaluationMode.COMPILE_TIME_OR_RUNTIME] = 2) -> Int: ...
@overload
def sample(value: Annotated[Float, EvaluationMode.COMPILE_TIME_OR_RUNTIME] = 1.5) -> Float: ...
def sample(*args, **kwargs): ...
'''


@pytest.mark.parametrize("reverse", [False, True])
def test_backend_overload_override_evidence_and_winner_allocation(tmp_path, reverse):
    """Exact override evidence beats widening regardless of declaration order."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner

    source = _OVERLOADS
    if reverse:
        lines = source.splitlines()
        lines[4:8] = lines[6:8] + lines[4:6]
        source = "\n".join(lines)
    owner = _owner(tmp_path, source)
    root, analysis, buffer = _analyze(owner, "sample(input(1))")
    assert analysis.facts[root].analyzed_call.result.typ is NFType.INT
    assert len(buffer.pending) == 1 and buffer.owner.identities.next_local_id == 7
    _, declarations = _accepted(root, analysis, buffer)
    assert declarations[0].default == 1
    for call in ("sample(input())", "sample(input(name='value'))", "sample(**input())"):
        with pytest.raises(CompileError, match="ambiguous"):
            _analyze(owner, call)


def test_backend_union_ambiguity_does_not_veto_valid_candidate(tmp_path):
    """Reject an undecidable candidate before mode consensus with ordinary operands."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner

    source = _OVERLOADS.replace(
        "value: Annotated[Int, EvaluationMode.COMPILE_TIME_OR_RUNTIME] = 2) -> Int",
        "value: Annotated[Vector | Rotation, EvaluationMode.COMPILE_TIME_OR_RUNTIME], mode: Annotated[Int, EvaluationMode.RUNTIME_ONLY]) -> Vector"
    ).replace(
        "value: Annotated[Float, EvaluationMode.COMPILE_TIME_OR_RUNTIME] = 1.5) -> Float",
        "value: Annotated[Rotation, EvaluationMode.COMPILE_TIME_OR_RUNTIME], mode: Annotated[Float, EvaluationMode.COMPILE_TIME_ONLY]) -> Rotation"
    )
    owner = _owner(tmp_path, source)
    root, analysis, buffer = _analyze(owner, "sample(input((1,2,3)), mode=1.0)")
    assert analysis.facts[root].analyzed_call.result.typ is NFType.ROTATION
    assert len(buffer.pending) == 1


def test_backend_empty_bulk_uses_original_call_occurrence(tmp_path):
    """A modifier-cleaned call authors INPUT only when the original AST is lowered."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner, _BACKEND_INTERFACE

    owner = _owner(tmp_path, _BACKEND_INTERFACE)
    root, analysis, buffer = _analyze(owner, "sample(geo, optional=1, runtime_optional=f, **input(), __inline__=False)")
    assert not buffer.pending and not buffer.owner.authored
    buffer.commit(set(), [], ())
    assert not buffer.owner.authored
    _, declarations = _accepted(root, analysis, buffer)
    assert not declarations and buffer.owner.authored


def test_backend_dynamic_resolver_sees_promoted_runtime_once(tmp_path):
    """Use the normal result resolver without passing markers or static defaults."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner, _BACKEND_INTERFACE
    from NodeForge.extension_result_api import ResultRuntimeArg

    interface = _BACKEND_INTERFACE.replace("-> Geometry: ...", "-> DynamicResults: ...").replace(
        "from NodeForge import Float,", "from NodeForge import DynamicResults, Float,")
    semantic = """from NodeForge.nf_types import NFType
SEEN=[]
def _result_types_sample(arguments):
    SEEN.append(dict(arguments))
    return {"geometry": NFType.GEOMETRY, "value": NFType.FLOAT}
"""
    owner = _owner(tmp_path, interface, semantic=semantic)
    root, analysis, buffer = _analyze(owner, "sample(geo, **input())")
    _accepted(root, analysis, buffer)
    seen = owner._phase_modules["SEMANTIC"]["semantic"].SEEN
    assert len(seen) == 1
    assert seen[0]["optional"] == ResultRuntimeArg(NFType.INT)
    assert seen[0]["runtime_optional"] == ResultRuntimeArg(NFType.FLOAT)
