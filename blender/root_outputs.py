"""Reconcile and wire the authored OUTPUT direction on a private working root."""

from collections import Counter
from dataclasses import dataclass

from ..core.errors import CompileError
from ..core.nf_types import NFType
from ..semantic.ir import IROutput
from ..core.result_keys import validate_named_result_key
from .socket_types import validate_runtime_value_socket
from .values import Value, AbsentOperand
from .input_delivery import deliver_input


def _outputs(tree):
    """Return interface OUTPUT items in native interface order."""
    return tuple(item for item in tree.interface.items_tree
                 if item.item_type == "SOCKET" and item.in_out == "OUTPUT")


def _untouched_signature(tree):
    """Capture the relative INPUT/panel structure of this working interface."""
    from .root_update import _interface_signature

    return tuple((record, item.as_pointer(), item.parent.as_pointer() if item.parent else None)
                 for item, record in zip(tree.interface.items_tree, _interface_signature(tree))
                 if item.item_type != "SOCKET" or item.in_out != "OUTPUT")


def _endpoints(tree):
    """Return every physical Group Output, including inactive endpoints."""
    return tuple(node for node in tree.nodes if node.bl_idname == "NodeGroupOutput")


@dataclass(frozen=True)
class RootOutputPlan:
    """Realized native destination identities and invariant working structure."""

    destinations: tuple[tuple[str, str], ...]
    active: object
    endpoints: tuple
    untouched: tuple


def reconcile_root_outputs(tree, body):
    """Realize the ordered root OUTPUT schema without touching other directions."""
    labels = tuple(statement.name for statement in body.statements if isinstance(statement, IROutput))
    if not labels:
        return None
    try:
        for label in labels:
            validate_named_result_key(label)
    except ValueError as error:
        raise CompileError(f"output(): {error}") from error
    if len(labels) != len(set(labels)):
        raise CompileError("output(): duplicate output label")
    endpoints = _endpoints(tree)
    active = tuple(node for node in endpoints if node.is_active_output)
    if endpoints and len(active) != 1:
        raise CompileError("output(): expected exactly one active Group Output")
    untouched = _untouched_signature(tree)
    previous = _outputs(tree)
    retained = {}
    for name in labels:
        matches = tuple(item for item in previous if item.name == name
                        and item.socket_type == "NodeSocketGeometry")
        if len(matches) == 1:
            retained[name] = matches[0].identifier
    # Never use obsolete native identifiers or accidentally preserve old links.
    for edge in tuple(tree.links):
        if edge.to_node.bl_idname == "NodeGroupOutput":
            tree.links.remove(edge)
    for item in previous:
        if item.identifier not in retained.values():
            tree.interface.remove(item)
    destinations = []
    for position, label in enumerate(labels):
        item = next((item for item in _outputs(tree)
                     if item.identifier == retained.get(label)), None)
        if item is None:
            item = tree.interface.new_socket(name=label, in_out="OUTPUT",
                                             socket_type="NodeSocketGeometry")
        tree.interface.move_to_parent(item, None, position)
        destinations.append((label, item.identifier))
    if not endpoints:
        node = tree.nodes.new("NodeGroupOutput")
        node.is_active_output = True
        node.location = (max((other.location.x + other.width for other in tree.nodes
                              if other != node), default=0) + 80, 0)
        endpoints = (node,)
    else:
        node = active[0]
    plan = RootOutputPlan(tuple(destinations), node, endpoints, untouched)
    verify_root_output_schema(tree, plan)
    return plan


def verify_root_output_schema(tree, plan):
    """Require the exact declared schema and unchanged INPUT/panel structure."""
    items = _outputs(tree)
    actual = tuple((item.name, item.identifier) for item in items)
    if actual != plan.destinations or any(item.socket_type != "NodeSocketGeometry"
                                         or (item.parent and item.parent.parent is not None)
                                         for item in items):
        raise CompileError("output(): native OUTPUT schema does not match declarations")
    if _untouched_signature(tree) != plan.untouched:
        raise CompileError("output(): changed the existing INPUT or panel interface")
    if _endpoints(tree) != plan.endpoints or tuple(node for node in _endpoints(tree)
                                                  if node.is_active_output) != (plan.active,):
        raise CompileError("output(): Group Output endpoint identity or activation changed")


def _source(tree, name, value):
    """Require a live, available Geometry producer in this exact working tree."""
    if isinstance(value, AbsentOperand) and value.typ is NFType.GEOMETRY:
        value.bind_group(tree)
        return value
    if not isinstance(value, Value) or value.typ is not NFType.GEOMETRY:
        raise CompileError(f"output({name!r}): expected a physical Geometry value")
    socket = validate_runtime_value_socket(value.socket, NFType.GEOMETRY, tree,
                                           context=f"output({name!r})")
    if (socket not in tuple(socket.node.outputs) or not socket.enabled
            or socket.is_unavailable):
        raise CompileError(f"output({name!r}): Geometry source is unavailable")
    return socket


def _output_sources(tree, plan, values):
    """Match ordered declarations to their validated physical Geometry sources."""
    values = tuple(values)
    if tuple(name for name, _ in values) != tuple(name for name, _ in plan.destinations):
        raise CompileError("output(): lowered outputs do not match declarations")
    return tuple((identifier, _source(tree, name, value))
                 for (_, identifier), (name, value) in zip(plan.destinations, values))


def bind_root_outputs(tree, plan, values):
    """Wire each declared source to the unique active destination without conversion."""
    verify_root_output_schema(tree, plan)
    values = tuple(values)
    pairs = []
    for identifier, source in _output_sources(tree, plan, values):
        matches = tuple(socket for socket in plan.active.inputs if socket.identifier == identifier
                        and socket.bl_idname == "NodeSocketGeometry")
        if len(matches) != 1:
            raise CompileError("output(): missing or ambiguous destination socket")
        pairs.append((source, matches[0]))
    for edge in tuple(tree.links):
        if edge.to_node.bl_idname == "NodeGroupOutput":
            tree.links.remove(edge)
    for source, destination in pairs:
        if isinstance(source, AbsentOperand):
            deliver_input(tree, destination, source, context="root output")
        else:
            tree.links.new(source, destination)
    verify_root_outputs(tree, plan, values)


def verify_root_outputs(tree, plan, values):
    """Verify exact active wiring and absence of every other Group Output edge."""
    verify_root_output_schema(tree, plan)
    expected = Counter((identifier, source.as_pointer())
                       for identifier, source in _output_sources(tree, plan, values)
                       if not isinstance(source, AbsentOperand))
    links = tuple(edge for edge in tree.links if edge.to_node.bl_idname == "NodeGroupOutput")
    if (any(edge.to_node != plan.active or not edge.is_valid or edge.is_muted for edge in links)
            or Counter((edge.to_socket.identifier, edge.from_socket.as_pointer())
                       for edge in links) != expected):
        raise CompileError("output(): native Group Output links do not match declarations")
