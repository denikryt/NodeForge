"""Ordered selection for native working graphs."""

import bpy

from NodeForge.workflow import compiler


def test_selection_new_nodes_and_equivalent_noop():
    """Only actual new root entries and genuinely rebuilt function nodes are selected."""
    root = bpy.data.node_groups.new("Core selection", "GeometryNodeTree")
    manual = root.nodes.new("GeometryNodeMeshCube")
    manual.select = True
    root.nodes.active = manual
    origin = "text:core-selection"
    source = "def a(x: Float) -> Geometry:\n    return cube(x)\ndef b(x: Float) -> Geometry:\n    return cube(x)\n"
    root = compiler.compile_source_in_tree(source, root, module_context=origin).published_tree
    entries = [node for node in root.nodes if node.bl_idname == "GeometryNodeGroup"]
    assert [node for node in root.nodes if node.select] == entries
    assert root.nodes.active == entries[0]
    for entry in entries:
        child = entry.node_tree
        assert all(node.select for node in child.nodes)
        assert child.nodes.active == child.nodes[0]
    manual = next(node for node in root.nodes if node.bl_idname == "GeometryNodeMeshCube")
    for node in root.nodes:
        node.select = node == manual
    root.nodes.active = manual
    assert compiler.compile_source_in_tree(source, root, module_context=origin).published_tree == root
    assert root.nodes.active == manual and [node for node in root.nodes if node.select] == [manual]


def test_selection_survives_group_only_child_update_without_new_nodes():
    """A copied root with only a child replacement preserves manual selection."""
    root = bpy.data.node_groups.new("Core retained selection", "GeometryNodeTree")
    root.nodes.new("GeometryNodeMeshCube")
    origin = "text:core-retained-selection"
    source = "def a(x: Float) -> Geometry:\n    return cube(x)\n"
    root = compiler.compile_source_in_tree(source, root, module_context=origin).published_tree
    manual = next(node for node in root.nodes if node.bl_idname == "GeometryNodeMeshCube")
    for node in root.nodes:
        node.select = node == manual
    root.nodes.active = manual
    root = compiler.compile_source_in_tree(source.replace("cube(x)", "cube(x * 2.0)"),
                                           root, module_context=origin).published_tree
    manual = next(node for node in root.nodes if node.bl_idname == "GeometryNodeMeshCube")
    assert root.nodes.active == manual
    assert [node for node in root.nodes if node.select] == [manual]
