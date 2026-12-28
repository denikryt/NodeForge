"""Compiler entry points publish through typed semantic preparation."""

from helpers import *


_NEW = 'def radius(value: Float = 1.0) -> Float:\n    return value + 1\n'




def test_unified_single_def_uses_prepared_backend_in_place():
    group = compiler.create_expression_group(_NEW, 'NFTest_unified_single_def')
    pointer = group.as_pointer()
    assert group.get('nodeforge_module_definition')
    group = compiler.update_expression_group(group, _NEW.replace('value + 1', 'value + 6'))
    assert group.as_pointer() != pointer
    assert 'value + 6' in group['nodeforge_library_source']


def test_compiler_facade_requires_explicit_base_target_and_no_generated_root():
    with pytest.raises(CompileError, match='existing base GeometryNodeTree'):
        compiler.compile_script_auto('x = cube(1)')
    target = bpy.data.node_groups.new('NFTest_unified_facade_target', 'GeometryNodeTree')
    name = target.name
    target, installed = compiler.compile_script_auto('x = cube(1)', target)
    assert not installed and target.name == name
    assert any(node.bl_idname == 'GeometryNodeMeshCube' for node in target.nodes)


def test_backend_raw_source_routes_require_semantic_preparation():
    backend = compiler._new_group_backend()
    identity = backend.resolve_root_compilation_identity()
    with pytest.raises(CompileError, match='Raw-source backend preparation'):
        backend.prepare_source_compilation(_NEW, compilation_identity=identity)
    with pytest.raises(CompileError, match='Raw-source backend compilation'):
        backend.compile_group_callback(_NEW)
