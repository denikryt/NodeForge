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
            return tuple(out.vertices[0].co)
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
    from NodeForge import compiler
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
    from NodeForge import compiler
    from NodeForge.errors import CompileError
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
    from NodeForge import compiler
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
    from NodeForge import compiler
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
    from NodeForge import compiler
    from NodeForge.errors import CompileError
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
    from NodeForge import compiler
    from NodeForge.class_socket_contracts import read_class_socket_contracts
    from NodeForge.function_instances import interface_contract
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


def test_class_group_metadata_corruption_is_controlled():
    from NodeForge import compiler
    from NodeForge.class_socket_contracts import CLASS_SOCKET_CONTRACT_PROP
    from NodeForge.errors import CompileError
    source = "class Shape:\n    width: Float\ndef identity(shape: Shape) -> Shape:\n    return shape"
    group = compiler.create_expression_group(source, "NFClassCorrupt")
    try:
        del group[CLASS_SOCKET_CONTRACT_PROP]
        with pytest.raises(CompileError, match="class socket metadata"):
            compiler.update_expression_group(group, source)
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_prepared_class_interface_materializes_without_source_session():
    from NodeForge import compiler
    from NodeForge.compiler_identities import ModuleId, GroupCompilationIdentity, module_definition_function_id
    from NodeForge.semantic.source_callables import serialize_local_signature
    from NodeForge.semantic.function_signatures import compile_function_signature
    from NodeForge.semantic.source_modules import parse_source_module
    from NodeForge.semantic.function_bodies import compile_function_definition
    from NodeForge.blender.group_backend import BlenderGroupBuildRequest
    from NodeForge.class_socket_contracts import read_class_socket_contracts
    from NodeForge.function_instances import inline_semantic_fingerprint
    backend = compiler._new_group_backend()
    source = "class Shape:\n    width: Float\nclass Leaf:\n    shape: Shape\ndef identity(value: Leaf) -> Leaf:\n    return value"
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
    groups = []
    try:
        for prepared in (first, second):
            group = backend.create_or_update(BlenderGroupBuildRequest(prepared_compilation=prepared.group,
                                     name="NFDetachedClass", source_callable_session=None))
            groups.append(group)
            assert set(read_class_socket_contracts(group).values()) == set(prepared.group.interface.class_schemas)
    finally:
        for group in groups:
            bpy.data.node_groups.remove(group, do_unlink=True)
