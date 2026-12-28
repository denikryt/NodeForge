"""Structural arrays, tuple and named results, and Object projections."""

import ast
import dataclasses
from types import MappingProxyType
import pytest
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.constants import (
    TYPE_BOOL,
    TYPE_FLOAT,
    TYPE_GEOMETRY,
    TYPE_INT,
    TYPE_OBJECT,
    TYPE_STRING,
    TYPE_VECTOR,
)
from NodeForge.core.errors import CompileError
from NodeForge.blender.values import Value
from NodeForge.semantic.ir import (
    IRArray,
    IRCall,
    IRNamedOutputs,
    IRTuple,
    IRBinding,
    IRObjectProperty,
    IRUnary,
    IRValue,
    IRVectorComponent,
)
from NodeForge.semantic.analysis import (
    RuntimeBindingSymbol,
    SemanticConstant,
    SemanticEnvironment,
    analyze_expression,
    build_semantic_constant_snapshot,
)
from NodeForge.semantic.values import (
    ArrayResultShape,
    ObjectSemanticSnapshot,
    RuntimeResultShape,
    StructuralArrayId,
    StructuralArrayRef,
    StructuralArraySnapshot,
    StructuralArrayState,
    StructuralRuntimeLeaf,
)
from NodeForge.semantic.lowering import lower_analyzed_expression
from semantic_ir_fixture import (
    _empty_callable_environment,
    _environment,
    _expr,
    _lower,
    _operations,
    _sample_index_untyped_socket_compatibility as _sample_index_untyped_socket_compatibility,
    _test_binding_id,
)


pytestmark = pytest.mark.unit


def test_vector_component_and_object_property_semantics_are_owned():
    program = _lower("v.x", bindings={"v": TYPE_VECTOR})
    component = program.operations[-1]
    assert isinstance(component, IRVectorComponent)
    assert component.value == program.operations[0].result
    assert component.result.typ == TYPE_FLOAT
    with pytest.raises(CompileError, match="only be used on Vector"):
        _lower("a.x", bindings={"a": TYPE_FLOAT})
    obj = _lower("obj.location", bindings={"obj": TYPE_OBJECT})
    prop = obj.operations[-1]
    assert isinstance(prop, IRObjectProperty)
    assert prop.property_name == "location"
    assert prop.result.typ == TYPE_VECTOR
    with pytest.raises(CompileError, match="Object values support only"):
        _lower("obj.x", bindings={"obj": TYPE_OBJECT})


def test_object_info_is_frontend_state_effect_without_backend_call_ir():
    expr = _expr('obj.info(transform_space="RELATIVE", as_instance=False)')
    analysis = analyze_expression(expr, _environment(bindings={"obj": TYPE_OBJECT}))
    program = lower_analyzed_expression(expr, analysis)

    assert not _operations(program, IRCall)
    assert len(program.operations) == 1
    assert isinstance(program.operations[0], IRBinding)
    assert program.result == program.operations[0].result
    state = analysis.object_semantics.states[analysis.facts[analysis.root].result_shape.object_id]
    assert state.transform_space == "RELATIVE"
    assert state.as_instance is False


def test_raw_named_outputs_remain_structural_for_one_or_many_members():
    one = _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float})')
    assert isinstance(one.result, IRNamedOutputs)
    assert tuple(name for name, _ in one.result.items) == ("X",)
    assert len(_operations(one, IRCall)) == 1

    attr = _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float}).X')
    sub = _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float})["X"]')
    assert not isinstance(attr.result, IRNamedOutputs)
    assert attr.result.typ == TYPE_FLOAT
    assert sub.result.typ == TYPE_FLOAT
    assert len(_operations(attr, IRCall)) == len(_operations(sub, IRCall)) == 1


def test_capture_attribute_call_result_is_structural_tuple_until_selected():
    tuple_program = _lower("capture_attribute(geo, value)", bindings={"geo": TYPE_GEOMETRY, "value": TYPE_VECTOR})
    assert isinstance(tuple_program.result, IRTuple)
    assert tuple(value.typ for value in tuple_program.result.items) == (TYPE_GEOMETRY, TYPE_VECTOR)
    selected = _lower("capture_attribute(geo, value)[1]", bindings={"geo": TYPE_GEOMETRY, "value": TYPE_VECTOR})
    assert selected.result.typ == TYPE_VECTOR


@pytest.mark.parametrize("source", ["builder.geometry", "raw_result[0]", "tuple_result[0]", "items[0]"])
def test_unknown_structural_names_are_direct_semantic_errors(source):
    with pytest.raises(CompileError, match="Unknown name"):
        _lower(source)


def test_complete_expression_result_shapes_and_arrays_are_immutable():
    runtime = RuntimeResultShape(TYPE_FLOAT)
    array = ArrayResultShape((runtime, ArrayResultShape(())))
    with pytest.raises(dataclasses.FrozenInstanceError):
        runtime.typ = TYPE_VECTOR
    with pytest.raises(dataclasses.FrozenInstanceError):
        array.items = ()
    program = _lower("[a, b]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT})
    assert isinstance(program.result, IRArray)
    assert [type(op) for op in program.operations] == [IRBinding, IRBinding]
    assert [op.depth for op in program.operations] == [1, 1]
    tuple_program = _lower("(a, b)", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT})
    assert isinstance(tuple_program.result, IRArray)
    assert tuple_program.result == program.result


def test_array_subscript_is_structural_and_eager_with_negative_indexing():
    program = _lower("[[a, b], c][0][1]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT, "c": TYPE_FLOAT})
    assert [type(op) for op in program.operations] == [IRBinding, IRBinding, IRBinding]
    assert program.result == program.operations[1].result
    negative = _lower("(a, b)[-1]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT})
    assert negative.result == negative.operations[1].result
    with pytest.raises(CompileError, match="array index out of range"):
        _lower("[a, b][3]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT})


def test_unary_plus_is_structural_identity_for_arrays_and_named_constant_arrays():
    program = _lower("(+[a, b])[0]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT})
    assert program.result == program.operations[0].result
    assert len(program.operations) == 2
    assert not _operations(program, IRUnary)
    tuple_program = _lower("(+(a, b))[-1]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT})
    assert tuple_program.result == tuple_program.operations[1].result
    const_program = _lower("+items", consts={"items": [1, [2, 3]]})
    assert isinstance(const_program.result, IRArray)
    assert all(op.depth == 1 for op in const_program.operations)


def test_semantic_constant_normalization_preserves_vector_coercion_and_nested_arrays():
    constants, detached = build_semantic_constant_snapshot(CompileTimeSnapshot({
        "flag": True,
        "number": 2,
        "text": "x",
        "vec": (1, 2, 3),
        "items": [1, [2, 3]],
    }))
    assert constants["flag"] == SemanticConstant("scalar", TYPE_BOOL, True)
    assert constants["number"] == SemanticConstant("scalar", TYPE_INT, 2)
    assert constants["text"] == SemanticConstant("scalar", TYPE_STRING, "x")
    assert constants["vec"].kind == "vector" and constants["vec"].value == (1.0, 2.0, 3.0)
    assert constants["items"].kind == "array"
    assert isinstance(detached["items"], list)
    assert isinstance(detached["items"][1], list)


def test_detached_const_eval_snapshot_preserves_list_tuple_semantics_and_ownership():
    original = {"xs": [1, 2], "nested": [[1], (2, [3])]}
    _, detached = build_semantic_constant_snapshot(CompileTimeSnapshot(original))
    assert isinstance(detached["xs"], list)
    assert isinstance(detached["nested"], list)
    assert isinstance(detached["nested"][1], tuple)
    assert isinstance(detached["nested"][1][1], list)
    original["nested"][0].append(9)
    assert detached["nested"][0] == [1]
    with pytest.raises(CompileError, match="array/vector indexing currently requires a compile-time integer index"):
        _lower("[a, b][xs == [1, 2]]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT}, consts={"xs": [1, 2]})
    assert _lower("[a, b, c][len(xs + [3]) - 1]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT, "c": TYPE_FLOAT}, consts={"xs": [1, 2]}).result.id == 2
    assert _lower("[a, b, c][len(xs + range(1)) - 1]", bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT, "c": TYPE_FLOAT}, consts={"xs": [1, 2]}).result.id == 2

    cyclic = [1]
    cyclic.append(cyclic)
    from NodeForge.semantic.consteval import _const_eval

    _, cyclic_detached = build_semantic_constant_snapshot(CompileTimeSnapshot({"xs": cyclic}))
    assert _const_eval(_expr("xs[1] == xs"), cyclic_detached) is True
    with pytest.raises(CompileError, match="array/vector indexing currently requires a compile-time integer index"):
        _lower(
            "[a, b][xs[1] == xs]",
            bindings={"a": TYPE_FLOAT, "b": TYPE_FLOAT},
            consts={"xs": cyclic},
        )


def test_vector_subscript_normalizes_to_existing_component_ir():
    for source, component in [("v[0]", "x"), ("v[1]", "y"), ("v[2]", "z"), ("v[i]", "y")]:
        program = _lower(source, bindings={"v": TYPE_VECTOR}, consts={"i": 1})
        op = program.operations[-1]
        assert isinstance(op, IRVectorComponent)
        assert op.component == component
    with pytest.raises(CompileError, match="vector index must be 0, 1 or 2"):
        _lower("v[3]", bindings={"v": TYPE_VECTOR})


def test_object_properties_are_semantically_typed_and_calls_remain_fallback():
    expected = {
        "geometry": TYPE_GEOMETRY,
        "location": TYPE_VECTOR,
        "rotation": TYPE_VECTOR,
        "scale": TYPE_VECTOR,
    }
    for name, typ in expected.items():
        program = _lower(f"obj.{name}", bindings={"obj": TYPE_OBJECT})
        op = program.operations[-1]
        assert isinstance(op, IRObjectProperty)
        assert op.property_name == name
        assert op.result.typ == typ
    for source in ("obj.x", "obj.foo"):
        with pytest.raises(CompileError, match="Object values support only"):
            _lower(source, bindings={"obj": TYPE_OBJECT})
    info = _lower("obj.info()", bindings={"obj": TYPE_OBJECT})
    assert not _operations(info, IRCall)
    assert isinstance(info.operations[-1], IRBinding)


def test_ir_records_never_carry_mutable_lists_or_ast_backend_objects_after_completion():
    from NodeForge.blender.values import Value

    program = _lower("[v[0], obj.location]", bindings={"v": TYPE_VECTOR, "obj": TYPE_OBJECT})

    def visit(value):
        assert not isinstance(value, (ast.AST, Value, list))
        if dataclasses.is_dataclass(value):
            for field in dataclasses.fields(value):
                visit(getattr(value, field.name))
        elif isinstance(value, tuple):
            for item in value:
                visit(item)

    visit(program)


def test_stored_structural_array_lowers_recursively_to_irbinding_leaves():
    """Semantic lowering reconstructs stored arrays from BindingIds without backend values."""
    inner = StructuralArrayId(0)
    outer = StructuralArrayId(1)
    x_id = _test_binding_id("stored_x")
    y_id = _test_binding_id("stored_y")
    snapshot = StructuralArraySnapshot(
        {"items": outer},
        {
            inner: StructuralArrayState((StructuralRuntimeLeaf(y_id, TYPE_VECTOR),)),
            outer: StructuralArrayState((
                StructuralRuntimeLeaf(x_id, TYPE_FLOAT),
                StructuralArrayRef(inner),
            )),
        },
    )
    expr = _expr("items")
    environment = SemanticEnvironment(
        MappingProxyType({
            "stored_x": RuntimeBindingSymbol(x_id, TYPE_FLOAT),
            "stored_y": RuntimeBindingSymbol(y_id, TYPE_VECTOR),
        }),
        MappingProxyType({}),
        MappingProxyType({}),
        MappingProxyType({}),
        callable_environment=_empty_callable_environment(),
        structural_arrays=snapshot,
        object_semantics=ObjectSemanticSnapshot({}, {}, 0),
    )
    analysis = analyze_expression(expr, environment)
    program = lower_analyzed_expression(expr, analysis)
    assert isinstance(program.result, IRArray)
    assert isinstance(program.result.items[0], IRValue)
    assert isinstance(program.result.items[1], IRArray)
    bindings = [operation for operation in program.operations if isinstance(operation, IRBinding)]
    assert [operation.binding_id for operation in bindings] == [x_id, y_id]


@pytest.mark.parametrize('recursive', [False, True], ids=['missing-state', 'recursive-state'])
def test_stored_array_emission_rejects_inconsistent_analyzed_state(recursive):
    """Emission validates reached array state even when supplied facts are malformed."""
    from NodeForge.core.errors import InternalCompilerError
    from NodeForge.semantic.analysis import ExpressionAnalysis, ExpressionFact

    expr = _expr('items[0]')
    array_id = StructuralArrayId(0)
    states = {array_id: StructuralArrayState((StructuralArrayRef(array_id),))} if recursive else {}
    snapshot = StructuralArraySnapshot({}, states)
    analysis = ExpressionAnalysis(
        expr, MappingProxyType({expr: ExpressionFact(ArrayResultShape(()), array_id=array_id)}),
        structural_arrays=snapshot,
    )
    error = CompileError if recursive else InternalCompilerError
    message = 'recursive structural arrays' if recursive else 'lowering references missing state'
    with pytest.raises(error, match=message):
        lower_analyzed_expression(expr, analysis)


def test_class_store_semantic_operation_precedes_name_dispatch():
    """An analyzed field store keeps operand order and AST identity ahead of name classification."""
    from NodeForge.core.class_types import ClassType
    from NodeForge.core.compiler_identities import ModuleId
    from NodeForge.semantic.analysis import ExpressionAnalysis, ExpressionFact
    from NodeForge.semantic.ir import IRClassStore, IRLiteral

    typ = ClassType(ModuleId('ROOT_TEXT', 'class-store-precedence'), 'Record')
    root = _expr('record')
    item = _expr('2.0')
    expr = _expr('synthetic_store')
    expr.root, expr.value, expr.path = root, item, ('value',)
    root_analysis = analyze_expression(root, _environment(bindings={'record': typ}))
    item_analysis = analyze_expression(item, _environment())
    facts = dict(root_analysis.facts) | dict(item_analysis.facts)
    facts[expr] = ExpressionFact(RuntimeResultShape(typ), operation='class_store', literal_value=TYPE_FLOAT)
    accepted = {root}
    program = lower_analyzed_expression(expr, ExpressionAnalysis(expr, MappingProxyType(facts)),
                                        accepted_nodes=accepted)
    assert [type(op) for op in program.operations] == [IRBinding, IRLiteral, IRClassStore]
    assert [(op.result.id, op.depth) for op in program.operations] == [(0, 1), (1, 1), (2, 0)]
    store = program.operations[-1]
    assert store.value is program.operations[0].result and store.item is program.operations[1].result
    assert store.path == ('value',) and store.leaf_type is TYPE_FLOAT
    assert accepted == {expr, root, item}
