"""Persist detached logical class contracts on native Bundle interface sockets."""

import json

from .compiler_identities import _canonical_json
from .errors import CompileError
from .semantic.class_types import (
    ClassType, is_class_schema_id, runtime_type_payload, runtime_type_from_payload,
)

CLASS_SOCKET_CONTRACT_PROP = "nodeforge_class_socket_contract_v1"


def read_class_socket_contracts(group, *, verify_saved=False):
    """Return exact class contracts keyed by direction and realized native identifier."""
    physical = {(item.in_out, item.identifier): item for item in group.interface.items_tree
                if item.item_type == "SOCKET"}
    raw = group.get(CLASS_SOCKET_CONTRACT_PROP)
    try:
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
        schema_by_type = {}
        for typ, schema in result.values():
            if typ in schema_by_type and schema_by_type[typ] != schema:
                raise ValueError("Inconsistent class schema IDs")
            schema_by_type[typ] = schema
        if verify_saved:
            saved = group.get("nodeforge_function_interface_contract")
            if saved and (raw is not None or "class_type" in saved or "class_schema_id" in saved):
                prior = json.loads(saved)["sockets"]
                expected = [(item["class_type"], item["class_schema_id"])
                            for item in prior if "class_type" in item or "class_schema_id" in item]
                current = [(runtime_type_payload(typ), schema) for item in group.interface.items_tree
                           if item.item_type == "SOCKET"
                           and (item.in_out, item.identifier) in result
                           for typ, schema in (result[(item.in_out, item.identifier)],)]
                if expected != current:
                    raise ValueError("Missing or incompatible saved class socket contract")
            definition = group.get("nodeforge_module_definition")
            if isinstance(definition, str) and "v2:" in definition:
                from .compiler_identities import parse_module_definition_function_id
                from .semantic.source_callables import deserialize_module_parameter_signature
                function_id = parse_module_definition_function_id(definition)
                if function_id.signature.startswith("v2:"):
                    expected_types = [typ for _, typ in deserialize_module_parameter_signature(function_id.signature)
                                      if isinstance(typ, ClassType)]
                    actual_types = [typ for (direction, _), (typ, _) in result.items() if direction == "INPUT"]
                    if sorted(map(str, expected_types)) != sorted(map(str, actual_types)):
                        raise ValueError("Class socket metadata disagrees with saved module signature")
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
