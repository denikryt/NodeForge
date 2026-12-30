"""Realize the complete authored INPUT interface in an attempt-owned native root."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, cast

if TYPE_CHECKING:
    from .ir_lowering import RootInputEndpoint
    from bpy.types import NodeTree, NodeSocket, NodeGroupInput, NodeGroupOutput, NodeTreeInterfaceSocket

from dataclasses import dataclass

from ..core.compiler_identities import BindingId
from ..semantic.ir import IRBody
from .input_delivery import _WritableDefaultSocket
from .interface import _is_socket_item, _new_interface_socket, _tree_interface
from .socket_types import node_inputs, node_outputs
from ..core.errors import CompileError
from ..core.nf_types import NFType
from ..core.value_defaults import canonicalize_group_input_default
from ..semantic.ir import IRInputDeclaration
from ..semantic.root_inputs import CONFIGURABLE_INPUT_TYPES
from ..core.result_keys import validate_named_result_key
from .interface import _set_socket_default, _is_root_interface_item, _interface_signature
from .socket_types import socket_type_for_nf_type, validate_runtime_value_socket
from .values import Value, make_value

from .constant_nodes import _new_node


def _inputs(tree: NodeTree) -> tuple[NodeTreeInterfaceSocket, ...]:
    """Return the actual native INPUT projection in interface order."""
    return tuple(item for item in _tree_interface(tree).items_tree
                 if _is_socket_item(item) and item.in_out == "INPUT")


def _signature(tree: NodeTree, *, inputs: bool, include_outputs: bool = True) -> tuple[tuple[object, ...], ...]:
    """Capture only interface contract metadata of this private working tree."""
    records = []
    for item, record in zip(_tree_interface(tree).items_tree, _interface_signature(tree)):
        is_input = _is_socket_item(item) and item.in_out == "INPUT"
        if is_input != inputs or (not include_outputs and _is_socket_item(item)):
            continue
        records.append((record, item.as_pointer(), item.parent.as_pointer() if item.parent else None,
                        getattr(item, "hide_in_modifier", None), getattr(item, "min_value", None),
                        getattr(item, "max_value", None)))
    return tuple(records)


@dataclass(frozen=True)
class RootInputPlan:
    """Final native input identities, removed identifiers and checked interface contract."""

    bindings: tuple[tuple[BindingId, str, NFType], ...]
    removed_ids: frozenset[str]
    expected: tuple[tuple[object, ...], ...]
    untouched: tuple[tuple[object, ...], ...]
    panels: tuple[object, ...]


def _validate_default(item: NodeTreeInterfaceSocket, declaration: IRInputDeclaration) -> None:
    """Validate a declared modifier-visible socket's native default feasibility."""
    if declaration.typ is NFType.GEOMETRY:
        return
    if getattr(item, "hide_in_modifier", False):
        raise CompileError(f"input({item.name!r}): retained socket is hidden in modifier")
    if not declaration.has_default:
        return
    default = declaration.default
    if not hasattr(item, "default_value"):
        raise CompileError(f"input({item.name!r}): native socket cannot store a default")
    numbers = default if isinstance(default, tuple) else (default,)
    if any(type(value) in {int, float} and
           (cast(int | float, value) < getattr(item, "min_value", -float("inf")) or
            cast(int | float, value) > getattr(item, "max_value", float("inf"))) for value in numbers):
        raise CompileError(f"input({item.name!r}): default is outside native socket bounds")
    if not _set_socket_default(item, default):
        raise CompileError(f"input({item.name!r}): failed to set native default")
    native = cast(_WritableDefaultSocket, item).default_value
    if declaration.typ in {NFType.COLOR, NFType.ROTATION}:
        native = tuple(cast(Iterable[float], native))
    if canonicalize_group_input_default(cast(NFType, declaration.typ), native) != default:
        raise CompileError(f"input({item.name!r}): Blender altered the declared default")


def reconcile_root_inputs(tree: NodeTree, body: IRBody) -> RootInputPlan | None:
    """Realize accepted declarations, preserving only uniquely compatible native IDs."""
    if not body.root_input_authored:
        return None
    declarations = tuple(stmt for stmt in body.statements if isinstance(stmt, IRInputDeclaration))
    geometry = tuple(stmt for stmt in declarations if stmt.typ is NFType.GEOMETRY)
    configurable = tuple(stmt for stmt in declarations if stmt.typ is not NFType.GEOMETRY)
    if len(geometry) > 1 or any(stmt.target_name is not None or stmt.has_default for stmt in geometry):
        raise CompileError("input(): invalid incoming Geometry declaration")
    if any(stmt.typ not in CONFIGURABLE_INPUT_TYPES for stmt in configurable):
        raise CompileError("input(): unsupported configurable native socket")
    previous = _inputs(tree)
    old_ids = frozenset(item.identifier for item in previous)
    primary = previous[0] if previous and previous[0].socket_type == "NodeSocketGeometry" else None
    primary_label = primary.name if primary is not None else "Geometry"
    labels = ([primary_label] if geometry else []) + [stmt.display_name for stmt in configurable]
    if len(labels) != len(set(labels)):
        raise CompileError("input(): duplicate effective native input label")
    try:
        for label in labels:
            validate_named_result_key(label)
    except ValueError as exc:
        raise CompileError(f"input(): {exc}") from exc
    untouched = _signature(tree, inputs=False)
    panels = _signature(tree, inputs=False, include_outputs=False)
    items = []
    retained = set()
    # Allocate all new sockets before removing obsolete items, avoiding native ID reuse.
    for declaration, label in zip(geometry + configurable, labels):
        native_type = socket_type_for_nf_type(declaration.typ)
        if declaration.typ is NFType.GEOMETRY:
            item = primary
        else:
            matches = tuple(item for item in previous if item.name == label and item.socket_type == native_type)
            item = matches[0] if len(matches) == 1 else None
        if item is None:
            item = _new_interface_socket(tree,name=label, in_out="INPUT", socket_type=native_type)
            if item.identifier in old_ids:
                raise CompileError("input(): newly allocated native identifier overlaps old schema")
        else:
            retained.add(item.identifier)
        _validate_default(item, declaration)
        items.append((declaration, item))
    removed = old_ids - retained
    for item in previous:
        if item.identifier in removed:
            _tree_interface(tree).remove(item)
    # Blender partitions root OUTPUTs before INPUTs. Moving each item to the
    # first allowed INPUT position in reverse order preserves that partition.
    for _, item in reversed(items):
        _tree_interface(tree).move_to_parent(item, None, 0)
    bindings = [(declaration.target_binding_id, item.identifier, declaration.typ)
                for declaration, item in items]
    actual = _inputs(tree)
    if ([(item.name, item.identifier, item.socket_type) for item in actual] !=
            [(label, identifier, socket_type_for_nf_type(typ)) for label, (_, identifier, typ) in zip(labels, bindings)]
            or any(not _is_root_interface_item(item) for item in actual)):
        raise CompileError("input(): native input schema disagrees with accepted declarations")
    plan = RootInputPlan(tuple(bindings), frozenset(removed),
                         _signature(tree, inputs=True), untouched, panels)
    verify_root_input_schema(tree, plan)
    return plan


def verify_root_input_schema(tree: NodeTree, plan: RootInputPlan, *, output_authored: bool = False) -> None:
    """Reject any later mutation of the final INPUT schema or untouched directions."""
    if _signature(tree, inputs=True) != plan.expected:
        raise CompileError("input(): final working INPUT schema changed")
    if _signature(tree, inputs=False, include_outputs=not output_authored) != (
            plan.panels if output_authored else plan.untouched):
        raise CompileError("input(): changed untouched interface direction or panels")


def bind_root_inputs(tree: NodeTree, plan: RootInputPlan | None, endpoint: RootInputEndpoint) -> dict[BindingId, Value]:
    """Prebind exact final native socket IDs on the canonical working Group Input."""
    if plan is None or not plan.bindings:
        return {}
    if endpoint.node is None:
        if any(node.bl_idname == "NodeGroupInput" for node in tree.nodes):
            raise CompileError("input(): canonical Group Input was not selected")
        endpoint.node = cast("NodeGroupInput", _new_node(tree, "NodeGroupInput", -1100, 0))
        endpoint.created_by_attempt = True
    if endpoint.node.bl_idname != "NodeGroupInput" or endpoint.node.id_data is not tree:
        raise CompileError("input(): invalid canonical Group Input")
    values = {}
    for binding, identifier, typ in plan.bindings:
        matches = tuple(socket for socket in node_outputs(endpoint.node) if socket.identifier == identifier)
        if len(matches) != 1:
            raise CompileError("input(): missing or ambiguous final native socket identifier")
        socket = validate_runtime_value_socket(matches[0], typ, tree, context="input()")
        if not socket.enabled or socket.is_unavailable:
            raise CompileError("input(): final native socket is unavailable")
        values[binding] = make_value(socket, typ)
    return values
