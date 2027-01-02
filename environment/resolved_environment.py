"""Concrete immutable environment selection for one compilation session."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from ..core.errors import CompileError
from ..core.source_catalog import LibraryEntryRecord
from ..extensions.registry import ExtensionRegistry
from ..semantic.source_environment import ResolvedCatalog, ResolvedPackageNamespace, _CATALOG_NAMES


def _freeze_package_selection(package_namespaces, extension_registry):
    """Validate and freeze canonical package lookup and its extension registry."""
    namespaces = dict(package_namespaces)
    import_index: dict[str, str] = {}
    for package_id, namespace in namespaces.items():
        if not isinstance(namespace, ResolvedPackageNamespace) or namespace.package_id != package_id:
            raise ValueError("Resolved package namespace key does not match canonical package id")
        previous = import_index.get(namespace.import_name)
        if previous is not None and previous != package_id:
            raise ValueError("Resolved environment package import names must be unique")
        import_index[namespace.import_name] = package_id

    registry = extension_registry
    if registry is None:
        registry = ExtensionRegistry.empty()
    if not isinstance(registry, ExtensionRegistry):
        raise TypeError("extension_registry must be an ExtensionRegistry")
    for namespace in namespaces.values():
        for export in namespace.qualified_exports.values():
            callable_id = export.extension_callable_id
            if callable_id is not None and not registry.contains(callable_id):
                raise ValueError("Resolved package extension callable is missing from extension registry")

    return MappingProxyType(namespaces), MappingProxyType(import_index), registry


@dataclass(frozen=True)
class ResolvedEnvironment:
    """Immutable external callable selection shared by one root compilation."""

    catalogs: Mapping[str, ResolvedCatalog]
    package_namespaces: Mapping[str, ResolvedPackageNamespace] = field(default_factory=dict)
    extension_registry: ExtensionRegistry = field(default_factory=ExtensionRegistry.empty)

    def __post_init__(self) -> None:
        """Validate and freeze catalogs, owner-qualified packages, and extension registry."""
        catalogs = dict(self.catalogs)
        if frozenset(catalogs) != _CATALOG_NAMES:
            raise ValueError("Resolved environment requires functions, examples, and local catalogs")
        for namespace, catalog in catalogs.items():
            if catalog.namespace != namespace:
                raise ValueError("Resolved environment catalog key does not match catalog namespace")

        namespaces, import_index, registry = _freeze_package_selection(
            self.package_namespaces, self.extension_registry
        )

        object.__setattr__(self, "catalogs", MappingProxyType(catalogs))
        object.__setattr__(self, "package_namespaces", namespaces)
        object.__setattr__(self, "_package_import_index", import_index)
        object.__setattr__(self, "extension_registry", registry)

    def catalog(self, namespace: str) -> ResolvedCatalog:
        """Return one supported non-package/global catalog snapshot."""
        try:
            return self.catalogs[namespace]
        except KeyError as exc:
            raise CompileError(f"Unknown library catalog: {namespace}") from exc

    def package_by_import_name(self, import_name: str) -> ResolvedPackageNamespace | None:
        """Return the exact active package namespace for one source import name."""
        package_id = self._package_import_index.get(import_name)
        return None if package_id is None else self.package_namespaces[package_id]

    def package_by_id(self, package_id: str) -> ResolvedPackageNamespace | None:
        """Return the exact active package namespace for one canonical package id."""
        return self.package_namespaces.get(package_id)

    def package_function_record(self, package_id: str, name: str) -> "LibraryEntryRecord | None":
        """Return one exact source/native Functions record for a canonical package member."""
        namespace = self.package_by_id(package_id)
        if namespace is None:
            return None
        export = namespace.find_path(name) if "." in name else namespace.find(name)
        if export is None:
            return None
        return export.record

    def package_function_records(self) -> tuple["LibraryEntryRecord", ...]:
        """Return all package Functions records without collapsing same-named owners."""
        records = []
        for namespace in self.package_namespaces.values():
            for export in namespace.canonical_records():
                record = export.record
                if record is not None:
                    records.append(record)
        return tuple(
            sorted(
                records,
                key=lambda record: (
                    self.package_namespaces[record.package_id].import_name.lower(),
                    record.name.lower(),
                    record.package_id,
                ),
            )
        )


__all__ = ["ResolvedEnvironment"]
