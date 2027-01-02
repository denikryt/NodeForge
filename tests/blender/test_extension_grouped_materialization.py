"""Physical grouped extension calls reuse typed analyzed Call IR."""

import tempfile
from pathlib import Path

import bpy
import pytest

from helpers import compile_group
from NodeForge.environment import packages
from NodeForge.workflow import compiler
from NodeForge.blender.extension_group_materializer import EXTENSION_AUTHORITY_PROP
from test_extension_dynamic_results import _write_package


def test_grouped_dynamic_results_have_distinct_occurrences_and_external_references():
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp) / 'package'
        _write_package(directory)
        packages.install_package_directory(directory)
        source = '''from packages import dynamic

def nf_fixture(v: Float):
    first = foo(v, __inline__=False)
    second = foo(first.double, __inline__=False)
    return second.double, second.original
'''
        group = compile_group(source, 'NFExt_grouped_dynamic')
        group_nodes = [node for node in group.nodes if node.bl_idname == 'GeometryNodeGroup']
        assert len(group_nodes) == 2
        group_a = group_nodes[0].node_tree
        group_b = group_nodes[1].node_tree
        assert group_a.as_pointer() != group_b.as_pointer()
        assert group_a.get(EXTENSION_AUTHORITY_PROP) != group_b.get(EXTENSION_AUTHORITY_PROP)
        for node in group_nodes:
            assert [s.name for s in node.inputs] == ['value']
            assert [s.name for s in node.outputs] == ['double', 'original']
            assert len([n for n in node.node_tree.nodes if n.bl_idname == 'ShaderNodeMath']) == 1
        before = {g.get(EXTENSION_AUTHORITY_PROP): g.as_pointer() for g in (group_a, group_b)}
        group = compiler.update_expression_group(group, source)
        fresh_nodes = [node for node in group.nodes if node.bl_idname == 'GeometryNodeGroup']
        assert len(fresh_nodes) == 2
        assert {node.node_tree.get(EXTENSION_AUTHORITY_PROP): node.node_tree.as_pointer()
                for node in fresh_nodes} == before


def test_inline_dynamic_results_keep_direct_nodes_and_no_extension_group():
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp) / 'package'
        _write_package(directory)
        packages.install_package_directory(directory)
        source = '''from packages import dynamic

def nf_fixture(v: Float):
    r = foo(v)
    return r.double, r.original
'''
        group = compile_group(source, 'NFExt_inline_dynamic')
        assert len([node for node in group.nodes if node.bl_idname == 'GeometryNodeGroup']) == 0
        assert len([node for node in group.nodes if node.bl_idname == 'ShaderNodeMath']) == 1


def test_grouped_semantic_state_exposes_only_compacted_dependency_socket():
    import builtins
    from test_extension_api_v2 import _write_semantic_extension_package
    builtins._nodeforge_semantic_backend_calls = []
    try:
        with tempfile.TemporaryDirectory() as temp:
            directory = Path(temp) / 'package'
            _write_semantic_extension_package(directory)
            packages.install_package_directory(directory)
            group = compile_group('''from packages import semantic

def nf_fixture(value: Int):
    part = make_part(value)
    result = consume_part(part, __inline__=False)
    return result
''', 'NFExt_grouped_semantic')
            nodes = [node for node in group.nodes if node.bl_idname == 'GeometryNodeGroup']
            assert len(nodes) == 1
            assert [s.name for s in nodes[0].inputs] == ['Dependency_0']
            assert [s.bl_idname for s in nodes[0].inputs] == ['NodeSocketInt']
            assert [s.name for s in nodes[0].outputs] == ['Result']
            assert builtins._nodeforge_semantic_backend_calls == ['consume_part']
    finally:
        delattr(builtins, '_nodeforge_semantic_backend_calls')


@pytest.mark.parametrize('bad,pattern', [
    ('short', 'exact result keys'), ('wrong_type', 'expected FLOAT'),
    ('input_socket', 'output sockets'), ('wrong_socket_type', 'physical socket type'),
])
def test_grouped_invalid_backend_result_rolls_back_owned_group_and_resources(bad,pattern):
    from NodeForge.core.errors import CompileError
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp) / 'package'
        _write_package(directory, bad=bad)
        packages.install_package_directory(directory)
        groups_before = {g.as_pointer() for g in bpy.data.node_groups}
        meshes_before = {m.as_pointer() for m in bpy.data.meshes}
        with pytest.raises(CompileError, match=pattern):
            compile_group('''from packages import dynamic

def nf_fixture(v: Float):
    r = foo(v, __inline__=False)
    return r.double, r.original
''', 'NFExt_grouped_bad_'+bad)
        assert {g.as_pointer() for g in bpy.data.node_groups} == groups_before
        assert {m.as_pointer() for m in bpy.data.meshes} == meshes_before


def test_singleton_dynamic_results_remain_named_when_grouped():
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp) / 'package'
        _write_package(directory)
        semantic = directory / 'systems' / 'dynamic' / 'semantic.py'
        semantic.write_text(semantic.read_text().replace('{"double": NFType.FLOAT, "original": NFType.FLOAT}', '{"double": NFType.FLOAT}'))
        backend = directory / 'systems' / 'dynamic' / 'backend.py'
        body = backend.read_text()
        body = body.replace('assert context.result_types == (NFType.FLOAT, NFType.FLOAT)',
                            'assert context.result_types == (NFType.FLOAT,)')
        body = body.replace("return {'original': value, 'double': context.value(node.outputs[0], NFType.FLOAT)}",
                            "return {'double': context.value(node.outputs[0], NFType.FLOAT)}")
        backend.write_text(body)
        packages.install_package_directory(directory)
        group = compile_group('''from packages import dynamic

def nf_fixture(v: Float):
    return foo(v, __inline__=False).double
''', 'NFExt_grouped_singleton')
        grouped = [node for node in group.nodes if node.bl_idname == 'GeometryNodeGroup']
        assert len(grouped) == 1
        assert [s.name for s in grouped[0].outputs] == ['double']


def test_grouped_cache_hit_skips_authority_fingerprint_and_child_backend(tmp_path, monkeypatch):
    """A repeated physical occurrence reuses its cached child without rebuilding or rescanning."""
    from NodeForge.blender import extension_group_materializer as materializer

    directory = tmp_path / 'package'
    _write_package(directory)
    packages.install_package_directory(directory)
    calls = {'authority': 0, 'fingerprint': 0, 'backend': 0}
    for key, name in [('authority', 'find_unique_authoritative_group'),
                      ('fingerprint', '_fingerprint'), ('backend', 'lower_extension_call')]:
        original = getattr(materializer, name)

        def counted(*args, _key=key, _original=original, **kwargs):
            """Observe the original operation without changing its result or execution order."""
            calls[_key] += 1
            return _original(*args, **kwargs)
        monkeypatch.setattr(materializer, name, counted)
    original_materialize = materializer.materialize_extension_call
    reused = []

    def twice(context, operation, operands, x, y):
        """Exercise the same occurrence twice within one live materialization transaction."""
        first = original_materialize(context, operation, operands, x, y)
        before = dict(calls)
        second = original_materialize(context, operation, operands, x, y - 300)
        assert calls == before == {'authority': 1, 'fingerprint': 1, 'backend': 1}
        first_group = first[0].socket.node.node_tree
        second_group = second[0].socket.node.node_tree
        assert first_group.as_pointer() == second_group.as_pointer()
        reused.append(first_group.as_pointer())
        return first

    monkeypatch.setattr(materializer, 'materialize_extension_call', twice)
    compile_group('''from packages import dynamic

def nf_fixture(v: Float):
    return foo(v, __inline__=False).double
''', 'NFExt_cached_occurrence')
    assert len(reused) == 1


def test_populate_failure_after_wiring_keeps_child_out_of_cache_and_rolls_back(tmp_path, monkeypatch):
    """A failed publication callback cannot expose its fully wired candidate through the cache."""
    from NodeForge.blender import extension_group_materializer as materializer
    from NodeForge.blender.group_backend import BlenderGroupBackend

    directory = tmp_path / 'package'
    _write_package(directory)
    packages.install_package_directory(directory)
    original_materialize = materializer.materialize_extension_call
    original_publish = BlenderGroupBackend.publish_candidate
    state = {}
    failure = RuntimeError('extension populate failure after wiring')

    def observe(context, operation, operands, x, y):
        """Retain the borrowed cache so publication timing remains observable after failure."""
        state['cache'] = context.function_materialization_context.function_group_cache
        return original_materialize(context, operation, operands, x, y)

    def failing_publish(self, **kwargs):
        """Fail inside the real transaction callback after the original population completes."""
        populate = kwargs['populate']

        def fail(candidate, resources):
            """Reject a prepared candidate before the backend can publish or cache it."""
            populate(candidate, resources)
            assert candidate.get(materializer.EXTENSION_AUTHORITY_PROP)
            assert not any(key[0] == 'extension' for key in state['cache'])
            state['candidate'] = candidate.as_pointer()
            raise failure
        return original_publish(self, **{**kwargs, 'populate': fail})

    monkeypatch.setattr(materializer, 'materialize_extension_call', observe)
    monkeypatch.setattr(BlenderGroupBackend, 'publish_candidate', failing_publish)
    groups_before = {group.as_pointer() for group in bpy.data.node_groups}
    meshes_before = {mesh.as_pointer() for mesh in bpy.data.meshes}
    with pytest.raises(RuntimeError) as caught:
        compile_group('''from packages import dynamic

def nf_fixture(v: Float):
    return foo(v, __inline__=False).double
''', 'NFExt_populate_failure')
    assert caught.value is failure
    assert 'candidate' in state
    assert not any(key[0] == 'extension' for key in state['cache'])
    assert {group.as_pointer() for group in bpy.data.node_groups} == groups_before
    assert {mesh.as_pointer() for mesh in bpy.data.meshes} == meshes_before
