"""Assignment, interface and output contracts for semantic body IR."""

import ast
from types import MappingProxyType
import pytest
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.core.compiler_identities import BindingId, InputDeclarationId
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.semantic.runtime_bindings import RuntimeBindingSymbol
from NodeForge.tests.unit.body_fixture import lower_test_body as lower_basic_body
from NodeForge.semantic.ir import (
    IRAssign,
    IRArray,
    IRBody,
    IRFinalExpression,
    IRIf,
    IRContextRead,
    IRContextWrite,
    IRDiscardExpression,
    IRInputDeclaration,
    IROutput,
    IRPanelDeclaration,
    IRProgram,
)
from semantic_body_fixture import (
    _binding,
    _callables,
    _lower,
    _preprocessed_lower,
    _stmts,
)


def test_body_records_are_frozen_and_require_runtime_program_results():
    program = _lower("x = 1\nx").body.statements[0].value
    assign = IRAssign(BindingId("scope", 0), "x", program)
    body = IRBody((assign,))
    assert body.statements == (assign,)
    with pytest.raises(TypeError):
        IRAssign(BindingId("scope", 0), "x", object())
    with pytest.raises(ValueError):
        IROutput("", program)
    structural = IRProgram((), IRArray(()))
    with pytest.raises(TypeError):
        IROutput("Out", structural)
    with pytest.raises(TypeError):
        IRFinalExpression(structural)
    with pytest.raises(TypeError):
        IRBody((object(),))
    with pytest.raises(TypeError):
        IRInputDeclaration(BindingId("scope", 1), "x", "X", NFType.FLOAT, ast.Constant(value=1))


def test_new_binding_ids_follow_active_seed_ids_deterministically():
    bindings = dict([_binding("a", 2), _binding("b", 5)])
    result = _lower("x = a\ny = b\nreturn {'out': y}", bindings=bindings)
    assigns = [statement for statement in result.body.statements if isinstance(statement, IRAssign)]
    assert [statement.binding_id.local_id for statement in assigns] == [6, 7]


def test_augassign_desugars_to_assign_and_keeps_existing_binding_identity():
    result = _lower("x = a\nx += 2\nreturn {'out': x}", bindings=dict([_binding("a", 0)]))
    assigns = [statement for statement in result.body.statements if isinstance(statement, IRAssign)]
    assert len(assigns) == 2
    assert assigns[0].binding_id == assigns[1].binding_id
    assert "IRAugAssign" not in __import__("NodeForge.semantic.ir", fromlist=["*"]).__dict__


def test_unknown_augassign_keeps_existing_public_diagnostic():
    with pytest.raises(CompileError, match="Unknown name for augmented assignment: x"):
        _lower("x += 1")


def test_duplicate_root_labels_are_rejected_and_final_expression_is_explicit_ir():
    from NodeForge.semantic.root_outputs import validate_root_outputs
    source = "output(a)\noutput(a)"
    with pytest.raises(CompileError, match="duplicate output label"):
        validate_root_outputs(_stmts(source), allowed=True, source=source)
    final = _lower("a", bindings=dict([_binding("a", 0)])).body.statements
    assert len(final) == 1 and isinstance(final[0], IRFinalExpression)


@pytest.mark.parametrize(
    ("call", "typ"),
    [
        ('input(1.5, name="F")', NFType.FLOAT),
        ('input(2, name="I")', NFType.INT),
        ('input(True, name="B")', NFType.BOOL),
        ('input(vector(1, 2, 3), name="V")', NFType.VECTOR),
        ('input(Material, name="M")', NFType.MATERIAL),
        ('input(Object, name="O")', NFType.OBJECT),
        ('input("x", name="S")', NFType.STRING),
    ],
)
def test_direct_input_declarations_are_target_owned_body_effects(call, typ):
    statement = _lower(f"x = {call}\nreturn {{'out': x}}").body.statements[0]
    assert isinstance(statement, IRInputDeclaration)
    assert statement.target_name == "x"
    assert statement.target_binding_id == BindingId("scope", 0)
    assert statement.typ is typ
    assert not hasattr(statement, "input_binding_id")


def test_input_default_can_consume_compile_time_fact_without_making_input_value_compile_time():
    result = _lower(
        "d = 1 / 2\nx = input((d) / 1.0, name='X')\nreturn {'out': x}"
    )
    declaration = next(
        statement for statement in result.body.statements
        if isinstance(statement, IRInputDeclaration)
    )
    assert declaration.default == 0.5
    assert "x" not in result.final_compile_time.values
    assert "d" in result.final_compile_time.values


def test_distinct_input_labels_create_distinct_target_bindings_and_preserve_defaults():
    """Distinct configurable declarations have independent identities and defaults."""
    result = _lower("x=input(1.0,name='Scale')\ny=input(7.0,name='Other')\nreturn {'X': x, 'Y': y}")
    first, second = result.body.statements[:2]
    assert isinstance(first, IRInputDeclaration) and isinstance(second, IRInputDeclaration)
    assert first.target_binding_id != second.target_binding_id
    assert (first.default, second.default) == (1.0, 7.0)
    with pytest.raises(CompileError, match="duplicate input label"):
        _lower("x=input(1.0,name='Scale')\ny=input(7.0,name='Scale')")


def test_input_declaration_ids_survive_unrelated_insertion_reorder_and_display_rename():
    """Durable input identity follows owner/target, not display label or global position."""
    original = _lower("first = input(0.0, name='Scale')\nsecond = input(0.0, name='Second')").body.statements
    edited = _lower(
        "second = input(0.0, name='Renamed')\n"
        "inserted = input(0.0, name='Inserted')\n"
        "first = input(0.0, name='Scale')"
    ).body.statements
    original_ids = {statement.target_name: statement.declaration_id for statement in original}
    edited_ids = {statement.target_name: statement.declaration_id for statement in edited}
    assert original_ids["first"] == edited_ids["first"] == InputDeclarationId("scope", "first", 0)
    assert original_ids["second"] == edited_ids["second"] == InputDeclarationId("scope", "second", 0)
    assert edited_ids["inserted"] == InputDeclarationId("scope", "inserted", 0)


def test_display_label_never_aliases_existing_runtime_binding():
    result = _lower("a = 1.0\nx = input(7.0, name='a')\nreturn {'out': x}")
    first, second = result.body.statements[:2]
    assert isinstance(first, IRAssign)
    assert isinstance(second, IRInputDeclaration)
    assert first.binding_id != second.target_binding_id
    assert second.display_name == "a"
    assert second.default == 7.0


def test_same_label_different_input_types_are_rejected():
    """Label uniqueness applies across native types."""
    with pytest.raises(CompileError, match="duplicate input label"):
        _lower("x=input(0.0,name='Same')\ny=input(vector(0,0,0),name='Same')")


def test_late_unknown_call_error_does_not_mutate_input_semantic_state():
    bindings = dict([_binding("a", 0)])
    constants = {"k": 3}
    with pytest.raises(
        CompileError,
        match=r"Unsupported function: backend_helper",
    ):
        lower_basic_body(
            _stmts('x = a + 1\ny = backend_helper(x)\nx'),
            initial_runtime_bindings=MappingProxyType(bindings),
            initial_compile_time=CompileTimeSnapshot(MappingProxyType(constants)),
                reserved_name_labels={},
            callable_environment=_callables(),
            owner_scope="scope",
        )
    assert constants == {"k": 3}
    assert bindings == dict([_binding("a", 0)])


@pytest.mark.parametrize("source", ["store('x', 1)", "set_position(position())"])
def test_contextual_geometry_statement_outside_geometry_mode_is_user_error(source):
    """Missing geometry mode in user source is not an internal compiler invariant."""
    with pytest.raises(CompileError, match="requires geometry mode") as caught:
        _lower(source)
    assert type(caught.value) is CompileError
    assert not str(caught.value).startswith("Internal error:")


@pytest.mark.parametrize("name", ["input_not_registered", "input_float"])
def test_unknown_input_prefixed_name_uses_normal_callable_resolution(name):
    """Unknown input_-prefixed calls use the ordinary unsupported-function diagnostic."""
    with pytest.raises(CompileError) as caught:
        _lower(f'{name}("X")')
    assert str(caught.value) == f"Unsupported function: {name}"


def test_statement_grammar_errors_are_direct_and_never_request_legacy_routing():
    """Known invalid statement placements receive permanent source diagnostics."""
    with pytest.raises(CompileError, match=r"output\(\) is only supported as a top-level call"):
        _lower("if True:\n    output(1)\nelse:\n    x = 1")
    with pytest.raises(
        CompileError,
        match=r"Only assignments, array append, for/if blocks, store\(\), set_position\(\) and output\(\) may appear before the final expression",
    ):
        _lower("position()\nx = 1")
    with pytest.raises(CompileError, match="Unsupported statement"):
        _lower("while True:\n    pass")
    with pytest.raises(CompileError, match=r"Object values support only the \.info\(\) method"):
        _lower("position().other()")


def test_reserved_target_validation_is_shared_language_semantics():
    with pytest.raises(CompileError, match="Cannot assign to foo: name is already registered as imported function"):
        _lower("foo = 1", reserved={"foo": "imported function"})


def test_group_semantic_preparation_rejects_undeclared_root_inputs():
    """Top-level source never synthesizes implicit input sockets."""
    from NodeForge.core.compiler_identities import GroupCompilationIdentity
    from NodeForge.semantic.source_environment import ResolvedCatalog
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    from NodeForge.semantic.group import analyze_group_source

    environment = ResolvedEnvironment(
        {name: ResolvedCatalog(name, {}) for name in ("functions", "examples", "local")},
    )
    identity = GroupCompilationIdentity(None, "ROOT/test-owner", "definition", "declaration")
    with pytest.raises(CompileError, match="generated-root DSL is unsupported"):
        analyze_group_source(
            "result = cube(1)\n", compilation_identity=identity, resolved_environment=environment,
            direct_composition=False,
        )
    with pytest.raises(CompileError, match='Unknown name: x'):
        analyze_group_source(
            "result = x\n", compilation_identity=identity, resolved_environment=environment,
        )
    compilation = analyze_group_source(
        "result = cube(1)\n", compilation_identity=identity, resolved_environment=environment,
    )
    assert not compilation.interface.inputs
    assert not compilation.interface.outputs


def test_basic_body_frontend_has_no_backend_dependencies_or_compiler_mutation():
    """The body semantic phase remains pure and cannot publish backend Values."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    source = "\n".join(
        path.read_text(encoding="utf-8") for path in sorted((root / "semantic/body").rglob("*.py"))
    )
    import io
    import tokenize
    code_only = "".join(
        token.string
        for token in tokenize.generate_tokens(io.StringIO(source).readline)
        if token.type not in {tokenize.COMMENT, tokenize.STRING}
    )
    for forbidden in (
        "import bpy",
        "from .nodes",
        "from .values",
        "from .compiler import",
        "from .statement_compiler",
        "from .runtime import",
        "from .geometry_builder",
        "comp.compile(",
        "comp.bind_runtime_value(",
        "compile_statement(",
    ):
        assert forbidden not in code_only


def test_body_lowerer_is_ast_free():
    """Blender body lowering consumes only IR and compiler identities, never source AST."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    source = (root / "blender/ir_lowering.py").read_text(encoding="utf-8")
    assert "import ast" not in source
    assert "ast.AST" not in source


def test_library_duplicate_display_labels_bind_positionally_and_reject_ambiguous_keywords():
    """Imported source-call binding uses final positions and rejects ambiguous display labels."""
    from NodeForge.semantic.callable_contracts import SourceCallableParameter, bind_imported_source_arguments

    parameters = (
        SourceCallableParameter(0, "a", "Scale", "scale", NFType.FLOAT, True),
        SourceCallableParameter(1, "b", "Scale", "scale", NFType.FLOAT, True),
        SourceCallableParameter(2, "unique", "Unique", "unique", NFType.FLOAT, True),
    )
    positional = bind_imported_source_arguments(parameters, (1.0, 7.0, 9.0), (), "dup")
    assert [(parameter.input_index, value) for parameter, value in positional] == [
        (0, 1.0), (1, 7.0), (2, 9.0)
    ]
    unique_keyword = bind_imported_source_arguments(
        parameters, (1.0, 7.0), (("Unique", 9.0),), "dup"
    )
    assert [(parameter.input_index, value) for parameter, value in unique_keyword] == [
        (0, 1.0), (1, 7.0), (2, 9.0)
    ]
    with pytest.raises(CompileError, match="ambiguous because multiple inputs share that label"):
        bind_imported_source_arguments(parameters, (), (("Scale", 1.0),), "dup")
    with pytest.raises(CompileError, match="unknown keyword argument 'Nope'"):
        bind_imported_source_arguments(parameters, (), (("Nope", 1.0),), "dup")
    with pytest.raises(CompileError, match="multiple values for input 'Unique'"):
        bind_imported_source_arguments(parameters, (1.0, 7.0, 9.0), (("Unique", 4.0),), "dup")


def test_imported_source_call_argument_slots_are_final_interface_positions():
    """Semantic imported-call binding carries physical input positions without socket-name lookup."""
    from NodeForge.semantic.callable_contracts import SourceCallableParameter, bind_imported_source_arguments

    parameters = (
        SourceCallableParameter(0, "left", "Scale", "scale", NFType.FLOAT, True),
        SourceCallableParameter(1, "right", "Scale", "scale", NFType.FLOAT, True),
        SourceCallableParameter(2, "unique", "Unique", "unique", NFType.FLOAT, True),
    )
    bound = bind_imported_source_arguments(parameters, ("left", "right"), (("Unique", "tail"),), "dup")
    assert [(parameter.input_index, value) for parameter, value in bound] == [
        (0, "left"), (1, "right"), (2, "tail")
    ]


def test_direct_input_removes_target_const_before_evaluating_display_metadata():
    """Input declaration normalization preserves legacy assignment const-state ordering."""
    with pytest.raises(CompileError, match="name= must be a literal string"):
        _lower('x = input(0.0, name=x)', constants={"x": "Scale"})


def test_contextual_store_and_statement_set_position_lower_to_context_call_write_ir():
    """Contextual geometry statements reuse typed Call IR and never add statement-specific IR."""
    for source, target in (
        ("store('a', 1.0)", "store_named_attribute"),
        ("set_position(position())", "set_position"),
    ):
        result = _lower(source, geometry_mode=True)
        statement = result.body.statements[0]
        assert isinstance(statement, IRDiscardExpression)
        operations = statement.value.operations
        assert any(isinstance(op, IRContextRead) for op in operations)
        assert any(getattr(getattr(op, "target", None), "name", None) == target for op in operations)
        assert any(isinstance(op, IRContextWrite) for op in operations)
    import NodeForge.semantic.ir as semantic_ir
    assert not hasattr(semantic_ir, "IRStore")
    assert not hasattr(semantic_ir, "IRSetPosition")


def test_panel_frontend_provenance_preserves_alias_and_rejects_nonphysical_results():
    x_id = BindingId("scope", 0)
    flag_id = BindingId("scope", 1)
    bindings = {
        "x": RuntimeBindingSymbol(x_id, NFType.FLOAT),
        "flag": RuntimeBindingSymbol(flag_id, NFType.BOOL),
    }
    origins = {x_id: x_id}

    alias = _lower('y = x\npanel([y], name="P")', bindings=bindings, input_origins=origins)
    panel = alias.body.statements[-1]
    assert isinstance(panel, IRPanelDeclaration)
    assert panel.member_origins == (x_id,)

    with pytest.raises(CompileError, match=r"panel\(\) duplicate input: y"):
        _lower('y = x\npanel([x, y], name="P")', bindings=bindings, input_origins=origins)
    with pytest.raises(CompileError, match=r"panel\(\) item y is not a group input"):
        _lower('y = x + 1\npanel([y], name="P")', bindings=bindings, input_origins=origins)
    with pytest.raises(CompileError, match=r"panel\(\) item y is not a group input"):
        _lower(
            'if flag:\n    y = x\nelse:\n    y = x\npanel([y], name="P")',
            bindings=bindings,
            input_origins=origins,
        )


def test_panel_omitted_collapsed_is_explicit_false_and_invalid_explicit_value_is_rejected():
    """Panel default ownership stays in body semantics rather than the interface helper."""
    result = _lower('x = input(0.0, name=\'X\')\npanel([x], name="P")')
    panel = result.body.statements[-1]
    assert isinstance(panel, IRPanelDeclaration)
    assert panel.collapsed is False

    with pytest.raises(CompileError, match=r"panel\(\) collapsed= must be a compile-time bool"):
        _lower('x = input(0.0, name=\'X\')\npanel([x], name="P", collapsed=1)')


def test_panel_frontend_rejects_duplicate_name_membership_and_empty_name():
    x_id = BindingId("scope", 0)
    y_id = BindingId("scope", 1)
    bindings = {
        "x": RuntimeBindingSymbol(x_id, NFType.FLOAT),
        "y": RuntimeBindingSymbol(y_id, NFType.FLOAT),
    }
    origins = {x_id: x_id, y_id: y_id}
    with pytest.raises(CompileError, match="duplicate panel name"):
        _lower('panel([x], name="P")\npanel([y], name="P")', bindings=bindings, input_origins=origins)
    with pytest.raises(CompileError, match="already belongs to panel"):
        _lower('panel([x], name="P")\npanel([x], name="Q")', bindings=bindings, input_origins=origins)
    with pytest.raises(CompileError, match=r"Expected a non-empty compile-time string for panel\(\) name"):
        _lower('panel([x], name="")', bindings=bindings, input_origins=origins)


def test_panel_assignment_copies_current_source_origin_to_existing_target():
    x_id = BindingId("scope", 0)
    y_id = BindingId("scope", 1)
    bindings = {
        "x": RuntimeBindingSymbol(x_id, NFType.FLOAT),
        "y": RuntimeBindingSymbol(y_id, NFType.FLOAT),
    }
    origins = {x_id: x_id, y_id: y_id}
    result = _lower('x = y\npanel([x], name="P")', bindings=bindings, input_origins=origins)
    panel = result.body.statements[-1]
    assert isinstance(panel, IRPanelDeclaration)
    assert panel.member_origins == (y_id,)


def test_same_expression_grid_then_grid_uv_uses_ordered_context_availability():
    result = _lower("uv = (grid(2, 2), grid_uv())[1]\nreturn {'out': uv}")
    assign = result.body.statements[0]
    operations = assign.value.operations
    write_index = next(i for i, op in enumerate(operations) if isinstance(op, IRContextWrite))
    read_index = next(i for i, op in enumerate(operations) if isinstance(op, IRContextRead))
    assert write_index < read_index
    assert not any(type(op).__name__ == "IRLiteral" for op in operations[:write_index])


def test_grid_type_diagnostics_preserve_width_height_legacy_wording():
    """Grid rejects invalid arguments with the same per-socket diagnostics as the backend contract."""
    with pytest.raises(CompileError) as exc_info:
        _lower("grid(True, 2)")
    assert str(exc_info.value) == "grid() width expects Float/Int"

    with pytest.raises(CompileError) as exc_info:
        _lower("grid(2, bad)", bindings=dict([_binding("bad", 0, NFType.VECTOR)]))
    assert str(exc_info.value) == "grid() height expects Float/Int"


def test_literal_ordinary_if_is_retained_and_uses_conservative_runtime_join():
    """Literal conditions remain residual and do not publish branch-specific compile-time facts."""
    preprocessed, result = _preprocessed_lower(
        "x = 1.0\nif True:\n    x = 2.0\nelse:\n    x = 3.0\nx\n"
    )

    assert any(isinstance(stmt, ast.If) for stmt in preprocessed.statements)
    assert any(isinstance(stmt, IRIf) for stmt in result.body.statements)
    assert "x" not in result.final_compile_time.values


def test_body_package_preserves_public_lowering_exports():
    """The package exposes its implementation's exact public classes and function."""
    from NodeForge.semantic import body
    from NodeForge.semantic.body import context, lowerer

    lowering = {"BasicBodyCompilation", "BodyOutputSummary", "lower_basic_body"}
    contexts = {"BodyOwner", "BodyEntryState", "CompileTimeEffects", "BodyServices", "BodyMode"}
    assert set(body.__all__) == lowering | contexts
    for names, module in ((lowering, lowerer), (contexts, context)):
        for name in names:
            assert getattr(body, name) is getattr(module, name)
