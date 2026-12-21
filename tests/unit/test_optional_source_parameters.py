"""Typed source omissions are normalized at the declaration and call boundaries."""

import ast

import pytest

from NodeForge.core.errors import CompileError
from NodeForge.semantic.constants import TYPE_TOKEN_NAMES
from NodeForge.semantic.function_signatures import compile_function_signature
from NodeForge.semantic.ir import IRInputDeclaration
from NodeForge.tests.unit.test_inline_source_calls import _analyze
from NodeForge.tests.unit.test_root_input_semantics import _prepare_module


@pytest.mark.parametrize("annotation,typ", TYPE_TOKEN_NAMES.items())
def test_literal_none_default_preserves_declared_type(annotation, typ):
    """Both detached contracts preserve the same typed optional declaration."""
    source = ast.parse(f'def f(x: {annotation}["Label"] = None):\n    return x').body[0]
    signature = compile_function_signature(source, owner_scope="test", declaration_owner="test")
    for item in (signature.declarations[0], signature.logical_inputs[0]):
        assert (item.typ, item.default, item.has_default, item.display_name) == (typ, None, True, "Label")


@pytest.mark.parametrize("inline", [False, True])
def test_omission_and_literal_none_normalize_after_panel_projection(inline):
    """Logical argument order and explicit omission survive physical reordering."""
    prefix = f'def f(x: Geometry["Mesh"] = None, scale: Float = 2.0, __inline__={inline}):\n    panel([x], name="Data")\n    return x\n'
    calls, _ = _analyze(prefix + 'a=f(scale=3.0)\nb=f(None, 3.0)\nc=f(x=None, scale=3.0)')
    assert len(calls) == 3
    assert all(not call.arguments for call in calls)
    assert all(call.static_arguments == calls[0].static_arguments for call in calls)
    assert calls[0].static_arguments[0].parameter_index == 0


@pytest.mark.parametrize("declaration,call,diagnostic", [
    ("x: Geometry", "f()", "missing required"),
    ("x: Geometry", "f(None)", "parameter 'x'"),
    ("x: Float=1.0", "f(x=None)", "parameter 'x'"),
    ("x: Geometry=None", "f(None, x=None)", "multiple values"),
    ("x: Geometry=None", "f(x=None, x=cube())", "multiple values"),
    ("x: Geometry=None", "f(None, None)", "too many"),
    ("x: Geometry=None", "f(1)", "expects"),
    ("x: Geometry=1", "f()", "invalid default"),
    ("x: Float=(None if True else 1.0)", "f()", "default"),
    ("x: Geometry=None, __inline__=None", "f()", "Bool"),
])
def test_invalid_optional_arguments_and_defaults(declaration, call, diagnostic):
    """Reject invalid declarations and calls before physical lowering."""
    with pytest.raises(CompileError, match=diagnostic):
        _analyze(f'def f({declaration}):\n    return x\na={call}')


@pytest.mark.parametrize("source", [
    "a=None", "a=1+None", "a=1==None", "if None:\n    a=cube()",
    "a=cube(None)", "def f(x: Float):\n    return None\na=f(1.0)",
])
def test_none_is_not_a_general_runtime_value(source):
    """Omission does not make None an expression value."""
    with pytest.raises(CompileError):
        _analyze(source)


def test_bulk_promotion_respects_explicit_omission():
    """Explicit None consumes its slot; unbound optional parameters promote normally."""
    prepared, _ = _prepare_module(
        'def f(x: Float["X"]=None, y: Float["Y"]=None):\n    return cube(y)\n'
        'output(f(x=None, **input()))'
    )
    declarations = [s for s in prepared.body.statements if isinstance(s, IRInputDeclaration)]
    assert [(s.display_name, s.default, s.has_default) for s in declarations] == [("Y", None, False)]


def test_imported_typed_omission_uses_same_binder(tmp_path):
    """Imported typed definitions use literal omission, not legacy label binding."""
    from NodeForge.core.compiler_identities import GroupCompilationIdentity
    from NodeForge.semantic.group import analyze_group_source
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.tests.unit.test_local_namespace_resolution import environment

    (tmp_path / "shape.nf").write_text("def f(x: Geometry=None):\n    return x\n", encoding="utf-8")
    env = environment(tmp_path)
    session = SourceCallableSession(resolved_environment=env)
    source = "from local.shape import f\na=f()\nb=f(None)"
    result = analyze_group_source(
        source, compilation_identity=GroupCompilationIdentity(None, "root", "root", "root"),
        resolved_environment=env, source_callable_session=session,
    )
    from NodeForge.semantic.ir import IRCall
    calls = [op for stmt in result.body.statements for op in getattr(getattr(stmt, "value", None), "operations", ())
             if isinstance(op, IRCall)]
    assert len(calls) == 2 and all(not op.arguments and not op.static_arguments for op in calls)


def test_detached_input_contract_rejects_concrete_geometry_default():
    """Only absent defaults bypass the concrete-type restrictions."""
    from NodeForge.core.nf_types import NFType
    from NodeForge.semantic.callable_contracts import GroupInputContract

    with pytest.raises(ValueError, match="semantic defaults"):
        GroupInputContract("x", "X", NFType.GEOMETRY, 1.0, True, None)
    with pytest.raises(ValueError, match="without semantic default"):
        GroupInputContract("x", "X", NFType.FLOAT, 1.0, False, None)
