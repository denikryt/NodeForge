"""Native attempt ownership and projected dependency publication tests."""

import bpy
import pytest

from NodeForge.workflow import root_update
from NodeForge.blender import group_backend, group_authority
from NodeForge.blender.generated_resources import GeneratedResourceTransaction, write_group_manifest
from NodeForge.core.errors import CompileError, CompileRecoveryError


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


def test_projected_order_handles_deep_dependencies():
    """A long dependency chain is sorted without Python recursion."""
    from types import SimpleNamespace

    class Tree:
        """Minimal native-reference shape for the projected sorter."""

        def __init__(self, index):
            self.name = f"tree {index}"
            self.nodes = []

        def as_pointer(self):
            """Expose a unique physical identity."""
            return id(self)

    trees = [Tree(index) for index in range(1200)]
    for parent, child in zip(trees, trees[1:]):
        parent.nodes.append(SimpleNamespace(node_tree=child))
    records = [SimpleNamespace(original=None, tree=item) for item in trees]
    assert group_backend._projected_dependency_order(records) == tuple(reversed(records))
    trees[-1].nodes.append(SimpleNamespace(node_tree=trees[0]))
    with pytest.raises(CompileError, match="Projected native.*cycle"):
        group_backend._projected_dependency_order(records)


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


def test_lost_private_marker_cannot_publish_working_tree(monkeypatch):
    """A working ID stays excluded by transaction ownership and fails readiness."""
    original = tree("Core missing private marker")
    original["core_test_identity"] = "owner"
    before = inventory()
    tx = group_backend.BlenderGroupBuildTransaction()
    working = tx.allocate_working(original=original)
    tx.complete_working(working)
    del working[group_authority.TRANSACTION_PRIVATE_PROP]
    assert group_authority.find_unique_authoritative_group(
        lambda group: group.get("core_test_identity") == "owner",
        description="test owner", transaction=tx,
    ) == original
    monkeypatch.setattr(tx, "_remap_native", lambda *args: pytest.fail("unexpected remap"))
    with pytest.raises(CompileError, match="not ready"):
        tx.commit()
    assert inventory() == before and tx._closed



def test_unreadable_private_marker_cannot_authorize_working_copy(monkeypatch):
    """A failed private-marker read cannot make an abandoned candidate authoritative."""
    candidate = tree("Core unreadable private marker")
    group_authority.mark_transaction_private(candidate)
    tx = group_backend.BlenderGroupBuildTransaction()
    before = inventory()
    fault = RuntimeError("injected private marker read failure")
    real_get = bpy.types.GeometryNodeTree.get

    def fail_get(group, key, *args):
        """Fail only the private-marker read of the selected native group."""
        if group == candidate and key == group_authority.TRANSACTION_PRIVATE_PROP:
            raise fault
        return real_get(group, key, *args)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(bpy.types.GeometryNodeTree, "get", fail_get)
            with pytest.raises(RuntimeError, match=str(fault)) as caught:
                tx.allocate_working(original=candidate)
        assert caught.value is fault
        assert inventory() == before
        assert group_authority.is_transaction_private(candidate)
        with pytest.raises(CompileError, match="authoritative"):
            tx.allocate_working(original=candidate)
    finally:
        tx.rollback()
        bpy.data.node_groups.remove(candidate)


@pytest.mark.parametrize("unreadable", ["original", "duplicate"])
def test_unreadable_root_owner_id_cannot_resolve_identity(monkeypatch, unreadable):
    """Root identity resolution must not interpret a failed read as missing ownership."""
    from NodeForge.semantic.function_instances import FUNCTION_ROOT_OWNER_ID_PROP, new_root_owner_id

    root = tree("Core unreadable root owner")
    duplicate = tree("Core duplicate root owner")
    root_id = new_root_owner_id()
    root[FUNCTION_ROOT_OWNER_ID_PROP] = root_id
    if unreadable == "duplicate":
        duplicate[FUNCTION_ROOT_OWNER_ID_PROP] = root_id
    target = root if unreadable == "original" else duplicate
    fault = RuntimeError("injected root owner read failure")
    real_get = bpy.types.GeometryNodeTree.get
    before = inventory()

    def fail_get(group, key, *args):
        """Fail only the selected group's durable root owner read."""
        if group == target and key == FUNCTION_ROOT_OWNER_ID_PROP:
            raise fault
        return real_get(group, key, *args)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(bpy.types.GeometryNodeTree, "get", fail_get)
            with pytest.raises(RuntimeError, match=str(fault)) as caught:
                group_backend.resolve_root_group_compilation_identity(root)
        assert caught.value is fault
        assert inventory() == before
        assert root[FUNCTION_ROOT_OWNER_ID_PROP] == root_id
        if unreadable == "duplicate":
            with pytest.raises(CompileError, match="Multiple root node groups"):
                group_backend.resolve_root_group_compilation_identity(root)
            group_authority.mark_transaction_private(duplicate)
        assert group_backend.resolve_root_group_compilation_identity(root).root_owner_id == root_id
    finally:
        bpy.data.node_groups.remove(duplicate)
        bpy.data.node_groups.remove(root)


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


def test_savepoint_and_full_rollback_share_cleanup_order(monkeypatch):
    """A failed partial discard preserves earlier operations for the outer rollback."""
    tx = group_backend.BlenderGroupBuildTransaction()
    calls = []
    first = RuntimeError("external cleanup failed")
    second = RuntimeError("native cleanup failed")
    tx.register_external_cutover(rollback=lambda: calls.append("outer"), commit=lambda: None)
    save = tx.savepoint()
    tx.register_external_cutover(rollback=lambda: calls.append("inner first"), commit=lambda: None)

    def fail_external():
        calls.append("inner last")
        raise first

    def discard(cursor):
        calls.append(("native", cursor))
        return [second] if not tx._closed and "outer" not in calls else []

    tx.register_external_cutover(rollback=fail_external, commit=lambda: None)
    monkeypatch.setattr(tx, "_discard_native_from", discard)
    with pytest.raises(CompileRecoveryError) as caught:
        tx.rollback_to_savepoint(save)
    assert caught.value.primary_error is first
    assert caught.value.cleanup_errors == (second,)
    assert calls == ["inner last", "inner first", ("native", 0)]
    assert not tx._closed
    tx.rollback()
    assert calls[-2:] == ["outer", ("native", 0)]
    assert tx._closed
    assert not tx._external_rollback and not tx._binding_commit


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
    assert caught.value.phase == "original retirement"
    assert consumer.node_tree == working
    assert working.use_fake_user
    assert working.name == "Core retirement"
    assert not group_authority.is_authority_ineligible_group(working)
    assert group_authority.is_authority_ineligible_group(original)
    assert original.name != working.name and not original.use_fake_user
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
    from NodeForge.workflow import compiler
    from NodeForge.blender.direct_composition import materialize_definition_entries
    from NodeForge.blender.function_materializer import FunctionMaterializer, FunctionMaterializationContext
    from NodeForge.semantic.function_instances import FunctionCompilationTrace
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
    from NodeForge.core.nf_types import NFType
    from NodeForge.semantic.callable_contracts import GroupInputContract, GroupOutputContract
    group = tree("Core socket reconciliation")
    (a, b), _ = reconcile_group_interface(
        group, [GroupInputContract("a", "A", NFType.FLOAT, 2.0, True, None),
                GroupInputContract("b", "B", NFType.FLOAT, 3.0, True, None)],
        [GroupOutputContract(0, "Result", NFType.GEOMETRY)],
    )
    ids = a.identifier, b.identifier
    (a, b), _ = reconcile_group_interface(
        group, [GroupInputContract("a", "A", NFType.FLOAT, None, False, None),
                GroupInputContract("b", "B", NFType.INT, 4, True, None)],
        [GroupOutputContract(0, "Result", NFType.GEOMETRY)],
    )
    assert a.identifier == ids[0] and a.default_value == 0.0
    assert b.identifier != ids[1] and b.default_value == 4
    assert not any(item.identifier == ids[1] for item in group.interface.items_tree)


@pytest.mark.parametrize("failure", ["defaults-read", "defaults-write", "declarations-read"])
def test_required_interface_record_failure_discards_candidate(monkeypatch, failure):
    """A failed record operation must not publish a partially described interface."""
    from NodeForge.blender import interface
    from NodeForge.core.compiler_identities import InputDeclarationId
    from NodeForge.core.nf_types import NFType
    from NodeForge.semantic.callable_contracts import GroupInputContract

    original = tree("Core required interface records")
    tx = group_backend.BlenderGroupBuildTransaction()
    backend = group_backend.BlenderGroupBackend(populate_candidate=lambda *args, **kwargs: None)
    declarations = failure == "declarations-read"
    prop = interface.INPUT_DECLARATIONS_PROP if declarations else interface.INPUT_DEFAULTS_PROP

    def contracts(a, b):
        """Build two defaulted inputs with the selected provenance contract."""
        return tuple(GroupInputContract(name, name, NFType.FLOAT, value, True,
                                        InputDeclarationId("test:records", name, 0) if declarations else None)
                     for name, value in (("A", a), ("B", b)))

    try:
        interface.reconcile_group_interface(original, contracts(2.0, 3.0), ())
        before = inventory()
        defaults = interface._get_group_input_defaults(original)
        assert [item["default"] for item in defaults.values()] == [2.0, 3.0]
        fault = RuntimeError("injected interface record failure")
        real_get = bpy.types.GeometryNodeTree.get
        real_set = bpy.types.GeometryNodeTree.__setitem__

        def fail_read(group, key, default=None):
            """Fail while merging the second record into the already-written first."""
            value = real_get(group, key, default)
            if group != original and key == prop and value is not None:
                records = value.get("records", {}) if declarations else value
                if len(records) == 1:
                    raise fault
            return value

        def fail_write(group, key, value):
            """Fail on the completed record set, not the initial empty store."""
            if group != original and key == prop and len(value) == 2:
                raise fault
            real_set(group, key, value)

        def populate(candidate, resources):
            """Reconcile defaults within the existing native publication boundary."""
            interface.reconcile_group_interface(candidate, contracts(4.0, 5.0), ())

        with monkeypatch.context() as patch:
            if failure == "defaults-write":
                patch.setattr(bpy.types.GeometryNodeTree, "__setitem__", fail_write)
            else:
                patch.setattr(bpy.types.GeometryNodeTree, "get", fail_read)
            with pytest.raises(RuntimeError, match="injected interface record failure") as caught:
                backend.publish_candidate(name=original.name, existing_group=original,
                                          build_tx=tx, populate=populate)
        assert caught.value is fault
        assert inventory() == before
        assert interface._get_group_input_defaults(original) == defaults
        assert [item.default_value for item in original.interface.items_tree] == [2.0, 3.0]
    finally:
        tx.rollback()
        bpy.data.node_groups.remove(original)


def test_typed_interface_reconciliation_retains_renamed_declaration():
    """A typed declaration retains its native socket ID across display-label edits."""
    from NodeForge.blender.interface import reconcile_group_interface, _get_group_input_declarations
    from NodeForge.core.compiler_identities import InputDeclarationId
    from NodeForge.core.nf_types import NFType
    from NodeForge.semantic.callable_contracts import GroupInputContract

    group = tree("Core typed declared input")
    origin = InputDeclarationId("test:typed-interface", "size", 0)
    (item,), _ = reconcile_group_interface(
        group, (GroupInputContract("size", "Size", NFType.FLOAT, 2.0, True, origin),), (),
    )
    identifier = item.identifier
    (item,), _ = reconcile_group_interface(
        group, (GroupInputContract("size", "Width", NFType.FLOAT, 5.0, True, origin),), (),
    )
    assert item.identifier == identifier and item.name == "Width" and item.default_value == 5.0
    record = _get_group_input_declarations(group)[origin.stable_key()]
    assert record["display_name"] == "Width" and record["default"] == 5.0


def test_native_root_modes_shared_users_and_recompile():
    """Group-only retains the manual graph, replacement rebuilds ordinary nodes."""
    from NodeForge.workflow import compiler
    original = tree("Core shared native root")
    manual = original.nodes.new("GeometryNodeMeshCube")
    manual.location = (500, 70)
    external = tree("Core shared root caller")
    consumer = call(external, original)
    source = "def entry(size: Float) -> Geometry:\n    return cube(size)\n"
    result = compiler.compile_source_in_tree(source, original, module_context="text:core-modes")
    root = result.published_tree
    assert consumer.node_tree == root
    assert result.outcome == "GROUPS_ONLY"
    manual = next(n for n in root.nodes if n.bl_idname == "GeometryNodeMeshCube")
    assert tuple(manual.location) == (500, 70)
    placed = next(n for n in root.nodes if n.bl_idname == "GeometryNodeGroup")
    assert tuple(placed.location) == (0, 0)
    before = inventory()
    assert compiler.compile_source_in_tree(source, root, module_context="text:core-modes").published_tree == root
    assert inventory() == before
    result = compiler.compile_source_in_tree(source + "\na = cube(2)\n", root, module_context="text:core-modes")
    root = result.published_tree
    assert result.outcome == "ROOT_REPLACEMENT" and consumer.node_tree == root
    assert len(root.nodes) == 2
    assert sum(n.bl_idname == "GeometryNodeGroup" for n in root.nodes) == 1


def test_native_root_failure_after_working_children_preserves_originals(monkeypatch):
    """No remap can occur on a late physical construction exception."""
    from NodeForge.workflow import compiler
    from NodeForge.blender import direct_composition
    from NodeForge.workflow.root_update import RootUpdateError
    root = tree("Core root clean physical failure")
    root.nodes.new("GeometryNodeMeshCube")
    origin = "text:core-root-clean-failure"
    source = "def preview(size: Float) -> Geometry:\n    return cube(size)\na = cube(1)\n"
    root = compiler.compile_source_in_tree(source, root, module_context=origin).published_tree
    preview = next(n.node_tree for n in root.nodes if n.bl_idname == "GeometryNodeGroup")
    before = inventory()
    old_nodes = tuple(n.as_pointer() for n in root.nodes)
    old = direct_composition.create_definition_entries
    def fail(*args, **kwargs):
        assert args[0] != root
        assert args[1][0] != preview
        assert tuple(n.as_pointer() for n in root.nodes) == old_nodes
        old(*args, **kwargs)
        raise RuntimeError("late placement failure")
    monkeypatch.setattr(root_update, "create_definition_entries", fail)
    with pytest.raises(RootUpdateError, match="late placement failure") as caught:
        compiler.compile_source_in_tree(source.replace("cube(size)", "cube(size * 2.0)"), root, module_context=origin)
    assert not caught.value.may_have_mutated
    assert inventory() == before
    assert tuple(n.as_pointer() for n in root.nodes) == old_nodes


def test_native_root_preserves_direct_passthrough_interface():
    """Native root copy preserves structural-only links and interface IDs."""
    from NodeForge.workflow import compiler
    root = tree("Core native direct pass through")
    ins = root.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    outs = root.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    ids = ins.identifier, outs.identifier
    entry, outlet = root.nodes.new("NodeGroupInput"), root.nodes.new("NodeGroupOutput")
    root.links.new(entry.outputs[ids[0]], outlet.inputs[ids[1]])
    root = compiler.compile_source_in_tree("a = cube(2)", root).published_tree
    assert len(root.links) == 1
    edge = root.links[0]
    assert edge.from_socket.identifier == ids[0] and edge.to_socket.identifier == ids[1]


def test_integrated_equivalent_native_group_cycle(monkeypatch):
    """Prepared acyclicity alone does not prove a reused manually edited graph safe."""
    from NodeForge.workflow import compiler
    from NodeForge.workflow.root_update import RootUpdateError
    root = tree("Core integrated cycle root")
    origin = "text:core-integrated-cycle"
    source = "def entry(size: Float) -> Geometry:\n    return cube(size)\n"
    tx = group_backend.BlenderGroupBuildTransaction()
    entry, = materialize_entries(source, origin, tx)
    tx.commit()
    call(entry, root)
    before = inventory()
    def fail(*args):
        pytest.fail("cycle reached a real remap")
    monkeypatch.setattr(group_backend.BlenderGroupBuildTransaction, "_remap_native", fail)
    with pytest.raises(RootUpdateError, match="Projected native.*cycle") as caught:
        compiler.compile_source_in_tree(source + "\nx = entry(1.0)", root, module_context=origin)
    assert not caught.value.may_have_mutated
    assert inventory() == before and not root.nodes


def test_native_root_and_child_registered_resources(tmp_path, monkeypatch):
    """Generated extension resources belong to the same root-and-child attempt."""
    from NodeForge.workflow import compiler
    from NodeForge.environment import packages
    from NodeForge.blender import direct_composition
    from NodeForge.blender.generated_resources import read_group_manifest
    from NodeForge.workflow.root_update import RootUpdateError
    from test_extension_dynamic_results import _write_package
    _write_package(tmp_path / "package")
    packages.install_package_directory(tmp_path / "package")
    source = """from packages import dynamic
def entry(v: Float) -> Float:
    r = foo(v)
    return r.double
r = foo(1.0)
a = r.double
"""
    origin = "text:core-root-and-child-resource"
    root = tree("Core extension root and child")
    root = compiler.compile_source_in_tree(source, root, module_context=origin).published_tree
    child = next(n.node_tree for n in root.nodes if n.bl_idname == "GeometryNodeGroup")
    assert len(read_group_manifest(root)["resources"]) == 1
    assert len(read_group_manifest(child)["resources"]) == 1
    before = inventory(), {m.as_pointer() for m in bpy.data.meshes}
    old_place = direct_composition.create_definition_entries
    def fail(*args, **kwargs):
        old_place(*args, **kwargs)
        raise RuntimeError("failure after physical extension builds")
    monkeypatch.setattr(root_update, "create_definition_entries", fail)
    with pytest.raises(RootUpdateError, match="failure after physical extension builds") as caught:
        compiler.compile_source_in_tree(source.replace("foo(v)", "foo(v * 2.0)"), root, module_context=origin)
    assert not caught.value.may_have_mutated
    assert (inventory(), {m.as_pointer() for m in bpy.data.meshes}) == before


def test_all_remapped_roots_are_authoritative_even_if_first_retirement_fails(monkeypatch):
    """Real remaps finish; a retirement failure cannot make active roots private."""
    from NodeForge.workflow import compiler
    from NodeForge.workflow.root_update import RootUpdateError
    from NodeForge.blender.group_authority import validate_base_target

    root = tree("Core retirement actual root")
    origin = "text:core-retirement-actual"
    source = "def shape() -> Geometry:\n    return cube(1)\nresult = shape()\n"
    root = compiler.compile_source_in_tree(source, root, module_context=origin).published_tree
    child = next(node.node_tree for node in root.nodes if node.bl_idname == "GeometryNodeGroup")
    root_name, child_name = root.name, child.name
    caller = tree("Core retirement actual caller")
    consumer = call(caller, root)
    external_child = call(caller, child)
    error = RuntimeError("first original retirement")

    def fail(self, row):
        raise error

    with monkeypatch.context() as patch:
        patch.setattr(group_backend.BlenderGroupBuildTransaction, "_retire_native_original", fail)
        with pytest.raises(RootUpdateError, match="first original retirement") as caught:
            compiler.compile_source_in_tree(source.replace("cube(1)", "cube(2)"),
                                            root, module_context=origin)
    assert caught.value.may_have_mutated
    recovery = caught.value.__cause__
    assert recovery.primary_error is error
    assert recovery.phase == "original retirement"
    assert set(recovery.completed) == {root_name, child_name} and not recovery.pending
    new_root, new_child = consumer.node_tree, external_child.node_tree
    assert new_root.name == root_name and new_child.name == child_name
    assert not group_authority.is_authority_ineligible_group(new_root)
    assert not group_authority.is_authority_ineligible_group(new_child)
    assert group_authority.is_authority_ineligible_group(root)
    assert group_authority.is_authority_ineligible_group(child)
    validate_base_target(new_root)
    final = compiler.compile_source_in_tree(source.replace("cube(1)", "cube(3)"),
                                           new_root, module_context=origin).published_tree
    assert consumer.node_tree == final
    assert final.name == root_name
    assert next(n.node_tree for n in final.nodes if n.bl_idname == "GeometryNodeGroup") == external_child.node_tree
