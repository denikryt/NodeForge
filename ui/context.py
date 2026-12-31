"""Resolve editor trees and selected group nodes for the UI."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bpy.types import Context, NodeTree, GeometryNodeGroup


def _active_gn_tree(context: Context) -> NodeTree | None:
    """Function `_active_gn_tree` used by the NodeForge addon."""
    space = getattr(context, "space_data", None)
    if space and getattr(space, "type", None) == 'NODE_EDITOR':
        tree = getattr(space, "edit_tree", None) or getattr(space, "node_tree", None)
        if tree and getattr(tree, "bl_idname", None) == "GeometryNodeTree":
            return tree
    return None


def _base_gn_tree(context: Context) -> NodeTree | None:
    """Resolve only the base Geometry Nodes tree from the editor, never edit_tree."""
    space = getattr(context, "space_data", None)
    if (space is None or getattr(space, "type", None) != 'NODE_EDITOR'
            or getattr(space, 'tree_type', 'GeometryNodeTree') != 'GeometryNodeTree'):
        return None
    target = getattr(space, "node_tree", None)
    return target if getattr(target, "bl_idname", None) == 'GeometryNodeTree' else None


def _selected_group_node(context: Context) -> GeometryNodeGroup | None:
    """Function `_selected_group_node` used by the NodeForge addon."""
    tree = _active_gn_tree(context)
    if tree is None:
        return None
    node = getattr(tree.nodes, "active", None)
    if node and getattr(node, "select", False) and getattr(node, "bl_idname", "") == "GeometryNodeGroup" and getattr(node, "node_tree", None):
        return node
    selected = [n for n in tree.nodes if getattr(n, "select", False) and getattr(n, "bl_idname", "") == "GeometryNodeGroup" and getattr(n, "node_tree", None)]
    if len(selected) == 1:
        return selected[0]
    return None
