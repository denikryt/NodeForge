"""Root-only syntax, exact labels and semantic graph ownership."""
import ast

import pytest

from NodeForge.core.compiler_identities import ModuleId
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.semantic.root_outputs import root_compile_mode
from NodeForge.semantic.source_modules import parse_source_module
from NodeForge.tests.unit.body_fixture import lower_body_fixture
from NodeForge.semantic.builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.ir import IROutput


def _prepare(source, kind="ROOT_TEXT"):
    """Use the lexical and typed source boundaries without Blender."""
    snapshot = parse_source_module(source, ModuleId(kind, "/tmp/test.nf", "test.package" if kind == "PACKAGE" else ""))
    return lower_body_fixture(snapshot.statements, initial_runtime_bindings={},
                            initial_compile_time=CompileTimeSnapshot({}),
                            reserved_name_labels={}, owner_scope="test",
                            callable_environment=CallableEnvironment(
                                callable_builtins=IR_CAPABLE_BUILTIN_NAMES,
                                local_functions={}, imported_functions={}),
                            allow_root_output=True, root_source=snapshot.source).body


@pytest.mark.parametrize("source, names", [
    ("output(cube(1))", ["Geometry"]),
    ("a=cube(1)\noutput(a,)", ["Geometry"]),
    ("a=cube(1)\nb=cube(2)\noutput(a,b)", ["a","b"]),
    ("K=cube(1)\na=cube(2)\noutput(K,a)", ["K", "a"]),
    ("a=cube(1)\noutput(a,ａ)", ["a", "ａ"]),
    ("a=cube(1)\noutput((ａ),\n    a)", ["ａ", "a"]),
    ('a=cube(1)\nb=cube(2)\noutput({"ａ":a})\noutput(a, ｂ)', ["ａ", "a", "ｂ"]),
    ('a=cube(1)\noutput({"Body": a, "Wheels": cube(2)})', ["Body","Wheels"]),
    ('a=cube(1)\noutput({"Before": a})\na=cube(2)\noutput({"After": a})', ["Before","After"]),
])
def test_ordered_geometry_outputs(source, names):
    body = _prepare(source)
    outputs = [s for s in body.statements if isinstance(s, IROutput)]
    assert [s.name for s in outputs] == names
    assert all(s.value.result.typ is NFType.GEOMETRY for s in outputs)
    assert root_compile_mode(body) == "ROOT_REPLACEMENT"


@pytest.mark.parametrize("source", [
    "output()", "output({})", "output(1)", "output(cube(1), cube(2))",
    'output("Name", cube(1))', "output(value=cube(1))",
    "output(*[cube(1)])", "output({**a})", "output([cube(1)])",
    "output((cube(1),))", "output({1: cube(1)})",
    'output({"A":cube(1),"A":cube(2)})',
    'output(cube(1))\noutput({"Geometry":cube(2)})',
    'output({"":cube(1)})', 'output({"\\0":cube(1)})',
    f'output({{{"é"*32!r}: cube(1)}})',
    "if False:\n    output(cube(1))", "for x in range(1):\n    output(cube(1))",
    "a = output(cube(1))", "join(output(cube(1)))",
    "def unused():\n    output(cube(1))\n    return cube(1)",
])
def test_invalid_root_output(source):
    with pytest.raises(CompileError):
        _prepare(source)


@pytest.mark.parametrize("kind", ["ROOT_TEXT", "LOCAL", "EXAMPLES"])
def test_root_module_identity(kind):
    assert _prepare("output(cube(1))", kind).statements


def test_package_rejects_root_directive():
    with pytest.raises(CompileError, match="top-level"):
        _prepare("output(cube(1))", "PACKAGE")


def test_structural_selector_preserves_ordinary_nodes():
    body = _prepare('a=node("NodeGroupInput", output="Geometry", typ=Geometry)\nb=a\noutput(b)')
    assert root_compile_mode(body) == "GROUPS_ONLY"
    assert root_compile_mode(_prepare('a=node("NodeGroupInput", output="Geometry", typ=Geometry)')) == "ROOT_REPLACEMENT"


def test_exact_unicode_labels_reject_only_exact_duplicates():
    """Dictionary and positional labels share one exact-spelling namespace."""
    with pytest.raises(CompileError, match="duplicate output label 'ａ'"):
        _prepare('a=cube(1)\noutput(a, ａ)\noutput({"ａ":a})')


def test_positional_unicode_label_limit_uses_authored_utf8():
    """NFKC must not hide labels that exceed Blender's byte limit."""
    accepted, rejected = "ａ" * 21, "ａ" * 22
    body = _prepare(f"{accepted}=cube(1)\nb=cube(2)\noutput({accepted},b)")
    assert [s.name for s in body.statements if isinstance(s, IROutput)] == [accepted, "b"]
    with pytest.raises(CompileError, match="63-byte UTF-8 limit"):
        _prepare(f"{rejected}=cube(1)\nb=cube(2)\noutput({rejected},b)")
