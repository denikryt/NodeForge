"""Ordinary and repeat control flow with ordered compile-time effects."""

import ast
from types import SimpleNamespace
import pytest
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.core.compiler_identities import BindingId
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.semantic.runtime_bindings import RuntimeBindingSymbol
from NodeForge.semantic.body.statements import _runtime_if_invalidated_incoming_runtime_bindings
from NodeForge.tests.unit.body_fixture import lower_test_body as lower_basic_body
from NodeForge.semantic.ir import (
    IRAssign,
    IRIf,
    IRInputDeclaration,
    IRPanelDeclaration,
    IRLiteral,
    IRRepeat,
)
from semantic_body_fixture import (
    _binding,
    _callables,
    _lower,
    _preprocessed_lower,
    _stmts,
)


def test_repeated_input_declarations_for_one_target_are_rejected():
    """Ordinary rebinding is permitted, but a second declaration is not."""
    with pytest.raises(CompileError, match="duplicate declaration target"):
        _lower("x=input(0.0,name='A')\nx=input(0.0,name='B')")
    body = _lower("x=input(0.0,name='A')\nx=x+1").body
    assert len([statement for statement in body.statements if isinstance(statement, IRInputDeclaration)]) == 1


def test_migrated_arrays_and_loops_are_accepted_without_legacy_fallback():
    """Permanent body constructs stay accepted without relying on removed source-call failure routing."""
    array_result = _lower("items = [a]\nitems[0]", bindings=dict([_binding("a", 0)]))
    assert array_result.body.statements
    with pytest.raises(CompileError, match="Cannot unpack scalar result into 2 names"):
        _lower("a, b = pair", bindings=dict([_binding("pair", 0)]))
    _lower("builder = geometry_builder()\nreturn {'Geometry': builder.geometry}")
    with pytest.raises(CompileError, match="geometry_builder cannot escape script scope"):
        _lower("builder = geometry_builder()\nbuilder")
    _lower("x = grid(2, 2)\nx")
    _lower("if True:\n    x = 1\nelse:\n    x = 2")
    _lower("for i in [1]:\n    x = i")
    with pytest.raises(CompileError, match=r"panel\(\) expects exactly one positional list or tuple of group inputs"):
        _lower("panel('P', a)", bindings=dict([_binding("a", 0)]))
    _lower("store('x', a)", bindings=dict([_binding("a", 0)]), geometry_mode=True)
    _lower("set_position(position())", geometry_mode=True)


def test_nested_projection_alias_keeps_array_identity_for_later_append():
    """Assigning outer[0] preserves StructuralArrayId provenance through the expression result."""
    bindings = dict([_binding("x", 0), _binding("y", 1)])
    result = _lower(
        "inner = [x]\nouter = [inner]\nalias = outer[0]\nalias.append(y)\npicked = inner[1]\nreturn {'out': picked}",
        bindings=bindings,
    )
    arrays = result.final_structural_arrays
    assert arrays.bindings["alias"] == arrays.bindings["inner"]
    assert len(arrays.states[arrays.bindings["inner"]].items) == 2


def test_ordinary_for_unrolls_source_compile_time_iterables_without_irrepeat():
    """List, tuple, and range loops become repeated body IR and never runtime Repeat IR."""
    cases = (
        "total = x\nfor i in [1, 2]:\n    total = total + i\nreturn {'out': total}",
        "total = x\nfor i in (1, 2):\n    total = total + i\nreturn {'out': total}",
        "total = x\nfor i in range(2):\n    total = total + i\nreturn {'out': total}",
    )
    for source in cases:
        result = _lower(source, bindings=dict([_binding("x", 0)]))
        assert result.body is not None
        assert not any(isinstance(statement, IRRepeat) for statement in result.body.statements)


def test_ordinary_for_unrolls_named_structural_array_and_restores_runtime_target():
    """Array iteration uses fresh lexical slots and restores the pre-loop runtime binding."""
    bindings = dict([_binding("x", 0), _binding("a", 1), _binding("b", 2)])
    result = _lower(
        "items = [a, b]\nfor x in items:\n    y = x\nreturn {'out': x}",
        bindings=bindings,
    )
    assert result.body is not None
    assert result.body.statements[-1].value.result.typ is NFType.FLOAT
    assert not any(isinstance(statement, IRRepeat) for statement in result.body.statements)


def test_ordinary_for_restores_outer_array_alias_after_loop_target_shadowing():
    """Loop-target shadowing of an array name does not replace the outer source binding."""
    bindings = dict([_binding("a", 0), _binding("b", 1)])
    result = _lower(
        "items = [a]\nloops = [[b]]\nfor items in loops:\n    inside = items[0]\nafter = items[0]\nreturn {'out': after}",
        bindings=bindings,
    )
    arrays = result.final_structural_arrays
    assert len(arrays.states[arrays.bindings["items"]].items) == 1


def test_structural_array_loop_unpacks_runtime_items():
    """Runtime structural items support flat targets and restore shadowed bindings."""
    result = _lower(
        "pairs = [[a, b], [b, a]]\nfor a, y in pairs:\n    total = a + y\nreturn {'out': a}\n",
        bindings=dict([_binding("a", 0), _binding("b", 1)]),
    )
    assert result.body is not None
    output = result.body.statements[-1]
    assert output.value.operations[0].binding_id == BindingId("scope", 0)
    assert "a" not in result.final_compile_time.values
    assert "y" not in result.final_compile_time.values


def test_flat_loop_target_with_array_append_preserves_runtime_arithmetic():
    """Array mutation loops lower literal operands rather than folding the graph away."""
    result = _lower(
        "items = []\nfor x, y in [[1.0, 2.0]]:\n    items.append(x + y)\nreturn {'out': items[0]}"
    )
    assert result.body is not None
    assert result.body.statements[-1].value.result.typ is NFType.FLOAT
    arrays = result.final_structural_arrays
    assert len(arrays.states[arrays.bindings["items"]].items) == 1


@pytest.mark.parametrize("item, message", [
    ("[a]", "expected 2 values, got 1"),
    ("a", "Cannot unpack scalar"),
])
def test_structural_array_loop_rejects_invalid_unpacking(item, message):
    with pytest.raises(CompileError, match=message):
        _lower(f"pairs = [{item}]\nfor x, y in pairs:\n    total = x + y\n",
               bindings=dict([_binding("a", 0)]))


def test_runtime_range_keeps_repeat_range_guidance():
    """Ordinary range with runtime arguments stays rejected with the established guidance."""
    with pytest.raises(CompileError, match=r"range\(\.\.\.\) requires compile-time integer arguments; use repeat_range"):
        _lower("count = input(0, name='Count')\nfor i in range(count):\n    x = i")


def test_read_only_array_and_nonmutating_unrolled_loop_are_allowed_inside_runtime_if():
    """Runtime branches may read structural arrays and unroll ordinary loops without merging arrays."""
    source = (
        "items = [x]\nflag = input(False, name='Flag')\ny = x\nif flag:\n    for item in items:\n        y = item + 1\nelse:\n    y = items[0] + 2\nreturn {'out': y}"
    )
    result = _lower(source, bindings=dict([_binding("x", 0)]))
    branch = next(statement for statement in result.body.statements if isinstance(statement, IRIf))
    assert branch is not None
    assert not any(isinstance(statement, IRRepeat) for statement in branch.true_body.statements)


def test_runtime_control_flow_array_mutation_and_rebind_have_permanent_diagnostics():
    """Runtime structural-array mutation and rebinding fail directly instead of requesting fallback."""
    with pytest.raises(CompileError, match="Structural array append inside runtime control flow is not supported"):
        _lower(
            "items = []\nflag = input(False, name='Flag')\n"
            'if flag:\n    items.append(1)\nelse:\n    items.append(2)'
        )

    with pytest.raises(CompileError, match="Structural array append inside runtime control flow is not supported"):
        _lower(
            'items = []\n'
            'if True:\n    items.append(1)\nelse:\n    items.append(2)'
        )
    with pytest.raises(CompileError, match="Structural array rebinding inside runtime control flow is not supported"):
        _lower(
            "items = []\nflag = input(False, name='Flag')\n"
            'if flag:\n    items = [x]\nelse:\n    items = [x]',
            bindings=dict([_binding("x", 0)]),
        )


def test_loop_target_restoration_preserves_object_provenance():
    """Shadowing an Object source name during unrolling restores its ObjectSemanticId mapping."""
    result = _lower(
        "obj = input(Object, name='Object')\nfor obj in [1, 2]:\n    temp = obj\nreturn {'Geometry': obj.geometry}"
    )
    assert result.body.statements[-1].value.result.typ is NFType.GEOMETRY


def test_ordinary_for_rejects_generic_python_iteration_protocol():
    """Semantic ordinary-for accepts only the explicitly supported compile-time sequence categories."""
    class CustomIterable:
        def __iter__(self):
            return iter((1, 2, 3))

    with pytest.raises(
        CompileError,
        match=r"for loop requires a compile-time iterable, an array, or repeat_range",
    ):
        _lower(
            "for item in custom:\n    x = item\n",
            constants={"custom": CustomIterable()},
        )


def test_grid_context_is_available_in_traversal_order_across_runtime_if():
    """The one attempt-owned availability cursor advances true -> false -> post-if."""
    true_to_false = _lower(
        "flag = input(False, name='Flag')\nif flag:\n    geo = grid(2, 2)\n    result = 1\nelse:\n    uv = grid_uv()\n    result = 2\nreturn {'out': result}"
    )
    assert any(isinstance(stmt, IRIf) for stmt in true_to_false.body.statements)

    false_to_after = _lower(
        "flag = input(False, name='Flag')\nif flag:\n    result = 1\nelse:\n    geo = grid(2, 2)\n    result = 2\nuv = grid_uv()\nreturn {'out': uv}"
    )
    assert false_to_after.body is not None


def test_grid_in_runtime_if_condition_makes_uv_available_in_true_branch():
    result = _lower(
        "flag = input(False, name='Flag')\nif (grid(2, 2), flag)[1]:\n    uv = grid_uv()\n    result = 1\nelse:\n    result = 2\nreturn {'out': result}"
    )
    assert any(isinstance(stmt, IRIf) for stmt in result.body.statements)


def test_grid_context_from_repeat_body_is_available_after_repeat_without_repeat_state():
    result = _lower(
        "x = 0\nfor i in repeat_range(1):\n    x = x + 1\n    geo = grid(2, 2)\nuv = grid_uv()\nreturn {'out': uv}"
    )
    repeat = next(stmt for stmt in result.body.statements if isinstance(stmt, IRRepeat))
    assert all(getattr(state, "source_name", None) != "GRID_UV" for state in repeat.states)


def test_panel_repeat_publication_clears_input_origin_even_for_identity_assignment():
    x_id = BindingId("scope", 0)
    bindings = {"x": RuntimeBindingSymbol(x_id, NFType.FLOAT)}
    with pytest.raises(CompileError, match=r"panel\(\) item x is not a group input"):
        _lower(
            'for i in repeat_range(1):\n    x = x\npanel([x], name="P")',
            bindings=bindings,
            input_origins={x_id: x_id},
        )


def test_literal_false_still_analyzes_true_branch_semantic_error():
    """Both ordinary-if branches are authoritative even when the condition is a literal."""
    with pytest.raises(CompileError, match="not expects Bool"):
        _lower(
            "x = 0.0\nif False:\n    x = not 1\nelse:\n    x = 2.0\nx"
        )


def test_literal_true_still_analyzes_false_branch_semantic_error():
    """A valid true branch does not suppress semantic validation of the false runtime branch."""
    with pytest.raises(CompileError, match="not expects Bool"):
        _lower(
            "x = 0.0\nif True:\n    x = 2.0\nelse:\n    x = not 1\nx"
        )


def test_literal_false_does_not_bypass_unknown_call_diagnostic():
    """Both literal-condition branches expose ordinary semantic errors."""
    callables = _callables()
    with pytest.raises(
        CompileError,
        match=r"Unsupported function: backend_helper",
    ):
        _lower(
            'if False:\n'
            '    x = backend_helper()\n'
            'else:\n'
            '    x = 1.0',
            callables=callables,
        )


def test_compile_time_loop_restores_physical_input_origin_after_shadowing():
    """A loop target shadowing a physical input restores its original panel provenance."""
    result = _lower(
        'x = input(0.0, name=\'X\')\nitems = [x]\nfor x in items:\n    y = x\npanel([x], name="P")\nreturn {\'X\': x}'
    )
    panels = [statement for statement in result.body.statements if isinstance(statement, IRPanelDeclaration)]
    assert len(panels) == 1


def test_compile_time_loop_restores_alias_input_origin_after_shadowing():
    """An alias used as loop target regains the physical input origin it had before the loop."""
    result = _lower(
        'x = input(0.0, name=\'X\')\nalias = x\nitems = [x]\nfor alias in items:\n    y = alias\npanel([alias], name="P")'
    )
    assert isinstance(result.body.statements[-1], IRPanelDeclaration)


def test_compile_time_loop_does_not_leak_temporary_input_origin_to_prior_noninput_target():
    """Temporary loop-item provenance is cleared when a non-input target is restored."""
    with pytest.raises(CompileError) as exc_info:
        _lower(
            'x = input(0.0, name=\'X\')\ny = 1.0\nitems = [x]\nfor y in items:\n    z = y\npanel([y], name="P")'
        )
    assert str(exc_info.value) == "panel() item y is not a group input"


def test_late_compile_time_owned_assignment_uses_runtime_if_joined_fact_without_runtime_range_ir():
    """A retained CT-owned root can finish after runtime-if CT knowledge is soundly recovered."""
    from NodeForge.semantic.residualization import _preprocess_compile_time

    source = (
        "n = 2\nflag = input(False, name='Flag')\nif flag:\n    n = 2\nelse:\n    n = 2\nxs = range(n)\nfor i in xs:\n    y = i\nreturn {'out': y}\n"
    )
    preprocessed = _preprocess_compile_time(_stmts(source))
    retained = list(preprocessed.statements)
    assert any(isinstance(stmt, ast.If) for stmt in retained)
    assert any(
        isinstance(stmt, ast.Assign)
        and isinstance(stmt.targets[0], ast.Name)
        and stmt.targets[0].id == "xs"
        for stmt in retained
    )
    assert any(isinstance(stmt, ast.For) for stmt in retained)
    assert "n" not in preprocessed.final_compile_time.values

    result = lower_basic_body(
        retained,
        initial_runtime_bindings={},
        initial_compile_time=preprocessed.initial_compile_time,
        reserved_name_labels={},
        callable_environment=_callables(),
        owner_scope="scope",
        compile_time_effects_before=preprocessed.effects_before,
        trailing_compile_time_effects=preprocessed.trailing_effects,
    )

    assert result.body is not None
    assert result.final_compile_time.values["n"] == 2
    assert result.final_compile_time.values["xs"] == [0, 1]
    assert not any(
        isinstance(statement, IRAssign) and statement.source_name == "xs"
        for statement in result.body.statements
    )
    assert any(isinstance(statement, IRIf) for statement in result.body.statements)


@pytest.mark.parametrize(
    "branch_assignment, late_assignment, expected",
    [
        ("n = 2", "x = len([n, n])", 2),
        ("n = 2", "x = sum([n, n])", 4),
        ("n = 2", "x = [n, n]", [2, 2]),
        ("n = 2", "x = (n, n)", (2, 2)),
        ('label = "ok"', 'x = f"{label}"', "ok"),
    ],
)
def test_late_compile_time_owned_root_family_consumes_after_runtime_if_join(
    branch_assignment, late_assignment, expected
):
    """Shared CT-owned roots may finish after structured control flow recovers their inputs."""
    from NodeForge.semantic.residualization import _preprocess_compile_time

    source = (
        "flag = input(False, name='Flag')\n"
        'if flag:\n'
        f'    {branch_assignment}\n'
        'else:\n'
        f'    {branch_assignment}\n'
        f'{late_assignment}\n'
    )
    preprocessed = _preprocess_compile_time(_stmts(source))
    retained = list(preprocessed.statements)
    assert "n" not in preprocessed.final_compile_time.values
    assert "label" not in preprocessed.final_compile_time.values
    assert any(
        isinstance(stmt, ast.Assign)
        and isinstance(stmt.targets[0], ast.Name)
        and stmt.targets[0].id == "x"
        for stmt in retained
    )

    result = lower_basic_body(
        retained,
        initial_runtime_bindings={},
        initial_compile_time=preprocessed.initial_compile_time,
        reserved_name_labels={},
        callable_environment=_callables(),
        owner_scope="scope",
        compile_time_effects_before=preprocessed.effects_before,
        trailing_compile_time_effects=preprocessed.trailing_effects,
    )

    assert result.final_compile_time.values["x"] == expected
    assert not any(
        isinstance(statement, IRAssign) and statement.source_name == "x"
        for statement in result.body.statements
    )


def test_runtime_if_uses_erased_compile_time_seed_without_residual_seed_assignment():
    """Runtime branches materialize the source-ordered CT seed after seed-prescan removal."""
    preprocessed, result = _preprocessed_lower(
        "x = 0.0\nflag = input(False, name='Flag')\nif flag:\n    x = x + 1.0\nelse:\n    x = x + 2.0\nreturn {'out': x}\n"
    )

    assert not any(
        isinstance(stmt, ast.Assign)
        and isinstance(stmt.targets[0], ast.Name)
        and stmt.targets[0].id == "x"
        and isinstance(stmt.value, ast.Constant)
        for stmt in preprocessed.statements
    )
    runtime_if = next(stmt for stmt in result.body.statements if isinstance(stmt, IRIf))
    true_assign = next(stmt for stmt in runtime_if.true_body.statements if isinstance(stmt, IRAssign))
    false_assign = next(stmt for stmt in runtime_if.false_body.statements if isinstance(stmt, IRAssign))
    assert [op.value for op in true_assign.value.operations if isinstance(op, IRLiteral)] == [0.0, 1.0]
    assert [op.value for op in false_assign.value.operations if isinstance(op, IRLiteral)] == [0.0, 2.0]


def test_compile_time_owned_seed_is_visible_to_runtime_if_branches_in_source_order():
    """An erased len() seed reaches both runtime branches without prepublishing branch targets."""
    _preprocessed, result = _preprocessed_lower(
        "x = len([1, 2, 3])\nflag = input(False, name='Flag')\nif flag:\n    x = x + 1.0\nelse:\n    x = x + 2.0\nreturn {'out': x}\n"
    )

    runtime_if = next(stmt for stmt in result.body.statements if isinstance(stmt, IRIf))
    true_assign = next(stmt for stmt in runtime_if.true_body.statements if isinstance(stmt, IRAssign))
    false_assign = next(stmt for stmt in runtime_if.false_body.statements if isinstance(stmt, IRAssign))
    assert [op.value for op in true_assign.value.operations if isinstance(op, IRLiteral)] == [3, 1.0]
    assert [op.value for op in false_assign.value.operations if isinstance(op, IRLiteral)] == [3, 2.0]


def test_erased_compile_time_for_replay_preserves_mutable_iteration_item_alias():
    """Loop-body mutation targets the exact object yielded by the replay-time iterable."""
    _preprocessed, result = _preprocessed_lower(
        "items = [[1]]\nfor item in items:\n    item.append(2)\nx = input(len(items[0]), name='X')\nreturn {'out': x}\n"
    )

    declaration = next(stmt for stmt in result.body.statements if isinstance(stmt, IRInputDeclaration))
    assert declaration.default == 2
    assert result.final_compile_time.values["items"] == [[1, 2]]


def test_erased_compile_time_for_replay_restores_exact_old_mutable_target_alias():
    """Loop target restoration keeps the exact pre-loop object rather than a copied value."""
    _preprocessed, result = _preprocessed_lower(
        "item = [1]\nholder = [item]\nfor item in range(1):\n    scratch = 0\nitem.append(2)\nx = input(len(holder[0]), name='X')\nreturn {'out': x}\n"
    )

    declaration = next(stmt for stmt in result.body.statements if isinstance(stmt, IRInputDeclaration))
    assert declaration.default == 2
    assert result.final_compile_time.values["item"] is result.final_compile_time.values["holder"][0]


def test_erased_compile_time_for_replay_preserves_duplicate_aliases_in_iterable():
    """Repeated references in the iterable replay as repeated references to the same object."""
    _preprocessed, result = _preprocessed_lower(
        "a = [1]\nitems = [a, a]\nfor item in items:\n    item.append(2)\nx = input(len(a), name='X')\nreturn {'out': x}\n"
    )

    declaration = next(stmt for stmt in result.body.statements if isinstance(stmt, IRInputDeclaration))
    assert declaration.default == 3
    assert result.final_compile_time.values["items"][0] is result.final_compile_time.values["items"][1]


def test_nested_erased_compile_time_for_replay_preserves_alias_identity():
    """Nested scoped loop effects preserve aliases without a separate replay stack."""
    _preprocessed, result = _preprocessed_lower(
        "items = [[1]]\ngroups = [items]\nfor group in groups:\n    for item in group:\n        item.append(2)\nx = input(len(items[0]), name='X')\nreturn {'out': x}\n"
    )

    declaration = next(stmt for stmt in result.body.statements if isinstance(stmt, IRInputDeclaration))
    assert declaration.default == 2
    assert result.final_compile_time.values["groups"][0] is result.final_compile_time.values["items"]


def test_zero_iteration_erased_compile_time_for_restores_old_target_identity():
    """A zero-iteration loop still restores the exact pre-loop mutable target object."""
    _preprocessed, result = _preprocessed_lower(
        "item = [1]\nholder = [item]\nfor item in range(0):\n    scratch = 0\nitem.append(2)\nx = input(len(holder[0]), name='X')\nreturn {'out': x}\n"
    )

    declaration = next(stmt for stmt in result.body.statements if isinstance(stmt, IRInputDeclaration))
    assert declaration.default == 2
    assert result.final_compile_time.values["item"] is result.final_compile_time.values["holder"][0]


def test_compile_time_unrolled_for_keeps_nested_literal_ordinary_if_runtime():
    """Unrolling a structural for does not restore implicit static branching for nested ordinary if."""
    _preprocessed, result = _preprocessed_lower(
        "x = input(0.0, name='X')\nfor i in [1, 2]:\n    if True:\n        x = x + 1\n    else:\n        x = x + 2\nx\n"
    )

    branches = [stmt for stmt in result.body.statements if isinstance(stmt, IRIf)]
    assert len(branches) == 2
    assert all(branch.condition.result.typ is NFType.BOOL for branch in branches)
    assert all(branch.true_body.statements and branch.false_body.statements for branch in branches)


def test_compile_time_for_effect_replay_rejects_fewer_iterations_than_preprocessing():
    """Composite loop replay fails closed when the replay iterable ends too early."""
    from NodeForge.semantic.residualization import CompileTimeForEffect

    effect = CompileTimeForEffect(
        target="item",
        iterable_expression=ast.parse("[1]", mode="eval").body,
        iteration_effects=((), ()),
    )
    with pytest.raises(CompileError, match="fewer iterations than preprocessing"):
        lower_basic_body(
            [],
            initial_runtime_bindings={},
            initial_compile_time=CompileTimeSnapshot({}),
                reserved_name_labels={},
            callable_environment=_callables(),
            owner_scope="scope",
            trailing_compile_time_effects=(effect,),
        )


def test_compile_time_for_effect_replay_rejects_more_iterations_than_preprocessing():
    """Composite loop replay fails closed when the replay iterable yields an extra item."""
    from NodeForge.semantic.residualization import CompileTimeForEffect

    effect = CompileTimeForEffect(
        target="item",
        iterable_expression=ast.parse("[1, 2]", mode="eval").body,
        iteration_effects=((),),
    )
    with pytest.raises(CompileError, match="more iterations than preprocessing"):
        lower_basic_body(
            [],
            initial_runtime_bindings={},
            initial_compile_time=CompileTimeSnapshot({}),
                reserved_name_labels={},
            callable_environment=_callables(),
            owner_scope="scope",
            trailing_compile_time_effects=(effect,),
        )


def test_runtime_control_flow_compile_time_owned_rebind_replaces_prior_runtime_owner_for_static_consumers():
    """A compile-time-owned source rebind owns the name instead of retaining the old runtime slot."""
    result = _lower(
        "x = input(1, name='X')\n"
        'x = [1, 2]\n'
        'for item in x:\n    y = item\n'
    )
    assert result.final_compile_time.values["x"] == [1, 2]


def test_runtime_control_flow_compile_time_owned_rebind_cannot_fall_back_to_prior_runtime_owner():
    """A runtime consumer after a compile-time-owned rebind cannot read the stale pre-rebind socket."""
    with pytest.raises(CompileError, match=r"return element 1 must produce one runtime value"):
        _lower(
            "x = input(1, name='X')\nx = [1, 2]\nreturn {'out': x}\n"
        )


def test_runtime_if_survival_uses_exact_binding_identity_positive():
    """The convergence owner keeps an incoming runtime value when both exits retain its exact BindingId."""
    incoming = RuntimeBindingSymbol(BindingId("scope", 7), NFType.FLOAT)
    true_state = SimpleNamespace(runtime_bindings={"value": incoming})
    false_state = SimpleNamespace(runtime_bindings={"value": incoming})
    assert _runtime_if_invalidated_incoming_runtime_bindings(
        {"value": incoming}, true_state, false_state
    ) == ()


def test_runtime_if_survival_rejects_same_name_with_different_binding_identity():
    """Matching source spelling cannot preserve an incoming runtime owner with a different BindingId."""
    incoming = RuntimeBindingSymbol(BindingId("scope", 7), NFType.FLOAT)
    replacement = RuntimeBindingSymbol(BindingId("scope", 8), NFType.FLOAT)
    true_state = SimpleNamespace(runtime_bindings={"value": replacement})
    false_state = SimpleNamespace(runtime_bindings={"value": incoming})
    assert _runtime_if_invalidated_incoming_runtime_bindings(
        {"value": incoming}, true_state, false_state
    ) == (("value", incoming),)
