"""Blender integration coverage for first-class runtime Bundle values."""

from helpers import *

from NodeForge.environment import local_sources

import json
import math
import tempfile
from pathlib import Path

import bpy

from NodeForge.workflow import compiler
from NodeForge.environment import packages
from NodeForge.semantic.constants import TYPE_BUNDLE


def _one_node(group, bl_idname):
    nodes = [node for node in group.nodes if node.bl_idname == bl_idname]
    check(len(nodes) == 1, f"expected one {bl_idname}, found {len(nodes)}")
    return nodes[0]


def _interface_socket(group, name, in_out="INPUT"):
    return next(
        item for item in group.interface.items_tree
        if getattr(item, "item_type", None) == "SOCKET"
        and getattr(item, "in_out", None) == in_out
        and item.name == name
    )


def _bundle_items(node):
    return [(item.name, item.socket_type, item.structure_type) for item in node.bundle_items]


def _evaluate_single_vertex(group, name):
    mesh = bpy.data.meshes.new(name + "_Mesh")
    mesh.from_pydata([(0.0, 0.0, 0.0)], [], [])
    mesh.update()
    obj = bpy.data.objects.new(name + "_Object", mesh)
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new("NodeForge", "NODES")
    mod.node_group = group
    bpy.context.view_layer.update()
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    out = evaluated.to_mesh()
    try:
        return tuple(float(c) for c in out.vertices[0].co)
    finally:
        evaluated.to_mesh_clear()
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh, do_unlink=True)


def _write_package_manifest(root, package_id):
    (root / "nodeforge_package.json").write_text(json.dumps({
        "schema_version": 1,
        "id": package_id,
        "name": package_id,
        "version": "1.0.0",
        "author": "Tests",
        "description": "Runtime Bundle fixture",
        "nodeforge_min_version": "0.49.47",
        "nodeforge_max_version": None,
        "contents": {"functions": "functions"},
        "permissions": {"python": False},
    }), encoding="utf-8")


def test_bundle_construct_get_set_nested_and_runtime_path_evaluate():
    group = compile_group('''
def nf_fixture(geo: Geometry['Geometry'], material: Material['Material'], object_value: Object['Object'], path: String['Path'] = "nested/value", count: Int['Count'] = 2):
    inner = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    inner = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": inner, "Path": 'value', "Item": 1.0}, output="Bundle", typ=Bundle)
    inner = node("NodeStoreBundleItem", props={"socket_type": "STRING"}, inputs={"Bundle": inner, "Path": 'label', "Item": 'inner'}, output="Bundle", typ=Bundle)
    state = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "BOOLEAN"}, inputs={"Bundle": state, "Path": 'flag', "Item": True}, output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "INT"}, inputs={"Bundle": state, "Path": 'count', "Item": count}, output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "BUNDLE"}, inputs={"Bundle": state, "Path": 'nested', "Item": inner}, output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "VECTOR"}, inputs={"Bundle": state, "Path": 'direction', "Item": vector(1.0, 2.0, 3.0)}, output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "GEOMETRY"}, inputs={"Bundle": state, "Path": 'geometry', "Item": geo}, output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "MATERIAL"}, inputs={"Bundle": state, "Path": 'material', "Item": material}, output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "OBJECT"}, inputs={"Bundle": state, "Path": 'object', "Item": object_value}, output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'nested/value', "Item": 3.0}, output="Bundle", typ=Bundle)
    nested_state = node("NodeGetBundleItem", props={"socket_type": "BUNDLE"}, inputs={"Bundle": state, "Path": 'nested'}, output="Item", typ=Bundle)
    nested_value = node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": nested_state, "Path": 'value'}, output="Item", typ=Float)
    x = node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": path}, output="Item", typ=Float)
    result = set_position(geo, position() + vector(x + nested_value - nested_value, 0.0, 0.0))
    geometry = result
    return (geometry, state,)
''', "NFTest_bundle_runtime_eval")

    combine_nodes = [node for node in group.nodes if node.bl_idname == "NodeCombineBundle"]
    check(len(combine_nodes) == 2, f"expected two Combine Bundle nodes, got {len(combine_nodes)}")
    check(all(len(node.bundle_items) == 0 for node in combine_nodes), "raw constructors should start empty")
    stores = [node for node in group.nodes if node.bl_idname == "NodeStoreBundleItem"]
    check(sorted(node.socket_type for node in stores) == sorted([
        "FLOAT", "STRING", "BOOLEAN", "INT", "BUNDLE", "VECTOR", "GEOMETRY", "MATERIAL", "OBJECT", "FLOAT"
    ]), "native Store Bundle Item types changed")
    check(_interface_socket(group, "State", "OUTPUT").socket_type == "NodeSocketBundle", "Bundle output socket mismatch")
    get_nodes = [node for node in group.nodes if node.bl_idname == "NodeGetBundleItem"]
    check(len(get_nodes) == 3, f"expected Bundle plus two Float get nodes, got {len(get_nodes)}")
    check(sorted(node.socket_type for node in get_nodes) == ["BUNDLE", "FLOAT", "FLOAT"], f"raw Get Bundle Item socket types mismatch: {[node.socket_type for node in get_nodes]}")
    check(any(node.socket_type == "FLOAT" and node.inputs["Path"].is_linked for node in get_nodes), "runtime String path did not wire Get Bundle Item")
    check(any(n.inputs["Path"].default_value == "nested/value" for n in stores), "nested Store path missing")
    position = _evaluate_single_vertex(group, "NFTest_bundle_eval")
    check(abs(position[0] - 3.0) < 1e-5, f"raw Store/Get runtime result mismatch: {position}")


def test_raw_bundle_panel_and_passthrough_interface():
    group = compile_group('''
def nf_fixture(state: Bundle['State']):
    panel([state], name="State Panel")
    state = state
    return (state,)
''', "NFTest_bundle_interface")
    inp = _interface_socket(group, "State", "INPUT")
    out = _interface_socket(group, "State", "OUTPUT")
    check(inp.socket_type == "NodeSocketBundle", f"Bundle input type mismatch: {inp.socket_type}")
    check(out.socket_type == "NodeSocketBundle", f"Bundle output type mismatch: {out.socket_type}")
    check(getattr(inp, "parent", None) is not None and inp.parent.name == "State Panel", "Bundle input was not placed in panel")








def test_raw_node_bundle_type_and_static_bundle_sockets():
    group = compile_group('''
def nf_fixture():
    state = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value', "Item": 2.0}, output="Bundle", typ=Bundle)
    value = node(
        "NodeGetBundleItem",
        props={"socket_type": "FLOAT"},
        inputs={"Bundle": state, "Path": "value"},
        output="Item",
        typ=Float,
    )
    state2 = node(
        "NodeStoreBundleItem",
        props={"socket_type": "FLOAT"},
        inputs={"Bundle": state, "Path": "value", "Item": value},
        output="Bundle",
        typ=Bundle,
    )
    state = state2
    return (state,)
''', "NFTest_bundle_raw")
    get_node = _one_node(group, "NodeGetBundleItem")
    store_node = next(node for node in group.nodes if node.bl_idname == "NodeStoreBundleItem" and node.inputs["Item"].is_linked)
    check(get_node.inputs["Bundle"].is_linked, "raw Get Bundle Item Bundle input not linked")
    check(store_node.outputs["Bundle"].bl_idname == "NodeSocketBundle", "raw Bundle output type mismatch")



def test_compile_time_list_can_hold_and_unroll_bundle_values():
    group = compile_group('''
def nf_fixture(total: Float['Base'] = 0.0):
    a = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    a = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": a, "Path": 'value', "Item": 1.0}, output="Bundle", typ=Bundle)
    b = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    b = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": b, "Path": 'value', "Item": 2.0}, output="Bundle", typ=Bundle)
    states = [a, b]
    for state in states:
        total = total + node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value'}, output="Item", typ=Float)
    total = total
    return (total,)
''', "NFTest_bundle_compile_time_list")
    gets = [node for node in group.nodes if node.bl_idname == "NodeGetBundleItem"]
    check(len(gets) == 2, f"compile-time Bundle list did not unroll two reads: {len(gets)}")

def test_bundle_runtime_if_and_repeat_range_state():
    switch_group = compile_group('''
def nf_fixture(flag: Bool['Flag']):
    a = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    a = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": a, "Path": 'value', "Item": 1.0}, output="Bundle", typ=Bundle)
    b = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    b = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": b, "Path": 'value', "Item": 2.0}, output="Bundle", typ=Bundle)
    state = a if flag else b
    state = state
    value = node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value'}, output="Item", typ=Float)
    return (state, value,)
''', "NFTest_bundle_switch")
    switch = _one_node(switch_group, "GeometryNodeSwitch")
    check(switch.input_type == "BUNDLE", f"Bundle switch type mismatch: {switch.input_type}")
    check(switch.outputs[0].bl_idname == "NodeSocketBundle", "Bundle Switch output socket mismatch")

    repeat_group = compile_group('''
def nf_fixture(count: Int['Count'] = 3):
    state = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value', "Item": 1.0}, output="Bundle", typ=Bundle)
    for i in repeat_range(count):
        value = node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value'}, output="Item", typ=Float)
        state = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value', "Item": value + 1.0}, output="Bundle", typ=Bundle)
    state = state
    value = node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value'}, output="Item", typ=Float)
    return (state, value,)
''', "NFTest_bundle_repeat")
    repeat_output = _one_node(repeat_group, "GeometryNodeRepeatOutput")
    state_item = next(item for item in repeat_output.repeat_items if item.name == "state")
    check(state_item.socket_type == "BUNDLE", f"Repeat Bundle state item type mismatch: {state_item.socket_type}")


def test_bundle_transactional_update_rebuilds_dynamic_signature_and_preserves_identity():
    before = '''
class State:
    a: Float
    b: Vector
def nf_fixture(a: Float['A'], b: Vector['B']):
    state = State(a,b)
    state = state
    return (state,)
'''
    after = '''
class State:
    b: Vector
    c: Bool
def nf_fixture(b: Vector['B'], c: Bool['C']):
    state = State(b,c)
    state = state
    return (state,)
'''
    group = compile_group(before, "NFTest_bundle_update")
    pointer = group.as_pointer()
    combine = _one_node(group, "NodeCombineBundle")
    check(_bundle_items(combine) == [("Type", "STRING", "AUTO"), ("a", "FLOAT", "AUTO"), ("b", "VECTOR", "AUTO")], "initial Bundle signature mismatch")
    group = prepared_create_or_update(after, group.name, existing_group=group)
    check(group.as_pointer() != pointer, "Bundle publication did not return a replacement")
    combine = _one_node(group, "NodeCombineBundle")
    check(_bundle_items(combine) == [("Type", "STRING", "AUTO"), ("b", "VECTOR", "AUTO"), ("c", "BOOLEAN", "AUTO")], f"updated Bundle signature mismatch: {_bundle_items(combine)}")
    real_inputs = [socket for socket in combine.inputs if socket.bl_idname != "NodeSocketVirtual" and socket.name != "Type"]
    check([socket.name for socket in real_inputs] == ["b", "c"], f"updated Bundle input order mismatch: {[socket.name for socket in real_inputs]}")
    check(all(socket.is_linked for socket in real_inputs), "updated Bundle dynamic inputs lost links")



def test_bundle_empty_and_store_creates_nested_path():
    group = compile_group('''
def nf_fixture(geo: Geometry['Geometry']):
    state = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'created/value', "Item": 5.0}, output="Bundle", typ=Bundle)
    value = node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'created/value'}, output="Item", typ=Float)
    geometry = set_position(geo, position() + vector(value, 0.0, 0.0))
    state = state
    return (geometry, state,)
''', "NFTest_bundle_create_nested_path")
    combine = _one_node(group, "NodeCombineBundle")
    check(len(combine.bundle_items) == 0, "empty Combine Bundle unexpectedly created items")
    position = _evaluate_single_vertex(group, "NFTest_bundle_created_path_eval")
    check(abs(position[0] - 5.0) < 1e-5, f"Store Bundle Item did not create nested path: {position}")


def test_bundle_transactional_failure_rolls_back_dynamic_signature():
    before = '''
class State:
    a: Float
    b: Vector
def nf_fixture(a: Float['A'], b: Vector['B']):
    state = State(a,b)
    state = state
    return (state,)
'''
    after = '''
class State:
    c: Bool
def nf_fixture(c: Bool['C']):
    state = State(c)
    state = state
    return (state,)
'''
    group = compile_group(before, "NFTest_bundle_update_rollback")
    original_pointer = group.as_pointer()
    original_signature = _bundle_items(_one_node(group, "NodeCombineBundle"))
    original_complete_working = blender_group_backend.BlenderGroupBuildTransaction.complete_working
    def fail_complete_working(*args, **kwargs):
        raise RuntimeError("Injected NodeForge cutover failure")
    blender_group_backend.BlenderGroupBuildTransaction.complete_working = fail_complete_working
    try:
        try:
            group = prepared_create_or_update(after, group.name, existing_group=group)
        except RuntimeError:
            pass
        else:
            raise AssertionError("injected Bundle cutover failure did not raise")
    finally:
        blender_group_backend.BlenderGroupBuildTransaction.complete_working = original_complete_working
    check(group.as_pointer() == original_pointer, "failed Bundle update replaced group identity")
    restored = _one_node(group, "NodeCombineBundle")
    check(_bundle_items(restored) == original_signature, f"failed Bundle update did not restore signature: {_bundle_items(restored)}")
    real_inputs = [socket for socket in restored.inputs if socket.bl_idname != "NodeSocketVirtual" and socket.name != "Type"]
    check(all(socket.is_linked for socket in real_inputs), "failed Bundle update rollback lost dynamic input links")

@pytest.mark.parametrize("name", ["bundle", "bundle_get", "bundle_set", "input_bundle"])
def test_removed_bundle_builtin_is_unresolved_and_can_be_redeclared(name):
    """Removal releases the names for ordinary source functions."""
    from NodeForge.core.errors import CompileError
    with pytest.raises(CompileError, match=name):
        compile_group(f"def nf_fixture():\n    return {name}()", f"NFRemoved_{name}")
    root = bpy.data.node_groups.new(f"NFRedeclared_{name}", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree(
            f"def {name}(v: Float) -> Float:\n    return v+1.0\na={name}(2.0)",
            root, module_context=f"test:redeclaration:{name}",
        ).published_tree
        call = _one_node(root, "GeometryNodeGroup")
        assert call.node_tree.get("nodeforge_module_name") == name
    finally:
        bpy.data.node_groups.remove(root, do_unlink=True)


def test_straight_line_bundle_body_uses_permanent_call_ir():
    """Straight-line Bundle calls compile through the permanent typed Call IR route."""
    group = compile_group(
        '''
def nf_fixture(path: String['Path'] = 'value'):
    state = node("NodeCombineBundle", output="Bundle", typ=Bundle)
    state = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value', "Item": 2.0}, output="Bundle", typ=Bundle)
    value = node("NodeGetBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": path}, output="Item", typ=Float)
    state = node("NodeStoreBundleItem", props={"socket_type": "FLOAT"}, inputs={"Bundle": state, "Path": 'value', "Item": value + 1.0}, output="Bundle", typ=Bundle)
    state = state
    return (state,)
''',
        "NFTest_bundle_semantic_body_ir",
    )
    check(len([node for node in group.nodes if node.bl_idname == "NodeCombineBundle"]) == 1, "Bundle IRBody combine topology changed")
    check(len([node for node in group.nodes if node.bl_idname == "NodeGetBundleItem"]) == 1, "Bundle IRBody get topology changed")
    check(len([node for node in group.nodes if node.bl_idname == "NodeStoreBundleItem"]) == 2, "Bundle IRBody set topology changed")
    bpy.data.node_groups.remove(group)


def test_class_constructor_and_store_deliver_deferred_primitives_into_dynamic_defaults():
    """Typed class fields retain defaults and direct geometry links."""
    group = compile_group("""
class State:
    value: Float
    count: Int
    flag: Bool
    direction: Vector
    label: String
    geometry: Geometry
    tint: Color = (0.1, 0.2, 0.3, 0.4)
def nf_fixture() -> State:
    state=State(2.5,3,True,vector(1,2,3),"ok",cube())
    state.value=5.0
    return state
""", "NFClassDeferredDefaults")
    try:
        combine = _one_node(group,"NodeCombineBundle")
        assert [item.name for item in combine.bundle_items] == ["Type","value","count","flag","direction","label","geometry","tint"]
        for name, default in (("value",2.5),("count",3),("flag",True),("direction",(1,2,3)),("label","ok")):
            socket = combine.inputs[name]
            assert not socket.is_linked
            assert (tuple(socket.default_value) if name == "direction" else socket.default_value) == default
        assert combine.inputs["geometry"].is_linked
        assert not combine.inputs["tint"].is_linked
        assert tuple(combine.inputs["tint"].default_value) == pytest.approx((0.1, 0.2, 0.3, 0.4))
        assert not any(node.bl_idname in ("ShaderNodeValue", "FunctionNodeInputInt", "FunctionNodeInputBool",
                      "FunctionNodeInputString", "ShaderNodeCombineXYZ") for node in group.nodes)
        store = _one_node(group,"NodeStoreBundleItem")
        assert store.inputs["Bundle"].is_linked
        assert store.inputs["Path"].default_value == "value" and not store.inputs["Path"].is_linked
        assert store.inputs["Item"].default_value == 5.0 and not store.inputs["Item"].is_linked
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_raw_bundle_backend_rejects_wrong_path_and_foreign_item():
    """Native raw nodes validate physical inputs independently of legacy wrappers."""
    from NodeForge.blender.raw_nodes import build_materialized_raw_node
    from NodeForge.blender.values import DeferredConstant, Value
    from NodeForge.core.errors import CompileError
    from NodeForge.core.nf_types import NFType
    group = bpy.data.node_groups.new("NFBundleRawErrors","GeometryNodeTree")
    other = bpy.data.node_groups.new("NFBundleRawForeign","GeometryNodeTree")
    try:
        raw = group.nodes.new("NodeCombineBundle")
        state = Value(raw.outputs["Bundle"], NFType.BUNDLE)
        with pytest.raises(CompileError):
            build_materialized_raw_node(group, bl_idname="NodeGetBundleItem", props={"socket_type":"FLOAT"},
                inputs=[("Bundle", state), ("Path", DeferredConstant(NFType.FLOAT, 1.0))],
                output="Item", typ=NFType.FLOAT, outputs=None)
        foreign = other.nodes.new("ShaderNodeValue")
        with pytest.raises(CompileError, match="current Geometry Nodes group"):
            build_materialized_raw_node(group, bl_idname="NodeStoreBundleItem", props={"socket_type":"FLOAT"},
                inputs=[("Bundle", state), ("Path", DeferredConstant(NFType.STRING, "value")),
                        ("Item", Value(foreign.outputs[0], NFType.FLOAT))],
                output="Bundle", typ=NFType.BUNDLE, outputs=None)
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)
        bpy.data.node_groups.remove(other, do_unlink=True)


def test_bundle_rebuild_preserves_dynamic_direct_defaults_and_physical_bundle_link():
    """Configured dynamic item defaults survive cutover; invalid signatures roll back."""
    before = '''
class State:
    value: Float
    enabled: Bool
    direction: Vector
def nf_fixture() -> State:
    state = State(1.25, True, vector(1, 2, 3))
    state.value = 5.0
    return state
'''
    after = '''
class State:
    value: Float
    label: String
    enabled: Bool
def nf_fixture() -> State:
    state = State(7.5, "updated", False)
    state.value = 2.5
    return state
'''
    group = compile_group(before, 'NFTest_bundle_constant_update')
    root_pointer = group.as_pointer()

    def current():
        node = _one_node(group, 'NodeCombineBundle')
        return node, _one_node(group, 'NodeStoreBundleItem')

    combine, store = current()
    assert [item.name for item in combine.bundle_items] == ['Type','value', 'enabled', 'direction']
    for socket, default in (('value', 1.25), ('enabled', True), ('direction', (1, 2, 3))):
        assert not combine.inputs[socket].is_linked
        observed = combine.inputs[socket].default_value
        assert (tuple(observed) if socket == 'direction' else observed) == default
    assert store.inputs['Bundle'].is_linked
    assert store.inputs['Path'].default_value == 'value' and not store.inputs['Path'].is_linked
    assert store.inputs['Item'].default_value == 5.0 and not store.inputs['Item'].is_linked

    group = compiler.update_expression_group(group, after)
    assert group.as_pointer() != root_pointer
    root_pointer = group.as_pointer()
    combine, store = current()
    assert [item.name for item in combine.bundle_items] == ['Type','value', 'label', 'enabled']
    assert combine.inputs['value'].default_value == 7.5 and not combine.inputs['value'].is_linked
    assert combine.inputs['label'].default_value == 'updated' and not combine.inputs['label'].is_linked
    assert combine.inputs['enabled'].default_value is False and not combine.inputs['enabled'].is_linked
    assert store.inputs['Item'].default_value == 2.5 and not store.inputs['Item'].is_linked
    assert store.inputs['Bundle'].is_linked

    original_complete_working = blender_group_backend.BlenderGroupBuildTransaction.complete_working

    def fail_complete_working(*args, **kwargs):

        raise RuntimeError("Injected NodeForge cutover failure")

    blender_group_backend.BlenderGroupBuildTransaction.complete_working = fail_complete_working
    try:
        with pytest.raises(RuntimeError):
            group = compiler.update_expression_group(group, before)
    finally:
        blender_group_backend.BlenderGroupBuildTransaction.complete_working = original_complete_working
    assert group.as_pointer() == root_pointer
    combine, store = current()
    assert [item.name for item in combine.bundle_items] == ['Type','value', 'label', 'enabled']
    assert combine.inputs['value'].default_value == 7.5
    assert store.inputs['Item'].default_value == 2.5 and store.inputs['Bundle'].is_linked


def test_raw_bundle_after_removal_evaluation_copy_and_rollback():
    """Raw Bundle path and Repeat behavior survive copy and failed publication."""
    fixture = Path(__file__).parent / "expression_characterization/cases/scripts/classes_native_bundle_after_removal.nf"
    lines = fixture.read_text(encoding="utf-8").splitlines()[2:]
    lines[-1] = "return point(vector(value,0,0))"
    source = 'def nf_fixture(path: String="nested/value", count: Int=3) -> Geometry:\n' + "\n".join(
        "    " + line for line in lines
    )
    group = compile_group(source, "NFRawBundleAfterRemoval")
    clone = group.copy()
    try:
        assert _evaluate_single_vertex(group, "RawBundleOriginal") == pytest.approx((4,0,0))
        assert _evaluate_single_vertex(clone, "RawBundleCopy") == pytest.approx((4,0,0))
        # The copied source owner is deliberately ineligible for simultaneous Reload.
        bpy.data.node_groups.remove(clone, do_unlink=True)
        clone = None
        zone = _one_node(group,"GeometryNodeRepeatOutput")
        assert [(item.name,item.socket_type) for item in zone.repeat_items] == [("state","BUNDLE")]
        original_pointer = group.as_pointer()
        original_complete = blender_group_backend.BlenderGroupBuildTransaction.complete_working

        def fail(*args, **kwargs):
            """Inject a failure before the prepared replacement can commit."""
            raise RuntimeError("Injected raw Bundle cutover failure")

        blender_group_backend.BlenderGroupBuildTransaction.complete_working = fail
        try:
            with pytest.raises(RuntimeError, match="Injected raw Bundle"):
                compiler.update_expression_group(group, source.replace("value+1.0","value+2.0"))
        finally:
            blender_group_backend.BlenderGroupBuildTransaction.complete_working = original_complete
        assert group.as_pointer() == original_pointer
        assert _evaluate_single_vertex(group, "RawBundleRollback") == pytest.approx((4,0,0))
        group = compiler.update_expression_group(group, source.replace("value+1.0","value+2.0"))
        assert _evaluate_single_vertex(group, "RawBundleUpdated") == pytest.approx((7,0,0))
    finally:
        if clone is not None:
            bpy.data.node_groups.remove(clone, do_unlink=True)
        bpy.data.node_groups.remove(group, do_unlink=True)
