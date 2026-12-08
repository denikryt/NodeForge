"""Finalize ordered selection on a completed working graph."""


def select_new_nodes(tree, nodes):
    """Select only newly created nodes, leaving surviving selection on a no-op."""
    ordered = tuple(nodes)
    if not ordered:
        return
    selected = {node.as_pointer() for node in ordered}
    for node in tree.nodes:
        node.select = node.as_pointer() in selected
    tree.nodes.active = ordered[0]
