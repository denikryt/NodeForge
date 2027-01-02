"""Root rollback retains only obligations for live or recoverable graph state."""

import bpy
import pytest

from NodeForge.workflow import compiler
from NodeForge.blender import group_backend as backend, raw_nodes as raw
from NodeForge.blender import root_candidate
from NodeForge.workflow import root_update
from NodeForge.blender.interface import _interface_signature
from NodeForge.blender.group_authority import mark_transaction_private
from NodeForge.core.errors import CompileError
from test_native_collection_copy import trees, _links


_SOURCE = 'def shared() -> Geometry:\n    return cube(1)\na = shared()\n'


def _compile(tree, source=_SOURCE):
    return compiler.compile_source_in_tree(source, tree, module_context='test:root-rollback-journal')


def _snapshot(tree, *, interface_ids=True):
    def value(socket):
        v = getattr(socket, 'default_value', None)
        if v is None or isinstance(v, (str, int, float, bool, bpy.types.ID)):
            return v
        return tuple(v)
    def sockets(node):
        return tuple(tuple((s.name, s.bl_idname, s.hide, value(s)) for s in side)
                     for side in (node.inputs, node.outputs))
    return (sorted((n.name, n.bl_idname, sockets(n)) for n in tree.nodes),
            _links(tree), tuple(row if interface_ids else row[:2] + row[3:]
                          for row in _interface_signature(tree)))


def _inventory():
    return {g.as_pointer(): g.users for g in bpy.data.node_groups}


def test_two_distinct_nested_children_late_failure(trees, monkeypatch):
    tree = trees('Two distinct children')
    tree.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    output = tree.nodes.new('NodeGroupOutput')
    source = 'def first() -> Geometry:\n    return cube(1)\ndef second() -> Geometry:\n    return cube(2)\na = first()\nb = second()\n'
    tree = _compile(tree, source).published_tree
    output = next(n for n in tree.nodes if n.bl_idname == "NodeGroupOutput")
    children = [n for n in tree.nodes if n.bl_idname == 'GeometryNodeGroup']
    assert len(children) == 2 and children[0].node_tree != children[1].node_tree
    index = tree.nodes.new('GeometryNodeIndexSwitch')
    index.data_type = 'GEOMETRY'
    index.index_switch_items.new()
    index.index_switch_items.remove(index.index_switch_items[0])
    tree.links.new(children[0].outputs[0], index.inputs[1])
    tree.links.new(children[1].outputs[0], index.inputs[2])
    tree.links.new(index.outputs[0], output.inputs[0])
    child_groups = [n.node_tree for n in children]
    before, inventory = _snapshot(tree), _inventory()
    states = [_snapshot(group, interface_ids=False) for group in child_groups]
    def fail(*args, **kwargs):
        raise RuntimeError('injected two-child late failure')
    monkeypatch.setattr(root_update, 'reconcile_working_root', fail)
    with pytest.raises(root_update.RootUpdateError, match='injected two-child late failure') as error:
        _compile(tree, source.replace('cube(1)', 'cube(5)').replace('cube(2)', 'cube(6)'))
    assert str(error.value) == 'injected two-child late failure'
    assert _snapshot(tree) == before and _inventory() == inventory
    assert [_snapshot(group, interface_ids=False) for group in child_groups] == states
