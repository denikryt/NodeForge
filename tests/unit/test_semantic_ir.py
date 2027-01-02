"""Scalar value programs, deterministic allocation and backend invariants."""

import ast
import dataclasses
from pathlib import Path
from types import MappingProxyType
import pytest
from NodeForge.semantic.constants import (
    TYPE_BOOL,
    TYPE_BUNDLE,
    TYPE_FLOAT,
    TYPE_GEOMETRY,
    TYPE_INT,
    TYPE_MATERIAL,
    TYPE_OBJECT,
    TYPE_STRING,
    TYPE_VECTOR,
)
from NodeForge.core.errors import CompileError, InternalCompilerError
from NodeForge.core.nf_types import NFType
from NodeForge.blender import input_delivery as node_factories
from NodeForge.blender.values import Value
from NodeForge.core.compiler_identities import BindingId
from NodeForge.semantic.ir import (
    IRBinary,
    IRTuple,
    IRFunctionMaterialization,
    IRBinding,
    IRBoolBinary,
    IRCompare,
    IRConditional,
    IRDiscardExpression,
    IRLiteral,
    IRProgram,
    IRBody,
    IRBranchMerge,
    IRIf,
    IRRepeat,
    IRRepeatState,
    IRUnary,
    IRValue,
    IRVectorLiteral,
)
from NodeForge.semantic.analysis import analyze_expression
from NodeForge.semantic.values import RuntimeResultShape
from NodeForge.semantic.lowering import lower_analyzed_expression
from semantic_ir_fixture import (
    _backend_bindings,
    _backend_context,
    _environment,
    _expr,
    _literal_program,
    _lower,
    _operations,
    _sample_index_untyped_socket_compatibility as _sample_index_untyped_socket_compatibility,
    _test_binding_id,
)


pytestmark = pytest.mark.unit


def test_semantic_modules_are_blender_independent_and_ir_is_immutable():
    import NodeForge.semantic.analysis as semantic_analysis_module
    import NodeForge.semantic.expression_facts as expression_facts_module
    import NodeForge.semantic.extension_calls as extension_calls_module
    import NodeForge.semantic.body as semantic_body_package
    import NodeForge.semantic.body.lowerer as semantic_body_module
    import NodeForge.semantic.body.state as semantic_body_state_module
    import NodeForge.semantic.control_flow as semantic_control_flow_module
    import NodeForge.semantic.ir as semantic_ir_module
    import NodeForge.semantic.lowering as semantic_lowering_module

    semantic_modules = (
        semantic_analysis_module,
        expression_facts_module,
        extension_calls_module,
        semantic_body_package,
        semantic_body_module,
        semantic_body_state_module,
        semantic_control_flow_module,
        semantic_ir_module,
        semantic_lowering_module,
    )
    assert all("bpy" not in module.__dict__ for module in semantic_modules)
    program = _lower("a + 1", bindings={"a": TYPE_FLOAT})
    assert isinstance(program, IRProgram)
    assert dataclasses.is_dataclass(program)
    assert dataclasses.is_dataclass(program.result)
    with pytest.raises(dataclasses.FrozenInstanceError):
        program.result.typ = TYPE_INT

    def contains_ast(value):
        if isinstance(value, ast.AST):
            return True
        if dataclasses.is_dataclass(value):
            return any(contains_ast(getattr(value, field.name)) for field in dataclasses.fields(value))
        if isinstance(value, tuple):
            return any(contains_ast(item) for item in value)
        return False

    assert not contains_ast(program)


def test_ir_value_is_program_local_shape_without_backend_state():
    value = IRValue(0, TYPE_FLOAT)
    assert value.id == 0
    assert value.typ == TYPE_FLOAT
    assert tuple(field.name for field in dataclasses.fields(value)) == ("id", "typ")
    assert not hasattr(value, "socket")

    first = _lower("1")
    second = _lower("2")
    assert first.result == IRValue(0, TYPE_INT)
    assert second.result == IRValue(0, TYPE_INT)
    assert first is not second


def test_value_ids_are_deterministic_unique_and_dependencies_are_ordered():
    program = _lower("a * 2 + 1", bindings={"a": TYPE_FLOAT})
    assert [operation.result.id for operation in program.operations] == [0, 1, 2, 3, 4]
    produced = set()
    for operation in program.operations:
        for field in dataclasses.fields(operation):
            field_value = getattr(operation, field.name)
            if isinstance(field_value, IRValue) and field.name != "result":
                assert field_value.id in produced
        produced.add(operation.result.id)
    assert program.result.id in produced


def test_dependency_roots_reject_an_empty_iterable() -> None:
    """An explicit empty selection never falls back to emitting the whole root."""
    root = _expr("a * 2 + 1")
    analysis = analyze_expression(root, _environment(bindings={"a": TYPE_FLOAT}))
    for sources in ((), iter(())):
        with pytest.raises(ValueError, match="dependency_sources must contain at least one runtime source"):
            lower_analyzed_expression(root, analysis, dependency_sources=sources)


def test_persistent_dependency_root_emits_only_its_binding() -> None:
    """A persistent source needs no AST emission and keeps program-local identities."""
    root = _expr("a * 2 + 1")
    analysis = analyze_expression(root, _environment(bindings={"a": TYPE_FLOAT}))
    binding = BindingId("dependency-owner", 7)
    expected = IRProgram(
        (IRBinding(IRValue(0, TYPE_VECTOR), 0, binding),), IRValue(0, TYPE_VECTOR),
    )
    seed = _expr("previous_occurrence")
    accepted = {seed}
    sources = ((binding, TYPE_VECTOR),)
    first = lower_analyzed_expression(
        root, analysis, dependency_sources=sources, accepted_nodes=accepted,
    )
    repeated = lower_analyzed_expression(
        root, analysis, dependency_sources=iter(sources), accepted_nodes=accepted,
    )
    assert first == repeated == expected
    assert first is not repeated
    assert accepted == {seed}


def test_dependency_roots_preserve_selection_order_and_exact_ast_occurrences() -> None:
    """A mixed selection returns its ordered leaves without emitting the rest of the root."""
    root = _expr("a * 2 + b * 3")
    analysis = analyze_expression(root, _environment(bindings={"a": TYPE_FLOAT, "b": TYPE_INT}))
    selected = root.right.left
    persistent = BindingId("dependency-owner", 9)
    seed = _expr("previous_occurrence")
    accepted = {seed}
    sources = ((selected, TYPE_INT), (persistent, TYPE_FLOAT))
    program = lower_analyzed_expression(
        root, analysis, dependency_sources=iter(sources), accepted_nodes=accepted,
    )
    assert program == IRProgram(
        (
            IRBinding(IRValue(0, TYPE_INT), 0, _test_binding_id("b")),
            IRBinding(IRValue(1, TYPE_FLOAT), 0, persistent),
        ),
        IRTuple((IRValue(0, TYPE_INT), IRValue(1, TYPE_FLOAT))),
    )
    assert accepted == {seed, selected}
    assert root not in accepted and root.left not in accepted


def test_dependency_roots_reject_nonruntime_sources() -> None:
    """Unrecognized carriers cannot enter the runtime dependency program."""
    root = _expr("1")
    analysis = analyze_expression(root, _environment())
    with pytest.raises(TypeError, match="runtime source must be ast.expr or BindingId"):
        lower_analyzed_expression(root, analysis, dependency_sources=((object(), TYPE_INT),))


@pytest.mark.parametrize(
    ("source", "expected_type", "message"),
    [
        ("1", TYPE_FLOAT, "dependency type changed"),
        ("[1, 2]", TYPE_INT, "dependency lowered to a structural result"),
    ],
)
def test_dependency_ast_requires_the_selected_scalar_type(
    source: str, expected_type: NFType, message: str,
) -> None:
    """Dependency emission rejects a mismatched type or a structural runtime result."""
    root = _expr(source)
    analysis = analyze_expression(root, _environment())
    with pytest.raises(InternalCompilerError, match=message):
        lower_analyzed_expression(root, analysis, dependency_sources=((root, expected_type),))


def test_arithmetic_is_explicit_ordered_value_program_with_relative_depths():
    program = _lower("a * 2 + 1", bindings={"a": TYPE_FLOAT})
    assert [type(operation) for operation in program.operations] == [
        IRBinding,
        IRLiteral,
        IRBinary,
        IRLiteral,
        IRBinary,
    ]
    assert [operation.depth for operation in program.operations] == [2, 2, 1, 1, 0]
    multiply = program.operations[2]
    add = program.operations[4]
    assert multiply.op == "MULTIPLY"
    assert multiply.left == program.operations[0].result
    assert multiply.right == program.operations[1].result
    assert add.op == "ADD"
    assert add.left == multiply.result
    assert add.right == program.operations[3].result
    assert program.result == add.result


@pytest.mark.parametrize(
    ("source", "value", "typ"),
    [("1", 1, TYPE_INT), ("1.5", 1.5, TYPE_FLOAT), ("True", True, TYPE_BOOL), ('"name"', "name", TYPE_STRING)],
)
def test_literal_typing(source, value, typ):
    program = _lower(source)
    operation = program.operations[0]
    assert isinstance(operation, IRLiteral)
    assert operation.value == value
    assert operation.result.typ == typ
    assert program.result == operation.result


def test_ir_binding_shape_uses_canonical_slot_identity_only():
    program = _lower("a + a", bindings={"a": TYPE_FLOAT})
    bindings = _operations(program, IRBinding)
    assert tuple(field.name for field in dataclasses.fields(IRBinding)) == ("result", "depth", "binding_id")
    assert len(bindings) == 2
    assert bindings[0].binding_id == bindings[1].binding_id == _test_binding_id("a")
    assert bindings[0].result != bindings[1].result
    assert not hasattr(bindings[0], "name")
    assert not hasattr(bindings[0], "socket")


def test_distinct_source_bindings_receive_distinct_canonical_slots():
    program = _lower("a + b", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT})
    bindings = _operations(program, IRBinding)
    assert bindings[0].binding_id != bindings[1].binding_id


def test_runtime_binding_precedes_compile_time_constant():
    program = _lower("a", bindings={"a": TYPE_FLOAT}, consts={"a": 1})
    assert isinstance(program.operations[0], IRBinding)
    assert program.operations[0].binding_id == _test_binding_id("a")
    assert program.result.typ == TYPE_FLOAT


def test_supported_scalar_const_and_allowed_const_lower_to_literals():
    assert isinstance(_lower("a", consts={"a": 7}).operations[0], IRLiteral)
    pi = _lower("pi")
    assert isinstance(pi.operations[0], IRLiteral)
    assert pi.result.typ == TYPE_FLOAT


def test_reached_unknown_name_is_error_and_non_scalar_constants_are_owned():
    with pytest.raises(CompileError, match="Unknown name: unknown"):
        _lower("unknown")
    vector = _lower("v", consts={"v": (1, 2, 3)})
    assert isinstance(vector.operations[0], IRVectorLiteral)
    assert vector.result.typ == TYPE_VECTOR
    with pytest.raises(CompileError, match="Unsupported compile-time value in runtime expression"):
        _lower("bad", consts={"bad": object()})


def test_type_token_and_reserved_value_diagnostics_are_preserved():
    with pytest.raises(CompileError, match="Type token Float"):
        _lower("Float")
    with pytest.raises(CompileError, match="registered as DSL builtin"):
        _lower("foo", labels={"foo": "DSL builtin"})


@pytest.mark.parametrize(
    ("source", "bindings", "typ"),
    [
        ("a + b", {"a": TYPE_FLOAT, "b": TYPE_FLOAT}, TYPE_FLOAT),
        ("a + b", {"a": TYPE_INT, "b": TYPE_INT}, TYPE_INT),
        ("a + b", {"a": TYPE_VECTOR, "b": TYPE_VECTOR}, TYPE_VECTOR),
        ("v * a", {"v": TYPE_VECTOR, "a": TYPE_FLOAT}, TYPE_VECTOR),
        ("a * v", {"v": TYPE_VECTOR, "a": TYPE_FLOAT}, TYPE_VECTOR),
        ("v / a", {"v": TYPE_VECTOR, "a": TYPE_FLOAT}, TYPE_VECTOR),
    ],
)
def test_binary_result_types_match_current_backend(source, bindings, typ):
    program = _lower(source, bindings=bindings)
    operation = _operations(program, IRBinary)[-1]
    assert operation.result.typ == typ


def test_invalid_owned_binary_operation_is_compile_error():
    with pytest.raises(CompileError, match="Unsupported operation between BOOL and FLOAT") as caught:
        _lower("flag + a", bindings={"flag": TYPE_BOOL, "a": TYPE_FLOAT})
    assert type(caught.value) is CompileError


@pytest.mark.parametrize("typ", [TYPE_FLOAT, TYPE_MATERIAL, TYPE_OBJECT, TYPE_GEOMETRY, TYPE_BUNDLE, TYPE_STRING])
def test_unary_plus_is_structural_identity_for_owned_runtime_values(typ):
    program = _lower("+a", bindings={"a": typ})
    assert len(program.operations) == 1
    assert isinstance(program.operations[0], IRBinding)
    assert program.result is program.operations[0].result
    assert not any(isinstance(operation, IRUnary) and operation.op == "+" for operation in program.operations)


def test_unary_minus_and_not_types():
    assert _lower("-a", bindings={"a": TYPE_FLOAT}).result.typ == TYPE_FLOAT
    assert _lower("-v", bindings={"v": TYPE_VECTOR}).result.typ == TYPE_VECTOR
    assert _lower("not flag", bindings={"flag": TYPE_BOOL}).result.typ == TYPE_BOOL
    with pytest.raises(CompileError, match="not expects Bool"):
        _lower("not a", bindings={"a": TYPE_FLOAT})


def test_boolop_emits_pairwise_operations_and_preserves_validation_order():
    program = _lower("a and b and c", bindings={"a": TYPE_BOOL, "b": TYPE_BOOL, "c": TYPE_BOOL})
    bool_ops = _operations(program, IRBoolBinary)
    assert len(bool_ops) == 2
    assert all(operation.op == "AND" for operation in bool_ops)
    assert all(operation.depth == 0 for operation in bool_ops)
    assert bool_ops[1].left == bool_ops[0].result
    assert program.result == bool_ops[1].result

    with pytest.raises(CompileError, match="Boolean operations expect Bool values"):
        _lower("True and 1 and (True + 1)")
    with pytest.raises(CompileError, match="Boolean operations expect Bool values"):
        _lower("True and 1 and legacy_call()", backend_helpers={"legacy_call"})


def test_comparison_chain_emits_explicit_compare_and_and_values():
    program = _lower("a < b <= c", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT, "c": TYPE_FLOAT})
    compares = _operations(program, IRCompare)
    bool_ops = _operations(program, IRBoolBinary)
    assert [operation.op for operation in compares] == ["LESS_THAN", "LESS_EQUAL"]
    assert len(bool_ops) == 1 and bool_ops[0].op == "AND"
    assert bool_ops[0].left == compares[0].result
    assert bool_ops[0].right == compares[1].result
    assert program.result == bool_ops[0].result

    assert _operations(_lower("a == b", bindings={"a": TYPE_BOOL, "b": TYPE_BOOL}), IRCompare)
    assert _operations(_lower("a == b", bindings={"a": TYPE_VECTOR, "b": TYPE_VECTOR}), IRCompare)
    with pytest.raises(CompileError, match="Comparison inputs must both be numeric"):
        _lower("a == b", bindings={"a": TYPE_BOOL, "b": TYPE_VECTOR})


def test_comparison_chain_duplicates_middle_expression_values_and_operations():
    program = _lower("a < b * 2 < c", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT, "c": TYPE_FLOAT})
    multiplies = [operation for operation in _operations(program, IRBinary) if operation.op == "MULTIPLY"]
    compares = _operations(program, IRCompare)
    bool_ops = _operations(program, IRBoolBinary)
    assert len(multiplies) == 2
    assert multiplies[0].result.id != multiplies[1].result.id
    assert multiplies[0].depth == multiplies[1].depth == 1
    assert len(compares) == 2 and all(operation.depth == 0 for operation in compares)
    assert len(bool_ops) == 1 and bool_ops[0].depth == 0 and bool_ops[0].op == "AND"


@pytest.mark.parametrize("typ", [TYPE_FLOAT, TYPE_INT, TYPE_VECTOR, TYPE_BOOL, TYPE_GEOMETRY, TYPE_STRING, TYPE_BUNDLE])
def test_conditional_supported_backend_types_are_owned(typ):
    program = _lower("a if flag else b", bindings={"flag": TYPE_BOOL, "a": typ, "b": typ})
    conditional = program.operations[-1]
    assert isinstance(conditional, IRConditional)
    assert conditional.result.typ == typ


def test_conditional_validation_and_backend_ownership_order():
    with pytest.raises(CompileError, match="cond must be Bool"):
        _lower("a if cond else b", bindings={"cond": TYPE_FLOAT, "a": TYPE_FLOAT, "b": TYPE_FLOAT})
    with pytest.raises(CompileError, match="same type"):
        _lower("a if flag else b", bindings={"flag": TYPE_BOOL, "a": TYPE_FLOAT, "b": TYPE_VECTOR})
    with pytest.raises(CompileError, match=r"select\(\) result type is not supported"):
        _lower("a if flag else b", bindings={"flag": TYPE_BOOL, "a": TYPE_MATERIAL, "b": TYPE_MATERIAL})
    with pytest.raises(CompileError, match=r"select\(\) result type is not supported"):
        _lower("a if flag else b", bindings={"flag": TYPE_BOOL, "a": TYPE_OBJECT, "b": TYPE_OBJECT})
    with pytest.raises(CompileError, match="cond must be Bool"):
        _lower("a if cond else b", bindings={"cond": TYPE_FLOAT, "a": TYPE_MATERIAL, "b": TYPE_MATERIAL})


def test_ir_operations_store_no_ast_or_backend_objects():
    from NodeForge.blender.values import Value

    program = _lower("(a + 1) if flag else v.x", bindings={"a": TYPE_FLOAT, "flag": TYPE_BOOL, "v": TYPE_VECTOR})
    forbidden = (ast.AST, Value)
    for operation in program.operations:
        for field in dataclasses.fields(operation):
            value = getattr(operation, field.name)
            assert not isinstance(value, forbidden)
            assert field.name not in {"socket", "node", "group", "compiler", "comp"}


def test_ir_emitter_consumes_analyzed_operation_facts_without_renormalizing_ast():
    from types import MappingProxyType, SimpleNamespace
    from NodeForge.semantic.analysis import ExpressionAnalysis, ExpressionFact

    expr = _expr("a < b")
    analysis = analyze_expression(expr, _environment(bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT}))
    facts = dict(analysis.facts)
    facts[expr] = ExpressionFact(RuntimeResultShape(TYPE_BOOL), compare_operations=("GREATER_THAN",))
    rewritten = ExpressionAnalysis(expr, MappingProxyType(facts))
    program = lower_analyzed_expression(expr, rewritten)
    compare = _operations(program, IRCompare)[0]
    assert compare.op == "GREATER_THAN"


def test_ir_emitter_rejects_invalid_analysis_root_and_compare_fact_shape():
    from types import MappingProxyType, SimpleNamespace
    from NodeForge.semantic.analysis import ExpressionAnalysis, ExpressionFact

    expr = _expr("a < b")
    other = _expr("a < b")
    analysis = analyze_expression(expr, _environment(bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT}))
    with pytest.raises(CompileError, match="invalid Semantic IR expression analysis"):
        lower_analyzed_expression(other, analysis)

    facts = dict(analysis.facts)
    facts[expr] = ExpressionFact(RuntimeResultShape(TYPE_BOOL), compare_operations=())
    malformed = ExpressionAnalysis(expr, MappingProxyType(facts))
    with pytest.raises(CompileError, match="comparison semantic operation count mismatch"):
        lower_analyzed_expression(expr, malformed)


def test_control_flow_ir_records_are_frozen_and_validate_local_structure_only():
    """Structured control-flow records reject malformed self-contained contracts."""
    cond = _literal_program(TYPE_BOOL, True)
    body = IRBody((IRDiscardExpression(_literal_program(TYPE_FLOAT, 1.0)),))
    merge = IRBranchMerge(BindingId("scope", 1), "x", TYPE_FLOAT)
    branch = IRIf(cond, body, body, (merge,))
    with pytest.raises(dataclasses.FrozenInstanceError):
        branch.merges = ()
    with pytest.raises(TypeError, match="Bool"):
        IRIf(_literal_program(TYPE_FLOAT, 1.0), body, body, ())
    with pytest.raises(ValueError, match="BindingIds"):
        IRIf(cond, body, body, (merge, merge))
    with pytest.raises(ValueError, match="source names"):
        IRIf(cond, body, body, (merge, IRBranchMerge(BindingId("scope", 2), "x", TYPE_FLOAT)))
    assert not hasattr(branch, "merge_policy")
    assert [field.name for field in dataclasses.fields(merge)] == ["binding_id", "source_name", "typ"]
    assert not hasattr(merge, "false_coerce_to")
    assert not hasattr(merge, "true_coerce_to")


def test_repeat_ir_accepts_sole_nonpublishing_state_and_rejects_local_collisions():
    """Repeat eligibility depends on physical carried state, not exit publication policy."""
    state_id = BindingId("scope", 1)
    iteration_id = BindingId("scope", 2)
    state = IRRepeatState(state_id, "i", TYPE_INT, False)
    body = IRBody((IRDiscardExpression(_literal_program(TYPE_FLOAT, 1.0)),))
    repeat = IRRepeat(_literal_program(TYPE_INT, 2), iteration_id, "j", (state,), body)
    assert repeat.states == (state,)
    assert [field.name for field in dataclasses.fields(state)] == [
        "binding_id",
        "source_name",
        "typ",
        "publish_to_parent",
    ]
    assert repeat.states[0].typ is TYPE_INT
    assert repeat.states[0].publish_to_parent is False
    assert not hasattr(repeat.states[0], "input_type")
    assert not hasattr(repeat.states[0], "output_type")
    with pytest.raises(TypeError, match="publish_to_parent"):
        IRRepeatState(state_id, "i", TYPE_INT, 0)
    with pytest.raises(TypeError, match="unsupported Repeat state type"):
        IRRepeatState(state_id, "i", TYPE_STRING, True)
    with pytest.raises(ValueError, match="BindingId"):
        IRRepeat(_literal_program(TYPE_INT, 2), state_id, "j", (state,), body)
    with pytest.raises(TypeError, match="at least one"):
        IRRepeat(_literal_program(TYPE_INT, 2), iteration_id, "j", (), body)
    with pytest.raises(TypeError, match="Int"):
        IRRepeat(_literal_program(TYPE_FLOAT, 2.0), iteration_id, "j", (state,), body)


@pytest.mark.parametrize(
    "typ",
    [TYPE_GEOMETRY, TYPE_VECTOR, TYPE_FLOAT, TYPE_INT, TYPE_BOOL, TYPE_BUNDLE],
)
def test_repeat_state_accepts_existing_supported_exact_types(typ):
    state = IRRepeatState(BindingId("scope", 1), "state", typ, True)
    assert state.typ is typ


def test_repeat_states_preserve_tuple_order_as_the_single_ordering_authority():
    """Repeat carried-state order is the immutable IRRepeat.states sequence order."""
    first = IRRepeatState(BindingId("scope", 1), "first", TYPE_INT, True)
    second = IRRepeatState(BindingId("scope", 2), "second", TYPE_FLOAT, True)
    body = IRBody((IRDiscardExpression(_literal_program(TYPE_FLOAT, 1.0)),))

    repeat = IRRepeat(
        _literal_program(TYPE_INT, 2),
        BindingId("scope", 3),
        "i",
        (second, first),
        body,
    )

    assert repeat.states == (second, first)


def test_obsolete_structural_array_fallback_markers_are_retired():
    """Removed structural-array fallback categories do not reappear as production mechanisms."""
    root = Path(__file__).resolve().parents[2]
    obsolete = {
        "workflow/compiler.py": ("COMPILE_TIME_STATE_LEGACY_STRUCTURAL_COMPAT", "STRUCTURAL_ARRAYS_LEGACY_STRUCTURAL_COMPAT"),
        **{
            str(path.relative_to(root)): (
                "CONTROL_FLOW_IR_BODY_REMAINING_FALLBACK",
                "CONTROL_FLOW_IR_NESTED_ATOMIC_FALLBACK",
            )
            for path in sorted((root / "semantic/body").rglob("*.py"))
        },
        "semantic/residualization.py": ("STRUCTURAL_ARRAYS_GEOMETRY_BUILDER_LOOP_COMPAT",),
    }
    for relative, marker_names in obsolete.items():
        source = (root / relative).read_text(encoding="utf-8")
        for marker in marker_names:
            assert marker not in source, (relative, marker)


def test_blender_lowering_context_is_minimal_immutable_and_compiler_independent():
    from dataclasses import FrozenInstanceError, fields
    from NodeForge.blender import ir_lowering as backend
    from NodeForge.blender.values import Value

    value = Value(object(), TYPE_FLOAT)
    source_bindings = {_test_binding_id("a"): value}
    context = backend.BlenderIRLoweringContext(object(), source_bindings)
    assert tuple(field.name for field in fields(context)) == (
        "group",
        "runtime_bindings",
        "group_context_values",
        "source_callable_session",
        "function_materializer",
        "function_materialization_context",
        "helper_namespace",
        "extension_registry",
        "generated_resource_transaction",
        "layout_origin",
        "root_input_endpoint",
        "input_intents",
        "class_projections",
    )
    assert context.class_projections == {}
    assert context.class_projections is not backend.BlenderIRLoweringContext(object(), {}).class_projections
    assert context.runtime_bindings[_test_binding_id("a")] is value
    source_bindings[_test_binding_id("a")] = Value(object(), TYPE_VECTOR)
    assert context.runtime_bindings[_test_binding_id("a")] is value
    with pytest.raises(TypeError):
        context.runtime_bindings[_test_binding_id("b")] = value
    with pytest.raises(FrozenInstanceError):
        context.group = object()

    source = (Path(__file__).resolve().parents[2] / "blender/ir_lowering.py").read_text(encoding="utf-8")
    assert "comp." not in source
    assert "from .compiler import" not in source
    assert "import compiler" not in source
    assert "expression_compiler" not in source
    assert "semantic_analysis" not in source
    assert "import ast" not in source


def test_backend_materialization_state_is_per_lowering_call():
    from NodeForge.blender import ir_lowering as backend
    from NodeForge.blender.values import Value

    first = Value(object(), TYPE_FLOAT)
    second = Value(object(), TYPE_FLOAT)
    program = _lower("a", bindings={"a": TYPE_FLOAT})
    assert backend.lower_expression(_backend_context(backend, {_test_binding_id("a"): first}), program) is first
    assert backend.lower_expression(_backend_context(backend, {_test_binding_id("a"): second}), program) is second


def test_backend_binding_bridge_and_invariant_drift():
    from NodeForge.blender.ir_lowering import lower_expression
    from NodeForge.blender.values import Value

    socket = object()
    value = Value(socket, TYPE_FLOAT)
    from NodeForge.blender import ir_lowering as backend

    context = _backend_context(backend, {_test_binding_id("a"): value}, group=None)
    program = _lower("a", bindings={"a": TYPE_FLOAT})
    assert lower_expression(context, program) is value

    drifted = _backend_context(backend, {_test_binding_id("a"): Value(socket, TYPE_VECTOR)}, group=None)
    with pytest.raises(CompileError, match="changed type"):
        lower_expression(drifted, program)
    missing = _backend_context(backend, {}, group=None)
    with pytest.raises(CompileError, match="no backend operand"):
        lower_expression(missing, program)


def test_backend_executes_program_order_and_applies_nonzero_base_depth(monkeypatch):
    from NodeForge.blender import ir_lowering as backend
    from NodeForge.blender.values import Value

    calls = []
    context = _backend_context(backend, _backend_bindings({"a": Value(object(), TYPE_FLOAT)}))

    def fake_value(group, value, x=0, y=0):
        calls.append(("value", value, x, y))
        return Value(object(), TYPE_FLOAT)

    def fake_int_value(group, value, x=0, y=0):
        calls.append(("int_value", value, x, y))
        return Value(object(), TYPE_INT)

    def fake_math(group, operation, args, x=0, y=0):
        calls.append(("math", operation, x, y))
        return Value(object(), TYPE_FLOAT)

    monkeypatch.setattr(node_factories, "_value", fake_value)
    monkeypatch.setattr(node_factories, "_int_value", fake_int_value)
    monkeypatch.setattr(backend, "_math", fake_math)

    result = backend.lower_expression(context, _lower("a * 2", bindings={"a": TYPE_FLOAT}), base_depth=3)
    assert result.typ == TYPE_FLOAT
    assert calls == [("math", "MULTIPLY", 720, -270)]


def test_backend_missing_operand_is_controlled_internal_error():
    from NodeForge.blender import ir_lowering as backend

    missing = IRValue(99, TYPE_FLOAT)
    result = IRValue(0, TYPE_FLOAT)
    program = IRProgram((IRUnary(result, 0, "+", missing),), result)
    context = _backend_context(backend)
    with pytest.raises(InternalCompilerError, match="used before materialization"):
        backend.lower_expression(context, program)


def test_backend_unary_identity_and_current_node_policy_without_blender(monkeypatch):
    from NodeForge.blender import ir_lowering as backend
    from NodeForge.blender.values import Value

    calls = []
    bindings = {
        "a": Value(object(), TYPE_FLOAT),
        "v": Value(object(), TYPE_VECTOR),
        "flag": Value(object(), TYPE_BOOL),
    }
    context = _backend_context(backend, _backend_bindings(bindings))

    def fake_value(group, value, x=0, y=0):
        calls.append(("value", value, x, y))
        return Value(object(), TYPE_FLOAT)

    def fake_math(group, operation, args, x=0, y=0):
        calls.append(("math", operation, x, y))
        return Value(object(), TYPE_FLOAT)

    def fake_vector_math(group, operation, args, out_type=TYPE_VECTOR, x=0, y=0):
        calls.append(("vector_math", operation, x, y))
        return Value(object(), out_type)

    def fake_boolean_math(group, operation, args, x=0, y=0):
        calls.append(("boolean_math", operation, x, y))
        return Value(object(), TYPE_BOOL)

    monkeypatch.setattr(node_factories, "_value", fake_value)
    monkeypatch.setattr(backend, "_math", fake_math)
    monkeypatch.setattr(backend, "_vector_math", fake_vector_math)
    monkeypatch.setattr(backend, "_boolean_math", fake_boolean_math)

    plus = backend.lower_expression(context, _lower("+a", bindings={"a": TYPE_FLOAT}), base_depth=1)
    assert plus is bindings["a"]
    assert calls == []

    backend.lower_expression(context, _lower("-a", bindings={"a": TYPE_FLOAT}), base_depth=1)
    backend.lower_expression(context, _lower("-v", bindings={"v": TYPE_VECTOR}), base_depth=1)
    backend.lower_expression(context, _lower("not flag", bindings={"flag": TYPE_BOOL}), base_depth=1)
    assert not [row for row in calls if row[0] == "value"]  # constants use native operation input defaults
    assert ("math", "SUBTRACT", 240, -90) in calls
    assert not [row for row in calls if row[0] == "value"]
    assert ("vector_math", "SCALE", 240, -90) in calls
    assert ("boolean_math", "NOT", 240, -90) in calls


def test_backend_comparison_chain_executes_explicit_duplicate_operations(monkeypatch):
    from NodeForge.blender import ir_lowering as backend
    from NodeForge.blender.values import Value

    calls = []
    context = _backend_context(backend, _backend_bindings({
        "a": Value(object(), TYPE_FLOAT),
        "b": Value(object(), TYPE_FLOAT),
        "c": Value(object(), TYPE_FLOAT),
    }))

    def fake_value(group, value, x=0, y=0):
        calls.append(("value", value, x, y))
        return Value(object(), TYPE_FLOAT)

    def fake_int_value(group, value, x=0, y=0):
        calls.append(("int_value", value, x, y))
        return Value(object(), TYPE_INT)

    def fake_math(group, operation, args, x=0, y=0):
        calls.append(("math", operation, x, y))
        return Value(object(), TYPE_FLOAT)

    def fake_compare(group, operation, left, right, x=0, y=0):
        calls.append(("compare", operation, x, y))
        return Value(object(), TYPE_BOOL)

    def fake_boolean_math(group, operation, args, x=0, y=0):
        calls.append(("boolean_math", operation, x, y))
        return Value(object(), TYPE_BOOL)

    monkeypatch.setattr(node_factories, "_value", fake_value)
    monkeypatch.setattr(node_factories, "_int_value", fake_int_value)
    monkeypatch.setattr(backend, "_math", fake_math)
    monkeypatch.setattr(backend, "_compare", fake_compare)
    monkeypatch.setattr(backend, "_boolean_math", fake_boolean_math)

    program = _lower("a < b * 2 < c", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT, "c": TYPE_FLOAT})
    result = backend.lower_expression(context, program, base_depth=1)
    assert result.typ == TYPE_BOOL
    assert calls.count(("math", "MULTIPLY", 480, -180)) == 2
    assert calls.count(("compare", "LESS_THAN", 240, -90)) == 2
    assert calls.count(("boolean_math", "AND", 240, -90)) == 1


def test_backend_result_type_drift_is_controlled_internal_error(monkeypatch):
    from NodeForge.blender import ir_lowering as backend
    from NodeForge.blender.values import Value

    context = _backend_context(backend, _backend_bindings({"a": Value(object(), TYPE_FLOAT)}))

    def fake_value(group, value, x=0, y=0):
        return Value(object(), TYPE_FLOAT)

    def fake_int_value(group, value, x=0, y=0):
        return Value(object(), TYPE_INT)

    def fake_math(group, operation, args, x=0, y=0):
        return Value(object(), TYPE_VECTOR)

    monkeypatch.setattr(node_factories, "_value", fake_value)
    monkeypatch.setattr(node_factories, "_int_value", fake_int_value)
    monkeypatch.setattr(backend, "_math", fake_math)

    with pytest.raises(CompileError, match="expected type FLOAT, got VECTOR"):
        backend.lower_expression(context, _lower("a + 1", bindings={"a": TYPE_FLOAT}))


def test_backend_vector_conditional_component_and_boolean_primitives_without_blender(monkeypatch):
    from NodeForge.blender import ir_lowering as backend
    from NodeForge.blender.values import Value

    calls = []
    context = _backend_context(backend, _backend_bindings({
        "v": Value(object(), TYPE_VECTOR),
        "a": Value(object(), TYPE_FLOAT),
        "flag": Value(object(), TYPE_BOOL),
        "other": Value(object(), TYPE_FLOAT),
    }))

    def fake_value(group, value, x=0, y=0):
        calls.append(("value", value, x, y))
        return Value(object(), TYPE_FLOAT)

    def fake_math(group, operation, args, x=0, y=0):
        calls.append(("math", operation, x, y))
        return Value(object(), TYPE_FLOAT)

    def fake_vector_math(group, operation, args, out_type=TYPE_VECTOR, x=0, y=0):
        calls.append(("vector_math", operation, x, y))
        return Value(object(), out_type)

    def fake_boolean_math(group, operation, args, x=0, y=0):
        calls.append(("boolean_math", operation, x, y))
        return Value(object(), TYPE_BOOL)

    def fake_compare(group, operation, left, right, x=0, y=0):
        calls.append(("compare", operation, x, y))
        return Value(object(), TYPE_BOOL)

    def fake_switch(group, condition, false_value, true_value, x=0, y=0):
        calls.append(("switch", x, y))
        return Value(object(), true_value.typ)

    def fake_separate_xyz(group, value, component, x=0, y=0):
        calls.append(("component", component, x, y))
        return Value(object(), TYPE_FLOAT)

    monkeypatch.setattr(node_factories, "_value", fake_value)
    monkeypatch.setattr(backend, "_math", fake_math)
    monkeypatch.setattr(backend, "_vector_math", fake_vector_math)
    monkeypatch.setattr(backend, "_boolean_math", fake_boolean_math)
    monkeypatch.setattr(backend, "_compare", fake_compare)
    monkeypatch.setattr(backend, "_switch", fake_switch)
    monkeypatch.setattr(backend, "_separate_xyz", fake_separate_xyz)

    assert backend.lower_expression(context, _lower("v / a", bindings={"v": TYPE_VECTOR, "a": TYPE_FLOAT})).typ == TYPE_VECTOR
    assert ("math", "DIVIDE", 0, 0) in calls
    assert ("vector_math", "SCALE", 0, 0) in calls

    calls.clear()
    conditional = _lower(
        "a if flag else other",
        bindings={"a": TYPE_FLOAT, "flag": TYPE_BOOL, "other": TYPE_FLOAT},
    )
    assert backend.lower_expression(context, conditional).typ == TYPE_FLOAT
    assert calls == [("switch", 0, 0)]

    calls.clear()
    assert backend.lower_expression(context, _lower("v.z", bindings={"v": TYPE_VECTOR})).typ == TYPE_FLOAT
    assert calls == [("component", "z", 0, 0)]

    calls.clear()
    bool_program = _lower("flag and True", bindings={"flag": TYPE_BOOL})
    assert backend.lower_expression(context, bool_program).typ == TYPE_BOOL
    assert calls[-1] == ("boolean_math", "AND", 0, 0)


def test_resolved_environment_does_not_enter_semantic_ir_materialization_records():
    """Session selection stays upstream of reusable-call Semantic IR values."""
    assert "resolved_environment" not in {
        field.name for field in dataclasses.fields(IRFunctionMaterialization)
    }


def test_raw_named_output_selection_preserves_attribute_and_string_subscript_diagnostics():
    """Structural raw outputs accept only declared attributes or compile-time non-empty string keys."""
    with pytest.raises(CompileError, match="Unknown named result 'Y'"):
        _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float}).Y')
    with pytest.raises(CompileError, match="Unknown named result 'Y'"):
        _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float})["Y"]')
    with pytest.raises(CompileError, match="compile-time string key"):
        _lower(
            'node("ShaderNodeSeparateXYZ", outputs={"X": Float})[key]',
            bindings={"key": TYPE_STRING},
        )
    with pytest.raises(CompileError, match="non-empty string key"):
        _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float})[1]')
    with pytest.raises(CompileError, match="non-empty string key"):
        _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float})[""]')


@pytest.mark.parametrize('missing', ['root', 'operand'])
def test_ir_emitter_reports_missing_facts_without_reanalyzing(missing):
    """An incomplete analysis fails at the reached occurrence and retains acceptance identity."""
    from NodeForge.semantic.analysis import ExpressionAnalysis

    expr = _expr('a + 1')
    analysis = analyze_expression(expr, _environment(bindings={'a': TYPE_FLOAT}))
    absent = expr if missing == 'root' else expr.left
    facts = dict(analysis.facts)
    del facts[absent]
    seed = _expr('unrelated')
    accepted = {seed}
    with pytest.raises(InternalCompilerError, match=f'missing semantic fact for {type(absent).__name__}'):
        lower_analyzed_expression(expr, dataclasses.replace(analysis, facts=MappingProxyType(facts)),
                                  accepted_nodes=accepted)
    assert seed in accepted and expr in accepted and absent in accepted
    assert expr.right not in accepted
    assert isinstance(analysis, ExpressionAnalysis)


def test_ir_emitter_rejects_an_unhandled_analyzed_expression():
    """Unknown forms cannot silently emit their child expressions through a generic visitor."""
    from NodeForge.semantic.analysis import ExpressionAnalysis, ExpressionFact

    expr = _expr('{1}')
    analysis = ExpressionAnalysis(expr, MappingProxyType({expr: ExpressionFact(RuntimeResultShape(TYPE_INT))}))
    with pytest.raises(InternalCompilerError, match='Set has no IR emitter'):
        lower_analyzed_expression(expr, analysis)
