"""Native working-root OUTPUT schema and wiring invariants."""

from types import SimpleNamespace

import bpy
import pytest

from NodeForge.blender.root_outputs import (
    bind_root_outputs, reconcile_root_outputs, verify_root_outputs,
)
from NodeForge.blender.values import Value
from NodeForge.errors import CompileError
from NodeForge.nf_types import NFType
from NodeForge.semantic.ir import IROutput, IRProgram, IRValue


@pytest.fixture
def tree():
    """Create and dispose of a private native test tree."""
    group = bpy.data.node_groups.new("Output helper", "GeometryNodeTree")
    yield group
    bpy.data.node_groups.remove(group)


def _body(*labels):
    """Provide ordered typed output intent without evaluating its programs."""
    return SimpleNamespace(statements=tuple(
        IROutput(label, IRProgram((), IRValue(0, NFType.GEOMETRY))) for label in labels
    ))


def _socket(tree, name, direction="OUTPUT", kind="NodeSocketGeometry", parent=None):
    """Create a native interface socket for the test fixture."""
    return tree.interface.new_socket(name=name, in_out=direction, socket_type=kind, parent=parent)


def test_schema_preserves_unique_ids_and_other_direction(tree):
    """Remove ambiguous/obsolete outputs while retaining inputs, panels and endpoints."""
    panel = tree.interface.new_panel("Nested")
    kept = _socket(tree, "Kept", parent=panel).identifier
    a = _socket(tree, "Ambiguous").identifier
    b = _socket(tree, "Ambiguous").identifier
    wrong = _socket(tree, "Wrong", kind="NodeSocketFloat").identifier
    _socket(tree, "Gone")
    input_id = _socket(tree, "Input", "INPUT", parent=panel).identifier
    active = tree.nodes.new("NodeGroupOutput")
    inactive = tree.nodes.new("NodeGroupOutput")
    active.is_active_output = True
    active.location = (40, 20)
    inp = tree.nodes.new("NodeGroupInput")
    tree.links.new(inp.outputs[input_id], active.inputs[kept])
    tree.links.new(inp.outputs[input_id], inactive.inputs[kept])
    plan = reconcile_root_outputs(tree, _body("Wrong", "Kept", "Ambiguous"))
    assert plan.destinations[1] == ("Kept", kept)
    assert plan.destinations[0][1] != wrong
    assert plan.destinations[2][1] not in {a, b}
    assert active == plan.active and not inactive.is_active_output
    assert tuple(active.location) == (40, 20)
    assert not tree.links
    assert next(i for i in tree.interface.items_tree if getattr(i, "identifier", None) == input_id).parent == panel
    value = Value(inp.outputs[input_id], NFType.GEOMETRY)
    values = tuple((name, value) for name, _ in plan.destinations)
    bind_root_outputs(tree, plan, values)
    assert len(tree.links) == 3
    assert all(edge.to_node == active and edge.from_node == inp for edge in tree.links)
    tree.links.new(inp.outputs[input_id], inactive.inputs[kept])
    with pytest.raises(CompileError, match="links"):
        verify_root_outputs(tree, plan, values)


def test_create_endpoint_and_reject_invalid_sources(tree):
    """Create the missing endpoint, and reject wrong types or foreign sockets."""
    plan = reconcile_root_outputs(tree, _body("Geometry"))
    assert plan.active.is_active_output
    cube = tree.nodes.new("GeometryNodeMeshCube")
    value = Value(cube.outputs[0], NFType.GEOMETRY)
    bind_root_outputs(tree, plan, (("Geometry", value),))
    with pytest.raises(CompileError, match="declarations"):
        bind_root_outputs(tree, plan, (("Other", value),))
    wrong = tree.nodes.new("ShaderNodeValue")
    with pytest.raises(CompileError, match="physical socket type"):
        bind_root_outputs(tree, plan, (("Geometry", Value(wrong.outputs[0], NFType.GEOMETRY)),))
    foreign = bpy.data.node_groups.new("Foreign output", "GeometryNodeTree")
    try:
        other = foreign.nodes.new("GeometryNodeMeshCube")
        with pytest.raises(CompileError, match="current Geometry Nodes group"):
            bind_root_outputs(tree, plan, (("Geometry", Value(other.outputs[0], NFType.GEOMETRY)),))
    finally:
        bpy.data.node_groups.remove(foreign)
    verify_root_outputs(tree, plan, (("Geometry", value),))


def test_no_directive_is_noop(tree):
    """No authored OUTPUT direction means no native changes."""
    identifier = _socket(tree, "Old").identifier
    assert reconcile_root_outputs(tree, _body()) is None
    assert len(tree.nodes) == 0
    assert tree.interface.items_tree[0].identifier == identifier
