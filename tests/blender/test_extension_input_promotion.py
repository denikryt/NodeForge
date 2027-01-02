"""Physical root input promotion through ordinary extension and root publication paths."""

import json
from pathlib import Path

import bpy
import pytest

from NodeForge.workflow import compiler
from NodeForge.environment import packages
from NodeForge.workflow.root_update import RootUpdateError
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
    (owner / "interface.py").write_text(_SEMANTIC_INTERFACE.replace("from typing import Annotated", "from typing import Annotated, overload").replace(
        'from NodeForge import Float, Int, DynamicResults, EvaluationMode',
        'from NodeForge import Float, Int, DynamicResults, EvaluationMode, Object, Material, Bool, Vector, Rotation, Color, String, Geometry'
    ).replace('"fail": None}', '"fail": None, "typed": ".backend:typed", "choose": ".backend:choose"}') + """
R = EvaluationMode.RUNTIME_ONLY
def typed(obj: Annotated[Object,R]=None, material: Annotated[Material,R]=None,
          enabled: Annotated[Bool,R]=None, count: Annotated[Int,R]=None,
          vector: Annotated[Vector,R]=None, rotation: Annotated[Rotation,R]=None,
          color: Annotated[Color,R]=None, text: Annotated[String,R]=None) -> Geometry: ...
@overload
def choose(value: Annotated[Float,R]) -> Float: ...
@overload
def choose(value: Annotated[Int,R]) -> Int: ...
def choose(*args, **kwargs): ...
""")
    (owner / "semantic.py").write_text(_SEMANTIC_IMPL)
    (owner / "backend.py").write_text("""
from NodeForge.nf_types import NFType
from NodeForge.extension_api import ExtensionBackendValue

def render(context, state):
    a, b = state.part.base, state.part.size
    assert isinstance(a, ExtensionBackendValue) and isinstance(b, ExtensionBackendValue)
    node = context.group.nodes.new("ShaderNodeMath")
    node.operation = "MULTIPLY"
    context.group.links.new(a.socket, node.inputs[0])
    context.group.links.new(b.socket, node.inputs[1])
    return {"result": context.value(node.outputs[0], NFType.FLOAT)}

def choose(context, value): return value
def direct(context, value): return value
def physical(context, state): return state.part.base

def typed(context, *values):
    for value, typ in zip(values, (NFType.OBJECT, NFType.MATERIAL, NFType.BOOL,
                                     NFType.INT, NFType.VECTOR, NFType.ROTATION,
                                     NFType.COLOR, NFType.STRING)):
        assert isinstance(value, ExtensionBackendValue)
        assert value.typ is typ and value.socket.is_output
    node = context.group.nodes.new("GeometryNodeMeshCube")
    return context.value(node.outputs["Mesh"], NFType.GEOMETRY)
""")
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


def _volume(obj):
    """Evaluate the real modifier mesh and calculate its enclosed volume."""
    import bmesh

    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return bm.calc_volume(signed=False)
    finally:
        bm.free()
        evaluated.to_mesh_clear()


def _object_with_cube(root):
    """Create a real incoming mesh and attach the test root modifier."""
    import bmesh

    mesh = bpy.data.meshes.new("Promotion Cube")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Promotion Cube", mesh)
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("Geometry Nodes", "NODES")
    modifier.node_group = root
    return obj, mesh, modifier


@pytest.mark.parametrize("inline", [False, True])
@pytest.mark.parametrize("bulk", [False, True])
def test_modeling_hole_promotion_changes_evaluated_geometry(inline, bulk):
    """Real package contract, indexed IR, native inputs and edited runtime geometry."""
    from NodeForge.core.nf_types import NFType
    from NodeForge.semantic.ir import IRCall, IRInputDeclaration

    packages.install_package_directory(Path(__file__).resolve().parents[2] / "packages" / "modeling")
    root = bpy.data.node_groups.new("Modeling Hole Promotion", "GeometryNodeTree")
    obsolete = root.interface.new_socket(name="Old", in_out="INPUT", socket_type="NodeSocketFloat").identifier
    root.interface.new_panel("Preserved")
    obj, mesh, modifier = _object_with_cube(root)
    try:
        arguments = "geometry=cube(2.0), **input()" if bulk else (
            'geometry=input(Geometry), segments=input(name="Resolution"), depth=input(2.0), radius=input()'
        )
        source = f"from packages import modeling as m\noutput(m.hole({arguments}, __inline__={inline}))"
        attempt = compiler.prepare_direct_source(source, root)
        declarations = [stmt for stmt in attempt.prepared.body.statements if isinstance(stmt, IRInputDeclaration)]
        expected = ["radius", "depth", "origin", "axis", "segments"] if bulk else ["Geometry", "radius", "depth", "Resolution"]
        assert [d.display_name for d in declarations] == expected
        defaults = [d.default for d in declarations]
        if bulk:
            assert defaults[:2] == pytest.approx([0.1, 1.0])
            assert defaults[2:] == [(0.0, 0.0, 0.0), (0.0, 0.0, 1.0), 64]
        else:
            assert defaults[0] is None and defaults[1:3] == pytest.approx([0.1, 2.0]) and defaults[3] == 64
        operations = [op for stmt in attempt.prepared.body.statements if hasattr(stmt, "value") for op in stmt.value.operations]
        call, = [op for op in operations if isinstance(op, IRCall) and op.target.extension_callable_id is not None]
        assert [(a.parameter_index, a.value.typ) for a in call.arguments] == (
            [(0, NFType.GEOMETRY), (1, NFType.FLOAT), (2, NFType.FLOAT), (3, NFType.VECTOR), (4, NFType.VECTOR), (5, NFType.INT)]
            if bulk else [(0, NFType.GEOMETRY), (1, NFType.FLOAT), (2, NFType.FLOAT), (5, NFType.INT)])
        assert [(a.parameter_index, a.value) for a in call.static_arguments if a.parameter_index == 6] == [(6, "EXACT")]
        result = compiler.publish_prepared_source(attempt, root)
        root = result.published_tree
        assert result.outcome == "ROOT_REPLACEMENT"
        assert [name for name, _, _ in _inputs(root)] == expected and obsolete not in [i for _, i, _ in _inputs(root)]
        physical = root if inline else next(n.node_tree for n in root.nodes if n.bl_idname == "GeometryNodeGroup")
        boolean, = [node for node in physical.nodes if node.bl_idname == "GeometryNodeMeshBoolean"]
        assert boolean.solver == "EXACT"
        assert any(node.bl_idname == "GeometryNodeMeshCylinder" for node in physical.nodes)
        radius_id = next(identifier for name, identifier, _ in _inputs(root) if name == "radius")
        volume = _volume(obj)
        assert 0.0 < volume < 8.0
        getattr(modifier.properties.inputs, radius_id).value = 0.4
        obj.update_tag()
        assert _volume(obj) < volume - 0.1
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.node_groups.remove(root)


def test_modeling_recompile_native_values_and_rollback():
    """Retain native IDs and user values, remove obsolete slots, and roll back failures."""
    from NodeForge.core.errors import CompileError

    packages.install_package_directory(Path(__file__).resolve().parents[2] / "packages" / "modeling")
    root = bpy.data.node_groups.new("Modeling Promotion Recompile", "GeometryNodeTree")
    root.interface.new_panel("Keep Panel")
    obj, mesh, modifier = _object_with_cube(root)
    caller = bpy.data.node_groups.new("Promotion Caller", "GeometryNodeTree")
    prefix = "from packages import modeling as m\n"
    try:
        root = compiler.compile_source_in_tree(prefix + "output(m.hole(cube(2.0), **input()))", root).published_tree
        old = dict((name, identifier) for name, identifier, _ in _inputs(root))
        out_id = next(i.identifier for i in root.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "OUTPUT")
        call = caller.nodes.new("GeometryNodeGroup")
        call.node_tree = root
        call.inputs[old["radius"]].default_value = 0.35
        getattr(modifier.properties.inputs, old["radius"]).value = 0.4
        obj.update_tag()
        root = compiler.compile_source_in_tree(prefix + "output(m.hole(cube(2.0), radius=input(0.2), depth=input()))", root).published_tree
        assert _inputs(root) == [("radius", old["radius"], "NodeSocketFloat"), ("depth", old["depth"], "NodeSocketFloat")]
        assert call.node_tree == root and call.inputs[old["radius"]].default_value == pytest.approx(0.35)
        assert getattr(modifier.properties.inputs, old["radius"]).value == pytest.approx(0.4)
        assert next(i.identifier for i in root.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "OUTPUT") == out_id
        assert any(i.item_type == "PANEL" and i.name == "Keep Panel" for i in root.interface.items_tree)
        schema = _inputs(root)
        root = compiler.compile_source_in_tree(prefix + "output(m.hole(cube(2.0), radius=0.2))", root).published_tree
        assert _inputs(root) == schema
        before = tuple(root.nodes), tuple(root.links), _inputs(root)
        groups = {g.as_pointer() for g in bpy.data.node_groups}
        meshes = {m.as_pointer() for m in bpy.data.meshes}
        for invalid in (
            "output(m.hole(cube(2.0), solver=input(), **input()))",
            "output(m.hole(cube(2.0), solver='BAD', **input()))",
        ):
            with pytest.raises((CompileError, RootUpdateError)):
                compiler.compile_source_in_tree(prefix + invalid, root)
            assert (tuple(root.nodes), tuple(root.links), _inputs(root)) == before
            assert {g.as_pointer() for g in bpy.data.node_groups} == groups
            assert {m.as_pointer() for m in bpy.data.meshes} == meshes
            assert call.node_tree == root and call.inputs[old["radius"]].default_value == pytest.approx(0.35)
            assert getattr(modifier.properties.inputs, old["radius"]).value == pytest.approx(0.4)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.node_groups.remove(caller)
        bpy.data.node_groups.remove(root)


@pytest.mark.parametrize("inline", [False, True])
def test_mixed_semantic_backend_promoted_dependencies_are_real_sockets(tmp_path, inline):
    """Persistent semantic records and dynamic named results transport runtime sockets."""
    from NodeForge.tests.blender.test_root_input_publication import _evaluated_width

    _install_semantic(tmp_path)
    root = bpy.data.node_groups.new("Mixed Promotion", "GeometryNodeTree")
    obj, mesh, modifier = _object_with_cube(root)
    try:
        source = (
            "from packages import promotion as m\n"
            "part=m.make_part(input(2.0), 1.0)\n"
            f"r=m.render(part, scale=input(3.0), __inline__={inline})\n"
            "output(cube(r.result))"
        )
        root = compiler.compile_source_in_tree(source, root).published_tree
        assert [name for name, _, _ in _inputs(root)] == ["base", "scale"]
        assert _evaluated_width(obj) == pytest.approx(6.0)
        scale_id = _inputs(root)[1][1]
        getattr(modifier.properties.inputs, scale_id).value = 4.0
        obj.update_tag()
        assert _evaluated_width(obj) == pytest.approx(8.0)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        bpy.data.node_groups.remove(root)


@pytest.mark.parametrize("inline", [False, True])
def test_all_configurable_types_reach_backend_as_real_values(tmp_path, inline):
    """No-default Object/Material and other configurable sockets keep exact physical types."""
    _install_semantic(tmp_path)
    root = bpy.data.node_groups.new("All Promotion Types", "GeometryNodeTree")
    try:
        source = (
            "from packages import promotion as m\n"
            f"output(m.typed(**input(), __inline__={inline}))"
        )
        root = compiler.compile_source_in_tree(source, root).published_tree
        assert [(name, typ) for name, _, typ in _inputs(root)] == [
            ("obj", "NodeSocketObject"), ("material", "NodeSocketMaterial"), ("enabled", "NodeSocketBool"),
            ("count", "NodeSocketInt"), ("vector", "NodeSocketVector"), ("rotation", "NodeSocketRotation"),
            ("color", "NodeSocketColor"), ("text", "NodeSocketString")]
    finally:
        bpy.data.node_groups.remove(root)


def test_ambiguous_promotion_overload_leaves_original_native_tree(tmp_path):
    """An unresolved overload cannot author inputs or disturb the live tree."""
    from NodeForge.core.errors import CompileError

    _install_semantic(tmp_path)
    root, old, output, panel = _manual_root()
    before = _inputs(root), tuple(root.nodes), tuple(root.links), tuple(root.interface.items_tree)
    groups = {g.as_pointer() for g in bpy.data.node_groups}
    try:
        with pytest.raises(CompileError, match="ambiguous"):
            compiler.compile_source_in_tree(
                "from packages import promotion as m\nvalue=m.choose(**input())\noutput(cube(value))", root,
            )
        assert (_inputs(root), tuple(root.nodes), tuple(root.links), tuple(root.interface.items_tree)) == before
        assert {g.as_pointer() for g in bpy.data.node_groups} == groups
    finally:
        bpy.data.node_groups.remove(root)
