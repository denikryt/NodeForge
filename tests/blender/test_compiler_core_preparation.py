"""Target-independent preparation and single-use publication contracts."""

from pathlib import Path

import bpy
import pytest

from NodeForge.workflow import compiler
from NodeForge.core.compiler_identities import ModuleId
from NodeForge.core.errors import CompileError
from NodeForge.semantic.function_instances import COMPOSITION_ROOT_ID_PROP, new_root_owner_id
from NodeForge.blender.group_authority import mark_transaction_private


def inventory():
    """Read the native tree, text, and mesh inventory without allocation."""
    return tuple(tuple(item.as_pointer() for item in collection)
                 for collection in (bpy.data.node_groups, bpy.data.texts, bpy.data.meshes))


@pytest.mark.parametrize("kind", ["ROOT_TEXT", "LOCAL", "EXAMPLES"])
def test_prepare_exact_module_without_target(kind, tmp_path, monkeypatch):
    """Required independent entries and root share one exact snapshot."""
    file = tmp_path / "source.nf"
    source = "def entry(x: Float) -> Float:\n    return x + 1.0\n"
    file.write_text(source)
    origin = "text:core_prepare" if kind == "ROOT_TEXT" else str(file.resolve())
    keywords = ({"module_context": origin} if kind == "ROOT_TEXT"
                else {"source_module_id": ModuleId(kind, origin)})
    before = inventory()
    attempt = compiler.prepare_direct_source(source, **keywords)
    assert inventory() == before
    assert attempt.mode == "GROUPS_ONLY"
    assert attempt.snapshot.source == source
    assert attempt.session.module_snapshots[attempt.snapshot.module_id] is attempt.snapshot
    assert len(attempt.entries) == 1
    file.write_text("invalid source")
    root = bpy.data.node_groups.new("Core prepared root", "GeometryNodeTree")
    def fail_analysis(*args, **kwargs):
        raise AssertionError("publication must not reprepare")
    monkeypatch.setattr(compiler, "analyze_group_source", fail_analysis)
    monkeypatch.setattr(attempt.session, "prepare_definition", fail_analysis)
    result = compiler.publish_prepared_source(attempt, root)
    assert result.outcome == "GROUPS_ONLY"
    root = result.published_tree
    assert len(root.nodes) == 1
    assert COMPOSITION_ROOT_ID_PROP not in root
    with pytest.raises(CompileError, match="exactly once"):
        compiler.publish_prepared_source(attempt, root)


@pytest.mark.parametrize("source", [
    "x = nonexistent_call()",
    "def entry(x: Float) -> Float:\n    return nonexistent_call(x)\n",
    "def entry(x: Float) -> Float:\n    return entry(x)\n",
])
def test_required_errors_precede_allocation(source):
    """Errors in required root or definition bodies cannot allocate graphs."""
    before = inventory()
    with pytest.raises(CompileError):
        compiler.prepare_direct_source(source, module_context="text:core_invalid")
    assert inventory() == before


@pytest.mark.parametrize("keywords", [
    {}, {"module_context": " "}, {"source_module_id": ModuleId("LOCAL", "relative.nf")},
    {"source_module_id": ModuleId("PACKAGE", "source.nf", "test")},
    {"module_context": "text:explicit", "source_module_id": ModuleId("LOCAL", "/source.nf")},
])
def test_targetless_requires_unambiguous_stable_owner(keywords):
    """Anonymous, relative, package, and conflicting identities are inadmissible."""
    before = inventory()
    with pytest.raises(CompileError):
        compiler.prepare_direct_source("x = cube(1)", **keywords)
    assert inventory() == before


def test_target_revalidation_and_private_authority():
    """Check the original target and exclude private duplicate UUIDs."""
    root = bpy.data.node_groups.new("Core admitted", "GeometryNodeTree")
    other = bpy.data.node_groups.new("Core different", "GeometryNodeTree")
    identity = new_root_owner_id()
    root[COMPOSITION_ROOT_ID_PROP] = identity
    other[COMPOSITION_ROOT_ID_PROP] = identity
    before = inventory()
    with pytest.raises(CompileError, match="Multiple root"):
        compiler.prepare_direct_source("x = cube(1)", root)
    assert inventory() == before
    mark_transaction_private(other)
    attempt = compiler.prepare_direct_source("x = cube(1)", root)
    assert attempt.mode == "ROOT_REPLACEMENT"
    assert attempt.physical_root_id == identity
    root[COMPOSITION_ROOT_ID_PROP] = new_root_owner_id()
    with pytest.raises(CompileError, match="owner changed"):
        compiler.publish_prepared_source(attempt, root)
    assert inventory() == before


def test_admitted_target_cannot_be_replaced_before_publication():
    """A prepared anonymous root is anchored to one explicit admitted target."""
    root = bpy.data.node_groups.new("Core target", "GeometryNodeTree")
    other = bpy.data.node_groups.new("Core other", "GeometryNodeTree")
    attempt = compiler.prepare_direct_source("FLAG = False", root)
    assert attempt.snapshot.module_id.origin == f"base-tree:{root.name}"
    before = inventory()
    with pytest.raises(CompileError, match="target changed"):
        compiler.publish_prepared_source(attempt, other)
    assert inventory() == before
    assert not root.nodes and not other.nodes
