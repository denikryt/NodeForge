"""Blender integration checks for the first-class NodeForge Color type."""

import pytest

from NodeForge.workflow import compiler
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType, deserialize_nf_type, serialize_nf_type
from NodeForge.blender.socket_types import socket_type_for_nf_type, runtime_socket_nf_type
from NodeForge.core.value_defaults import canonicalize_group_input_default
from NodeForge.semantic.constants import TYPE_TOKEN_NAMES

pytestmark = pytest.mark.blender


def _group(source: str):
    """Materialize one standalone .nf source for physical socket assertions."""
    return compiler.create_expression_group(source, 'NFTest_Color_Runtime')


def _interfaces(group, direction: str):
    """Enumerate public interface sockets of one direction in creation order."""
    return [item for item in group.interface.items_tree
            if item.item_type == 'SOCKET' and item.in_out == direction]


def test_color_identity_and_defaulted_group_interfaces():
    """Color is an exact runtime type, with four persistent RGBA components."""
    assert serialize_nf_type(NFType.COLOR) == 'COLOR'
    assert deserialize_nf_type('COLOR') is NFType.COLOR
    assert TYPE_TOKEN_NAMES['Color'] is NFType.COLOR
    assert socket_type_for_nf_type(NFType.COLOR) == 'NodeSocketColor'
    group = _group('''def echo(value: Color = (0.2, 0.3, 0.4, 0.5)) -> Color:
    return value
''')
    ins, outs = _interfaces(group, 'INPUT'), _interfaces(group, 'OUTPUT')
    assert len(ins) == len(outs) == 1
    assert ins[0].socket_type == outs[0].socket_type == 'NodeSocketColor'
    assert tuple(ins[0].default_value) == pytest.approx((0.2,0.3,0.4,0.5),abs=1e-7)
    assert runtime_socket_nf_type(next(n for n in group.nodes if n.bl_idname == 'NodeGroupInput').outputs['value']) is NFType.COLOR


def test_color_required_and_multiple_returns():
    """Required Color inputs and two Color outputs retain socket identities."""
    group = _group('''def pair(value: Color):
    return (value, value)
''')
    assert [x.socket_type for x in _interfaces(group,'INPUT')] == ['NodeSocketColor']
    assert [x.socket_type for x in _interfaces(group,'OUTPUT')] == ['NodeSocketColor','NodeSocketColor']
    assert all(link.is_valid for link in group.links)


@pytest.mark.parametrize('raw', [
    '(0.1, 0.2, 0.3)', '(0.1,0.2,0.3,0.4,0.5)',
    '(True,0.2,0.3,0.4)', '("a",0.2,0.3,0.4)',
    '(-0.1,0.2,0.3,0.4)', '(1e50,0.2,0.3,0.4)',
])
def test_invalid_group_color_defaults_fail_at_signature_boundary(raw):
    """Reject invalid RGBA components before creating an incorrect physical group."""
    with pytest.raises(CompileError, match='Color default|Float value'):
        _group(f'def echo(value: Color = {raw}) -> Color:\n    return value\n')


def test_color_hdr_and_vector_default_independence():
    """Finite HDR Color defaults survive; Vector keeps three components."""
    group = _group('''def keep_color(value: Color = (2.0,0.3,0.4,1.5)) -> Color:
    return value
''')
    assert tuple(_interfaces(group,'INPUT')[0].default_value) == pytest.approx((2.0,0.3,0.4,1.5))
    assert canonicalize_group_input_default(NFType.VECTOR, (1,2,3)) == (1.0,2.0,3.0)
    with pytest.raises(CompileError):
        canonicalize_group_input_default(NFType.VECTOR, (1,2,3,4))


def test_raw_color_output_input_and_named_outputs_preserve_physical_types():
    """A Color Ramp output links to a Color consumer and named output values."""
    group = _group('''def colors(factor: Float):
    sample = node('ShaderNodeValToRGB', inputs={'Factor': factor}, outputs={'Color': Color, 'Alpha': Float})
    red = node('FunctionNodeSeparateColor', inputs={'Color': sample.Color}, output='Red', typ=Float)
    return (sample.Color, sample.Alpha, red)
''')
    ramp = next(n for n in group.nodes if n.bl_idname == 'ShaderNodeValToRGB')
    separator = next(n for n in group.nodes if n.bl_idname == 'FunctionNodeSeparateColor')
    assert ramp.outputs['Color'].bl_idname == 'NodeSocketColor'
    assert separator.inputs['Color'].is_linked
    assert [x.socket_type for x in _interfaces(group,'OUTPUT')] == [
        'NodeSocketColor','NodeSocketFloat','NodeSocketFloat'
    ]
    assert all(link.is_valid for link in group.links)
    from NodeForge.blender.raw_nodes import raw_node_spec, RAW_SCHEMA_VERSION
    assert raw_node_spec(ramp)['schema_version'] == RAW_SCHEMA_VERSION
    assert raw_node_spec(ramp)['outputs'][0].socket_type == 'NodeSocketColor'


def test_raw_color_literal_metadata_copy_and_validation():
    """Four-component Color literals keep alpha and their durable physical identity."""
    import bpy
    from NodeForge.blender.raw_nodes import raw_node_spec
    from NodeForge.tests.raw_metadata_assertions import validate_raw_node_after_cutover

    group = _group('''def color_red() -> Float:
    return node('FunctionNodeSeparateColor', inputs={'Color':(2.0,0.2,0.3,0.4)}, output='Red', typ=Float)
''')
    src = next(n for n in group.nodes if n.bl_idname == 'FunctionNodeSeparateColor')
    assert tuple(src.inputs['Color'].default_value) == pytest.approx((2.0,0.2,0.3,0.4))
    spec = raw_node_spec(src)
    assert spec['schema_version'] == 2
    assert spec['inputs'][0]['socket'].socket_type == 'NodeSocketColor'
    assert spec['inputs'][0]['default'] == pytest.approx([2.0,0.2,0.3,0.4])
    group = group.copy()
    dst = group.nodes[src.name]
    assert tuple(dst.inputs['Color'].default_value) == pytest.approx((2.0,0.2,0.3,0.4))
    validate_raw_node_after_cutover(dst, group)


@pytest.mark.parametrize('value,part', [
    ('(0.1,0.2,0.3)', 'Color default'),
    ('(0.1,0.2,0.3,0.4,0.5)', '3-/4-tuples'),
    ('(True,0.2,0.3,0.4)', '3-/4-tuples'),
    ('(-0.1,0.2,0.3,0.4)', 'Color default'),
])
def test_raw_color_bad_literals_fail(value, part):
    """Reject malformed Color literals at the nearest type-aware boundary."""
    with pytest.raises(CompileError, match=part):
        _group(f'''def red() -> Float:
    return node('FunctionNodeSeparateColor', inputs={{'Color':{value}}}, output='Red', typ=Float)
''')


def test_raw_color_vector_mismatches_fail_before_links():
    """Typed output declarations and input links must match physical socket types."""
    with pytest.raises(CompileError, match='expects COLOR, got VECTOR'):
        _group('''def wrong(f: Float) -> Vector:
    return node('ShaderNodeValToRGB', inputs={'Factor':f}, output='Color', typ=Vector)
''')
    with pytest.raises(CompileError, match='expects VECTOR, got COLOR'):
        _group('''def wrong() -> Color:
    return node('GeometryNodeInputPosition', output='Position', typ=Color)
''')
    with pytest.raises(CompileError, match='expects COLOR, got VECTOR'):
        _group('''def wrong() -> Float:
    return node('FunctionNodeSeparateColor', inputs={'Color':position()}, output='Red', typ=Float)
''')
    with pytest.raises(CompileError, match='actual Color socket'):
        _group('''def wrong() -> Vector:
    return node('ShaderNodeVectorMath', inputs={0:(1.0,0.2,0.3,0.4)}, output='Vector', typ=Vector)
''')


def test_color_runtime_if_switch_and_repeat_carry_use_rgba():
    """Runtime branch merge and Repeat state retain exact Color socket identities."""
    branch = _group('''def choose(flag: Bool, left: Color, right: Color) -> Color:
    value=left
    if flag:
        value=left
    else:
        value=right
    return value
''')
    switches = [node for node in branch.nodes if node.bl_idname=='GeometryNodeSwitch']
    assert len(switches)==1
    assert switches[0].input_type=='RGBA'
    assert switches[0].outputs[0].bl_idname=='NodeSocketColor'
    assert all(link.is_valid for link in branch.links)

    repeat = _group('''def carry(left: Color, right: Color) -> Color:
    value=left
    for i in repeat_range(2):
        value=right
    return value
''')
    outputs = [node for node in repeat.nodes if node.bl_idname=='GeometryNodeRepeatOutput']
    assert len(outputs)==1
    assert [('value','RGBA')] == [(x.name,x.socket_type) for x in outputs[0].repeat_items]
    assert all(link.is_valid for link in repeat.links)


def test_color_class_create_get_set_roundtrip():
    """Class fields preserve native RGBA types through construction, store and projection."""
    group = _group('''class Tint:
    tint: Color
def roundtrip(color: Color) -> Color:
    value = Tint(color)
    value.tint = color
    return value.tint
''')
    combination = next(node for node in group.nodes if node.bl_idname=='NodeCombineBundle')
    getters = [n for n in group.nodes if n.bl_idname=='NodeSeparateBundle']
    setters = [n for n in group.nodes if n.bl_idname=='NodeStoreBundleItem']
    assert [(item.name,item.socket_type) for item in combination.bundle_items] == [('Type','STRING'),('tint','RGBA')]
    assert [x.outputs['tint'].bl_idname for x in getters] == ['NodeSocketColor']
    assert [x.socket_type for x in setters] == ['RGBA']
    assert all(link.is_valid for link in group.links)


def test_color_branch_type_mismatch_remains_invalid():
    """Runtime branch merge cannot silently coerce Color to Float."""
    with pytest.raises(CompileError, match='different types'):
        _group('''def bad(flag: Bool, left: Color, right: Float):
    value=left
    if flag:
        value=left
    else:
        value=right
    return value
''')
    with pytest.raises(CompileError, match='unsupported type STRING'):
        _group('''def bad(value: String) -> String:
    for i in repeat_range(2):
        value='x'
    return value
''')


def test_color_capture_store_and_sample_index_use_distinct_blender_tokens():
    """Capture takes RGBA constructor tokens; Blender stores FLOAT_COLOR attributes."""
    source = '''def fields(tint: Color):
    geo=grid(2,2)
    geo, captured=capture_attribute(geo,tint)
    geo=store_named_attribute(geo,'tint',captured)
    sample=sample_index(geo,captured,1)
    return (geo,captured,sample)
'''
    group = _group(source)
    capture=next(n for n in group.nodes if n.bl_idname=='GeometryNodeCaptureAttribute')
    store=next(n for n in group.nodes if n.bl_idname=='GeometryNodeStoreNamedAttribute')
    sample=next(n for n in group.nodes if n.bl_idname=='GeometryNodeSampleIndex')
    assert capture.capture_items[0].data_type == 'FLOAT_COLOR'
    assert capture.outputs['Value'].bl_idname == 'NodeSocketColor'
    assert store.data_type == sample.data_type == 'FLOAT_COLOR'
    assert [x.socket_type for x in _interfaces(group,'OUTPUT')] == [
        'NodeSocketGeometry','NodeSocketColor','NodeSocketColor'
    ]
    assert all(link.is_valid for link in group.links)


def test_legacy_explicit_capture_and_store_type_overrides_are_retained():
    """Explicit overrides preserve Blender-supported Float-to-Vector/Color links."""
    group = _group('''def legacy():
    geo=grid(2,2)
    geo, captured=capture_attribute(geo,position().x,type='VECTOR')
    geo=store_named_attribute(geo,'color',position().x,type='COLOR')
    return (geo,captured)
''')
    capture=next(n for n in group.nodes if n.bl_idname=='GeometryNodeCaptureAttribute')
    store=next(n for n in group.nodes if n.bl_idname=='GeometryNodeStoreNamedAttribute')
    assert capture.capture_items[0].data_type == 'FLOAT_VECTOR'
    assert capture.outputs['Value'].bl_idname=='NodeSocketVector'
    assert store.data_type == 'FLOAT_COLOR'
    assert any(l.from_socket.bl_idname=='NodeSocketFloat' and l.to_socket.bl_idname=='NodeSocketColor' for l in group.links)
    assert all(link.is_valid for link in group.links)


def test_color_capture_override_errors_do_not_reject_valid_conversions():
    """Reject invalid Capture tokens while preserving valid conversions."""
    group = _group('''def convert_float_to_color():
    geo=grid(2,2)
    geo, captured=capture_attribute(geo,position().x,type='RGBA')
    return captured
''')
    capture=next(n for n in group.nodes if n.bl_idname=='GeometryNodeCaptureAttribute')
    assert capture.capture_items[0].data_type=='FLOAT_COLOR'
    assert all(l.is_valid for l in group.links)
    with pytest.raises(CompileError,match=r'capture_attribute\(\) supports'):
        _group('''def fail(color: Color):
    geo=grid(2,2)
    return capture_attribute(geo,color,type='NOT_A_TYPE')[1]
''')


def test_color_compile_update_lifecycle_and_failure_restore_capture_and_external_links():
    """Color defaults and linked/unlinked Capture items survive update, rollback, and raw metadata."""
    import bpy
    from NodeForge.workflow import compiler
    from NodeForge.blender import group_backend
    from NodeForge.blender.raw_nodes import raw_node_spec

    before='''def color_capture(tint: Color = (0.1,0.2,0.3,0.4)):
    geo=grid(2,2)
    geo,unused=capture_attribute(geo,position().x,type='VECTOR')
    geo,captured=capture_attribute(geo,tint)
    red=node('FunctionNodeSeparateColor',inputs={'Color':captured},output='Red',typ=Float)
    return (captured,red)
'''
    after=before.replace('(0.1,0.2,0.3,0.4)', '(0.4,0.3,0.2,0.9)')
    group=compiler.create_expression_group(before,'NFTest_Color_UpdateLifecycle')
    pointer=group.as_pointer()
    wrapper=bpy.data.node_groups.new('NFTest_Color_UpdateCaller','GeometryNodeTree')
    wrapper.interface.new_socket(name='Tint',in_out='INPUT',socket_type='NodeSocketColor')
    wrapper.interface.new_socket(name='Output',in_out='OUTPUT',socket_type='NodeSocketColor')
    inlet=wrapper.nodes.new('NodeGroupInput')
    outlet=wrapper.nodes.new('NodeGroupOutput')
    call=wrapper.nodes.new('GeometryNodeGroup')
    call.node_tree=group
    wrapper.links.new(inlet.outputs['Tint'],call.inputs['tint'])
    wrapper.links.new(call.outputs[0],outlet.inputs['Output'])

    def snapshot():
        """Read all externally observable Color/Capture contracts at this cutover."""
        declared=[x for x in group.interface.items_tree if getattr(x,'item_type',None)=='SOCKET' and x.in_out=='INPUT']
        captures=[n for n in group.nodes if n.bl_idname=='GeometryNodeCaptureAttribute']
        raw=next(n for n in group.nodes if n.bl_idname=='FunctionNodeSeparateColor')
        return {
            'declared':[(x.name,x.socket_type,tuple(x.default_value)) for x in declared],
            'items':sorted(tuple((item.name,item.data_type) for item in n.capture_items) for n in captures),
            'valid':all(link.is_valid for link in group.links),
            'raw':raw_node_spec(raw)['schema_version'],
            'caller_links':[(x.from_socket.bl_idname,x.to_socket.bl_idname,x.is_valid) for x in wrapper.links],
        }

    assert snapshot()['items']==[(('Value','FLOAT_COLOR'),),(('Value','FLOAT_VECTOR'),)]
    assert snapshot()['valid']
    group = compiler.update_expression_group(group,after)
    assert group.as_pointer()!=pointer
    pointer = group.as_pointer()
    current=snapshot()
    assert current['declared'][0][2]==pytest.approx((0.4,0.3,0.2,0.9))
    assert current['items']==[(('Value','FLOAT_COLOR'),),(('Value','FLOAT_VECTOR'),)]
    assert current['valid'] and current['raw']==2
    assert all(x[2] for x in current['caller_links'])

    # A malformed Color default fails during semantic preparation, preserving the compiled tree.
    with pytest.raises(CompileError):
        group = compiler.update_expression_group(group,after.replace('(0.4,0.3,0.2,0.9)', '(0.4,-0.3,0.2,0.9)'))
    assert snapshot()==current and group.as_pointer()==pointer

    # A cutover failure restores the previous authoritative graph, including both Capture items.
    original_complete_working = group_backend.BlenderGroupBuildTransaction.complete_working
    def fail_complete_working(*args, **kwargs):
        raise RuntimeError("Injected NodeForge cutover failure")
    group_backend.BlenderGroupBuildTransaction.complete_working = fail_complete_working
    try:
        with pytest.raises(RuntimeError,match='Injected NodeForge cutover failure'):
            group = compiler.update_expression_group(group,before)
    finally:
        group_backend.BlenderGroupBuildTransaction.complete_working = original_complete_working
    assert snapshot()==current and group.as_pointer()==pointer
