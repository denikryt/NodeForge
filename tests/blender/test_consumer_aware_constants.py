"""Blender 5.2 reference behavior for constant-input and absent-input semantics.

These tests deliberately construct Blender nodes without using the NodeForge
compiler. They are the behavioral oracle for later consumer-aware delivery.
"""

import bpy
import pytest


def _fixture(name):
    """Create an evaluated Geometry Nodes modifier and a cube geometry source."""
    group = bpy.data.node_groups.new(name + "_tree", "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    output = group.nodes.new("NodeGroupOutput")
    cube = group.nodes.new("GeometryNodeMeshCube")
    cube.inputs["Size"].default_value = (2, 3, 4)
    mesh = bpy.data.meshes.new(name + "_mesh")
    obj = bpy.data.objects.new(name + "_object", mesh)
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("GeometryNodes", "NODES")
    modifier.node_group = group
    return group, cube, output, obj, mesh


def _positions(obj):
    """Read evaluated mesh vertices without retaining a depsgraph mesh."""
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        return tuple(sorted(tuple(round(float(c), 5) for c in v.co) for v in mesh.vertices))
    finally:
        evaluated.to_mesh_clear()


def _cleanup(group, obj, mesh, *other_groups):
    """Release transient test datablocks and the modifier's object."""
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh, do_unlink=True)
    for item in (group, *other_groups):
        bpy.data.node_groups.remove(item, do_unlink=True)


@pytest.mark.parametrize(
    "node_type,input_name,source_name,output_name,source_output",
    [
        ("GeometryNodeSetPosition", "Position", "Geometry", "Geometry", "Mesh"),
        ("GeometryNodeMeshToPoints", "Position", "Mesh", "Points", "Mesh"),
    ],
)
def test_hidden_position_absence_differs_from_connected_zero(
    node_type, input_name, source_name, output_name, source_output
):
    """Unlinked position fields differ from an explicit connected zero Vector."""
    name = "NFRef_" + node_type
    group, cube, output, obj, mesh = _fixture(name)
    try:
        consumer = group.nodes.new(node_type)
        group.links.new(cube.outputs[source_output], consumer.inputs[source_name])
        if node_type == "GeometryNodeMeshToPoints":
            convert = group.nodes.new("GeometryNodePointsToVertices")
            group.links.new(consumer.outputs[output_name], convert.inputs["Points"])
            group.links.new(convert.outputs["Mesh"], output.inputs["Geometry"])
        else:
            group.links.new(consumer.outputs[output_name], output.inputs["Geometry"])
        socket = consumer.inputs[input_name]
        assert socket.hide_value and tuple(socket.default_value) == (0.0, 0.0, 0.0)
        omitted = _positions(obj)
        assert len(set(omitted)) == 8
        socket.default_value = (0, 0, 0)
        assert _positions(obj) == omitted
        zero = group.nodes.new("ShaderNodeCombineXYZ")
        group.links.new(zero.outputs["Vector"], socket)
        connected = _positions(obj)
        assert len(connected) == 8 and set(connected) == {(0.0, 0.0, 0.0)}
        assert connected != omitted
    finally:
        _cleanup(group, obj, mesh)


def test_noise_unconnected_vector_is_implicit_position_not_zero():
    """Noise with no Vector link varies spatially; linked zero is uniform."""
    group, cube, output, obj, mesh = _fixture("NFRef_noise")
    try:
        noise = group.nodes.new("ShaderNodeTexNoise")
        store = group.nodes.new("GeometryNodeStoreNamedAttribute")
        store.data_type = "FLOAT"
        store.domain = "POINT"
        store.inputs["Name"].default_value = "nf_ref_noise"
        group.links.new(cube.outputs["Mesh"], store.inputs["Geometry"])
        group.links.new(noise.outputs["Fac"], store.inputs["Value"])
        group.links.new(store.outputs["Geometry"], output.inputs["Geometry"])

        def values():
            bpy.context.view_layer.update()
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            evaluated_mesh = evaluated.to_mesh()
            try:
                data = evaluated_mesh.attributes["nf_ref_noise"].data
                return tuple(round(float(v.value), 5) for v in data)
            finally:
                evaluated.to_mesh_clear()

        socket = noise.inputs["Vector"]
        assert socket.hide_value
        omitted = values()
        assert len(set(omitted)) > 1
        socket.default_value = (0, 0, 0)
        assert values() == omitted
        zero = group.nodes.new("ShaderNodeCombineXYZ")
        group.links.new(zero.outputs["Vector"], socket)
        assert len(set(values())) == 1
    finally:
        _cleanup(group, obj, mesh)


def test_hidden_selection_bool_can_be_semantically_ordinary():
    """hide_value alone does not prove alternative unconnected semantics."""
    group, cube, output, obj, mesh = _fixture("NFRef_bool_selection")
    try:
        moved = group.nodes.new("GeometryNodeSetPosition")
        group.links.new(cube.outputs["Mesh"], moved.inputs["Geometry"])
        zero = group.nodes.new("ShaderNodeCombineXYZ")
        group.links.new(zero.outputs["Vector"], moved.inputs["Position"])
        group.links.new(moved.outputs["Geometry"], output.inputs["Geometry"])
        selection = moved.inputs["Selection"]
        assert selection.hide_value
        for flag in (False, True):
            selection.default_value = flag
            omitted = _positions(obj)
            constant = group.nodes.new("FunctionNodeInputBool")
            constant.boolean = flag
            group.links.new(constant.outputs[0], selection)
            assert _positions(obj) == omitted
            group.nodes.remove(constant)
        assert len(set(omitted)) == 1
    finally:
        _cleanup(group, obj, mesh)


def test_group_interface_contextual_input_overrides_only_when_linked():
    """A group interface POSITION fallback differs from a connected zero."""
    group, cube, output, obj, mesh = _fixture("NFRef_group_input")
    inner = bpy.data.node_groups.new("NFRef_group_context", "GeometryNodeTree")
    try:
        inner.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        argument = inner.interface.new_socket(name="Location", in_out="INPUT", socket_type="NodeSocketVector")
        argument.default_input = "POSITION"
        input_node = inner.nodes.new("NodeGroupInput")
        inside_cube = inner.nodes.new("GeometryNodeMeshCube")
        inside_cube.inputs["Size"].default_value = (2, 3, 4)
        move = inner.nodes.new("GeometryNodeSetPosition")
        inside_out = inner.nodes.new("NodeGroupOutput")
        inner.links.new(inside_cube.outputs["Mesh"], move.inputs["Geometry"])
        inner.links.new(input_node.outputs["Location"], move.inputs["Position"])
        inner.links.new(move.outputs["Geometry"], inside_out.inputs["Geometry"])
        caller = group.nodes.new("GeometryNodeGroup")
        caller.node_tree = inner
        group.links.new(caller.outputs["Geometry"], output.inputs["Geometry"])
        socket = caller.inputs["Location"]
        assert socket.hide_value
        omitted = _positions(obj)
        assert len(set(omitted)) == 8
        socket.default_value = (0, 0, 0)
        assert _positions(obj) == omitted
        zero = group.nodes.new("ShaderNodeCombineXYZ")
        group.links.new(zero.outputs["Vector"], socket)
        assert set(_positions(obj)) == {(0.0, 0.0, 0.0)}
        group.links.remove(next(link for link in group.links if link.to_socket == socket))
        assert _positions(obj) == omitted
        argument.default_input = "VALUE"
        assert argument.default_input == "VALUE"
    finally:
        _cleanup(group, obj, mesh, inner)


def test_visible_typed_defaults_and_dynamic_socket_shapes():
    """Blender exposes ordinary defaults only on the active configured sockets."""
    group = bpy.data.node_groups.new("NFRef_defaults", "GeometryNodeTree")
    try:
        supported = (
            ("GeometryNodeMeshCube", "Vertices X", 3),
            ("GeometryNodeMeshCube", "Size", (2.0, 1.0, 3.0)),
            ("FunctionNodeInputBool", None, None),
            ("GeometryNodeStoreNamedAttribute", "Name", "hello"),
        )
        for bl_idname, input_name, value in supported:
            node = group.nodes.new(bl_idname)
            if input_name is None:
                assert node.bl_idname == bl_idname
                continue
            socket = node.inputs[input_name]
            assert hasattr(socket, "default_value") and not socket.hide_value
            socket.default_value = value
            if isinstance(value, tuple):
                assert tuple(socket.default_value) == value
            else:
                assert socket.default_value == value
        switch = group.nodes.new("GeometryNodeSwitch")
        switch.input_type = "VECTOR"
        assert switch.inputs["True"].bl_idname == "NodeSocketVector"
        switch.input_type = "RGBA"
        assert switch.inputs["True"].bl_idname == "NodeSocketColor"
        combine = group.nodes.new("NodeCombineBundle")
        combine.bundle_items.new("FLOAT", "count")
        combine.bundle_items.new("BOOLEAN", "enabled")
        assert [item.name for item in combine.bundle_items] == ["count", "enabled"]
        assert combine.inputs["count"].bl_idname == "NodeSocketFloat"
        assert combine.inputs["enabled"].bl_idname == "NodeSocketBool"
        assert combine.inputs["count"].default_value == 0.0
        assert not combine.inputs["count"].hide_value
        set_position = group.nodes.new("GeometryNodeSetPosition")
        assert set_position.inputs["Geometry"].bl_idname == "NodeSocketGeometry"
        assert not hasattr(set_position.inputs["Geometry"], "default_value")
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_consumer_delivery_uses_direct_default_and_caches_hidden_producer():
    """One deferred Vector serves a visible default and a hidden linked input."""
    from NodeForge.blender.input_delivery import deliver_input, require_output
    from NodeForge.blender.values import DeferredConstant
    from NodeForge.core.nf_types import NFType

    group = bpy.data.node_groups.new("NFDeferred_inputs", "GeometryNodeTree")
    other = bpy.data.node_groups.new("NFDeferred_other", "GeometryNodeTree")
    try:
        cube = group.nodes.new("GeometryNodeMeshCube")
        set_pos = group.nodes.new("GeometryNodeSetPosition")
        constant = DeferredConstant(NFType.VECTOR, (0, 1, 2))
        direct = deliver_input(group, cube.inputs["Size"], constant)
        assert direct.mode == "literal_default" and tuple(cube.inputs["Size"].default_value) == (0, 1, 2)
        assert constant._materialized is None
        linked = deliver_input(group, set_pos.inputs["Position"], constant)
        assert linked.mode == "single_link" and set_pos.inputs["Position"].is_linked
        physical = require_output(group, constant)
        assert physical.socket.as_pointer() == group.links[-1].from_socket.as_pointer()
        assert sum(n.bl_idname == "ShaderNodeCombineXYZ" for n in group.nodes) == 1
        assert require_output(group, constant) is physical
        another_cube = other.nodes.new("GeometryNodeMeshCube")
        with pytest.raises(Exception, match="cross physical node-tree"):
            deliver_input(other, another_cube.inputs["Size"], constant)
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)
        bpy.data.node_groups.remove(other, do_unlink=True)


def test_consumer_delivery_strict_types_and_existing_runtime_links():
    """Typed input checks reject Bool→Int but retain an existing runtime link."""
    from NodeForge.blender.input_delivery import deliver_input
    from NodeForge.blender.values import DeferredConstant, Value
    from NodeForge.core.nf_types import NFType
    from NodeForge.core.errors import CompileError

    group = bpy.data.node_groups.new("NFDeferred_types", "GeometryNodeTree")
    try:
        cube = group.nodes.new("GeometryNodeMeshCube")
        assert deliver_input(group, cube.inputs["Vertices X"], DeferredConstant(NFType.INT, 3)).mode == "literal_default"
        with pytest.raises(CompileError, match="expects INT, got BOOL"):
            deliver_input(group, cube.inputs["Vertices X"], DeferredConstant(NFType.BOOL, True))
        float_consumer = group.nodes.new("ShaderNodeMath")
        assert deliver_input(group, float_consumer.inputs[0], DeferredConstant(NFType.INT, 2)).mode == "literal_default"
        bool_value = group.nodes.new("FunctionNodeInputBool")
        switch = group.nodes.new("GeometryNodeSwitch")
        switch.input_type = "FLOAT"
        assert deliver_input(group, switch.inputs["Switch"], Value(bool_value.outputs[0], NFType.BOOL)).mode == "single_link"
        assert switch.inputs["Switch"].is_linked
        with pytest.raises(CompileError, match="input expects INT"):
            deliver_input(group, cube.inputs["Vertices X"], Value(bool_value.outputs[0], NFType.BOOL))
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_consumer_delivery_respects_contextual_group_and_typed_color_rotation():
    """Caller POSITION defaults require a link; ordinary Color/Rotation inputs can store data."""
    from NodeForge.blender.input_delivery import deliver_input
    from NodeForge.blender.values import DeferredConstant
    from NodeForge.core.nf_types import NFType

    outer = bpy.data.node_groups.new("NFDeferred_outer", "GeometryNodeTree")
    inner = bpy.data.node_groups.new("NFDeferred_inner", "GeometryNodeTree")
    try:
        socket = inner.interface.new_socket(name="Location", in_out="INPUT", socket_type="NodeSocketVector")
        socket.default_input = "POSITION"
        group = outer.nodes.new("GeometryNodeGroup")
        group.node_tree = inner
        result = deliver_input(outer, group.inputs["Location"], DeferredConstant(NFType.VECTOR, (0, 0, 0)))
        assert result.mode == "single_link"
        assert group.inputs["Location"].is_linked
        transform = outer.nodes.new("GeometryNodeTransform")
        rotation = DeferredConstant(NFType.ROTATION, (0, -0.5, 1.5))
        assert deliver_input(outer, transform.inputs["Rotation"], rotation).mode == "literal_default"
        assert tuple(transform.inputs["Rotation"].default_value) == rotation.value
        color_input = outer.nodes.new("ShaderNodeMix")
        color_input.data_type = "RGBA"
        color = DeferredConstant(NFType.COLOR, (0.25, 0.5, 1.0, 0.75))
        assert deliver_input(outer, color_input.inputs["A"], color).mode == "literal_default"
        assert tuple(color_input.inputs["A"].default_value) == color.value
    finally:
        bpy.data.node_groups.remove(outer, do_unlink=True)
        bpy.data.node_groups.remove(inner, do_unlink=True)


def test_raw_consumer_link_semantics_and_named_vector_identity():
    """Raw named Vector links one producer; contextual explicit zero is linked."""
    from NodeForge.workflow import compiler
    from NodeForge.blender import raw_nodes

    source = '''
def shape():
    size = vector(2.0, 1.0, 1.5)
    mesh = node("GeometryNodeMeshCube", inputs={"Size": size}, output="Mesh", typ=Geometry)
    return mesh
'''
    group = compiler.create_expression_group(source, "NFDeferred_raw_named")
    try:
        cubes = [n for n in group.nodes if n.bl_idname == "GeometryNodeMeshCube"]
        combine = [n for n in group.nodes if n.bl_idname == "ShaderNodeCombineXYZ"]
        assert len(cubes) == 1 and len(combine) == 1
        assert cubes[0].inputs["Size"].is_linked
        assert len([l for l in group.links if l.from_node == combine[0]]) == 1
        spec = raw_nodes.raw_node_spec(cubes[0])
        assert spec["inputs"][0]["mode"] == raw_nodes.INPUT_SINGLE_LINK

        explicit = compiler.create_expression_group('''
def shape():
    return node("GeometryNodeSetPosition", inputs={"Geometry": cube(1.0), "Position": (0.0, 0.0, 0.0)}, output="Geometry", typ=Geometry)
''', "NFDeferred_raw_pos")
        try:
            position_node = next(n for n in explicit.nodes if n.bl_idname == "GeometryNodeSetPosition")
            assert position_node.inputs["Position"].is_linked
            assert raw_nodes.raw_node_spec(position_node)["inputs"][1]["mode"] == raw_nodes.INPUT_SINGLE_LINK
        finally:
            bpy.data.node_groups.remove(explicit, do_unlink=True)
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_raw_value_defaults_do_not_add_producers_and_unsupported_types_fail():
    """Regular inputs stay as defaults; wrong typed runtime/virtual sockets reject."""
    from NodeForge.workflow import compiler
    from NodeForge.core.errors import CompileError

    group = compiler.create_expression_group('''
def shape():
    return node("GeometryNodeMeshCube", inputs={"Size": (2.0, 1.0, 1.5), "Vertices X": 3}, output="Mesh", typ=Geometry)
''', "NFDeferred_raw_defaults")
    try:
        assert len([n for n in group.nodes if n.bl_idname == "GeometryNodeMeshCube"]) == 1
        assert all(n.bl_idname != "ShaderNodeCombineXYZ" for n in group.nodes)
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)
    with pytest.raises(CompileError):
        compiler.create_expression_group('''
def shape():
    return node("GeometryNodeMeshCube", inputs={"Vertices X": True}, output="Mesh", typ=Geometry)
''', "NFDeferred_raw_bad_bool")


def test_expression_consumer_defaults_keep_runtime_producer_links():
    """Math and Combine XYZ inline constants occupy sockets, not extra nodes."""
    from NodeForge.blender.nodes import _math
    from NodeForge.blender.input_delivery import _combine_xyz_mixed
    from NodeForge.blender.values import DeferredConstant, Value
    from NodeForge.core.nf_types import NFType

    group = bpy.data.node_groups.new("NFDeferred_expression", "GeometryNodeTree")
    try:
        source = group.nodes.new("ShaderNodeValue")
        operand = Value(source.outputs[0], NFType.FLOAT)
        result = _math(group, "ADD", (operand, DeferredConstant(NFType.FLOAT, 5.0)))
        math_node = result.socket.node
        assert math_node.inputs[0].is_linked
        assert not math_node.inputs[1].is_linked
        assert math_node.inputs[1].default_value == 5.0
        vector = _combine_xyz_mixed(group, [operand, DeferredConstant(NFType.INT, 2), 3.0])
        combine = vector.socket.node
        assert combine.inputs[0].is_linked
        assert not combine.inputs[1].is_linked and combine.inputs[1].default_value == 2.0
        assert not combine.inputs[2].is_linked and combine.inputs[2].default_value == 3.0
        assert len([n for n in group.nodes if n.bl_idname == "ShaderNodeValue"]) == 1
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


@pytest.mark.parametrize("flag", [True, False])
def test_deferred_bool_compare_uses_consumer_int_default_not_global_cast(flag):
    """Boolean Compare has Int inputs but source Bool links retain their identity."""
    from NodeForge.blender.nodes import _compare
    from NodeForge.blender.values import DeferredConstant, Value
    from NodeForge.core.nf_types import NFType

    group = bpy.data.node_groups.new("NFDeferred_bool_compare", "GeometryNodeTree")
    try:
        physical = group.nodes.new("FunctionNodeInputBool")
        physical.boolean = flag
        result = _compare(
            group, "EQUAL", DeferredConstant(NFType.BOOL, flag),
            Value(physical.outputs[0], NFType.BOOL),
        )
        compare = result.socket.node
        assert compare.data_type == "INT"
        assert not compare.inputs[0].is_linked and compare.inputs[0].default_value == int(flag)
        assert compare.inputs[1].is_linked
        assert next(l for l in group.links if l.to_socket == compare.inputs[1]).from_node == physical
        assert not any(n.bl_idname == "FunctionNodeInputInt" for n in group.nodes)
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_geometry_consumer_direct_vector_and_implicit_position_link():
    """Cube Size is stored directly while Set Position uses a linked explicit zero."""
    from NodeForge.blender.geometry import _cube_geometry, _set_position_geometry
    from NodeForge.blender.values import DeferredConstant
    from NodeForge.core.nf_types import NFType

    group = bpy.data.node_groups.new("NFDeferred_geometry", "GeometryNodeTree")
    try:
        size = DeferredConstant(NFType.VECTOR, (2, 3, 4))
        cube = _cube_geometry(group, size)
        assert not cube.socket.node.inputs["Size"].is_linked
        assert tuple(cube.socket.node.inputs["Size"].default_value) == size.value
        moved = _set_position_geometry(
            group, cube, DeferredConstant(NFType.VECTOR, (0, 0, 0)), selection=None,
        )
        node = moved.socket.node
        assert node.inputs["Position"].is_linked
        assert sum(n.bl_idname == "ShaderNodeCombineXYZ" for n in group.nodes) == 1
    finally:
        bpy.data.node_groups.remove(group, do_unlink=True)


def test_native_output_boundary_keeps_owner_and_output_direction_strict():
    """An existing native type conversion never permits a foreign or input socket."""
    from NodeForge.blender.input_delivery import require_output
    from NodeForge.blender.values import Value
    from NodeForge.core.nf_types import NFType
    from NodeForge.core.errors import CompileError

    group = bpy.data.node_groups.new('NFC_AllowNativeOwner', 'GeometryNodeTree')
    foreign = bpy.data.node_groups.new('NFC_ForeignNativeOwner', 'GeometryNodeTree')
    try:
        own = group.nodes.new('ShaderNodeValue')
        another = foreign.nodes.new('ShaderNodeValue')
        own_value = Value(own.outputs[0], NFType.FLOAT)
        assert require_output(group, own_value, context='test', allow_native_conversion=True) is own_value
        with pytest.raises(CompileError, match='invalid physical output socket'):
            require_output(group, Value(another.outputs[0], NFType.FLOAT),
                           context='test', allow_native_conversion=True)
        math = group.nodes.new('ShaderNodeMath')
        with pytest.raises(CompileError, match='invalid physical output socket'):
            require_output(group, Value(math.inputs[0], NFType.FLOAT),
                           context='test', allow_native_conversion=True)
        native_rotation = group.nodes.new('FunctionNodeInputRotation')
        # Existing Object Info style physical Rotation -> semantic Vector output.
        converted = Value(native_rotation.outputs[0], NFType.VECTOR)
        assert require_output(group, converted, context='test', allow_native_conversion=True) is converted
        string_node = group.nodes.new('FunctionNodeInputString')
        with pytest.raises(CompileError, match='invalid physical output socket'):
            require_output(group, Value(string_node.outputs[0], NFType.FLOAT),
                           context='test', allow_native_conversion=True)
    finally:
        bpy.data.node_groups.remove(group)
        bpy.data.node_groups.remove(foreign)
