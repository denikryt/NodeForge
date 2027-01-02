"""Pure coverage for structured runtime control-flow Semantic IR."""

import ast

import pytest

from NodeForge.semantic.compile_time import CompileTimeSnapshot

from NodeForge.semantic.builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.core.compiler_identities import BindingId
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.semantic.runtime_bindings import RuntimeBindingSymbol
from NodeForge.tests.unit.body_fixture import lower_test_body as lower_basic_body
from NodeForge.semantic.ir import IRBranchMerge, IRIf, IRRepeat


def _callables():
    return CallableEnvironment(
        callable_builtins=frozenset(IR_CAPABLE_BUILTIN_NAMES),
        local_functions={},
        imported_functions={},
    )


def _lower(source, *, bindings=None, constants=None, geometry_mode=False):
    return lower_basic_body(
        ast.parse(source, mode="exec").body,
        initial_runtime_bindings=bindings or {},
        initial_compile_time=CompileTimeSnapshot(constants or {}),
        reserved_name_labels={},
        callable_environment=_callables(),
        owner_scope="scope",
        geometry_mode=geometry_mode,
    )


def test_runtime_if_is_structured_ir_with_exact_common_merge():
    result = _lower(
        "x = 1.0\nflag = input(False, name='Flag')\nif flag:\n    x = x + 1\nelse:\n    x = x + 2\nreturn {'out': x}"
    )
    branch = result.body.statements[2]
    assert isinstance(branch, IRIf)
    assert branch.condition.result.typ is NFType.BOOL
    assert branch.merges == (IRBranchMerge(BindingId("scope", 0), "x", NFType.FLOAT),)


@pytest.mark.parametrize("condition", ["True", "False"])
def test_literal_bool_ordinary_if_is_structured_runtime_ir(condition):
    result = _lower(
        f'x = 1.0\nif {condition}:\n    x = x + 1\nelse:\n    x = x + 100\nx'
    )
    branch = next(statement for statement in result.body.statements if isinstance(statement, IRIf))
    assert branch.condition.result.typ is NFType.BOOL
    assert branch.true_body.statements
    assert branch.false_body.statements
    assert branch.merges == (IRBranchMerge(BindingId("scope", 0), "x", NFType.FLOAT),)
    assert "x" not in result.final_compile_time.values


def test_literal_bool_ordinary_if_uses_runtime_missing_else_diagnostic():
    with pytest.raises(CompileError, match="runtime if currently requires an else branch"):
        _lower("x = 0.0\nif True:\n    x = 1.0\nx")


def test_compile_time_known_non_bool_ordinary_if_uses_runtime_bool_diagnostic():
    with pytest.raises(CompileError, match=r"select\(cond, true, false\): cond must be Bool"):
        _lower("x = 0.0\nif 1:\n    x = 1.0\nelse:\n    x = 2.0\nreturn {'out': x}")


def test_literal_condition_ordinary_if_keeps_common_change_requirement():
    with pytest.raises(CompileError, match="runtime if branches must assign at least one common variable"):
        _lower("x = 0.0\ny = 0.0\nif True:\n    x = 1.0\nelse:\n    y = 2.0\nx")


def test_literal_condition_ordinary_if_keeps_exact_branch_type_requirement():
    with pytest.raises(CompileError, match="runtime if branch values for x have different types"):
        _lower("x = 0.0\nif False:\n    x = 1.0\nelse:\n    x = True\nx")


def test_runtime_if_identity_assignment_does_not_count_as_change():
    with pytest.raises(CompileError, match="runtime if branches must assign at least one common variable"):
        _lower("x = 1.0\nflag = input(False, name='Flag')\nif flag:\n    x = +x\nelse:\n    x = x\nreturn {'out': x}")


def test_runtime_if_new_name_in_both_branches_uses_one_reserved_binding_id():
    result = _lower("flag = input(False, name='Flag')\nif flag:\n    y = 1.0\nelse:\n    y = 2.0\nreturn {'out': y}")
    branch = result.body.statements[1]
    assert isinstance(branch, IRIf)
    assert len(branch.merges) == 1
    assert branch.merges[0].source_name == "y"
    true_assign = branch.true_body.statements[0]
    false_assign = branch.false_body.statements[0]
    assert true_assign.binding_id == false_assign.binding_id == branch.merges[0].binding_id


def test_runtime_if_input_declarations_are_rejected():
    """Even runtime branches cannot author the root interface."""
    with pytest.raises(CompileError, match="authorized top-level"):
        _lower("flag=input(False)\nif flag:\n    x=input(1.0)\nelse:\n    x=input(2.0)")


def test_runtime_if_object_identity_watermark_is_shared_and_non_rewinding(monkeypatch):
    """Branch-local Object maps share one monotonic root identity watermark."""
    import NodeForge.semantic.body.lowerer as semantic_body

    original = semantic_body.analyze_expression
    snapshots = []

    def recording_analyze_expression(expr, environment):
        before = environment.object_semantics.next_object_id
        analysis = original(expr, environment)
        after = None if analysis is None else analysis.object_semantics.next_object_id
        snapshots.append((before, after, ast.unparse(expr)))
        return analysis

    monkeypatch.setattr(semantic_body, "analyze_expression", recording_analyze_expression)
    result = _lower(
        'x = input(0.0, name=\'X\')\nflag = input(False, name=\'Flag\')\nif flag:\n    node("GeometryNodeObjectInfo", output="Object", typ=Object).info(as_instance=False)\n    x = x + 1\nelse:\n    node("GeometryNodeObjectInfo", output="Object", typ=Object).info(as_instance=False)\n    x = x + 2\nreturn {\'out\': x}'
    )
    assert isinstance(result.body.statements[2], IRIf)
    object_allocations = [entry for entry in snapshots if "GeometryNodeObjectInfo" in entry[2]]
    assert [(before, after) for before, after, _ in object_allocations] == [(0, 1), (1, 2)]


def test_runtime_if_compile_time_branches_join_from_the_same_incoming_snapshot():
    result = _lower(
        "c = 1\nflag = input(False, name='Flag')\nif flag:\n    c = 2\nelse:\n    c = 3\nx = c + 10\nreturn {'out': x}"
    )
    branch = result.body.statements[2]
    assert isinstance(branch, IRIf)
    assert [merge.source_name for merge in branch.merges] == ["c"]
    assert "c" not in result.final_compile_time.values
    assert "x" not in result.final_compile_time.values


def test_runtime_if_compile_time_join_recovers_equal_stable_scalar_values():
    result = _lower(
        "n = 1\nflag = input(False, name='Flag')\nif flag:\n    n = 2\nelse:\n    n = 2\nreturn {'out': n}"
    )
    assert result.final_compile_time.values["n"] == 2


def test_runtime_if_runtime_assignment_removes_constant_through_normal_assignment_semantics():
    result = _lower(
        "c = 1\nx = input(0.0, name='X')\nflag = input(False, name='Flag')\nif flag:\n    c = x + 10\n    x = x + 1\nelse:\n    x = x + 2\nreturn {'out': x}"
    )
    assert "c" not in result.final_compile_time.values


def test_repeat_has_explicit_carried_state_and_int_count_literal():
    result = _lower("x = 0\nfor i in repeat_range(2):\n    x = x + 1\nreturn {'out': x}")
    repeat = result.body.statements[1]
    assert isinstance(repeat, IRRepeat)
    assert repeat.iterations.result.typ is NFType.INT
    assert len(repeat.states) == 1
    state = repeat.states[0]
    assert state.source_name == "x"
    assert state.typ is NFType.INT
    assert state.publish_to_parent is True
    assert "x" not in result.final_compile_time.values


def test_repeat_body_can_read_non_carried_outer_binding():
    result = _lower(
        "factor = input(0.0, name='Factor')\nx = 0.0\nfor i in repeat_range(2):\n    x = x + factor\nreturn {'out': x}"
    )
    assert isinstance(result.body.statements[2], IRRepeat)


def test_nested_repeat_allows_sole_nonpublishing_enclosing_iteration_state():
    result = _lower(
        "x = 0\nfor i in repeat_range(2):\n    for j in repeat_range(1):\n        i = i + 10\n    x = x + i\nreturn {'out': x}"
    )
    outer = result.body.statements[1]
    assert isinstance(outer, IRRepeat)
    assert [(state.source_name, state.publish_to_parent) for state in outer.states] == [("x", True)]
    inner = outer.body.statements[0]
    assert isinstance(inner, IRRepeat)
    assert len(inner.states) == 1
    assert inner.states[0].binding_id == outer.iteration_binding_id
    assert inner.states[0].typ is NFType.INT
    assert inner.states[0].publish_to_parent is False
    # The statement after the inner Repeat still resolves the outer lexical Iteration BindingId.
    post_inner = outer.body.statements[1]
    binding_ops = [op for op in post_inner.value.operations if getattr(op, "binding_id", None) == outer.iteration_binding_id]
    assert binding_ops


def test_repeat_without_any_physical_state_preserves_existing_error():
    with pytest.raises(CompileError, match="repeat_range loop must update at least one existing variable or geometry_builder"):
        _lower('for i in repeat_range(2):\n    for j in repeat_range(1):\n        i = i + 10')


def test_repeat_runtime_if_uses_same_irif_and_repeat_merge_policy():
    result = _lower(
        "x = 0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        x = x + 1\nreturn {'out': x}"
    )
    repeat = result.body.statements[2]
    branch = repeat.body.statements[0]
    assert isinstance(branch, IRIf)
    assert branch.false_body.statements == ()
    assert [merge.source_name for merge in branch.merges] == ["x"]



def test_repeat_int_state_keeps_one_exact_type_through_exit():
    result = _lower(
        "x = input(1, name='X')\nfor i in repeat_range(2):\n    x = x + 1\nreturn {'out': x}"
    )
    repeat = result.body.statements[1]
    assert isinstance(repeat, IRRepeat)
    assert repeat.states[0].typ is NFType.INT
    assert result.body.statements[2].value.result.typ is NFType.INT


def test_repeat_float_state_keeps_one_exact_type_through_exit():
    result = _lower(
        "x = input(1.0, name='X')\nfor i in repeat_range(2):\n    x = x + 1.0\nreturn {'out': x}"
    )
    repeat = result.body.statements[1]
    assert isinstance(repeat, IRRepeat)
    assert repeat.states[0].typ is NFType.FLOAT
    assert result.body.statements[2].value.result.typ is NFType.FLOAT


def test_repeat_exact_state_rejects_int_to_float_assignment():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to FLOAT"):
        _lower(
            "x = input(1, name='X')\nfor i in repeat_range(2):\n    x = x / 2\nreturn {'out': x}"
        )


def test_repeat_exact_state_rejects_float_to_int_assignment():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from FLOAT to INT"):
        _lower(
            "x = input(1.0, name='X')\nfor i in repeat_range(2):\n    x = 1\nreturn {'out': x}"
        )


def test_repeat_exact_state_rejects_temporary_type_change_even_if_later_restored():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to FLOAT"):
        _lower(
            "x = input(1, name='X')\nfor i in repeat_range(2):\n    x = x / 2\n    x = 1\nreturn {'out': x}"
        )


def test_repeat_exact_state_rejects_augmented_type_change_before_later_restore():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to FLOAT"):
        _lower(
            "x = input(1, name='X')\nfor i in repeat_range(2):\n    x /= 2\n    x = 1\nreturn {'out': x}"
        )


def test_repeat_exact_state_rejects_array_rebinding_before_runtime_state_disappears():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to ARRAY"):
        _lower(
            "x = input(1, name='X')\nfor i in repeat_range(2):\n    x = (1, 2)\nreturn {'out': x}"
        )


def test_repeat_exact_state_rejects_tuple_result_rebinding_before_runtime_state_disappears():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to TUPLE"):
        _lower(
            'geo = node("NodeGroupInput", output=\'Geometry\', typ=Geometry)\nx = input(1, name=\'X\')\nfor i in repeat_range(2):\n    x = capture_attribute(geo, 1.0)\nreturn {\'out\': x}'
        )


def test_repeat_exact_state_rejects_named_output_rebinding_before_runtime_state_disappears():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to NAMED_OUTPUTS"):
        _lower(
            'x = input(1, name=\'X\')\nfor i in repeat_range(2):\n    x = node("ShaderNodeSeparateXYZ", outputs={"X": Float, "Y": Float})\nreturn {\'out\': x}'
        )


def test_repeat_exact_state_rejects_tuple_assignment_type_change_before_later_restore():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to FLOAT"):
        _lower(
            'geo = node("NodeGroupInput", output=\'Geometry\', typ=Geometry)\nx = input(1, name=\'X\')\nfor i in repeat_range(2):\n    geo, x = capture_attribute(geo, 1.0)\n    x = 1\nreturn {\'out\': x}'
        )


def test_repeat_local_if_merge_order_follows_repeat_state_order():
    result = _lower(
        "z = 0\na = 0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        z = z + 1\n        a = a + 1\n    else:\n        z = z + 2\n        a = a + 2\nreturn {'out': z}"
    )
    repeat = result.body.statements[3]
    assert [state.source_name for state in repeat.states] == ["z", "a"]
    branch = repeat.body.statements[0]
    assert isinstance(branch, IRIf)
    assert [merge.source_name for merge in branch.merges] == ["z", "a"]


def test_runtime_if_structural_array_append_has_direct_diagnostic():
    source = "items = [position()]\nflag = input(False, name='Flag')\nif flag:\n    items.append(position())\nelse:\n    items.append(position())"
    with pytest.raises(CompileError, match="Structural array append inside runtime control flow is not supported"):
        _lower(source)


def test_ordinary_for_inside_repeat_range_keeps_controlled_repeat_body_diagnostic():
    """This structural-array and compile-time unrolling refactor must not broaden Repeat grammar while migrating ordinary structural loops."""
    with pytest.raises(
        CompileError,
        match="repeat_range body supports assignments, builder methods, if blocks, and nested repeat_range loops",
    ):
        _lower("x = 0\nfor i in repeat_range(2):\n    for j in [1, 2]:\n        x = x + j")


def test_repeat_input_declarations_are_rejected_before_prescan():
    """Reject root declarations inside nested Repeat bodies."""
    with pytest.raises(CompileError, match="authorized top-level"):
        _lower("x=0\nfor i in repeat_range(1):\n    y=input(1.0)\n    x=x+1")


def test_repeat_local_constant_bool_stays_runtime_irif_like_legacy_repeat_engine():
    result = _lower(
        "x = 0\nfor i in repeat_range(2):\n    if True:\n        x = x + 1\nx"
    )
    repeat = result.body.statements[1]
    assert isinstance(repeat, IRRepeat)
    assert isinstance(repeat.body.statements[0], IRIf)

def test_builder_repeat_is_owned_by_semantic_ir():
    result = _lower(
        'builder = geometry_builder()\n'
        'for i in repeat_range(2):\n    builder.add(cube(1))\n'
        'builder.geometry',
    )
    assert result.body is not None
    repeat = next(statement for statement in result.body.statements if isinstance(statement, IRRepeat))
    assert [state.source_name for state in repeat.states] == ["builder"]


def test_top_level_runtime_if_preserves_missing_else_and_common_change_errors():
    with pytest.raises(CompileError, match="runtime if currently requires an else branch"):
        _lower("x = 0\nflag = input(False, name='Flag')\nif flag:\n    x = x + 1\nreturn {'out': x}")
    with pytest.raises(CompileError, match="runtime if branches must assign at least one common variable"):
        _lower(
            "x = 0\nflag = input(False, name='Flag')\nif flag:\n    x = x + 1\nelse:\n    y = 2\nreturn {'out': x}"
        )


def test_top_level_runtime_if_preserves_exact_type_merge_contract():
    with pytest.raises(CompileError, match="runtime if branch values for x have different types"):
        _lower(
            "x = 0\nflag = input(False, name='Flag')\nif flag:\n    x = 1\nelse:\n    x = vector(1, 2, 3)\nreturn {'out': x}"
        )


def test_runtime_if_non_bool_condition_preserves_controlled_error():
    with pytest.raises(CompileError, match=r"select\(cond, true, false\): cond must be Bool"):
        _lower("x = 0\nflag = input(0.0, name='Flag')\nif flag:\n    x = 1\nelse:\n    x = 2\nreturn {'out': x}")


def test_repeat_local_int_branch_merge_uses_type_directed_numeric_semantics():
    result = _lower(
        "x = input(1, name='X')\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        x = x + 1\n    else:\n        x = x\nreturn {'out': x}"
    )
    repeat = result.body.statements[2]
    branch = repeat.body.statements[0]
    assert isinstance(branch, IRIf)
    assert branch.merges[0].typ is NFType.INT
    assert not hasattr(branch.merges[0], "false_coerce_to")
    assert not hasattr(branch.merges[0], "true_coerce_to")


def test_repeat_local_float_branch_merge_keeps_exact_float_type():
    result = _lower(
        "x = input(1.0, name='X')\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        x = x + 1.0\n    else:\n        x = x\nreturn {'out': x}"
    )
    repeat = result.body.statements[2]
    branch = repeat.body.statements[0]
    assert isinstance(branch, IRIf)
    assert branch.merges[0].typ is NFType.FLOAT


def test_repeat_local_if_rejects_int_to_float_assignment_before_merge():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from INT to FLOAT"):
        _lower(
            "x = input(1, name='X')\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        x = x + 1\n    else:\n        x = x / 2\nreturn {'out': x}"
        )


def test_repeat_local_if_rejects_float_to_int_assignment_before_merge():
    with pytest.raises(CompileError, match="repeat_range state 'x' changed type from FLOAT to INT"):
        _lower(
            "x = input(1.0, name='X')\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        x = x + 1.0\n    else:\n        x = 1\nreturn {'out': x}"
        )


def test_post_repeat_int_remains_int_for_downstream_arithmetic():
    from NodeForge.semantic.ir import IRAssign, IRBinary

    result = _lower(
        "x = input(1, name='X')\nfor i in repeat_range(2):\n    x = x + 1\ny = x + 1\nreturn {'out': y}"
    )
    y_assign = next(
        statement
        for statement in result.body.statements
        if isinstance(statement, IRAssign) and statement.source_name == "y"
    )
    binary = next(op for op in y_assign.value.operations if isinstance(op, IRBinary))
    assert binary.result.typ is NFType.INT


def test_contextual_store_inside_runtime_if_no_longer_forces_whole_body_fallback():
    result = _lower(
        "x = 0\nflag = input(False, name='Flag')\n"
        'if flag:\n    store("a", x)\n    x = x + 1\nelse:\n    x = x + 2',
        geometry_mode=True,
    )
    assert result.body is not None
    branch = next(stmt for stmt in result.body.statements if isinstance(stmt, IRIf))
    assert branch.merges and branch.merges[0].source_name == "x"


def test_runtime_if_result_exposes_only_authoritative_compile_time_exit():
    """Branch-local CT exits remain private to lower_runtime_if()."""
    from dataclasses import fields
    from NodeForge.semantic.control_flow import RuntimeIfResult

    assert [field.name for field in fields(RuntimeIfResult)] == [
        "statement",
        "true_state",
        "false_state",
        "merged_compile_time",
    ]


# runtime-control-flow stabilization — runtime-if ownership and Repeat-local merge regressions.

def test_runtime_control_flow_repeat_if_merges_iteration_local_created_in_both_branches():
    """A same-identity runtime local on both Repeat branch exits receives one ordinary merge."""
    result = _lower(
        "height = 10.0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        delta = 1.0\n    else:\n        delta = 2.0\n    height = height + delta\nreturn {'out': height}"
    )
    repeat = next(statement for statement in result.body.statements if isinstance(statement, IRRepeat))
    branch = next(statement for statement in repeat.body.statements if isinstance(statement, IRIf))
    assert [state.source_name for state in repeat.states] == ["height"]
    assert [(merge.source_name, merge.typ) for merge in branch.merges] == [("delta", NFType.FLOAT)]


def test_runtime_control_flow_repeat_if_one_branch_local_does_not_escape_convergence():
    """A Repeat-local runtime name missing from one exit is unavailable after the nested if."""
    with pytest.raises(CompileError, match="Unknown name: delta"):
        _lower(
            "height = 10.0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        delta = 1.0\n    else:\n        height = height + 1.0\n    height = height + delta\nreturn {'out': height}"
        )


def test_runtime_control_flow_repeat_if_merges_only_changed_carried_state():
    """Unchanged carried state does not acquire a redundant nested Switch merge."""
    result = _lower(
        "height = 10.0\nwater = 1.0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        water = water + 1.0\n    else:\n        water = water + 2.0\n    height = height + 1.0\nreturn {'out': height}"
    )
    repeat = next(statement for statement in result.body.statements if isinstance(statement, IRRepeat))
    branch = next(statement for statement in repeat.body.statements if isinstance(statement, IRIf))
    assert [state.source_name for state in repeat.states] == ["water", "height"]
    assert [merge.source_name for merge in branch.merges] == ["water"]


def test_runtime_control_flow_repeat_if_orders_changed_carried_before_locals_by_binding_id():
    """Repeat merge ordering is carried-state order, then local BindingId allocation order."""
    result = _lower(
        "state = 0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    z_local = i + 1\n    a_local = i + 2\n    if flag:\n        state = state + 1\n        z_local = z_local + 1\n        a_local = a_local + 1\n    else:\n        state = state + 2\n        z_local = z_local + 2\n        a_local = a_local + 2\n    state = state + z_local + a_local\nreturn {'out': state}"
    )
    repeat = next(statement for statement in result.body.statements if isinstance(statement, IRRepeat))
    branch = next(statement for statement in repeat.body.statements if isinstance(statement, IRIf))
    assert [merge.source_name for merge in branch.merges] == ["state", "z_local", "a_local"]
    local_ids = [merge.binding_id.local_id for merge in branch.merges[1:]]
    assert local_ids == sorted(local_ids)


@pytest.mark.parametrize(
    "true_assignment,false_assignment",
    [
        ("t = [1, 2]", "t = 2"),
        ("t = 2", "t = [1, 2]"),
        ("t = [1, 2]", "t = [3, 4]"),
    ],
)
def test_runtime_control_flow_top_level_if_invalidates_stale_runtime_after_structural_rebind(
    true_assignment, false_assignment
):
    """An incoming runtime BindingId cannot survive when either exit loses runtime ownership."""
    source = (
        "t = 1\nx = 0\nflag = input(False, name='Flag')\n"
        f'if flag:\n    {true_assignment}\n    x = x + 1\n'
        f'else:\n    {false_assignment}\n    x = x + 2\n'
        'return t'
    )
    with pytest.raises(CompileError, match="Unknown name: t"):
        _lower(source)


def test_runtime_control_flow_top_level_if_preserves_incoming_runtime_when_both_exits_keep_identity():
    """An untouched incoming runtime BindingId remains available after another value merges."""
    result = _lower(
        "t = 1\nx = 0\nflag = input(False, name='Flag')\nif flag:\n    x = x + 1\nelse:\n    x = x + 2\nreturn {'out': t}"
    )
    branch = next(statement for statement in result.body.statements if isinstance(statement, IRIf))
    assert [merge.source_name for merge in branch.merges] == ["x"]
    assert result.body.statements[-1].value.operations[0].binding_id == BindingId("scope", 0)


def test_runtime_control_flow_top_level_if_one_branch_new_runtime_local_remains_unavailable():
    """A one-sided new runtime local is not synthesized or inherited at convergence."""
    with pytest.raises(CompileError, match="Unknown name: y"):
        _lower(
            "x = 0\nflag = input(False, name='Flag')\nif flag:\n    y = 1\n    x = x + 1\nelse:\n    x = x + 2\nreturn {'out': y}"
        )


def test_runtime_control_flow_repeat_if_invalidates_stale_iteration_local_runtime_after_structural_rebind():
    """Repeat-local stale runtime ownership is removed by the same convergence rule as top-level if."""
    with pytest.raises(CompileError, match="Unknown name: t"):
        _lower(
            "height = 0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    t = i + 1\n    if flag:\n        t = [1, 2]\n    else:\n        t = i + 2\n    height = height + t\nreturn {'out': height}"
        )


def test_runtime_control_flow_repeat_if_runtime_local_merge_does_not_escape_repeat_boundary():
    """An iteration-local merge is usable in the iteration but is not published as Repeat state."""
    with pytest.raises(CompileError, match="Unknown name: delta"):
        _lower(
            "height = 0.0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    if flag:\n        delta = 1.0\n    else:\n        delta = 2.0\n    height = height + delta\nreturn {'out': delta}"
        )


def test_runtime_control_flow_nested_if_invalidation_is_visible_to_outer_convergence():
    """Outer runtime convergence sees the already-invalidated ordinary runtime state from the inner if."""
    with pytest.raises(CompileError, match="Unknown name: t"):
        _lower(
            "t = 1\nx = 0\nouter = input(False, name='Outer')\ninner = input(False, name='Inner')\nif outer:\n    if inner:\n        t = [1, 2]\n        x = x + 1\n    else:\n        t = 2\n        x = x + 2\n    x = x + 3\nelse:\n    t = 3\n    x = x + 4\nreturn {'out': t}"
        )


def test_runtime_control_flow_branch_local_structural_values_remain_legal_when_only_runtime_result_escapes():
    """Structural branch locals stay branch-owned while a same-type runtime projection merges normally."""
    result = _lower(
        "flag = input(False, name='Flag')\nif flag:\n    values = [1.0, 2.0]\n    t = values[0]\nelse:\n    values = [3.0, 4.0]\n    t = values[0]\nreturn {'out': t}"
    )
    branch = next(statement for statement in result.body.statements if isinstance(statement, IRIf))
    assert [(merge.source_name, merge.typ) for merge in branch.merges] == [("t", NFType.FLOAT)]


def test_runtime_control_flow_repeat_if_merges_existing_local_changed_on_only_one_branch():
    """A pre-branch iteration local merges against its unchanged runtime value on the other exit."""
    result = _lower(
        "state = 0\nflag = input(False, name='Flag')\nfor i in repeat_range(2):\n    t = i + 1\n    if flag:\n        t = t + 1\n    else:\n        state = state + 1\n    state = state + t\nreturn {'out': state}"
    )
    repeat = next(statement for statement in result.body.statements if isinstance(statement, IRRepeat))
    branch = next(statement for statement in repeat.body.statements if isinstance(statement, IRIf))
    assert [merge.source_name for merge in branch.merges] == ["state", "t"]


def test_runtime_control_flow_top_level_if_invalidates_body_owned_array_rebind():
    """A runtime-dependent structural array exit removes the incoming ordinary runtime owner."""
    with pytest.raises(CompileError, match="Unknown name: t"):
        _lower(
            "t = 1\nx = 0\nflag = input(False, name='Flag')\nif flag:\n    t = [index(), index() + 1]\n    x = x + 1\nelse:\n    t = 2\n    x = x + 2\nreturn {'out': t}"
        )


def test_runtime_control_flow_top_level_if_invalidates_fixed_structural_rebind():
    """A tuple/named-output structural exit removes the incoming ordinary runtime owner."""
    with pytest.raises(CompileError, match="Unknown name: t"):
        _lower(
            'geo = node("NodeGroupInput", output=\'Geometry\', typ=Geometry)\nt = 1.0\nx = 0.0\nflag = input(False, name=\'Flag\')\nif flag:\n    t = capture_attribute(geo, 1.0)\n    x = x + 1.0\nelse:\n    t = 2.0\n    x = x + 2.0\nreturn {\'out\': t}'
        )

def test_runtime_control_flow_nested_if_runtime_merge_is_visible_to_outer_convergence_positive():
    """Outer runtime-if lowering consumes the already-merged ordinary runtime state from an inner if."""
    result = _lower(
        "t = 0\nouter = input(False, name='Outer')\ninner = input(False, name='Inner')\nif outer:\n    if inner:\n        t = t + 1\n    else:\n        t = t + 2\nelse:\n    t = t + 3\nreturn {'out': t}"
    )
    outer = next(statement for statement in result.body.statements if isinstance(statement, IRIf))
    inner = next(statement for statement in outer.true_body.statements if isinstance(statement, IRIf))
    assert [merge.binding_id for merge in inner.merges] == [BindingId("scope", 0)]
    assert [merge.binding_id for merge in outer.merges] == [BindingId("scope", 0)]

def test_runtime_control_flow_object_runtime_owner_survives_when_both_exits_keep_identity_positive():
    """Object runtime metadata remains usable when runtime-if exits retain the incoming BindingId."""
    result = _lower(
        "obj = input(Object, name='Object')\nx = 0\nflag = input(False, name='Flag')\nif flag:\n    x = x + 1\nelse:\n    x = x + 2\nreturn {'out': obj.location}"
    )
    branch = next(statement for statement in result.body.statements if isinstance(statement, IRIf))
    assert [merge.source_name for merge in branch.merges] == ["x"]


def test_runtime_control_flow_object_runtime_owner_metadata_is_not_usable_after_cross_category_rebind():
    """Invalidating an Object runtime owner also prevents stale object-state/property reuse."""
    with pytest.raises(CompileError, match="Unknown name: obj"):
        _lower(
            "obj = input(Object, name='Object')\nx = 0\nflag = input(False, name='Flag')\nif flag:\n    obj = [1, 2]\n    x = x + 1\nelse:\n    x = x + 2\nreturn {'out': obj.location}"
        )


def test_runtime_if_fork_order_retains_allocator_and_shallow_ct_aliases(monkeypatch):
    """Condition and branch callbacks retain ordered forks and existing shared identities."""
    from NodeForge.semantic.body import BodyOwner, BodyEntryState, BodyServices, BodyMode, CompileTimeEffects
    from NodeForge.semantic.body.lowerer import BodyLowerer
    from NodeForge.semantic.body.state import _AnalyzedBodyExpression, _BodySemanticState
    from NodeForge.semantic.compile_time import CompileTimeState
    from NodeForge.semantic.control_flow import BranchMergePolicy, lower_runtime_if
    from NodeForge.semantic.ir import IRBody, IRLiteral, IRProgram, IRValue
    from NodeForge.semantic.values import RuntimeResultShape

    shared = []
    binding = RuntimeBindingSymbol(BindingId('fork-order', 0), NFType.FLOAT)
    lowerer = BodyLowerer(
        (), owner=BodyOwner(owner_scope='fork-order'),
        entry=BodyEntryState(runtime_bindings={'x': binding},
                             compile_time=CompileTimeSnapshot({'items': shared, 'alias': shared}),
                             reserved_name_labels={}),
        effects=CompileTimeEffects(), services=BodyServices(callable_environment=_callables()), mode=BodyMode(),
    )
    stmt = ast.parse('if flag:\n    pass\nelse:\n    pass').body[0]
    condition = IRValue(0, NFType.BOOL)
    condition_program = IRProgram((IRLiteral(condition, 0, False),), condition)
    events, exits, allocated = [], [], []
    state_fork, ct_fork = _BodySemanticState.fork, CompileTimeState.fork

    def record_state_fork(state):
        """Track state cloning without changing the shared allocator."""
        events.append('state-fork')
        return state_fork(state)

    def record_ct_fork(state):
        """Track CT cloning while retaining its existing shallow container identity."""
        events.append('ct-fork')
        return ct_fork(state)

    def analyze_condition(expression, state, compile_time):
        """Require condition analysis before either branch fork."""
        events.append('condition')
        assert expression is stmt.test and state is lowerer.state and compile_time is lowerer.compile_time
        return _AnalyzedBodyExpression(condition_program, RuntimeResultShape(NFType.BOOL), state.object_snapshot())

    def lower_branch(statements, state, compile_time, policy):
        """Exercise monotonic allocation and source-ordered mutations through CT aliases."""
        label = 'true' if statements is stmt.body else 'false'
        events.append(label)
        assert policy is BranchMergePolicy.TOP_LEVEL
        assert state.identities is lowerer.identities
        assert state.runtime_bindings is not lowerer.state.runtime_bindings
        assert compile_time.get('items') is compile_time.get('alias') is shared
        assert shared == ([] if label == 'true' else ['true'])
        shared.append(label)
        allocated.append(state.identities.allocate_binding_id())
        state.changed_runtime_ids.add(binding.binding_id)
        exits.append(state)
        return IRBody(())

    monkeypatch.setattr(_BodySemanticState, 'fork', record_state_fork)
    monkeypatch.setattr(CompileTimeState, 'fork', record_ct_fork)
    result = lower_runtime_if(
        stmt, base_state=lowerer.state, compile_time=lowerer.compile_time,
        policy=BranchMergePolicy.TOP_LEVEL, analyze_condition=analyze_condition, lower_branch=lower_branch,
    )
    assert events == ['condition', 'state-fork', 'ct-fork', 'true', 'state-fork', 'ct-fork', 'false']
    assert result.true_state is exits[0] and result.false_state is exits[1]
    assert result.statement.condition is condition_program
    assert allocated == [BindingId('fork-order', 1), BindingId('fork-order', 2)]
    assert lowerer.identities.next_local_id == 3
    assert result.statement.merges == (IRBranchMerge(binding.binding_id, 'x', NFType.FLOAT),)
    assert result.merged_compile_time.values['items'] is result.merged_compile_time.values['alias'] is shared
    assert shared == ['true', 'false']
