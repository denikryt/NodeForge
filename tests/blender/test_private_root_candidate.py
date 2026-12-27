"""Private native construction observes originals without mutating them."""

import bpy
import pytest
from NodeForge.workflow import compiler
from NodeForge.environment import packages
from NodeForge.blender import root_candidate
from NodeForge.blender.group_backend import BlenderGroupBuildTransaction
from NodeForge.blender.generated_resources import GeneratedResourceTransaction
from NodeForge.blender.interface import _interface_signature
from NodeForge.core.errors import CompileError
from test_extension_dynamic_results import _write_package


def test_working_root_retains_native_interface_and_original_on_discard():
    root = bpy.data.node_groups.new('Native root interface', 'GeometryNodeTree')
    root.interface.new_socket(name='Amount', in_out='INPUT', socket_type='NodeSocketFloat')
    root.nodes.new('NodeGroupInput')
    root.nodes.new('GeometryNodeMeshCube')
    signature = _interface_signature(root)
    before = tuple(n.as_pointer() for n in root.nodes)
    attempt = compiler.prepare_direct_source('x = cube(1)', root)
    transaction = BlenderGroupBuildTransaction()
    working, _, _, _, _ = root_candidate.build_working_root(
        attempt.prepared, root, attempt.backend, attempt.session,
        transaction=transaction, root_owner_uuid=attempt.physical_root_id,
        resource_transaction=GeneratedResourceTransaction(owner_group_uuid=attempt.physical_root_id),
    )
    assert working != root and _interface_signature(working) == signature
    assert tuple(n.as_pointer() for n in root.nodes) == before
    assert [n.bl_idname for n in working.nodes] == ['NodeGroupInput', 'GeometryNodeMeshCube']
    transaction.rollback()
    assert tuple(n.as_pointer() for n in root.nodes) == before


def test_failed_extension_leaves_original_and_inventory(tmp_path):
    directory = tmp_path / 'package'
    _write_package(directory, bad='short')
    packages.install_package_directory(directory)
    root = bpy.data.node_groups.new('Native failed extension', 'GeometryNodeTree')
    old = root.nodes.new('GeometryNodeMeshCube')
    before = old.as_pointer()
    groups = {g.as_pointer() for g in bpy.data.node_groups}
    meshes = {m.as_pointer() for m in bpy.data.meshes}
    with pytest.raises(CompileError, match='exact result keys'):
        compiler.compile_source_in_tree('from packages import dynamic\nr = foo(1.0)\na = r.double\nb = r.original', root)
    assert len(root.nodes) == 1 and root.nodes[0].as_pointer() == before
    assert {g.as_pointer() for g in bpy.data.node_groups} == groups
    assert {m.as_pointer() for m in bpy.data.meshes} == meshes
