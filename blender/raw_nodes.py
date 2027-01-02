"""Controlled raw Blender node construction for the NodeForge DSL."""

from __future__ import annotations

import logging

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Iterable, TypeAlias, cast

from ..core.nf_types import NFType

if TYPE_CHECKING:
    from bpy.types import Node, NodeSocket, NodeTree, bpy_struct

from ..semantic.constants import (
    TYPE_BOOL,
    TYPE_COLOR,
    TYPE_BUNDLE,
    TYPE_FLOAT,
    TYPE_GEOMETRY,
    TYPE_INT,
    TYPE_MATERIAL,
    TYPE_OBJECT,
    TYPE_ROTATION,
    TYPE_STRING,
    TYPE_VECTOR,
)
from ..core.errors import CompileError
from ..core.value_defaults import canonicalize_color_components
from ..core.class_types import ClassType
from .socket_types import runtime_socket_nf_type, node_inputs, node_outputs
from .constant_nodes import _new_node
from .values import Value, DeferredConstant, AbsentOperand, make_value
from .input_delivery import deliver_input, validate_input, _WritableDefaultSocket


_logger = logging.getLogger(__name__)


RAW_NODE_PROP = "nodeforge_raw_node"
RAW_BL_IDNAME_PROP = "nodeforge_raw_bl_idname"
RAW_PROPS_JSON_PROP = "nodeforge_raw_props_json"
RAW_INPUTS_JSON_PROP = "nodeforge_raw_inputs_json"
RAW_OUTPUTS_JSON_PROP = "nodeforge_raw_output_sockets_json"
RAW_MODE_PROP = "nodeforge_raw_mode"
RAW_SCHEMA_VERSION_PROP = "nodeforge_raw_schema_version"
RAW_SCHEMA_VERSION = 2
RAW_SINGLE_MODE = "single_output"
RAW_MULTI_MODE = "multi_output"
INPUT_LITERAL = "literal_default"
INPUT_SINGLE_LINK = "single_link"
INPUT_MULTI_LINK = "multi_link"

_SUPPORTED_TYPES = {
    TYPE_FLOAT,
    TYPE_INT,
    TYPE_BOOL,
    TYPE_COLOR,
    TYPE_VECTOR,
    TYPE_GEOMETRY,
    TYPE_MATERIAL,
    TYPE_OBJECT,
    TYPE_STRING,
    TYPE_BUNDLE,
    TYPE_ROTATION,
}
_INPUT_MODES = {INPUT_LITERAL, INPUT_SINGLE_LINK, INPUT_MULTI_LINK}


@dataclass(frozen=True)
class RawPhysicalSocketRef:
    """Persist one durable Blender raw-socket identity for schema v2.

    ``identifier`` is Blender's non-empty mapping identity. ``socket_type`` is
    retained only as a fail-closed consistency assertion during reconstruction.
    Identifier-less declared sockets are intentionally unsupported by schema v2.
    """

    identifier: str
    socket_type: str

    def __post_init__(self) -> None:
        """Require the complete schema-v2 durable identity contract."""
        if type(self.identifier) is not str or not self.identifier:
            raise ValueError("raw physical socket identifier must be a non-empty string")
        if type(self.socket_type) is not str or not self.socket_type:
            raise ValueError("raw physical socket type must be a non-empty string")


_RawInputs: TypeAlias = list[tuple[object, object]] | tuple[tuple[object, object], ...]
_RawOutputs: TypeAlias = list[tuple[str, object, NFType]] | tuple[tuple[str, object, NFType], ...]
_PreparedRawInput: TypeAlias = tuple["NodeSocket", RawPhysicalSocketRef, str | None, object]
_PreparedRawOutput: TypeAlias = tuple[str | None, "NodeSocket", RawPhysicalSocketRef, NFType]


def _preflight_raw_call(
    bl_idname: str,
    props: dict[str, object],
    inputs: _RawInputs,
    output: object,
    typ: NFType | None,
    outputs: _RawOutputs | None,
    context: str,
) -> None:
    """Validate the complete normalized declaration before allocating a Blender node."""
    if not isinstance(bl_idname, str) or not bl_idname:
        raise CompileError(f"{context}: bl_idname must be a non-empty string")
    if not isinstance(props, dict):
        raise CompileError(f"{context}: props must be normalized mapping data")
    if not isinstance(inputs, (list, tuple)):
        raise CompileError(f"{context}: inputs must be normalized ordered selector data")
    _validate_public_type(typ, f"{context}: typ") if typ is not None else None
    if outputs is not None:
        if not isinstance(outputs, (list, tuple)) or not outputs:
            raise CompileError(f"{context}: outputs cannot be empty")
        for item in outputs:
            if not isinstance(item, (list, tuple)) or len(item) != 3:
                raise CompileError(f"{context}: outputs must contain (alias, selector, type) triples")
            alias, _selector, out_typ = item
            if not isinstance(alias, str) or not alias:
                raise CompileError(f"{context}: output aliases must be non-empty strings")
            _validate_public_type(out_typ, f"{context}: output type")
    elif output is None or typ is None:
        raise CompileError(f"{context}: raw node requires single-output or multi-output declaration")

    for _, value_spec in inputs:
        values = value_spec if isinstance(value_spec, (list, tuple)) else (value_spec,)
        if any(isinstance(getattr(value, "typ", None), ClassType) for value in values):
            raise CompileError(f"{context}: raw node inputs cannot accept class values")


def _create_raw_node(
    group: NodeTree, bl_idname: str, props: dict[str, object], x: float, y: float, context: str
) -> Node:
    """Create the node and apply properties before resolving its physical socket schema."""
    try:
        node = _new_node(group, bl_idname, x, y)
    except Exception as exc:
        raise CompileError(f"{context}: could not create Blender node {bl_idname!r}: {exc}") from exc

    for prop_name, prop_value in props.items():
        _set_node_property(node, prop_name, prop_value, context)
    return node


def _prepare_raw_inputs(group: NodeTree, node: Node, inputs: _RawInputs, context: str) -> list[_PreparedRawInput]:
    """Resolve and validate every raw input without applying defaults or graph links."""
    prepared_inputs = []
    resolved_input_sockets = []
    for selector, value_spec in inputs:
        selector_label = _selector_label(selector)
        socket = resolve_socket(node_inputs(node), selector, direction="input", context=context)
        socket_ref = _capture_physical_socket_ref(
            socket,
            direction="input",
            context=f"{context}: input {selector_label}",
        )
        _reject_duplicate_physical_socket(
            resolved_input_sockets,
            socket,
            context=f"{context}: two input selectors resolve to the same physical socket",
        )
        resolved_input_sockets.append(socket)

        if isinstance(value_spec, list):
            if not value_spec:
                raise CompileError(f"{context}: multi-input {selector_label} items cannot be empty")
            _require_multi_input(socket, context, selector_label)
            for value in value_spec:
                validate_input(group, socket, value, context=f"{context}: input {selector_label}")
            prepared_inputs.append((socket, socket_ref, INPUT_MULTI_LINK, tuple(value_spec)))
        else:
            # Raw literal syntax retains its established validation; physical
            # type and realization are decided at the resolved socket boundary.
            payload = value_spec
            if not isinstance(value_spec, (Value, DeferredConstant, AbsentOperand)):
                payload = _normalize_input_literal(value_spec, context, selector_label, socket=socket)
            validate_input(group, socket, payload, context=f"{context}: input {selector_label}")
            prepared_inputs.append((socket, socket_ref, None, payload))
    return prepared_inputs


def _prepare_named_raw_outputs(node: Node, outputs: _RawOutputs, context: str) -> list[_PreparedRawOutput]:
    """Resolve ordered named outputs and reject duplicate physical socket targets."""
    prepared_outputs = []
    resolved_output_sockets = []
    for alias, selector, out_typ in outputs:
        selector_label = _selector_label(selector)
        socket = resolve_socket(node_outputs(node), selector, direction="output", context=context)
        _validate_runtime_socket_type(
            socket,
            out_typ,
            direction="output",
            context=context,
            socket_name=selector_label,
        )
        socket_ref = _capture_physical_socket_ref(
            socket,
            direction="output",
            context=f"{context}: output {alias!r}",
        )
        _reject_duplicate_physical_socket(
            resolved_output_sockets,
            socket,
            context=f"{context}: two output selectors resolve to the same physical socket",
        )
        resolved_output_sockets.append(socket)
        prepared_outputs.append((alias, socket, socket_ref, out_typ))
    return prepared_outputs


def _prepare_single_raw_output(node: Node, output: object, typ: NFType | None, context: str) -> _PreparedRawOutput:
    """Validate the selected single output and capture its durable schema-v2 socket reference."""
    selector_label = _selector_label(output)
    socket = resolve_socket(node_outputs(node), output, direction="output", context=context)
    _validate_runtime_socket_type(
        socket,
        typ,
        direction="output",
        context=context,
        socket_name=selector_label,
    )
    socket_ref = _capture_physical_socket_ref(
        socket,
        direction="output",
        context=f"{context}: output {selector_label}",
    )
    return None, socket, socket_ref, cast(NFType, typ)


def _deliver_raw_inputs(
    group: NodeTree, prepared_inputs: list[_PreparedRawInput], context: str
) -> list[dict[str, object]]:
    """Realize the preflighted inputs and retain only connected or authored default contracts."""
    input_contracts = []
    for socket, socket_ref, mode, payload in prepared_inputs:
        input_context = f"{context}: input {socket_ref.identifier}"
        if mode == INPUT_MULTI_LINK:
            links = 0
            for value in cast(Iterable[object], payload):
                realization = deliver_input(group, socket, value, context=input_context)
                if realization.mode not in {INPUT_SINGLE_LINK, "unconnected"}:
                    raise CompileError(f"{input_context}: multi-input items must be connected")
                links += realization.links
            if links:
                input_contracts.append(
                    {"socket": _serialize_physical_socket_ref(socket_ref), "mode": INPUT_MULTI_LINK, "links": links}
                )
        else:
            realization = deliver_input(group, socket, payload, context=input_context)
            if realization.mode == "unconnected":
                continue
            contract = {"socket": _serialize_physical_socket_ref(socket_ref), "mode": realization.mode}
            if realization.mode == INPUT_SINGLE_LINK:
                contract["links"] = 1
            else:
                contract["default"] = _normalize_socket_default(cast(_WritableDefaultSocket, socket).default_value, input_context)
            input_contracts.append(contract)
    return input_contracts


def _publish_raw_results(
    node: Node,
    bl_idname: str,
    props: dict[str, object],
    input_contracts: list[dict[str, object]],
    prepared_outputs: list[_PreparedRawOutput],
    outputs: _RawOutputs | None,
) -> Value | tuple[Value, ...]:
    """Write unchanged schema-v2 metadata after delivery and project the selected result carrier."""
    output_refs = tuple(item[2] for item in prepared_outputs)
    mode = RAW_MULTI_MODE if outputs is not None else RAW_SINGLE_MODE
    _write_raw_metadata(node, bl_idname, props, input_contracts, output_refs, mode)

    if outputs is not None:
        return tuple(make_value(socket, out_typ) for _alias, socket, _ref, out_typ in prepared_outputs)
    _alias, socket, _ref, out_typ = prepared_outputs[0]
    return make_value(socket, out_typ)


def build_materialized_raw_node(
    group: NodeTree,
    *,
    bl_idname: str,
    props: dict[str, object],
    inputs: _RawInputs,
    output: object,
    typ: NFType | None,
    outputs: _RawOutputs | None,
    x: float = 0,
    y: float = 0,
    context: str = "raw node",
) -> Value | tuple[Value, ...]:
    """Build a raw Blender node after full selector/contract preflight.

    ``inputs`` is an ordered iterable of ``(selector, value_spec)`` pairs.
    ``outputs`` is ``None`` for single-output mode or an ordered iterable of
    ``(alias, selector, NFType)`` triples. Source selectors never become
    persisted physical identity.
    """
    _preflight_raw_call(bl_idname, props, inputs, output, typ, outputs, context)
    node = _create_raw_node(group, bl_idname, props, x, y, context)
    # Resolve all sockets before applying any defaults or links.
    prepared_inputs = _prepare_raw_inputs(group, node, inputs, context)
    if outputs is not None:
        prepared_outputs = _prepare_named_raw_outputs(node, outputs, context)
    else:
        prepared_outputs = [_prepare_single_raw_output(node, output, typ, context)]
    # Physical failures remain owned by the existing generated-group transaction.
    input_contracts = _deliver_raw_inputs(group, prepared_inputs, context)
    return _publish_raw_results(node, bl_idname, props, input_contracts, prepared_outputs, outputs)


def read_existing_raw_group_input(
    node: Node,
    *,
    props: dict[str, object],
    inputs: _RawInputs,
    output: object,
    typ: NFType | None,
    outputs: _RawOutputs | None,
    context: str = "node()",
) -> Value | tuple[Value, ...]:
    """Read one retained Group Input without changing its RNA, links or metadata.

    The root compositor has selected the canonical physical node. This uses
    the same selector/physical-type checks as new raw-node construction, but
    treats any requested properties as assertions about current RNA state.
    """
    if getattr(node, 'bl_idname', None) != 'NodeGroupInput':
        raise CompileError(f"{context}: expected a canonical NodeGroupInput")
    if not isinstance(props, dict) or not isinstance(inputs, (list, tuple)):
        raise CompileError(f"{context}: invalid raw-node props or inputs")
    if inputs:
        raise CompileError(f"{context}: NodeGroupInput has no assignable input sockets")
    for name, requested in props.items():
        if not isinstance(name, str) or not name or name.startswith('['):
            raise CompileError(f"{context}: invalid raw node property {name!r}")
        prop = node.bl_rna.properties.get(name)
        if prop is None or getattr(prop, 'is_readonly', False):
            raise CompileError(f"{context}: invalid or read-only property {name!r} on NodeGroupInput")
        actual = _normalize_json_value(getattr(node, name), f"{context}: property {name!r}")
        expected = _normalize_json_value(requested, f"{context}: property {name!r}")
        if not _normalized_equal(actual, expected):
            raise CompileError(f"{context}: existing NodeGroupInput property {name!r} differs from requested value")

    if outputs is None:
        if output is None or typ is None:
            raise CompileError(f"{context}: raw node requires an output and type")
        _validate_public_type(typ, f"{context}: typ")
        declarations = [(None, output, typ)]
    else:
        if not isinstance(outputs, (list, tuple)) or not outputs:
            raise CompileError(f"{context}: outputs cannot be empty")
        declarations = outputs
    selected = []
    for item in declarations:
        if not isinstance(item, (list, tuple)) or len(item) != 3:
            raise CompileError(f"{context}: outputs must contain (alias, selector, type) triples")
        alias, selector, out_typ = item
        if outputs is not None and (not isinstance(alias, str) or not alias):
            raise CompileError(f"{context}: output aliases must be non-empty strings")
        _validate_public_type(out_typ, f"{context}: output type")
        label = _selector_label(selector)
        socket = resolve_socket(node_outputs(node), selector, direction='output', context=context)
        _validate_runtime_socket_type(socket, out_typ, direction='output', context=context, socket_name=label)
        _capture_physical_socket_ref(socket, direction='output', context=f"{context}: output {label}")
        _reject_duplicate_physical_socket(
            selected, socket, context=f"{context}: two output selectors resolve to the same physical socket",
        )
        selected.append(socket)
    values = tuple(make_value(socket, item[2]) for socket, item in zip(selected, declarations))
    return values if outputs is not None else values[0]


def _selector_label(selector: object) -> str:
    """Return a user-facing diagnostic label for one normalized source selector."""
    if isinstance(selector, str):
        return repr(selector)
    if type(selector) is int:
        return f"position {selector}"
    if (
        isinstance(selector, tuple)
        and len(selector) == 2
        and selector[0] == "identifier"
        and isinstance(selector[1], str)
    ):
        return f"ID({selector[1]!r})"
    return repr(selector)


def _direction_matches(socket: NodeSocket, direction: str) -> bool:
    """Return whether *socket* belongs to the requested input/output direction."""
    actual_is_output = bool(getattr(socket, "is_output", direction == "output"))
    return actual_is_output if direction == "output" else not actual_is_output


def _is_addressable_socket(socket: NodeSocket, *, direction: str) -> bool:
    """Return whether a Blender socket is an ordinary addressable data socket."""
    if not _direction_matches(socket, direction):
        return False
    if getattr(socket, "bl_idname", "") == "NodeSocketVirtual":
        return False
    return not bool(socket.is_unavailable)


def _addressable_sockets(sockets: Iterable[NodeSocket], *, direction: str) -> tuple[NodeSocket, ...]:
    """Return the ordered source-addressable view of one Blender socket collection."""
    return tuple(socket for socket in sockets if _is_addressable_socket(socket, direction=direction))


def resolve_socket(sockets: Iterable[NodeSocket], selector: object, *, direction: str, context: str) -> NodeSocket:
    """Resolve one normalized source selector to an addressable Blender socket."""
    if isinstance(selector, str):
        addressable = _addressable_sockets(sockets, direction=direction)
        matches = [socket for socket in addressable if getattr(socket, "name", None) == selector]
        if not matches:
            available = ", ".join(repr(getattr(socket, "name", "")) for socket in addressable) or "<none>"
            raise CompileError(
                f"{context}: unknown {direction} socket name {selector!r}; available socket names: {available}"
            )
        if len(matches) > 1:
            positions = [index for index, socket in enumerate(addressable) if getattr(socket, "name", None) == selector]
            suggestion = " or ".join(str(index) for index in positions)
            raise CompileError(
                f"{context}: {direction} socket name {selector!r} is ambiguous; "
                f"use positional {direction} {suggestion}"
            )
        return matches[0]

    if type(selector) is int:
        if selector < 0:
            raise CompileError(f"{context}: {direction} socket position must be non-negative")
        addressable = _addressable_sockets(sockets, direction=direction)
        if selector >= len(addressable):
            raise CompileError(
                f"{context}: {direction} socket position {selector} is out of range "
                f"for {len(addressable)} addressable sockets"
            )
        return addressable[selector]

    if (
        isinstance(selector, tuple)
        and len(selector) == 2
        and selector[0] == "identifier"
        and isinstance(selector[1], str)
        and selector[1]
    ):
        identifier = selector[1]
        matches = [
            socket
            for socket in sockets
            if _direction_matches(socket, direction)
            and getattr(socket, "identifier", None) == identifier
        ]
        if not matches:
            raise CompileError(f"{context}: unknown {direction} socket identifier {identifier!r}")
        if len(matches) > 1:
            raise CompileError(
                f"{context}: duplicate {direction} socket identifier {identifier!r} in Blender node schema"
            )
        socket = matches[0]
        if not _is_addressable_socket(socket, direction=direction):
            raise CompileError(f"{context}: {direction} socket identifier {identifier!r} is not addressable")
        return socket

    raise CompileError(f"{context}: invalid normalized {direction} socket selector {_selector_label(selector)}")


def _capture_physical_socket_ref(socket: NodeSocket, *, direction: str, context: str) -> RawPhysicalSocketRef:
    """Capture schema-v2 identity from one already-resolved declared socket."""
    if not _is_addressable_socket(socket, direction=direction):
        raise CompileError(f"{context}: resolved Blender socket is not addressable")
    identifier = getattr(socket, "identifier", "")
    if not isinstance(identifier, str) or not identifier:
        raise CompileError(
            f"{context}: Blender socket has no non-empty identifier and cannot be persisted safely"
        )
    socket_type = getattr(socket, "bl_idname", "")
    if not isinstance(socket_type, str) or not socket_type:
        raise CompileError(f"{context}: Blender socket type metadata is unavailable")
    return RawPhysicalSocketRef(identifier, socket_type)


def _resolve_physical_socket_ref(
    sockets: Iterable[NodeSocket], ref: RawPhysicalSocketRef, *, direction: str, context: str
) -> NodeSocket:
    """Resolve one schema-v2 persisted physical reference exactly and fail closed."""
    if not isinstance(ref, RawPhysicalSocketRef):
        raise TypeError("persisted raw socket reference must be RawPhysicalSocketRef")
    matches = [
        socket
        for socket in sockets
        if _direction_matches(socket, direction)
        and getattr(socket, "identifier", None) == ref.identifier
    ]
    if not matches:
        raise CompileError(f"{context}: stored {direction} socket identifier {ref.identifier!r} is missing")
    if len(matches) > 1:
        raise CompileError(f"{context}: stored {direction} socket identifier {ref.identifier!r} is duplicated")
    socket = matches[0]
    if not _is_addressable_socket(socket, direction=direction):
        raise CompileError(f"{context}: stored {direction} socket identifier {ref.identifier!r} is not addressable")
    current_type = getattr(socket, "bl_idname", "")
    if current_type != ref.socket_type:
        raise CompileError(
            f"{context}: stored {direction} socket identifier {ref.identifier!r} changed type "
            f"from {ref.socket_type!r} to {current_type!r}"
        )
    return socket


def _reject_duplicate_physical_socket(existing: Iterable[NodeSocket], socket: NodeSocket, *, context: str) -> None:
    """Reject a second declared contract for the same Blender RNA socket."""
    if any(_same_blender_ref(candidate, socket) for candidate in existing):
        raise CompileError(context)


def _validate_public_type(typ: object, context: str) -> None:
    """Require a supported public NodeForge raw-socket type."""
    if typ not in _SUPPORTED_TYPES:
        raise CompileError(f"{context} must be a NodeForge type token")


def _validate_runtime_socket_type(
    socket: NodeSocket, typ: NFType | None, *, direction: str, context: str, socket_name: str
) -> None:
    """Reject raw-node runtime declarations/links for unsupported or mismatched sockets."""
    socket_type = runtime_socket_nf_type(socket)
    bl_idname = getattr(socket, "bl_idname", "<unknown>")
    if socket_type is None:
        raise CompileError(
            f"{context}: {direction} socket {socket_name!r} has unsupported Blender socket type {bl_idname!r}"
        )
    allowed = {socket_type}
    if direction == "input" and socket_type == TYPE_FLOAT:
        allowed.add(TYPE_INT)
    if typ not in allowed:
        expected = socket_type if len(allowed) == 1 else " or ".join(sorted(item.value for item in allowed))
        raise CompileError(f"{context}: {direction} socket {socket_name!r} expects {expected}, got {typ}")


def _set_node_property(node: Node, prop_name: str, prop_value: object, context: str) -> None:
    """Assign one declared RNA property and verify its normalized value."""
    if not isinstance(prop_name, str) or not prop_name:
        raise CompileError(f"{context}: property names must be non-empty strings")
    if prop_name.startswith("["):
        raise CompileError(f"{context}: custom properties are not supported in props=")
    try:
        rna_prop = node.bl_rna.properties.get(prop_name)
    except Exception:
        rna_prop = None
    if rna_prop is None and not hasattr(node, prop_name):
        raise CompileError(f"{context}: unknown property {prop_name!r} on {node.bl_idname}")
    if rna_prop is not None and getattr(rna_prop, "is_readonly", False):
        raise CompileError(f"{context}: property {prop_name!r} is read-only on {node.bl_idname}")
    try:
        setattr(node, prop_name, prop_value)
    except Exception as exc:
        raise CompileError(f"{context}: failed to set property {prop_name!r} on {node.bl_idname}: {exc}") from exc
    actual = _normalize_json_value(getattr(node, prop_name), f"{context}: property {prop_name!r}")
    expected = _normalize_json_value(prop_value, f"{context}: property {prop_name!r}")
    if not _normalized_equal(actual, expected):
        raise CompileError(f"{context}: property {prop_name!r} was not assigned equivalently")


def _require_multi_input(socket: NodeSocket, context: str, socket_name: str) -> None:
    """Require native multi-input metadata before delivering fanout links."""
    if hasattr(socket, "is_multi_input"):
        try:
            if not bool(socket.is_multi_input):
                raise CompileError(f"{context}: input {socket_name!r} is not a multi-input socket")
            return
        except CompileError:
            raise
        except Exception as exc:
            raise CompileError(f"{context}: could not verify multi-input socket {socket_name!r}") from exc
    raise CompileError(f"{context}: Blender did not expose multi-input metadata for socket {socket_name!r}")


def _normalize_input_literal(
    literal: object, context: str, socket_name: str, *, socket: NodeSocket | None = None
) -> object:
    """Validate literals against the physical destination after semantic normalization."""
    is_color = socket is not None and runtime_socket_nf_type(socket) is TYPE_COLOR
    if isinstance(literal, tuple):
        if is_color:
            return canonicalize_color_components(literal)
        if len(literal) == 3 and all(type(v) in {int, float} for v in literal):
            return tuple(float(v) for v in literal)
        raise CompileError(f"{context}: input {socket_name!r} requires a numeric 3-tuple or an actual Color socket for RGBA")
    if is_color:
        raise CompileError(f"{context}: input {socket_name!r} Color default must have four RGBA components")
    if isinstance(literal, list):
        raise CompileError(f"{context}: input {socket_name!r} list syntax is reserved for multi-input fanout")
    if isinstance(literal, (bool, int, float, str)):
        if isinstance(literal, str) and not literal:
            raise CompileError(f"{context}: input {socket_name!r} string defaults must be non-empty")
        return literal
    raise CompileError(f"{context}: unsupported literal default for input {socket_name!r}")


def _normalize_socket_default(value: object, context: str) -> object:
    """Normalize one realized socket default for persisted raw metadata."""
    return _normalize_json_value(value, context)


def _normalize_json_value(value: object, context: str = "value") -> object:
    """Detach supported scalar and sequence values for raw metadata."""
    if isinstance(value, bool):
        return bool(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return [_normalize_json_value(v, context) for v in value]
    try:
        if not isinstance(value, (str, bytes)):
            return [_normalize_json_value(v, context) for v in cast(Iterable[object], value)]
    except Exception:
        _logger.debug("%s: could not normalize %s as a raw metadata sequence",
                      context, type(value).__name__, exc_info=True)
    raise CompileError(f"{context}: value is not supported by raw-node metadata")


def _normalized_equal(a: object, b: object) -> bool:
    """Compare normalized values with the existing float tolerance."""
    if isinstance(a, float) or isinstance(b, float):
        try:
            return abs(float(cast(float, a)) - float(cast(float, b))) <= 1e-6
        except Exception:
            return False
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return all(_normalized_equal(x, y) for x, y in zip(a, b))
    return a == b


def _serialize_physical_socket_ref(ref: RawPhysicalSocketRef) -> dict[str, str]:
    """Serialize one validated schema-v2 raw socket reference."""
    if not isinstance(ref, RawPhysicalSocketRef):
        raise TypeError("raw socket ref serializer requires RawPhysicalSocketRef")
    return {"identifier": ref.identifier, "socket_type": ref.socket_type}


def _parse_physical_socket_ref(value: object, *, context: str) -> RawPhysicalSocketRef:
    """Parse one schema-v2 raw socket reference from JSON-compatible data."""
    if not isinstance(value, dict):
        raise CompileError(f"{context}: raw socket reference must be an object")
    try:
        return RawPhysicalSocketRef(cast(str, value.get("identifier")), cast(str, value.get("socket_type")))
    except (TypeError, ValueError) as exc:
        raise CompileError(f"{context}: invalid raw socket reference: {exc}") from exc


def _write_raw_metadata(
    node: Node,
    bl_idname: str,
    props: dict[str, object],
    inputs: list[dict[str, object]],
    outputs: tuple[RawPhysicalSocketRef, ...],
    mode: str,
) -> None:
    """Write one complete schema-v2 raw-node metadata record."""
    try:
        node[RAW_NODE_PROP] = True
        node[RAW_SCHEMA_VERSION_PROP] = RAW_SCHEMA_VERSION
        node[RAW_BL_IDNAME_PROP] = bl_idname
        node[RAW_PROPS_JSON_PROP] = _json_dumps(props)
        node[RAW_INPUTS_JSON_PROP] = _json_dumps(inputs)
        node[RAW_OUTPUTS_JSON_PROP] = _json_dumps([_serialize_physical_socket_ref(ref) for ref in outputs])
        node[RAW_MODE_PROP] = mode
    except Exception as exc:
        raise CompileError(f"raw node metadata could not be written for {bl_idname!r}: {exc}") from exc


def _json_dumps(value: object) -> str:
    """Encode raw metadata with stable ordering and compact separators."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _json_loads_node(node: Node, key: str, default: object = None) -> object:
    """Read JSON metadata or return the supplied missing-value default."""
    try:
        raw = node.get(key, None)
    except Exception:
        raw = None
    if raw is None:
        if default is not None:
            return default
        raise CompileError(f"raw node metadata {key!r} is missing on {getattr(node, 'name', '<node>')}")
    try:
        return json.loads(cast(str, raw))
    except Exception as exc:
        raise CompileError(f"raw node metadata {key!r} is invalid JSON") from exc


def is_raw_node(node: Node) -> bool:
    """Read the raw-node marker without propagating unavailable RNA access."""
    try:
        return bool(node.get(RAW_NODE_PROP, False))
    except Exception:
        return False


def _validate_raw_mode(mode: str, *, context: str) -> str:
    """Validate one persisted raw-node output mode."""
    if mode not in {RAW_SINGLE_MODE, RAW_MULTI_MODE}:
        raise CompileError(f"{context}: invalid raw output mode {mode!r}")
    return mode


def raw_node_spec(node: Node) -> dict[str, object]:
    """Parse one versioned raw-node metadata record without mutating the node."""
    if not is_raw_node(node):
        raise CompileError("node is not marked as a NodeForge raw node")
    bl_idname = node.get(RAW_BL_IDNAME_PROP)
    if not isinstance(bl_idname, str) or not bl_idname:
        raise CompileError("raw node metadata has invalid bl_idname")
    props = _json_loads_node(node, RAW_PROPS_JSON_PROP, {})
    if not isinstance(props, dict):
        raise CompileError("raw node metadata props must be an object")
    inputs = _json_loads_node(node, RAW_INPUTS_JSON_PROP, [])
    outputs = _json_loads_node(node, RAW_OUTPUTS_JSON_PROP, [])
    if not isinstance(inputs, list) or not isinstance(outputs, list):
        raise CompileError("raw node metadata inputs/outputs must be lists")
    mode = _validate_raw_mode(node.get(RAW_MODE_PROP), context="raw node metadata")

    raw_version = node.get(RAW_SCHEMA_VERSION_PROP, None)
    if raw_version is None:
        normalized_inputs = []
        for entry in inputs:
            if not isinstance(entry, dict):
                raise CompileError("raw node schema v1 input contract must be an object")
            name = entry.get("name")
            contract_mode = entry.get("mode")
            if not isinstance(name, str) or not name:
                raise CompileError("raw node schema v1 input name must be non-empty")
            if contract_mode not in _INPUT_MODES:
                raise CompileError("raw node schema v1 input mode is invalid")
            normalized_inputs.append(dict(entry))
        for name in outputs:
            if not isinstance(name, str) or not name:
                raise CompileError("raw node schema v1 output name must be non-empty")
        return {
            "schema_version": 1,
            "bl_idname": bl_idname,
            "props": props,
            "inputs": normalized_inputs,
            "outputs": tuple(outputs),
            "mode": mode,
        }

    if type(raw_version) is not int or raw_version != RAW_SCHEMA_VERSION:
        raise CompileError(f"unsupported raw node metadata schema version {raw_version!r}")

    normalized_inputs = []
    for entry in inputs:
        if not isinstance(entry, dict):
            raise CompileError("raw node schema v2 input contract must be an object")
        contract_mode = entry.get("mode")
        if contract_mode not in _INPUT_MODES:
            raise CompileError("raw node schema v2 input mode is invalid")
        ref = _parse_physical_socket_ref(entry.get("socket"), context="raw node schema v2 input")
        normalized = dict(entry)
        normalized["socket"] = ref
        normalized_inputs.append(normalized)
    normalized_outputs = tuple(
        _parse_physical_socket_ref(value, context="raw node schema v2 output")
        for value in outputs
    )
    return {
        "schema_version": RAW_SCHEMA_VERSION,
        "bl_idname": bl_idname,
        "props": props,
        "inputs": normalized_inputs,
        "outputs": normalized_outputs,
        "mode": mode,
    }


def _same_blender_ref(left: bpy_struct, right: bpy_struct) -> bool:
    """Return true for distinct Python proxies wrapping the same Blender RNA object."""
    if left is right:
        return True
    try:
        if left == right:
            return True
    except Exception:
        _logger.debug("Could not compare Blender references by equality; trying native pointers", exc_info=True)
    try:
        return left.as_pointer() == right.as_pointer()
    except Exception:
        return False


__all__ = [
    "build_materialized_raw_node",
    "resolve_socket",
    "is_raw_node",
    "raw_node_spec",
    "RAW_NODE_PROP",
    "RAW_SCHEMA_VERSION_PROP",
    "RAW_SCHEMA_VERSION",
    "RAW_INPUTS_JSON_PROP",
]
