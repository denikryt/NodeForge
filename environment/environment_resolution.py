"""Build immutable package/catalog selections for one compilation session."""

from __future__ import annotations

from ..core.source_catalog import LibraryEntryRecord

from dataclasses import dataclass
from typing import Mapping

from ..core.errors import CompileError, InternalCompilerError
from . import packages, catalog, local_sources
from .resolved_environment import _freeze_package_selection, ResolvedEnvironment
from ..semantic.source_environment import (
    PackageCallableExport, ResolvedCatalog, ResolvedCatalogFailure, ResolvedCompileErrorFailure,
    ResolvedOSErrorFailure, ResolvedPackageNamespace,
)

from ..extensions.registry import ExtensionOwnerSession, ExtensionRegistry, capture_owner_code_snapshot
from ..core.compiler_identities import library_owner_key, system_owner_key, ModuleId
from ..semantic.source_modules import parse_source_module
from ..core.local_index import ExamplesSourceIndex, LocalSourceIndex
from .local_runtime import capture_local_runtime_session, local_runtime_owner_key
from ..core.extension_contracts import ExtensionCallableId

def _resolved_failure_from_exception(exc: Exception) -> ResolvedCatalogFailure:
    """Detach one supported discovery/normalization failure for catalog replay."""
    if isinstance(exc, CompileError):
        return ResolvedCompileErrorFailure(tuple(exc.args))
    if isinstance(exc, OSError):
        return ResolvedOSErrorFailure(
            exception_type=type(exc),
            exception_args=tuple(exc.args),
            errno=exc.errno,
            strerror=exc.strerror,
            filename=exc.filename,
            filename2=exc.filename2,
            winerror=getattr(exc, "winerror", None),
        )
    return ResolvedCompileErrorFailure((str(exc),))



class _EnvironmentResolver:
    """Own captured inputs and pending namespace assembly for one resolution attempt."""

    def __init__(self, *, capture_local: bool) -> None:
        """Capture one attempt in the original discovery order, including optional eager Local capture."""
        self._capture_package_records()
        self._capture_catalog_records()
        self.local_catalog = _capture_local_catalog() if capture_local else None
        self._capture_system_sessions()
        self._capture_library_sessions()
        self._index_package_records()

    def _capture_package_records(self) -> None:
        """Capture the manifest inventory once, validate import ownership and derive system records."""
        self.manifests = tuple(packages.active_package_manifest_snapshot())
        self.manifests_by_id = {manifest.package_id: manifest for manifest in self.manifests}
        import_owners: dict[str, str] = {}
        for manifest in self.manifests:
            previous = import_owners.get(manifest.import_name)
            if previous is not None and previous != manifest.package_id:
                raise CompileError(
                    f"Package import name {manifest.import_name!r} is owned by both {previous} and {manifest.package_id}"
                )
            import_owners[manifest.import_name] = manifest.package_id

        self.raw_system_records = tuple(packages.system_package_records_from_manifests(self.manifests))

    def _capture_catalog_records(self) -> None:
        """Capture each Functions and Examples root once with its deferred discovery failures."""
        self.raw_candidates: dict[str, tuple[object, ...]] = {}
        self.examples_directories, self.examples_positions = [], []
        self.discovery_failures: dict[str, Exception] = {}
        self.deferred_package_discovery_failures: dict[tuple[str, str], Exception] = {}
        for namespace in ("functions", "examples"):
            collected: list[object] = []
            if namespace == "examples":
                try:
                    inventory = catalog.candidate_records_from_inputs(
                        namespace, package_roots=(), include_builtin_catalog=True,
                    )
                    collected.extend(inventory)
                    self.examples_directories.extend(("", path, origin) for path, origin in getattr(inventory, "directories", ()))
                    self.examples_positions.extend(("", path, name, origin) for path, name, origin in getattr(inventory, "source_positions", ()))
                except (CompileError, OSError) as exc:
                    self.discovery_failures[namespace] = exc
            for root in packages.library_roots_from_manifests(namespace, self.manifests):
                try:
                    if namespace == "examples":
                        inventory = catalog.candidate_records_from_inputs(
                            namespace, package_roots=(root,), include_builtin_catalog=False,
                        )
                        collected.extend(inventory)
                        self.examples_directories.extend((root.package_id, path, origin) for path, origin in getattr(inventory, "directories", ()))
                        self.examples_positions.extend((root.package_id, path, name, origin) for path, name, origin in getattr(inventory, "source_positions", ()))
                    else:
                        collected.extend(catalog.candidate_records_from_inputs(
                            namespace, package_roots=(root,), include_builtin_catalog=False,
                        ))
                except (CompileError, OSError) as exc:
                    self.deferred_package_discovery_failures[(namespace, root.package_id)] = exc
            self.raw_candidates[namespace] = tuple(collected)

    def _capture_system_sessions(self) -> None:
        """Snapshot system owners and retain the first failure for each package."""
        self.system_sessions: dict[tuple[str, ...], ExtensionOwnerSession] = {}
        self.system_snapshot_failures: dict[str, Exception] = {}
        for record in self.raw_system_records:
            try:
                snapshot = capture_owner_code_snapshot(system_owner_key(record), record.root)
                self.system_sessions[system_owner_key(record)] = ExtensionOwnerSession(snapshot)
            except (CompileError, OSError) as exc:
                self.system_snapshot_failures.setdefault(record.package_id, exc)

    def _capture_library_sessions(self) -> None:
        """Snapshot native catalog owners without normalizing or admitting their exports."""
        self.library_sessions: dict[tuple[str, ...], ExtensionOwnerSession] = {}
        self.deferred_library_failures: dict[tuple[str, ...], Exception] = {}
        for namespace in ("functions", "examples"):
            for record in self.raw_candidates.get(namespace, ()):
                if getattr(record, "interface_path", None) is None or getattr(record, "source_path", None) is not None:
                    continue
                key = library_owner_key(record)
                try:
                    snapshot = capture_owner_code_snapshot(key, record.interface_path.parent)
                    self.library_sessions[key] = ExtensionOwnerSession(snapshot)
                except (CompileError, OSError) as exc:
                    self.deferred_library_failures[key] = exc

    def _index_package_records(self) -> None:
        """Group the captured system and Functions records by manifest owner."""
        self.systems_by_package: dict[str, list[object]] = {package_id: [] for package_id in self.manifests_by_id}
        for record in self.raw_system_records:
            self.systems_by_package.setdefault(record.package_id, []).append(record)
        self.functions_by_package: dict[str, list[object]] = {package_id: [] for package_id in self.manifests_by_id}
        for record in self.raw_candidates.get("functions", ()):
            self.functions_by_package.setdefault(record.package_id, []).append(record)

    def _freeze_package_sources(self, package_id, manifest):
        """Freeze all package source declarations before any export is normalized."""
        frozen_sources = {}
        functions_root = manifest.root_for("functions")
        for record in self.functions_by_package.get(package_id, ()):
            source_path = getattr(record, "source_path", None)
            if source_path is None:
                continue
            if getattr(record, "interface_path", None) is not None:
                raise CompileError(f"Unsupported mixed source.nf and interface.py owner: {package_id}/{record.name}")
            if source_path.suffix != ".nf":
                raise CompileError(f"Unsupported legacy package source suffix: {source_path.name}")
            if functions_root is None:
                raise CompileError(f"Package {package_id} has no Functions source root")
            physical = source_path.resolve()
            try:
                relative = physical.relative_to(functions_root.resolve())
            except ValueError as exc:
                raise CompileError(f"Package Functions source escapes its declared root: {physical}") from exc
            module_id = ModuleId("PACKAGE", relative.as_posix(), package_id)
            frozen_sources[record] = parse_source_module(
                source_path.read_text(encoding="utf-8"), module_id
            )
        return frozen_sources

    def _publish_export(
        self, package_id: str, canonical: dict[str, PackageCallableExport], export: PackageCallableExport,
    ) -> None:
        """Reject a duplicate canonical callable before publishing it into the pending package."""
        previous = canonical.get(export.qualified_name)
        if previous is not None:
            raise CompileError(
                f"Duplicate package callable {export.qualified_name!r} inside {package_id}: "
                f"{previous.record or previous.extension_callable_id} and "
                f"{export.record or export.extension_callable_id}"
            )
        canonical[export.qualified_name] = export

    def _collect_system_exports(self, package_id, canonical, package_sessions):
        """Normalize captured systems into pending canonical exports and owner sessions."""
        for record in self.systems_by_package.get(package_id, ()):
            session = self.system_sessions[system_owner_key(record)]
            families, _refs = session.normalize_interface()
            package_sessions.append(session)
            for callable_id in families:
                self._publish_export(package_id, canonical, PackageCallableExport(
                    package_id, callable_id.name, extension_callable_id=callable_id,
                ))

    def _collect_source_exports(self, package_id, record, owner, source_snapshot, canonical, class_exports):
        """Publish frozen source classes and callable identities into the pending package."""
        for name, declaration in source_snapshot.classes.items():
            path = f"{owner}.{name}"
            if path in class_exports:
                raise CompileError(f"Duplicate package class {path!r}")
            class_exports[path] = declaration.typ
        for name in source_snapshot.definitions:
            self._publish_export(package_id, canonical, PackageCallableExport(
                package_id, name, record=record,
                definition=source_snapshot.definition_ref(name),
                source_snapshot=source_snapshot,
                qualified_name=f"{owner}.{name}",
            ))

    def _native_function_identity(self, record, package_sessions):
        """Validate a captured native Functions owner before selecting its sole callable."""
        key = library_owner_key(record)
        deferred = self.deferred_library_failures.get(key)
        if deferred is not None:
            raise deferred
        session = self.library_sessions.get(key)
        if session is None:
            raise CompileError(f"Extension library owner {record.name!r} has no captured owner snapshot")
        families, _refs = session.normalize_interface()
        family_names = [callable_id.name for callable_id in families]
        if family_names != [record.name]:
            raise CompileError(
                f"Native-only functions extension {record.name!r} must declare exactly one EXTENSIONS key with the same name"
            )
        extension_callable_id = next(iter(families))
        package_sessions.append(session)
        return extension_callable_id

    def _collect_function_exports(self, package_id, frozen_sources, canonical, class_exports, package_sessions):
        """Assemble source and native Functions exports from captured records in discovery order."""
        for record in self.functions_by_package.get(package_id, ()):
            owner = ".".join(filter(None, (record.folder_path.replace("/", "."), record.name)))
            source_snapshot = frozen_sources.get(record)
            if source_snapshot is not None:
                self._collect_source_exports(package_id, record, owner, source_snapshot, canonical, class_exports)
                continue
            name = record.name
            extension_callable_id = None
            if getattr(record, "interface_path", None) is not None and getattr(record, "source_path", None) is None:
                extension_callable_id = self._native_function_identity(record, package_sessions)
            self._publish_export(package_id, canonical, PackageCallableExport(
                package_id, name, record=record,
                extension_callable_id=extension_callable_id, qualified_name=owner,
            ))

    def _build_package_namespace(self, package_id, manifest):
        """Build one complete pending namespace; failures escape before any package admission."""
        discovery_failure = self.deferred_package_discovery_failures.get(("functions", package_id))
        if discovery_failure is not None:
            raise discovery_failure
        snapshot_failure = self.system_snapshot_failures.get(package_id)
        if snapshot_failure is not None:
            raise snapshot_failure
        frozen_sources = self._freeze_package_sources(package_id, manifest)
        canonical: dict[str, PackageCallableExport] = {}
        class_exports = {}
        package_sessions: list[ExtensionOwnerSession] = []
        self._collect_system_exports(package_id, canonical, package_sessions)
        self._collect_function_exports(package_id, frozen_sources, canonical, class_exports, package_sessions)
        if set(canonical) & set(class_exports):
            raise CompileError("Conflicting package class and callable paths")
        namespace = ResolvedPackageNamespace(
            package_id=package_id,
            import_name=manifest.import_name,
            package_name=manifest.name,
            package_version=manifest.version,
            qualified_exports=canonical,
            class_exports=class_exports, source_modules={snapshot.module_id: snapshot for snapshot in frozen_sources.values()},
        )
        return namespace, package_sessions

    def _resolve_package_namespaces(self) -> None:
        """Publish successful namespaces and sessions atomically; preserve failed import reservations."""
        self.package_namespaces: dict[str, ResolvedPackageNamespace] = {}
        self.admitted_packages: set[str] = set()
        self.registry_sessions: list[ExtensionOwnerSession] = []
        for package_id in sorted(self.manifests_by_id):
            manifest = self.manifests_by_id[package_id]
            try:
                namespace, package_sessions = self._build_package_namespace(package_id, manifest)
            except (CompileError, OSError, packages.PackageError) as exc:
                # Preserve the manifest import reservation. Explicit access to this
                # package surfaces the captured error instead of "unknown package".
                self.package_namespaces[package_id] = ResolvedPackageNamespace(
                    package_id=package_id, import_name=manifest.import_name,
                    package_name=manifest.name, package_version=manifest.version,
                    qualified_exports={}, failure=_resolved_failure_from_exception(exc),
                )
                continue
            self.package_namespaces[package_id] = namespace
            self.admitted_packages.add(package_id)
            self.registry_sessions.extend(package_sessions)

    def _select_example_sessions(self, namespace, entries):
        """Validate captured native Examples owners before any selected session is admitted."""
        selected_sessions = []
        for record in entries.values():
            if getattr(record, "interface_path", None) is None or getattr(record, "source_path", None) is not None:
                continue
            key = library_owner_key(record)
            deferred = self.deferred_library_failures.get(key)
            if deferred is not None:
                raise deferred
            session = self.library_sessions.get(key)
            if session is None:
                raise CompileError(f"Extension library owner {record.name!r} has no captured owner snapshot")
            families, _refs = session.normalize_interface()
            if [callable_id.name for callable_id in families] != [record.name]:
                raise CompileError(
                    f"Native-only {namespace} extension {record.name!r} must declare exactly one EXTENSIONS key with the same name"
                )
            selected_sessions.append(session)
        return selected_sessions

    def _build_examples_catalog(self, namespace, candidates):
        """Build the immutable Examples index and select sessions from the same captured inventory."""
        legacy_records = tuple(record for record in candidates
                               if not record.folder_path and record.kind != "runtime")
        entries = catalog.unique_records_from_candidates(namespace, legacy_records)
        admitted = {"", *self.admitted_packages}
        discovered_dirs = tuple((path, origin) for pkg, path, origin in self.examples_directories if pkg in admitted)
        discovered_positions = tuple((path, name, origin) for pkg, path, name, origin in self.examples_positions if pkg in admitted)
        index = ExamplesSourceIndex.from_discovery(tuple(candidates), discovered_dirs, discovered_positions)
        selected_sessions = self._select_example_sessions(namespace, entries)
        return entries, index, selected_sessions

    def _resolve_catalogs(self) -> None:
        """Publish Examples entries and sessions together, or retain only their captured failure."""
        self.catalogs: dict[str, ResolvedCatalog] = {"functions": ResolvedCatalog("functions", {})}
        namespace = "examples"
        failure = self.discovery_failures.get(namespace)
        candidates = []
        if failure is None:
            for package_id in sorted(self.admitted_packages):
                deferred = self.deferred_package_discovery_failures.get((namespace, package_id))
                if deferred is not None:
                    failure = deferred
                    break
        if failure is None:
            for record in self.raw_candidates.get(namespace, ()):
                package_id = str(getattr(record, "package_id", ""))
                if package_id and package_id not in self.admitted_packages:
                    continue
                candidates.append(record)
        if failure is not None:
            self.catalogs[namespace] = ResolvedCatalog(
                namespace, {}, _resolved_failure_from_exception(failure)
            )
        else:
            try:
                entries, index, selected_sessions = self._build_examples_catalog(namespace, candidates)
            except (CompileError, OSError) as exc:
                self.catalogs[namespace] = ResolvedCatalog(
                    namespace, {}, _resolved_failure_from_exception(exc)
                )
            else:
                self.catalogs[namespace] = ResolvedCatalog(namespace, entries, examples_index=index)
                self.registry_sessions.extend(selected_sessions)

    def assemble(self):
        """Seal the admitted sessions, package namespaces and catalogs into the final selection."""
        registry = ExtensionRegistry(tuple(self.registry_sessions))
        return _ResolvedNonLocalParts(
            functions_catalog=self.catalogs["functions"],
            examples_catalog=self.catalogs["examples"],
            package_namespaces=self.package_namespaces,
            extension_registry=registry,
        ), self.local_catalog


def _resolve_environment_parts(*, capture_local: bool):
    """Resolve shared package/extension selections with optional eager Local capture."""
    resolver = _EnvironmentResolver(capture_local=capture_local)
    resolver._resolve_package_namespaces()
    resolver._resolve_catalogs()
    return resolver.assemble()


def _capture_local_catalog() -> ResolvedCatalog:
    """Capture a complete immutable Local inventory or a replayable failure."""

    try:
        roots, files = local_sources._catalog_input_paths()
        discovery = catalog.discover_local_sources(roots, files)
        index = LocalSourceIndex.from_discovery(*discovery)
        return ResolvedCatalog("local", {}, local_index=index)
    except (CompileError, OSError) as exc:
        return ResolvedCatalog("local", {}, _resolved_failure_from_exception(exc))


@dataclass(frozen=True)
class _ResolvedNonLocalParts:
    """Immutable package/extension selection shared by eager and compiler paths."""

    functions_catalog: ResolvedCatalog
    examples_catalog: ResolvedCatalog
    package_namespaces: Mapping[str, ResolvedPackageNamespace]
    extension_registry: object

    def __post_init__(self) -> None:
        """Validate catalogs and freeze package ownership at the resolution boundary."""
        if self.functions_catalog.namespace != "functions" or self.examples_catalog.namespace != "examples":
            raise ValueError("Non-Local catalog selection requires functions and examples")
        namespaces, import_index, registry = _freeze_package_selection(
            self.package_namespaces, self.extension_registry
        )
        object.__setattr__(self, "package_namespaces", namespaces)
        object.__setattr__(self, "_package_import_index", import_index)
        object.__setattr__(self, "extension_registry", registry)

    def package_by_import_name(self, import_name: str) -> ResolvedPackageNamespace | None:
        """Return the selected owner namespace without consulting package state."""
        package_id = self._package_import_index.get(import_name)
        return None if package_id is None else self.package_namespaces[package_id]


class _LocalCatalogSlot:
    """Capture Local once on semantic demand, including empty and failed results."""

    def __init__(self) -> None:
        """Start an unrequested slot owned by one root compilation attempt."""
        self._captured: ResolvedCatalog | None = None

    def get(self) -> ResolvedCatalog:
        """Publish one immutable capture result and reuse its exact object."""
        if self._captured is None:
            self._captured = _capture_local_catalog()
        return self._captured


class _LocalRuntimeRegistrySlot:
    """Accumulate explicitly selected trusted Local/Examples Python owners for one root attempt."""

    def __init__(self, base_registry: ExtensionRegistry) -> None:
        """Start with the immutable admitted package registry and no Local execution."""
        self.registry = base_registry
        self._sessions = {}
        self._base = base_registry

    def admit(self, record: LibraryEntryRecord) -> ExtensionCallableId:
        """Capture one selected owner without changing any prior frozen registry."""

        owner = local_runtime_owner_key(record)
        if owner not in self._sessions:
            callable_id, session = capture_local_runtime_session(record)
            candidate = self._base.with_owner_sessions((*self._sessions.values(), session))
            if not candidate.contains(callable_id):
                raise InternalCompilerError("Internal error: Local runtime callable is missing from overlay")
            self._sessions[owner] = session
            self.registry = candidate
        return ExtensionCallableId(owner, record.name)


@dataclass(frozen=True)
class _CompilationEnvironment:
    """Root-scoped non-Local selection with one semantic-demand Local slot."""

    _parts: _ResolvedNonLocalParts
    _local_slot: _LocalCatalogSlot
    _runtime_slot: _LocalRuntimeRegistrySlot

    @property
    def extension_registry(self) -> ExtensionRegistry:
        """Expose a sealed current registry including only selected Local runtime owners."""
        return self._runtime_slot.registry

    def admit_local_runtime(self, record: LibraryEntryRecord) -> ExtensionCallableId:
        """Prepare one explicitly selected owner before semantic call lowering."""
        return self._runtime_slot.admit(record)

    def catalog(self, namespace: str) -> ResolvedCatalog:
        """Select a catalog, capturing Local only when that namespace is requested."""
        if namespace == "local":
            return self._local_slot.get()
        if namespace == "functions":
            return self._parts.functions_catalog
        if namespace == "examples":
            return self._parts.examples_catalog
        raise CompileError(f"Unknown library catalog: {namespace}")

    def package_by_import_name(self, import_name: str) -> ResolvedPackageNamespace | None:
        """Delegate canonical package lookup to the captured non-Local selection."""
        return self._parts.package_by_import_name(import_name)

    def package_by_id(self, package_id: str) -> ResolvedPackageNamespace | None:
        """Look up an owner in the captured non-Local package selection."""
        return self._parts.package_namespaces.get(package_id)


def _make_compilation_environment() -> _CompilationEnvironment:
    """Create fresh package selections and an unrequested Local slot for a root."""
    parts, _local = _resolve_environment_parts(capture_local=False)
    return _CompilationEnvironment(parts, _LocalCatalogSlot(), _LocalRuntimeRegistrySlot(parts.extension_registry))


def resolve_environment() -> ResolvedEnvironment:
    """Resolve a complete eager package/extension/Local environment snapshot."""
    parts, local_catalog = _resolve_environment_parts(capture_local=True)
    assert local_catalog is not None
    return ResolvedEnvironment(
        catalogs={"functions": parts.functions_catalog,
                  "examples": parts.examples_catalog,
                  "local": local_catalog},
        package_namespaces=parts.package_namespaces,
        extension_registry=parts.extension_registry,
    )


__all__ = ["resolve_environment"]
