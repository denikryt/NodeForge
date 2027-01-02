"""Final working-root INPUT native schema tests before publisher integration."""

import bpy
import pytest

from NodeForge.blender.ir_lowering import BlenderIRLoweringContext, RootInputEndpoint, lower_body
from NodeForge.blender.root_inputs import reconcile_root_inputs, bind_root_inputs, verify_root_input_schema
from NodeForge.core.errors import CompileError
from NodeForge.tests.unit.test_root_input_semantics import _prepare, _prepare_module


def _inputs(tree):
    """Read native INPUT identifiers and names in actual order."""
    return [(item.name, item.identifier, item.socket_type) for item in tree.interface.items_tree
            if item.item_type == "SOCKET" and item.in_out == "INPUT"]


def test_working_root_reuses_primary_and_matching_socket_ids():
    """Retain compatible native IDs including renamed primary, remove obsolete duplicates."""
    original = bpy.data.node_groups.new("InputSchema", "GeometryNodeTree")
    working = None
    try:
        geo = original.interface.new_socket(name="Mesh", in_out="INPUT", socket_type="NodeSocketGeometry")
        size = original.interface.new_socket(name="Size", in_out="INPUT", socket_type="NodeSocketFloat")
        other = original.interface.new_socket(name="Size", in_out="INPUT", socket_type="NodeSocketInt")
        original.interface.new_socket(name="Secondary", in_out="INPUT", socket_type="NodeSocketGeometry")
        panel = original.interface.new_panel("Unchanged")
        original.interface.move_to_parent(size, panel, 0)
        original.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        # Panel movement changes the physical INPUT order; primary remains first.
        original.nodes.new("NodeGroupInput")
        old = _inputs(original)
        working = original.copy()
        body = _prepare('g=input(Geometry)\ns=input(2.5,name="Size")\nc=input(True)').body
        plan = reconcile_root_inputs(working, body)
        assert [name for name, _, _ in _inputs(working)] == ["Mesh", "Size", "c"]
        assert _inputs(working)[0][1] == geo.identifier
        assert _inputs(working)[1][1] == size.identifier
        assert other.identifier in plan.removed_ids
        assert _inputs(original) == old
        endpoint = RootInputEndpoint(next(node for node in working.nodes if node.bl_idname == "NodeGroupInput"))
        values = bind_root_inputs(working, plan, endpoint)
        result = lower_body(BlenderIRLoweringContext(working, {}, root_input_endpoint=endpoint), body, values)
        assert len(values) == 3
        verify_root_input_schema(working, plan)
        assert result.runtime_bindings
    finally:
        if working is not None:
            bpy.data.node_groups.remove(working)
        bpy.data.node_groups.remove(original)


def test_new_geometry_first_and_removed_native_ids_not_reused():
    """A secondary Geometry is not the requested primary, even if named Geometry."""
    tree = bpy.data.node_groups.new("InputSchemaMissingPrimary", "GeometryNodeTree")
    try:
        old = tree.interface.new_socket(name="Size", in_out="INPUT", socket_type="NodeSocketInt")
        secondary = tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ids = {old.identifier, secondary.identifier}
        plan = reconcile_root_inputs(tree, _prepare('g=input(Geometry)\ns=input(2.0,name="Size")').body)
        assert [n for n,_,_ in _inputs(tree)] == ["Geometry", "Size"]
        assert not ids & {identifier for _,identifier,_ in _inputs(tree)}
        assert plan.removed_ids == ids
    finally:
        bpy.data.node_groups.remove(tree)


def test_input_default_visibility_and_effective_primary_collision():
    """Reject invalid native configuration without altering the original tree."""
    original = bpy.data.node_groups.new("InputSchemaInvalid", "GeometryNodeTree")
    try:
        original.interface.new_socket(name="Size", in_out="INPUT", socket_type="NodeSocketGeometry")
        v = original.interface.new_socket(name="Hidden", in_out="INPUT", socket_type="NodeSocketFloat")
        v.hide_in_modifier = True
        for source in ['g=input(Geometry)\ns=input(2.0,name="Size")',
                       's=input(1.0,name="Hidden")']:
            working = original.copy()
            try:
                with pytest.raises(CompileError):
                    reconcile_root_inputs(working, _prepare(source).body)
                assert _inputs(original)[0][0] == "Size"
            finally:
                bpy.data.node_groups.remove(working)
    finally:
        bpy.data.node_groups.remove(original)


def test_empty_authoring_and_inactive_schema_are_distinct():
    """Empty bulk authoring clears INPUT; no authoring is a no-op."""
    tree = bpy.data.node_groups.new("InputSchemaEmpty", "GeometryNodeTree")
    try:
        tree.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        old = _inputs(tree)
        assert reconcile_root_inputs(tree, _prepare("a=cube(1)").body) is None
        assert _inputs(tree) == old
        body = _prepare_module("def f():\n    return cube(1)\noutput(f(**input()))")[0].body
        plan = reconcile_root_inputs(tree, body)
        assert plan is not None and not plan.bindings and not _inputs(tree)
    finally:
        bpy.data.node_groups.remove(tree)


def test_native_supported_defaults_and_type_tokens():
    """All configurable types bind to exact native types; defaults round-trip."""
    tree = bpy.data.node_groups.new("InputSchemaTypes", "GeometryNodeTree")
    try:
        src = ('f=input(1.25)\ni=input(10)\nb=input(True)\nv=input(vector(1,2,3))\n'
               's=input("Text")\nc=input(Color)\nr=input(Rotation)\no=input(Object)\nm=input(Material)')
        body = _prepare(src).body
        plan = reconcile_root_inputs(tree, body)
        vals = bind_root_inputs(tree, plan, RootInputEndpoint())
        assert [value.typ for value in vals.values()] == [stmt.typ for stmt in body.statements]
        interface = {item.name: item for item in tree.interface.items_tree if item.item_type == "SOCKET"}
        assert interface['f'].default_value == 1.25
        assert interface['i'].default_value == 10
        assert interface['b'].default_value is True
        assert tuple(interface['v'].default_value) == (1,2,3)
        assert interface['s'].default_value == 'Text'
        assert interface['o'].default_value is None
        assert interface['m'].default_value is None
        assert len(tree.nodes) == 1
        verify_root_input_schema(tree, plan)
    finally:
        bpy.data.node_groups.remove(tree)


def test_raw_reads_use_final_schema_and_removed_ids_fail():
    """Name and position select the same final item, never an obsolete ID."""
    tree = bpy.data.node_groups.new("InputSchemaRaw", "GeometryNodeTree")
    try:
        old_id = tree.interface.new_socket(name="Size", in_out="INPUT", socket_type="NodeSocketInt").identifier
        source = ('s=input(2.0,name="Size")\n'
                  'a=node("NodeGroupInput", output="Size", typ=Float)\n'
                  'b=node("NodeGroupInput", output=0, typ=Float)')
        body = _prepare(source).body
        plan = reconcile_root_inputs(tree, body)
        endpoint = RootInputEndpoint()
        values = bind_root_inputs(tree, plan, endpoint)
        context = BlenderIRLoweringContext(tree, {}, root_input_endpoint=endpoint)
        result = lower_body(context, body, values)
        assert result.runtime_bindings[body.statements[1].binding_id].socket == result.runtime_bindings[body.statements[2].binding_id].socket
        invalid = _prepare(f'a=node("NodeGroupInput", output=ID({old_id!r}), typ=Int)').body
        with pytest.raises(CompileError):
            lower_body(context, invalid, {})
        assert len(tree.nodes) == 1
    finally:
        bpy.data.node_groups.remove(tree)


def test_retained_typed_no_default_keeps_native_default():
    """No authored default is distinct from a declared new zero default."""
    tree = bpy.data.node_groups.new("InputSchemaNativeDefault", "GeometryNodeTree")
    try:
        x = tree.interface.new_socket(name="x", in_out="INPUT", socket_type="NodeSocketFloat")
        x.default_value = 7.25
        identifier = x.identifier
        reconcile_root_inputs(tree, _prepare("x=input(Float)").body)
        assert _inputs(tree) == [("x", identifier, "NodeSocketFloat")]
        [x] = [item for item in tree.interface.items_tree
               if item.item_type == "SOCKET" and item.in_out == "INPUT"]
        assert x.default_value == 7.25
        x.min_value = 0
        x.max_value = 10
        with pytest.raises(CompileError, match="bounds"):
            reconcile_root_inputs(tree, _prepare("x=input(12.0)").body)
    finally:
        bpy.data.node_groups.remove(tree)
