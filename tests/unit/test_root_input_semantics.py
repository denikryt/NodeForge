"""Source-only root input authorization and declaration metadata."""

import pytest

from NodeForge.core.compiler_identities import ModuleId
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.tests.unit.body_fixture import lower_body_fixture
from NodeForge.semantic.builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.ir import IRInputDeclaration
from NodeForge.semantic.source_modules import parse_source_module


def _prepare(source, *, allowed=True, kind="ROOT_TEXT"):
    """Prepare an explicitly authorized root body without Blender publication."""
    snapshot = parse_source_module(source, ModuleId(kind, "/tmp/input.nf", "test.package" if kind == "PACKAGE" else ""))
    return lower_body_fixture(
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
    from NodeForge.semantic.body.state import _BodyIdentityAllocator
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


def _prepare_module(source, kind="ROOT_TEXT"):
    """Prepare an actual typed source module with its own source-call session."""
    from NodeForge.core.compiler_identities import GroupCompilationIdentity
    from NodeForge.semantic.group import analyze_group_source
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.tests.unit.test_source_callables import _environment
    env = _environment()
    session = SourceCallableSession(resolved_environment=env)
    snapshot = parse_source_module(source, ModuleId(kind, "/tmp/root-input.nf"))
    prepared = analyze_group_source(source, compilation_identity=GroupCompilationIdentity(None, "test", "test", "test"),
                                    resolved_environment=env, source_callable_session=session, source_module=snapshot,
                                    allow_root_input=True)
    return prepared, session


@pytest.mark.parametrize("call,labels,defaults", [
    ("f(input(), input())", ["Size", "count"], [1.0, 2]),
    ("f(count=input(), size=input(10))", ["Size", "count"], [10.0, 2]),
    ("f(**input(), count=7)", ["Size"], [1.0]),
    ("f(size=9.0, **input())", ["count"], [2]),
    ("f(count=7, size=2.0, **input())", [], []),
    ("f(size=input(name='S'), count=input(8,name='C'))", ["S", "C"], [1.0, 8]),
])
def test_typed_promotion_and_bulk(call, labels, defaults):
    source = 'def f(size: Float["Size"]=1.0, count: Int=2):\n    return cube(size)\noutput(' + call + ')'
    body = _prepare_module(source)[0].body
    declarations = [stmt for stmt in body.statements if isinstance(stmt, IRInputDeclaration)]
    assert body.root_input_authored
    assert [stmt.display_name for stmt in declarations] == labels
    assert [stmt.default for stmt in declarations] == defaults


@pytest.mark.parametrize("call", [
    "f(**input(1))", "f(**input(), **input())", "f(*input())",
    "f(size=input(Float))", "f(size=input(1.0), unknown=2)",
    "f(size=input(), size=input())", "f(**other())", "cube(input(1))",
])
def test_invalid_typed_markers(call):
    source = 'def f(size: Float=1.0, count: Int=2):\n    return cube(size)\noutput(' + call + ')'
    with pytest.raises(CompileError):
        _prepare_module(source)


def test_root_mode_is_independent_of_authored_directions():
    from NodeForge.semantic.root_outputs import root_compile_mode
    assert root_compile_mode(_prepare("size=input(1.0)").body) == "GROUPS_ONLY"
    assert root_compile_mode(_prepare("output(input(Geometry))").body) == "GROUPS_ONLY"
    assert root_compile_mode(_prepare("output(cube(1.0))").body) == "ROOT_REPLACEMENT"
    assert root_compile_mode(_prepare("g=node('NodeGroupInput', output='Geometry', typ=Geometry)").body) == "ROOT_REPLACEMENT"
    prepared, session = _prepare_module("def f(g: Geometry, __inline__=True):\n    return g\noutput(f(input(Geometry), **input()))")
    assert root_compile_mode(prepared.body, session.get_inline_prepared) == "GROUPS_ONLY"
    assert prepared.body.root_input_authored


def test_promotion_required_and_default_contract():
    src = 'def f(size: Float["Size"], count: Int=2):\n    return cube(size)\noutput(f(**input()))'
    decls = [stmt for stmt in _prepare_module(src)[0].body.statements if isinstance(stmt, IRInputDeclaration)]
    assert [(item.display_name,item.default,item.has_default) for item in decls] == [("Size",None,False),("count",2,True)]


def test_geometry_cannot_be_promoted_but_explicit_geometry_read_is_allowed():
    prefix = 'def f(g: Geometry, size: Float=1.0):\n    return transform(g,scale=size)\n'
    with pytest.raises(CompileError, match="cannot be promoted"):
        _prepare_module(prefix + 'output(f(**input()))')
    result = _prepare_module(prefix + 'output(f(input(Geometry), **input()))')[0]
    assert [item.typ for item in result.body.statements if isinstance(item,IRInputDeclaration)] == [NFType.GEOMETRY,NFType.FLOAT]


def test_imported_promotion_uses_defining_module_defaults(tmp_path):
    from NodeForge.core.compiler_identities import GroupCompilationIdentity
    from NodeForge.semantic.group import analyze_group_source
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.tests.unit.test_local_namespace_resolution import environment
    (tmp_path / "shape.nf").write_text('K=2.0\ndef f(size: Float["Size"]=K):\n    return cube(size)\nouter=input(1.0)\n', encoding="utf-8")
    env = environment(tmp_path)
    session = SourceCallableSession(resolved_environment=env)
    src = 'from local.shape import f\nK=7.0\na=f(size=input())\nb=f(size=input(K,name="Other"))\noutput(join(a,b))'
    result = analyze_group_source(src, compilation_identity=GroupCompilationIdentity(None,"test","test","test"),
                                  resolved_environment=env, source_callable_session=session, allow_root_input=True)
    decls = [s for s in result.body.statements if isinstance(s,IRInputDeclaration)]
    assert [(s.display_name,s.default) for s in decls] == [("Size",2.0),("Other",7.0)]


def test_promotions_reject_label_collisions():
    prefix = 'def f(size: Float["Size"]=1.0):\n    return cube(size)\n'
    with pytest.raises(CompileError, match="duplicate input label"):
        _prepare_module(prefix + 'a=f(input())\nb=f(input())\noutput(join(a,b))')
    with pytest.raises(CompileError, match="duplicate input label"):
        _prepare_module(prefix + 's=input(1.0,name="Size")\noutput(f(input()))')
    result = _prepare_module(prefix + 's=input(1.0,name="Size")\noutput(join(f(s),f(s)))')[0]
    assert len([s for s in result.body.statements if isinstance(s,IRInputDeclaration)]) == 1


@pytest.mark.parametrize("source,mode", [
    ("def f(g: Geometry, x: Float, __inline__=True):\n    return g\n"
     "output(f(input(Geometry), 2.0, **input()))", "GROUPS_ONLY"),
    ("def f(g: Geometry, x: Float=2.0, __inline__=True):\n    return g\n"
     "output(f(input(Geometry)))", "GROUPS_ONLY"),
    ("def f(x: Float=2.0, __inline__=True):\n    return x\n"
     "s=input(1.0)\na=f()", "ROOT_REPLACEMENT"),
    ("def f(x: Float=2.0, __inline__=True):\n    return x\n"
     "s=input(1.0)\na=f(**input(), x=2.0)", "ROOT_REPLACEMENT"),
    ("def f(g: Geometry, x: Float, __inline__=True):\n    return g\n"
     "s=input(1)\noutput(f(input(Geometry), s))", "ROOT_REPLACEMENT"),
    ("def f(g: Geometry, x: Float, __inline__=True):\n    return g\n"
     "s=input(1.0)\noutput(f(input(Geometry), s))", "GROUPS_ONLY"),
    ("def inner(g: Geometry, __inline__=True):\n    return g\n"
     "def outer(g: Geometry, x: Float=2.0, __inline__=True):\n    return inner(g)\n"
     "output(outer(input(Geometry)))", "GROUPS_ONLY"),
    ("def inner(x: Float=2.0, __inline__=True):\n    return x\n"
     "def outer(__inline__=True):\n    return inner()\n"
     "s=input(1.0)\na=outer()", "ROOT_REPLACEMENT"),
    ("def f(x: String='text', __inline__=True):\n    return x\n"
     "s=input(1.0)\na=f()", "ROOT_REPLACEMENT"),
    ("def f(g: Geometry, x: String='text', __inline__=True):\n    unused=x\n    return g\n"
     "output(f(input(Geometry)))", "GROUPS_ONLY"),
    ('def inner(g: Geometry, x: Float, __inline__=True):\n    return g\ndef outer(g: Geometry, x: Float=2.0, __inline__=True):\n    return inner(g, x)\noutput(outer(input(Geometry)))', 'ROOT_REPLACEMENT'),
    ('def inner(g: Geometry, x: String, __inline__=True):\n    return g\ndef outer(g: Geometry, x: String="text", __inline__=True):\n    return inner(g, x)\noutput(outer(input(Geometry)))', 'GROUPS_ONLY'),
    ('def f(__inline__=True):\n    return 2.0\ns=input(1.0)\na=f()', 'ROOT_REPLACEMENT'),
    ('def f(g: Geometry, v: Vector, __inline__=True):\n    return g\noutput(f(input(Geometry), vector(2.0, 0, 0)))', 'GROUPS_ONLY'),
    ('def inner(g: Geometry, v: Vector, __inline__=True):\n    return g\ndef outer(g: Geometry, x: Float = 2.0, __inline__=True):\n    return inner(g, vector(x, 0, 0))\noutput(outer(input(Geometry)))', 'GROUPS_ONLY'),
    ('def f(g: Geometry, v: Vector, __inline__=True):\n    return g\nx=input(2.0)\noutput(f(input(Geometry), vector(x, 0, 0)))', 'ROOT_REPLACEMENT'),
    ('def inner(g: Geometry, v: Vector, __inline__=True):\n    return g\ndef outer(g: Geometry, x: Float, __inline__=True):\n    return inner(g, vector(x, 0, 0))\noutput(outer(input(Geometry), input()))', 'ROOT_REPLACEMENT'),
    ('def f(x: Float=2.0, __inline__=True):\n    return vector(x, 0, 0)\ns=input(1.0)\na=f()', 'ROOT_REPLACEMENT'),
    ('def f(g: Geometry, x: Float=2.0, __inline__=True):\n    unused=vector(x, 0, 0)\n    return g\noutput(f(input(Geometry)))', 'ROOT_REPLACEMENT'),
    ('def f(g: Geometry, v: Vector, __inline__=True):\n    return g\noutput(f(input(Geometry), vector(z=0, x=2, y=0)))', 'GROUPS_ONLY'),
    ('def f(g: Geometry, v: Vector=vector(2, 0, 0), __inline__=True):\n    return g\noutput(f(input(Geometry)))', 'GROUPS_ONLY'),
    ('output(join(input(Geometry)))', 'GROUPS_ONLY'),
    ('output(join([input(Geometry)]))', 'GROUPS_ONLY'),
    ('def f(g: Geometry, __inline__=True):\n    return join(g)\noutput(f(input(Geometry)))', 'GROUPS_ONLY'),
    ('g=input(Geometry)\noutput(join(g, g))', 'ROOT_REPLACEMENT'),
    ('g=input(Geometry)\noutput(join([]))', 'ROOT_REPLACEMENT'),
])
def test_inline_root_mode_matches_argument_and_return_materialization(source, mode):
    """Prepared ownership follows actual inline delivery, not argument presence."""
    from NodeForge.semantic.root_outputs import root_compile_mode
    prepared, session = _prepare_module(source)
    assert root_compile_mode(prepared.body, session.get_inline_prepared) == mode


def test_promotion_normalization_is_pure_and_allocation_is_idempotent():
    """Only accepted normalization reserves one identity per marker/parameter."""
    import ast
    from NodeForge.semantic.body.state import _BodyIdentityAllocator
    from NodeForge.semantic.root_inputs import RootInputEffects, parse_promotion_request, normalize_promotion

    ids = _BodyIdentityAllocator("test", "test", 0, {}, {}, {}, {})
    effects = RootInputEffects(ids).expression()
    marker = ast.parse("input(2, name='Width')", mode="eval").body
    request = parse_promotion_request(marker, {})
    normalized = normalize_promotion(request, "size", "Size", NFType.FLOAT, 1.0)
    assert normalized.default == 2.0
    assert normalized.display_name == "Width"
    with pytest.raises(CompileError):
        normalize_promotion(request, "size", "Size", NFType.BOOL, True)
    assert ids.next_local_id == 0 and not ids.input_declaration_ordinals
    assert not effects.pending and not effects.owner.authored
    binding = effects.allocate_promotion(marker, "size", normalized)
    assert effects.allocate_promotion(marker, "size", normalized) == binding
    assert ids.next_local_id == 1 and len(effects.pending) == 1
    statements = []
    effects.commit({binding}, statements)
    assert len(statements) == 1 and effects.owner.authored


@pytest.mark.parametrize('source,allowed,message', [
    ('input = input(1)', True, 'input(): the bare name is reserved at line 1, column 1'),
    ('x = input(1) if True else input()', True,
     'input(): must be evaluated unconditionally at line 1, column 5'),
    ('x = input(1) if True else input()', False,
     'input(): requires an authorized top-level expression at line 1, column 5'),
])
def test_input_validation_preserves_first_error_before_argument_checks(source, allowed, message):
    """Reservation and authorization precede conditional placement and argument checks."""
    import ast
    from NodeForge.semantic.root_inputs import validate_root_inputs

    with pytest.raises(CompileError) as caught:
        validate_root_inputs(ast.parse(source).body, allowed=allowed, source=source)
    assert str(caught.value) == message
