"""Persist detached logical class contracts on native Bundle interface sockets."""

import json
from collections import Counter

from ..core.compiler_identities import _canonical_json, parse_module_definition_function_id
from ..core.errors import CompileError
from ..core.class_types import (
    ClassType, is_class_schema_id, runtime_type_payload, runtime_type_from_payload,
)

from .source_callables import deserialize_module_parameter_signature

FUNCTION_INTERFACE_CONTRACT_PROP = "nodeforge_function_interface_contract"
CLASS_SOCKET_CONTRACT_PROP = "nodeforge_class_socket_contract_v1"


def interface_contract_payload(group, contracts) -> dict:
    """Build the ordered interface snapshot from already decoded class rows."""
    sockets = []
    for item in getattr(group.interface, "items_tree", []):
        if getattr(item, "item_type", None) != "SOCKET":
            continue
        row = {
            "name": getattr(item, "name", ""),
            "in_out": getattr(item, "in_out", ""),
            "socket_type": getattr(item, "socket_type", "") or getattr(item, "bl_socket_idname", ""),
        }
        entry = contracts.get((getattr(item, "in_out", ""), getattr(item, "identifier", "")))
        if entry is not None:
            row["class_type"], row["class_schema_id"] = runtime_type_payload(entry[0]), entry[1]
        sockets.append(row)
    return {"schema": 1, "sockets": sockets}


def _decode_class_socket_rows(raw, physical):
    """Decode ordered rows and validate physical Bundle selectors and class schema IDs."""
    rows = [] if raw is None else json.loads(raw)
    if not isinstance(rows, list):
        raise ValueError("Expected class contract rows")
    result = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"direction", "identifier", "type", "schema"}:
            raise ValueError("Invalid class socket contract row")
        key = (row["direction"], row["identifier"])
        typ = runtime_type_from_payload(row["type"])
        item = physical.get(key)
        socket_type = None if item is None else (getattr(item, "socket_type", "") or getattr(item, "bl_socket_idname", ""))
        if key in result or not isinstance(typ, ClassType) or not is_class_schema_id(row["schema"]) or socket_type != "NodeSocketBundle":
            raise ValueError("Invalid class socket contract")
        result[key] = (typ, row["schema"])
    return result


def _validate_class_schema_ids(result) -> None:
    """Require one schema ID for each logical class type."""
    schema_by_type = {}
    for typ, schema in result.values():
        if typ in schema_by_type and schema_by_type[typ] != schema:
            raise ValueError("Inconsistent class schema IDs")
        schema_by_type[typ] = schema


def _read_saved_class_interface(group, raw):
    """Decode the captured saved payload and module signature with the original legacy fallback."""
    saved = group.get(FUNCTION_INTERFACE_CONTRACT_PROP)
    definition = group.get("nodeforge_module_definition")
    signature_types = None
    if isinstance(definition, str) and "v2:" in definition:
        function_id = parse_module_definition_function_id(definition)
        if function_id.signature.startswith("v2:"):
            signature_types = deserialize_module_parameter_signature(function_id.signature)
    prior = None
    if isinstance(saved, str) and saved:
        try:
            prior = json.loads(saved)
        except ValueError:
            if raw is not None or signature_types is not None or '"class_type"' in saved or '"class_schema_id"' in saved:
                raise
    has_saved_class_rows = isinstance(prior, dict) and isinstance(prior.get("sockets"), list) and any(
        isinstance(row, dict) and ("class_type" in row or "class_schema_id" in row)
        for row in prior["sockets"]
    )
    class_aware = raw is not None or signature_types is not None or has_saved_class_rows
    return saved, signature_types, prior, class_aware


def _validate_saved_class_interface(group, raw, physical, result) -> None:
    """Compare the complete socket snapshot before checking class signature multiplicities."""
    saved, signature_types, prior, class_aware = _read_saved_class_interface(group, raw)
    if class_aware:
        # Compare the entire native socket order, including untyped Bundle
        # sockets. A class row moved to a different identifier is corruption.
        if not isinstance(saved, str) or not saved:
            raise ValueError("Missing saved class interface contract")
        current = interface_contract_payload(group, result)
        if prior != current:
            raise ValueError("Missing or incompatible saved class socket contract")
        if signature_types is not None:
            expected = [typ for _, typ in signature_types if isinstance(typ, ClassType)]
            actual = [
                result[(item.in_out, item.identifier)][0]
                for item in physical.values() if item.in_out == "INPUT"
                and (item.in_out, item.identifier) in result
            ]
            # Panel layout can reorder physical inputs relative to the declaration.
            # Socket positions are checked above against the full saved snapshot.
            if Counter(expected) != Counter(actual):
                raise ValueError("Class socket metadata disagrees with saved module signature")


def read_class_socket_contracts(group, *, verify_saved=False):
    """Return exact class contracts keyed by direction and realized native identifier."""
    physical = {(item.in_out, item.identifier): item for item in group.interface.items_tree
                if item.item_type == "SOCKET"}
    raw = group.get(CLASS_SOCKET_CONTRACT_PROP)
    try:
        result = _decode_class_socket_rows(raw, physical)
        _validate_class_schema_ids(result)
        if verify_saved:
            _validate_saved_class_interface(group, raw, physical, result)
        return result
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise CompileError(f"Invalid NodeForge class socket metadata: {exc}") from exc


def write_class_socket_contracts(group, entries):
    """Publish one prepared contract for each realized class socket."""
    rows = [
        {"direction": item.in_out, "identifier": item.identifier,
         "type": runtime_type_payload(typ), "schema": schema}
        for item, typ, schema in entries
    ]
    if rows:
        group[CLASS_SOCKET_CONTRACT_PROP] = _canonical_json(rows)
        read_class_socket_contracts(group)
    elif CLASS_SOCKET_CONTRACT_PROP in group:
        del group[CLASS_SOCKET_CONTRACT_PROP]
