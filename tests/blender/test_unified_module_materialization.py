"""Module-defined functions use the established nested Blender backend."""

from helpers import *
from NodeForge.semantic.function_instances import FUNCTION_INSTANCE_KEY_PROP


def _module_groups(name):
    return [group for group in bpy.data.node_groups
            if group.get("nodeforge_module_name") == name]


def _nested_groups(tree):
    return [node for node in tree.nodes if node.bl_idname == "GeometryNodeGroup"]


def _compose_module(source, name, *, environment=None):
    """Compile unified top-level statements into a pre-existing base node tree."""
    root = bpy.data.node_groups.new(name, 'GeometryNodeTree')
    root = compile_root(source, root, resolved_environment=environment).published_tree
    return root


def test_module_definition_is_physical_nested_group():
    root = _compose_module('''def module_leaf(x: Float) -> Float:
    return x + 2

value = module_leaf(3.0)
value = value
''', 'NFTest_module_definition_physical')
    leaf = _module_groups('module_leaf')
    assert len(leaf) == 1
    assert len(_nested_groups(root)) == 1
    assert _nested_groups(root)[0].node_tree is leaf[0]
    assert any(n.bl_idname == 'ShaderNodeMath' for n in leaf[0].nodes)


def test_nested_module_functions_materialize_through_shared_backend():
    root = _compose_module('''def nested_module_leaf(x: Float) -> Float:
    return x + 1

def nested_module_wrapper(x: Float) -> Float:
    return nested_module_leaf(x)

result = nested_module_wrapper(5)
result = result
''', 'NFTest_nested_module_function_physical')
    wrapper = _module_groups('nested_module_wrapper')
    leaf = _module_groups('nested_module_leaf')
    assert len(wrapper) == len(leaf) == 1
    assert _nested_groups(root)[0].node_tree is wrapper[0]
    assert _nested_groups(wrapper[0])[0].node_tree is leaf[0]


def test_module_calls_share_by_default_and_split_unique_instances():
    root = _compose_module('''def module_shared_unique_leaf(x: Float) -> Float:
    return x + 1

a = module_shared_unique_leaf(1)
b = module_shared_unique_leaf(2)
c = module_shared_unique_leaf(3, __unique__=True)
total = a + b + c
''', 'NFTest_module_shared_unique')
    leaves = _module_groups('module_shared_unique_leaf')
    assert len(leaves) == 2
    nodes = _nested_groups(root)
    assert len(nodes) == 3
    assert nodes[0].node_tree is nodes[1].node_tree
    assert nodes[2].node_tree is not nodes[0].node_tree
    assert len([leaf for leaf in leaves if leaf.get(FUNCTION_INSTANCE_KEY_PROP)]) == 1


def test_module_function_in_place_update_retains_datablock_pointer():
    before = '''def update_module_leaf(x: Float) -> Float:
    return x + 2

value = update_module_leaf(3)
value = value
'''
    after = before.replace('x + 2', 'x + 4')
    root = _compose_module(before, 'NFTest_module_in_place_update')
    group = _module_groups('update_module_leaf')[0]
    pointer = group.as_pointer()
    from NodeForge.core.compiler_identities import parse_module_definition_function_id
    origin = parse_module_definition_function_id(group['nodeforge_module_definition']).module.origin
    group = compiler.update_library_catalog_group(group, source=after, module_context=origin)
    updated = _module_groups('update_module_leaf')
    assert len(updated) == 1
    assert updated[0].as_pointer() != pointer
    assert any(node.bl_idname == 'ShaderNodeMath' for node in updated[0].nodes)


def test_imported_package_module_definition_is_nested_and_import_has_no_effect(tmp_path):
    import json
    from NodeForge.environment import packages
    root = tmp_path / 'package_source'
    source_dir = root / 'functions'
    source_dir.mkdir(parents=True)
    (root / 'nodeforge_package.json').write_text(json.dumps({
        'schema_version': 1, 'id': 'vendor.modulefixture', 'import_name': 'modulefixture',
        'name': 'Module fixture', 'version': '1.0.0', 'author': 'Unit fixture',
        'description': 'Nested module member import', 'contents': {'functions': 'functions'},
        'nodeforge_min_version': '0.65.0', 'nodeforge_max_version': None,
        'permissions': {'python': False},
    }), encoding='utf-8')
    (source_dir / 'geometry.nf').write_text('''def package_leaf(x: Float) -> Float:
    return x + 1

def package_wrapper(x: Float) -> Float:
    return package_leaf(x)

cube(1)
''', encoding='utf-8')
    packages.install_package_directory(root)
    root_tree = _compose_module('''from packages import modulefixture
v = modulefixture.package_wrapper(3)
v = v
''', 'NFTest_package_module_materialized')
    wrapper = _module_groups('package_wrapper')
    leaf = _module_groups('package_leaf')
    assert len(wrapper) == len(leaf) == 1
    assert len(_nested_groups(root_tree)) == 1
    assert _nested_groups(root_tree)[0].node_tree is wrapper[0]
    assert _nested_groups(wrapper[0])[0].node_tree is leaf[0]
    assert not any(n.bl_idname == 'GeometryNodeMeshCube' for n in root_tree.nodes)


def test_explicit_local_module_import_materializes_canonical_definition(tmp_path):
    from NodeForge.environment import catalog
    from NodeForge.core.local_index import LocalSourceIndex
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    from NodeForge.semantic.source_environment import ResolvedCatalog
    local_file = tmp_path / 'local_geometry.nf'
    local_file.write_text('''def local_mod_leaf(x: Float) -> Float:
    return x + 5

cube(1)
''', encoding='utf-8')
    index = LocalSourceIndex.from_discovery(*catalog.discover_local_sources((tmp_path,)))
    environment = ResolvedEnvironment({
        name: ResolvedCatalog(name, {}, local_index=index if name == 'local' else None)
        for name in ('functions', 'examples', 'local')
    })
    backend = compiler._new_group_backend(environment)
    root = _compose_module('''from local import local_geometry
v = local_geometry.local_mod_leaf(3)
v = v
''', 'NFTest_local_module_imported', environment=environment)
    groups = _module_groups('local_mod_leaf')
    assert len(groups) == 1
    assert _nested_groups(root)[0].node_tree is groups[0]
    assert not any(node.bl_idname == 'GeometryNodeMeshCube' for node in root.nodes)


def test_prepared_catalog_call_uses_materializer_without_reading_source(tmp_path, monkeypatch):
    """Hand a captured callable to its physical materializer without re-preparation."""
    from NodeForge.blender import library_groups
    from NodeForge.blender.function_materializer import (
        FunctionMaterializationContext, FunctionMaterializer, MaterializedFunctionGroup,
    )
    from NodeForge.core.compiler_identities import GroupCompilationIdentity, library_function_id_for_record
    from NodeForge.core.source_catalog import LibraryEntryRecord
    from NodeForge.semantic.callable_contracts import GroupInterfaceContract, SourceCallableContract
    from NodeForge.semantic.function_instances import direct_library_owner_scope_for_id
    from NodeForge.semantic.group import SemanticGroupCompilation
    from NodeForge.semantic.ir import IRBody
    from NodeForge.semantic.source_callables import PreparedSourceCallable

    path = tmp_path / 'captured.nf'
    record = LibraryEntryRecord('local', 'captured', 'source', path, source_path=path, source_origin=str(path))
    function_id = library_function_id_for_record(record)
    owner = direct_library_owner_scope_for_id(function_id)
    prepared = PreparedSourceCallable(
        SourceCallableContract(function_id, (), ()),
        SemanticGroupCompilation(
            source='', identity=GroupCompilationIdentity(None, owner, function_id.stable_key(), function_id.stable_key()),
            normalized_lowered_source='', body=IRBody(()), interface=GroupInterfaceContract((), ()),
            geometry_mode=False,
        ),
        source_record=record,
    )
    backend = object()
    context = FunctionMaterializationContext({}, None, None)
    group = bpy.data.node_groups.new('NFTest_prepared_catalog_handoff', 'GeometryNodeTree')
    expected = MaterializedFunctionGroup(group, '', owner)
    calls = []

    def materialize(materializer, spec, *, context):
        """Observe the physical owner and exact captured compilation/context."""
        calls.append((materializer._group_backend, spec, context))
        return expected

    monkeypatch.setattr(FunctionMaterializer, 'materialize_library', materialize)
    result = library_groups.get_or_create_library_entry_group_for_record(
        record, backend, prepared_callable=prepared, materialization_context=context,
    )
    assert result is expected
    assert len(calls) == 1
    assert calls[0][0] is backend
    assert calls[0][1].prepared_compilation is prepared.group
    assert calls[0][1].function_id is function_id
    assert calls[0][2] is context
    assert not path.exists()
