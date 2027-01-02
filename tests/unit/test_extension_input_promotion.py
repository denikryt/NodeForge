"""Normalized extension signature promotion, candidate selection and root effects."""

import ast
import inspect
from pathlib import Path
from types import SimpleNamespace

import pytest

from NodeForge.core.errors import CompileError
from NodeForge.core.evaluation_modes import EvaluationMode
from NodeForge.core.extension_contracts import ExtensionParameterSpec, TypeSpec
from NodeForge.core.nf_types import NFType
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
    from NodeForge.semantic.body.state import _BodyIdentityAllocator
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


def test_accepted_occurrences_extend_the_caller_set_and_survive_repeated_lowering(tmp_path: Path) -> None:
    """Lowering retains prior occurrences and marks the original bulk call by identity."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner, _BACKEND_INTERFACE
    from NodeForge.semantic.ir import IRBinding
    from NodeForge.semantic.lowering import lower_analyzed_expression

    owner = _owner(tmp_path, _BACKEND_INTERFACE)
    source = "sample(geo, optional=1, runtime_optional=f, **input(), __inline__=False)"
    root, analysis, buffer = _analyze(owner, source)
    clone = ast.parse(source, mode="eval").body
    assert ast.dump(root) == ast.dump(clone) and root is not clone
    accepted = {clone}
    first = lower_analyzed_expression(root, analysis, accepted_nodes=accepted)
    runtime_value = next(keyword.value for keyword in root.keywords if keyword.arg == "runtime_optional")
    assert accepted == {clone, root, root.args[0], runtime_value}
    assert not buffer.owner.authored and not buffer.pending

    repeated = lower_analyzed_expression(root, analysis, accepted_nodes=accepted)
    assert accepted == {clone, root, root.args[0], runtime_value}
    assert repeated == first and repeated is not first
    assert first.operations[0].result.id == repeated.operations[0].result.id == 0
    declarations = []
    buffer.commit({op.binding_id for op in first.operations if isinstance(op, IRBinding)}, declarations, accepted)
    assert buffer.owner.authored and not declarations


def test_an_equal_ast_clone_cannot_authorize_the_original_bulk_occurrence(tmp_path: Path) -> None:
    """A structurally identical call cannot publish effects of an unaccepted occurrence."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner, _BACKEND_INTERFACE
    from NodeForge.semantic.ir import IRBinding
    from NodeForge.semantic.lowering import lower_analyzed_expression

    owner = _owner(tmp_path, _BACKEND_INTERFACE)
    source = "sample(geo, optional=1, runtime_optional=f, **input(), __inline__=False)"
    root, analysis, buffer = _analyze(owner, source)
    clone = ast.parse(source, mode="eval").body
    assert ast.dump(root) == ast.dump(clone) and root is not clone
    program = lower_analyzed_expression(root, analysis)
    declarations = []
    buffer.commit({op.binding_id for op in program.operations if isinstance(op, IRBinding)}, declarations, {clone})
    assert not declarations and not buffer.owner.authored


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


_SEMANTIC_INTERFACE = '''from dataclasses import dataclass
from typing import Annotated
from NodeForge import Float, Int, DynamicResults, EvaluationMode
EXTENSION_API = 2
EXTENSIONS = {"make_part": None, "consume": None, "drop": None,
              "render": ".backend:render", "direct": ".backend:direct",
              "physical": ".backend:physical", "make_list": None,
              "take_list": None, "take_star": None, "combine": None, "fail": None}
F = Annotated[Float, EvaluationMode.COMPILE_TIME_OR_RUNTIME]
@dataclass(frozen=True)
class Part:
    base: Float
    size: Float
@dataclass(frozen=True)
class _State:
    part: Part
def make_part(base: F, size: F = 0.5) -> Part: ...
def consume(p: Part) -> Part: ...
def drop(p: Part) -> Part: ...
def render(p: Part, scale: F = 1.0) -> DynamicResults: ...
def direct(value: F = 1.0) -> Float: ...
def physical(value: F = 1.0) -> Float: ...
def make_list(size: F = 0.5) -> list[Part]: ...
def take_list(parts: list[Part]) -> Part: ...
def take_star(*parts: Part) -> Part: ...
def combine(base: F, *parts: Part, size: F = 0.5) -> list[Part]: ...
def fail(size: F = 1.0) -> Part: ...
'''

_SEMANTIC_IMPL = '''from .interface import Part, _State
from NodeForge.nf_types import NFType
from NodeForge.extension_semantic_api import RuntimeRef
from NodeForge.extension_result_api import ResultRuntimeArg
SEEN=[]
def make_part(base, size) -> Part: return Part(base, size)
def consume(p) -> Part: return p
def drop(p) -> Part: return Part(1.0, 2.0)
def render(p, scale) -> _State:
    return _State(Part(p.base, scale))
def _result_types_render(arguments):
    SEEN.append(arguments["scale"])
    return {"result": NFType.FLOAT}
def physical(value) -> _State: return _State(Part(value, 1.0))
def make_list(size) -> list[Part]: return [Part(1.0, size)]
def take_list(parts) -> Part: return parts[0]
def take_star(*parts) -> Part: return parts[0]
def combine(base, *parts, size) -> list[Part]: return [Part(base, size), *parts]
def fail(size) -> Part: raise ValueError("rejected invocation")
'''


def _semantic_fixture(tmp_path):
    """Build the actual registry for semantic-only and mixed execution tests."""
    from NodeForge.extensions.registry import ExtensionOwnerSession, ExtensionRegistry, capture_owner_code_snapshot
    from NodeForge.tests.unit.test_persistent_extension_semantic_values import _callables

    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "interface.py").write_text(_SEMANTIC_INTERFACE)
    (tmp_path / "semantic.py").write_text(_SEMANTIC_IMPL)
    (tmp_path / "backend.py").write_text("def render(context, state): pass\ndef direct(context, value): pass\ndef physical(context, state): pass\n")
    owner = ExtensionOwnerSession(capture_owner_code_snapshot(("system", "vendor.semantic", "promotion"), tmp_path))
    registry = ExtensionRegistry((owner,))
    by_name = {cid.name: cid for cid in owner.normalize_interface()[0]}
    return owner, registry, _callables(by_name)


def _semantic_body(tmp_path, source, *, authorized=True):
    """Lower a root body with a real semantic extension owner."""
    from NodeForge.tests.unit.body_fixture import lower_body_fixture
    from NodeForge.semantic.compile_time import CompileTimeSnapshot

    owner, registry, calls = _semantic_fixture(tmp_path)
    result = lower_body_fixture(
        ast.parse(source).body, initial_runtime_bindings={},
        initial_compile_time=CompileTimeSnapshot({}), reserved_name_labels={},
        owner_scope="scope", callable_environment=calls, extension_registry=registry,
        allow_root_input=authorized, allow_root_output=True, root_source=source,
    )
    return owner, result.body


@pytest.mark.parametrize("source,labels,authority", [
    ("p = make_part(1.0, input())", ["size"], True),
    ("p = make_part(input(), input())", ["base", "size"], True),
    ("p = drop(consume(make_part(1.0, input())))", [], False),
    ("p = drop(consume(make_part(1.0, **input())))", [], True),
    ("p = make_part(1.0, 2.0, **input())", [], True),
    ("p = drop(make_part(direct(**input()), 2.0))", [], False),
    ("p = drop(make_part(physical(**input()), 2.0))", [], False),
    ("p = drop(take_list(make_list(**input())))", [], True),
    ("p = drop(take_star(*make_list(**input())))", [], True),
    ("p = take_list(make_list(input()))", ["size"], True),
    ("p = take_star(*make_list(input()))", ["size"], True),
    ("p = combine(input(), *make_list(1.0), **input())", ["base", "size"], True),
    ("p = drop(take_list(combine(input(), *make_list(1.0), **input())))", [], True),
])
def test_semantic_dependency_compaction_and_bulk_authority(tmp_path, source, labels, authority):
    """Semantic authority survives pruning; physical authority and explicit inputs do not."""
    from NodeForge.semantic.ir import IRInputDeclaration

    _, body = _semantic_body(tmp_path, source)
    assert body.root_input_authored is authority
    assert all(isinstance(stmt, IRInputDeclaration) for stmt in body.statements)
    assert [stmt.display_name for stmt in body.statements] == labels


def test_promoted_persistent_dependency_and_dynamic_result(tmp_path):
    """Record assignment transports the real promoted BindingId to mixed backend IR."""
    from NodeForge.semantic.ir import IRInputDeclaration, IRBinding, IRCall
    from NodeForge.extension_result_api import ResultRuntimeArg

    owner, body = _semantic_body(tmp_path, "p = make_part(input(), 2.0)\nr = render(p, scale=input())\nv = r.result")
    base, scale, *stmts = body.statements
    assert isinstance(base, IRInputDeclaration) and isinstance(scale, IRInputDeclaration)
    assert (base.display_name, scale.display_name) == ("base", "scale")
    operations = [op for stmt in stmts if hasattr(stmt, "value") for op in stmt.value.operations]
    assert {base.target_binding_id, scale.target_binding_id} <= {op.binding_id for op in operations if isinstance(op, IRBinding)}
    assert any(isinstance(op, IRCall) for op in operations)
    assert owner._phase_modules["SEMANTIC"]["semantic"].SEEN == [ResultRuntimeArg(NFType.FLOAT)]


@pytest.mark.parametrize("source", [
    "p = make_part(input(), input(name='base'))",
    "p = make_part(input()) if True else make_part(1.0)",
    "p = make_part(input(), __inline__=False)",
    "p = make_part(1.0, **input())\nv = p.size",
    "p = make_list(**input())\nv = p[0]",
    "p = consume(**input())",
    "p = combine(1.0, input(), **input())",
    "p = fail(**input())",
    "p = consume(make_part(1.0, **input()), 3)",
])
def test_semantic_promotion_rejections(tmp_path, source):
    """Invalid markers, unsupported projections and rejected expressions fail before publication."""
    with pytest.raises(CompileError):
        _semantic_body(tmp_path, source)


def test_semantic_failed_invocation_does_not_author_effect(tmp_path):
    """An invocation that fails before packing does not register bulk authority."""
    from NodeForge.semantic.analysis import SemanticEnvironment, analyze_expression
    from NodeForge.semantic.body.state import _BodyIdentityAllocator
    from NodeForge.semantic.root_inputs import RootInputEffects

    _, registry, calls = _semantic_fixture(tmp_path)
    ids = _BodyIdentityAllocator("scope", "scope", 0, {}, {}, {}, {})
    buffer = RootInputEffects(ids).expression()
    env = SemanticEnvironment({}, {}, {}, {}, calls, extension_registry=registry, root_input_effects=buffer)
    with pytest.raises(CompileError):
        analyze_expression(ast.parse("fail(**input())", mode="eval").body, env)
    buffer.commit(set(), [])
    assert not buffer.owner.authored and not buffer.semantic_bulk_authored


def test_other_operand_selects_candidate_and_override_is_evaluated_once(tmp_path, monkeypatch):
    """Ordinary evidence selects one candidate, while marker evaluation remains call-local."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner
    from NodeForge.semantic import extension_calls as analyzer, root_inputs

    source = _OVERLOADS.replace(
        "from NodeForge import Float,", "from NodeForge import Bool, String, Float,"
    ).replace(
        " = 2) -> Int", " = 2, *, tag: Annotated[Bool, EvaluationMode.COMPILE_TIME_ONLY]) -> Int"
    ).replace(
        " = 1.5) -> Float", " = 1.5, *, tag: Annotated[String, EvaluationMode.COMPILE_TIME_ONLY]) -> Float"
    )
    owner = _owner(tmp_path, source)
    root, analysis, buffer = _analyze(owner, "sample(tag='x', value=input())")
    _, declarations = _accepted(root, analysis, buffer)
    assert [(d.typ, d.default) for d in declarations] == [(NFType.FLOAT, 1.5)]
    marker_calls, ordinary_calls = [], []
    const_eval = root_inputs._const_eval
    resolve = analyzer.resolve_argument_evaluation

    def evaluate_once(expression, constants):
        """Count the authored override evaluation."""
        marker_calls.append(expression)
        return const_eval(expression, constants)

    def acquire_once(expression, constants, mode):
        """Count the ordinary operand acquisition."""
        ordinary_calls.append(expression)
        return resolve(expression, constants, mode)

    monkeypatch.setattr(root_inputs, "_const_eval", evaluate_once)
    monkeypatch.setattr(analyzer, "resolve_argument_evaluation", acquire_once)
    root, analysis, buffer = _analyze(owner, "sample(tag='x', value=input(1))")
    assert len(marker_calls) == len(ordinary_calls) == 1
    assert len(buffer.pending) == 1 and buffer.pending[0].typ is NFType.FLOAT


def test_shape_and_union_promotion_boundaries(tmp_path):
    """A positional-only fixed slot works; a bare union is not filtered to supported members."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner

    source = _OVERLOADS[:_OVERLOADS.index("@overload")] + '''
def sample(value: Annotated[Float, EvaluationMode.COMPILE_TIME_OR_RUNTIME], /,
           *, option: Annotated[Int, EvaluationMode.RUNTIME_ONLY] = None) -> Float: ...
'''
    owner = _owner(tmp_path / "posonly", source)
    root, analysis, buffer = _analyze(owner, "sample(input(2), **input())")
    _, declarations = _accepted(root, analysis, buffer)
    assert [d.display_name for d in declarations] == ["value", "option"]
    with pytest.raises(CompileError, match="signature"):
        _analyze(owner, "sample(value=input())")
    union = _parameter("value", [NFType.FLOAT, NFType.GEOMETRY], mode=RUNTIME, default=None)
    with pytest.raises(CompileError, match="ambiguous"):
        _bind("sample(input())", union)
    assert _bind("sample(input(1.0))", union).arguments["value"].declaration.typ is NFType.FLOAT


def test_structured_bulk_retains_default_requires_required_slots(tmp_path):
    """Structured parameters use their existing defaults, never expand into sockets."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner
    from NodeForge.semantic.ir import IRCall

    source = _OVERLOADS[:_OVERLOADS.index("@overload")] + '''
def sample(value: Annotated[Float, EvaluationMode.RUNTIME_ONLY],
           *, items: Annotated[list[Float], EvaluationMode.COMPILE_TIME_OR_RUNTIME] = [2.0]) -> Float: ...
'''
    owner = _owner(tmp_path / "optional", source)
    root, analysis, buffer = _analyze(owner, "sample(**input())")
    program, declarations = _accepted(root, analysis, buffer)
    assert [d.display_name for d in declarations] == ["value"]
    call, = [op for op in program.operations if isinstance(op, IRCall)]
    assert call.structured_arguments == ((1, (0,)),)
    assert [(a.parameter_index, a.value) for a in call.static_arguments] == [(1, 2.0)]
    owner = _owner(tmp_path / "required", source.replace(" = [2.0]", ""))
    with pytest.raises(CompileError, match="supplied explicitly"):
        _analyze(owner, "sample(**input())")
    with pytest.raises(CompileError, match="structured"):
        _analyze(owner, "sample(input(), items=input())")


def test_bulk_preserves_supplied_variadic_arguments(tmp_path):
    """Only fixed unbound slots are promoted, leaving the variadic index mapping intact."""
    from NodeForge.tests.unit.test_extension_optional_defaults import _owner
    from NodeForge.semantic.ir import IRCall

    source = _OVERLOADS[:_OVERLOADS.index("@overload")] + '''
def sample(*values: Annotated[Float, EvaluationMode.RUNTIME_ONLY],
           scale: Annotated[Float, EvaluationMode.COMPILE_TIME_OR_RUNTIME] = 1.0) -> Float: ...
'''
    owner = _owner(tmp_path, source)
    root, analysis, buffer = _analyze(owner, "sample(f, f, **input())")
    program, declarations = _accepted(root, analysis, buffer)
    assert [d.display_name for d in declarations] == ["scale"]
    call, = [op for op in program.operations if isinstance(op, IRCall)]
    assert [(a.parameter_index, a.variadic_index) for a in call.arguments] == [(0, 0), (0, 1), (1, None)]
    with pytest.raises(CompileError, match="variadic"):
        _analyze(owner, "sample(input(), **input())")


def test_rejected_enclosing_expression_has_no_published_effect(tmp_path):
    """A successful inner semantic call does not publish authority on a rejected root."""
    from NodeForge.semantic.analysis import SemanticEnvironment, analyze_expression
    from NodeForge.semantic.body.state import _BodyIdentityAllocator
    from NodeForge.semantic.root_inputs import RootInputEffects

    _, registry, calls = _semantic_fixture(tmp_path)
    ids = _BodyIdentityAllocator("scope", "scope", 0, {}, {}, {}, {})
    owner = RootInputEffects(ids)
    buffer = owner.expression()
    environment = SemanticEnvironment({}, {}, {}, {}, calls, extension_registry=registry, root_input_effects=buffer)
    with pytest.raises(CompileError):
        analyze_expression(ast.parse("make_part(make_part(1.0, **input()))", mode="eval").body, environment)
    assert buffer.semantic_bulk_authored and not owner.authored and not owner.labels
    # A fresh accepted expression has no lingering authority from the rejected one.
    owner.expression().commit(set(), [])
    assert not owner.authored


def test_source_omission_and_extension_promotion_share_root_effects(tmp_path):
    """A nested extension marker and source bulk marker share one root declaration owner."""
    from NodeForge.core.compiler_identities import GroupCompilationIdentity, ModuleId
    from NodeForge.semantic.source_environment import PackageCallableExport, ResolvedCatalog, ResolvedPackageNamespace
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    from NodeForge.semantic.group import analyze_group_source
    from NodeForge.semantic.ir import IRInputDeclaration
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.semantic.source_modules import parse_source_module

    owner, registry, _ = _semantic_fixture(tmp_path)
    exports = {
        cid.name: PackageCallableExport("vendor.semantic", cid.name, extension_callable_id=cid)
        for cid in owner.normalize_interface()[0]
    }
    env = ResolvedEnvironment(
        {name: ResolvedCatalog(name, {}) for name in ("functions", "examples", "local")},
        package_namespaces={
            "vendor.semantic": ResolvedPackageNamespace("vendor.semantic", "promotion", "Promotion", "1.0.0", exports),
        },
        extension_registry=registry,
    )
    source = (
        'from packages import promotion as p\n'
        'def shape(x: Float["X"]=None, y: Float["Y"]=None, z: Float["Z"]=None):\n'
        '    return cube(y)\n'
        'output(shape(x=None, y=p.direct(input(name="Extension")), **input()))'
    )
    session = SourceCallableSession(resolved_environment=env)
    prepared = analyze_group_source(
        source, compilation_identity=GroupCompilationIdentity(None, "test", "test", "test"),
        resolved_environment=env, source_callable_session=session,
        source_module=parse_source_module(source, ModuleId("ROOT_TEXT", "combined-promotion.nf")),
        allow_root_input=True,
    )
    declarations = [stmt for stmt in prepared.body.statements if isinstance(stmt, IRInputDeclaration)]
    assert prepared.body.root_input_authored
    assert [(d.display_name, d.default, d.has_default) for d in declarations] == [
        ("Extension", 1.0, True), ("Z", None, False),
    ]
