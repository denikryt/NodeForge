"""Nominal source record types and detached schema identities."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
from typing import Mapping, TypeAlias

from .compiler_identities import ModuleId, _canonical_json
from .nf_types import NFType, deserialize_nf_type, serialize_nf_type

from .result_keys import validate_named_result_key
from .value_defaults import canonicalize_group_input_default


@dataclass(frozen=True)
class ClassType:
    """Identify a class declaration independently of layout, aliases and revision."""

    module: ModuleId
    name: str

    def __post_init__(self) -> None:
        """Require a canonical source owner and one declaration identifier."""
        if not isinstance(self.module, ModuleId) or not isinstance(self.name, str) or not self.name.isidentifier():
            raise ValueError("ClassType requires a ModuleId and class identifier")

    def __str__(self) -> str:
        """Identify the declaration unambiguously in compiler diagnostics."""
        origin = f"{self.module.package_id}:{self.module.origin}" if self.module.package_id else self.module.origin
        return f"{self.name} ({self.module.kind}:{origin})"


RuntimeType: TypeAlias = NFType | ClassType


@dataclass(frozen=True)
class ClassField:
    """One ordered field contract, optionally carrying a detached CT default."""

    name: str
    typ: RuntimeType
    has_default: bool = False
    default: object | None = None

    def __post_init__(self) -> None:
        """Reject impossible field names, types and default shapes."""
        validate_named_result_key(self.name)
        if not self.name.isidentifier() or self.name == "Type":
            raise ValueError("Invalid class field name")
        if not isinstance(self.typ, RuntimeType):
            raise TypeError("Class field type must be NFType or ClassType")
        if type(self.has_default) is not bool:
            raise TypeError("Class field has_default must be bool")
        if self.has_default:
            if self.default is None or isinstance(self.typ, ClassType):
                raise ValueError("Class field cannot have this default")
            object.__setattr__(self, "default", canonicalize_group_input_default(self.typ, self.default))
        elif self.default is not None:
            raise ValueError("Class field without default must store None")


@dataclass(frozen=True)
class ClassLayout:
    """Freeze the complete immediate field layout of one declaration."""

    typ: ClassType
    fields: tuple[ClassField, ...]
    type_marker: str = field(init=False, repr=False)

    def __post_init__(self) -> None:
        """Require an ordered nonempty set of distinct fields."""
        object.__setattr__(self, "fields", tuple(self.fields))
        if not isinstance(self.typ, ClassType) or not self.fields or not all(isinstance(x, ClassField) for x in self.fields):
            raise ValueError("Class layout requires a class and one or more fields")
        if len({x.name for x in self.fields}) != len(self.fields):
            raise ValueError("Duplicate class field")
        object.__setattr__(self, "type_marker", class_type_marker(self.typ))


def physical_type(typ: RuntimeType) -> NFType:
    """Project a logical runtime type to its only native transport type."""
    if isinstance(typ, ClassType):
        return NFType.BUNDLE
    if not isinstance(typ, NFType):
        raise TypeError("typ must be NFType or ClassType")
    return typ


def runtime_type_payload(typ: RuntimeType):
    """Encode one logical type using the canonical built-in or source identity."""
    if isinstance(typ, ClassType):
        module = typ.module
        return {"class": {"module": {"kind": module.kind, "origin": module.origin, "package_id": module.package_id}, "name": typ.name}}
    return serialize_nf_type(typ)


def runtime_type_from_payload(payload) -> RuntimeType:
    """Decode one exact logical identity without converting classes to Bundle."""
    if isinstance(payload, str):
        return deserialize_nf_type(payload)
    if not isinstance(payload, dict) or set(payload) != {"class"}:
        raise ValueError("Invalid runtime type payload")
    record = payload["class"]
    if not isinstance(record, dict) or set(record) != {"module", "name"}:
        raise ValueError("Invalid class type payload")
    module = record["module"]
    if not isinstance(module, dict) or set(module) != {"kind", "origin", "package_id"}:
        raise ValueError("Invalid class module payload")
    return ClassType(ModuleId(**module), record["name"])


def class_type_key(typ: ClassType) -> str:
    """Return the canonical ordering key of a nominal class."""
    return _canonical_json(runtime_type_payload(typ))


def class_type_marker(typ: ClassType) -> str:
    """Return the native Type item independently of the class field schema."""
    digest = hashlib.sha256(typ.module.stable_key().encode("utf-8")).hexdigest()
    return f"NodeForge.{typ.name}@{digest}"


def is_class_schema_id(value) -> bool:
    """Check the versioned canonical digest encoding."""
    return isinstance(value, str) and value.startswith("v1:") and len(value) == 67 and all(c in "0123456789abcdef" for c in value[3:])


def class_schema_id(layout: ClassLayout, nested_ids: Mapping[ClassType, str]) -> str:
    """Hash immediate field rows using already-validated nested schema IDs."""
    rows = []
    for item in layout.fields:
        row = {"name": item.name, "type": runtime_type_payload(item.typ)}
        if isinstance(item.typ, ClassType):
            nested_id = nested_ids.get(item.typ)
            if not is_class_schema_id(nested_id):
                raise ValueError("Missing or invalid nested class schema ID")
            row["schema"] = nested_id
        rows.append(row)
    payload = {"version": 1, "type": runtime_type_payload(layout.typ), "fields": rows}
    return "v1:" + hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def source_argument_type_matches(expected: RuntimeType, actual: RuntimeType) -> bool:
    """Return whether one source-call argument satisfies an input semantic type."""
    if expected is NFType.FLOAT:
        return actual in {NFType.FLOAT, NFType.INT}
    if expected is NFType.INT:
        return actual is NFType.INT
    return expected == actual
