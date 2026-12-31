"""Group interface socket creation, defaults, and persistence helpers."""

from __future__ import annotations

import logging

from typing import TYPE_CHECKING, Literal, Protocol, TypeGuard, TypedDict, MutableSequence, cast

if TYPE_CHECKING:
    from bpy.types import (
        NodeTree,
        NodeTreeInterface,
        NodeTreeInterfaceItem,
        NodeTreeInterfaceSocket,
        NodeTreeInterfacePanel,
        NodeSocket,
        NodeGroupInput,
    )

from ..semantic.class_socket_contracts import read_class_socket_contracts, write_class_socket_contracts
from ..core.class_types import ClassType, RuntimeType, physical_type

INPUT_DEFAULTS_PROP = "nf_input_defaults"
INPUT_DECLARATIONS_PROP = "nf_input_declarations"
INPUT_DECLARATIONS_SCHEMA_VERSION = 1
NAMED_RESULTS_PROP = "nodeforge_named_results_v1"
from collections.abc import Iterable, Mapping, Sequence
from .input_delivery import _WritableDefaultSocket
from .socket_types import node_inputs, node_outputs
from ..core.errors import CompileError, InternalCompilerError
from .socket_types import socket_type_for_nf_type
from ..core.compiler_identities import InputDeclarationId
from ..core.nf_types import NFType, serialize_nf_type
from ..semantic.callable_contracts import GroupInputContract, GroupOutputContract
from ..semantic.ir import IRPanelDeclaration
from ..core.value_defaults import canonicalize_color_components


_logger = logging.getLogger(__name__)


class _IDPropertyItems(Protocol):
    """Borrow the IDProperty group's items operation during best-effort conversion."""

    def items(self) -> Iterable[tuple[object, object]]:
        """Iterate the original IDProperty key/value pairs."""
        ...


class _InterfaceSocketFactory(Protocol):
    """Describe the RNA socket constructor's dynamic registered socket type names."""

    def __call__(self, *, name: str, in_out: Literal["INPUT", "OUTPUT"], socket_type: str) -> NodeTreeInterfaceSocket:
        """Create a socket using a registered idname, including types absent from stub enums."""
        ...


def _tree_interface(tree: NodeTree) -> NodeTreeInterface:
    """Return the interface owned by the validated Geometry Nodes target."""
    return cast("NodeTreeInterface", tree.interface)


def _is_socket_item(item: NodeTreeInterfaceItem) -> TypeGuard[NodeTreeInterfaceSocket]:
    """Narrow the existing native SOCKET kind check without requiring RNA isinstance."""
    return item.item_type == "SOCKET"


def _new_interface_socket(
    tree: NodeTree,
    *,
    name: str,
    in_out: Literal["INPUT", "OUTPUT"],
    socket_type: str,
) -> NodeTreeInterfaceSocket:
    """Call the real RNA constructor with its supported registered socket idname."""
    constructor = cast(_InterfaceSocketFactory, _tree_interface(tree).new_socket)
    return constructor(name=name, in_out=in_out, socket_type=socket_type)


class _InputDeclarationRecord(TypedDict):
    """Validated declaration metadata consumed by native interface reconciliation."""

    declaration_id: InputDeclarationId
    display_name: str
    nf_type: str
    socket_type: str
    occurrence: int
    has_default: bool
    default: object


def _interface_signature(tree: NodeTree) -> tuple[tuple[object, ...], ...]:
    """Capture immutable interface ordering, identities and defaults for validation."""
    signature = []
    for item in _tree_interface(tree).items_tree:
        default = getattr(item, 'default_value', None)
        if default is not None and not isinstance(default, (int, float, bool, str)):
            try:
                default = tuple(default)
            except TypeError:
                default = repr(default)
        signature.append((item.item_type, cast("NodeTreeInterfaceSocket | NodeTreeInterfacePanel", item).name, getattr(item, 'identifier', None),
                          getattr(item, 'in_out', None), getattr(item, 'socket_type', None),
                          default))
    return tuple(signature)


def has_named_results(group: NodeTree) -> bool:
    """Read the persistent result carrier; legacy groups are positional."""
    return bool(group.get(NAMED_RESULTS_PROP, False))


def set_named_results(group: NodeTree, named: bool) -> None:
    """Persist named shape or remove the marker for positional results."""
    if named:
        group[NAMED_RESULTS_PROP] = True
    elif NAMED_RESULTS_PROP in group:
        del group[NAMED_RESULTS_PROP]


def _json_safe_default(value: object) -> object:
    """Return an IDProperty-safe representation of one script default."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return float(value)
    if isinstance(value, str):
        return value
    if isinstance(value, (tuple, list)):
        return [float(v) for v in value]
    return value


def _set_socket_default(socket: NodeSocket | NodeTreeInterfaceSocket | None, value: object) -> bool:
    """Set a Blender socket/interface default robustly across socket classes."""
    if socket is None or value is None:
        return False
    native = cast(_WritableDefaultSocket, socket)
    socket_type = _interface_socket_type_name(socket)
    if socket_type in {"NodeSocketColor", "NodeTreeInterfaceSocketColor"}:
        rgba = canonicalize_color_components(value)
        try:
            native.default_value = rgba
        except Exception as exc:
            raise CompileError(f"Failed to assign Color group input default: {exc}") from exc
        if tuple(cast(Iterable[float], native.default_value)) != rgba:
            raise CompileError("Blender altered the Color group input default")
        return True
    try:
        if isinstance(value, (tuple, list)):
            try:
                native.default_value = (float(value[0]), float(value[1]), float(value[2]))
            except Exception:
                cast(MutableSequence[float], native.default_value)[0] = float(value[0])
                cast(MutableSequence[float], native.default_value)[1] = float(value[1])
                cast(MutableSequence[float], native.default_value)[2] = float(value[2])
        elif isinstance(value, str):
            native.default_value = value
        elif isinstance(value, bool):
            native.default_value = bool(value)
        elif isinstance(value, int):
            native.default_value = int(value)
        else:
            native.default_value = float(cast(float, value))
        return True
    except Exception:
        return False


def _interface_socket_type_name(item: NodeTreeInterfaceItem | NodeSocket | None, typ: NFType | None = None) -> str:
    """Return the physical Blender socket-class token for an interface item."""
    for attr in ("bl_socket_idname", "socket_type"):
        value = getattr(item, attr, None)
        if isinstance(value, str) and value:
            return value
    if typ is not None:
        return socket_type_for_nf_type(typ)
    return ""


def _same_interface_item(candidate: NodeTreeInterfaceItem, item: NodeTreeInterfaceItem) -> bool:
    """Return whether two Blender RNA proxies identify the same interface item."""
    candidate_identifier = getattr(candidate, "identifier", None)
    item_identifier = getattr(item, "identifier", None)
    if candidate_identifier and item_identifier:
        return candidate_identifier == item_identifier
    try:
        return candidate.as_pointer() == item.as_pointer()
    except Exception:
        return candidate is item


def _interface_socket_key(
    group: NodeTree, item: NodeTreeInterfaceItem, typ: NFType | None = None
) -> tuple[str, str, int]:
    """Return ``(name, socket_type, occurrence)`` for one input interface item."""
    name = str(getattr(item, "name", ""))
    socket_type = _interface_socket_type_name(item, typ)
    occurrence = 0
    for candidate in getattr(_tree_interface(group), "items_tree", []):
        if getattr(candidate, "item_type", None) != "SOCKET" or getattr(candidate, "in_out", None) != "INPUT":
            continue
        same_item = _same_interface_item(candidate, item)
        candidate_name = str(getattr(candidate, "name", ""))
        candidate_type = _interface_socket_type_name(candidate, typ if same_item else None)
        if same_item:
            return (name, socket_type, occurrence)
        if candidate_name == name and candidate_type == socket_type:
            occurrence += 1
    raise InternalCompilerError(f'Internal error: input interface item {name!r} is not attached to the group')


def _record_group_input_default(
    group: NodeTree, name: str, typ: NFType, default: object, *, interface_item: NodeTreeInterfaceSocket | None = None
) -> None:
    """Persist one exact input default using occurrence-aware physical identity."""
    if not isinstance(typ, NFType):
        raise TypeError("typ must be an NFType")
    if default is None:
        return
    if interface_item is not None:
        key = _interface_socket_key(group, interface_item, typ)
    else:
        interface = getattr(group, "interface", None)
        matching = [
            item
            for item in getattr(interface, "items_tree", [])
            if getattr(item, "item_type", None) == "SOCKET"
            and getattr(item, "in_out", None) == "INPUT"
            and getattr(item, "name", None) == name
            and _interface_socket_type_name(item, typ) == socket_type_for_nf_type(typ)
        ]
        if not matching:
            # Unit tests use lightweight stand-ins without a Blender interface.
            key = (name, socket_type_for_nf_type(typ), 0)
        else:
            key = _interface_socket_key(group, matching[-1], typ)
    existing = _get_group_input_defaults(group)
    records = []
    for (entry_name, socket_type, occurrence), entry in sorted(existing.items(), key=lambda item: item[0][2]):
        if (entry_name, socket_type, occurrence) == key:
            continue
        records.append({
            "name": entry_name,
            "nf_type": entry.get("nf_type") or entry.get("type"),
            "socket_type": socket_type,
            "occurrence": occurrence,
            "default": _json_safe_default(entry.get("default")),
        })
    records.append({
        "name": key[0],
        "nf_type": serialize_nf_type(typ),
        "socket_type": key[1],
        "occurrence": key[2],
        "default": _json_safe_default(default),
    })
    data = {str(index): record for index, record in enumerate(records)}
    group[INPUT_DEFAULTS_PROP] = data


def _idprop_to_plain(value: object) -> object:
    """Convert Blender IDProperty groups/arrays into ordinary Python values."""
    if value is None:
        return None
    if isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (tuple, list)):
        return [_idprop_to_plain(v) for v in value]
    try:
        if not hasattr(value, "items"):
            return [_idprop_to_plain(v) for v in cast(Iterable[object], value)]
    except Exception:
        _logger.debug("Could not convert %s as an IDProperty sequence; trying items", type(value).__name__, exc_info=True)
    try:
        return {str(k): _idprop_to_plain(v) for k, v in cast(_IDPropertyItems, value).items()}
    except Exception:
        return value


def _serialize_input_declaration_id(declaration_id: InputDeclarationId) -> dict[str, str | int]:
    """Return one deterministic IDProperty-safe declaration identity record."""
    if not isinstance(declaration_id, InputDeclarationId):
        raise TypeError("declaration_id must be an InputDeclarationId")
    return {
        "owner_scope": declaration_id.owner_scope,
        "target_name": declaration_id.target_name,
        "declaration_ordinal": declaration_id.declaration_ordinal,
    }


def _deserialize_input_declaration_id(value: object) -> InputDeclarationId:
    """Parse one persisted declaration identity or raise a controlled metadata error."""
    value = _idprop_to_plain(value)
    if not isinstance(value, dict):
        raise CompileError("Malformed NodeForge input declaration identity metadata")
    try:
        return InputDeclarationId(
            str(value["owner_scope"]),
            str(value["target_name"]),
            int(value["declaration_ordinal"]),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise CompileError("Malformed NodeForge input declaration identity metadata") from exc


def _write_group_input_declarations(group: NodeTree, records: Sequence[_InputDeclarationRecord]) -> None:
    """Persist deterministic versioned explicit-input declaration metadata."""
    ordered = sorted(records, key=lambda record: record["declaration_id"].stable_key())
    payload = {
        "schema_version": INPUT_DECLARATIONS_SCHEMA_VERSION,
        "records": {
            str(index): {
                "declaration_id": _serialize_input_declaration_id(record["declaration_id"]),
                "display_name": record["display_name"],
                "nf_type": record["nf_type"],
                "socket_type": record["socket_type"],
                "occurrence": int(record["occurrence"]),
                "has_default": bool(record["has_default"]),
                "default": _json_safe_default(record.get("default")),
            }
            for index, record in enumerate(ordered)
        },
    }
    try:
        group[INPUT_DECLARATIONS_PROP] = payload
    except Exception as exc:
        raise CompileError("Failed to persist NodeForge input declaration metadata") from exc


def _get_group_input_declarations(group: NodeTree | None) -> dict[str, _InputDeclarationRecord]:
    """Return validated declaration records keyed by stable declaration identity."""
    if group is None:
        return {}
    raw = group.get(INPUT_DECLARATIONS_PROP, None)
    if raw is None:
        return {}
    data = _idprop_to_plain(raw)
    if not isinstance(data, dict):
        raise CompileError("Malformed NodeForge input declaration metadata")
    try:
        schema_version = int(data["schema_version"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CompileError("Malformed NodeForge input declaration metadata") from exc
    if schema_version != INPUT_DECLARATIONS_SCHEMA_VERSION:
        raise CompileError(f"Unsupported NodeForge input declaration metadata schema: {schema_version}")
    records_data = data.get("records")
    if not isinstance(records_data, dict):
        raise CompileError("Malformed NodeForge input declaration metadata")

    result = {}
    physical_keys = set()
    for raw_record in records_data.values():
        if not isinstance(raw_record, dict):
            raise CompileError("Malformed NodeForge input declaration metadata")
        declaration_id = _deserialize_input_declaration_id(raw_record.get("declaration_id"))
        stable_key = declaration_id.stable_key()
        if stable_key in result:
            raise CompileError("Duplicate NodeForge InputDeclarationId metadata")
        try:
            display_name = str(raw_record["display_name"])
            nf_type = str(raw_record["nf_type"])
            socket_type = str(raw_record["socket_type"])
            occurrence = int(raw_record["occurrence"])
            has_default = bool(raw_record["has_default"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CompileError("Malformed NodeForge input declaration metadata") from exc
        if not display_name or not socket_type or occurrence < 0:
            raise CompileError("Malformed NodeForge input declaration metadata")
        physical_key = (display_name, socket_type, occurrence)
        if physical_key in physical_keys:
            raise CompileError("Duplicate physical input locator in NodeForge declaration metadata")
        physical_keys.add(physical_key)
        result[stable_key] = {
            "declaration_id": declaration_id,
            "display_name": display_name,
            "nf_type": nf_type,
            "socket_type": socket_type,
            "occurrence": occurrence,
            "has_default": has_default,
            "default": raw_record.get("default"),
        }
    return result


def _record_group_input_declaration(
    group: NodeTree,
    declaration_id: InputDeclarationId,
    display_name: str,
    typ: NFType,
    default: object,
    *,
    interface_item: NodeTreeInterfaceSocket,
) -> None:
    """Persist one explicit input's durable identity and current physical locator."""
    if not isinstance(declaration_id, InputDeclarationId):
        raise TypeError("declaration_id must be an InputDeclarationId")
    if not isinstance(typ, NFType):
        raise TypeError("typ must be an NFType")
    key = _interface_socket_key(group, interface_item, typ)
    existing = list(_get_group_input_declarations(group).values())
    stable_key = declaration_id.stable_key()
    if any(record["declaration_id"].stable_key() == stable_key for record in existing):
        raise CompileError("Duplicate NodeForge InputDeclarationId metadata")
    existing.append({
        "declaration_id": declaration_id,
        "display_name": key[0],
        "nf_type": serialize_nf_type(typ),
        "socket_type": key[1],
        "occurrence": key[2],
        "has_default": default is not None,
        "default": default,
    })
    _write_group_input_declarations(group, existing)


def _legacy_socket_type(token: str) -> str:
    """Map one pre-0.51 NF type token to its physical socket class."""
    try:
        typ = NFType(str(token))
    except Exception:
        typ = NFType.FLOAT
    return socket_type_for_nf_type(typ)


def _get_group_input_defaults(group: NodeTree) -> dict[tuple[str, str, int], dict[str, object]]:
    """Return merged implicit and explicit defaults keyed by physical socket identity."""
    if group is None:
        return {}
    data = group.get(INPUT_DEFAULTS_PROP, {})
    data = _idprop_to_plain(data)
    if not isinstance(data, dict):
        data = {}

    normalized = {}
    new_schema = bool(data) and all(
        isinstance(entry, dict) and {"name", "socket_type", "occurrence"}.issubset(entry)
        for entry in data.values()
    )
    if new_schema:
        for entry in data.values():
            key = (str(entry["name"]), str(entry["socket_type"]), int(entry["occurrence"]))
            normalized[key] = dict(entry)
    else:
        # INPUT_DECLARATION_METADATA_LEGACY_COMPAT: Groups created before durable input-declaration
        # metadata may expose only name/type/occurrence defaults. Keep that data available for
        # conservative update migration, but never treat occurrence as cross-version logical identity.
        # Remove this reader when support for groups without versioned InputDeclarationId metadata is
        # intentionally dropped or all supported groups are guaranteed to have been rewritten.
        for display_name, entry in data.items():
            if not isinstance(entry, dict) or "default" not in entry:
                continue
            token = entry.get("nf_type") or entry.get("type") or "FLOAT"
            socket_type = _legacy_socket_type(token)
            normalized[(str(display_name), socket_type, 0)] = {
                "name": str(display_name),
                "nf_type": str(token),
                "socket_type": socket_type,
                "occurrence": 0,
                "default": entry.get("default"),
            }

    # Explicit declarations and ordinary implicit inputs are persisted separately. Merge both
    # stores into one physical-key view so update can compare every socket against its script
    # default. Declaration metadata is authoritative for any exact physical-key collision.
    declarations = _get_group_input_declarations(group)
    for record in declarations.values():
        key = (record["display_name"], record["socket_type"], record["occurrence"])
        normalized[key] = {
            "name": record["display_name"],
            "nf_type": record["nf_type"],
            "socket_type": record["socket_type"],
            "occurrence": record["occurrence"],
            "default": record["default"],
            "has_default": record["has_default"],
            "declaration_id": record["declaration_id"],
        }
    return normalized

def _runtime_output_for_interface_item(
    group_input: NodeGroupInput, group: NodeTree, interface_item: NodeTreeInterfaceSocket
) -> NodeSocket:
    """Resolve the Group Input output for one newly created interface item without name matching."""
    identifier = getattr(interface_item, "identifier", None)
    if identifier:
        for socket in getattr(group_input, "outputs", []):
            if getattr(socket, "identifier", None) == identifier:
                return socket

    input_items = [
        item
        for item in getattr(_tree_interface(group), "items_tree", [])
        if getattr(item, "item_type", None) == "SOCKET" and getattr(item, "in_out", None) == "INPUT"
    ]
    try:
        index = next(i for i, item in enumerate(input_items) if _same_interface_item(item, interface_item))
    except StopIteration as exc:
        raise InternalCompilerError("Internal error: newly created input interface item is missing") from exc
    outputs = list(getattr(group_input, "outputs", []))
    if 0 <= index < len(outputs):
        return outputs[index]
    raise InternalCompilerError("Internal error: newly created input socket has no Group Input output")


class _InterfaceSocketSelection:
    """Own saved provenance and retained native socket selection for one reconciliation."""

    def __init__(
        self,
        group: "NodeTree",
        class_schemas: Mapping[ClassType, str] | Iterable[tuple[ClassType, str]],
    ) -> None:
        """Capture saved class contracts and existing declaration provenance before any native mutation."""
        self.group = group
        self.previous_classes = read_class_socket_contracts(self.group, verify_saved=True)
        self.schemas = dict(class_schemas)
        self.old = [item for item in _tree_interface(self.group).items_tree if _is_socket_item(item)]
        self.provenance = _get_group_input_declarations(self.group)
        self.by_locator = {_interface_socket_key(self.group, item): item for item in self.old if item.in_out == "INPUT"}
        self.by_declaration: dict[str | None, NodeTreeInterfaceSocket | None] = {
            key: self.by_locator.get((record["display_name"], record["socket_type"], record["occurrence"]))
            for key, record in self.provenance.items()
        }
        self.declared_old = {item.identifier for item in self.by_declaration.values() if item is not None}
        self.used = set()

    def _compatible(self, item: "NodeTreeInterfaceSocket", typ: RuntimeType) -> bool:
        """Require the saved nominal class identity and schema to match the requested socket."""
        desired = (typ, self.schemas[typ]) if isinstance(typ, ClassType) else None
        return self.previous_classes.get((item.in_out, item.identifier)) == desired

    def _choose(
        self,
        direction: Literal["INPUT", "OUTPUT"],
        label: str,
        typ: RuntimeType,
        declaration: InputDeclarationId | None = None,
    ) -> "NodeTreeInterfaceSocket | None":
        """Prefer exact declaration provenance, then one unambiguous compatible physical fallback."""
        native_type = socket_type_for_nf_type(typ)
        key = declaration.stable_key() if declaration is not None else None
        prior = self.by_declaration.get(key)
        if prior is not None:
            if _interface_socket_type_name(prior) == native_type and prior.identifier not in self.used and self._compatible(prior, typ):
                return prior
            return None
        matches = [item for item in self.old if item.in_out == direction
                   and item.name == label and _interface_socket_type_name(item) == native_type
                   and item.identifier not in self.used and item.identifier not in self.declared_old and self._compatible(item, typ)]
        return matches[0] if len(matches) == 1 else None

    def socket(
        self,
        direction: Literal["INPUT", "OUTPUT"],
        label: str,
        typ: RuntimeType,
        declaration: InputDeclarationId | None = None,
    ) -> "NodeTreeInterfaceSocket":
        """Retain or allocate a real native interface item without predicting its identifier."""
        item = self._choose(direction, label, typ, declaration)
        if item is None:
            item = _new_interface_socket(self.group,
                name=label, in_out=direction, socket_type=socket_type_for_nf_type(typ),
            )
        item.name = label
        self.used.add(item.identifier)
        return item

    def remove_unused(self) -> None:
        """Remove only old sockets not selected for the final input and output contracts."""
        for item in self.old:
            if item.identifier not in self.used:
                _tree_interface(self.group).remove(item)


def _layout_group_interface(
    group: "NodeTree",
    inputs: Sequence[GroupInputContract],
    in_items: list["NodeTreeInterfaceSocket"],
    out_items: list["NodeTreeInterfaceSocket"],
    panels: Sequence[IRPanelDeclaration],
) -> None:
    """Flatten retained sockets, restore output/input order and apply the source-ordered panel layout."""
    for item in tuple(_tree_interface(group).items_tree):
        if item.item_type == "PANEL":
            _tree_interface(group).remove(item, move_content_to_parent=True)
    for index, item in enumerate(out_items + in_items):
        _tree_interface(group).move(item, index)
    by_origin = {contract.interface_origin: item for contract, item in zip(inputs, in_items)
                 if contract.interface_origin is not None}
    for panel in panels:
        _create_interface_panel(group, [by_origin[origin] for origin in panel.member_origins],
                                panel.name, collapsed=panel.collapsed)


def _apply_interface_input_defaults(
    group: "NodeTree",
    inputs: Sequence[GroupInputContract],
    in_items: list["NodeTreeInterfaceSocket"],
) -> None:
    """Reset declaration metadata and apply defaults against the final realized socket positions."""
    group[INPUT_DEFAULTS_PROP] = {}
    if INPUT_DECLARATIONS_PROP in group:
        del group[INPUT_DECLARATIONS_PROP]
    native_defaults = {
        NFType.FLOAT: 0.0, NFType.INT: 0, NFType.BOOL: False,
        NFType.VECTOR: (0.0, 0.0, 0.0), NFType.ROTATION: (0.0, 0.0, 0.0),
        NFType.COLOR: (0.0, 0.0, 0.0, 1.0), NFType.STRING: "",
    }
    for contract, item in zip(inputs, in_items):
        label, typ = contract.display_name, contract.typ
        default = contract.default if contract.has_default else None
        decl = contract.interface_origin
        physical_default = default if default is not None else cast(Mapping[RuntimeType, object], native_defaults).get(typ)
        if physical_default is not None:
            if not _set_socket_default(item, physical_default):
                raise CompileError(f"Failed to apply {cast(NFType, typ).value} interface default")
        elif typ in {NFType.OBJECT, NFType.MATERIAL}:
            cast(_WritableDefaultSocket, item).default_value = None
        if isinstance(decl, InputDeclarationId):
            _record_group_input_declaration(group, decl, label, physical_type(typ), default, interface_item=item)
        elif default is not None:
            _record_group_input_default(group, label, cast(NFType, typ), default, interface_item=item)


def reconcile_group_interface(
    group: "NodeTree",
    inputs: Sequence[GroupInputContract],
    outputs: Sequence[GroupOutputContract],
    *,
    panels: Sequence[IRPanelDeclaration] = (),
    class_schemas: Mapping[ClassType, str] | Iterable[tuple[ClassType, str]] = (),
) -> "tuple[tuple[NodeTreeInterfaceSocket, ...], tuple[NodeTreeInterfaceSocket, ...]]":
    """Reconcile a function's declared interface in its native working tree.

    Consume GroupInputContract and GroupOutputContract records directly.
    Preserve unambiguous native socket IDs, then resolve panel layout and
    record fresh provenance from the final schema.
    """
    selection = _InterfaceSocketSelection(group, class_schemas)
    in_items = [selection.socket("INPUT", contract.display_name, contract.typ,
                       contract.interface_origin if isinstance(contract.interface_origin, InputDeclarationId) else None)
                for contract in inputs]
    out_items = [selection.socket("OUTPUT", contract.display_name, contract.typ) for contract in outputs]
    selection.remove_unused()
    _layout_group_interface(group, inputs, in_items, out_items, panels)
    _apply_interface_input_defaults(group, inputs, in_items)
    write_class_socket_contracts(group, [
        (item, contract.typ, selection.schemas[contract.typ])
        for contracts, items in ((inputs, in_items), (outputs, out_items))
        for contract, item in zip(contracts, items) if isinstance(contract.typ, ClassType)
    ])
    return tuple(in_items), tuple(out_items)


def _is_root_interface_item(item: NodeTreeInterfaceItem) -> bool:
    """Return whether a Blender interface item is attached to the implicit root panel."""
    parent = getattr(item, "parent", None)
    if parent is None:
        return True
    return getattr(parent, "name", "") == ""


def _create_interface_panel(
    group: NodeTree, sockets: Sequence[NodeTreeInterfaceSocket], name: str, *, collapsed: bool
) -> NodeTreeInterfacePanel:
    """Create one root native interface panel and move validated input sockets into it."""
    sockets = list(sockets)
    if not sockets:
        raise CompileError("panel() requires at least one input")
    if not isinstance(name, str) or not name:
        raise CompileError("panel() name must be a non-empty string")

    for item in getattr(_tree_interface(group), "items_tree", []):
        if (
            getattr(item, "item_type", None) == "PANEL"
            and _is_root_interface_item(item)
            and getattr(item, "name", None) == name
        ):
            raise CompileError(f'panel() duplicate panel name: {name}')

    for socket in sockets:
        if getattr(socket, "item_type", None) != "SOCKET" or getattr(socket, "in_out", None) != "INPUT":
            raise CompileError("panel() can contain only group input sockets")
        if not _is_root_interface_item(socket):
            raise CompileError(f'panel() input {getattr(socket, "name", "<unnamed>")} already belongs to a panel')

    panel = _tree_interface(group).new_panel(name=name, description="", default_closed=bool(collapsed))
    for index, socket in enumerate(sockets):
        _tree_interface(group).move_to_parent(socket, panel, index)
    return panel


__all__ = [
    "_json_safe_default",
    "_set_socket_default",
    "_record_group_input_default",
    "_record_group_input_declaration",
    "_idprop_to_plain",
    "_get_group_input_defaults",
    "_get_group_input_declarations",
    "_interface_socket_key",
    "_create_interface_panel",
]
