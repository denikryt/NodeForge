"""Immutable package, catalog, and system selections for one compilation session."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, Never

from .errors import CompileError


_CATALOG_NAMES = frozenset({"functions", "examples", "local"})


@dataclass(frozen=True)
class ResolvedCompileErrorFailure:
    """Replay a deferred catalog CompileError without retaining traceback state."""

    exception_args: tuple[object, ...]

    def __post_init__(self) -> None:
        """Freeze the captured constructor arguments."""
        object.__setattr__(self, "exception_args", tuple(self.exception_args))

    def raise_error(self) -> Never:
        """Raise a fresh CompileError carrying the captured diagnostic."""
        raise CompileError(*self.exception_args)


@dataclass(frozen=True)
class ResolvedOSErrorFailure:
    """Replay a deferred filesystem error with its complete public diagnostic."""

    exception_type: type[OSError]
    exception_args: tuple[object, ...]
    errno: int | None
    strerror: str | None
    filename: object | None
    filename2: object | None
    winerror: int | None

    def __post_init__(self) -> None:
        """Validate the concrete error class and freeze constructor arguments."""
        if not isinstance(self.exception_type, type) or not issubclass(self.exception_type, OSError):
            raise TypeError("Resolved OSError failure requires an OSError subclass")
        object.__setattr__(self, "exception_args", tuple(self.exception_args))

    def raise_error(self) -> Never:
        """Raise a fresh filesystem error without adding absent path fields."""
        error = self.exception_type(*self.exception_args)
        error.errno = self.errno
        error.strerror = self.strerror
        if self.filename is not None:
            error.filename = self.filename
        if self.filename2 is not None:
            error.filename2 = self.filename2
        if self.winerror is not None:
            error.winerror = self.winerror
        raise error


ResolvedCatalogFailure = ResolvedCompileErrorFailure | ResolvedOSErrorFailure


@dataclass(frozen=True)
class ResolvedCatalog:
    """Immutable success or failure result for one public catalog namespace."""

    namespace: str
    entries: Mapping[str, "LibraryEntryRecord"]
    failure: ResolvedCatalogFailure | None = None
    local_index: object | None = None
    examples_index: object | None = None

    def __post_init__(self) -> None:
        """Validate record placement and defensively freeze the entry mapping."""
        if self.namespace not in _CATALOG_NAMES:
            raise CompileError(f"Unknown library catalog: {self.namespace}")
        copied = dict(self.entries)
        if self.local_index is not None:
            from .local_index import LocalSourceIndex
            if self.namespace != "local" or not isinstance(self.local_index, LocalSourceIndex) or self.failure is not None or copied:
                raise ValueError("Local index belongs only to a successful Local catalog")
        if self.examples_index is not None:
            from .local_index import ExamplesSourceIndex
            if self.namespace != "examples" or not isinstance(self.examples_index, ExamplesSourceIndex) or self.failure is not None:
                raise ValueError("Examples index requires a successful Examples catalog")
            if any(self.examples_index.find_origin(record.source_origin) is not record for record in copied.values()):
                raise ValueError("Examples legacy owners must share the selected directory snapshot")
        if self.failure is not None and copied:
            raise ValueError("Failed resolved catalog cannot contain partial entries")
        for name, record in copied.items():
            if record.namespace != self.namespace or record.name != name:
                raise ValueError("Resolved catalog record does not match its namespace/name key")
        object.__setattr__(self, "entries", MappingProxyType(copied))

    def _raise_if_failed(self) -> None:
        """Replay the stored discovery failure before exposing catalog data."""
        if self.failure is not None:
            self.failure.raise_error()

    def names(self) -> frozenset[str]:
        """Return immutable public names or replay the stored discovery failure."""
        self._raise_if_failed()
        return self.local_index.flat_names() if self.local_index is not None else frozenset(self.entries)

    def find(self, name: str) -> "LibraryEntryRecord | None":
        """Return one selected record or replay the stored discovery failure."""
        self._raise_if_failed()
        return self.local_index.find_flat_function(name) if self.local_index is not None else self.entries.get(name)

    def select_import(self, module: str, name: str, *, flat_only: bool = False):
        """Resolve explicit Examples members without modifying legacy star exports."""
        self._raise_if_failed()
        if self.namespace != "examples" or self.examples_index is None:
            raise ValueError("Selected Examples directory index is unavailable")
        if flat_only:
            return self.entries.get(name)
        if module == "examples":
            if name in self.entries:
                return self.entries[name]
            return self.examples_index.resolve_root_import(name)
        parent = self.examples_index.resolve_directory(tuple(module.split(".")[1:]))
        return self.examples_index.resolve_member(parent, name)

    def records(self) -> tuple["LibraryEntryRecord", ...]:
        """Return selected records in deterministic public-name order."""
        self._raise_if_failed()
        if self.local_index is not None:
            return self.local_index.all_records()
        if self.examples_index is not None:
            return self.examples_index.all_records()
        return tuple(sorted(self.entries.values(), key=lambda record: record.name.lower()))


@dataclass(frozen=True)
class PackageCallableExport:
    """One owner-qualified public callable slot in a resolved package namespace."""

    package_id: str
    name: str
    record: "LibraryEntryRecord | None" = None
    extension_callable_id: object | None = None
    definition: object | None = None
    source_snapshot: object | None = None
    qualified_name: str = ""

    def __post_init__(self) -> None:
        """Validate owner/name provenance without retaining implementation objects."""
        from .extensions.contracts import ExtensionCallableId

        if not isinstance(self.package_id, str) or not self.package_id:
            raise ValueError("package callable export requires package_id")
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("package callable export requires a public member name")
        if not self.qualified_name:
            object.__setattr__(self, "qualified_name", self.name)
        if self.qualified_name.split(".")[-1] != self.name:
            raise ValueError("package callable full path must end with its declared name")
        record = self.record
        extension_id = self.extension_callable_id
        if record is None and extension_id is None:
            raise ValueError("package callable export requires one semantic target")
        if record is not None:
            if (
                getattr(record, "namespace", None) != "functions"
                or (self.definition is None and getattr(record, "name", None) != self.name)
                or getattr(record, "package_id", None) != self.package_id
            ):
                raise ValueError("package callable export record does not match owner/member")
        if self.definition is not None or self.source_snapshot is not None:
            from .compiler_identities import SourceDefinitionRef
            from .semantic.source_modules import SourceModuleSnapshot
            if (not isinstance(self.definition, SourceDefinitionRef)
                    or not isinstance(self.source_snapshot, SourceModuleSnapshot)
                    or self.definition.module != self.source_snapshot.module_id
                    or self.source_snapshot.module_id.kind != "PACKAGE"
                    or self.source_snapshot.module_id.package_id != self.package_id
                    or self.definition.name != self.name
                    or self.definition.name not in self.source_snapshot.definitions
                    or record is None or getattr(record, "source_path", None) is None):
                raise ValueError("package callable definition must match a frozen package source module")
        if extension_id is not None:
            if not isinstance(extension_id, ExtensionCallableId) or extension_id.name != self.name:
                raise TypeError("package callable export extension target must match member name")
            owner = tuple(extension_id.owner)
            if self.package_id not in owner:
                raise ValueError("package callable export extension target does not match package owner")
        if record is not None and extension_id is not None and getattr(record, "source_path", None) is not None:
            raise ValueError("source-backed package export cannot also select an extension target")


@dataclass(frozen=True)
class ResolvedPackageNamespace:
    """Immutable class and callable namespace of one canonical package owner."""

    package_id: str
    import_name: str
    package_name: str
    package_version: str
    exports: Mapping[str, PackageCallableExport]
    failure: ResolvedCatalogFailure | None = None
    qualified_exports: Mapping[str, PackageCallableExport] | None = None
    short_ambiguities: Mapping[str, tuple[str, ...]] = field(init=False)
    class_exports: Mapping[str, object] = field(default_factory=dict)
    source_modules: Mapping[object, object] = field(default_factory=dict)
    short_class_exports: Mapping[str, object] = field(init=False)

    def __post_init__(self) -> None:
        """Freeze canonical exports and derive their eligible short aliases."""
        copied = dict(self.exports)
        qualified = dict(self.qualified_exports) if self.qualified_exports is not None else {
            export.qualified_name: export for export in copied.values()
        }
        if not self.package_id or not self.import_name:
            raise ValueError("resolved package namespace requires package_id and import_name")
        for name, export in copied.items():
            if name != export.name or export.package_id != self.package_id:
                raise ValueError("resolved package export key does not match package owner/member")
        for path, export in qualified.items():
            if path != export.qualified_name or export.package_id != self.package_id:
                raise ValueError("resolved canonical path does not match export owner")
        classes = dict(self.class_exports)
        modules = dict(self.source_modules)
        for export in qualified.values():
            if export.source_snapshot is not None:
                modules.setdefault(export.source_snapshot.module_id, export.source_snapshot)
        if set(classes) & set(qualified):
            raise ValueError("Conflicting class and function exports")
        if self.failure is not None and (copied or qualified or classes or modules):
            raise ValueError("Failed package namespace cannot publish partial exports")
        # Publish short aliases from the combined canonical namespace. Direct
        # callables win over root source declarations, then a unique leaf wins.
        candidates: dict[str, list[str]] = {}
        for path in (*qualified, *classes):
            candidates.setdefault(path.rsplit(".", 1)[-1], []).append(path)
        exports = {}
        short_classes = {}
        ambiguities = {}
        for name, paths in sorted(candidates.items()):
            roots = [
                path for path in paths
                if path.count(".") == 1
                and (path in classes or qualified[path].definition is not None)
            ]
            options = [name] if name in qualified else roots or paths
            if len(options) > 1:
                ambiguities[name] = tuple(sorted(paths))
            elif options[0] in classes:
                short_classes[name] = classes[options[0]]
            else:
                exports[name] = qualified[options[0]]
        object.__setattr__(self, "exports", MappingProxyType(exports))
        object.__setattr__(self, "short_class_exports", MappingProxyType(short_classes))
        object.__setattr__(self, "qualified_exports", MappingProxyType(qualified))
        object.__setattr__(self, "short_ambiguities", MappingProxyType(ambiguities))
        object.__setattr__(self, "class_exports", MappingProxyType(classes))
        object.__setattr__(self, "source_modules", MappingProxyType(modules))
        prefixes = {".".join(parts[:length]) for path in (*qualified, *classes)
                    for parts in [path.split(".")] for length in range(1, len(parts))}
        object.__setattr__(self, "namespace_prefixes", frozenset(prefixes))

    def find(self, name: str) -> PackageCallableExport | None:
        """Resolve an eligible short alias, reporting verified ambiguous owners."""
        if self.failure is not None:
            self.failure.raise_error()
        alternatives = self.short_ambiguities.get(name)
        if alternatives:
            raise CompileError(
                f"Ambiguous callable {name!r} in package {self.import_name}: "
                + ", ".join(f"{self.import_name}.{path}(...)" for path in alternatives)
            )
        return self.exports.get(name)

    def find_path(self, path: str) -> PackageCallableExport | None:
        """Return only an exact canonical export; never use a short-name fallback."""
        if self.failure is not None:
            self.failure.raise_error()
        return self.qualified_exports.get(path)

    def find_class(self, path):
        """Resolve exact or short class references in the same owner namespace."""
        if self.failure is not None:
            self.failure.raise_error()
        if "." in path:
            return self.class_exports.get(path)
        alternatives = self.short_ambiguities.get(path, ())
        if any(candidate in self.class_exports for candidate in alternatives):
            raise CompileError(f"Ambiguous class {path!r} in package {self.import_name}: " + ", ".join(alternatives))
        return self.short_class_exports.get(path)

    def canonical_records(self) -> tuple[PackageCallableExport, ...]:
        """Enumerate every canonical callable, including duplicate short leaves."""
        if self.failure is not None:
            self.failure.raise_error()
        return tuple(self.qualified_exports[path] for path in sorted(self.qualified_exports))


def _freeze_package_selection(package_namespaces, extension_registry):
    """Validate and freeze canonical package lookup and its extension registry."""
    from .extensions.registry import ExtensionRegistry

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
    extension_registry: object | None = None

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


__all__ = [
    "PackageCallableExport",
    "ResolvedCatalog",
    "ResolvedCatalogFailure",
    "ResolvedCompileErrorFailure",
    "ResolvedEnvironment",
    "ResolvedOSErrorFailure",
    "ResolvedPackageNamespace",
]
