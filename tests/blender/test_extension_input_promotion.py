"""Physical root input promotion through ordinary extension and root publication paths."""

import json
from pathlib import Path

import bpy
import pytest

from NodeForge import compiler, packages
from NodeForge.blender.root_update import RootUpdateError
from NodeForge.tests.blender.test_root_input_schema import _inputs
from NodeForge.tests.unit.test_extension_input_promotion import _SEMANTIC_INTERFACE, _SEMANTIC_IMPL


def _install_semantic(tmp_path):
    """Install a synthetic package with all three extension execution forms."""
    package = tmp_path / "promotion-package"
    owner = package / "systems" / "promotion"
    owner.mkdir(parents=True)
    (package / "nodeforge_package.json").write_text(json.dumps({
        "schema_version": 1, "id": "vendor.promotion", "name": "Promotion Fixture",
        "version": "1.0.0", "author": "Tests", "description": "Root promotion fixtures",
        "nodeforge_min_version": "0.106.9", "nodeforge_max_version": None,
        "contents": {"systems": "systems"}, "permissions": {"python": True},
    }), encoding="utf-8")
    (owner / "interface.py").write_text(_SEMANTIC_INTERFACE)
    (owner / "semantic.py").write_text(_SEMANTIC_IMPL)
    (owner / "backend.py").write_text(
        "def render(context, state): pass\ndef direct(context, value): pass\ndef physical(context, state): pass\n"
    )
    packages.install_package_directory(package)


def _manual_root():
    """Create a live root containing old input links, an output, panel and ordinary cube."""
    root = bpy.data.node_groups.new("Extension Promotion Manual", "GeometryNodeTree")
    old = root.interface.new_socket(name="Old", in_out="INPUT", socket_type="NodeSocketFloat")
    output = root.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    panel = root.interface.new_panel("Manual Panel")
    inlet = root.nodes.new("NodeGroupInput")
    cube = root.nodes.new("GeometryNodeMeshCube")
    cube.name = "Manual Cube"
    outlet = root.nodes.new("NodeGroupOutput")
    root.links.new(inlet.outputs[old.identifier], cube.inputs["Size"])
    root.links.new(cube.outputs["Mesh"], outlet.inputs[output.identifier])
    return root, old.identifier, output.identifier, panel.name


@pytest.mark.parametrize("expression", [
    "p = m.make_part(1.0, 2.0, **input())",
    "p = m.drop(m.consume(m.make_part(1.0, **input())))",
])
def test_empty_semantic_bulk_publishes_real_empty_body(tmp_path, expression):
    """No fake IR is required to clear INPUT while preserving unrelated graph content."""
    _install_semantic(tmp_path)
    root, old, output, panel = _manual_root()
    try:
        source = "from packages import promotion as m\n" + expression
        attempt = compiler.prepare_direct_source(source, root, module_context="extension-input-promotion")
        assert attempt.prepared.body.statements == ()
        assert attempt.prepared.body.root_input_authored
        assert attempt.mode == "GROUPS_ONLY"
        result = compiler.publish_prepared_source(attempt, root)
        root = result.published_tree
        assert result.outcome == "GROUPS_ONLY"
        assert not _inputs(root)
        assert root.nodes["Manual Cube"].bl_idname == "GeometryNodeMeshCube"
        assert [item.identifier for item in root.interface.items_tree if item.item_type == "SOCKET"] == [output]
        assert any(item.item_type == "PANEL" and item.name == panel for item in root.interface.items_tree)
        assert len(root.links) == 1 and root.links[0].to_socket.identifier == output
        assert root.links[0].from_node.name == "Manual Cube"
    finally:
        bpy.data.node_groups.remove(root)


def test_empty_semantic_body_without_authority_and_independent_definition(tmp_path):
    """No bulk is a no-op; bulk still allows normal independent definition placement."""
    _install_semantic(tmp_path)
    root, old, output, panel = _manual_root()
    try:
        source = "from packages import promotion as m\np = m.drop(m.make_part(1.0, input()))"
        attempt = compiler.prepare_direct_source(source, root, module_context="extension-input-promotion")
        assert attempt.prepared.body.statements == () and not attempt.prepared.body.root_input_authored
        root = compiler.publish_prepared_source(attempt, root).published_tree
        assert _inputs(root)[0][1] == old
        assert len(root.links) == 2
        source = (
            "from packages import promotion as m\n"
            "def shape(size: Float) -> Geometry:\n    return cube(size)\n"
            "p = m.drop(m.make_part(1.0, **input()))"
        )
        attempt = compiler.prepare_direct_source(source, root, module_context="extension-input-promotion")
        assert attempt.prepared.body.statements == () and attempt.prepared.body.root_input_authored
        result = compiler.publish_prepared_source(attempt, root)
        root = result.published_tree
        assert not _inputs(root)
        assert result.outcome == "GROUPS_ONLY" and len(result.placed_function_groups) == 1
        assert root.nodes["Manual Cube"] and any(n.bl_idname == "GeometryNodeGroup" for n in root.nodes)
    finally:
        bpy.data.node_groups.remove(root)


def test_empty_semantic_bulk_rollback_after_reconciliation(tmp_path, monkeypatch):
    """A failed empty body lowering leaves the original interface and resources untouched."""
    from NodeForge.blender import direct_composition

    _install_semantic(tmp_path)
    root, old, output, panel = _manual_root()
    before = _inputs(root), tuple(root.nodes), tuple(root.links), tuple(root.interface.items_tree)
    groups = {g.as_pointer() for g in bpy.data.node_groups}
    meshes = {m.as_pointer() for m in bpy.data.meshes}
    seen = []

    def fail(context, body, *args, **kwargs):
        """Fail after the private working root has reconciled its authored input direction."""
        assert body.statements == () and body.root_input_authored
        assert not _inputs(context.group)
        seen.append(True)
        raise RuntimeError("empty-body lowering fault")

    monkeypatch.setattr(direct_composition, "lower_body", fail)
    try:
        with pytest.raises(RootUpdateError, match="empty-body lowering fault"):
            compiler.compile_source_in_tree(
                "from packages import promotion as m\np = m.drop(m.consume(m.make_part(1.0, **input())))", root,
            )
        assert seen == [True]
        assert (_inputs(root), tuple(root.nodes), tuple(root.links), tuple(root.interface.items_tree)) == before
        assert {g.as_pointer() for g in bpy.data.node_groups} == groups
        assert {m.as_pointer() for m in bpy.data.meshes} == meshes
    finally:
        bpy.data.node_groups.remove(root)
