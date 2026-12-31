"""Real-Blender generated-resource transaction coverage for extension backend context."""

from __future__ import annotations

import bpy
import pytest

from NodeForge.blender import generated_resources
from NodeForge.extension_api import ExtensionBackendContext

pytestmark = pytest.mark.blender


def _context():
    """Create one detached candidate group/context/transaction fixture."""
    group = bpy.data.node_groups.new("NFTest_extension_resource_context", "GeometryNodeTree")
    tx = generated_resources.GeneratedResourceTransaction(owner_group_uuid="extension_v2-owner")
    return group, tx, ExtensionBackendContext(
        group=group,
        location=(0.0, 0.0),
        generated_resource_transaction=tx,
    )


def test_context_generated_ids_are_owned_and_metadata_published():
    """Mesh/Curve/Object creators return exact IDs already tracked by the outer transaction."""
    group, tx, context = _context()
    mesh = curve = obj = None
    try:
        mesh = context.new_generated_mesh(role="mesh", name_hint="demo")
        curve = context.new_generated_curve(role="curve")
        obj = context.new_generated_object(mesh, role="object", name_hint="demo")
        assert [ref.role for ref in tx.resources] == ["mesh", "curve", "object"]
        assert [item[0] for item in tx._owned_ids] == [mesh, curve, obj]
        assert generated_resources.read_id_metadata(mesh).role == "mesh"
        assert generated_resources.read_id_metadata(curve).role == "curve"
        assert generated_resources.read_id_metadata(obj).role == "object"
    finally:
        tx.rollback()
        if group.name in bpy.data.node_groups:
            bpy.data.node_groups.remove(group)


def test_metadata_failure_leaves_exact_id_for_outer_rollback(monkeypatch):
    """Context creator propagates metadata failure and does not initiate rollback itself."""
    group, tx, context = _context()
    monkeypatch.setattr(
        generated_resources,
        "_write_id_metadata",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(RuntimeError("metadata sentinel")),
    )
    try:
        with pytest.raises(RuntimeError, match="metadata sentinel"):
            context.new_generated_mesh(role="mesh")
        assert len(tx._owned_ids) == 1
        created, kind = tx._owned_ids[0]
        created_name = created.name
        assert kind == "MESH"
        assert bpy.data.meshes.get(created_name) is created
        tx.rollback()
        assert bpy.data.meshes.get(created_name) is None
    finally:
        if tx._owned_ids:
            for id_obj, kind in tuple(tx._owned_ids):
                try:
                    generated_resources._remove_owned_id_exact(id_obj, kind)
                except Exception:
                    pass
        if group.name in bpy.data.node_groups:
            bpy.data.node_groups.remove(group)


def test_best_effort_rollback_continues_after_one_exact_removal_failure(monkeypatch):
    """One failed removal does not prevent cleanup attempts for the remaining owned IDs."""
    group, tx, context = _context()
    first = context.new_generated_mesh(role="first")
    second = context.new_generated_mesh(role="second")
    first_name = first.name
    second_name = second.name
    real_remove = generated_resources._remove_owned_id_exact
    attempted = []

    def flaky_remove(id_obj, kind):
        attempted.append(id_obj)
        if id_obj is second:
            raise RuntimeError("remove sentinel")
        return real_remove(id_obj, kind)

    monkeypatch.setattr(generated_resources, "_remove_owned_id_exact", flaky_remove)
    try:
        with pytest.raises(RuntimeError, match="rollback failed"):
            tx.rollback()
        assert attempted == [second, first]
        assert bpy.data.meshes.get(first_name) is None
        assert bpy.data.meshes.get(second_name) is second
        assert tx._owned_ids == [(second, "MESH")]
    finally:
        if bpy.data.meshes.get(second_name) is second:
            bpy.data.meshes.remove(second)
        tx._owned_ids.clear()
        if group.name in bpy.data.node_groups:
            bpy.data.node_groups.remove(group)


def test_explicit_resource_kind_is_persisted_without_kind_inference():
    """Registration uses the supplied kind, and rollback retires the exact new ID."""
    mesh = bpy.data.meshes.new("NFTest_explicit_resource_kind")
    tx = generated_resources.GeneratedResourceTransaction("explicit-kind-owner")
    try:
        ref = tx.add(mesh, "MESH", "test-mesh")
        assert ref.kind == "MESH"
        assert tx._owned_ids == [(mesh, "MESH")]
        assert generated_resources.read_id_metadata(mesh) == ref
        tx.rollback()
        assert bpy.data.meshes.get("NFTest_explicit_resource_kind") is None
    finally:
        if bpy.data.meshes.get("NFTest_explicit_resource_kind") is mesh:
            bpy.data.meshes.remove(mesh)


def test_invalid_resource_kind_fails_before_registration():
    """Invalid kinds cannot create ownership records or generated metadata."""
    mesh = bpy.data.meshes.new("NFTest_invalid_resource_kind")
    tx = generated_resources.GeneratedResourceTransaction("invalid-kind-owner")
    try:
        with pytest.raises(ValueError, match="generated resource kind"):
            tx.add(mesh, "UNSUPPORTED", "test-mesh")
        assert tx._owned_ids == []
        assert tx.resources == []
        assert generated_resources.read_id_metadata(mesh) is None
    finally:
        bpy.data.meshes.remove(mesh)


def test_prepared_stage_state_does_not_change_constructor_or_manifest():
    """Keep invocation-only stage state out of persistent resource ownership metadata."""
    import inspect
    from NodeForge.blender.mesh_compute.runtime import PreparedMeshComputeStage

    tx = generated_resources.GeneratedResourceTransaction('stage-owner', generation_uuid='stage-generation')
    before = tx.manifest()
    assert tx.mesh_compute_stage is None
    assert 'mesh_compute_stage' not in inspect.signature(generated_resources.GeneratedResourceTransaction).parameters
    stage = PreparedMeshComputeStage(object(), object(), {}, (), (), lambda inputs: None)
    tx.mesh_compute_stage = stage
    assert tx.mesh_compute_stage is stage
    assert tx.manifest() == before == {
        'schema_version': 1, 'owner_group_uuid': 'stage-owner',
        'generation_uuid': 'stage-generation', 'resources': [],
    }


@pytest.mark.parametrize('kind', ['MESH', 'CURVE', 'OBJECT', 'NODE_GROUP'])
def test_native_resource_removal_rejects_a_different_id_kind(kind):
    """A wrong kind/ID pair cannot delete either unrelated Blender datablock."""
    mesh = bpy.data.meshes.new('NFTest_resource_kind_mesh')
    obj = bpy.data.objects.new('NFTest_resource_kind_object', None)
    wrong = mesh if kind == 'OBJECT' else obj
    try:
        with pytest.raises(TypeError):
            generated_resources._remove_owned_id_exact(wrong, kind)
        assert bpy.data.meshes.get(mesh.name) is mesh
        assert bpy.data.objects.get(obj.name) is obj
    finally:
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(mesh, do_unlink=True)
