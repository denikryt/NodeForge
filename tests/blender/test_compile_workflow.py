"""Exercise preparation, target provisioning, and publication against Blender RNA."""
from types import SimpleNamespace

import bpy
import pytest

from NodeForge.workflow import compiler
from NodeForge.workflow import compile_workflow as wf
from NodeForge.workflow.root_update import RootUpdateError
from NodeForge.workflow.source_workflow import capture_editor_source
from NodeForge.core.compiler_identities import TEXT_MODULE_CONTEXT_PROP
from NodeForge.core.errors import CompileError


@pytest.fixture
def invocation():
    """Create a selected mesh and unsaved Text with no initial modifiers."""
    obj = bpy.data.objects.new('Workflow mesh', bpy.data.meshes.new('Workflow mesh'))
    bpy.context.collection.objects.link(obj)
    old_active = bpy.context.view_layer.objects.active
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    text = bpy.data.texts.new('Workflow script')
    text.write('x = cube(1)')
    context = SimpleNamespace(space_data=SimpleNamespace(type='TEXT_EDITOR', text=text),
                              view_layer=bpy.context.view_layer)
    try:
        yield obj, text, context
    finally:
        bpy.data.texts.remove(text)
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.context.view_layer.objects.active = old_active


def test_prepare_before_provision_and_recompile(invocation, monkeypatch):
    """A fresh target is provisioned once and its logical root reused on recompile."""
    obj, text, context = invocation
    calls = []
    original_prepare = compiler.prepare_direct_source
    original_publish = compiler.publish_prepared_source
    def prepare(*args, **kwargs):
        """Record exact non-mutating preparation."""
        calls.append('prepare')
        assert not obj.modifiers and TEXT_MODULE_CONTEXT_PROP not in text
        return original_prepare(*args, **kwargs)
    def publish(attempt, target):
        """Publication sees the exact scaffold and durable Text identity."""
        calls.append('publish')
        assert obj.modifiers.active.node_group == target
        assert len(target.links) == 1
        assert TEXT_MODULE_CONTEXT_PROP in text
        return original_publish(attempt, target)
    monkeypatch.setattr(compiler, 'prepare_direct_source', prepare)
    monkeypatch.setattr(compiler, 'publish_prepared_source', publish)
    outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert outcome.error is None and outcome.result is not None
    assert outcome.exception is None
    assert calls == ['prepare', 'publish']
    modifier = obj.modifiers.active
    root = outcome.result.published_tree
    assert modifier.node_group == root
    root_name = root.name
    monkeypatch.setattr(compiler, 'prepare_direct_source', original_prepare)
    monkeypatch.setattr(compiler, 'publish_prepared_source', original_publish)
    text.clear()
    text.write('x = cube(2)\ny = cube(3)')
    result = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert result.error is None
    assert len(obj.modifiers) == 1 and obj.modifiers.active == modifier
    assert modifier.node_group == result.result.published_tree
    assert result.result.published_tree.name == root_name


def test_authored_output_on_provisioned_target_and_recompile(invocation):
    """Compile authored outputs from Text into a new modifier and then replace them."""
    obj, text, context = invocation
    text.clear()
    text.write('output(cube(1))')
    outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert outcome.error is None and outcome.result is not None
    root = outcome.result.published_tree
    modifier = obj.modifiers.active
    assert modifier.node_group == root
    assert [item.name for item in root.interface.items_tree
            if item.item_type == 'SOCKET' and item.in_out == 'OUTPUT'] == ['Geometry']
    assert len(root.links) == 1
    assert root.links[0].from_node.bl_idname == 'GeometryNodeMeshCube'
    text.clear()
    text.write('a = cube(2)\nb = cube(3)\noutput(a, b)')
    outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert outcome.error is None and outcome.result is not None
    root = outcome.result.published_tree
    assert len(obj.modifiers) == 1 and modifier.node_group == root
    assert [item.name for item in root.interface.items_tree
            if item.item_type == 'SOCKET' and item.in_out == 'OUTPUT'] == ['a', 'b']
    assert len(root.links) == 2
    assert all(link.from_node.bl_idname == 'GeometryNodeMeshCube' and
               link.to_node.bl_idname == 'NodeGroupOutput' for link in root.links)


def test_semantic_error_does_not_provision_or_write_identity(invocation):
    """Preparation rejects an invalid module with no durable changes."""
    obj, text, context = invocation
    text.clear()
    text.write('x = unknown_function()')
    before = {tree.as_pointer() for tree in bpy.data.node_groups}
    outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert outcome.error and not outcome.may_have_mutated
    assert isinstance(outcome.exception, CompileError)
    assert outcome.exception.__traceback__ is not None
    assert not obj.modifiers and TEXT_MODULE_CONTEXT_PROP not in text
    assert {tree.as_pointer() for tree in bpy.data.node_groups} == before


def test_active_modifier_policy_and_shared_tree(invocation):
    """Resolve active GN only; shared trees retain their native user relationships."""
    obj, text, context = invocation
    a, b = [obj.modifiers.new(name, 'NODES') for name in ('A', 'B')]
    root = bpy.data.node_groups.new('Workflow shared', 'GeometryNodeTree')
    other = bpy.data.node_groups.new('Workflow other', 'GeometryNodeTree')
    a.node_group = root
    b.node_group = other
    bevel = obj.modifiers.new('Bevel', 'BEVEL')
    try:
        obj.modifiers.active = bevel
        with pytest.raises(CompileError, match='Activate'):
            wf.resolve_compile_target(context)
        obj.modifiers.active = b
        assert wf.resolve_compile_target(context).tree == other
        b.node_group = root
        assert wf.resolve_compile_target(context).tree == root
        outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
        assert outcome.error is None
        assert a.node_group == b.node_group == outcome.result.published_tree
        assert list(obj.modifiers) == [a, b, bevel] and obj.modifiers.active == b
        assert other.name in bpy.data.node_groups
    finally:
        bpy.data.node_groups.remove(other)


def test_empty_modifier_is_reused(invocation):
    """An active empty GN modifier receives a new group instead of a second modifier."""
    obj, text, context = invocation
    mod = obj.modifiers.new('Existing', 'NODES')
    obj.modifiers.active = mod
    tree = wf.provision_target(wf.resolve_compile_target(context))
    assert len(obj.modifiers) == 1 and mod.node_group == tree
    assert len(tree.links) == 1 and tree.is_modifier


@pytest.mark.parametrize('dirty', [False, True])
@pytest.mark.parametrize('existing', [False, True])
def test_graph_failure_retains_only_needed_state(invocation, monkeypatch, dirty, existing):
    """Clean failure restores tentative identity; dirty failure retains it for Undo."""
    obj, text, context = invocation
    if existing:
        wf.provision_target(wf.resolve_compile_target(context))
    error = RootUpdateError('injected graph failure', may_have_mutated=dirty)
    def fail(*_args):
        """Report Core's structured incomplete-publication status."""
        raise error
    monkeypatch.setattr(compiler, 'publish_prepared_source', fail)
    outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert outcome.error == 'injected graph failure'
    assert outcome.exception is error and error.__traceback__ is not None
    assert outcome.may_have_mutated == (dirty or not existing)
    assert len(obj.modifiers) == 1 and len(obj.modifiers.active.node_group.links) == 1
    assert (TEXT_MODULE_CONTEXT_PROP in text) == dirty


def test_incomplete_provision_cleans_attempt_only(invocation, monkeypatch):
    """Scaffold allocation failure leaves the original active modifier intact."""
    obj, text, context = invocation
    bevel = obj.modifiers.new('Bevel', 'BEVEL')
    obj.modifiers.active = bevel
    before = {tree.as_pointer() for tree in bpy.data.node_groups}
    def fail(_tree):
        """Fail after tree allocation but before full scaffold construction."""
        raise RuntimeError('injected scaffold failure')
    monkeypatch.setattr(wf, '_populate_scaffold', fail)
    outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert outcome.error and not outcome.may_have_mutated
    assert isinstance(outcome.exception, wf._ProvisionError)
    assert outcome.exception.__traceback__ is not None
    assert list(obj.modifiers) == [bevel] and obj.modifiers.active == bevel
    assert {tree.as_pointer() for tree in bpy.data.node_groups} == before
    assert TEXT_MODULE_CONTEXT_PROP not in text


def test_explicit_base_and_nested_rejection(invocation):
    """Pinned GN targeting ignores the selected object and rejects nested editing."""
    obj, _text, context = invocation
    root = bpy.data.node_groups.new('Workflow pinned', 'GeometryNodeTree')
    nested = bpy.data.node_groups.new('Workflow nested', 'GeometryNodeTree')
    try:
        context.space_data = SimpleNamespace(type='NODE_EDITOR', tree_type='GeometryNodeTree',
                                             node_tree=root, edit_tree=root)
        assert wf.resolve_compile_target(context).tree == root
        assert not obj.modifiers
        context.space_data.edit_tree = nested
        with pytest.raises(CompileError, match='base Geometry Nodes tree'):
            wf.resolve_compile_target(context)
    finally:
        bpy.data.node_groups.remove(root)
        bpy.data.node_groups.remove(nested)


def test_target_requires_active_selected_supported_object(invocation):
    """Missing, deselected, unsupported and non-Object-Mode targets fail read-only."""
    obj, text, context = invocation
    layer = context.view_layer
    obj.select_set(False)
    with pytest.raises(CompileError, match='Select an active'):
        wf.resolve_compile_target(context)
    obj.select_set(True)
    layer.objects.active = None
    with pytest.raises(CompileError, match='Select an active'):
        wf.resolve_compile_target(context)
    camera = bpy.data.objects.new('Workflow camera', bpy.data.cameras.new('Workflow camera'))
    bpy.context.collection.objects.link(camera)
    try:
        camera.select_set(True)
        layer.objects.active = camera
        with pytest.raises(CompileError, match='do not support'):
            wf.resolve_compile_target(context)
        assert not camera.modifiers
    finally:
        bpy.data.objects.remove(camera, do_unlink=True)
    layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    try:
        with pytest.raises(CompileError, match='Object Mode'):
            wf.resolve_compile_target(context)
    finally:
        bpy.ops.object.mode_set(mode='OBJECT')
    assert not obj.modifiers


def test_supported_curve_target(invocation):
    """A non-mesh supported object uses the same ordinary target service."""
    _obj, text, context = invocation
    data = bpy.data.curves.new('Workflow curve', 'CURVE')
    curve = bpy.data.objects.new('Workflow curve', data)
    bpy.context.collection.objects.link(curve)
    try:
        curve.select_set(True)
        context.view_layer.objects.active = curve
        outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
        assert outcome.error is None
        assert curve.modifiers.active.node_group == outcome.result.published_tree
    finally:
        bpy.data.objects.remove(curve, do_unlink=True)
        bpy.data.curves.remove(data)


def test_shared_external_users_follow_native_publication(invocation):
    """Other objects and external Group Nodes follow the same logical root."""
    obj, text, context = invocation
    root = wf.provision_target(wf.resolve_compile_target(context))
    other = bpy.data.objects.new('Shared object', bpy.data.meshes.new('Shared mesh'))
    bpy.context.collection.objects.link(other)
    other_mod = other.modifiers.new('Shared modifier', 'NODES')
    other_mod.node_group = root
    external = bpy.data.node_groups.new('External graph', 'GeometryNodeTree')
    node = external.nodes.new('GeometryNodeGroup')
    node.node_tree = root
    try:
        result = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
        assert result.error is None
        live = result.result.published_tree
        assert other_mod.node_group == node.node_tree == obj.modifiers.active.node_group == live
    finally:
        bpy.data.objects.remove(other, do_unlink=True)
        bpy.data.node_groups.remove(external)


def test_assignment_failure_removes_attempt_tree_and_preserves_empty_modifier(invocation):
    """A failed attachment restores the exact existing modifier's prior null binding."""
    obj, text, context = invocation
    modifier = obj.modifiers.new('Existing', 'NODES')
    obj.modifiers.active = modifier
    before = {tree.as_pointer() for tree in bpy.data.node_groups}

    class BrokenAssignment:
        """Inject a failure after assigning the real RNA modifier."""
        @property
        def node_group(self):
            """Read the real modifier binding."""
            return modifier.node_group

        @node_group.setter
        def node_group(self, value):
            """Fail the forward assignment, but permit rollback to the null binding."""
            modifier.node_group = value
            if value is not None:
                raise RuntimeError('assignment failure')

    plan = wf.TargetPlan(owner=obj, modifier=BrokenAssignment())
    outcome = wf.compile_to_target(capture_editor_source(context), plan)
    assert 'assignment failure' in outcome.error and not outcome.may_have_mutated
    assert list(obj.modifiers) == [modifier] and modifier.node_group is None
    assert obj.modifiers.active == modifier
    assert {tree.as_pointer() for tree in bpy.data.node_groups} == before
    assert TEXT_MODULE_CONTEXT_PROP not in text


def test_identity_cleanup_failure_retains_undo(invocation, monkeypatch):
    """An incomplete Text metadata cleanup is reported as a dirty operation."""
    from dataclasses import replace
    obj, text, context = invocation
    wf.provision_target(wf.resolve_compile_target(context))

    class BrokenCleanup:
        """Proxy the actual Text while injecting deletion failure."""
        def __contains__(self, key):
            """Check whether actual Text metadata exists."""
            return key in text

        def get(self, key):
            """Read actual Text metadata."""
            return text.get(key)

        def __setitem__(self, key, value):
            """Write actual Text metadata."""
            text[key] = value

        def __delitem__(self, key):
            """Fail metadata cleanup."""
            raise RuntimeError('injected cleanup failure')

    error = RootUpdateError('clean graph failure', may_have_mutated=False)
    def fail(*_args):
        """Simulate a confirmed clean graph failure."""
        raise error

    monkeypatch.setattr(compiler, 'publish_prepared_source', fail)
    source = replace(capture_editor_source(context), text=BrokenCleanup())
    outcome = wf.compile_to_target(source, wf.resolve_compile_target(context))
    assert outcome.may_have_mutated
    assert 'injected cleanup failure' in outcome.error
    assert outcome.exception is error and error.__traceback__ is not None
    assert text[TEXT_MODULE_CONTEXT_PROP] == source.module_context


@pytest.mark.parametrize('root_body', ['', '\nx = cube(2)\n'])
def test_actual_native_discard_failure_requires_undo(invocation, monkeypatch, root_body):
    """A failed real working-ID discard crosses Core and workflow in both modes."""
    from NodeForge.blender import group_backend

    obj, text, context = invocation
    text.from_string('def workflow_discard(x: Float) -> Float:\n    return x + 1\n')
    first = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
    assert first.error is None
    root = first.result.published_tree
    original_group = next(n.node_tree for n in root.nodes if n.bl_idname == 'GeometryNodeGroup')
    original_nodes = {n.as_pointer() for n in original_group.nodes}
    leaked = []
    remove = group_backend._remove_node_group_if_live

    def fail_preflight(self):
        """Reject the fully prepared publication before the first native remap."""
        raise RuntimeError('injected native preflight')

    def fail_one_discard(group, *, failures=None):
        """Make the first actual candidate removal fail while other cleanup continues."""
        if not leaked:
            leaked.append(group)
            failures.append(RuntimeError('injected native discard failure'))
            return False
        return remove(group, failures=failures)

    text.from_string('def workflow_discard(x: Float) -> Float:\n    return x + 2\n' + root_body)
    try:
        with monkeypatch.context() as patch:
            patch.setattr(group_backend.BlenderGroupBuildTransaction, '_native_readiness', fail_preflight)
            patch.setattr(group_backend, '_remove_node_group_if_live', fail_one_discard)
            outcome = wf.compile_to_target(capture_editor_source(context), wf.resolve_compile_target(context))
        assert leaked and outcome.may_have_mutated
        assert 'injected native preflight' in outcome.error
        assert 'injected native discard failure' in outcome.error
        assert obj.modifiers.active.node_group == root
        assert {n.as_pointer() for n in original_group.nodes} == original_nodes
        assert TEXT_MODULE_CONTEXT_PROP in text
    finally:
        for group in leaked:
            bpy.data.node_groups.remove(group, do_unlink=True)
