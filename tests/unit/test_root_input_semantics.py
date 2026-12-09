"""Source-only root input authorization and declaration metadata."""

import pytest

from NodeForge.compiler_identities import ModuleId
from NodeForge.errors import CompileError
from NodeForge.nf_types import NFType
from NodeForge.semantic.body import lower_basic_body
from NodeForge.semantic.builtin_calls import IR_CAPABLE_BUILTIN_NAMES
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.ir import IRInputDeclaration
from NodeForge.semantic.source_modules import parse_source_module


def _prepare(source, *, allowed=True, kind="ROOT_TEXT"):
    """Prepare an explicitly authorized root body without Blender publication."""
    snapshot = parse_source_module(source, ModuleId(kind, "/tmp/input.nf", "test.package" if kind == "PACKAGE" else ""))
    return lower_basic_body(
        snapshot.statements, initial_runtime_bindings={},
        initial_compile_time=CompileTimeSnapshot({}), reserved_name_labels={},
        owner_scope="input-test",
        callable_environment=CallableEnvironment(
            callable_builtins=IR_CAPABLE_BUILTIN_NAMES, local_functions={}, imported_functions={}),
        allow_root_input=allowed, allow_root_output=True, root_source=source,
    )


@pytest.mark.parametrize("expression,typ,default", [
    ("True", NFType.BOOL, True), ("10", NFType.INT, 10),
    ("1.5", NFType.FLOAT, 1.5), ('"text"', NFType.STRING, "text"),
    ("vector(1,2,3)", NFType.VECTOR, (1.0,2.0,3.0)),
    ("Object", NFType.OBJECT, None), ("Material", NFType.MATERIAL, None),
    ("Float", NFType.FLOAT, None), ("Int", NFType.INT, None),
    ("Bool", NFType.BOOL, None), ("Vector", NFType.VECTOR, None),
    ("String", NFType.STRING, None), ("Color", NFType.COLOR, None),
    ("Rotation", NFType.ROTATION, None),
])
def test_root_independent_types(expression, typ, default):
    result = _prepare(f'x = input({expression})')
    assert result.body.root_input_authored
    declaration, = result.body.statements
    assert isinstance(declaration, IRInputDeclaration)
    assert (declaration.display_name, declaration.typ, declaration.default, declaration.has_default) == (
        "x", typ, default, default is not None)
    assert "x" not in result.final_compile_time.values


@pytest.mark.parametrize("source", [
    "x=input()", "x=input([1,2,3])", "x=input((1,2,3))",
    "x=input(Bundle)", "x=input(cube(1))", "x=input(Float, 1)",
    "x=input(1, default=1)", "x=input(1, name=label)",
    "x=input(1, name='a', name='b')", "x=input(*[1])",
    "x=input(1)+1", "x=y=input(1)", "x,y=input(1)",
    "input(1)", "if False:\n    x=input(1)",
    "def f(x: Float=input(1)):\n    return x",
    "def f():\n    x=input(1)\n    return x",
    "input=1", "def input():\n    return cube(1)",
    "def f(input: Float):\n    return input",
    "x=input_float('Size')",
    "x=input(1)\ny=input(2,name='x')",
    "x=input(1)\nx=input(2,name='other')",
    "x=input(1,name='')", "x=input(1,name='\\0')",
    "x=input(1,name=" + repr("é"*32) + ")",
])
def test_invalid_root_independent_form(source):
    with pytest.raises(CompileError):
        _prepare(source)


def test_unicode_and_source_order():
    body = _prepare('ｘ=input(1)\ny=input(2, name="' + "é"*31 + 'x")').body
    assert [item.display_name for item in body.statements] == ["ｘ", "é"*31+"x"]


def test_scope_is_not_module_identity():
    source = 'x=input(1)'
    for kind in ("ROOT_TEXT", "LOCAL", "EXAMPLES"):
        assert _prepare(source, kind=kind).body.root_input_authored
        with pytest.raises(CompileError, match="authorized"):
            _prepare(source, kind=kind, allowed=False)
    with pytest.raises(CompileError):
        _prepare(source, kind="PACKAGE")


def test_compile_time_default_is_not_runtime_constant():
    result = _prepare('d=1.5\nx=input(d)\ny=x+1')
    assert result.body.root_input_authored
    declaration = next(item for item in result.body.statements if isinstance(item, IRInputDeclaration))
    assert declaration.default == 1.5
    assert "x" not in result.final_compile_time.values


def test_incoming_geometry_singleton_and_dominance():
    from NodeForge.semantic.ir import IRBinding
    body = _prepare("a=input(Geometry)\nb=input(Geometry)\nc=join(a,input(Geometry))").body
    assert body.root_input_authored
    declaration, *statements = body.statements
    assert declaration.target_name is None
    assert declaration.typ is NFType.GEOMETRY
    assert declaration.has_default is False
    assert len([item for item in body.statements if isinstance(item, IRInputDeclaration)]) == 1
    assert [op.binding_id for stmt in statements for op in stmt.value.operations
            if isinstance(op, IRBinding)].count(declaration.target_binding_id) == 3


@pytest.mark.parametrize("source", [
    "a=input(Geometry,name='Geo')", "a=input(Geometry, 1)",
    "if False:\n    a=input(Geometry)", "a=input(Geometry) if True else cube(1)",
    "a=False and input(Geometry)", "def f():\n    return input(Geometry)",
])
def test_incoming_geometry_rejects_invalid_context(source):
    with pytest.raises(CompileError):
        _prepare(source)

def test_direct_output_and_exact_geometry_binding():
    """Output is wired to the hidden geometry binding, not a runtime input call."""
    from NodeForge.semantic.ir import IRBinding, IROutput
    declaration, output = _prepare("output(input(Geometry))").body.statements
    assert isinstance(output, IROutput)
    operation, = output.value.operations
    assert isinstance(operation, IRBinding)
    assert operation.binding_id == declaration.target_binding_id


def test_speculative_geometry_declaration_is_not_published_without_use():
    """Only accepted effects enter the body; a later read still creates one declaration."""
    from NodeForge.semantic.body import _BodyIdentityAllocator
    from NodeForge.semantic.root_inputs import RootInputEffects
    identities = _BodyIdentityAllocator("test", "test", 0, {}, {}, {}, {})
    owner = RootInputEffects(identities)
    discarded = owner.expression()
    discarded.geometry_binding()
    statements = []
    discarded.commit(set(), statements)
    assert not statements
    accepted = owner.expression()
    binding = accepted.geometry_binding()
    accepted.commit({binding}, statements)
    assert len(statements) == 1
    assert owner.expression().geometry_binding() == binding
