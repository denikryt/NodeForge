"""Builtin, raw and source-call physical IR contracts."""

from helpers import *
from NodeForge.blender import group_assembly as blender_group_assembly
from NodeForge.core.errors import CompileError
from semantic_ir_fixture import (
    _nodes,
    _body_programs,
)


def test_semantic_call_ir_materializes_core_calls_with_existing_layout(monkeypatch):
    """Stateless core calls enter body IR and retain the existing depth-derived placement."""
    calls = []
    original = blender_group_assembly.lower_body

    def wrapped(context, body, initial_runtime_bindings, base_depth=1, *, physical_outputs=True):
        for program in _body_programs(body):
            calls.extend(
                operation for operation in program.operations if type(operation).__name__ == "IRCall"
            )
        return original(
            context, body, initial_runtime_bindings, base_depth, physical_outputs=physical_outputs
        )

    monkeypatch.setattr(blender_group_assembly, "lower_body", wrapped)
    group = compile_group(
        '''
def nf_fixture(v: Vector['V'] = (1, 2, 3), scale: Float['Scale'] = 2.0):
    length_value = length(v)
    geo = cube(scale * 2.0)
    geometry = geo
    return (length_value, geometry,)
''',
        "NFTest_semantic_call_ir_core",
    )
    check(calls, "core calls did not emit IRCall operations")
    check({call.target.name for call in calls} >= {"length", "cube"}, "expected length/cube Call IR targets")
    length_nodes = _nodes(group, "ShaderNodeVectorMath", "LENGTH")
    cube_nodes = _nodes(group, "GeometryNodeMeshCube")
    multiply_nodes = _nodes(group, "ShaderNodeMath", "MULTIPLY")
    check(len(length_nodes) == 1, "length() did not preserve one Vector Math node")
    check(len(cube_nodes) == 1, "cube() did not preserve one Mesh Cube node")
    check(len(multiply_nodes) == 1, "cube runtime size expression did not preserve multiply topology")
    check(tuple(length_nodes[0].location) == (240.0, -90.0), f"length() location changed: {tuple(length_nodes[0].location)}")
    check(tuple(cube_nodes[0].location) == (240.0, -90.0), f"cube() location changed: {tuple(cube_nodes[0].location)}")
    check(tuple(multiply_nodes[0].location) == (480.0, -180.0), f"cube() operand depth changed: {tuple(multiply_nodes[0].location)}")
    bpy.data.node_groups.remove(group)


def test_semantic_call_ir_raw_named_outputs_preserve_one_entry_structure_and_selection():
    """outputs= remains structurally named for one output and supports both selectors on the IR path."""
    group = compile_group(
        '''
def nf_fixture():
    a = node("ShaderNodeSeparateXYZ", inputs={"Vector": (1, 2, 3)}, outputs={"X": Float}).X
    b = node("ShaderNodeSeparateXYZ", inputs={"Vector": (4, 5, 6)}, outputs={"X": Float})["X"]
    a = a
    b = b
    return (a, b,)
''',
        "NFTest_semantic_call_ir_raw_named_one",
    )
    raw = _nodes(group, "ShaderNodeSeparateXYZ")
    check(len(raw) == 2, f"expected two raw Separate XYZ nodes, got {len(raw)}")
    for node in raw:
        from NodeForge.blender import raw_nodes
        check(raw_nodes.is_raw_node(node), "one-entry outputs= lost raw-node metadata")
    bpy.data.node_groups.remove(group)

    expect_compile_error(
        '''
def nf_fixture():
    r = node("ShaderNodeSeparateXYZ", inputs={"Vector": (1, 2, 3)}, outputs={"X": Float})
    x = r
    return (x,)
''',
        "NFTest_semantic_call_ir_raw_named_unselected",
    )


def test_semantic_call_ir_raw_runtime_operand_is_created_before_raw_node_by_authorized_exception():
    """Raw-node insertion order may follow dependency-ordered IR while graph semantics stay unchanged."""
    group = compile_group(
        '''
def nf_fixture():
    mask = node(
        "FunctionNodeCompare",
        props={"data_type": "FLOAT", "operation": "GREATER_THAN"},
        inputs={"A": position().z, "B": 0.5},
        output="Result",
        typ=Bool,
    )
    mask = mask
    return (mask,)
''',
        "NFTest_semantic_call_ir_raw_order",
    )
    nodes = list(group.nodes)
    pos_index = next(i for i, node in enumerate(nodes) if node.bl_idname == "GeometryNodeInputPosition")
    sep_index = next(i for i, node in enumerate(nodes) if node.bl_idname == "ShaderNodeSeparateXYZ")
    raw_index = next(i for i, node in enumerate(nodes) if node.bl_idname == "FunctionNodeCompare")
    check(pos_index < raw_index and sep_index < raw_index, "authorized dependency-first raw-node order was not realized")
    raw = nodes[raw_index]
    check(raw.operation == "GREATER_THAN", "raw-node property changed under insertion-order exception")
    bpy.data.node_groups.remove(group)


def test_semantic_call_ir_raw_mixed_invalid_prefers_frontend_operand_error():
    """Semantic Call IR permits operand diagnostics before independent Blender raw-node errors."""
    try:
        compile_group(
            '''
def nf_fixture():
    x = node("NoSuchNode", inputs={"A": no_such_function()}, output="Result", typ=Bool)
    x = x
    return (x,)
''',
            "NFTest_semantic_call_ir_raw_mixed_invalid",
        )
    except CompileError as exc:
        check(str(exc) == "Unsupported function: no_such_function", f"unexpected mixed-invalid precedence: {exc}")
    else:
        raise AssertionError("mixed-invalid raw node unexpectedly compiled")


def test_semantic_call_ir_grid_context_preserves_shared_mesh_and_fresh_input_sockets():
    """Semantic grid context keeps one Mesh Grid while explicit input labels remain independent."""
    group = compile_group(
        '''
def nf_fixture(a: Float['Scale'] = 2.0, b: Float['Scale'] = 2.0):
    geo = grid(4, 3)
    uv = grid_uv()
    geometry = geo
    uv = uv
    sum = a + b
    return (geometry, uv, sum,)
''',
        "NFTest_semantic_call_ir_grid_context",
    )
    check(len(_nodes(group, "GeometryNodeMeshGrid")) == 1, "grid/grid_uv Semantic IR lost shared grid state")
    scale_items = [item for item in group.interface.items_tree if getattr(item, "item_type", "") == "SOCKET" and item.name == "Scale"]
    check(len(scale_items) == 2, f"repeated input(Float) did not create two Scale sockets: {len(scale_items)}")
    bpy.data.node_groups.remove(group)


def test_semantic_call_ir_tuple_result_indexing_reaches_blender_without_legacy_result_coercion():
    """capture_attribute tuple selection maps one declared IR result back to its exact backend Value."""
    group = compile_group(
        '''
def nf_fixture():
    geo = cube(1.0)
    value = position().x
    captured = capture_attribute(geo, value)[1]
    captured = captured
    return (captured,)
''',
        "NFTest_semantic_call_ir_capture_tuple",
    )
    check(len(_nodes(group, "GeometryNodeCaptureAttribute")) == 1, "capture_attribute Call IR node missing")
    bpy.data.node_groups.remove(group)


def test_evaluation_modes_instance_on_points_static_and_runtime_mixed_options_preserve_backend_shape():
    static_group = compile_group(
        '''
def nf_fixture():
    geo = instance_on_points(
        cube(0.5),
        points(2),
        scale=0.5,
        rotation=vector(0.0, 0.0, 0.25),
        realize=False,
    )
    geometry = geo
    return (geometry,)
''',
        "NFTest_evaluation_modes_instance_static",
    )
    static_nodes = _nodes(static_group, "GeometryNodeInstanceOnPoints")
    check(len(static_nodes) == 1, "expected one static Instance on Points node")
    static_node = static_nodes[0]
    check(not static_node.inputs["Scale"].is_linked, "static scale unexpectedly became runtime")
    check(
        tuple(round(float(v), 6) for v in static_node.inputs["Scale"].default_value) == (0.5, 0.5, 0.5),
        "static scale default changed",
    )
    check(not static_node.inputs["Rotation"].is_linked, "static rotation unexpectedly became runtime")
    bpy.data.node_groups.remove(static_group)

    runtime_group = compile_group(
        '''
def nf_fixture(scale: Float['Scale'] = 0.5, rotation: Vector['Rotation'] = (0.0, 0.0, 0.25)):
    geo = instance_on_points(cube(0.5), points(2), scale=scale, rotation=rotation, realize=False)
    geometry = geo
    return (geometry,)
''',
        "NFTest_evaluation_modes_instance_runtime",
    )
    runtime_nodes = _nodes(runtime_group, "GeometryNodeInstanceOnPoints")
    check(len(runtime_nodes) == 1, "expected one runtime Instance on Points node")
    runtime_node = runtime_nodes[0]
    check(runtime_node.inputs["Scale"].is_linked, "runtime scale was not linked")
    check(runtime_node.inputs["Rotation"].is_linked, "runtime rotation was not linked")
    bpy.data.node_groups.remove(runtime_group)


def test_evaluation_modes_transform_static_and_runtime_mixed_options_preserve_backend_shape():
    static_group = compile_group(
        '''
def nf_fixture():
    geo = transform(
        cube(1.0),
        translation=vector(1.0, 2.0, 3.0),
        scale=2.0,
        rotation=vector(0.0, 0.0, 0.25),
    )
    geometry = geo
    return (geometry,)
''',
        "NFTest_evaluation_modes_transform_static",
    )
    static_nodes = _nodes(static_group, "GeometryNodeTransform")
    check(len(static_nodes) == 1, "expected one static Transform Geometry node")
    static_node = static_nodes[0]
    check(not static_node.inputs["Translation"].is_linked, "static translation unexpectedly became runtime")
    check(not static_node.inputs["Scale"].is_linked, "static transform scale unexpectedly became runtime")
    check(not static_node.inputs["Rotation"].is_linked, "static transform rotation unexpectedly became runtime")
    bpy.data.node_groups.remove(static_group)

    runtime_group = compile_group(
        '''
def nf_fixture(translation: Vector['Translation'] = (1.0, 2.0, 3.0), scale: Float['Scale'] = 2.0, rotation: Vector['Rotation'] = (0.0, 0.0, 0.25)):
    geo = transform(cube(1.0), translation=translation, scale=scale, rotation=rotation)
    geometry = geo
    return (geometry,)
''',
        "NFTest_evaluation_modes_transform_runtime",
    )
    runtime_nodes = _nodes(runtime_group, "GeometryNodeTransform")
    check(len(runtime_nodes) == 1, "expected one runtime Transform Geometry node")
    runtime_node = runtime_nodes[0]
    check(runtime_node.inputs["Translation"].is_linked, "runtime translation was not linked")
    check(runtime_node.inputs["Scale"].is_linked, "runtime transform scale was not linked")
    check(runtime_node.inputs["Rotation"].is_linked, "runtime transform rotation was not linked")
    bpy.data.node_groups.remove(runtime_group)


def test_transform_omitted_overrides_remain_explicit_semantic_omissions():
    """Omitted transform options reach Blender as untouched native identity sockets."""
    group = compile_group(
        '''
def nf_fixture():
    geo = transform(cube(1.0))
    geometry = geo
    return (geometry,)
''',
        "NFTest_transform_omitted_overrides",
    )
    nodes = _nodes(group, "GeometryNodeTransform")
    check(len(nodes) == 1, "expected one Transform Geometry node")
    node = nodes[0]
    for name in ("Translation", "Rotation", "Scale"):
        check(not node.inputs[name].is_linked, f"omitted {name} unexpectedly linked")
    bpy.data.node_groups.remove(group)


def test_evaluation_modes_invalid_static_mixed_options_fail_without_publishing_group():
    cases = [
        (
            '''
def nf_fixture():
    geo = instance_on_points(cube(0.5), points(2), scale="bad", realize=False)
    geometry = geo
    return (geometry,)
''',
            "NFTest_evaluation_modes_invalid_instance_scale",
            "instance_on_points scale= expects Float/Int or Vector",
        ),
        (
            '''
def nf_fixture():
    geo = transform(cube(1.0), rotation="bad")
    geometry = geo
    return (geometry,)
''',
            "NFTest_evaluation_modes_invalid_transform_rotation",
            "rotation= must be Vector in radians",
        ),
    ]
    for source, name, message in cases:
        old = bpy.data.node_groups.get(name)
        if old is not None:
            bpy.data.node_groups.remove(old)
        try:
            compile_group(source, name)
        except CompileError as exc:
            check(str(exc) == message, f"unexpected declarative evaluation-mode semantic diagnostic: {exc}")
        else:
            raise AssertionError(f"{name} unexpectedly compiled")
        check(bpy.data.node_groups.get(name) is None, f"failed declarative evaluation-mode compile published {name}")


def test_set_position_omitted_selection_is_explicit_select_all():
    group = compile_group('''
def nf_fixture():
    geo = grid(2, 2)
    geo = set_position(geo, position() + vector(0.0, 0.0, 1.0))
    geometry = geo
    return (geometry,)
''', "NFTest_set_position_selection_default")
    nodes = [node for node in group.nodes if node.bl_idname == "GeometryNodeSetPosition"]
    check(len(nodes) == 1, f"expected one Set Position node, got {len(nodes)}")
    selection = nodes[0].inputs.get("Selection")
    check(selection is not None, "Set Position Selection input missing")
    check(not selection.is_linked, "omitted Set Position selection unexpectedly linked")
    check(bool(selection.default_value) is True, "omitted Set Position selection is not explicitly True")
