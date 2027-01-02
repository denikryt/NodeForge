"""Native working-root OUTPUT schema and wiring invariants."""

from types import SimpleNamespace

import bpy
import pytest

from NodeForge.blender import root_candidate
from NodeForge.workflow import root_update
from NodeForge.blender.root_outputs import (
    bind_root_outputs, reconcile_root_outputs, verify_root_outputs,
)
from NodeForge.blender.values import Value
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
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


@pytest.mark.parametrize("change", ["missing", "muted", "wrong_source"])
def test_exact_output_links_reject_native_changes(tree, change):
    """Reject changed physical links even when the output schema is unchanged."""
    plan = reconcile_root_outputs(tree, _body("First", "Second"))
    first = tree.nodes.new("GeometryNodeMeshCube")
    second = tree.nodes.new("GeometryNodeMeshCube")
    values = (("First", Value(first.outputs[0], NFType.GEOMETRY)),
              ("Second", Value(second.outputs[0], NFType.GEOMETRY)))
    bind_root_outputs(tree, plan, iter(values))
    link = next(edge for edge in tree.links
                if edge.to_socket.identifier == plan.destinations[0][1])
    if change == "missing":
        tree.links.remove(link)
    elif change == "muted":
        link.is_muted = True
    else:
        tree.links.new(second.outputs[0], link.to_socket)
    with pytest.raises(CompileError, match="links"):
        verify_root_outputs(tree, plan, iter(values))


@pytest.mark.parametrize("change", ["duplicate", "invalid"])
def test_exact_output_links_reject_injected_changes(tree, monkeypatch, change):
    """Exercise malformed link states that native socket limits normally prevent."""
    from NodeForge.blender import root_outputs

    plan = reconcile_root_outputs(tree, _body("Geometry"))
    cube = tree.nodes.new("GeometryNodeMeshCube")
    values = (("Geometry", Value(cube.outputs[0], NFType.GEOMETRY)),)
    bind_root_outputs(tree, plan, values)
    link = tree.links[0]
    if change == "duplicate":
        links = (link, link)
    else:
        links = (SimpleNamespace(to_node=link.to_node, is_valid=False, is_muted=False),)
    view = SimpleNamespace(nodes=tree.nodes, interface=tree.interface, links=links)
    source = root_outputs._source
    monkeypatch.setattr(root_outputs, "_source", lambda _, name, value: source(tree, name, value))
    with pytest.raises(CompileError, match="links"):
        verify_root_outputs(view, plan, values)


def test_no_directive_is_noop(tree):
    """No authored OUTPUT direction means no native changes."""
    identifier = _socket(tree, "Old").identifier
    assert reconcile_root_outputs(tree, _body()) is None
    assert len(tree.nodes) == 0
    assert tree.interface.items_tree[0].identifier == identifier


def _compile(tree, source):
    """Compile through the public facade and return the authoritative result."""
    from NodeForge.workflow import compiler
    return compiler.compile_source_in_tree(source, tree, module_context="text:root-output")


def _schema(tree):
    """Read the ordered output direction and persistent identifiers."""
    return tuple((item.name, item.identifier) for item in tree.interface.items_tree
                 if item.item_type == "SOCKET" and item.in_out == "OUTPUT")


def test_successive_authored_scripts_replace_output_and_ordinary_nodes():
    """A newly compiled function result wholly replaces the previous root output."""
    from NodeForge.blender.interface import _interface_signature

    root = bpy.data.node_groups.new("Output successive", "GeometryNodeTree")
    _socket(root, "Geometry")
    initial_id = _schema(root)[0][1]
    root = _compile(root, "def old() -> Geometry:\n    return cube(1)\na=old()\noutput(a)").published_tree
    assert _schema(root) == (("Geometry", initial_id),)
    assert len(root.links) == 1
    root = _compile(root, "def new() -> Geometry:\n    return cube(2)\nb=new()\noutput(b)").published_tree
    assert _schema(root) == (("Geometry", initial_id),)
    assert len(root.links) == 1
    assert root.links[0].from_node.node_tree.get("nodeforge_module_name") == "new"
    root = _compile(root, 'a=cube(1)\noutput({"Before":a})\na=cube(2)\noutput({"After":a})').published_tree
    assert [name for name, _ in _schema(root)] == ["Before", "After"]
    assert len(root.links) == 2 and root.links[0].from_node != root.links[1].from_node
    signature = _interface_signature(root)
    root = _compile(root, 'a=cube(1)').published_tree
    assert _interface_signature(root) == signature


def test_structural_output_preserves_manual_graph_and_clears_old_edges():
    """Structural-only output retains ordinary graph, inputs, and unrelated links."""
    root = bpy.data.node_groups.new("Output structural", "GeometryNodeTree")
    input_id = _socket(root, "Incoming", "INPUT").identifier
    old = _socket(root, "Geometry").identifier
    stale = _socket(root, "Stale").identifier
    inp = root.nodes.new("NodeGroupInput")
    out = root.nodes.new("NodeGroupOutput")
    inactive = root.nodes.new("NodeGroupOutput")
    out.is_active_output = True
    manual = root.nodes.new("GeometryNodeTransform")
    manual.location = (123, 456)
    manual_name = manual.name
    root.links.new(inp.outputs[input_id], manual.inputs["Geometry"]).is_muted = True
    root.links.new(manual.outputs["Geometry"], out.inputs[old])
    root.links.new(inp.outputs[input_id], inactive.inputs[stale]).is_muted = True
    result = _compile(root, 'geo=node("NodeGroupInput", output="Incoming", typ=Geometry)\noutput(geo)')
    root = result.published_tree
    assert result.outcome == "GROUPS_ONLY" and result.skipped_boundary_links == 0
    assert _schema(root) == (("Geometry", old),)
    assert len(root.nodes) == 4
    assert tuple(root.nodes.get(manual_name).location) == (123, 456)
    assert len(root.links) == 2
    authored = [edge for edge in root.links if edge.to_node.bl_idname == "NodeGroupOutput"]
    assert len(authored) == 1 and authored[0].to_node.is_active_output
    assert authored[0].from_node.bl_idname == "NodeGroupInput" and not authored[0].is_muted
    assert any(edge.is_muted for edge in root.links if edge.to_node.bl_idname != "NodeGroupOutput")


def test_late_output_failure_preserves_original_and_muted_link(monkeypatch, tree):
    """Failed final verification never changes authoritative roots or their resources."""
    from NodeForge.blender import root_outputs
    from NodeForge.workflow.root_update import RootUpdateError

    input_id = _socket(tree, "Incoming", "INPUT").identifier
    output_id = _socket(tree, "Geometry").identifier
    inp = tree.nodes.new("NodeGroupInput")
    out = tree.nodes.new("NodeGroupOutput")
    tree.links.new(inp.outputs[input_id], out.inputs[output_id]).is_muted = True
    before = {group.as_pointer() for group in bpy.data.node_groups}
    original = root_outputs.verify_root_outputs
    calls = 0

    def fail(*args):
        """Fail only after binding and local reconciliation are complete."""
        nonlocal calls
        original(*args)
        calls += 1
        if calls == 2:
            raise RuntimeError("late output fault")

    monkeypatch.setattr(root_outputs, "verify_root_outputs", fail)
    monkeypatch.setattr(root_update, "verify_root_outputs", fail)
    with pytest.raises(RootUpdateError, match="late output fault") as caught:
        _compile(tree, 'output(cube(1))')
    assert not caught.value.may_have_mutated
    assert _schema(tree) == (("Geometry", output_id),)
    assert len(tree.links) == 1 and tree.links[0].is_muted
    assert {group.as_pointer() for group in bpy.data.node_groups} == before


def test_modifier_uses_first_geometry_output():
    """The modifier evaluates only the first physical output, without auto-joining."""
    root = bpy.data.node_groups.new("Output evaluated", "GeometryNodeTree")
    obj = bpy.data.objects.new("Output evaluated", bpy.data.meshes.new("Output evaluated"))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("Nodes", "NODES")
    modifier.node_group = root
    try:
        for order, size in (("small,large", 2.0), ("large,small", 6.0)):
            root = _compile(root, f"small=cube(2)\nlarge=cube(6)\noutput({order})").published_tree
            assert modifier.node_group == root
            assert len(root.links) == 2
            bpy.context.view_layer.update()
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            try:
                assert len(mesh.vertices) == 8
                xs = [vertex.co.x for vertex in mesh.vertices]
                assert max(xs) - min(xs) == pytest.approx(size)
            finally:
                evaluated.to_mesh_clear()
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)


def test_structural_output_retains_manifest_and_resource_identity():
    """Preserving ordinary nodes preserves exact old generated registrations."""
    import tempfile
    from NodeForge.blender.generated_resources import GROUP_MANIFEST_PROP, read_group_manifest
    from test_root_extension_materialization import _package

    with tempfile.TemporaryDirectory() as tmp:
        _package(tmp)
        root = bpy.data.node_groups.new("Output resources", "GeometryNodeTree")
        _socket(root, "Incoming", "INPUT")
        root = _compile(root, "from packages import dynamic\nr=foo(1.0)\na=r.double").published_tree
        manifest = read_group_manifest(root)
        assert manifest["resources"]
        serialized = root[GROUP_MANIFEST_PROP]
        root = _compile(root, 'a=node("NodeGroupInput", output="Incoming", typ=Geometry)\noutput(a)').published_tree
        assert root[GROUP_MANIFEST_PROP] == serialized
        assert read_group_manifest(root) == manifest
        assert any(node.bl_idname == "ShaderNodeMath" for node in root.nodes)
        root = _compile(root, 'output(cube(1))').published_tree
        assert not read_group_manifest(root)["resources"]


def test_retained_manifest_union_keeps_reference_generations(tree):
    """Union new registrations without losing old generation or provenance."""
    from NodeForge.blender.generated_resources import (
        GROUP_MANIFEST_PROP, GeneratedResourceRef, GeneratedResourceTransaction, build_manifest,
    )
    from NodeForge.workflow.root_update import _retained_root_manifest

    old = GeneratedResourceRef("MESH", "Old", "owner", "previous", "old").to_dict()
    previous = build_manifest("owner", [old], generation_uuid="previous")
    transaction = GeneratedResourceTransaction("owner", generation_uuid="new")
    ref = GeneratedResourceRef("MESH", "New", "owner", "new", "new")
    transaction.resources.append(ref)
    combined = _retained_root_manifest(tree, previous, transaction)
    assert combined["resources"] == [old, ref.to_dict()]
    assert combined["generation_uuid"] == "previous"
    tree[GROUP_MANIFEST_PROP] = "broken"
    with pytest.raises(CompileError, match="unreadable"):
        _retained_root_manifest(tree, None, transaction)


def test_external_consumers_preserve_only_compatible_ids():
    """Native root replacement never transfers an obsolete socket's consumer."""
    root = bpy.data.node_groups.new("Output external root", "GeometryNodeTree")
    keep_id = _socket(root, "Keep").identifier
    remove_id = _socket(root, "Remove").identifier
    outer = bpy.data.node_groups.new("Output external outer", "GeometryNodeTree")
    group = outer.nodes.new("GeometryNodeGroup")
    group.node_tree = root
    keep, remove = (outer.nodes.new("GeometryNodeTransform") for _ in range(2))
    outer.links.new(group.outputs[keep_id], keep.inputs["Geometry"]).is_muted = True
    outer.links.new(group.outputs[remove_id], remove.inputs["Geometry"])
    root = _compile(root, 'output({"New":cube(3),"Keep":cube(1)})').published_tree
    assert group.node_tree == root and _schema(root)[1] == ("Keep", keep_id)
    assert len(outer.links) == 1 and outer.links[0].to_node == keep
    assert outer.links[0].from_socket.identifier == keep_id and outer.links[0].is_muted
    assert not remove.inputs["Geometry"].is_linked
    root = _compile(root, 'output({"Keep":cube(4),"New":cube(1)})').published_tree
    assert len(outer.links) == 1 and outer.links[0].from_socket.identifier == keep_id


@pytest.mark.parametrize("kind", ["LOCAL", "EXAMPLES"])
def test_full_disk_module_authorizes_output(kind, tmp_path):
    """Full selected disk modules use the same root-only output contract as Text."""
    from NodeForge.workflow import compiler
    from NodeForge.core.compiler_identities import ModuleId

    root = bpy.data.node_groups.new("Output disk " + kind, "GeometryNodeTree")
    path = tmp_path / "output.nf"
    source = 'def shape() -> Geometry:\n    return cube(2)\noutput(shape())'
    path.write_text(source)
    module_id = ModuleId(kind, str(path.resolve()))
    attempt = compiler.prepare_direct_source(source, root, source_module_id=module_id)
    root = compiler.publish_prepared_source(attempt, root).published_tree
    assert [name for name, _ in _schema(root)] == ["Geometry"]
    assert len(root.links) == 1


def test_structural_only_output_plus_definition_rebind():
    """Existing manual and generated nodes survive structural-only mixed scripts."""
    root = bpy.data.node_groups.new("Output mixed structural", "GeometryNodeTree")
    _socket(root, "Incoming", "INPUT")
    declaration = "def entry(size: Float = 1.0) -> Geometry:\n    return cube(size)\n"
    root = _compile(root, declaration).published_tree
    placed = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    name = placed.name
    placed.inputs[0].default_value = 8.0
    placed.location = (100, -250)
    source = declaration.replace("1.0", "2.0") + 'a=node("NodeGroupInput", output="Incoming", typ=Geometry)\noutput(a)\n'
    for _ in range(2):
        result = _compile(root, source)
        root = result.published_tree
        assert result.outcome == "GROUPS_ONLY"
        assert len([n for n in root.nodes if n.bl_idname == "GeometryNodeGroup"]) == 1
        placed = root.nodes[name]
        assert tuple(placed.location) == (100, -250) and placed.inputs[0].default_value == 8.0
        assert len(root.links) == 1


def test_output_popup_has_three_forms_and_no_expression_return():
    """The actual popup renders all three forms and the root-only constraint."""
    from NodeForge.editor.blender_ui import _popup_rows
    from NodeForge.editor.intelligence import Assistance, _root_output_signatures

    rows = _popup_rows(Assistance(signatures=_root_output_signatures()), 0, 500)
    assert [row[0] for row in rows[:3]] == [
        "output(geometry)", "output(a, b, ...)", 'output({"Label": geometry, ...})',
    ]
    assert any("Top-level only" in label and "Geometry" in label for label, _, _ in rows)
    assert all("→" not in label for label, _, _ in rows)


def test_imported_module_and_selected_reload_do_not_publish_root_outputs(tmp_path, monkeypatch):
    """Only compiling a full root executes its output directives."""
    from NodeForge.workflow import compiler
    from NodeForge.environment import local_sources

    folder = tmp_path / "local"
    folder.mkdir()
    path = folder / "shapes.nf"
    path.write_text('def shape() -> Geometry:\n    return cube(2)\noutput({"Ignored":cube(99)})\n')
    monkeypatch.setattr(local_sources, "_catalog_input_paths", lambda: ((folder,), ()))
    root = bpy.data.node_groups.new("Output import", "GeometryNodeTree")
    root = _compile(root, 'from local.shapes import shape\noutput(shape())').published_tree
    assert [name for name, _ in _schema(root)] == ["Geometry"]
    call = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    previous = _schema(root)
    path.write_text('def shape() -> Geometry:\n    return cube(3)\noutput({"Changed":cube(100)})\n')
    replacement = compiler.update_library_catalog_group(call.node_tree)
    assert call.node_tree == replacement
    assert _schema(root) == previous and len(root.links) == 1
    assert not any(node.bl_idname == "GeometryNodeMeshCube" for node in root.nodes)
    assert [name for name, _ in _schema(replacement)] != ["Changed"]


def test_late_mixed_output_failure_preserves_child_consumers_and_resources(tmp_path, monkeypatch):
    """A late prepublication rejection discards staged child/mesh IDs only."""
    from NodeForge.blender import root_outputs
    from NodeForge.blender.generated_resources import read_group_manifest
    from NodeForge.workflow.root_update import RootUpdateError
    from test_root_extension_materialization import _package

    _package(tmp_path)
    root = bpy.data.node_groups.new("Output failed mixed", "GeometryNodeTree")
    source = ("from packages import dynamic\nr=foo(1.0)\na=r.double\n"
              "def shape() -> Geometry:\n    return cube(1)\noutput(shape())")
    root = _compile(root, source).published_tree
    call = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    old_child = call.node_tree
    outside = bpy.data.node_groups.new("Output failed consumer", "GeometryNodeTree")
    consumer = outside.nodes.new("GeometryNodeGroup")
    consumer.node_tree = old_child
    before_groups = {group.as_pointer() for group in bpy.data.node_groups}
    before_meshes = {mesh.as_pointer() for mesh in bpy.data.meshes}
    before_schema, before_manifest = _schema(root), read_group_manifest(root)
    original = root_outputs.verify_root_outputs
    calls = 0

    def fail(*args):
        """Inject a fault at final validation rather than during lowering."""
        nonlocal calls
        original(*args)
        calls += 1
        if calls == 2:
            raise RuntimeError("late mixed fault")

    monkeypatch.setattr(root_outputs, "verify_root_outputs", fail)
    monkeypatch.setattr(root_update, "verify_root_outputs", fail)
    with pytest.raises(RootUpdateError, match="late mixed fault") as error:
        _compile(root, source.replace("cube(1)", "cube(4)").replace("output(shape())", 'output({"Other":shape()})'))
    assert not error.value.may_have_mutated
    assert _schema(root) == before_schema and read_group_manifest(root) == before_manifest
    assert call.node_tree == old_child and consumer.node_tree == old_child
    assert {group.as_pointer() for group in bpy.data.node_groups} == before_groups
    assert {mesh.as_pointer() for mesh in bpy.data.meshes} == before_meshes


def test_unicode_positional_labels_and_exact_id_reuse():
    """Labels preserve spelling while NFKC-equivalent names resolve one binding."""
    root = bpy.data.node_groups.new("Output Unicode labels", "GeometryNodeTree")
    root = _compile(root, "K=cube(1)\na=cube(2)\noutput(K,a)").published_tree
    old = dict(_schema(root))
    assert list(old) == ["K", "a"]
    root = _compile(root, "a=cube(2)\noutput(a,ａ)").published_tree
    new = dict(_schema(root))
    assert list(new) == ["a", "ａ"]
    assert new["a"] == old["a"] and new["ａ"] not in old.values()
    assert len(root.links) == 2
    assert root.links[0].from_socket == root.links[1].from_socket
    root = _compile(root, 'a=cube(2)\noutput({"ａ":a,"a":a})').published_tree
    assert _schema(root) == (("ａ", new["ａ"]), ("a", new["a"]))


@pytest.mark.parametrize("flags", [(False,), (False, False), (True, True)])
def test_malformed_endpoint_activation_rejected_before_mutation(tree, monkeypatch, flags):
    """Inject invalid activation readback that regular Blender RNA repairs automatically."""
    from NodeForge.blender import root_outputs

    original = _socket(tree, "Original").identifier
    actual = tree.nodes.new("NodeGroupOutput")
    nodes = tuple(tree.nodes)
    monkeypatch.setattr(root_outputs, "_endpoints",
                        lambda _: tuple(SimpleNamespace(is_active_output=flag) for flag in flags))
    with pytest.raises(CompileError, match="exactly one active Group Output"):
        reconcile_root_outputs(tree, _body("Replacement"))
    assert _schema(tree) == (("Original", original),)
    assert tuple(tree.nodes) == nodes and actual.is_active_output


def test_partial_interface_allocation_discards_private_tree(tree, monkeypatch):
    """Raise after native socket creation, before its identifier reaches the planner."""
    from NodeForge.blender import root_outputs
    from NodeForge.workflow.root_update import RootUpdateError

    input_id = _socket(tree, "Input", "INPUT").identifier
    output_id = _socket(tree, "Original").identifier
    inlet = tree.nodes.new("NodeGroupInput")
    outlet = tree.nodes.new("NodeGroupOutput")
    tree.links.new(inlet.outputs[input_id], outlet.inputs[output_id]).is_muted = True
    before = {group.as_pointer() for group in bpy.data.node_groups}
    original = root_outputs.reconcile_root_outputs
    created = []

    class FailingInterface:
        """Delegate to RNA but raise before returning the newly created socket."""

        def __init__(self, interface):
            """Keep the actual working tree's interface as the delegate."""
            self.interface = interface

        def __getattr__(self, name):
            """Preserve all other native interface operations."""
            return getattr(self.interface, name)

        def new_socket(self, **kwargs):
            """Create the physical element, then simulate a failed return."""
            item = self.interface.new_socket(**kwargs)
            created.append(item.identifier)
            assert item in tuple(self.interface.items_tree)
            raise RuntimeError("partial output socket allocation")

    def fail(working, body):
        """Inject only at the private interface boundary."""
        assert working != tree
        proxy = SimpleNamespace(interface=FailingInterface(working.interface),
                                nodes=working.nodes, links=working.links)
        return original(proxy, body)

    monkeypatch.setattr(root_candidate, "reconcile_root_outputs", fail)
    with pytest.raises(RootUpdateError, match="partial output socket allocation") as caught:
        _compile(tree, 'output({"Replacement":cube(1)})')
    assert created and not caught.value.may_have_mutated
    assert _schema(tree) == (("Original", output_id),)
    assert len(tree.links) == 1 and tree.links[0].is_muted
    assert {group.as_pointer() for group in bpy.data.node_groups} == before
