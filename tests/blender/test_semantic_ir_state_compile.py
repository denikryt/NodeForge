"""Structural arrays, contextual geometry, compile-time handoff and control-flow state."""

from helpers import *
from NodeForge.semantic.body import lowerer as semantic_body
from NodeForge.blender import group_assembly as blender_group_assembly
from NodeForge.core.compiler_identities import BindingId
from NodeForge.semantic.analysis import RuntimeBindingSymbol
from NodeForge.semantic.ir import IRArray, IRBinary, IRCall, IRObjectProperty, IRVectorComponent
from semantic_ir_fixture import (
    _nodes,
    _linked_numeric_inputs,
    _body_programs,
    _link_to_socket,
)


def test_structural_array_parent_uses_semantic_body_and_preserves_nested_expression_topology(monkeypatch):
    calls = []
    original = blender_group_assembly.lower_body

    def wrapped(context, body, initial_runtime_bindings, base_depth=1, *, physical_outputs=True):
        for program in _body_programs(body):
            calls.append((base_depth, tuple(type(operation).__name__ for operation in program.operations)))
        return original(
            context, body, initial_runtime_bindings, base_depth, physical_outputs=physical_outputs
        )

    monkeypatch.setattr(blender_group_assembly, "lower_body", wrapped)
    group = compile_group(
        '''
def nf_fixture(a: Float['A'] = 2.0):
    items = [a * 2]
    result = items[0]
    result = result
    return (result,)
''',
        "NFTest_semantic_ir_structural_array_parent",
    )

    semantic_calls = [entry for entry in calls if entry[0] > 0 and "IRBinary" in entry[1]]
    check(semantic_calls, "nested array expression did not reach Semantic Body lowering")
    multiplies = _nodes(group, "ShaderNodeMath", "MULTIPLY")
    check(len(multiplies) == 1, f"expected one nested MULTIPLY, got {len(multiplies)}")


def test_structural_arrays_flat_unpack_append_loop_preserves_graph():
    """The semantic frontend realizes the existing array-append graph contract."""
    from expression_characterization.harness import load_manifest, load_case_baseline, run_case, assert_case_result
    case = next(case for case in load_manifest() if case["id"] == "for_unpack_append_compat")
    before = set(bpy.data.node_groups)
    assert_case_result(case["id"], run_case(case), load_case_baseline(case["id"]))
    check(set(bpy.data.node_groups) == before, "array-unpack case cleanup leaked a group")


def test_structural_arrays_runtime_dependent_flat_unpack_preserves_graph():
    """Runtime inputs retain their original connections through flat loop targets."""
    from expression_characterization.harness import load_manifest, load_case_baseline, run_case, assert_case_result
    case = next(case for case in load_manifest() if case["id"] == "for_unpack_runtime_array_compat")
    before = set(bpy.data.node_groups)
    assert_case_result(case["id"], run_case(case), load_case_baseline(case["id"]))
    check(set(bpy.data.node_groups) == before, "runtime-unpack case cleanup leaked a group")


def test_frontend_geometry_builder_core_route_preserves_permanent_topology():
    """Accepted core builder bodies lower through the permanent Semantic Body route."""
    group = compile_group(
        '''
def nf_fixture():
    builder = geometry_builder()
    items = [cube(1.0), cube(2.0)]
    for item in items:
        builder.add(item)
    for i in repeat_range(2):
        builder.add(cube(0.5))
    geometry = builder.geometry
    return (geometry,)
''',
        "NFTest_frontend_builder_core_route",
    )
    check(len(_nodes(group, "GeometryNodeJoinGeometry")) >= 1, "frontend builder route lost Join Geometry topology")
    check(len(_nodes(group, "GeometryNodeRepeatInput")) == 1, "frontend builder Repeat did not create one Repeat Input")
    bpy.data.node_groups.remove(group)


def test_geometry_builder_and_grid_share_semantic_body_route():
    """Grid and GeometryBuilder share the permanent Semantic Body route."""
    group = compile_group(
        '''
def nf_fixture():
    builder = geometry_builder()
    builder.add(cube(1.0))
    grid_geo = grid(2, 2)
    uv = grid_uv()
    geometry = builder.geometry
    uv = uv
    return (geometry, uv,)
''',
        "NFTest_builder_grid_semantic_route",
    )
    check(len(_nodes(group, "GeometryNodeMeshCube")) == 1, "builder + grid route changed cube topology")
    check(len(_nodes(group, "GeometryNodeMeshGrid")) == 1, "builder + grid route duplicated Mesh Grid")
    bpy.data.node_groups.remove(group)


def test_semantic_environment_exports_frontend_geometry_builder_binding(monkeypatch):
    """Accepted builder expressions see only frontend hidden BindingId metadata, never a backend builder object."""
    environments = []
    original = semantic_body.analyze_expression

    def wrapped(expr, environment):
        environments.append(environment)
        return original(expr, environment)

    monkeypatch.setattr(semantic_body, "analyze_expression", wrapped)
    group = compile_group(
        '''
def nf_fixture():
    builder = geometry_builder()
    builder.add(cube(1.0))
    result = builder.geometry
    geometry = result
    return (geometry,)
''',
        "NFTest_semantic_frontend_builder_binding",
    )
    check(_nodes(group, "GeometryNodeMeshCube"), "GeometryBuilder semantic expression behavior changed")
    builder_envs = [env for env in environments if "builder" in env.builder_bindings]
    check(builder_envs, "GeometryBuilder hidden BindingId was not exported to semantic expression analysis")
    from NodeForge.semantic.runtime_bindings import RuntimeBindingSymbol

    for environment in builder_envs:
        check("builder" not in environment.runtime_bindings, "GeometryBuilder leaked into ordinary runtime binding names")
        check(isinstance(environment.builder_bindings["builder"], BindingId), "builder semantic environment lacks BindingId identity")
        check(
            all(isinstance(symbol, RuntimeBindingSymbol) for symbol in environment.runtime_bindings.values()),
            "semantic runtime environment carried a backend Value instead of frontend binding metadata",
        )
        check(
            all(not hasattr(symbol, "socket") for symbol in environment.runtime_bindings.values()),
            "semantic runtime binding metadata leaked a Blender socket",
        )


def test_permanent_expression_routing_keeps_structures_frontend_owned_and_runtime_forms_in_ir(monkeypatch):
    """Body-owned structure stays frontend-side while runtime expression forms reach typed IR."""
    programs = []
    original_body = blender_group_assembly.lower_body

    def wrapped_body(context, body, initial_runtime_bindings, base_depth=1, *, physical_outputs=True):
        programs.extend(_body_programs(body))
        return original_body(
            context, body, initial_runtime_bindings, base_depth, physical_outputs=physical_outputs
        )

    monkeypatch.setattr(blender_group_assembly, "lower_body", wrapped_body)

    def compile_and_remove(source, name):
        group = compile_group(source, name)
        bpy.data.node_groups.remove(group)

    compile_and_remove('''
def nf_fixture():
    items = [1, 2]
    result = items[0]
    return (result,)
''', "NFTest_complete_ir_route_array")
    check(
        not any(isinstance(program.result, IRArray) for program in programs),
        "body-owned structural array leaked through the Blender expression-result boundary",
    )
    check(programs, "indexed structural array produced no permanent runtime expression program")

    programs.clear()
    compile_and_remove('''
def nf_fixture():
    v = vector(1, 2, 3)
    result = v
    return (result,)
''', "NFTest_complete_ir_route_vector_literal")
    vector_calls = [
        op
        for program in programs
        for op in program.operations
        if isinstance(op, IRCall) and op.target.name == "vector"
    ]
    check(vector_calls, "known vector() assignment did not remain on the runtime Semantic Call IR route")

    programs.clear()
    compile_and_remove('''
def nf_fixture(obj: Object['Source']):
    result = obj.location
    return (result,)
''', "NFTest_complete_ir_route_object_property")
    check(any(any(isinstance(op, IRObjectProperty) for op in program.operations) for program in programs), "Object property did not reach IR backend")

    programs.clear()
    compile_and_remove('''
def nf_fixture(v: Vector['V']):
    result = v[1]
    return (result,)
''', "NFTest_complete_ir_route_vector_subscript")
    components = [
        op
        for program in programs
        for op in program.operations
        if isinstance(op, IRVectorComponent)
    ]
    check(any(op.component == "y" for op in components), "Vector subscript did not normalize to IRVectorComponent")

    programs.clear()
    compile_and_remove(
        '''
def nf_fixture(v: Vector['V']):
    result = length(v) + 1
    return (result,)
''',
        "NFTest_complete_ir_route_call_fallback",
    )
    check(any(any(isinstance(op, IRBinary) for op in program.operations) for program in programs), "Call IR parent did not remain inside Semantic IR as IRBinary")


def test_unused_cyclic_compile_time_constant_does_not_break_expression_compilation():
    """Detached constant snapshots must tolerate unused cyclic compile-time structures."""
    group = compile_group(
        '''
def nf_fixture():
    xs = [1]
    xs.append(xs)
    result = 1
    return (result,)
''',
        "NFTest_complete_ir_unused_cyclic_const",
    )
    check(_nodes(group, "FunctionNodeInputInt"), "unrelated Int output did not compile with unused cyclic constant")
    bpy.data.node_groups.remove(group)


def test_complete_expression_ir_arrays_and_unary_plus_preserve_selected_socket_identity():
    group = compile_group(
        '''
def nf_fixture(a: Float['A'], b: Float['B']):
    selected = (+[a, b])[0]
    return (selected,)
''',
        "NFTest_complete_ir_array_identity",
    )
    output = _nodes(group, "NodeGroupOutput")[0]
    selected = next(socket for socket in output.inputs if socket.name == "Selected")
    link = _link_to_socket(group, selected)
    check(link.from_node.bl_idname == "NodeGroupInput", "array selection no longer returns the existing binding socket")
    check(link.from_socket.name == "A", "unary-plus array selection changed selected socket identity")
    bpy.data.node_groups.remove(group)


def test_contextual_group_semantic_route_preserves_store_set_position_and_grid_topology():
    """Contextual core syntax preserves physical topology on the permanent route."""
    group = compile_group(
        '''
def nf_fixture(scale: Float['Scale']):
    geo = grid(scale, 3)
    uv = grid_uv()
    geo = store_named_attribute(geo, "first", uv.x)
    geo = set_position(geo, position() + vector(0, 0, 1))
    geo = store_named_attribute(geo, "second", uv.y)
    uv = uv
    return (geo, uv,)
''',
        "NFTest_contextual_group_semantic_route",
    )
    grids = _nodes(group, "GeometryNodeMeshGrid")
    stores = _nodes(group, "GeometryNodeStoreNamedAttribute")
    positions = _nodes(group, "GeometryNodeSetPosition")
    check(len(grids) == 1, f"expected one Mesh Grid, got {len(grids)}")
    check(len(stores) == 2, f"expected two Store Named Attribute nodes, got {len(stores)}")
    check(len(positions) == 1, f"expected one Set Position node, got {len(positions)}")
    for store in stores:
        check(store.domain == "POINT", "omitted store domain did not remain POINT")
        check(not store.inputs["Selection"].is_linked, "omitted store selection unexpectedly linked")
        check(bool(store.inputs["Selection"].default_value) is True, "omitted store selection was not explicitly True")
    position = positions[0]
    check(not position.inputs["Selection"].is_linked, "omitted set_position selection unexpectedly linked")
    check(bool(position.inputs["Selection"].default_value) is True, "omitted set_position selection was not explicitly True")
    check(grids[0].inputs["Vertices Y"].default_value == 3, "constant grid height was not written as a socket default")
    value_nodes = _nodes(group, "ShaderNodeValue") + _nodes(group, "FunctionNodeInputInt")
    check(not any(getattr(node, "label", "") in {"3", "3.0"} for node in value_nodes), "grid constant created a standalone Value node")
    bpy.data.node_groups.remove(group)


def test_source_ordered_ct_handoff_keeps_future_assignment_out_of_earlier_runtime_rhs():
    """A later erased CT assignment must not change an earlier residual Math input."""
    group = compile_group(
        '''
def nf_fixture():
    a = 1.0
    b = a + 1.0
    a = 10.0
    b = b
    return (b,)
''',
        "NFTest_source_order_future_fact",
    )
    adds = _nodes(group, "ShaderNodeMath", "ADD")
    check(len(adds) == 1, "expected one ADD node for b = a + 1")
    values = _linked_numeric_inputs(group, adds[0])
    check(values == [1.0, 1.0], f"earlier b RHS observed a future CT value: {values!r}")


def test_source_ordered_ct_handoff_runtime_if_materializes_erased_seed_value():
    """Runtime branches use the erased source-order seed rather than a residual seed assignment."""
    group = compile_group(
        '''
def nf_fixture(flag: Bool['Flag']):
    x = 0.0
    if flag:
        x = x + 1.0
    else:
        x = x + 2.0
    x = x
    return (x,)
''',
        "NFTest_source_order_runtime_if_seed",
    )
    adds = _nodes(group, "ShaderNodeMath", "ADD")
    check(len(adds) == 2, "expected one ADD node per runtime-if branch")
    defaults = sorted(
        tuple(_linked_numeric_inputs(group, node))
        for node in adds
    )
    check(defaults == [(0.0, 1.0), (0.0, 2.0)], f"runtime-if branches lost the erased seed: {defaults!r}")
    check(len(_nodes(group, "GeometryNodeSwitch")) == 1, "runtime if did not materialize one Switch")


def test_source_ordered_ct_handoff_self_reference_uses_old_target_value():
    """Runtime RHS lowering happens before the assignment publishes its new CT target fact."""
    group = compile_group(
        '''
def nf_fixture():
    x = 1.0
    x = x + 1.0
    x = x
    return (x,)
''',
        "NFTest_source_order_self_reference",
    )
    adds = _nodes(group, "ShaderNodeMath", "ADD")
    check(len(adds) == 1, "expected one ADD node for self-referential assignment")
    values = _linked_numeric_inputs(group, adds[0])
    check(values == [1.0, 1.0], f"self-reference observed the post-assignment value: {values!r}")


def test_source_ordered_ct_handoff_mutable_state_does_not_mutate_earlier_input_default():
    """A later erased append cannot change an earlier input declaration default."""
    group = compile_group(
        '''
def nf_fixture(x: Float['X'] = len([1])):
    items = [1]
    items.append(2)
    x = x
    return (x,)
''',
        "NFTest_source_order_mutable_default",
    )
    defaults = [
        item.default_value
        for item in group.interface.items_tree
        if getattr(item, "item_type", None) == "SOCKET"
        and getattr(item, "in_out", None) == "INPUT"
        and getattr(item, "name", None) == "X"
    ]
    check(defaults == [1.0], f"later append changed earlier input default: {defaults!r}")


def test_source_ordered_ct_handoff_compile_time_owned_seed_reaches_runtime_if_branches():
    """An erased len() seed is materialized as 3 in both runtime-if branches."""
    group = compile_group(
        '''
def nf_fixture(flag: Bool['Flag']):
    x = len([1, 2, 3])
    if flag:
        x = x + 1.0
    else:
        x = x + 2.0
    x = x
    return (x,)
''',
        "NFTest_source_order_ct_owned_seed",
    )
    adds = _nodes(group, "ShaderNodeMath", "ADD")
    check(len(adds) == 2, "expected one ADD node per runtime-if branch")
    defaults = sorted(tuple(_linked_numeric_inputs(group, node)) for node in adds)
    check(defaults == [(1.0, 3.0), (2.0, 3.0)], f"len() seed was not replayed in source order: {defaults!r}")


def test_source_ordered_ct_handoff_literal_ordinary_if_stays_runtime():
    """Source-ordered compile-time knowledge does not prune an ordinary literal-condition if."""
    group = compile_group(
        '''
def nf_fixture():
    x = 1.0
    if True:
        x = x + 1.0
    else:
        x = x + 2.0
    x = x
    return (x,)
''',
        "NFTest_source_order_literal_if_runtime",
    )
    adds = _nodes(group, "ShaderNodeMath", "ADD")
    switches = _nodes(group, "GeometryNodeSwitch")
    check(len(adds) == 1, f"unreachable literal-if branch created ADD nodes: {len(adds)}")
    check(len(switches) == 0, f"literal-if unexpectedly created runtime Switch: {len(switches)}")
    defaults = sorted(tuple(_linked_numeric_inputs(group, node)) for node in adds)
    check(defaults == [(1.0, 1.0)], f"source-order literal-if seed changed: {defaults!r}")


def test_runtime_control_flow_terrain_erosion_repeat_local_delta_merges_without_becoming_repeat_state():
    """Evaluate a terrain-like Repeat where only height is carried and delta converges inside the iteration."""
    group = compile_group(
        '''
def nf_fixture(flag: Bool['Flag'] = True):
    height = 10.0
    for i in repeat_range(2):
        capacity = height * 0.1
        if flag:
            delta = capacity * 0.5
        else:
            delta = -capacity * 0.25
        height = height + delta
    geometry = point(vector(height, 0.0, 0.0))
    return (geometry,)
''',
        "NFTest_runtime_control_flow_terrain_erosion",
    )

    repeat_outputs = _nodes(group, "GeometryNodeRepeatOutput")
    check(len(repeat_outputs) == 1, f"expected one Repeat Output, found {len(repeat_outputs)}")
    repeat_names = [item.name for item in repeat_outputs[0].repeat_items]
    check("height" in repeat_names, f"height is not Repeat-carried: {repeat_names!r}")
    check("capacity" not in repeat_names, f"capacity unexpectedly became Repeat state: {repeat_names!r}")
    check("delta" not in repeat_names, f"delta unexpectedly became Repeat state: {repeat_names!r}")

    switches = _nodes(group, "GeometryNodeSwitch")
    check(len(switches) == 1, f"expected exactly one nested delta Switch, found {len(switches)}")
    check(switches[0].input_type == "FLOAT", f"delta Switch type changed: {switches[0].input_type!r}")

    mesh = bpy.data.meshes.new("NFTest_runtime_control_flow_terrain_erosion_Mesh")
    obj = bpy.data.objects.new("NFTest_runtime_control_flow_terrain_erosion_Object", mesh)
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new("NodeForge", "NODES")
    modifier.node_group = group

    def evaluated_x(flag_value):
        """Evaluate the generated point position for one runtime branch selection."""
        _set_modifier_input(modifier, group, "Flag", flag_value)
        obj.update_tag()
        bpy.context.view_layer.update()
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        evaluated = obj.evaluated_get(depsgraph)
        evaluated_mesh = evaluated.to_mesh()
        try:
            check(len(evaluated_mesh.vertices) == 1, "terrain regression must evaluate to one point")
            return float(evaluated_mesh.vertices[0].co.x)
        finally:
            evaluated.to_mesh_clear()

    try:
        true_x = evaluated_x(True)
        false_x = evaluated_x(False)
        check(abs(true_x - 11.025) < 1e-4, f"true branch erosion result changed: {true_x!r}")
        check(abs(false_x - 9.50625) < 1e-4, f"false branch erosion result changed: {false_x!r}")
    finally:
        if bpy.data.objects.get(obj.name) is obj:
            bpy.data.objects.remove(obj, do_unlink=True)
        if bpy.data.meshes.get(mesh.name) is mesh:
            bpy.data.meshes.remove(mesh, do_unlink=True)
        if bpy.data.node_groups.get(group.name) is group:
            bpy.data.node_groups.remove(group, do_unlink=True)
