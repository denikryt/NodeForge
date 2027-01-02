"""End-to-end root input compilation through the ordinary native publisher."""

import bpy
import pytest

from NodeForge.workflow import root_update
from NodeForge.blender import root_candidate
from NodeForge.workflow import compiler
from NodeForge.workflow.root_update import RootUpdateError
from NodeForge.tests.blender.test_root_input_schema import _inputs


def _compile(tree, source):
    """Execute the ordinary root compiler, returning Core's authoritative tree."""
    return compiler.compile_source_in_tree(source, tree, module_context="root-input-tests")


def _socket(tree, name, typ="NodeSocketGeometry", direction="INPUT"):
    """Create an interface item for an existing manual root."""
    return tree.interface.new_socket(name=name, socket_type=typ, in_out=direction)


def _evaluated_width(obj):
    """Read the real evaluated mesh's width through Blender's depsgraph."""
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        values = [vertex.co.x for vertex in mesh.vertices]
        return max(values)-min(values)
    finally:
        evaluated.to_mesh_clear()


def test_declared_modifier_default_and_compatible_override():
    """Publish a new configurable value; retained native modifier overrides survive."""
    root = bpy.data.node_groups.new("RootInputModifier", "GeometryNodeTree")
    obj = bpy.data.objects.new("RootInputModifier", bpy.data.meshes.new("RootInputModifier"))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("Nodes", "NODES")
    modifier.node_group = root
    try:
        _socket(root, "Geometry")
        result = _compile(root, 'size=input(2.0,name="Size")\noutput(cube(size))')
        root = result.published_tree
        assert modifier.node_group == root
        assert result.outcome == "ROOT_REPLACEMENT"
        [(name, identifier, kind)] = _inputs(root)
        assert (name, kind) == ("Size", "NodeSocketFloat")
        assert getattr(modifier.properties.inputs, identifier).value == pytest.approx(2.0)
        assert _evaluated_width(obj) == pytest.approx(2.0)
        getattr(modifier.properties.inputs, identifier).value = 5.0
        obj.update_tag()
        assert _evaluated_width(obj) == pytest.approx(5.0)
        root = _compile(root, 's=input(3.0,name="Size")\noutput(cube(s))').published_tree
        assert _inputs(root)[0][1] == identifier
        assert getattr(modifier.properties.inputs, identifier).value == pytest.approx(5.0)
        assert _evaluated_width(obj) == pytest.approx(5.0)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        if root.name in bpy.data.node_groups:
            bpy.data.node_groups.remove(root)


def test_structural_input_output_and_manual_graph():
    """Passive declarations and direct incoming Geometry retain ordinary topology."""
    root = bpy.data.node_groups.new("RootInputStructural", "GeometryNodeTree")
    geo = _socket(root, "Incoming").identifier
    gone = _socket(root, "Old", "NodeSocketFloat").identifier
    out_id = _socket(root, "Geometry", direction="OUTPUT").identifier
    inlet = root.nodes.new("NodeGroupInput")
    outlet = root.nodes.new("NodeGroupOutput")
    manual = root.nodes.new("GeometryNodeTransform")
    manual.name = "Manual"
    manual.location = (120, 170)
    root.links.new(inlet.outputs[geo], manual.inputs["Geometry"]).is_muted = True
    root.links.new(manual.outputs[0], outlet.inputs[out_id])
    result = _compile(root, "g=input(Geometry)\nsize=input(2.0)\noutput(g)")
    root = result.published_tree
    try:
        assert result.outcome == "GROUPS_ONLY"
        assert root.nodes["Manual"].location[:] == (120, 170)
        assert _inputs(root)[0][:2] == ("Incoming", geo)
        assert gone not in {item[1] for item in _inputs(root)}
        assert any(link.is_muted for link in root.links if link.to_node.name == "Manual")
        edges = [link for link in root.links if link.to_node.bl_idname == "NodeGroupOutput"]
        assert len(edges) == 1 and edges[0].from_socket.identifier == geo
        assert edges[0].to_socket.identifier == out_id
        # Inactive INPUT direction remains intact.
        before = _inputs(root)
        root = _compile(root, "output(cube(1.0))").published_tree
        assert _inputs(root) == before
    finally:
        bpy.data.node_groups.remove(root)


@pytest.mark.parametrize("inline", [False,True])
def test_typed_promotion_grouped_and_inline(inline):
    """Bulk promotion follows logical signature labels and evaluated default."""
    root = bpy.data.node_groups.new("RootInputPromotion", "GeometryNodeTree")
    obj = bpy.data.objects.new("RootInputPromotion", bpy.data.meshes.new("RootInputPromotion"))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("Nodes", "NODES")
    modifier.node_group = root
    try:
        source = f'def f(size: Float["Size"]=2.0, count: Int=3, __inline__={inline}):\n    return cube(size)\noutput(f(**input()))'
        root = _compile(root, source).published_tree
        assert [item[0] for item in _inputs(root)] == ["Size","count"]
        assert _evaluated_width(obj) == pytest.approx(2.0)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.node_groups.remove(root)


def test_invalid_removed_id_fails_without_publishing():
    """A removed identifier cannot resolve in the final working schema."""
    root = bpy.data.node_groups.new("RootInputRollback", "GeometryNodeTree")
    old = _socket(root, "Size", "NodeSocketInt").identifier
    old_schema = _inputs(root)
    inventory = {tree.as_pointer() for tree in bpy.data.node_groups}
    try:
        with pytest.raises(RootUpdateError) as caught:
            _compile(root, f'size=input(2.0,name="Size")\nold=node("NodeGroupInput",output=ID({old!r}),typ=Int)')
        assert not caught.value.may_have_mutated
        assert _inputs(root) == old_schema
        assert {tree.as_pointer() for tree in bpy.data.node_groups} == inventory
    finally:
        bpy.data.node_groups.remove(root)


def test_native_external_instance_and_modifier_attribute_mode():
    """Compatible external users and field settings follow the retained native ID."""
    root = bpy.data.node_groups.new("RootInputExternal", "GeometryNodeTree")
    obj = bpy.data.objects.new("RootInputExternal", bpy.data.meshes.new("RootInputExternal"))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new("Nodes", "NODES")
    mod.node_group = root
    caller = bpy.data.node_groups.new("RootInputExternalCaller", "GeometryNodeTree")
    try:
        src = 'size=input(2.0,name="Size")\nheight=input(1.0,name="Height")\noutput(cube(size))'
        root = _compile(root, src).published_tree
        size_id, height_id = [item[1] for item in _inputs(root)]
        inst = caller.nodes.new("GeometryNodeGroup")
        inst.node_tree = root
        inst.inputs[size_id].default_value = 9.0
        value = caller.nodes.new("ShaderNodeValue")
        caller.links.new(value.outputs[0], inst.inputs[height_id])
        prop = getattr(mod.properties.inputs, height_id)
        prop.attribute_name = "custom_height"
        prop.type = "ATTRIBUTE"
        root = _compile(root, src.replace('2.0','4.0').replace('1.0','3.0')).published_tree
        assert inst.node_tree == root
        assert inst.inputs[size_id].default_value == pytest.approx(9.0)
        assert inst.inputs[height_id].is_linked
        assert getattr(mod.properties.inputs, height_id).type == "ATTRIBUTE"
        assert getattr(mod.properties.inputs, height_id).attribute_name == "custom_height"
        new = caller.nodes.new("GeometryNodeGroup")
        new.node_tree = root
        assert new.inputs[size_id].default_value == pytest.approx(4.0)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.node_groups.remove(caller)
        bpy.data.node_groups.remove(root)


def test_incoming_geometry_passthrough_removal_and_recreation():
    """Evaluate actual incoming mesh, then omit and re-request the primary."""
    root = bpy.data.node_groups.new("RootInputPassthrough", "GeometryNodeTree")
    mesh = bpy.data.meshes.new("RootInputPassthroughMesh")
    mesh.from_pydata([(-3,0,0),(3,0,0),(0,1,0)], [], [(0,1,2)])
    obj = bpy.data.objects.new("RootInputPassthrough", mesh)
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new("Nodes", "NODES")
    mod.node_group = root
    try:
        old = _socket(root, "Renamed").identifier
        root = _compile(root, "output(input(Geometry))").published_tree
        assert _inputs(root)[0][:2] == ("Renamed", old)
        assert _evaluated_width(obj) == pytest.approx(6.0)
        root = _compile(root, "size=input(2.0)\noutput(cube(size))").published_tree
        assert _evaluated_width(obj) == pytest.approx(2.0)
        assert old not in [item[1] for item in _inputs(root)]
        root = _compile(root, "output(input(Geometry))").published_tree
        assert _inputs(root)[0][0] == "Geometry"
        assert _evaluated_width(obj) == pytest.approx(6.0)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.node_groups.remove(root)


@pytest.mark.parametrize("kind", ["LOCAL", "EXAMPLES"])
def test_disk_root_input_authorization(kind, tmp_path):
    """Exact selected disk modules author the same root interface as Text."""
    from NodeForge.core.compiler_identities import ModuleId
    root = bpy.data.node_groups.new("Input disk " + kind, "GeometryNodeTree")
    path = tmp_path / "inputs.nf"
    source = 'def shape(size: Float["Size"]=2.0) -> Geometry:\n    return cube(size)\noutput(shape(**input()))'
    path.write_text(source)
    attempt = compiler.prepare_direct_source(path.read_text(), root,
                                            source_module_id=ModuleId(kind, str(path.resolve())))
    root = compiler.publish_prepared_source(attempt, root).published_tree
    assert [(name, typ) for name, _, typ in _inputs(root)] == [("Size", "NodeSocketFloat")]
    assert next(i for i in root.interface.items_tree if i.in_out == "INPUT").default_value == 2.0


def test_import_and_selected_reload_ignore_root_input(tmp_path, monkeypatch):
    """Import and selected group reload materialize definitions only."""
    from NodeForge.environment import local_sources
    folder = tmp_path / "local"
    folder.mkdir()
    path = folder / "shapes.nf"
    source = 'def shape(size: Float=2.0) -> Geometry:\n    return cube(size)\nignored=input(99.0)\noutput(shape(ignored))'
    path.write_text(source)
    monkeypatch.setattr(local_sources, "_catalog_input_paths", lambda: ((folder,), ()))
    root = bpy.data.node_groups.new("Input import", "GeometryNodeTree")
    root = _compile(root, 'from local.shapes import shape\noutput(shape(input()))').published_tree
    previous = _inputs(root)
    assert [i[0] for i in previous] == ["size"]
    call = next(n for n in root.nodes if n.bl_idname == "GeometryNodeGroup")
    path.write_text(source.replace("ignored", "changed").replace("2.0", "3.0"))
    replacement = compiler.update_library_catalog_group(call.node_tree)
    assert call.node_tree == replacement
    assert _inputs(root) == previous
    assert [i[0] for i in _inputs(replacement)] == ["size"]


def test_structural_input_retains_generated_manifest(tmp_path):
    """Interface-only reconciliation retains ordinary nodes and owned resources."""
    from NodeForge.blender.generated_resources import GROUP_MANIFEST_PROP, read_group_manifest
    from test_root_extension_materialization import _package
    _package(tmp_path)
    root = bpy.data.node_groups.new("Input retained resources", "GeometryNodeTree")
    root = _compile(root, 'from packages import dynamic\nr=foo(1.0)\na=r.double\nsize=input(2.0)').published_tree
    manifest = read_group_manifest(root)
    assert manifest["resources"]
    serialized = root[GROUP_MANIFEST_PROP]
    result = _compile(root, "size=input(4.0)\noutput(input(Geometry))")
    root = result.published_tree
    assert result.outcome == "GROUPS_ONLY"
    assert root[GROUP_MANIFEST_PROP] == serialized
    assert read_group_manifest(root) == manifest
    assert any(n.bl_idname == "ShaderNodeMath" for n in root.nodes)
    root = _compile(root, "size=input(2.0)\noutput(cube(size))").published_tree
    assert not read_group_manifest(root)["resources"]


def test_late_mixed_input_output_failure(tmp_path, monkeypatch):
    """Late staging failure does not remap root, child, or resource consumers."""
    from NodeForge.blender import root_outputs, group_backend
    from NodeForge.blender.generated_resources import read_group_manifest
    from test_root_extension_materialization import _package
    _package(tmp_path)
    root = bpy.data.node_groups.new("Input mixed fault", "GeometryNodeTree")
    source = ("from packages import dynamic\nr=foo(1.0)\na=r.double\n"
              "def shape(size: Float=1.0) -> Geometry:\n    return cube(size)\n"
              "size=input(2.0)\noutput(shape(size))")
    root = _compile(root, source).published_tree
    child = next(n.node_tree for n in root.nodes if n.bl_idname == "GeometryNodeGroup")
    outside = bpy.data.node_groups.new("Input fault consumers", "GeometryNodeTree")
    root_call = outside.nodes.new("GeometryNodeGroup")
    root_call.node_tree = root
    child_call = outside.nodes.new("GeometryNodeGroup")
    child_call.node_tree = child
    before = _inputs(root), read_group_manifest(root), tuple(root.nodes), tuple(root.links)
    groups = {g.as_pointer() for g in bpy.data.node_groups}
    meshes = {m.as_pointer() for m in bpy.data.meshes}
    verify = root_outputs.verify_root_outputs
    calls = []
    remaps = []
    native = group_backend.BlenderGroupBuildTransaction._remap_native

    def fail(*args):
        """Reject final schema after normal validation."""
        verify(*args)
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError("late input/output fault")

    def remap(*args):
        """Record any use of native remap before the fault."""
        remaps.append(1)
        return native(*args)

    monkeypatch.setattr(root_outputs, "verify_root_outputs", fail)
    monkeypatch.setattr(root_update, "verify_root_outputs", fail)
    monkeypatch.setattr(group_backend.BlenderGroupBuildTransaction, "_remap_native", remap)
    with pytest.raises(RootUpdateError, match="late input/output fault") as error:
        _compile(root, source.replace("input(2.0)", 'input(4.0,name="Other")').replace("cube(size)", "cube(size*2)"))
    assert not error.value.may_have_mutated and not remaps
    assert (_inputs(root), read_group_manifest(root), tuple(root.nodes), tuple(root.links)) == before
    assert root_call.node_tree == root and child_call.node_tree == child
    assert {g.as_pointer() for g in bpy.data.node_groups} == groups
    assert {m.as_pointer() for m in bpy.data.meshes} == meshes


@pytest.mark.parametrize("with_output", (False, True))
def test_schema_failure_before_body_preserves_original(with_output, monkeypatch):
    """The final input schema is staged before lowering and cannot mutate live users."""
    from NodeForge.blender import direct_composition, group_backend

    root = bpy.data.node_groups.new("Input schema fault", "GeometryNodeTree")
    obj = bpy.data.objects.new("Input schema owner", bpy.data.meshes.new("Input schema owner"))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("Nodes", "NODES")
    modifier.node_group = root
    root = _compile(root, 'size=input(2.0)\noutput(cube(size))').published_tree
    identifier = _inputs(root)[0][1]
    getattr(modifier.properties.inputs, identifier).value = 6.0
    obj.update_tag()
    before = _inputs(root), tuple(root.nodes), tuple(root.links)
    inventory = {g.as_pointer() for g in bpy.data.node_groups}
    assert _evaluated_width(obj) == pytest.approx(6.0)

    def fail(prepared, target, *args, **kwargs):
        """Inspect the final schema and fault before the body receives it."""
        assert target != root
        assert [(name, typ) for name, _, typ in _inputs(target)] == [("Other", "NodeSocketInt")]
        assert identifier not in [i[1] for i in _inputs(target)]
        assert kwargs["prebound_inputs"]
        raise RuntimeError("before body fault")

    monkeypatch.setattr(root_candidate, "lower_prepared_root_body", fail)
    monkeypatch.setattr(group_backend.BlenderGroupBuildTransaction, "_remap_native",
                        lambda *args: pytest.fail("unexpected native remap"))
    source = 'other=input(3,name="Other")' + ('\noutput(cube(other))' if with_output else '')
    with pytest.raises(RootUpdateError, match="before body fault") as error:
        _compile(root, source)
    assert not error.value.may_have_mutated
    assert (_inputs(root), tuple(root.nodes), tuple(root.links)) == before
    assert modifier.node_group == root
    assert getattr(modifier.properties.inputs, identifier).value == 6.0
    assert _evaluated_width(obj) == pytest.approx(6.0)
    assert {g.as_pointer() for g in bpy.data.node_groups} == inventory
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.node_groups.remove(root)


def test_native_partial_input_publication_does_not_reverse_remap(monkeypatch):
    """An actual native remap followed by failure preserves the published copy for Undo."""
    from NodeForge.blender import group_backend
    root = bpy.data.node_groups.new("Input partial publication", "GeometryNodeTree")
    caller = bpy.data.node_groups.new("Input partial caller", "GeometryNodeTree")
    inst = caller.nodes.new("GeometryNodeGroup")
    inst.node_tree = root
    root = _compile(root, "size=input(2.0)\noutput(cube(size))").published_tree
    remap = group_backend.BlenderGroupBuildTransaction._remap_native
    attempted = []

    def fail(self, original, working):
        """Fault after the native forward publication has actually occurred."""
        attempted.append((original, working))
        remap(self, original, working)
        raise RuntimeError("partial input remap")

    monkeypatch.setattr(group_backend.BlenderGroupBuildTransaction, "_remap_native", fail)
    with pytest.raises(RootUpdateError, match="partial input remap") as error:
        _compile(root, 'size=input(4.0,name="Other")\noutput(cube(size))')
    assert error.value.may_have_mutated
    assert len(attempted) == 1
    assert inst.node_tree == attempted[0][1]
    assert [name for name, _, _ in _inputs(inst.node_tree)] == ["Other"]


def test_input_schema_cleanup_failure_keeps_both_errors(monkeypatch):
    """Unclean discard after INPUT staging retains both failures and Undo signal."""
    from NodeForge.blender import direct_composition, group_backend
    from NodeForge.core.errors import CompileRecoveryError
    root = bpy.data.node_groups.new("Input cleanup fault", "GeometryNodeTree")
    previous = _socket(root, "Old", "NodeSocketInt").identifier
    staged = []
    primary = RuntimeError("input body failed")
    cleanup = RuntimeError("input discard failed")

    def fail(prepared, target, *args, **kwargs):
        """Fail only after final INPUT has been staged."""
        staged.append(target)
        assert _inputs(target)[0][0] == "size"
        raise primary

    def discard(group, *, failures=None):
        """Simulate the native removal reporting a cleanup error."""
        failures.append(cleanup)
        return False

    with monkeypatch.context() as patch:
        patch.setattr(root_candidate, "lower_prepared_root_body", fail)
        patch.setattr(group_backend, "_remove_node_group_if_live", discard)
        with pytest.raises(RootUpdateError) as error:
            _compile(root, "size=input(2.0)")
    assert error.value.may_have_mutated
    cause = error.value.__cause__
    assert isinstance(cause, CompileRecoveryError)
    assert cause.primary_error is primary and cleanup in cause.cleanup_errors
    assert _inputs(root)[0][1] == previous
    for group in staged:
        bpy.data.node_groups.remove(group)
    bpy.data.node_groups.remove(root)


def test_empty_bulk_publishes_without_implicit_primary():
    """An empty bulk request clears INPUT even when the graph has no exposed values."""
    root = bpy.data.node_groups.new("Input empty bulk", "GeometryNodeTree")
    _socket(root, "Old", "NodeSocketFloat")
    result = _compile(root, "def f():\n    return cube(1)\noutput(f(**input()))")
    root = result.published_tree
    assert not _inputs(root)
    assert result.outcome == "ROOT_REPLACEMENT"
    bpy.data.node_groups.remove(root)


def test_empty_bulk_retains_explicit_group_input_value():
    """Empty promotion preserves the explicit unlinked argument on each compile."""
    root = bpy.data.node_groups.new("Input empty bulk value", "GeometryNodeTree")
    mesh = bpy.data.meshes.new("Input empty bulk value")
    obj = bpy.data.objects.new("Input empty bulk value", mesh)
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("Nodes", "NODES")
    modifier.node_group = root
    try:
        _socket(root, "Old", "NodeSocketFloat")
        for size in (3.0, 7.0):
            source = (
                "def shape(size: Float = 2.0):\n"
                "    return cube(size)\n"
                f"output(shape({size}, **input()))"
            )
            result = _compile(root, source)
            root = result.published_tree
            assert result.outcome == "ROOT_REPLACEMENT"
            assert not _inputs(root)
            call, = (node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
            socket = call.inputs["size"]
            assert not socket.is_linked
            assert socket.default_value == pytest.approx(size)
            assert _evaluated_width(obj) == pytest.approx(size)
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.node_groups.remove(root)
        bpy.data.meshes.remove(mesh)


@pytest.mark.parametrize("source,mode,node_type", [
    ("def f(g: Geometry, x: Float, __inline__=True):\n    return g\n"
     "output(f(input(Geometry), 2.0, **input()))", "GROUPS_ONLY", None),
    ("def f(g: Geometry, x: Float=2.0, __inline__=True):\n    return g\n"
     "output(f(input(Geometry)))", "GROUPS_ONLY", None),
    ("def f(x: Float=2.0, __inline__=True):\n    return x\n"
     "s=input(1.0)\na=f()", "ROOT_REPLACEMENT", "ShaderNodeValue"),
    ("def f(x: Float=2.0, __inline__=True):\n    return x\n"
     "s=input(1.0)\na=f(**input(), x=2.0)", "ROOT_REPLACEMENT", "ShaderNodeValue"),
    ("def f(g: Geometry, x: Float, __inline__=True):\n    return g\n"
     "s=input(1)\noutput(f(input(Geometry), s))", "ROOT_REPLACEMENT", "ShaderNodeMath"),
    ("def f(g: Geometry, x: Float, __inline__=True):\n    return g\n"
     "s=input(1.0)\noutput(f(input(Geometry), s))", "GROUPS_ONLY", None),
    ("def inner(g: Geometry, __inline__=True):\n    return g\n"
     "def outer(g: Geometry, x: Float=2.0, __inline__=True):\n    return inner(g)\n"
     "output(outer(input(Geometry)))", "GROUPS_ONLY", None),
    ("def inner(x: Float=2.0, __inline__=True):\n    return x\n"
     "def outer(__inline__=True):\n    return inner()\n"
     "s=input(1.0)\na=outer()", "ROOT_REPLACEMENT", "ShaderNodeValue"),
    ("def f(x: String='text', __inline__=True):\n    return x\n"
     "s=input(1.0)\na=f()", "ROOT_REPLACEMENT", "FunctionNodeInputString"),
    ("def f(g: Geometry, x: String='text', __inline__=True):\n    unused=x\n    return g\n"
     "output(f(input(Geometry)))", "GROUPS_ONLY", None),
    ('def inner(g: Geometry, x: Float, __inline__=True):\n    return g\ndef outer(g: Geometry, x: Float=2.0, __inline__=True):\n    return inner(g, x)\noutput(outer(input(Geometry)))', 'ROOT_REPLACEMENT', 'ShaderNodeValue'),
    ('def inner(g: Geometry, x: String, __inline__=True):\n    return g\ndef outer(g: Geometry, x: String="text", __inline__=True):\n    return inner(g, x)\noutput(outer(input(Geometry)))', 'GROUPS_ONLY', None),
    ('def f(__inline__=True):\n    return 2.0\ns=input(1.0)\na=f()', 'ROOT_REPLACEMENT', 'ShaderNodeValue'),
    ('def f(g: Geometry, v: Vector, __inline__=True):\n    return g\noutput(f(input(Geometry), vector(2.0, 0, 0)))', 'GROUPS_ONLY', None),
    ('def inner(g: Geometry, v: Vector, __inline__=True):\n    return g\ndef outer(g: Geometry, x: Float = 2.0, __inline__=True):\n    return inner(g, vector(x, 0, 0))\noutput(outer(input(Geometry)))', 'GROUPS_ONLY', None),
    ('def f(g: Geometry, v: Vector, __inline__=True):\n    return g\nx=input(2.0)\noutput(f(input(Geometry), vector(x, 0, 0)))', 'ROOT_REPLACEMENT', 'ShaderNodeCombineXYZ'),
    ('def inner(g: Geometry, v: Vector, __inline__=True):\n    return g\ndef outer(g: Geometry, x: Float, __inline__=True):\n    return inner(g, vector(x, 0, 0))\noutput(outer(input(Geometry), input()))', 'ROOT_REPLACEMENT', 'ShaderNodeCombineXYZ'),
    ('def f(x: Float=2.0, __inline__=True):\n    return vector(x, 0, 0)\ns=input(1.0)\na=f()', 'ROOT_REPLACEMENT', 'ShaderNodeCombineXYZ'),
    ('def f(g: Geometry, x: Float=2.0, __inline__=True):\n    unused=vector(x, 0, 0)\n    return g\noutput(f(input(Geometry)))', 'ROOT_REPLACEMENT', 'ShaderNodeCombineXYZ'),
    ('def f(g: Geometry, v: Vector, __inline__=True):\n    return g\noutput(f(input(Geometry), vector(z=0, x=2, y=0)))', 'GROUPS_ONLY', None),
    ('def f(g: Geometry, v: Vector=vector(2, 0, 0), __inline__=True):\n    return g\noutput(f(input(Geometry)))', 'GROUPS_ONLY', None),
    ('output(join(input(Geometry)))', 'GROUPS_ONLY', None),
    ('output(join([input(Geometry)]))', 'GROUPS_ONLY', None),
    ('def f(g: Geometry, __inline__=True):\n    return join(g)\noutput(f(input(Geometry)))', 'GROUPS_ONLY', None),
    ('g=input(Geometry)\noutput(join(g, g))', 'ROOT_REPLACEMENT', 'GeometryNodeJoinGeometry'),
    ('g=input(Geometry)\noutput(join([]))', 'ROOT_REPLACEMENT', 'GeometryNodeMeshLine'),
])
def test_inline_root_ownership_and_native_materialization(source, mode, node_type):
    """Real inline compilation preserves manual graph only when no ordinary node is built."""
    root = bpy.data.node_groups.new("Root inline ownership", "GeometryNodeTree")
    try:
        geo = _socket(root, "Geometry").identifier
        out = _socket(root, "Geometry", direction="OUTPUT").identifier
        inlet = root.nodes.new("NodeGroupInput")
        outlet = root.nodes.new("NodeGroupOutput")
        manual = root.nodes.new("GeometryNodeTransform")
        manual.name = "ManualKeep"
        manual.location = (123, 456)
        root.links.new(inlet.outputs[geo], manual.inputs["Geometry"]).is_muted = True
        root.links.new(manual.outputs[0], outlet.inputs[out])
        result = _compile(root, source)
        root = result.published_tree
        assert result.outcome == mode
        ordinary = [node for node in root.nodes if node.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}]
        if mode == "GROUPS_ONLY":
            assert [node.name for node in ordinary] == ["ManualKeep"]
            assert tuple(root.nodes["ManualKeep"].location) == (123, 456)
            assert any(link.is_muted for link in root.links if link.to_node.name == "ManualKeep")
        else:
            assert root.nodes.get("ManualKeep") is None
            assert [node.bl_idname for node in ordinary] == [node_type]
            if node_type == "ShaderNodeValue":
                assert ordinary[0].outputs[0].default_value == pytest.approx(2.0)
            if node_type == "ShaderNodeCombineXYZ":
                combine = ordinary[0]
                if "x=input(" in source or "outer(input(Geometry), input())" in source:
                    assert combine.inputs[0].is_linked
                    assert combine.inputs[0].links[0].from_node.bl_idname == "NodeGroupInput"
                else:
                    assert not combine.inputs[0].is_linked
                    assert combine.inputs[0].default_value == pytest.approx(2.0)
                assert tuple(socket.default_value for socket in combine.inputs[1:]) == (0.0, 0.0)
        if "output(" in source:
            edges = [link for link in root.links if link.to_node.bl_idname == "NodeGroupOutput"]
            assert len(edges) == 1 and edges[0].to_socket.identifier == out
            if node_type in {"GeometryNodeJoinGeometry", "GeometryNodeMeshLine"}:
                assert edges[0].from_node == ordinary[0]
            else:
                assert edges[0].from_socket.identifier == geo
                assert edges[0].from_node.bl_idname == "NodeGroupInput"
    finally:
        bpy.data.node_groups.remove(root)


def test_structural_input_publication_unions_native_resource_generations(monkeypatch):
    """Retain old and newly registered root IDs through one actual GROUPS_ONLY cutover."""
    from NodeForge.blender import direct_composition
    from NodeForge.blender.generated_resources import read_group_manifest, read_id_metadata

    root = bpy.data.node_groups.new("Input resource generations", "GeometryNodeTree")
    real_lower = direct_composition.lower_prepared_root_body
    registered = []

    def register_linked_resources(context, tx, node, label):
        """Register real IDs and give the owning graph exact physical provenance."""
        mesh = bpy.data.meshes.new(label)
        obj = bpy.data.objects.new(label, mesh)
        node.inputs["Object"].default_value = obj
        for id_obj, kind in ((mesh, "MESH"), (obj, "OBJECT")):
            ref = tx.add(id_obj, kind, "structural-test")
            registered.append((ref, id_obj.as_pointer()))

    def lower_with_old_registration(*args, **kwargs):
        """Seed one linked generation and one empty existing Object Info slot."""
        result, context = real_lower(*args, **kwargs)
        tx = kwargs["generated_resource_transaction"]
        old_node = context.group.nodes.new("GeometryNodeObjectInfo")
        old_node.name = "Old resource owner"
        context.group.nodes.new("GeometryNodeObjectInfo").name = "New resource owner"
        register_linked_resources(context, tx, old_node, "Input old generation")
        return result, context

    with monkeypatch.context() as patch:
        patch.setattr(root_candidate, "lower_prepared_root_body", lower_with_old_registration)
        root = _compile(root, "size=input(2.0)\noutput(cube(size))").published_tree
    previous = read_group_manifest(root)
    assert previous["resources"] == [ref.to_dict() for ref, _ in registered]
    nodes = {n.name for n in root.nodes if n.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}}

    def lower_with_new_registration(*args, **kwargs):
        """Exercise the live transaction without creating any ordinary node.

        The structural DSL has no resource-producing operation; use the
        normal native registration boundary and an existing socket instead.
        """
        result, context = real_lower(*args, **kwargs)
        register_linked_resources(context, kwargs["generated_resource_transaction"],
                                  context.group.nodes["New resource owner"], "Input new generation")
        return result, context

    with monkeypatch.context() as patch:
        patch.setattr(root_candidate, "lower_prepared_root_body", lower_with_new_registration)
        result = _compile(root, "size=input(4.0)\noutput(input(Geometry))")
    root = result.published_tree
    assert result.outcome == "GROUPS_ONLY"
    assert len(registered) == 4
    assert registered[2][0].generation_uuid != registered[0][0].generation_uuid
    manifest = read_group_manifest(root)
    assert manifest["owner_group_uuid"] == previous["owner_group_uuid"]
    assert manifest["generation_uuid"] == previous["generation_uuid"]
    assert manifest["resources"] == [ref.to_dict() for ref, _ in registered]
    collections = {"MESH": bpy.data.meshes, "OBJECT": bpy.data.objects}
    for ref, pointer in registered:
        id_obj = collections[ref.kind][ref.name]
        assert id_obj.as_pointer() == pointer
        assert read_id_metadata(id_obj) == ref
    assert root.nodes["Old resource owner"].inputs["Object"].default_value.name == registered[1][0].name
    assert root.nodes["New resource owner"].inputs["Object"].default_value.name == registered[3][0].name
    assert nodes == {n.name for n in root.nodes if n.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}}

    root = _compile(root, "size=input(2.0)\noutput(cube(size))").published_tree
    assert not read_group_manifest(root)["resources"]
    for ref, _ in registered:
        assert collections[ref.kind].get(ref.name) is None
