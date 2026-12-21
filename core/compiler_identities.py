"""Canonical compiler-owned identities used across NodeForge compiler phases.

These records separate in-memory compiler identity from source spelling and
Blender persistence. ``BindingId`` and ``CallSiteId`` are compilation-local
scoped identities, while ``FunctionId.stable_key()`` preserves the existing
durable JSON identity contract for reusable function groups.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TypeAlias

from .extension_contracts import ExtensionCallableId

CORE_PACKAGE_ID = "__nodeforge_core__"
TEXT_MODULE_CONTEXT_PROP = "nodeforge_source_text_context_v1"
_LOCAL_FUNCTION_KIND = "LOCAL_DEF"
_LIBRARY_FUNCTION_KIND = "LIBRARY"
_MODULE_DEFINITION_KIND = "MODULE_DEF"


def _canonical_json(value) -> str:
    """Serialize *value* with the existing deterministic metadata JSON rules."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_library_package_id(package_id: str | None) -> str:
    """Return the durable package identifier used by imported function identity."""
    return str(package_id or CORE_PACKAGE_ID)


def system_owner_key(record) -> tuple[str, ...]:
    """Return the canonical semantic owner key for one package system record."""
    return ("system", str(record.package_id), str(record.system_id))


def library_owner_key(record) -> tuple[str, ...]:
    """Identify a native owner by its package and physical Functions directory.

    An existing root Functions/Examples owner keeps its original four-part key.
    Nested Functions owners append their relative parent directory, so equal
    owner leaf names in distinct namespaces never share a Python snapshot.
    """
    base = (
        "library",
        str(record.namespace),
        normalize_library_package_id(getattr(record, "package_id", "")),
        str(record.name),
    )
    parent = str(getattr(record, "folder_path", "") or "").replace("\\", "/")
    return base + (parent,) if record.namespace == "functions" and parent else base


@dataclass(frozen=True)
class ModuleId:
    """Identity of a source module, independent of its source text revision.

    The origin is an absolute canonical origin for Local/Examples, a relative
    module filename for a package, or a non-file context for ROOT_TEXT.
    """

    kind: str
    origin: str
    package_id: str = ""

    def __post_init__(self) -> None:
        """Reject ambiguous module identity forms at construction."""
        if self.kind not in {"LOCAL", "EXAMPLES", "PACKAGE", "ROOT_TEXT"}:
            raise ValueError(f"Unsupported module origin: {self.kind!r}")
        if not isinstance(self.origin, str) or not self.origin.strip():
            raise ValueError("ModuleId.origin must be a non-empty source origin")
        if self.kind == "PACKAGE" and not self.package_id:
            raise ValueError("Package module identity requires a package_id")
        if self.kind != "PACKAGE" and self.package_id:
            raise ValueError("Only package module identity may carry package_id")

    def stable_key(self) -> str:
        """Return a deterministic owner-independent module key."""
        return _canonical_json({"kind": self.kind, "origin": self.origin, "package_id": self.package_id})


def _is_declaration_path(name):
    """Validate a free declaration or canonical Class.method declaration path."""
    return isinstance(name, str) and len(name.split(".")) in (1, 2) and all(part.isidentifier() for part in name.split("."))


@dataclass(frozen=True)
class SourceDefinitionRef:
    """Identify a declared function within one canonical module."""

    module: ModuleId
    name: str

    def __post_init__(self) -> None:
        """Require a valid module and source function identifier."""
        if not isinstance(self.module, ModuleId):
            raise TypeError("SourceDefinitionRef.module must be ModuleId")
        if not _is_declaration_path(self.name):
            raise ValueError("SourceDefinitionRef.name must be a valid identifier")

    def stable_key(self) -> str:
        """Return a deterministic module-qualified definition key."""
        return _canonical_json({"module": self.module.stable_key(), "name": self.name})


@dataclass(frozen=True)
class BindingId:
    """Identify one mutable runtime binding slot within a compiler owner scope."""

    owner_scope: str
    local_id: int

    def __post_init__(self):
        """Reject invalid local binding indices."""
        if not isinstance(self.local_id, int) or isinstance(self.local_id, bool) or self.local_id < 0:
            raise ValueError("BindingId.local_id must be a non-negative integer")


@dataclass(frozen=True)
class InputDeclarationId:
    """Identify one explicit input or structured extension leaf across recompilations."""

    owner_scope: str
    target_name: str
    declaration_ordinal: int

    def __post_init__(self):
        """Reject malformed owner/target identities and declaration ordinals."""
        if not isinstance(self.owner_scope, str) or not self.owner_scope:
            raise ValueError("InputDeclarationId.owner_scope must be a non-empty string")
        if not isinstance(self.target_name, str) or not self.target_name:
            raise ValueError("InputDeclarationId.target_name must be a non-empty string")
        if (
            not isinstance(self.declaration_ordinal, int)
            or isinstance(self.declaration_ordinal, bool)
            or self.declaration_ordinal < 0
        ):
            raise ValueError("InputDeclarationId.declaration_ordinal must be a non-negative integer")

    def stable_key(self) -> str:
        """Return deterministic persisted identity independent of display metadata."""
        return _canonical_json({
            "owner_scope": self.owner_scope,
            "target_name": self.target_name,
            "declaration_ordinal": self.declaration_ordinal,
        })


InterfaceInputOrigin: TypeAlias = BindingId | InputDeclarationId


@dataclass(frozen=True)
class GroupCompilationIdentity:
    """Carry one final durable owner identity across semantic and backend phases."""

    root_owner_id: str | None
    owner_scope: str
    definition_owner: str
    declaration_owner: str
    physical_owner_scope: str | None = None

    def __post_init__(self) -> None:
        """Reject incomplete ownership data before semantic IDs are allocated."""
        if self.root_owner_id is not None and (not isinstance(self.root_owner_id, str) or not self.root_owner_id):
            raise ValueError("GroupCompilationIdentity.root_owner_id must be None or a non-empty string")
        for field_name in ("owner_scope", "definition_owner", "declaration_owner"):
            value = getattr(self, field_name)
            if not isinstance(value, str) or not value:
                raise ValueError(f"GroupCompilationIdentity.{field_name} must be a non-empty string")
        if self.physical_owner_scope is not None and (
            not isinstance(self.physical_owner_scope, str) or not self.physical_owner_scope
        ):
            raise ValueError("GroupCompilationIdentity.physical_owner_scope must be a non-empty string or None")


@dataclass(frozen=True)
class FunctionId:
    """Identify one reusable local or imported function specialization."""

    kind: str
    definition_owner: str = ""
    namespace: str = ""
    package_id: str = ""
    name: str = ""
    signature: str = ""
    source_origin: str = ""
    module: ModuleId | None = None

    def __post_init__(self):
        """Reject mixed field combinations outside the supported identity forms."""
        if self.kind == _LOCAL_FUNCTION_KIND:
            if not self.definition_owner or not self.name or self.namespace or self.package_id or self.source_origin or self.module is not None:
                raise ValueError("Invalid local FunctionId")
            return
        if self.kind == _LIBRARY_FUNCTION_KIND:
            if not self.namespace or not self.package_id or not self.name or self.definition_owner or self.signature or self.module is not None:
                raise ValueError("Invalid library FunctionId")
            if self.source_origin and self.namespace not in {"local", "examples"}:
                raise ValueError("Only Local and nested Examples identities may carry source_origin")
            return
        if self.kind == _MODULE_DEFINITION_KIND:
            if (not isinstance(self.module, ModuleId) or not _is_declaration_path(self.name)
                    or self.definition_owner or self.namespace or self.package_id or self.source_origin):
                raise ValueError("Invalid module-definition FunctionId")
            return
        raise ValueError(f"Unsupported FunctionId kind: {self.kind!r}")

    def stable_key(self) -> str:
        """Return the exact durable JSON identity used by existing metadata/hashes."""
        if self.kind == _LOCAL_FUNCTION_KIND:
            return _canonical_json({
                "kind": self.kind,
                "definition_owner": self.definition_owner,
                "name": self.name,
                "signature": self.signature,
            })
        if self.kind == _MODULE_DEFINITION_KIND:
            return _canonical_json({
                "kind": self.kind, "module": self.module.stable_key(),
                "name": self.name, "signature": self.signature,
            })
        fields = {
            "kind": self.kind, "namespace": self.namespace,
            "package_id": self.package_id, "name": self.name,
        }
        if self.source_origin:
            fields["source_origin"] = self.source_origin
        return _canonical_json(fields)


@dataclass(frozen=True)
class CallSiteId:
    """Identify one owner-scoped reusable-function occurrence."""

    owner_scope: str
    callee: FunctionId
    ordinal: int

    def __post_init__(self):
        """Reject invalid occurrence indices or non-canonical callees."""
        if not isinstance(self.callee, FunctionId):
            raise TypeError("CallSiteId.callee must be a FunctionId")
        if not isinstance(self.ordinal, int) or isinstance(self.ordinal, bool) or self.ordinal < 0:
            raise ValueError("CallSiteId.ordinal must be a non-negative integer")


@dataclass(frozen=True)
class ExtensionCallSiteId:
    """Identify one physical extension occurrence without source-function identity."""

    owner_scope: str
    callee: ExtensionCallableId
    ordinal: int

    def __post_init__(self):
        """Reject partial owners, non-public callees and invalid occurrences."""
        if not isinstance(self.owner_scope, str) or not self.owner_scope:
            raise ValueError("ExtensionCallSiteId.owner_scope must be a non-empty string")
        if not isinstance(self.callee, ExtensionCallableId):
            raise TypeError("ExtensionCallSiteId.callee must be ExtensionCallableId")
        if type(self.ordinal) is not int or self.ordinal < 0:
            raise ValueError("ExtensionCallSiteId.ordinal must be a non-negative integer")


def inline_expansion_owner_scope(call_site: CallSiteId) -> str:
    """Name an in-memory inline body by its exact semantic call occurrence.

    This is an ephemeral semantic scope, never a physical Blender group key.
    """
    if not isinstance(call_site, CallSiteId):
        raise TypeError("Inline expansion requires CallSiteId")
    return _canonical_json({
        "kind": "INLINE", "parent_scope": call_site.owner_scope,
        "callee": call_site.callee.stable_key(), "ordinal": call_site.ordinal,
    })


def module_definition_function_id(definition: SourceDefinitionRef, signature: str) -> FunctionId:
    """Identify an independently compiled definition and its resolved input types."""
    if not isinstance(definition, SourceDefinitionRef):
        raise TypeError("Module function identity needs a canonical SourceDefinitionRef")
    return FunctionId(kind=_MODULE_DEFINITION_KIND, module=definition.module,
                      name=definition.name, signature=str(signature))


def parse_module_definition_function_id(value: str) -> FunctionId:
    """Recover one complete MODULE_DEF owner from canonical Blender ID properties.

    Names of Blender datablocks and catalog entries are never used for lookup.
    Malformed or noncanonical metadata is rejected before source discovery.
    """
    from .errors import CompileError

    try:
        raw = json.loads(value)
        if not isinstance(raw, dict) or set(raw) != {'kind', 'module', 'name', 'signature'}:
            raise ValueError('Invalid module definition fields')
        module_raw = json.loads(raw['module'])
        if not isinstance(module_raw, dict) or set(module_raw) != {'kind', 'origin', 'package_id'}:
            raise ValueError('Invalid module identity fields')
        module = ModuleId(**module_raw)
        if raw['kind'] != _MODULE_DEFINITION_KIND:
            raise ValueError('Not a source module definition')
        function_id = module_definition_function_id(
            SourceDefinitionRef(module, raw['name']), raw['signature'],
        )
        if function_id.stable_key() != value:
            raise ValueError('Noncanonical module definition identity')
        return function_id
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise CompileError('Selected group has invalid MODULE_DEF source identity') from exc


def local_function_id(definition_owner: str, name: str, signature: str) -> FunctionId:
    """Construct the canonical identity for one local-function specialization."""
    return FunctionId(
        kind=_LOCAL_FUNCTION_KIND,
        definition_owner=str(definition_owner),
        name=str(name),
        signature=str(signature),
    )


def library_function_id(namespace: str, package_id: str | None, name: str) -> FunctionId:
    """Construct the canonical identity for one reusable imported function."""
    return FunctionId(
        kind=_LIBRARY_FUNCTION_KIND,
        namespace=str(namespace),
        package_id=normalize_library_package_id(package_id),
        name=str(name),
    )


def library_function_id_for_record(record) -> FunctionId:
    """Construct imported identity with mandatory canonical origin for Local sources."""
    if record.namespace == "examples" and getattr(record, "folder_path", ""):
        from .source_catalog import is_public_local_name
        from pathlib import PurePosixPath
        directory = PurePosixPath(record.folder_path)
        if (not all(is_public_local_name(part) for part in directory.parts)
                or record.source_path is None or record.source_path.suffix not in {".nf", ".nodeforge"}
                or not is_public_local_name(record.name)):
            raise ValueError("Nested Examples FunctionId requires a public relative source path")
        logical_path = str(directory / (record.name + record.source_path.suffix))
        return FunctionId(kind="LIBRARY", namespace="examples",
                          package_id=normalize_library_package_id(record.package_id),
                          name=record.name, source_origin=logical_path)
    if record.namespace != "local":
        return library_function_id(record.namespace, record.package_id, record.name)
    import os
    from .source_catalog import is_public_local_name

    origin = getattr(record, "source_origin", "")
    if (
        not origin
        or record.source_path is None
        or not record.source_path.is_absolute()
        or origin != os.path.normcase(os.path.normpath(str(record.source_path)))
        or not is_public_local_name(record.name)
    ):
        raise ValueError("Local FunctionId requires a canonical source record")
    return FunctionId(kind="LIBRARY", namespace="local",
                      package_id=normalize_library_package_id(record.package_id),
                      name=record.name, source_origin=origin)


__all__ = [
    "BindingId",
    "CallSiteId",
    "ExtensionCallSiteId",
    "CORE_PACKAGE_ID",
    "FunctionId",
    "GroupCompilationIdentity",
    "InputDeclarationId",
    "InterfaceInputOrigin",
    "ModuleId",
    "SourceDefinitionRef",
    "library_function_id",
    "library_function_id_for_record",
    "local_function_id",
    "normalize_library_package_id",
]
