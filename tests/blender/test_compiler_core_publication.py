"""Native attempt ownership and projected dependency publication tests."""

import bpy
import pytest

from NodeForge.blender import group_backend, group_authority
from NodeForge.blender.generated_resources import GeneratedResourceTransaction, write_group_manifest
from NodeForge.errors import CompileError, CompileRecoveryError


def tree(name):
    """Allocate an editable native group."""
    return bpy.data.node_groups.new(name, "GeometryNodeTree")


def call(parent, child):
    """Create one actual native group reference."""
    node = parent.nodes.new("GeometryNodeGroup")
    node.node_tree = child
    return node


def inventory():
    """List live groups by native identity."""
    return {group.as_pointer() for group in bpy.data.node_groups}


def test_projected_cycle_fails_before_remap(monkeypatch):
    """W→A→R projects to W→A→W even through an unchanged group."""
    original = tree("Core cycle root")
    unchanged = tree("Core cycle shared")
    call(unchanged, original)
    before = inventory()
    tx = group_backend.BlenderGroupBuildTransaction()
    working = tx.allocate_working(original=original)
    call(working, unchanged)
    tx.complete_working(working)
    monkeypatch.setattr(tx, "_remap_native", lambda *args: pytest.fail("unexpected remap"))
    with pytest.raises(CompileError, match="Projected native.*cycle"):
        tx.commit()
    assert inventory() == before
    assert unchanged.nodes[0].node_tree == original
    assert not original.nodes


def test_projected_order_includes_unchanged_intermediate_group(monkeypatch):
    """Remap B before A when A′→U→B′, even if A was allocated first."""
    a = tree("Core order A")
    b = tree("Core order B")
    u = tree("Core order U")
    call(b, a)
    call(u, b)
    tx = group_backend.BlenderGroupBuildTransaction()
    aw = tx.allocate_working(original=a)
    bw = tx.allocate_working(original=b)
    bw.nodes.clear()
    call(aw, u)
    tx.complete_working(aw)
    tx.complete_working(bw)
    order = []
    orig = tx._remap_native
    def observe(old, new):
        order.append(old.name)
        orig(old, new)
    monkeypatch.setattr(tx, "_remap_native", observe)
    tx.commit()
    assert order == ["Core order B", "Core order A"]
    assert aw.name == "Core order A" and bw.name == "Core order B"
    assert aw.nodes[0].node_tree == u and u.nodes[0].node_tree == bw
    assert not group_authority.is_authority_ineligible_group(aw)
    assert not group_authority.is_authority_ineligible_group(bw)


def test_working_authority_and_savepoint():
    """Native copies are private and only rejected savepoint allocations disappear."""
    a = tree("Core private A")
    b = tree("Core private B")
    before = inventory()
    tx = group_backend.BlenderGroupBuildTransaction()
    aw = tx.allocate_working(original=a)
    assert tx.working_for(a) == aw and tx.owns_group(aw)
    assert group_authority.is_authority_ineligible_group(aw)
    assert not group_authority.is_authority_ineligible_group(a)
    with pytest.raises(CompileError, match="already allocated"):
        tx.allocate_working(original=a)
    save = tx.savepoint()
    bw = tx.allocate_working(original=b)
    assert inventory() == before | {aw.as_pointer(), bw.as_pointer()}
    tx.rollback_to_savepoint(save)
    assert inventory() == before | {aw.as_pointer()}
    assert tx.working_for(b) == b
    tx.rollback()
    assert inventory() == before


def test_setup_failure_discards_allocation(monkeypatch):
    """Immediate ownership covers exceptions during setup."""
    before = inventory()
    tx = group_backend.BlenderGroupBuildTransaction()
    original = RuntimeError("setup failed")
    def fail(group):
        raise original
    monkeypatch.setattr(group_backend, "mark_transaction_private", fail)
    with pytest.raises(RuntimeError) as caught:
        tx.allocate_working(name="Core failed allocation")
    assert caught.value is original
    assert inventory() == before


def test_setup_and_cleanup_failure_keep_both_errors(monkeypatch):
    """An unclean discard reports the primary and cleanup exception objects."""
    tx = group_backend.BlenderGroupBuildTransaction()
    original = RuntimeError("setup failed")
    cleanup = RuntimeError("remove failed")
    leaked = []
    def fail(group):
        leaked.append(group)
        raise original
    def fail_remove(group, *, failures=None):
        failures.append(cleanup)
        return False
    with monkeypatch.context() as patch:
        patch.setattr(group_backend, "mark_transaction_private", fail)
        patch.setattr(group_backend, "_remove_node_group_if_live", fail_remove)
        with pytest.raises(CompileRecoveryError) as caught:
            tx.allocate_working(name="Core failed cleanup")
    assert caught.value.primary_error is original
    assert caught.value.cleanup_errors == (cleanup,)
    bpy.data.node_groups.remove(leaked[0])


def test_partial_remap_keeps_referenced_copy_and_resource(monkeypatch):
    """A failure after one actual remap is possibly published, never rollback."""
    a = tree("Core partial A")
    b = tree("Core partial B")
    external = tree("Core partial caller")
    consumer = call(external, a)
    tx = group_backend.BlenderGroupBuildTransaction()
    resources = GeneratedResourceTransaction(owner_group_uuid="a" * 32)
    aw = tx.allocate_working(original=a, resource_transaction=resources)
    bw = tx.allocate_working(original=b)
    mesh = bpy.data.meshes.new("Core partial resource")
    resources.add(mesh, "MESH", "test")
    write_group_manifest(aw, resources.manifest())
    tx.complete_working(aw, new_manifest=resources.manifest())
    tx.complete_working(bw)
    real = tx._remap_native
    fault = RuntimeError("second remap")
    def remap(old, new):
        if old == b:
            raise fault
        real(old, new)
    monkeypatch.setattr(tx, "_remap_native", remap)
    with pytest.raises(CompileRecoveryError) as caught:
        tx.commit()
    assert caught.value.primary_error is fault
    assert caught.value.completed == ("Core partial A",)
    assert caught.value.pending == ("Core partial B",)
    assert consumer.node_tree == aw and resources.committed
    assert bpy.data.meshes.get(mesh.name) == mesh
    tx.rollback()
    assert consumer.node_tree == aw


def test_incomplete_working_discard_preserves_original(monkeypatch):
    """Incomplete allocated trees must never reach a live remap."""
    original = tree("Core incomplete")
    before = inventory()
    tx = group_backend.BlenderGroupBuildTransaction()
    tx.allocate_working(original=original)
    monkeypatch.setattr(tx, "_remap_native", lambda *args: pytest.fail("unexpected remap"))
    with pytest.raises(CompileError, match="not ready"):
        tx.commit()
    assert inventory() == before and tx._closed


def test_retirement_failure_is_not_clean_cancellation(monkeypatch):
    """After successful native remap, failure in retirement still needs Undo."""
    original = tree("Core retirement")
    original.use_fake_user = True
    caller = tree("Core retirement caller")
    consumer = call(caller, original)
    tx = group_backend.BlenderGroupBuildTransaction()
    working = tx.allocate_working(original=original)
    tx.complete_working(working)
    error = RuntimeError("injected retirement")
    def fail(row):
        raise error
    monkeypatch.setattr(tx, "_retire_native_original", fail)
    with pytest.raises(CompileRecoveryError) as caught:
        tx.commit()
    assert caught.value.primary_error is error
    assert caught.value.completed == ("Core retirement",)
    assert caught.value.phase == "authority finalization"
    assert consumer.node_tree == working
    assert working.use_fake_user
    assert tx._closed


def test_clean_discard_removes_registered_resources():
    """Before remap, only attempt-owned native IDs and generated IDs are removed."""
    original = tree("Core discard")
    old_mesh = bpy.data.meshes.new("Core old mesh")
    before = inventory()
    tx = group_backend.BlenderGroupBuildTransaction()
    resources = GeneratedResourceTransaction(owner_group_uuid="b" * 32)
    working = tx.allocate_working(original=original, resource_transaction=resources)
    mesh = bpy.data.meshes.new("Core new mesh")
    name = mesh.name
    resources.add(mesh, "MESH", "test")
    tx.rollback()
    assert inventory() == before
    assert bpy.data.meshes.get(name) is None
    assert bpy.data.meshes.get(old_mesh.name) == old_mesh


def materialize_entries(source, origin, tx):
    """Drive prepared definition materialization without root publication."""
    from NodeForge import compiler
    from NodeForge.blender.direct_composition import materialize_definition_entries
    from NodeForge.blender.function_materializer import FunctionMaterializer, FunctionMaterializationContext
    from NodeForge.function_instances import FunctionCompilationTrace
    prepared = compiler.prepare_direct_source(source, module_context=origin)
    context = FunctionMaterializationContext(
        function_group_cache={}, function_group_transaction=tx,
        function_compilation_trace=FunctionCompilationTrace(),
        source_callable_session=prepared.session,
    )
    return materialize_definition_entries(prepared.entries, FunctionMaterializer(group_backend=prepared.backend), context)


def input_id(group):
    """Return the single parameter's stable native identifier."""
    return next(item.identifier for item in group.interface.items_tree if item.in_out == "INPUT")


def test_native_function_copy_retains_input_and_external_users():
    """Compatible parameter provenance retains ID even across label/default changes."""
    origin = "text:core-parameter-provenance"
    source = 'def entry(size: Float["Old"] = 2.0) -> Geometry:\n    return cube(size)\n'
    tx = group_backend.BlenderGroupBuildTransaction()
    original, = materialize_entries(source, origin, tx)
    tx.commit()
    old_id = input_id(original)
    caller = tree("Core external parameter caller")
    external = call(caller, original)
    external.inputs[0].default_value = 9
    tx = group_backend.BlenderGroupBuildTransaction()
    working, = materialize_entries(source.replace('"Old" =', '"New" =').replace('"Old"] = 2.0', '"New"] = 5.0'), origin, tx)
    assert working != original
    assert input_id(working) == old_id
    assert original.interface.items_tree[-1].name == "Old"
    assert external.node_tree == original
    assert external.inputs[0].default_value == 9
    tx.commit()
    assert external.node_tree == working
    assert external.inputs[0].identifier == old_id
    assert external.inputs[0].default_value == 9
    assert external.inputs[0].name == "New"


def test_native_nested_function_discard_and_reuse():
    """A fully built working leaf and entry never mutate their old graphs on discard."""
    origin = "text:core-nested-native"
    source = '''def leaf(size: Float) -> Geometry:
    return cube(size)

def entry(size: Float) -> Geometry:
    return leaf(size)
'''
    tx = group_backend.BlenderGroupBuildTransaction()
    original, = materialize_entries(source, origin, tx)
    tx.commit()
    original_leaf = next(n.node_tree for n in original.nodes if n.bl_idname == "GeometryNodeGroup")
    before = inventory()
    tx = group_backend.BlenderGroupBuildTransaction()
    same, = materialize_entries(source, origin, tx)
    assert same == original
    tx.commit()
    assert inventory() == before
    tx = group_backend.BlenderGroupBuildTransaction()
    changed, = materialize_entries(source.replace("cube(size)", "cube(size * 2.0)"), origin, tx)
    changed_leaf = next(n.node_tree for n in changed.nodes if n.bl_idname == "GeometryNodeGroup")
    assert changed != original and changed_leaf != original_leaf
    assert next(n.node_tree for n in original.nodes if n.bl_idname == "GeometryNodeGroup") == original_leaf
    tx.rollback()
    assert inventory() == before


def test_reconcile_interface_removed_type_and_default():
    """Retained compatible declared inputs keep IDs, obsolete types do not."""
    from NodeForge.blender.interface import reconcile_group_interface
    from NodeForge.nf_types import NFType
    group = tree("Core socket reconciliation")
    (a, b), _ = reconcile_group_interface(
        group, [("a", "A", NFType.FLOAT, 2.0, None), ("b", "B", NFType.FLOAT, 3.0, None)],
        [("Result", NFType.GEOMETRY)],
    )
    ids = a.identifier, b.identifier
    (a, b), _ = reconcile_group_interface(
        group, [("a", "A", NFType.FLOAT, None, None), ("b", "B", NFType.INT, 4, None)],
        [("Result", NFType.GEOMETRY)],
    )
    assert a.identifier == ids[0] and a.default_value == 0.0
    assert b.identifier != ids[1] and b.default_value == 4
    assert not any(item.identifier == ids[1] for item in group.interface.items_tree)
