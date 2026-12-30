"""Compile-time, persistent and structural body binding ownership."""

import ast
import pytest
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.core.compiler_identities import BindingId
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.semantic.values import StructuralRuntimeLeaf
from NodeForge.tests.unit.body_fixture import lower_test_body as lower_basic_body
from NodeForge.semantic.ir import (
    IRAssign,
    IRBindLeaves,
    IRFinalExpression,
    IRDiscardExpression,
    IRInputDeclaration,
    IROutput,
    IRPanelDeclaration,
    IRLiteral,
    IRValue,
)
from semantic_body_fixture import (
    _binding,
    _callables,
    _lower,
    _preprocessed_lower,
    _stmts,
)


def test_straight_line_rebinding_reuses_binding_id_and_later_reads_it():
    result = _lower("x = a\nx = x + 1\nreturn {'out': x}", bindings=dict([_binding("a", 0)]))
    first, second, output = result.body.statements
    assert isinstance(first, IRAssign)
    assert isinstance(second, IRAssign)
    assert isinstance(output, IROutput)
    assert first.binding_id == second.binding_id == BindingId("scope", 1)
    assert output.name == "out"
    assert isinstance(second.value.result, IRValue)


def test_const_state_is_detached_and_updated_without_mutating_input_mapping():
    initial = {"seed": 4}
    result = _lower("x = 2 + 3\nreturn {'out': x}", constants=initial)
    assert dict(result.final_compile_time.values)["x"] == 5
    assert initial == {"seed": 4}
    with pytest.raises(TypeError):
        result.final_compile_time.values["x"] = 9


def test_unknown_call_error_does_not_publish_speculative_compile_time_changes():
    """A direct semantic error cannot publish speculative compile-time bindings."""
    from NodeForge.semantic.compile_time import CompileTimeState

    committed = CompileTimeState({"c": 2})
    with pytest.raises(
        CompileError,
        match=r"Unsupported function: backend_helper",
    ):
        lower_basic_body(
            _stmts("c = 3\nx = 1\ny = backend_helper()\nx"),
            initial_runtime_bindings={},
            initial_compile_time=committed.snapshot(),
                reserved_name_labels={},
            callable_environment=_callables(),
            owner_scope="scope",
        )
    assert committed.get("c") == 2
    assert not committed.contains("x")


def test_semantic_body_exception_does_not_mutate_committed_compile_time_owner():
    """Semantic errors after speculative constant updates cannot publish compile-time state."""
    from NodeForge.semantic.compile_time import CompileTimeState

    committed = CompileTimeState({"c": 2})
    with pytest.raises(CompileError, match="Unknown name: missing"):
        lower_basic_body(
            _stmts("c = 3\nx = missing + 1"),
            initial_runtime_bindings={},
            initial_compile_time=committed.snapshot(),
                reserved_name_labels={},
            callable_environment=_callables(),
            owner_scope="scope",
        )
    assert committed.get("c") == 2


def test_rejected_semantic_body_does_not_mutate_inherited_compile_time_list():
    """A rejected compile-time-list promotion leaves the inherited list unchanged."""
    shared = [1]
    snapshot = CompileTimeSnapshot({"items": shared})
    with pytest.raises(
        CompileError,
        match=r"append\(\) cannot promote a compile-time list to a runtime structural array",
    ):
        lower_basic_body(
            _stmts("x = 2\nitems.append(x)"),
            initial_runtime_bindings={},
            initial_compile_time=snapshot,
                reserved_name_labels={},
            callable_environment=_callables(),
            owner_scope="scope",
        )
    assert snapshot.values["items"] is shared
    assert shared == [1]


def test_fixed_tuple_assignment_projection_and_unpack_use_one_leaf_binding_ir():
    """IRBody stores fixed tuple leaves by BindingId instead of TupleValue."""
    bindings = dict([_binding("geo", 0, NFType.GEOMETRY), _binding("value", 1, NFType.FLOAT)])
    stored = _lower(
        "pair = capture_attribute(geo, value)\nreturn {'Captured': pair[1]}",
        bindings=bindings,
    )
    from NodeForge.semantic.ir import IRBindLeaves, IROutput, IRBinding

    assert isinstance(stored.body.statements[0], IRBindLeaves)
    assert isinstance(stored.body.statements[1], IROutput)
    assert isinstance(stored.body.statements[1].value.operations[-1], IRBinding)

    unpacked = _lower(
        "a, b = capture_attribute(geo, value)\nreturn {'Captured': b}",
        bindings=bindings,
    )
    assert isinstance(unpacked.body.statements[0], IRBindLeaves)
    assert [binding.destination for binding in unpacked.body.statements[0].bindings] == [
        BindingId("scope", 2),
        BindingId("scope", 3),
    ]

    list_unpacked = _lower(
        "[a, b] = capture_attribute(geo, value)\nreturn {'Captured': b}",
        bindings=bindings,
    )
    assert isinstance(list_unpacked.body.statements[0], IRBindLeaves)


def test_fixed_named_outputs_are_stored_and_selected_without_legacy_structural_state():
    """Raw named outputs remain frontend structure across later statements."""
    from NodeForge.semantic.ir import IRBindLeaves, IROutput, IRBinding

    result = _lower(
        'parts = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Y": Float})\nreturn {\'X\': parts.X, \'Y\': parts[\'Y\']}'
    )
    assert isinstance(result.body.statements[0], IRBindLeaves)
    assert all(isinstance(statement, IROutput) for statement in result.body.statements[1:])
    assert all(isinstance(statement.value.operations[-1], IRBinding) for statement in result.body.statements[1:])


def test_named_outputs_do_not_unpack_positionally():
    with pytest.raises(CompileError, match="Cannot unpack scalar result into 2 names"):
        _lower('a, b = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Y": Float})')


def test_object_info_alias_configuration_is_frontend_owned_in_basic_body():
    """Aliases share one Object identity and explicit Object Info configuration."""
    from NodeForge.semantic.ir import IRAssign, IRDiscardExpression, IRObjectProperty, IROutput

    result = _lower(
        "obj = input(Object, name='Source')\nalias = obj\nobj.info(as_instance=False)\nreturn {'Geometry': alias.geometry}"
    )
    assert isinstance(result.body.statements[1], IRAssign)
    assert isinstance(result.body.statements[2], IRDiscardExpression)
    output = result.body.statements[3]
    assert isinstance(output, IROutput)
    prop = output.value.operations[-1]
    assert isinstance(prop, IRObjectProperty)
    assert prop.as_instance is False
    assert prop.transform_space == "ORIGINAL"


def test_object_identity_survives_unary_plus_and_array_projection_and_locks_info():
    """Zero-operation Object pass-throughs preserve the same semantic identity."""
    for alias_expr in ("+obj", "[obj][0]"):
        with pytest.raises(CompileError, match=r"Object\.info\(\) cannot be changed after Object Info has been resolved"):
            _lower(
                "obj = input(Object, name='Source')\n"
                f'alias = {alias_expr}\n'
                'geometry = alias.geometry\n'
                'obj.info(as_instance=False)\n'
                'return {"Geometry": geometry}'
            )


def test_object_reassignment_to_scalar_does_not_fail_on_stale_semantic_state():
    result = _lower(
        "obj = input(Object, name='Source')\nobj = 1.0\nreturn {'Value': obj}"
    )
    assert isinstance(result.body.statements[-1], IROutput)
    assert result.body.statements[-1].value.result.typ is NFType.FLOAT


def test_standalone_object_info_is_discard_not_automatic_output():
    from NodeForge.semantic.ir import IRDiscardExpression, IRFinalExpression

    result = _lower("obj = input(Object, name='Source')\nobj.info(as_instance=False)")
    assert isinstance(result.body.statements[-1], IRDiscardExpression)
    assert not any(isinstance(statement, IRFinalExpression) for statement in result.body.statements)


def test_temporary_object_info_statement_is_accepted_before_later_output():
    from NodeForge.semantic.ir import IRDiscardExpression, IROutput

    result = _lower(
        'node("GeometryNodeObjectInfo", output="Object", typ=Object).info(as_instance=False)\nreturn {\'Value\': 1.0}'
    )
    assert isinstance(result.body.statements[0], IRDiscardExpression)
    assert isinstance(result.body.statements[1], IROutput)


def test_structural_projection_binding_ids_are_stable_by_key_and_never_recycled():
    """Historical projection slots reuse only the same source/key and new keys stay monotonic."""
    from NodeForge.semantic.ir import IRBindLeaves

    bindings = dict([_binding("geo", 0, NFType.GEOMETRY), _binding("value", 1, NFType.FLOAT)])
    result = _lower(
        'parts = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Y": Float})\nparts = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Z": Float})\nparts = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Y": Float})\nreturn {\'Y\': parts.Y}',
        bindings=bindings,
    )
    bind_records = [statement for statement in result.body.statements if isinstance(statement, IRBindLeaves)]
    first_ids = [binding.destination for binding in bind_records[0].bindings]
    second_ids = [binding.destination for binding in bind_records[1].bindings]
    third_ids = [binding.destination for binding in bind_records[2].bindings]
    assert first_ids[0] == second_ids[0] == third_ids[0]
    assert third_ids[1] == first_ids[1]
    assert second_ids[1] not in first_ids
    assert second_ids[1].local_id > max(binding.local_id for binding in first_ids)


def test_ordinary_and_structural_ownership_are_mutually_exclusive_with_historical_reuse():
    """Rebinding a name across scalar/structural forms keeps separate stable slot identities."""
    from NodeForge.semantic.ir import IRAssign, IRBindLeaves

    result = _lower(
        'x = 1.0\nx = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Y": Float})\nx = 2.0\nreturn {\'Value\': x}'
    )
    first_assign = result.body.statements[0]
    structural = result.body.statements[1]
    second_assign = result.body.statements[2]
    assert isinstance(first_assign, IRAssign)
    assert isinstance(structural, IRBindLeaves)
    assert isinstance(second_assign, IRAssign)
    assert first_assign.binding_id == second_assign.binding_id
    assert first_assign.binding_id not in {binding.destination for binding in structural.bindings}


def test_tuple_unpack_clears_stale_compile_time_constants():
    bindings = dict([_binding("geo", 0, NFType.GEOMETRY), _binding("value", 1, NFType.FLOAT)])
    result = _lower(
        "a, b = capture_attribute(geo, value)\nreturn {'Value': b}",
        bindings=bindings,
        constants={"a": 10.0, "b": 20.0},
    )
    assert "a" not in result.final_compile_time.values
    assert "b" not in result.final_compile_time.values


def test_partial_object_info_configuration_merges_before_resolution():
    """Separate pre-resolution info calls update one shared Object state rather than resetting it."""
    from NodeForge.semantic.ir import IRObjectProperty

    result = _lower(
        'obj = input(Object, name=\'Source\')\nobj.info(transform_space="RELATIVE")\nobj.info(as_instance=False)\nreturn {\'Location\': obj.location}'
    )
    prop = result.body.statements[-1].value.operations[-1]
    assert isinstance(prop, IRObjectProperty)
    assert prop.transform_space == "RELATIVE"
    assert prop.as_instance is False


def test_rebinding_one_alias_does_not_change_surviving_object_alias_identity():
    result = _lower(
        "obj = input(Object, name='Source')\nalias = obj\nobj = 1.0\nreturn {'Geometry': alias.geometry}"
    )
    assert result.body.statements[-1].value.result.typ is NFType.GEOMETRY


def test_structural_object_leaves_preserve_independent_provenance():
    """Each Object leaf keeps its own semantic identity through stored named outputs."""
    result = _lower(
        'parts = node("GeometryNodeObjectInfo", outputs={"A": Object, "B": Object})\na = parts.A\nb = parts.B\nga = a.geometry\nb.info(as_instance=False)\nreturn {\'Geometry\': ga}'
    )
    from NodeForge.semantic.ir import IRDiscardExpression
    assert any(isinstance(statement, IRDiscardExpression) for statement in result.body.statements)


def test_stored_tuple_negative_index_selects_existing_leaf_binding():
    from NodeForge.semantic.ir import IRBindLeaves, IROutput, IRBinding

    bindings = dict([_binding("geo", 0, NFType.GEOMETRY), _binding("value", 1, NFType.FLOAT)])
    result = _lower(
        "pair = capture_attribute(geo, value)\nreturn {'Value': pair[-1]}",
        bindings=bindings,
    )
    stored = result.body.statements[0]
    output = result.body.statements[1]
    assert isinstance(stored, IRBindLeaves) and isinstance(output, IROutput)
    selected = output.value.operations[-1]
    assert isinstance(selected, IRBinding)
    assert selected.binding_id == stored.bindings[-1].destination


def test_structural_array_alias_append_reassignment_and_nested_identity_are_frontend_owned():
    """Array names share identity on alias, observe append, and detach on reassignment."""
    bindings = dict([_binding("x", 0), _binding("y", 1), _binding("z", 2)])
    result = _lower(
        "a = [x]\nb = a\nb.append(y)\nc = [a]\na = [z]\nold = c[0][1]\nnew = a[0]\nreturn {'out': old + new}",
        bindings=bindings,
    )
    arrays = result.final_structural_arrays
    assert arrays.bindings["a"] != arrays.bindings["b"]
    assert arrays.bindings["b"] == arrays.states[arrays.bindings["c"]].items[0].array_id
    assert len(arrays.states[arrays.bindings["b"]].items) == 2
    assert len(arrays.states[arrays.bindings["a"]].items) == 1
    assert result.body is not None


def test_array_assignment_emits_one_recursive_bind_leaves_and_empty_array_emits_none():
    """Persistent runtime leaves are published once while empty arrays remain pure frontend state."""
    result = _lower("empty = []\nitems = [x, [y]]\nreturn {'out': items[1][0]}", bindings=dict([_binding("x", 0), _binding("y", 1)]))
    bind_records = [statement for statement in result.body.statements if isinstance(statement, IRBindLeaves)]
    assert len(bind_records) == 1
    assert [binding.source.typ for binding in bind_records[0].bindings] == [NFType.FLOAT, NFType.FLOAT]
    assert result.final_structural_arrays.states[result.final_structural_arrays.bindings["empty"]].items == ()


def test_structural_array_cycle_creation_is_rejected_before_statement_publication():
    """Direct and indirect recursive array mutation fail before producing accepted body state."""
    with pytest.raises(CompileError, match="recursive structural arrays are not supported"):
        _lower("a = []\na.append(a)")
    with pytest.raises(CompileError, match="recursive structural arrays are not supported"):
        _lower("a = []\nb = [a]\na.append(b)")


def test_structural_array_final_expression_and_malformed_append_keep_controlled_diagnostics():
    """Array-specific user diagnostics remain controlled and occur before backend effects."""
    with pytest.raises(CompileError, match=r"A final expression cannot be an array; use join\(array\) or index it"):
        _lower("items = []\nitems")
    with pytest.raises(CompileError, match=r"append must look like items\.append\(value\)"):
        _lower("items = []\nitems.append()")
    with pytest.raises(CompileError, match="x is not an array"):
        _lower("x = 1\nx.append(2)")


def test_array_heap_statement_failure_does_not_publish_partial_object_or_array_state():
    """Cycle/leaf validation fails before a statement can mutate visible body-owned semantic state."""
    # The absence of a returned BasicBodyCompilation is the public atomicity signal; this also
    # exercises Object-leaf planning before the cyclic graph is rejected.
    with pytest.raises(CompileError, match="recursive structural arrays are not supported"):
        _lower(
            "a = []\n"
            "nested = [a]\n"
            "a.append(nested)\n",
        )


def test_array_items_preserve_bundle_object_and_fixed_structural_shapes():
    """Arrays keep runtime Bundle/Object leaves and fixed tuple/named-output structure distinct."""
    bundle_result = _lower(
        "items = [bundle]\nselected = items[0]",
        bindings=dict([_binding("bundle", 0, NFType.BUNDLE)]),
    )
    bundle_state = bundle_result.final_structural_arrays.states[bundle_result.final_structural_arrays.bindings["items"]]
    assert isinstance(bundle_state.items[0], StructuralRuntimeLeaf)
    assert bundle_state.items[0].typ is NFType.BUNDLE

    object_result = _lower(
        "obj = input(Object, name='Object')\nitems = [obj]\nalias = items[0]\nalias.info(as_instance=False)\nreturn {'Geometry': alias.geometry}"
    )
    assert object_result.body.statements[-1].value.result.typ is NFType.GEOMETRY

    fixed = _lower(
        "pair = capture_attribute(geo, value)\nitems = [pair]\nreturn {'Captured': items[0][1]}",
        bindings=dict([_binding("geo", 0, NFType.GEOMETRY), _binding("value", 1, NFType.FLOAT)]),
    )
    assert fixed.body is not None

    named = _lower(
        'parts = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Y": Float})\nitems = [parts]\nreturn {\'Y\': items[0].Y}'
    )
    assert named.body is not None


def test_semantic_structural_append_preserves_legacy_ignored_keyword_compatibility():
    """Body-owned array append ignores keywords just as the v0.51.3 legacy append branch did."""
    result = _lower(
        "items = [x]\nitems.append(y, ignored=missing)\nreturn {'out': items[1]}",
        bindings=dict([_binding("x", 0), _binding("y", 1)]),
    )
    assert result.body is not None
    state = result.final_structural_arrays.states[result.final_structural_arrays.bindings["items"]]
    assert len(state.items) == 2


def test_nonempty_compile_time_list_dynamic_append_has_permanent_promotion_error():
    """A folded compile-time list cannot be silently promoted to a runtime structural array."""
    with pytest.raises(
        CompileError,
        match=r"append\(\) cannot promote a compile-time list to a runtime structural array",
    ):
        _lower(
            "items.append(x)",
            constants={"items": [1]},
            bindings=dict([_binding("x", 0)]),
        )


def test_panel_explicit_input_uses_declaration_origin_and_rebinding_clears_stale_origin():
    accepted = _lower('x = input(0.0, name=\'X\')\npanel([x], name="P")')
    assert isinstance(accepted.body.statements[-1], IRPanelDeclaration)
    with pytest.raises(CompileError, match=r"panel\(\) item x is not a group input"):
        _lower('x = input(0.0, name=\'X\')\nx = x + 1\npanel([x], name="P")')
    with pytest.raises(CompileError, match="duplicate declaration target"):
        _lower("x=input(0.0,name='A')\nx=input(0.0,name='B')\npanel([x], name='P')")


def test_ordered_preprocessing_handoff_does_not_leak_future_fact_backwards():
    """A later erased assignment cannot change an earlier residual RHS."""
    preprocessed, result = _preprocessed_lower(
        "a = 1.0\nb = a + 1.0\na = 10.0\nreturn {'out': b}\n"
    )

    assert [ast.unparse(stmt) for stmt in preprocessed.statements] == ["b = a + 1.0", "return {'out': b}"]
    assign = next(stmt for stmt in result.body.statements if isinstance(stmt, IRAssign) and stmt.source_name == "b")
    literal_values = [op.value for op in assign.value.operations if isinstance(op, IRLiteral)]
    assert literal_values == [1.0, 1.0]
    assert result.final_compile_time.values["a"] == 10.0
    assert result.final_compile_time.values["b"] == 2.0


def test_ordered_preprocessing_handoff_does_not_publish_future_only_name_earlier():
    """A future erased binding remains unavailable at an earlier residual source position."""
    from NodeForge.semantic.residualization import _preprocess_compile_time

    preprocessed = _preprocess_compile_time(_stmts("y = x + 1.0\nx = 2.0\nreturn {'out': y}\n"))
    with pytest.raises(CompileError, match="Unknown name: x"):
        lower_basic_body(
            list(preprocessed.statements),
            initial_runtime_bindings={},
            initial_compile_time=preprocessed.initial_compile_time,
                reserved_name_labels={},
            callable_environment=_callables(),
            owner_scope="scope",
            compile_time_effects_before=preprocessed.effects_before,
            trailing_compile_time_effects=preprocessed.trailing_effects,
        )


def test_ordinary_assignment_runtime_rhs_reads_pre_assignment_compile_time_value():
    """Self-reference analyzes against the old target fact before publishing the new one."""
    _preprocessed, result = _preprocessed_lower("x = 1.0\nx = x + 1.0\nreturn {'out': x}\n")

    assign = next(stmt for stmt in result.body.statements if isinstance(stmt, IRAssign) and stmt.source_name == "x")
    literal_values = [op.value for op in assign.value.operations if isinstance(op, IRLiteral)]
    assert literal_values == [1.0, 1.0]
    assert result.final_compile_time.values["x"] == 2.0


def test_mutable_compile_time_effects_do_not_mutate_earlier_input_default():
    """A later erased append cannot change an earlier input declaration default."""
    _preprocessed, result = _preprocessed_lower(
        "items = [1]\nx = input((len(items)) / 1.0, name='X')\nitems.append(2)\nreturn {'out': x}\n"
    )

    declaration = next(stmt for stmt in result.body.statements if isinstance(stmt, IRInputDeclaration))
    assert declaration.default == 1.0
    assert result.final_compile_time.values["items"] == [1, 2]


@pytest.mark.parametrize('existing_target', [False, True])
@pytest.mark.parametrize('iterable,iterations,detail', [('[1]', 2, 'fewer'), ('[1, 2]', 1, 'more')])
def test_erased_loop_count_failure_restores_lexical_target(existing_target, iterable, iterations, detail):
    """A replay count mismatch restores the prior CT target identity or removes its temporary binding."""
    import ast
    from NodeForge.core.errors import InternalCompilerError
    from NodeForge.semantic.body import BodyOwner, BodyEntryState, BodyServices, BodyMode, CompileTimeEffects
    from NodeForge.semantic.body.bindings import replay_compile_time_effect
    from NodeForge.semantic.body.lowerer import BodyLowerer
    from NodeForge.semantic.residualization import CompileTimeForEffect

    prior = ['outer']
    values = {'i': prior} if existing_target else {}
    lowerer = BodyLowerer(
        (), owner=BodyOwner(owner_scope='replay-target'),
        entry=BodyEntryState(runtime_bindings={}, compile_time=CompileTimeSnapshot(values), reserved_name_labels={}),
        effects=CompileTimeEffects(), services=BodyServices(callable_environment=_callables()), mode=BodyMode(),
    )
    effect = CompileTimeForEffect('i', ast.parse(iterable, mode='eval').body, tuple(() for _ in range(iterations)))
    with pytest.raises(InternalCompilerError) as caught:
        replay_compile_time_effect(effect, lowerer.state, lowerer.compile_time)
    assert str(caught.value) == (
        f'Internal error: erased compile-time loop replay produced {detail} iterations than preprocessing'
    )
    if existing_target:
        assert lowerer.compile_time.get('i') is prior
    else:
        assert not lowerer.compile_time.contains('i')
    assert prior == ['outer']
