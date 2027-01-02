"""Scalar Semantic IR lowering, physical dispatch and fresh-build cleanup."""

from helpers import *
from NodeForge.blender import group_assembly as blender_group_assembly
from NodeForge.core.errors import CompileError
from semantic_ir_fixture import (
    _nodes,
    _pointer,
    _body_programs,
    _program_dispatch_signature,
    _accepted_contract_case,
    _all_contract_source_cases,
    _lower_contract_program_on_real_blender,
    _check_program_realization,
)


def test_semantic_ir_route_materializes_representative_runtime_expressions(monkeypatch):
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
def nf_fixture(a: Float['A'] = 2.0, b: Float['B'] = 3.0, v: Vector['V'] = (1, 2, 3), flag: Bool['Flag'] = True):
    scalar = a * 2 + b
    scaled = v * a
    component = scaled.x
    cmp = a < b
    selected = scalar if flag else component
    scalar = scalar
    selected = selected
    comparison = cmp
    return (scalar, selected, comparison,)
''',
        "NFTest_semantic_ir_representative",
    )

    check(calls, "supported expressions did not enter Blender Semantic IR lowering")
    operation_names = {name for _, names in calls for name in names}
    check("IRBinary" in operation_names, "representative arithmetic did not use value-based Semantic IR")
    check("IRVectorComponent" in operation_names, "Vector component did not use value-based Semantic IR")
    check("IRCompare" in operation_names, "comparison did not use value-based Semantic IR")
    check("IRConditional" in operation_names, "conditional did not use value-based Semantic IR")
    check(_nodes(group, "ShaderNodeMath", "MULTIPLY"), "scalar multiply node missing")
    check(_nodes(group, "ShaderNodeVectorMath", "SCALE"), "Vector scale node missing")
    check(_nodes(group, "ShaderNodeSeparateXYZ"), "Separate XYZ node missing")
    check(_nodes(group, "FunctionNodeCompare"), "Compare node missing")
    check(_nodes(group, "GeometryNodeSwitch"), "Switch node missing")


def test_supported_core_root_matrix_compiles_through_permanent_pipeline():
    """Representative supported core bodies compile through the permanent Semantic Body route."""
    cases = [
        (
            "expression",
            '''
def nf_fixture(a: Float['A'] = 2.0):
    result = a * 2.0 + 1.0
    result = result
    return (result,)
''',
        ),
        (
            "runtime_if",
            '''
def nf_fixture(flag: Bool['Flag'] = True, a: Float['A'] = 2.0):
    if flag:
        result = a
    else:
        result = a * 2.0
    result = result
    return (result,)
''',
        ),
        (
            "literal_if",
            '''
def nf_fixture(a: Float['A'] = 2.0):
    if True:
        result = a + 1.0
    else:
        result = a + 2.0
    result = result
    return (result,)
''',
        ),
        (
            "repeat",
            '''
def nf_fixture(value: Float['Value'] = 0.0):
    for i in repeat_range(2):
        value = value + 1.0
    value = value
    return (value,)
''',
        ),
        (
            "array",
            '''
def nf_fixture(value: Float['Value'] = 1.0):
    items = [value, value * 2.0]
    result = items[1]
    result = result
    return (result,)
''',
        ),
        (
            "builder",
            '''
def nf_fixture():
    builder = geometry_builder()
    builder.add(cube(1.0))
    for i in repeat_range(2):
        builder.add(cube(0.5))
    geometry = builder.geometry
    return (geometry,)
''',
        ),
        (
            "contextual",
            '''
def nf_fixture(scale: Float['Scale'] = 2.0):
    geo = grid(scale, 3)
    uv = grid_uv()
    geo = store_named_attribute(geo, "uv_x", uv.x)
    geo = set_position(geo, position() + vector(0, 0, 1))
    uv = uv
    return (geo, uv,)
''',
        ),
        (
            "panel",
            '''
def nf_fixture(value: Float['Value'] = 1.0):
    panel([value], name="Inputs")
    value = value
    return (value,)
''',
        ),
        (
            "object_bundle",
            '''
class State:
    value: Float
def nf_fixture(obj: Object['Object']):
    obj.info(as_instance=False)
    state = State(obj.location.x)
    value = state.value
    value = value
    return (value,)
''',
        ),
    ]

    groups = []
    try:
        for suffix, source in cases:
            groups.append(compile_group(source, f"NFTest_core_root_matrix_{suffix}"))
    finally:
        for group in groups:
            if group.name in bpy.data.node_groups:
                bpy.data.node_groups.remove(group)


def test_semantic_ir_unary_plus_preserves_socket_identity_and_adds_no_node():
    group = compile_group(
        '''
def nf_fixture(a: Float['A'] = 2.0):
    result = +a
    result = result
    return (result,)
''',
        "NFTest_semantic_ir_unary_plus",
    )

    check(not _nodes(group, "ShaderNodeMath"), "unary + created an unexpected Math node")
    check(not _nodes(group, "ShaderNodeVectorMath"), "unary + created an unexpected Vector Math node")
    outputs = _nodes(group, "NodeGroupOutput")
    check(len(outputs) == 1, "expected one Group Output")
    result_links = [
        link
        for link in group.links
        if _pointer(link.to_node) == _pointer(outputs[0]) and link.to_socket.name == "Result"
    ]
    check(len(result_links) == 1, "Result output is not linked exactly once")
    check(
        getattr(result_links[0].from_node, "bl_idname", "") == "NodeGroupInput",
        "unary + did not preserve the input runtime socket identity",
    )


def test_semantic_ir_unary_minus_and_not_preserve_current_topology():
    group = compile_group(
        '''
def nf_fixture(a: Float['A'] = 2.0, v: Vector['V'] = (1, 2, 3), flag: Bool['Flag'] = True):
    neg_scalar = -a
    neg_vector = -v
    inverted = not flag
    neg_scalar = neg_scalar
    neg_vector = neg_vector
    inverted = inverted
    return (neg_scalar, neg_vector, inverted,)
''',
        "NFTest_semantic_ir_unary_topology",
    )

    subtract = _nodes(group, "ShaderNodeMath", "SUBTRACT")
    scale = _nodes(group, "ShaderNodeVectorMath", "SCALE")
    boolean_not = _nodes(group, "FunctionNodeBooleanMath", "NOT")
    check(len(subtract) == 1, f"expected one scalar SUBTRACT, got {len(subtract)}")
    check(len(scale) == 1, f"expected one Vector SCALE, got {len(scale)}")
    check(len(boolean_not) == 1, f"expected one Boolean NOT, got {len(boolean_not)}")

    helper_values = _nodes(group, "ShaderNodeValue")
    zero_helpers = [node for node in helper_values if abs(float(node.outputs[0].default_value) - 0.0) < 1e-8]
    minus_one_helpers = [node for node in helper_values if abs(float(node.outputs[0].default_value) + 1.0) < 1e-8]
    check(not zero_helpers, f"unary minus created unnecessary zero helpers: {zero_helpers}")
    check(not minus_one_helpers, f"unary minus created unnecessary minus-one helpers: {minus_one_helpers}")
    check(subtract[0].inputs[0].default_value == 0.0 and not subtract[0].inputs[0].is_linked,
          "unary scalar zero must use the Math input default")
    check(scale[0].inputs[3].default_value == -1.0 and not scale[0].inputs[3].is_linked,
          "unary Vector scale -1 must use the Vector Math input default")


def test_semantic_ir_comparison_chain_preserves_pairwise_rematerialization():
    group = compile_group(
        '''
def nf_fixture(a: Float['A'] = 1.0, b: Float['B'] = 2.0, c: Float['C'] = 3.0):
    result = a < b * 2 < c
    result = result
    return (result,)
''',
        "NFTest_semantic_ir_compare_chain",
    )

    multiplies = _nodes(group, "ShaderNodeMath", "MULTIPLY")
    compares = _nodes(group, "FunctionNodeCompare", "LESS_THAN")
    boolean_ands = _nodes(group, "FunctionNodeBooleanMath", "AND")
    check(len(multiplies) == 2, f"expected two repeated MULTIPLY nodes, got {len(multiplies)}")
    check(len(compares) == 2, f"expected two LESS_THAN nodes, got {len(compares)}")
    check(len(boolean_ands) == 1, f"expected one Boolean AND, got {len(boolean_ands)}")

    compare_sources = {
        _pointer(link.from_node)
        for link in group.links
        if link.to_node in compares
    }
    check(
        {_pointer(node) for node in multiplies} <= compare_sources,
        "each repeated middle-expression MULTIPLY must feed a comparison",
    )
    and_sources = {
        _pointer(link.from_node)
        for link in group.links
        if _pointer(link.to_node) == _pointer(boolean_ands[0])
    }
    check(
        and_sources == {_pointer(node) for node in compares},
        "Boolean AND must combine exactly the two comparison results",
    )


def test_semantic_error_keeps_outer_fresh_build_cleanup_boundary():
    before = {_pointer(group) for group in bpy.data.node_groups}
    with pytest.raises(CompileError, match="Unsupported operation between BOOL and INT"):
        compiler.create_expression_group(
            '''
def nf_fixture(flag: Bool['Flag']):
    result = flag + 1
    result = result
    return (result,)
''',
            "NFTest_semantic_ir_failure_cleanup",
        )
    after = {_pointer(group) for group in bpy.data.node_groups}
    check(after == before, "semantic compile failure leaked a fresh node group")


def test_semantic_backend_failure_propagates_and_cleans_fresh_group(monkeypatch):
    """A permanent backend failure propagates while the partial fresh group is removed."""
    before = {_pointer(group) for group in bpy.data.node_groups}
    backend_error = CompileError("controlled Semantic IR backend failure")
    backend_calls = []

    def fail_backend(context, body, initial_runtime_bindings, base_depth=1, *, physical_outputs=True):
        backend_calls.extend(_body_programs(body))
        context.group.nodes.new("ShaderNodeValue")
        raise backend_error

    monkeypatch.setattr(blender_group_assembly, "lower_body", fail_backend)

    try:
        compiler.create_expression_group(
            '''
def nf_fixture(a: Float['A']):
    result = a + 1
    result = result
    return (result,)
''',
            "NFTest_semantic_ir_backend_failure_cleanup",
        )
    except CompileError as exc:
        check(exc is backend_error, "backend failure was replaced instead of propagated")
    else:
        raise AssertionError("controlled Semantic IR backend failure did not propagate")

    after = {_pointer(group) for group in bpy.data.node_groups}
    check(backend_calls, "supported expression did not commit to Semantic IR backend")
    check(after == before, "semantic backend failure leaked a partially materialized fresh group")


def test_semantic_backend_dispatch_signatures_realize_on_blender_rna():
    representatives = {}
    for source, bindings in _all_contract_source_cases():
        program = _accepted_contract_case(source, bindings)
        if program is None:
            continue
        signature = _program_dispatch_signature(program)
        if not signature:
            continue
        representatives.setdefault(signature, (source, bindings, program))

    check(representatives, "semantic/backend contract produced no analyzer-accepted representatives")
    for index, (signature, (source, bindings, program)) in enumerate(representatives.items()):
        group, result = _lower_contract_program_on_real_blender(
            program,
            bindings,
            f"NFTest_semantic_backend_rna_{index}",
        )
        _check_program_realization(group, program, result)
        bpy.data.node_groups.remove(group)


def test_complete_expression_ir_vector_subscript_and_named_vector_topology():
    group = compile_group(
        '''
def nf_fixture(v: Vector['V'] = (1, 2, 3)):
    x = v[0]
    y = v[1]
    z = v[2]
    return (x, y, z,)
''',
        "NFTest_complete_ir_vector_subscript",
    )
    separates = _nodes(group, "ShaderNodeSeparateXYZ")
    check(len(separates) == 3, "Vector subscripts did not realize through Separate XYZ")
    bpy.data.node_groups.remove(group)

    group = compile_group(
        '''
def nf_fixture():
    v = vector(1, 2, 3)
    result = v[1]
    return (result,)
''',
        "NFTest_complete_ir_named_vector",
    )
    combines = _nodes(group, "ShaderNodeCombineXYZ")
    separates = _nodes(group, "ShaderNodeSeparateXYZ")
    check(len(combines) == 1, "named Vector constant did not use one Combine XYZ")
    check(not _nodes(group, "ShaderNodeValue"), "named Vector constant created extra Value nodes")
    check(len(separates) == 1, "named Vector subscript did not use one Separate XYZ")
    bpy.data.node_groups.remove(group)


def test_complete_expression_ir_object_properties_reuse_and_info_configuration():
    group = compile_group(
        '''
def nf_fixture(obj: Object['Source']):
    geometry = obj.geometry
    location = obj.location
    rotation = obj.rotation
    scale = obj.scale
    return (geometry, location, rotation, scale,)
''',
        "NFTest_complete_ir_object_reuse",
    )
    infos = _nodes(group, "GeometryNodeObjectInfo")
    check(len(infos) == 1, "Object properties did not reuse one Object Info node")
    bpy.data.node_groups.remove(group)

    group = compile_group(
        '''
def nf_fixture(obj: Object['Source']):
    info = obj.info(transform_space="RELATIVE", as_instance=False)
    location = info.location
    return (location,)
''',
        "NFTest_complete_ir_object_configured",
    )
    info = _nodes(group, "GeometryNodeObjectInfo")[0]
    check(info.transform_space == "RELATIVE", "Object.info transform_space was not honored by IR property lowering")
    as_instance = next(socket for socket in info.inputs if socket.name == "As Instance")
    check(as_instance.default_value is False, "Object.info as_instance was not honored by IR property lowering")
    bpy.data.node_groups.remove(group)
