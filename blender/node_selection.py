"""Finalize ordered selection on a completed working graph."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable

if TYPE_CHECKING:
    from bpy.types import NodeTree, Node


def select_new_nodes(tree: NodeTree, nodes: Iterable[Node]) -> None:
    """Select only newly created nodes, leaving surviving selection on a no-op."""
    ordered = tuple(nodes)
    if not ordered:
        return
    selected = {node.as_pointer() for node in ordered}
    for node in tree.nodes:
        node.select = node.as_pointer() in selected
    tree.nodes.active = ordered[0]
