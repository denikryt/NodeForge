"""Physical native omission and publication contracts for typed source parameters."""

import bpy
import pytest

from helpers import compile_root
from NodeForge.workflow import root_update
from NodeForge.blender.interface import _get_group_input_declarations
from NodeForge.semantic.constants import TYPE_TOKEN_NAMES
from NodeForge.blender.nodes import _socket_type_for


def _compile(source, tree=None):
    """Publish source into a fresh or existing physical root."""
    if tree is None:
        tree = bpy.data.node_groups.new("NF_optional_test", "GeometryNodeTree")
    return compile_root(source, tree).published_tree


def _nodes(tree, kind):
    """Select nodes by native RNA class."""
    return [node for node in tree.nodes if node.bl_idname == kind]


@pytest.mark.parametrize("annotation,typ", TYPE_TOKEN_NAMES.items())
def test_grouped_omission_has_native_interface_and_real_output(annotation, typ):
    """No concrete default or external link is invented for any optional type."""
    tree = _compile(f"def f(x: {annotation}=None):\n    return x\na=f()")
    node, = _nodes(tree, "GeometryNodeGroup")
    item, = [item for item in node.node_tree.interface.items_tree
             if item.item_type == "SOCKET" and item.in_out == "INPUT"]
    assert item.socket_type == _socket_type_for(typ)
    assert not node.inputs[0].is_linked
    assert node.outputs[0].bl_idname == item.socket_type
    assert len(node.node_tree.links) == 1
    record, = _get_group_input_declarations(node.node_tree).values()
    assert record["has_default"] is False
    if annotation in {"Geometry", "Bundle"}:
        assert not hasattr(item, "default_value")
    elif annotation in {"Object", "Material"}:
        assert item.default_value is None and node.inputs[0].default_value is None


def test_group_interface_default_transition_preserves_socket_identity():
    """Concrete-to-native-to-concrete transitions keep physical metadata semantics."""
    prefix = "def f(x: Float={}):\n    return x\na=f()"
    tree = _compile(prefix.format("2.0"))
    node, = _nodes(tree, "GeometryNodeGroup")
    identifier = node.inputs[0].identifier
    for default, expected, authored in [("None", 0.0, False), ("4.0", 4.0, True)]:
        tree = _compile(prefix.format(default), tree)
        node, = _nodes(tree, "GeometryNodeGroup")
        assert node.inputs[0].identifier == identifier
        item, = [i for i in node.node_tree.interface.items_tree if i.item_type == "SOCKET" and i.in_out == "INPUT"]
        assert item.default_value == expected
        assert node.inputs[0].default_value == expected
        record, = _get_group_input_declarations(node.node_tree).values()
        assert record["has_default"] is authored


@pytest.mark.parametrize("call", ["f()", "f(None)"])
def test_grouped_omission_blocks_old_input_edge(call):
    """Rebuilding with no argument suppresses old boundary replay."""
    prefix = "def f(x: Geometry=None):\n    return x\n"
    tree = _compile(prefix + "output(f(input(Geometry)))")
    assert _nodes(tree, "GeometryNodeGroup")[0].inputs[0].is_linked
    tree = _compile(prefix + "output(" + call + ")", tree)
    assert not _nodes(tree, "GeometryNodeGroup")[0].inputs[0].is_linked
    tree = _compile(prefix + "output(f(input(Geometry)))", tree)
    assert _nodes(tree, "GeometryNodeGroup")[0].inputs[0].is_linked


def test_inline_optional_identity_output_preserves_ordinary_nodes():
    """A direct absent return preserves output schema and manual ordinary nodes."""
    prefix = "def f(x: Geometry=None, __inline__=True):\n    return join(x)\n"
    tree = _compile(prefix + "output(f(input(Geometry)))")
    manual = tree.nodes.new("GeometryNodeMeshCube")
    name = manual.name
    tree = _compile(prefix + "output(f())", tree)
    assert name in tree.nodes
    assert not _nodes(tree, "NodeGroupOutput")[0].inputs[0].is_linked
    assert len(_nodes(tree, "GeometryNodeMeshCube")) == 1
    assert not _nodes(tree, "GeometryNodeGroup")


def test_inline_multi_join_preserves_real_outputs_and_omits_links():
    """Arity controls Join node creation independently of physical absence."""
    prefix = "def f(x: Geometry=None, y: Geometry=None, __inline__=True):\n    return join(x,y)\n"
    tree = _compile(prefix + "output(f())")
    node, = _nodes(tree, "GeometryNodeJoinGeometry")
    assert not node.inputs[0].is_linked
    assert _nodes(tree, "NodeGroupOutput")[0].inputs[0].is_linked
    tree = _compile(prefix + "output(f(input(Geometry), cube()))", tree)
    assert len(_nodes(tree, "GeometryNodeJoinGeometry")[0].inputs[0].links) == 2
    tree = _compile(prefix + "output(f(None, cube()))", tree)
    node, = _nodes(tree, "GeometryNodeJoinGeometry")
    assert len(node.inputs[0].links) == 1
    assert node.inputs[0].links[0].from_node.bl_idname == "GeometryNodeMeshCube"


def test_nested_inline_actual_overrides_old_manual_default():
    """Inline contexts share explicit argument reconciliation intent."""
    prefix = "def g(x: Float=1.0):\n    return cube(x)\ndef f(__inline__=True):\n    return g({})\noutput(f())"
    tree = _compile(prefix.format("2.0"))
    _nodes(tree, "GeometryNodeGroup")[0].inputs[0].default_value = 7.0
    tree = _compile(prefix.format("4.0"), tree)
    assert _nodes(tree, "GeometryNodeGroup")[0].inputs[0].default_value == 4.0


@pytest.mark.parametrize("items,count", [("[x,y]", 1), ("[y,x]", 1), ("[x,x]", 0)])
def test_raw_multi_input_omits_only_absent_links(items, count):
    """Raw metadata records actual links rather than authored absent items."""
    from NodeForge.blender.raw_nodes import raw_node_spec
    tree = _compile(
        "def f(x: Geometry=None, y: Geometry=None, __inline__=True):\n"
        f"    return node('GeometryNodeJoinGeometry', inputs={{'Geometry':{items}}}, output='Geometry', typ=Geometry)\n"
        "output(f(y=cube()))"
    )
    node, = _nodes(tree, "GeometryNodeJoinGeometry")
    assert len(node.inputs[0].links) == count
    records = raw_node_spec(node)["inputs"]
    assert len(records) == bool(count)
    if count:
        assert records[0]["mode"] == "multi_link" and records[0]["links"] == count


def test_mixed_named_inline_results_preserve_exact_output_links():
    """Absent aliases traverse required parameters, named results and direct outputs."""
    tree = _compile('''def inner(x: Geometry, __inline__=True):
    alias=x
    return {"empty":alias,"real":cube()}
def outer(x: Geometry=None, __inline__=True):
    r=inner(x)
    return {"empty":r.empty,"real":r.real}
r=outer()
output({"Missing":r.empty,"Present":r.real})''')
    node, = _nodes(tree, "NodeGroupOutput")
    assert not node.inputs["Missing"].is_linked
    assert node.inputs["Present"].is_linked
    assert not _nodes(tree, "GeometryNodeGroup")


def test_forward_absence_into_required_grouped_parameter():
    """A typed supplied expression remains legal even with no producer."""
    tree = _compile('''def inner(x: Geometry):
    return x
def outer(x: Geometry=None, __inline__=True):
    return inner(x)
output(outer())''')
    node, = _nodes(tree, "GeometryNodeGroup")
    assert not node.inputs[0].is_linked
    assert node.outputs[0].is_linked
    assert len(node.node_tree.links) == 1


def test_inline_geometry_fanout_and_native_conversions():
    """Two real transforms keep their outputs; absent scalar/Euler need no producers."""
    prefix = """def f(g: Geometry=None, s: Float=None, r: Vector=None, __inline__=True):
    a=transform(g,scale=s,rotation=r)
    b=realize_instances(g)
    return join(a,b)
"""
    tree = _compile(prefix + "output(f())")
    transform, = _nodes(tree, "GeometryNodeTransform")
    realize, = _nodes(tree, "GeometryNodeRealizeInstances")
    assert not transform.inputs["Geometry"].is_linked and not realize.inputs[0].is_linked
    assert not transform.inputs["Scale"].is_linked and not transform.inputs["Rotation"].is_linked
    assert not _nodes(tree, "ShaderNodeCombineXYZ") and not _nodes(tree, "FunctionNodeEulerToRotation")
    assert len(_nodes(tree, "GeometryNodeJoinGeometry")[0].inputs[0].links) == 2
    tree = _compile(prefix + "output(f(input(Geometry)))", tree)
    assert _nodes(tree, "GeometryNodeTransform")[0].inputs["Geometry"].is_linked
    assert _nodes(tree, "GeometryNodeRealizeInstances")[0].inputs[0].is_linked


def test_object_info_absence_keeps_private_binding_configuration():
    """Repeated access shares a binding cache; independent nested calls do not."""
    tree = _compile("""def original(obj: Object, __inline__=True):
    obj.info(transform_space='ORIGINAL')
    return obj.location + obj.scale
def relative(obj: Object, __inline__=True):
    obj.info(transform_space='RELATIVE')
    return obj.location
def f(obj: Object=None, __inline__=True):
    return original(obj)+relative(obj)
a=f()""")
    nodes = _nodes(tree, "GeometryNodeObjectInfo")
    assert len(nodes) == 2
    assert {node.transform_space for node in nodes} == {"ORIGINAL", "RELATIVE"}
    assert all(not node.inputs["Object"].is_linked for node in nodes)


@pytest.mark.parametrize("source,kind,socket", [
    ("def f(x: Float=None, __inline__=True):\n    return x+2.0\na=f()", "ShaderNodeMath", "Value"),
    ("def f(x: Int=None, __inline__=True):\n    return x+2\na=f()", "FunctionNodeIntegerMath", None),
    ("def f(x: Bool=None, __inline__=True):\n    return not x\na=f()", "FunctionNodeBooleanMath", None),
    ("def f(x: Vector=None, __inline__=True):\n    return x.x\na=f()", "ShaderNodeSeparateXYZ", None),
    ("def f(x: Float=None, __inline__=True):\n    return vector(x,1,2)\na=f()", "ShaderNodeCombineXYZ", None),
    ("def f(x: Material=None, __inline__=True):\n    return set_material(cube(),x)\na=f()", "GeometryNodeSetMaterial", "Material"),
    ("def f(x: Bundle=None, __inline__=True):\n    return node(\"NodeGetBundleItem\", props={\"socket_type\":\"FLOAT\"}, inputs={\"Bundle\":x,\"Path\":\"a\"}, output=\"Item\", typ=Float)\na=f()", "NodeGetBundleItem", "Bundle"),
    ("def f(x: Bundle=None, __inline__=True):\n    return node(\"NodeStoreBundleItem\", props={\"socket_type\":\"FLOAT\"}, inputs={\"Bundle\":x,\"Path\":\"a\",\"Item\":2.0}, output=\"Bundle\", typ=Bundle)\na=f()", "NodeStoreBundleItem", "Bundle"),
    ("def f(x: Geometry=None, y: Float=None, __inline__=True):\n    return sample_index(x,y,1)\na=f()", "GeometryNodeSampleIndex", "Value"),
    ("def f(x: Geometry=None, y: Float=None, __inline__=True):\n    return store_named_attribute(x,'x',y)\na=f()", "GeometryNodeStoreNamedAttribute", "Value"),
])
def test_representative_native_consumer_has_unlinked_input(source, kind, socket):
    """Physical operation and native defaults survive omission."""
    tree = _compile(source)
    node, = _nodes(tree, kind)
    target = node.inputs[0] if socket is None else node.inputs[socket]
    assert not target.is_linked
    assert not _nodes(tree, "GeometryNodeGroup")


def test_repeat_and_runtime_branch_keep_real_state_outputs():
    """Missing repeat count, entry state and branch condition leave native inputs."""
    tree = _compile("""def f(x: Float=None, count: Int=None, flag: Bool=None, __inline__=True):
    for i in repeat_range(count):
        if flag:
            x=x+1.0
        else:
            x=x+2.0
    return x
a=f()""")
    entry, = _nodes(tree, "GeometryNodeRepeatInput")
    exit_, = _nodes(tree, "GeometryNodeRepeatOutput")
    switch, = _nodes(tree, "GeometryNodeSwitch")
    assert not entry.inputs[0].is_linked and not entry.inputs["x"].is_linked
    assert not switch.inputs[0].is_linked
    assert exit_.inputs["x"].is_linked


@pytest.mark.parametrize("annotation,kind,props,inputs,output,out_type", [
    ("Color", "GeometryNodeSwitch", "{'input_type':'RGBA'}", "{'False':x}", "Output", "Color"),
    ("String", "GeometryNodeSwitch", "{'input_type':'STRING'}", "{'False':x}", "Output", "String"),
    ("Rotation", "GeometryNodeTransform", "{}", "{'Rotation':x}", "Geometry", "Geometry"),
])
def test_raw_absence_keeps_configured_native_defaults(annotation, kind, props, inputs, output, out_type):
    """Configured input state is identical to a fresh native node."""
    import ast
    tree = _compile(f"def f(x: {annotation}=None, __inline__=True):\n"
                    f"    return node('{kind}',props={props},inputs={inputs},output='{output}',typ={out_type})\na=f()")
    node, = _nodes(tree, kind)
    baseline = tree.nodes.new(kind)
    for name, value in ast.literal_eval(props).items():
        setattr(baseline, name, value)
    name = "Rotation" if annotation == "Rotation" else "False"
    socket = next(s for s in node.inputs if s.name == name and s.enabled and not s.is_unavailable)
    native = next(s for s in baseline.inputs if s.identifier == socket.identifier)
    assert not socket.is_linked
    if annotation == "String":
        assert socket.default_value == native.default_value
    else:
        assert tuple(socket.default_value) == tuple(native.default_value)


def test_capture_attribute_omission_retains_capture_outputs():
    """Absent geometry, field and selection do not erase the capture operation."""
    tree = _compile("""def f(g: Geometry=None,x: Float=None,sel: Bool=None,__inline__=True):
    geom, field=capture_attribute(g,x,selection=sel)
    return geom, field
a,b=f()
output(a)""")
    capture, = _nodes(tree, "GeometryNodeCaptureAttribute")
    assert all(not capture.inputs[name].is_linked for name in ("Geometry", "Value", "Selection"))
    assert _nodes(tree, "NodeGroupOutput")[0].inputs[0].is_linked


def test_bool_compare_absence_preserves_native_compare():
    """The existing Bool comparison conversion does not require a producer."""
    tree = _compile("def f(x: Bool=None, __inline__=True):\n    return x==True\na=f()")
    node, = _nodes(tree, "FunctionNodeCompare")
    assert not node.inputs[0].is_linked


@pytest.mark.parametrize("selector,diagnostic", [("Geometry", "expects GEOMETRY"), ("Missing", "Missing")])
def test_absent_raw_operand_does_not_bypass_destination_validation(selector, diagnostic):
    """Missing or incompatible raw sockets remain compile errors."""
    from NodeForge.core.errors import CompileError
    with pytest.raises(CompileError, match=diagnostic):
        _compile(f"def f(x: Float=None, __inline__=True):\n"
                 f"    return node('GeometryNodeTransform', inputs={{'{selector}':x}}, output='Geometry',typ=Geometry)\n"
                 "a=f()")


def test_grouped_extension_absence_is_not_exposed_to_python(tmp_path):
    """Grouped extension receives real child socket; inline failure precedes backend."""
    import builtins
    from NodeForge.core.errors import CompileError
    from test_extension_boundary_matrix import _package
    _package(tmp_path, name="optional_transport", interface="""from typing import Annotated
from NodeForge import Geometry, EvaluationMode
EXTENSION_API=2
EXTENSIONS={'optional_transport_echo': '.backend:echo'}
def optional_transport_echo(value: Annotated[Geometry, EvaluationMode.RUNTIME_ONLY]) -> Geometry: ...""",
             backend="""import builtins
from NodeForge.extension_api import ExtensionBackendValue
def echo(context, value):
    assert isinstance(value, ExtensionBackendValue)
    assert value.socket.node.id_data is context.group
    builtins._nf_absence_backend_calls += 1
    return value
""")
    builtins._nf_absence_backend_calls = 0
    prefix = """from packages import optional_transport
def f(g: Geometry=None, __inline__=True):
    return optional_transport_echo(g, __inline__={})
"""
    try:
        tree = _compile(prefix.format("False") + "output(f(input(Geometry)))")
        node, = _nodes(tree, "GeometryNodeGroup")
        assert node.inputs[0].is_linked
        tree = _compile(prefix.format("False") + "output(f())", tree)
        node, = _nodes(tree, "GeometryNodeGroup")
        assert not node.inputs[0].is_linked and node.outputs[0].is_linked
        assert len(node.node_tree.links) == 1
        before = builtins._nf_absence_backend_calls
        with pytest.raises(CompileError, match="optional_transport_echo.*value.*absent"):
            _compile(prefix.format("True") + "output(f())", tree)
        assert builtins._nf_absence_backend_calls == before
        assert not node.inputs[0].is_linked and node.outputs[0].is_linked
    finally:
        del builtins._nf_absence_backend_calls


def test_grouped_extension_structured_absent_leaf_preserves_layout(tmp_path):
    """A structured absent runtime leaf gets its ordinary physical child input."""
    from test_extension_boundary_matrix import _package
    _package(tmp_path, name="optional_structured", interface="""from typing import Annotated
from NodeForge import Float, EvaluationMode
EXTENSION_API=2
EXTENSIONS={'optional_first': '.backend:first'}
def optional_first(items: Annotated[list[Float], EvaluationMode.RUNTIME_ONLY]) -> Float: ...""",
             backend="""from NodeForge.extension_api import ExtensionBackendValue
def first(context, items):
    assert len(items)==2 and all(isinstance(v, ExtensionBackendValue) for v in items)
    return items[0]
""")
    tree = _compile("""from packages import optional_structured
def f(x: Float=None, __inline__=True):
    return optional_first([x, index()], __inline__=False)
a=f()""")
    node, = _nodes(tree, "GeometryNodeGroup")
    assert [s.name for s in node.inputs] == ["items[0]", "items[1]"]
    assert not node.inputs[0].is_linked and node.inputs[1].is_linked
    assert len(node.node_tree.links) == 1


def test_manual_native_default_preserved_across_optional_default_transitions():
    """An omitted input restores only compatible manual overrides, not old script edges."""
    prefix = "def f(x: Float={}):\n    return cube(x)\n"
    tree = _compile(prefix.format("1.0") + "output(f())")
    node, = _nodes(tree, "GeometryNodeGroup")
    node.inputs[0].default_value = 7.0
    identifier = node.inputs[0].identifier
    for default in ("None", "3.0", "None"):
        tree = _compile(prefix.format(default) + "output(f())", tree)
        node, = _nodes(tree, "GeometryNodeGroup")
        assert node.inputs[0].identifier == identifier
        assert node.inputs[0].default_value == 7.0
    tree = _compile(prefix.format("None") + "output(f(4.0))", tree)
    node, = _nodes(tree, "GeometryNodeGroup")
    assert node.inputs[0].default_value == 4.0


def test_actual_unlinked_constant_blocks_old_manual_link():
    """Explicit actual intent blocks even old manually authored root boundary edges."""
    prefix = "def f(x: Float=None):\n    return cube(x)\n"
    tree = _compile(prefix + "size=input(1.0,name='Size')\noutput(f())")
    inlet, = _nodes(tree, "NodeGroupInput")
    node, = _nodes(tree, "GeometryNodeGroup")
    tree.links.new(inlet.outputs["Size"], node.inputs[0])
    tree = _compile(prefix + "output(f(4.0))", tree)
    node, = _nodes(tree, "GeometryNodeGroup")
    assert not node.inputs[0].is_linked
    assert node.inputs[0].default_value == 4.0
    assert _nodes(tree, "NodeGroupInput")[0].outputs["Size"]


def test_root_promotion_none_default_keeps_manual_root_socket():
    """Explicit promotion uses native defaults and retains old manual interface values."""
    prefix = "def f(x: Float['Size']=None):\n    return cube(x)\n"
    tree = _compile(prefix + "output(f(**input()))")
    item, = [s for s in tree.interface.items_tree if s.item_type=="SOCKET" and s.in_out=="INPUT"]
    assert item.default_value == 0.0
    item.default_value = 4.0
    identifier = item.identifier
    tree = _compile(prefix + "output(f(**input()))", tree)
    item, = [s for s in tree.interface.items_tree if s.item_type=="SOCKET" and s.in_out=="INPUT"]
    assert item.identifier == identifier and item.default_value == 4.0
    tree = _compile(prefix + "output(f(x=None, **input()))", tree)
    assert not [s for s in tree.interface.items_tree if s.item_type=="SOCKET" and s.in_out=="INPUT"]
    assert not _nodes(tree, "GeometryNodeGroup")[0].inputs[0].is_linked


def test_failed_root_output_after_child_preparation_keeps_published_state(monkeypatch):
    """Failure after candidate child construction must leave all old native IDs intact."""
    from NodeForge.blender import root_outputs
    from NodeForge.core.errors import CompileError
    prefix = "def f(x: Geometry=None):\n    return {}\n"
    tree = _compile(prefix.format("x") + "output(f(input(Geometry)))")
    node, = _nodes(tree, "GeometryNodeGroup")
    child = node.node_tree
    def snapshot(group):
        return (
            group.as_pointer(),
            tuple((n.as_pointer(), n.bl_idname) for n in group.nodes),
            tuple((l.from_socket.as_pointer(), l.to_socket.as_pointer()) for l in group.links),
            tuple((s.identifier, s.name) for s in group.interface.items_tree if s.item_type=="SOCKET"),
        )
    before = snapshot(tree), snapshot(child)
    groups = {g.as_pointer() for g in bpy.data.node_groups}
    meshes = {m.as_pointer() for m in bpy.data.meshes}
    original = root_outputs.bind_root_outputs
    def fail(*args):
        original(*args)
        raise CompileError("injected failure after prepared optional child")
    monkeypatch.setattr(root_update, "bind_root_outputs", fail)
    with pytest.raises(CompileError, match="injected failure"):
        _compile(prefix.format("transform(x)") + "output(f())", tree)
    assert (snapshot(tree), snapshot(child)) == before
    assert {g.as_pointer() for g in bpy.data.node_groups} == groups
    assert {m.as_pointer() for m in bpy.data.meshes} == meshes


def test_repeated_optional_build_does_not_leak_groups():
    """Same-source recompilation retains one authoritative child and stable socket IDs."""
    source = "def f(x: Geometry=None):\n    return transform(x)\noutput(f())"
    tree = _compile(source)
    group_count = len(bpy.data.node_groups)
    identifier = _nodes(tree, "GeometryNodeGroup")[0].inputs[0].identifier
    for _ in range(3):
        tree = _compile(source, tree)
        node, = _nodes(tree, "GeometryNodeGroup")
        assert node.inputs[0].identifier == identifier and not node.inputs[0].is_linked
        assert len(bpy.data.node_groups) == group_count


def test_delivery_intent_map_is_tree_local_and_absence_never_removes_links():
    """Ordinary real delivery leaves no intent, absence protects the exact destination."""
    from NodeForge.blender.input_delivery import deliver_input, input_intent_key
    from NodeForge.blender.values import AbsentOperand, Value
    from NodeForge.core.nf_types import NFType
    from NodeForge.core.errors import CompileError

    tree = bpy.data.node_groups.new("NF_intent_test", "GeometryNodeTree")
    other = bpy.data.node_groups.new("NF_intent_other", "GeometryNodeTree")
    producer = tree.nodes.new("GeometryNodeMeshCube")
    join = tree.nodes.new("GeometryNodeJoinGeometry")
    actual = Value(producer.outputs[0], NFType.GEOMETRY)
    intents = {}
    absent = AbsentOperand(NFType.GEOMETRY, tree, intents)
    target = join.inputs[0]
    deliver_input(tree, target, actual)
    assert not intents
    deliver_input(tree, target, absent)
    assert len(target.links) == 1
    assert intents == {input_intent_key(target): "absent"}
    foreign = other.nodes.new("GeometryNodeJoinGeometry")
    with pytest.raises(CompileError, match="cross physical"):
        deliver_input(other, foreign.inputs[0], absent)
    assert not foreign.inputs[0].is_linked
    assert len(intents) == 1


def test_sibling_inline_calls_share_actual_and_absent_intent(monkeypatch):
    """Map ownership is shared through the exact working tree, not by call occurrence."""
    from NodeForge.workflow import root_update
    from NodeForge.blender.input_delivery import input_intent_key
    original = root_update.reconcile_working_root
    inspected = []
    def inspect(old, working, mode, intents, *args, **kwargs):
        nodes = _nodes(working, "GeometryNodeGroup")
        inspected.extend(intents.get(input_intent_key(n.inputs[0])) for n in nodes)
        return original(old, working, mode, intents, *args, **kwargs)
    monkeypatch.setattr(root_update, "reconcile_working_root", inspect)
    _compile("""def child(x: Geometry=None):
    return x
def wrapper(x: Geometry=None, __inline__=True):
    return child(x)
a=wrapper(cube())
b=wrapper()
output(join(a,b))""")
    assert sorted(inspected) == ["absent", "actual"]


def test_optional_native_defaults_and_socket_identity_survive_save_reopen(tmp_path):
    """Reopen an actual blend with no declared physical default and manual override."""
    import subprocess
    from pathlib import Path
    from textwrap import dedent

    parent = str(Path(__file__).resolve().parents[3])
    path = tmp_path / "optional.blend"
    script = tmp_path / "reopen.py"
    script.write_text(dedent(f"""
        import sys
        sys.path.insert(0, {parent!r})
        import bpy
        from NodeForge.workflow import compiler
        from NodeForge.blender.interface import _get_group_input_declarations
        prefix = "def f(x: Float=None):\\n    return cube(x)\\noutput(f())"
        tree = bpy.data.node_groups.new("NF_optional_reopen", "GeometryNodeTree")
        tree.use_fake_user = True
        tree = compiler.compile_source_in_tree(prefix, tree, module_context="text:optional-reopen").published_tree
        group = next(n for n in tree.nodes if n.bl_idname=="GeometryNodeGroup")
        group.inputs[0].default_value = 5.0
        identifier = group.inputs[0].identifier
        bpy.ops.wm.save_as_mainfile(filepath={str(path)!r})
        bpy.ops.wm.open_mainfile(filepath={str(path)!r})
        tree = bpy.data.node_groups["NF_optional_reopen"]
        tree = compiler.compile_source_in_tree(prefix, tree, module_context="text:optional-reopen").published_tree
        group = next(n for n in tree.nodes if n.bl_idname=="GeometryNodeGroup")
        assert group.inputs[0].identifier == identifier and group.inputs[0].default_value == 5.0
        assert not group.inputs[0].is_linked
        assert not next(iter(_get_group_input_declarations(group.node_tree).values()))["has_default"]
        print("NF_OPTIONAL_REOPEN_PASS")
    """), encoding="utf-8")
    result = subprocess.run([bpy.app.binary_path, "-b", "-noaudio", "--python", str(script)],
                            capture_output=True, text=True, timeout=60)
    assert "NF_OPTIONAL_REOPEN_PASS" in result.stdout, result.stdout + result.stderr


def test_absent_widening_and_mixed_structural_results_keep_groups_only():
    """Widening absent Int to Float creates no Math node even across nested results."""
    source = """def widen(x: Float, __inline__=True):
    return x
def optional(x: Int=None, __inline__=True):
    return widen(x)
a=optional()
output(input(Geometry))"""
    tree = bpy.data.node_groups.new("NF_optional_widen", "GeometryNodeTree")
    manual = tree.nodes.new("GeometryNodeMeshCube")
    manual_name = manual.name
    result = compile_root(source, tree)
    assert result.outcome == "GROUPS_ONLY"
    tree = result.published_tree
    assert manual_name in tree.nodes
    assert not _nodes(tree, "ShaderNodeMath")
