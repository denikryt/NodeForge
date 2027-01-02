"""Native Blender 5.2 probes for Plan 53, independent of compiler implementation."""
import bpy
import pytest


@pytest.fixture
def tree():
    """Provide and clean a temporary native node tree."""
    group = bpy.data.node_groups.new("NFClassNativeProbe", "GeometryNodeTree")
    try:
        yield group
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def _signature(group, node_type, fields):
    """Configure an ordered, explicit Bundle signature."""
    node = group.nodes.new(node_type)
    for name, socket_type in fields:
        item = node.bundle_items.new(socket_type, name)
        assert item.name == name
        assert item.structure_type == "AUTO"
    node.define_signature = True
    assert node.define_signature
    assert [(item.name, item.socket_type) for item in node.bundle_items] == list(fields)
    return node


def _link(group, out, inp):
    """Link sockets and validate their native compatibility."""
    link = group.links.new(out, inp)
    assert link.is_valid


def _evaluate(group):
    """Evaluate a geometry modifier and return its first vertex position."""
    return _evaluate_positions(group)[0]


def _evaluate_positions(group):
    """Evaluate a geometry modifier and return all mesh vertex positions."""
    mesh = bpy.data.meshes.new("NFClassNativeVertex")
    mesh.from_pydata([(0, 0, 0)], [], [])
    obj = bpy.data.objects.new("NFClassNativeObject", mesh)
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new("NativeClassProbe", "NODES")
    mod.node_group = group
    try:
        bpy.context.view_layer.update()
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        out = evaluated.to_mesh()
        try:
            return tuple(tuple(vertex.co) for vertex in out.vertices)
        finally:
            evaluated.to_mesh_clear()
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh, do_unlink=True)


def test_native_typed_bundle_store_search_switch_repeat_and_copy(tree):
    """Native typed marker, nested paths, defaults, transport and aliases evaluate."""
    group = tree
    group.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    inp, out = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")

    marker = "NodeForge.Shape@" + "a" * 64
    fields = (("Type", "STRING"), ("width", "FLOAT"), ("rotation", "ROTATION"))
    inner = _signature(group, "NodeCombineBundle", fields)
    inner.inputs["Type"].default_value = marker
    inner.inputs["width"].default_value = 2.0
    inner.inputs["rotation"].default_value = (0.0, 0.0, 0.0)
    outer = _signature(group, "NodeCombineBundle", (("Type", "STRING"), ("shape", "BUNDLE")))
    outer.inputs["Type"].default_value = "NodeForge.Leaf@" + "a" * 64
    _link(group, inner.outputs["Bundle"], outer.inputs["shape"])
    store = group.nodes.new("NodeStoreBundleItem")
    store.socket_type = "FLOAT"
    assert store.structure_type == "AUTO"
    store.inputs["Path"].default_value = "shape/width"
    store.inputs["Item"].default_value = 3.0
    _link(group, outer.outputs["Bundle"], store.inputs["Bundle"])
    switch = group.nodes.new("GeometryNodeSwitch")
    switch.input_type = "BUNDLE"
    switch.inputs["Switch"].default_value = True
    _link(group, outer.outputs["Bundle"], switch.inputs["False"])
    _link(group, store.outputs["Bundle"], switch.inputs["True"])
    repeat = group.nodes.new("GeometryNodeRepeatOutput")
    repeat.repeat_items.clear()
    repeat.repeat_items.new("BUNDLE", "State")
    repeat_in = group.nodes.new("GeometryNodeRepeatInput")
    repeat_in.pair_with_output(repeat)
    repeat_in.inputs["Iterations"].default_value = 2
    _link(group, switch.outputs["Output"], repeat_in.inputs["State"])
    _link(group, repeat_in.outputs["State"], repeat.inputs["State"])

    sep_outer = _signature(group, "NodeSeparateBundle", (("Type", "STRING"), ("shape", "BUNDLE")))
    sep_inner = _signature(group, "NodeSeparateBundle", fields)
    _link(group, repeat.outputs["State"], sep_outer.inputs["Bundle"])
    _link(group, sep_outer.outputs["shape"], sep_inner.inputs["Bundle"])
    assert sep_inner.outputs["rotation"].bl_idname == "NodeSocketRotation"

    def count_matches(bundle_type):
        search = group.nodes.new("NodeGetNestedBundlePaths")
        search.inputs["Mode"].default_value = "Bundle Type"
        search.inputs["Bundle Type"].default_value = bundle_type
        _link(group, repeat.outputs["State"], search.inputs["Bundle"])
        length = group.nodes.new("GeometryNodeListLength")
        length.data_type = "STRING"
        _link(group, search.outputs["Paths"], length.inputs["List"])
        return length.outputs["Length"]

    coordinates = group.nodes.new("ShaderNodeCombineXYZ")
    _link(group, sep_inner.outputs["width"], coordinates.inputs["X"])
    _link(group, count_matches(marker), coordinates.inputs["Y"])
    _link(group, count_matches("unrelated"), coordinates.inputs["Z"])
    position = group.nodes.new("GeometryNodeSetPosition")
    _link(group, inp.outputs["Geometry"], position.inputs["Geometry"])
    _link(group, coordinates.outputs["Vector"], position.inputs["Position"])
    _link(group, position.outputs["Geometry"], out.inputs["Geometry"])

    assert _evaluate(group) == pytest.approx((3, 1, 0))
    clone = group.copy()
    try:
        assert _evaluate(clone) == pytest.approx((3, 1, 0))
    finally:
        bpy.data.node_groups.remove(clone, do_unlink=True)

    # A zero-iteration unchanged original Bundle is independently observable.
    switch.inputs["Switch"].default_value = False
    repeat_in.inputs["Iterations"].default_value = 0
    assert _evaluate(group) == pytest.approx((2, 1, 0))


@pytest.mark.parametrize("replacement", ["remap", "retarget"])
def test_native_bundle_replacement_drops_deleted_identifiers(tree, replacement):
    """Replacing a same-label Bundle interface must not preserve stale links."""
    original = tree
    old_in = original.interface.new_socket(name="State", in_out="INPUT", socket_type="NodeSocketBundle")
    old_out = original.interface.new_socket(name="State", in_out="OUTPUT", socket_type="NodeSocketBundle")
    keep = original.interface.new_socket(name="Keep", in_out="INPUT", socket_type="NodeSocketBundle")
    keep_out = original.interface.new_socket(name="Keep Out", in_out="OUTPUT", socket_type="NodeSocketBundle")
    consumer = bpy.data.node_groups.new("NFNativeConsumer", "GeometryNodeTree")
    working = original.copy()
    try:
        first = consumer.nodes.new("NodeCombineBundle")
        call = consumer.nodes.new("GeometryNodeGroup")
        call.node_tree = original
        last = consumer.nodes.new("NodeSeparateBundle")
        last_keep = consumer.nodes.new("NodeSeparateBundle")
        _link(consumer, first.outputs["Bundle"], call.inputs["State"])
        _link(consumer, first.outputs["Bundle"], call.inputs["Keep"])
        _link(consumer, call.outputs["State"], last.inputs["Bundle"])
        _link(consumer, call.outputs["Keep Out"], last_keep.inputs["Bundle"])
        for previous in (old_in, old_out):
            interface_item = next(i for i in working.interface.items_tree if i.identifier == previous.identifier)
            working.interface.remove(interface_item)
            new = working.interface.new_socket(name=previous.name, in_out=previous.in_out, socket_type="NodeSocketBundle")
            assert new.identifier != previous.identifier
        assert next(i for i in working.interface.items_tree if i.name == "Keep").identifier == keep.identifier
        assert next(i for i in working.interface.items_tree if i.name == "Keep Out").identifier == keep_out.identifier
        if replacement == "remap":
            original.user_remap(working)
        else:
            call.node_tree = working
        assert not call.inputs["State"].is_linked
        assert not call.outputs["State"].is_linked
        assert call.inputs["Keep"].is_linked
        assert call.outputs["Keep Out"].is_linked
        assert len(consumer.links) == 2
    finally:
        bpy.data.node_groups.remove(consumer, do_unlink=True)
        bpy.data.node_groups.remove(working, do_unlink=True)


def test_native_bundle_signature_transport_and_repeated_reads(tree):
    """A group interface transports an unchanged typed Bundle to multiple consumers."""
    fields = (("Type", "STRING"), ("width", "FLOAT"), ("rotation", "ROTATION"))
    inner = _signature(tree, "NodeCombineBundle", fields)
    inner.inputs["Type"].default_value = "NodeForge.Shape@" + "a" * 64
    inner.inputs["width"].default_value = 4.0
    helper = bpy.data.node_groups.new("NFNativeBundlePassThrough", "GeometryNodeTree")
    try:
        helper.interface.new_socket(name="State", in_out="INPUT", socket_type="NodeSocketBundle")
        helper.interface.new_socket(name="State", in_out="OUTPUT", socket_type="NodeSocketBundle")
        source = helper.nodes.new("NodeGroupInput")
        target = helper.nodes.new("NodeGroupOutput")
        _link(helper, source.outputs["State"], target.inputs["State"])
        call = tree.nodes.new("GeometryNodeGroup")
        call.node_tree = helper
        _link(tree, inner.outputs["Bundle"], call.inputs["State"])
        separate = _signature(tree, "NodeSeparateBundle", fields)
        _link(tree, call.outputs["State"], separate.inputs["Bundle"])
        tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        tree.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        source = tree.nodes.new("NodeGroupInput")
        target = tree.nodes.new("NodeGroupOutput")
        coordinates = tree.nodes.new("ShaderNodeCombineXYZ")
        for axis in ("X", "Y"):
            _link(tree, separate.outputs["width"], coordinates.inputs[axis])
        position = tree.nodes.new("GeometryNodeSetPosition")
        _link(tree, source.outputs["Geometry"], position.inputs["Geometry"])
        _link(tree, coordinates.outputs["Vector"], position.inputs["Position"])
        _link(tree, position.outputs["Geometry"], target.inputs["Geometry"])
        assert _evaluate(tree) == pytest.approx((4, 4, 0))
        assert len(separate.outputs["width"].links) == 2
    finally:
        bpy.data.node_groups.remove(helper, do_unlink=True)


def test_native_bundle_signature_accepts_all_planned_field_types(tree):
    """All accepted class field types have matching native signature sockets."""
    names_types_sockets = (
        ("Type", "STRING", "NodeSocketString"),
        ("width", "FLOAT", "NodeSocketFloat"),
        ("count", "INT", "NodeSocketInt"),
        ("enabled", "BOOLEAN", "NodeSocketBool"),
        ("direction", "VECTOR", "NodeSocketVector"),
        ("color", "RGBA", "NodeSocketColor"),
        ("rotation", "ROTATION", "NodeSocketRotation"),
        ("mesh", "GEOMETRY", "NodeSocketGeometry"),
        ("material", "MATERIAL", "NodeSocketMaterial"),
        ("object", "OBJECT", "NodeSocketObject"),
        ("nested", "BUNDLE", "NodeSocketBundle"),
    )
    fields = tuple((name, typ) for name, typ, _ in names_types_sockets)
    expected = [(name, socket) for name, _, socket in names_types_sockets]
    combine = _signature(tree, "NodeCombineBundle", fields)
    separate = _signature(tree, "NodeSeparateBundle", fields)
    assert [(s.name, s.bl_idname) for s in combine.inputs if s.name] == expected
    assert [(s.name, s.bl_idname) for s in separate.outputs if s.name] == expected
    for name in ("Type", "width", "count", "enabled", "direction", "color", "rotation"):
        assert hasattr(combine.inputs[name], "default_value")
    for name in ("mesh", "nested"):
        assert not hasattr(combine.inputs[name], "default_value")


def test_class_constructor_and_nested_projection_evaluated_geometry():
    """Runtime and constant values survive typed Bundle projection and alias reuse."""
    from NodeForge.workflow import compiler
    group = bpy.data.node_groups.new("NFClassProjection", "GeometryNodeTree")
    try:
        group = compiler.compile_source_in_tree("""
class Dimensions:
    width: Float
    height: Float = 2.0
    depth: Int = 3
class Leaf:
    dimensions: Dimensions
width = input(4.0)
leaf = Leaf(Dimensions(width))
alias = leaf
w = leaf.dimensions.width
h = alias.dimensions.height
d = alias.dimensions.depth
output(point(vector(w, h, d)))
""", group, module_context="test:class-projection").published_tree
        combines = [node for node in group.nodes if node.bl_idname == "NodeCombineBundle"]
        separates = [node for node in group.nodes if node.bl_idname == "NodeSeparateBundle"]
        assert len(combines) == len(separates) == 2
        dimensions = next(node for node in combines if node.inputs.get("width"))
        assert dimensions.inputs["width"].is_linked
        assert dimensions.inputs["height"].default_value == 2.0
        assert dimensions.inputs["depth"].default_value == 3
        assert _evaluate(group) == pytest.approx((4.0, 2.0, 3.0))
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


@pytest.mark.parametrize("statement", [
    "value = Shape()",
    "value = Shape(width=1, unexpected=2)",
    "value = Shape(1, width=2)",
    "value = Shape('not a width')",
    "value = Shape(1).missing",
    "value = Shape",
    "output(Shape(1))",
    "value = [Shape(1)]",
])
def test_class_invalid_use_preserves_original_graph(statement):
    from NodeForge.workflow import compiler
    from NodeForge.core.errors import CompileError
    group = bpy.data.node_groups.new("NFClassInvalidUse", "GeometryNodeTree")
    try:
        original = group.nodes.new("ShaderNodeMath")
        before = {item.as_pointer() for item in bpy.data.node_groups}
        with pytest.raises(CompileError):
            compiler.compile_source_in_tree("class Shape:\n    width: Float\n" + statement,
                                            group, module_context="test:class-invalid")
        assert list(group.nodes) == [original]
        assert {item.as_pointer() for item in bpy.data.node_groups} == before
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_class_object_projection_preserves_independent_info_configuration():
    from NodeForge.workflow import compiler
    group = bpy.data.node_groups.new("NFClassObjectProjection", "GeometryNodeTree")
    try:
        group = compiler.compile_source_in_tree("""
class Target:
    obj: Object
target = Target(node("GeometryNodeInputObject", output="Object", typ=Object))
first = target.obj
first.info(transform_space="ORIGINAL", as_instance=False)
alias = first
a = alias.location
b = first.geometry
second = target.obj
second.info(transform_space="RELATIVE", as_instance=True)
c = second.geometry
""", group, module_context="test:class-object").published_tree
        assert len([node for node in group.nodes if node.bl_idname == "NodeSeparateBundle"]) == 1
        info = [node for node in group.nodes if node.bl_idname == "GeometryNodeObjectInfo"]
        assert len(info) == 2
        assert {(node.transform_space, node.inputs["As Instance"].default_value) for node in info} == {
            ("ORIGINAL", False), ("RELATIVE", True),
        }
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_class_store_is_functional_and_preserves_previous_projection():
    from NodeForge.workflow import compiler
    group = bpy.data.node_groups.new("NFClassStoreProjection", "GeometryNodeTree")
    try:
        group = compiler.compile_source_in_tree("""
class Shape:
    width: Float
class Leaf:
    shape: Shape
leaf = Leaf(Shape(1.0))
old = leaf
before = leaf.shape.width
leaf.shape.width = 2
middle = leaf
leaf.shape = Shape(3.0)
original = old.shape.width
moved = middle.shape.width
current = leaf.shape.width
output(point(vector(before + original, moved, current)))
""", group, module_context="test:class-store").published_tree
        stores = [node for node in group.nodes if node.bl_idname == "NodeStoreBundleItem"]
        assert [(node.inputs["Path"].default_value, node.socket_type) for node in stores] == [
            ("shape/width", "FLOAT"), ("shape", "BUNDLE"),
        ]
        assert stores[0].inputs["Item"].default_value == 2.0
        assert _evaluate(group) == pytest.approx((2.0, 2.0, 3.0))
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


@pytest.mark.parametrize("statement", [
    "shape.width = 'invalid'",
    "shape.missing = 2",
    "shape.width.inner = 2",
    "shape.Type = 'invalid'",
    "shape.width += 2",
    "Shape(1).width = 2",
    "other.width = 2",
    "value = 1\nvalue.width = 2",
    "shape.width = Shape(1)",
])
def test_class_invalid_store_preserves_original_graph(statement):
    from NodeForge.workflow import compiler
    from NodeForge.core.errors import CompileError
    group = bpy.data.node_groups.new("NFClassInvalidStore", "GeometryNodeTree")
    try:
        original = group.nodes.new("ShaderNodeMath")
        with pytest.raises(CompileError):
            compiler.compile_source_in_tree("class Shape:\n    width: Float\nshape = Shape(1)\n" + statement,
                                            group, module_context="test:class-store-invalid")
        assert list(group.nodes) == [original]
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_class_schema_reload_removes_only_incompatible_native_links():
    """Same nominal signature, changed nested schema: reallocate Bundle IDs."""
    from NodeForge.workflow import compiler
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts
    from NodeForge.semantic.function_instances import interface_contract
    source = """class Shape:
    width: Float = 1.0
class Leaf:
    shape: Shape
def identity(value: Leaf) -> Leaf:
    return value
"""
    group = compiler.create_expression_group(source, "NFClassSchemaReload")
    consumer = bpy.data.node_groups.new("NFClassConsumer", "GeometryNodeTree")
    try:
        call = consumer.nodes.new("GeometryNodeGroup")
        call.node_tree = group
        bundle = _signature(consumer, "NodeCombineBundle", (("Type", "STRING"),))
        sep = _signature(consumer, "NodeSeparateBundle", (("Type", "STRING"),))
        _link(consumer, bundle.outputs["Bundle"], call.inputs[0])
        _link(consumer, call.outputs[0], sep.inputs["Bundle"])
        old = read_class_socket_contracts(group)
        old_interface = interface_contract(group)
        assert len(old) == 2 and len(set(old.values())) == 1
        group = compiler.update_expression_group(group, source.replace("1.0", "2.0"))
        assert read_class_socket_contracts(group) == old
        assert len(consumer.links) == 2
        group = compiler.update_expression_group(group, source.replace("Float = 1.0", "Int = 1"))
        new = read_class_socket_contracts(group)
        assert not (new.keys() & old.keys())
        assert next(iter(new.values()))[0] == next(iter(old.values()))[0]
        assert next(iter(new.values()))[1] != next(iter(old.values()))[1]
        assert interface_contract(group) != old_interface
        assert call.node_tree == group
        assert len(consumer.links) == 0
    finally:
        bpy.data.node_groups.remove(consumer, do_unlink=True)
        bpy.data.node_groups.remove(group, do_unlink=True)


@pytest.mark.parametrize("mode", ["EXPRESSION", "GROUPS_ONLY"])
@pytest.mark.parametrize("fault", ["input_to_raw", "output_to_raw", "remove_row", "swap_classes",
                                    "swap_directions", "remove_snapshot", "remove_all"])
def test_class_group_metadata_corruption_is_controlled(mode, fault, monkeypatch):
    """A damaged saved class contract must fail without native publication."""
    import json

    from NodeForge.workflow import compiler
    from NodeForge.blender.group_backend import BlenderGroupBuildTransaction
    from NodeForge.semantic.class_socket_contracts import (
        CLASS_SOCKET_CONTRACT_PROP, FUNCTION_INTERFACE_CONTRACT_PROP, read_class_socket_contracts,
    )
    from NodeForge.core.errors import CompileError

    source = """class Shape:
    width: Float
class Leaf:
    height: Float
def identity(p: Shape, raw: Bundle, leaf: Leaf):
    result = p
    return {"shape": result, "raw": raw, "leaf": leaf}
"""
    changed = source.replace("result = p", "result = Shape(p.width + 1.0)")
    before = {g.as_pointer() for g in bpy.data.node_groups}
    consumer = bpy.data.node_groups.new("NFClassCorruptConsumer", "GeometryNodeTree")
    try:
        if mode == "EXPRESSION":
            group = compiler.create_expression_group(source, "NFClassCorrupt")
            call = consumer.nodes.new("GeometryNodeGroup")
            call.node_tree = group
        else:
            outcome = compiler.compile_source_in_tree(source, consumer, module_context="test:class-corruption")
            assert outcome.outcome == "GROUPS_ONLY"
            consumer = outcome.published_tree
            call, = [n for n in consumer.nodes if n.bl_idname == "GeometryNodeGroup"]
            group = call.node_tree
        original = read_class_socket_contracts(group, verify_saved=True)
        assert len(original) == 4
        for socket in call.inputs:
            bundle = _signature(consumer, "NodeCombineBundle", (("Value", "FLOAT"),))
            _link(consumer, bundle.outputs["Bundle"], socket)
        for socket in call.outputs:
            separate = _signature(consumer, "NodeSeparateBundle", (("Value", "FLOAT"),))
            _link(consumer, socket, separate.inputs["Bundle"])
        rows = json.loads(group[CLASS_SOCKET_CONTRACT_PROP])
        if fault in {"input_to_raw", "output_to_raw"}:
            direction = "INPUT" if fault == "input_to_raw" else "OUTPUT"
            raw, = [item for item in group.interface.items_tree if item.item_type == "SOCKET"
                    and item.in_out == direction and (direction, item.identifier) not in original]
            next(row for row in rows if row["direction"] == direction)["identifier"] = raw.identifier
        elif fault == "remove_row":
            rows.pop()
        elif fault == "swap_classes":
            first, second = [row for row in rows if row["direction"] == "INPUT"]
            first["identifier"], second["identifier"] = second["identifier"], first["identifier"]
        elif fault == "swap_directions":
            first = next(row for row in rows if row["direction"] == "INPUT")
            second = next(row for row in rows if row["direction"] == "OUTPUT" and row["type"] != first["type"])
            first["direction"], second["direction"] = second["direction"], first["direction"]
            first["identifier"], second["identifier"] = second["identifier"], first["identifier"]
        if fault in {"remove_snapshot", "remove_all"}:
            del group[FUNCTION_INTERFACE_CONTRACT_PROP]
        if fault == "remove_all":
            del group[CLASS_SOCKET_CONTRACT_PROP]
        else:
            group[CLASS_SOCKET_CONTRACT_PROP] = json.dumps(rows)
        with pytest.raises(CompileError, match="class socket metadata"):
            read_class_socket_contracts(group, verify_saved=True)

        def state():
            return (
                call.node_tree.as_pointer(),
                tuple((i.in_out, i.identifier, i.name) for i in group.interface.items_tree if i.item_type == "SOCKET"),
                tuple(sorted((link.from_node.name, link.from_socket.identifier,
                              link.to_node.name, link.to_socket.identifier) for link in consumer.links)),
                group.get(CLASS_SOCKET_CONTRACT_PROP),
                group.get(FUNCTION_INTERFACE_CONTRACT_PROP),
                {g.as_pointer() for g in bpy.data.node_groups},
            )

        saved = state()

        def unexpected_remap(*args):
            pytest.fail("Corrupted class metadata reached native remap")

        monkeypatch.setattr(BlenderGroupBuildTransaction, "_remap_native", unexpected_remap)
        with pytest.raises(CompileError, match="class socket metadata"):
            if mode == "EXPRESSION":
                compiler.update_expression_group(group, changed)
            else:
                compiler.compile_source_in_tree(changed, consumer, module_context="test:class-corruption")
        assert state() == saved
    finally:
        _remove_method_test_groups(before)


def test_mixed_class_raw_schema_update_preserves_compatible_links():
    """Only sockets whose nominal schema changed receive replacement IDs."""
    from NodeForge.workflow import compiler
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts

    source = """class Shape:
    width: Float = 1.0
class Leaf:
    height: Float
def identity(shape: Shape, raw: Bundle, leaf: Leaf):
    return {"shape": shape, "raw": raw, "leaf": leaf}
"""
    before = {g.as_pointer() for g in bpy.data.node_groups}
    consumer = bpy.data.node_groups.new("NFClassMixedConsumer", "GeometryNodeTree")
    try:
        group = compiler.create_expression_group(source, "NFClassMixed")
        call = consumer.nodes.new("GeometryNodeGroup")
        call.node_tree = group
        for socket in call.inputs:
            bundle = _signature(consumer, "NodeCombineBundle", (("Value", "FLOAT"),))
            _link(consumer, bundle.outputs["Bundle"], socket)
        for socket in call.outputs:
            sep = _signature(consumer, "NodeSeparateBundle", (("Value", "FLOAT"),))
            _link(consumer, socket, sep.inputs["Bundle"])
        old = read_class_socket_contracts(group, verify_saved=True)
        assert len(consumer.links) == 6
        group = compiler.update_expression_group(group, source.replace("1.0", "2.0"))
        assert read_class_socket_contracts(group, verify_saved=True) == old
        assert len(consumer.links) == 6
        group = compiler.update_expression_group(group, source.replace("Float = 1.0", "Int = 1"))
        new = read_class_socket_contracts(group, verify_saved=True)
        assert len(consumer.links) == 4
        assert {key for key in old if old[key][0].name == "Leaf"} == {
            key for key in new if new[key][0].name == "Leaf"
        }
        assert not ({key for key in old if old[key][0].name == "Shape"}
                    & {key for key in new if new[key][0].name == "Shape"})
    finally:
        _remove_method_test_groups(before)


@pytest.mark.parametrize(
    ("expression", "constructor_count"),
    [("value", 0), ("Leaf(Shape(value.shape.width))", 2)],
    ids=["pass-through", "constructors"],
)
def test_prepared_class_interface_materializes_without_source_session(monkeypatch, expression, constructor_count):
    """Materialize both pass-through and constructed class values without a source session."""
    from NodeForge.workflow import compiler
    from NodeForge.core.compiler_identities import ModuleId, GroupCompilationIdentity, module_definition_function_id
    from NodeForge.semantic.source_callables import serialize_local_signature
    from NodeForge.semantic.function_signatures import compile_function_signature
    from NodeForge.semantic.source_modules import parse_source_module
    from NodeForge.semantic.function_bodies import compile_function_definition
    from NodeForge.blender.group_backend import BlenderGroupBuildRequest
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts
    from NodeForge.semantic.function_instances import inline_semantic_fingerprint
    backend = compiler._new_group_backend()
    source = f"class Shape:\n    width: Float\nclass Leaf:\n    shape: Shape\ndef identity(value: Leaf) -> Leaf:\n    return {expression}"
    def prepare(text):
        snapshot = parse_source_module(text, ModuleId("ROOT_TEXT", "test:detached-class"))
        session = backend.new_source_callable_session()
        env, values = session.callable_environment_for_module(snapshot)
        fn = snapshot.definitions["identity"]
        definition = snapshot.definition_ref("identity")
        sig = compile_function_signature(fn, owner_scope="owner", declaration_owner=definition.stable_key(),
                                         type_resolver=session.type_resolver(env))
        types = {item.target_name: item.typ for item in sig.declarations}
        function_id = module_definition_function_id(definition, serialize_local_signature(tuple(types), types))
        return session.prepare_definition(function_id=function_id,
            identity=GroupCompilationIdentity(None, "owner", definition.stable_key(), function_id.stable_key()),
            fn=fn, callable_environment=env, compile_time_values=values, source_module=snapshot,
            helper_namespace="identity")
    first = prepare(source)
    second = prepare(source.replace("Float", "Int"))
    assert inline_semantic_fingerprint(first) != inline_semantic_fingerprint(second)
    from NodeForge.core import class_types

    def unexpected_marker(*args):
        pytest.fail("Detached constructor attempted to compute a marker during lowering")

    monkeypatch.setattr(class_types, "class_type_marker", unexpected_marker)
    groups = []
    try:
        for prepared in (first, second):
            group = backend.create_or_update(BlenderGroupBuildRequest(prepared_compilation=prepared.group,
                                     name="NFDetachedClass", source_callable_session=None))
            groups.append(group)
            assert set(read_class_socket_contracts(group, verify_saved=True).values()) == set(prepared.group.interface.class_schemas)
            markers = [n.inputs["Type"].default_value for n in group.nodes if n.bl_idname == "NodeCombineBundle"]
            assert len(markers) == constructor_count
            assert all(marker.startswith("NodeForge.") for marker in markers)
    finally:
        for group in groups:
            bpy.data.node_groups.remove(group, do_unlink=True)


def _remove_method_test_groups(before):
    """Remove only groups created for this test, including private method definitions."""
    for group in tuple(bpy.data.node_groups):
        if group.as_pointer() not in before:
            bpy.data.node_groups.remove(group, do_unlink=True)


def test_shared_method_receivers_return_types_and_definition_names():
    from NodeForge.workflow import compiler
    from NodeForge.core.compiler_identities import parse_module_definition_function_id
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts
    before = {group.as_pointer() for group in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFClassMethodSharing", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree("""
class Shape:
    width: Float
    def measure(self) -> Float:
        return self.width
    def moved(self, other: Shape) -> Shape:
        return Shape(self.width + other.width)
class Other:
    width: Float
    def measure(self) -> Float:
        return self.width
def measure(width: Float) -> Float:
    return width
original=Shape(1.0)
alias=original
moved=original.moved(Shape(2.0))
first=alias.measure()
second=moved.measure()
third=Other(4.0).measure()
x=measure(first + second)
output(point(vector(x,third,moved.width)))
""", root, module_context="test:method-sharing").published_tree
        calls = {node.label: node for node in root.nodes if node.bl_idname == "GeometryNodeGroup"}
        assert {"Shape.original.moved", "Shape.alias.measure", "Shape.moved.measure", "Other.measure"} <= calls.keys()
        shared = calls["Shape.alias.measure"].node_tree
        assert shared == calls["Shape.moved.measure"].node_tree
        assert shared != calls["Other.measure"].node_tree
        assert shared.name == "Shape.measure"
        fid = parse_module_definition_function_id(shared["nodeforge_module_definition"])
        assert fid.name == "Shape.measure"
        inputs = [item for item in shared.interface.items_tree if item.item_type == "SOCKET" and item.in_out == "INPUT"]
        assert [item.name for item in inputs] == ["Self"]
        assert len(read_class_socket_contracts(shared)) == 1
        assert _evaluate(root) == pytest.approx((4.0, 4.0, 3.0))
    finally:
        _remove_method_test_groups(before)


@pytest.mark.parametrize("kind", ["LOCAL", "EXAMPLES", "PACKAGE"])
def test_private_method_reload_from_class_only_source_owner(kind, tmp_path, monkeypatch):
    from NodeForge.workflow import compiler
    from NodeForge.environment import local_sources, packages
    from NodeForge.core.compiler_identities import parse_module_definition_function_id
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts
    import json
    source = "class Shape:\n    width: Float\n    def measure(self) -> Float:\n        return self.width + 1.0\n"
    if kind == "LOCAL":
        local = tmp_path / "local"
        local.mkdir()
        monkeypatch.setattr(local_sources, "_default_local_catalog_dir", lambda: local)
        monkeypatch.setattr(local_sources, "_local_sources_registry_path", lambda: tmp_path / "registry.json")
        file = local / "class_sample.nf"
        file.write_text(source, encoding="utf-8")
        script = "from local import class_sample\nshape=class_sample.Shape(2.0)\n"
    else:
        package = tmp_path / "source_package"
        namespace = "examples" if kind == "EXAMPLES" else "functions"
        folder = package / namespace
        folder.mkdir(parents=True)
        (folder / "class_sample.nf").write_text(source, encoding="utf-8")
        (package / "nodeforge_package.json").write_text(json.dumps({
            "schema_version": 1, "id": "vendor.class_sample", "import_name": "class_sample_pkg",
            "name": "Class Sample", "version": "1.0.0", "author": "Test",
            "description": "Method Reload fixture", "contents": {namespace: namespace},
            "nodeforge_min_version": "0.65.0",
        }), encoding="utf-8")
        manifest = packages.install_package_directory(package)
        file = manifest.root_for(namespace) / "class_sample.nf"
        script = ("from examples import class_sample\nshape=class_sample.Shape(2.0)\n" if kind == "EXAMPLES"
                  else "from packages import class_sample_pkg\nshape=class_sample_pkg.class_sample.Shape(2.0)\n")
    script += "output(point(vector(shape.measure(),0,0)))"
    before = {group.as_pointer() for group in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFClassPrivateMethodReload", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree(script, root, module_context="test:method-import:" + kind).published_tree
        node = next(node for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
        group = node.node_tree
        fid = parse_module_definition_function_id(group["nodeforge_module_definition"])
        assert (fid.module.kind, fid.name) == (kind, "Shape.measure")
        contracts = read_class_socket_contracts(group)
        pointer = group.as_pointer()
        assert _evaluate(root) == pytest.approx((3.0, 0.0, 0.0))
        assert compiler.update_library_catalog_group(group).as_pointer() == pointer
        file.write_text(source.replace("1.0", "4.0"), encoding="utf-8")
        packages.invalidate_caches()
        group = compiler.update_library_catalog_group(group)
        assert group.as_pointer() != pointer
        assert node.node_tree == group
        assert read_class_socket_contracts(group) == contracts
        assert _evaluate(root) == pytest.approx((6.0, 0.0, 0.0))
    finally:
        _remove_method_test_groups(before)


def test_root_text_private_method_reload_after_save_reopen(tmp_path):
    from NodeForge.workflow import compiler
    from NodeForge.core.compiler_identities import parse_module_definition_function_id
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts
    source = """class Shape:
    width: Float
    def measure(self) -> Float:
        return self.width + 1.0
shape = Shape(2.0)
output(point(vector(shape.measure(), 0, 0)))
"""
    text = bpy.data.texts.new("NFClassMethodRootText")
    text.write(source)
    context = compiler.ensure_source_text_context(text)
    root = bpy.data.node_groups.new("NFClassMethodReopen", "GeometryNodeTree")
    root = compiler.compile_source_in_tree(source, root, module_context=context).published_tree
    group = next(node.node_tree for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    root_name, text_name = root.name, text.name
    definition = group["nodeforge_module_definition"]
    contracts = read_class_socket_contracts(group)
    root.use_fake_user = True
    text.use_fake_user = True
    filename = str(tmp_path / "class-method-reopen.blend")
    bpy.ops.wm.save_as_mainfile(filepath=filename)
    bpy.ops.wm.open_mainfile(filepath=filename)
    root = bpy.data.node_groups[root_name]
    text = bpy.data.texts[text_name]
    group = next(node.node_tree for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    try:
        assert group["nodeforge_module_definition"] == definition
        assert parse_module_definition_function_id(definition).module.origin == context
        assert read_class_socket_contracts(group) == contracts
        assert compiler.ensure_source_text_context(text) == context
        assert _evaluate(root) == pytest.approx((3.0, 0, 0))
        text.clear()
        text.write(source.replace("1.0", "5.0"))
        group = compiler.update_library_catalog_group(group)
        assert group["nodeforge_module_definition"] == definition
        assert read_class_socket_contracts(group) == contracts
        assert _evaluate(root) == pytest.approx((7.0, 0, 0))
    finally:
        bpy.data.node_groups.remove(root, do_unlink=True)
        bpy.data.node_groups.remove(group, do_unlink=True)
        bpy.data.texts.remove(text)


@pytest.mark.parametrize("statement", [
    "result=shape.measure(self=shape)",
    "result=shape.measure(1.0)",
    "result=shape.no_such_method()",
    "result=Shape.measure()",
    "result=shape.blend(Other(1.0))",
    "result=shape.blend(input())",
])
def test_invalid_method_calls_leave_root_unchanged(statement):
    from NodeForge.workflow import compiler
    from NodeForge.core.errors import CompileError
    root = bpy.data.node_groups.new("NFInvalidClassMethod", "GeometryNodeTree")
    before = {group.as_pointer() for group in bpy.data.node_groups}
    source = """class Shape:
    width: Float
    def measure(self) -> Float:
        return self.width
    def blend(self, other: Shape) -> Shape:
        return other
class Other:
    width: Float
shape=Shape(2.0)
"""
    try:
        existing = root.nodes.new("ShaderNodeMath")
        with pytest.raises(CompileError):
            compiler.compile_source_in_tree(source + statement, root, module_context="test:invalid-method")
        assert list(root.nodes) == [existing]
        assert {group.as_pointer() for group in bpy.data.node_groups} == before
    finally:
        bpy.data.node_groups.remove(root, do_unlink=True)


def test_methods_with_same_declaration_path_in_distinct_modules(tmp_path, monkeypatch):
    from NodeForge.workflow import compiler
    from NodeForge.environment import local_sources
    from NodeForge.core.compiler_identities import parse_module_definition_function_id
    local = tmp_path / "local"
    local.mkdir()
    monkeypatch.setattr(local_sources, "_default_local_catalog_dir", lambda: local)
    monkeypatch.setattr(local_sources, "_local_sources_registry_path", lambda: tmp_path / "registry.json")
    for name, offset in (("a", 0), ("b", 1)):
        (local / (name + ".nf")).write_text(
            f"class Shape:\n    width: Float\n    def measure(self, offset: Float) -> Float:\n"
            f'        panel([offset], name="Options")\n        return self.width + offset + {offset}.0\n',
            encoding="utf-8",
        )
    before = {group.as_pointer() for group in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFClassMethodModuleSharing", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree("""
from local import a, b
left=a.Shape(1.0)
right=b.Shape(2.0)
x=left.measure(0.0)
y=right.measure(0.0)
z=left.measure(1.0)
output(point(vector(x,y,z)))
""", root, module_context="test:method-module-sharing").published_tree
        calls = [node for node in root.nodes if node.bl_idname == "GeometryNodeGroup"]
        left = [node.node_tree for node in calls if node.label == "Shape.left.measure"]
        right = [node.node_tree for node in calls if node.label == "Shape.right.measure"]
        assert len(left) == 2 and len(right) == 1
        assert left[0] == left[1] and left[0] != right[0]
        ids = [parse_module_definition_function_id(group["nodeforge_module_definition"]) for group in (left[0], right[0])]
        assert ids[0].name == ids[1].name == "Shape.measure"
        assert ids[0].module != ids[1].module
        for group in (left[0], right[0]):
            inputs = [item for item in group.interface.items_tree if item.item_type == "SOCKET" and item.in_out == "INPUT"]
            assert [item.name for item in inputs] == ["Self", "offset"]
            assert inputs[0].parent.item_type != "PANEL" or inputs[0].parent.name != "Options"
            assert inputs[1].parent.name == "Options"
        assert _evaluate(root) == pytest.approx((1.0, 3.0, 2.0))
    finally:
        _remove_method_test_groups(before)


@pytest.mark.parametrize("enabled,expected", [(True, (2,5,3)), (False, (5,14,13))])
def test_class_switches_and_unrolled_construction(enabled, expected):
    """Both branch forms preserve nominal type and unroll compile-time constructors."""
    from NodeForge.workflow import compiler
    root = bpy.data.node_groups.new("NFClassSwitches", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree(f"""
class Shape:
    width: Float
    height: Float
enabled=input({enabled})
if enabled:
    shape=Shape(2.0,3.0)
else:
    shape=Shape(5.0,7.0)
selected=shape if enabled else Shape(11.0,13.0)
for i in range(3):
    selected=Shape(selected.width+1.0,selected.height)
output(point(vector(shape.width,selected.width,selected.height)))
""", root, module_context="test:class-switches").published_tree
        switches = [node for node in root.nodes if node.bl_idname == "GeometryNodeSwitch"]
        assert len(switches) == 2
        assert all(node.input_type == "BUNDLE" for node in switches)
        assert len([node for node in root.nodes if node.bl_idname == "NodeCombineBundle"]) == 6
        assert not any(node.bl_idname == "GeometryNodeRepeatOutput" for node in root.nodes)
        assert _evaluate(root) == pytest.approx(expected)
    finally:
        bpy.data.node_groups.remove(root, do_unlink=True)


@pytest.mark.parametrize("count", [0, 1, 3])
def test_class_repeat_nested_field_update(count):
    """One Bundle state carries nested stores; old aliases remain independent."""
    from NodeForge.workflow import compiler
    root = bpy.data.node_groups.new("NFClassRepeat", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree(f"""
class Dimensions:
    width: Float
    height: Float
class Leaf:
    dimensions: Dimensions
count=input({count})
leaf=Leaf(Dimensions(1.0,2.0))
alias=leaf
before=leaf.dimensions.width
for i in repeat_range(count):
    if i > 0:
        leaf.dimensions.width=leaf.dimensions.width+2.0
    else:
        leaf.dimensions.width=leaf.dimensions.width+1.0
    leaf=Leaf(Dimensions(leaf.dimensions.width,leaf.dimensions.height+1.0))
output(point(vector(before,leaf.dimensions.width,leaf.dimensions.height+alias.dimensions.height)))
""", root, module_context="test:class-repeat").published_tree
        repeat = next(node for node in root.nodes if node.bl_idname == "GeometryNodeRepeatOutput")
        assert [(item.name, item.socket_type) for item in repeat.repeat_items] == [("leaf","BUNDLE")]
        ri = next(node for node in root.nodes if node.bl_idname == "GeometryNodeRepeatInput")
        assert ri.inputs["Iterations"].is_linked
        assert ri.inputs["leaf"].links[0].from_node.bl_idname == "NodeCombineBundle"
        assert repeat.inputs["leaf"].links[0].from_node.bl_idname == "NodeCombineBundle"
        separates = [node for node in root.nodes if node.bl_idname == "NodeSeparateBundle"]
        assert sum(node.inputs["Bundle"].links[0].from_node == repeat for node in separates) == 1
        assert sum(node.inputs["Bundle"].links[0].from_node == ri for node in separates) == 1
        assert _evaluate(root) == pytest.approx((1,1+max(0,2*count-1),4+count))
    finally:
        bpy.data.node_groups.remove(root, do_unlink=True)


@pytest.mark.parametrize("statement", [
    "value = Shape(1.0) if cond else Other(2.0)",
    "value = Shape(1.0) if cond else node(\"NodeCombineBundle\",output=\"Bundle\",typ=Bundle)",
    "if cond:\n    value=Shape(1.0)\nelse:\n    value=Other(2.0)",
    "value=Shape(1.0)\nfor i in repeat_range(count):\n    value=Other(2.0)",
    "value=Shape(1.0)\nfor i in repeat_range(count):\n    value=node(\"NodeCombineBundle\",output=\"Bundle\",typ=Bundle)",
    "value=node(\"NodeCombineBundle\",output=\"Bundle\",typ=Bundle)\nfor i in repeat_range(count):\n    value=Shape(1.0)",
    "value=[(1.0,Shape(2.0))]",
    "value=[[Shape(1.0)]]",
    "value=[]\nvalue.append(Shape(1.0))",
    "value=[]\nvalue.append((1.0,Shape(1.0)))",
])
def test_invalid_class_control_flow_preserves_root(statement):
    """Physical Bundle compatibility cannot bypass nominal state or array checks."""
    from NodeForge.workflow import compiler
    from NodeForge.core.errors import CompileError
    root = bpy.data.node_groups.new("NFClassInvalidControlFlow", "GeometryNodeTree")
    before = {group.as_pointer() for group in bpy.data.node_groups}
    try:
        existing = root.nodes.new("ShaderNodeMath")
        with pytest.raises(CompileError):
            compiler.compile_source_in_tree("""
class Shape:
    width: Float
class Other:
    width: Float
cond=input(True)
count=input(3)
""" + statement, root, module_context="test:class-invalid-flow")
        assert list(root.nodes) == [existing]
        assert {group.as_pointer() for group in bpy.data.node_groups} == before
    finally:
        bpy.data.node_groups.remove(root, do_unlink=True)


def test_repeat_interpolates_class_parameters_before_mesh_construction():
    """Generate differently sized leaves from interpolated parameters in a runtime loop."""
    from pathlib import Path
    from NodeForge.workflow import compiler
    source = (Path(__file__).parent / "expression_characterization/cases/scripts/classes_repeat_interpolation.nf").read_text()
    before = {group.as_pointer() for group in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFLeafInterpolation", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree(source, root, module_context="test:leaf-interpolation").published_tree
        plant = next(node.node_tree for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
        repeat = next(node for node in plant.nodes if node.bl_idname == "GeometryNodeRepeatOutput")
        assert [(item.name, item.socket_type) for item in repeat.repeat_items] == [("geometry", "GEOMETRY")]
        methods = [node for node in plant.nodes if node.bl_idname == "GeometryNodeGroup"]
        assert sorted(node.node_tree.get("nodeforge_module_name") for node in methods) == ["Leaf.interpolate", "Leaf.mesh"]
        assert len({node.node_tree.as_pointer() for node in methods}) == 2
        interpolation = next(node for node in methods if node.node_tree.get("nodeforge_module_name") == "Leaf.interpolate")
        mesh = next(node for node in methods if node.node_tree.get("nodeforge_module_name") == "Leaf.mesh")
        assert interpolation.outputs[0].bl_idname == "NodeSocketBundle"
        assert mesh.inputs[0].links[0].from_node == interpolation
        positions = _evaluate_positions(root)
        assert len(positions) == 24
        for index, (width, length) in enumerate(((1,2),(2,4),(3,6))):
            vertices = [pos for pos in positions if abs(pos[0]-10*index) < 4]
            assert len(vertices) == 8
            assert max(p[0] for p in vertices) - min(p[0] for p in vertices) == pytest.approx(width)
            assert max(p[1] for p in vertices) - min(p[1] for p in vertices) == pytest.approx(length)
    finally:
        _remove_method_test_groups(before)


def test_nested_repeat_carries_one_record_at_each_boundary():
    """Nested repeat field writes reach the outer state and unchanged else arm."""
    from NodeForge.workflow import compiler
    before = {group.as_pointer() for group in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFClassNestedRepeat", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree("""
class Shape:
    width: Float
    height: Float
def build(count: Int) -> Shape:
    shape=Shape(1.0,2.0)
    for i in range(count):
        for j in repeat_range(2):
            if i > 0:
                shape.width=shape.width+1.0
        shape.height=shape.height+1.0
    return shape
count=input(3)
shape=build(count)
output(point(vector(shape.width,shape.height,0)))
""", root, module_context="test:class-nested-repeat").published_tree
        inner = next(node.node_tree for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
        zones = [node for node in inner.nodes if node.bl_idname == "GeometryNodeRepeatOutput"]
        assert len(zones) == 2
        assert all([(item.name, item.socket_type) for item in node.repeat_items] == [("shape","BUNDLE")] for node in zones)
        switch = next(node for node in inner.nodes if node.bl_idname == "GeometryNodeSwitch")
        assert switch.input_type == "BUNDLE"
        assert switch.inputs["False"].links[0].from_node.bl_idname == "GeometryNodeRepeatInput"
        assert _evaluate(root) == pytest.approx((5,5,0))
    finally:
        _remove_method_test_groups(before)


def test_class_method_statements_do_not_mutate_receiver_or_create_builder_state():
    """Class methods named like built-ins retain normal value semantics."""
    from pathlib import Path
    from NodeForge.workflow import compiler

    source = (Path(__file__).parent / "expression_characterization/cases/scripts/classes_method_statement_dispatch.nf").read_text()
    before = {group.as_pointer() for group in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFClassMethodStatements", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree(source, root, module_context="test:class-method-statements").published_tree
        repeat = next(node for node in root.nodes if node.bl_idname == "GeometryNodeRepeatOutput")
        assert [(item.name, item.socket_type) for item in repeat.repeat_items] == [("total", "FLOAT")]
        assert _evaluate(root) == pytest.approx((2, 2, 0))
    finally:
        _remove_method_test_groups(before)


@pytest.mark.parametrize("mixed", [False, True])
@pytest.mark.parametrize("imported", [False, True])
def test_class_input_independent_entry(mixed, imported, tmp_path, monkeypatch):
    """Compile uncalled class-typed definitions through the ordinary Text path."""
    from NodeForge.workflow import compiler
    from NodeForge.environment import local_sources
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts

    declaration = "class Shape:\n    width: Float\n"
    if imported:
        local = tmp_path / "local"
        local.mkdir()
        (local / "record.nf").write_text(declaration)
        monkeypatch.setattr(local_sources, "_default_local_catalog_dir", lambda: local)
        monkeypatch.setattr(local_sources, "_local_sources_registry_path", lambda: tmp_path / "registry.json")
        declaration = "from local.record import Shape as S\n"
    typ = "S" if imported else "Shape"
    source = declaration + f"def identity(p: {typ}) -> {typ}:\n    return p\n"
    if mixed:
        source += "output(point(vector(1,2,3)))\n"
    before = {g.as_pointer() for g in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFClassEntry", "GeometryNodeTree")
    try:
        manual = root.nodes.new("ShaderNodeMath").name
        result = compiler.compile_source_in_tree(source, root, module_context="test:class-independent")
        root = result.published_tree
        assert result.outcome == ("ROOT_REPLACEMENT" if mixed else "GROUPS_ONLY")
        if not mixed:
            assert manual in root.nodes
        call, = [n for n in root.nodes if n.bl_idname == "GeometryNodeGroup"]
        group = call.node_tree
        contracts = read_class_socket_contracts(group, verify_saved=True)
        assert len(call.inputs) == len(call.outputs) == 1
        assert len(contracts) == 2 and len(set(contracts.values())) == 1
        if not mixed:
            native = _signature(root, "NodeCombineBundle", (("width", "FLOAT"),))
            separate = _signature(root, "NodeSeparateBundle", (("width", "FLOAT"),))
            _link(root, native.outputs["Bundle"], call.inputs[0])
            _link(root, call.outputs[0], separate.inputs["Bundle"])
            pointer = group.as_pointer()
            again = compiler.compile_source_in_tree(source, root, module_context="test:class-independent")
            assert again.outcome == "GROUPS_ONLY"
            assert call.node_tree.as_pointer() == pointer
            assert len(root.links) == 2
    finally:
        _remove_method_test_groups(before)


def test_raw_bundle_class_field_round_trip():
    """Construct, read and replace a raw Bundle field without class coercion."""
    from NodeForge.workflow import compiler

    before = {g.as_pointer() for g in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFRawBundleField", "GeometryNodeTree")
    source = '''
class Wrapper:
    data: Bundle
    width: Float
raw = node("NodeCombineBundle", output="Bundle", typ=Bundle)
raw = node("NodeStoreBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":raw,"Path":"value","Item":2.0}, output="Bundle", typ=Bundle)
wrapper = Wrapper(raw, 7.0)
old = wrapper
replacement = node("NodeStoreBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":raw,"Path":"value","Item":4.0}, output="Bundle", typ=Bundle)
wrapper.data = replacement
a = node("NodeGetBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":old.data,"Path":"value"}, output="Item", typ=Float)
b = node("NodeGetBundleItem", props={"socket_type":"FLOAT"}, inputs={"Bundle":wrapper.data,"Path":"value"}, output="Item", typ=Float)
output(point(vector(a,b,wrapper.width)))
'''
    try:
        root = compiler.compile_source_in_tree(source, root, module_context="test:raw-bundle-field").published_tree
        assert _evaluate(root) == pytest.approx((2, 4, 7))
        typed = [n for n in root.nodes if n.bl_idname == "NodeCombineBundle" and n.define_signature]
        assert any(("data", "BUNDLE") in [(i.name, i.socket_type) for i in n.bundle_items] for n in typed)
        assert any(n.bl_idname == "NodeStoreBundleItem" and n.socket_type == "BUNDLE"
                   and n.inputs["Path"].default_value == "data" for n in root.nodes)
        assert any(n.bl_idname == "NodeSeparateBundle" and n.define_signature
                   and ("data", "BUNDLE") in [(i.name, i.socket_type) for i in n.bundle_items] for n in root.nodes)
    finally:
        _remove_method_test_groups(before)


@pytest.mark.parametrize("statement", ["wrapper = Wrapper(Shape(2))", "wrapper.data = Shape(2)"])
def test_raw_bundle_field_rejects_class_coercion(statement):
    """A nominal class cannot substitute for a raw Bundle field."""
    from NodeForge.workflow import compiler
    from NodeForge.core.errors import CompileError

    before = {g.as_pointer() for g in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFRawBundleMismatch", "GeometryNodeTree")
    try:
        manual = root.nodes.new("ShaderNodeMath")
        source = '''
class Wrapper:
    data: Bundle
class Shape:
    width: Float
raw = node("NodeCombineBundle", output="Bundle", typ=Bundle)
wrapper = Wrapper(raw)
'''
        with pytest.raises(CompileError):
            compiler.compile_source_in_tree(source + statement, root, module_context="test:raw-bundle-mismatch")
        assert list(root.nodes) == [manual]
    finally:
        _remove_method_test_groups(before)


@pytest.mark.parametrize("modifiers,group_count,unique_count", [
    ("", 4, 2), (", __unique__=True", 4, 4), (", __inline__=True", 0, 0),
], ids=["shared", "unique", "inline"])
def test_imported_method_and_function_call_parity(tmp_path, monkeypatch, modifiers, group_count, unique_count):
    """Free and receiver calls share defining constants, nominal types and materialization policy."""
    from NodeForge.workflow import compiler
    from NodeForge.environment import local_sources
    from NodeForge.core.compiler_identities import parse_module_definition_function_id
    from NodeForge.semantic.source_callables import deserialize_module_parameter_signature
    from NodeForge.semantic.class_socket_contracts import read_class_socket_contracts

    local = tmp_path / "local"
    local.mkdir()
    monkeypatch.setattr(local_sources, "_default_local_catalog_dir", lambda: local)
    monkeypatch.setattr(local_sources, "_local_sources_registry_path", lambda: tmp_path / "registry.json")
    (local / "shapes.nf").write_text("""
OFFSET = 4.0
class Shape:
    width: Float
    def measure(self, other: Shape, offset: Float = OFFSET) -> Float:
        panel([offset], name="Options")
        return self.width + other.width + offset
def measure(shape: Shape, other: Shape, offset: Float = OFFSET) -> Float:
    panel([offset], name="Options")
    return shape.width + other.width + offset
""")
    before = {group.as_pointer() for group in bpy.data.node_groups}
    root = bpy.data.node_groups.new("NFClassCallParity", "GeometryNodeTree")
    try:
        root = compiler.compile_source_in_tree(f"""
from local import shapes as s
OFFSET = 99.0
shape = s.Shape(2.0)
other = s.Shape(3.0)
a = shape.measure(other{modifiers})
b = s.Shape(2.0).measure(other{modifiers})
c = s.measure(shape, other{modifiers})
d = s.measure(shape, other{modifiers})
output(point(vector(a+b, c+d, a-c)))
""", root, module_context="test:module-call-parity").published_tree
        calls = [node for node in root.nodes if node.bl_idname == "GeometryNodeGroup"]
        groups = {node.node_tree for node in calls}
        assert len(calls) == group_count
        assert len(groups) == unique_count
        assert sum(node.bl_idname == "NodeCombineBundle" for node in root.nodes) == 3
        ids = []
        for group in groups:
            fid = parse_module_definition_function_id(group["nodeforge_module_definition"])
            ids.append(fid)
            first = "self" if fid.name == "Shape.measure" else "shape"
            signature = deserialize_module_parameter_signature(fid.signature)
            assert [name for name, _ in signature] == [first, "other", "offset"]
            assert signature[0][1] == signature[1][1]
            assert signature[0][1].module == fid.module
            inputs = [item for item in group.interface.items_tree if item.item_type == "SOCKET" and item.in_out == "INPUT"]
            assert [item.name for item in inputs] == ["Self" if first == "self" else "shape", "other", "offset"]
            assert inputs[2].default_value == 4.0
            assert inputs[2].parent.name == "Options"
            assert len(read_class_socket_contracts(group, verify_saved=True)) == 2
        if groups:
            assert {fid.name for fid in ids} == {"Shape.measure", "measure"}
            assert len(set(ids)) == 2
            assert len({fid.module for fid in ids}) == 1
            assert {node.label for node in calls if node.label.startswith("Shape.")} == {"Shape.shape.measure", "Shape.measure"}
        assert _evaluate(root) == pytest.approx((18.0, 18.0, 0.0))
    finally:
        _remove_method_test_groups(before)
