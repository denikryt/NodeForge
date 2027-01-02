"""Pure whole-group semantic preparation for NodeForge source-backed compilation."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import cast

from .builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from . import builtin_registry
from .call_resolution import CallableEnvironment
from .callable_contracts import GroupInterfaceContract
from ..core.compiler_identities import GroupCompilationIdentity, ModuleId, library_owner_key
from .constants import TYPE_TOKEN_NAMES, _ALLOWED_CONSTS
from ..core.errors import CompileError, InternalCompilerError
from ..core.class_types import ClassType
from ..core.extension_contracts import ExtensionCallableId
from .source_bindings import (
    LibraryBinding, PackageNamespaceBinding, LocalDirectoryNamespaceBinding,
    _validate_registered_name_bindings,
    SourceModuleNamespaceBinding, SourceDefinitionBinding,
)
from .parsing import FunctionImport, PackageImport, _assigned_names, _binding_names, _extract_function_imports, normalized_statements
from .source_modules import (
    SourceCallGraph, ResolvedSourceModule,
    parse_source_module,
    resolve_source_module,
    resolve_source_call_graph,
)
from .source_snapshots import SourceModuleSnapshot
from .residualization import PreprocessedBody
from .body import BodyOwner, BodyEntryState, CompileTimeEffects, BodyServices, BodyMode, lower_basic_body
from .ir import IRBody
from .services import LocalRuntimeAdmission, SourceEnvironment

from ..core.local_index import LocalDirectoryCandidate
from .source_callable_session import SourceCallableSession
from .runtime_capabilities import RuntimeRole
from .source_definition_contract import validate_source_definition_contract


@dataclass(frozen=True)
class SemanticGroupCompilation:
    """Capture one complete Blender-independent group compilation artifact."""

    source: str
    identity: GroupCompilationIdentity
    normalized_lowered_source: str
    body: IRBody
    interface: GroupInterfaceContract
    geometry_mode: bool
    extension_dependencies: tuple[tuple[tuple[str, ...], str], ...] = ()
    source_call_graph: SourceCallGraph | None = None

    def __post_init__(self) -> None:
        """Freeze owner-independent metadata and reject backend objects by construction."""
        if not isinstance(self.source, str):
            raise TypeError("SemanticGroupCompilation.source must be source text")
        if not isinstance(self.identity, GroupCompilationIdentity):
            raise TypeError("SemanticGroupCompilation.identity must be GroupCompilationIdentity")
        if not isinstance(self.normalized_lowered_source, str):
            raise TypeError("normalized_lowered_source must be a string")
        if not isinstance(self.body, IRBody):
            raise TypeError("SemanticGroupCompilation.body must be IRBody")
        if not isinstance(self.interface, GroupInterfaceContract):
            raise TypeError("SemanticGroupCompilation.interface must be GroupInterfaceContract")
        if not isinstance(self.geometry_mode, bool):
            raise TypeError("geometry_mode must be bool")
        rows = tuple((tuple(owner), fingerprint) for owner, fingerprint in self.extension_dependencies)
        if any(not owner or not all(isinstance(part, str) and part for part in owner) for owner, _ in rows):
            raise ValueError("extension dependency owners must be canonical non-empty string tuples")
        if any(not isinstance(fingerprint, str) or not fingerprint for _, fingerprint in rows):
            raise ValueError("extension dependency fingerprints must be non-empty strings")
        if len({owner for owner, _ in rows}) != len(rows):
            raise ValueError("extension dependency owner keys must be unique")
        if rows != tuple(sorted(rows, key=lambda row: row[0])):
            raise ValueError("extension dependency rows must be sorted by owner key")
        object.__setattr__(self, "extension_dependencies", rows)


class _ImportBindingResolver:
    """Select and admit imports against one frozen source environment and session."""

    def __init__(
        self, import_pairs, body_stmts, local_function_defs, resolved_environment: SourceEnvironment,
        inherited_imports, additional_reserved_names, inherited_local_namespaces, directory_bindings,
        allow_local_runtime, source_callable_session, class_bindings, type_only,
    ):
        """Borrow one frozen environment/session and initialize only call-local binding outputs."""
        self.import_pairs = import_pairs
        self.body_stmts = body_stmts
        self.local_function_defs = local_function_defs
        self.resolved_environment = resolved_environment
        self.inherited_imports = inherited_imports
        self.inherited_local_namespaces = inherited_local_namespaces
        self.directory_bindings = directory_bindings
        self.allow_local_runtime = allow_local_runtime
        self.source_callable_session = source_callable_session
        self.type_only = type_only
        self.imported: dict[str, LibraryBinding | SourceDefinitionBinding] = {}
        self.directories = {}
        self.classes = {} if class_bindings is None else class_bindings
        self.local_bindings = _binding_names(self.body_stmts)
        self.reserved_names = (
            set(builtin_registry.BUILTIN_NAMES)
            | {"output", "store", "panel"}
            | set(_ALLOWED_CONSTS)
            | set(TYPE_TOKEN_NAMES)
            | set(additional_reserved_names)
        )

    def _select_local_record(self, namespace, canonical_name, index):
        """Select a Local directory, file member or explicitly linked runtime owner."""
        source_member = None
        path = tuple(namespace.split(".")[1:])
        try:
            selected = index.resolve_path(path + (canonical_name,) if not path else path)
        except CompileError:
            # Explicitly linked runtime Python owners are index-addressable
            # even when not located inside a scanned Local root directory.
            runtime = index.find_flat_function(canonical_name) if not path else None
            if getattr(runtime, "kind", None) != "runtime":
                raise
            selected = runtime
        if path and not isinstance(selected, LocalDirectoryCandidate):
            # The module itself is a file; the imported name selects a def.
            record = selected
            source_member = canonical_name
        elif path:
            record = index.resolve_path(path + (canonical_name,))
        else:
            record = selected
        return record, source_member

    def _select_examples_record(self, namespace, canonical_name, catalog, index, flat_only):
        """Resolve Examples directory membership before file-qualified definition selection."""
        source_member = None
        path = tuple(namespace.split(".")[1:])
        if not path:
            record = catalog.select_import(namespace, canonical_name, flat_only=flat_only)
        else:
            # An Examples extension owner can occupy a file and directory
            # position simultaneously. Explicit directory-member imports
            # resolve the directory; a file-qualified member resolves the
            # module only when the path is not a directory.
            try:
                directory = index.resolve_directory(path)
            except CompileError:
                directory = None
            if directory is not None:
                record = index.resolve_member(directory, canonical_name)
            else:
                selected = index.resolve_path(path)
                if isinstance(selected, LocalDirectoryCandidate):
                    record = index.resolve_member(selected, canonical_name)
                else:
                    record = selected
                    source_member = canonical_name
        return record, source_member

    def _select_record(self, namespace, canonical_name, base_namespace, catalog, index, inherited_record, flat_only):
        """Select from the captured catalog/index and retain member provenance."""
        source_member = None
        if inherited_record is not None and index is not None:
            record = index.find_origin(inherited_record.source_origin)
        elif base_namespace == "local" and index is not None:
            return self._select_local_record(namespace, canonical_name, index)
        elif base_namespace == "examples" and index is not None:
            return self._select_examples_record(namespace, canonical_name, catalog, index, flat_only)
        elif index is not None:
            if namespace == "local":
                record = index.find_flat_function(canonical_name) if flat_only else index.resolve_root_import(canonical_name)
            else:
                parent = index.resolve_directory(tuple(namespace.split(".")[1:]))
                record = index.resolve_member(parent, canonical_name)
        else:
            if namespace.startswith(("local.", "examples.")):
                raise CompileError(f"{base_namespace.title()} directory imports require a captured {base_namespace.title()} source index")
            record = catalog.find(canonical_name)
        return record, source_member

    def _bind_source(self, base_namespace, source_member, record, exposed_name):
        """Capture a selected source revision, admit its contracts and validate source aliases."""
        if self.source_callable_session is None:
            capture_session = SourceCallableSession(resolved_environment=self.resolved_environment)
        else:
            capture_session = self.source_callable_session
        snapshot = capture_session.capture_source_module(record)
        if not self.type_only:
            capture_session.preflight_module_contracts(snapshot)
        if source_member is None:
            binding = SourceModuleNamespaceBinding(exposed_name, record, snapshot, namespace=base_namespace)
            if exposed_name in self.classes or exposed_name in self.imported or exposed_name in self.directories or exposed_name in self.local_bindings or exposed_name in self.local_function_defs or exposed_name in self.reserved_names:
                raise CompileError(f"{base_namespace.title()} module import alias {exposed_name!r} conflicts with an existing binding")
            self.directories[exposed_name] = binding
        else:
            if exposed_name in self.classes or exposed_name in self.imported or exposed_name in self.directories or exposed_name in self.local_bindings or exposed_name in self.local_function_defs or exposed_name in self.reserved_names:
                raise CompileError(f"{base_namespace.title()} function import alias {exposed_name!r} conflicts with an existing binding")
            if source_member in snapshot.classes:
                self.classes[exposed_name] = snapshot.classes[source_member].typ
            else:
                self.imported[exposed_name] = SourceDefinitionBinding(base_namespace, source_member, record, snapshot.definition_ref(source_member), snapshot)
        return

    def _bind_directory(self, base_namespace, index, record, exposed_name):
        """Validate directory names and borrow the exact selected index snapshot."""
        if exposed_name in self.classes or exposed_name in self.imported or exposed_name in self.directories:
            raise CompileError(f"Duplicate function import name: {exposed_name}")
        if exposed_name in _assigned_names(self.body_stmts) or exposed_name in self.local_function_defs:
            raise CompileError(f"Directory import name conflicts with local binding: {exposed_name}")
        if exposed_name in self.reserved_names:
            raise CompileError(f"Directory import name conflicts with reserved name: {exposed_name}")
        self.directories[exposed_name] = LocalDirectoryNamespaceBinding(
            exposed_name, index, record, expose_unqualified=False,
            namespace=base_namespace,
        )
        return

    def _publish_library_binding(
        self, namespace, canonical_name, record, extension_callable_id, exposed_name, inherited,
    ):
        """Validate exposed and inherited names before publishing one resolved catalog binding."""
        binding = LibraryBinding(namespace, canonical_name, record, extension_callable_id)
        if exposed_name in self.classes or exposed_name in self.imported or exposed_name in self.directories:
            if inherited and self.imported.get(exposed_name) == binding:
                return
            raise CompileError(f"Duplicate function import name: {exposed_name}")
        if exposed_name in self.local_bindings or exposed_name in self.local_function_defs:
            raise CompileError(f"Function import name conflicts with local binding: {exposed_name}")
        if exposed_name in self.reserved_names:
            raise CompileError(f"Function import name conflicts with reserved name: {exposed_name}")
        self.imported[exposed_name] = binding

    def _bind_library(self, base_namespace, canonical_name, record, exposed_name, inherited, flat_only):
        """Admit explicit runtime/native owners before ordinary library binding validation."""
        namespace = base_namespace
        extension_callable_id = None
        if getattr(record, "kind", None) == "runtime":
            if flat_only or inherited or not self.allow_local_runtime:
                raise CompileError("Python Mesh Compute requires an explicit import in the root .nf script")
            if not hasattr(self.resolved_environment, "admit_local_runtime"):
                raise CompileError(
                    "Python Mesh Compute must be compiled from a root .nf script "
                    "with Install Mesh Compute; it cannot be added as a library node group"
                )
            extension_callable_id = cast(LocalRuntimeAdmission, self.resolved_environment).admit_local_runtime(record)
        elif getattr(record, "interface_path", None) is not None and getattr(record, "source_path", None) is None:
            extension_callable_id = ExtensionCallableId(library_owner_key(record), canonical_name)
            if not self.resolved_environment.extension_registry.contains(extension_callable_id):
                raise InternalCompilerError("Internal error: selected native library extension is missing from registry")
        self._publish_library_binding(namespace, canonical_name, record, extension_callable_id, exposed_name, inherited)

    def _validate_pair(
        self, namespace, canonical_name, exposed_name, *, inherited=False, inherited_record=None,
        flat_only=False, has_explicit_alias=False,
    ):
        """Resolve a record and preserve source/directory/runtime admission and error order."""
        base_namespace = namespace.split(".")[0]
        catalog = self.resolved_environment.catalog(base_namespace)
        catalog._raise_if_failed()
        index = catalog.local_index if base_namespace == "local" else catalog.examples_index
        record, source_member = self._select_record(
            namespace, canonical_name, base_namespace, catalog, index, inherited_record, flat_only,
        )
        if record is None:
            raise CompileError(f"Unknown {namespace} import: {canonical_name}")
        if inherited_record is not None and inherited_record is not record:
            raise InternalCompilerError("Internal error: inherited library binding does not match resolved environment")
        source_path = getattr(record, "source_path", None)
        if (base_namespace in {"local", "examples"}
                and source_path is not None and source_path.suffix == ".nf"):
            return self._bind_source(base_namespace, source_member, record, exposed_name)
        if isinstance(record, LocalDirectoryCandidate):
            return self._bind_directory(base_namespace, index, record, exposed_name)
        if (base_namespace == "local" and source_path is not None
                and source_path.suffix == ".nodeforge"):
            raise CompileError("Legacy .nodeforge modules are unsupported; use .nf")
        return self._bind_library(base_namespace, canonical_name, record, exposed_name, inherited, flat_only)

    def _import_request(self, import_request):
        """Process one explicit request or the existing ordered star-import selection."""
        namespace = import_request.module
        if import_request.is_star:
            if namespace.split(".")[0] == "local":
                raise CompileError("Local star imports are unsupported; select a file module or an explicit function member")
            for library_name in sorted(self.resolved_environment.catalog(namespace).names(), key=str.lower):
                self._validate_pair(namespace, library_name, library_name, flat_only=True)
        else:
            self._validate_pair(namespace, import_request.canonical_name, import_request.exposed_name,
                          has_explicit_alias=import_request.has_explicit_alias)

    def _inherit_import(self, exposed_name, inherited_binding):
        """Reuse captured source members or require exact selected record identity."""
        if isinstance(inherited_binding, SourceDefinitionBinding):
            if exposed_name in self.classes or exposed_name in self.imported or exposed_name in self.directories or exposed_name in self.local_function_defs:
                raise CompileError(f"Inherited Local function {exposed_name!r} conflicts with a source declaration")
            self.imported[exposed_name] = inherited_binding
        elif isinstance(inherited_binding, LibraryBinding):
            self._validate_pair(
                inherited_binding.namespace,
                inherited_binding.canonical_name,
                exposed_name,
                inherited=True,
                inherited_record=inherited_binding.record,
            )
        else:
            raise InternalCompilerError("Internal error: inherited library binding is not owner-resolved")

    def _inherit_namespace(self, alias, binding):
        """Validate inherited source namespaces and preserve index identity checks."""
        if not isinstance(binding, (LocalDirectoryNamespaceBinding, SourceModuleNamespaceBinding)) or binding.source_name != alias:
            raise InternalCompilerError("Internal error: invalid inherited source namespace")
        if isinstance(binding, SourceModuleNamespaceBinding):
            if alias in self.classes or alias in self.directories or alias in self.imported or alias in self.local_function_defs or alias in self.reserved_names:
                raise CompileError(f"Inherited Local module {alias!r} conflicts with an existing binding")
            self.directories[alias] = binding
            return
        catalog = self.resolved_environment.catalog(binding.namespace)
        index = catalog.local_index if binding.namespace == "local" else catalog.examples_index
        if binding.index_snapshot is not index:
            raise InternalCompilerError(f"Internal error: inherited {binding.namespace.title()} namespace does not match resolved environment")
        if alias in self.classes or alias in self.imported or alias in self.reserved_names or alias in _assigned_names(self.body_stmts) or alias in self.local_function_defs:
            raise CompileError(f"Local namespace import name conflicts with source binding: {alias}")
        if alias in self.directories and self.directories[alias] != binding:
            raise CompileError(f"Duplicate Local namespace import name: {alias}")
        self.directories[alias] = binding

    def run(self):
        """Complete ordered import validation before updating the caller-owned directory output."""
        for import_request in self.import_pairs:
            self._import_request(import_request)
        for exposed_name, inherited_binding in dict(self.inherited_imports or {}).items():
            self._inherit_import(exposed_name, inherited_binding)
        for alias, binding in dict(self.inherited_local_namespaces or {}).items():
            self._inherit_namespace(alias, binding)
        if self.directory_bindings is not None:
            self.directory_bindings.update(self.directories)
        return self.imported


def _validate_import_bindings(
    import_pairs,
    body_stmts,
    local_function_defs,
    resolved_environment: SourceEnvironment,
    inherited_imports=None,
    additional_reserved_names=frozenset(),
    inherited_local_namespaces=None,
    directory_bindings=None,
    allow_local_runtime=True,
    source_callable_session=None,
    class_bindings=None,
    type_only=False,
):
    """Validate and return source-local namespace-aware catalog bindings."""
    return _ImportBindingResolver(
        import_pairs, body_stmts, local_function_defs, resolved_environment,
        inherited_imports, additional_reserved_names, inherited_local_namespaces,
        directory_bindings, allow_local_runtime, source_callable_session, class_bindings, type_only,
    ).run()


def _select_package_binding(import_name, exposed_name, resolved_environment: SourceEnvironment, inherited_binding):
    """Select the package namespace and verify inherited namespace identity."""
    namespace = resolved_environment.package_by_import_name(import_name)
    if namespace is None:
        raise CompileError(f"Unknown package import: {import_name}")
    binding = PackageNamespaceBinding(exposed_name, namespace)
    if inherited_binding is not None:
        if not isinstance(inherited_binding, PackageNamespaceBinding):
            raise InternalCompilerError("Internal error: inherited package binding is not resolved")
        if inherited_binding.namespace is not namespace or inherited_binding.source_name != exposed_name:
            raise InternalCompilerError("Internal error: inherited package binding does not match resolved environment")
    return namespace, binding


def _add_package_binding(
    import_name, exposed_name, resolved_environment: SourceEnvironment, bindings, package_ids,
    local_bindings, local_function_defs, reserved_names, *, inherited=False, inherited_binding=None,
):
    """Validate package aliases and exposed names before storing the selected namespace."""
    namespace, binding = _select_package_binding(import_name, exposed_name, resolved_environment, inherited_binding)
    existing = bindings.get(exposed_name)
    if existing is not None:
        if inherited and existing == binding:
            return
        raise CompileError(f"Duplicate package import name: {exposed_name}")
    existing_alias = package_ids.get(namespace.package_id)
    if existing_alias is not None and existing_alias != exposed_name:
        raise CompileError(
            f"Package {namespace.import_name!r} is already imported as {existing_alias!r}"
        )
    if exposed_name in local_bindings or exposed_name in local_function_defs:
        raise CompileError(f"Package import name conflicts with local binding: {exposed_name}")
    if exposed_name in reserved_names:
        raise CompileError(f"Package import name conflicts with reserved name: {exposed_name}")
    bindings[exposed_name] = binding
    package_ids[namespace.package_id] = exposed_name


def _validate_package_import_bindings(
    requests,
    body_stmts,
    local_function_defs,
    resolved_environment: SourceEnvironment,
    inherited_package_bindings=None,
):
    """Resolve exact package namespace imports for one source scope."""
    bindings: dict[str, PackageNamespaceBinding] = {}
    package_ids: dict[str, str] = {}
    local_bindings = _assigned_names(body_stmts)
    reserved_names = (
        set(builtin_registry.BUILTIN_NAMES)
        | {"output", "store", "panel"}
        | set(_ALLOWED_CONSTS)
        | set(TYPE_TOKEN_NAMES)
    )
    for request in requests:
        _add_package_binding(
            request.import_name, request.exposed_name, resolved_environment, bindings,
            package_ids, local_bindings, local_function_defs, reserved_names,
        )
    for exposed_name, inherited_binding in dict(inherited_package_bindings or {}).items():
        _add_package_binding(
            inherited_binding.namespace.import_name, exposed_name, resolved_environment,
            bindings, package_ids, local_bindings, local_function_defs, reserved_names,
            inherited=True, inherited_binding=inherited_binding,
        )
    return bindings


def _registered_name_labels(local_function_defs, imported_library_functions, package_namespaces, class_bindings=()):
    """Return active DSL-owned names and their established reservation labels."""
    labels = {}

    def add(names, label):
        """Add reservation labels without overriding an earlier ownership category."""
        for name in names:
            labels.setdefault(name, label)

    add(builtin_registry.BUILTIN_NAMES, "DSL builtin")
    add({"input"}, "DSL builtin")
    add({"output", "store", "panel"}, "reserved helper")
    add(_ALLOWED_CONSTS, "compile-time constant")
    add(TYPE_TOKEN_NAMES, "type token")
    add(imported_library_functions, "imported function")
    add(local_function_defs, "local function")
    add(class_bindings, "class type")
    return labels


def _without_definition_alias_declarations(stmts, resolved):
    """Exclude only validated alias declarations from reserved-name checking.

    An assignment to an established alias with an unrelated expression must
    still be rejected; earlier filtering by LHS alone could suppress it.
    """
    aliases = resolved.definition_aliases
    refs = resolved.definition_refs
    return [
        statement for statement in stmts
        if not (
            isinstance(statement, ast.Assign) and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and isinstance(statement.value, ast.Name)
            and statement.targets[0].id in aliases
            and refs.get(statement.value.id) == aliases[statement.targets[0].id]
        )
    ]


def _validate_interface_directive_placement(stmts):
    """Allow ``panel()`` only as a direct expression in the immediate group body."""
    def is_panel_call(node):
        """Return whether *node* is a direct call to the panel declaration builtin."""
        return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "panel"

    for stmt in stmts:
        if isinstance(stmt, ast.FunctionDef):
            # Function-body panel declarations are validated by its own signature frontend.
            continue
        direct_call = stmt.value if isinstance(stmt, ast.Expr) and is_panel_call(stmt.value) else None
        for node in ast.walk(stmt):
            if is_panel_call(node) and node is not direct_call:
                raise CompileError("panel() is a top-level interface declaration")


def resolve_module_callable_environment(source_module, resolved_environment: SourceEnvironment, source_callable_session):
    """Build import/definition bindings for a captured module without executing its body.

    The same import validators as direct source compilation supply the lexical
    environment for a selected module function. Imported module top-level
    statements are never lowered or published as a side effect of invocation.
    """
    if not isinstance(source_module, SourceModuleSnapshot):
        raise TypeError("Module callable environment requires a source snapshot")
    raw_stmts = source_module.tree.body
    raw_body_stmts, import_pairs, package_imports = _extract_function_imports(raw_stmts)
    resolved = resolve_source_module(source_module)
    resolve_source_call_graph(resolved)
    definitions = dict(source_module.definitions)
    for alias, ref in resolved.definition_aliases.items():
        definitions[alias] = definitions[ref.name]
    package_bindings = _validate_package_import_bindings(
        package_imports, raw_body_stmts, definitions, resolved_environment,
    )
    namespaces = {}
    classes = {name: decl.typ for name, decl in source_module.classes.items()}
    if classes.keys() & package_bindings.keys():
        raise CompileError("Class name conflicts with package import")
    imported = _validate_import_bindings(
        import_pairs, raw_body_stmts, definitions, resolved_environment,
        additional_reserved_names=frozenset(package_bindings) | frozenset(classes),
        class_bindings=classes, directory_bindings=namespaces, source_callable_session=source_callable_session,
    )
    _validate_registered_name_bindings(
        _without_definition_alias_declarations(raw_body_stmts, resolved) + [stmt for stmt in raw_stmts if isinstance(stmt, ast.ClassDef)],
        _registered_name_labels(definitions, imported, package_bindings, classes),
        top_level_function_names=definitions,
        qualified_package_definitions=source_module.module_id.kind == "PACKAGE",
    )
    return CallableEnvironment(
        callable_builtins=frozenset(IR_CAPABLE_BUILTIN_NAMES),
        local_functions=definitions,
        imported_functions=imported,
        package_namespaces=package_bindings,
        local_namespaces=namespaces,
        local_definition_refs=resolved.definition_refs, class_types=classes,
    ), resolved.preprocessed.final_compile_time.values


def _capture_group_source(
    source, compilation_identity, resolved_environment: SourceEnvironment, source_callable_session,
    source_module, direct_composition, runtime_role,
):
    """Validate identity and capture the exact source/session before any binding resolution."""
    if not isinstance(compilation_identity, GroupCompilationIdentity):
        raise TypeError("compilation_identity must be GroupCompilationIdentity")
    if not direct_composition:
        raise CompileError(
            'The generated-root DSL is unsupported; compile top-level statements '
            'directly into an existing base tree or materialize a typed def'
        )
    role = RuntimeRole.ROOT if runtime_role is None else RuntimeRole(runtime_role)
    if source_module is None:
        source_module = parse_source_module(
            source, ModuleId("ROOT_TEXT", compilation_identity.definition_owner)
        )
    elif source_module.source != source:
        raise CompileError("Source module snapshot does not match the requested source revision")
    if source_callable_session is None and (source_module.classes or source_module.imports):
        source_callable_session = SourceCallableSession(resolved_environment=resolved_environment)
    if source_callable_session is not None:
        stored = source_callable_session.module_snapshots.setdefault(source_module.module_id, source_module)
        if stored is not source_module:
            raise CompileError("Conflicting source module revisions inside one compilation attempt")
    return role, source_module, source_callable_session


@dataclass(frozen=True)
class _GroupSource:
    """Captured source revision with its resolved declarations and raw import forms."""

    module: SourceModuleSnapshot
    resolved: ResolvedSourceModule
    local_functions: dict[str, ast.FunctionDef]
    raw_stmts: list[ast.stmt]
    raw_body_stmts: list[ast.stmt]
    import_pairs: list[FunctionImport]
    package_imports: list[PackageImport]


@dataclass(frozen=True)
class _GroupImports:
    """Admitted import bindings and reserved names for one group compilation."""

    imported: dict[str, LibraryBinding | SourceDefinitionBinding]
    package_bindings: dict[str, PackageNamespaceBinding]
    local_directories: dict[str, LocalDirectoryNamespaceBinding | SourceModuleNamespaceBinding]
    classes: dict[str, ClassType]
    reserved_name_labels: dict[str, str]


@dataclass(frozen=True)
class _GroupRun:
    """Borrowed identity, session and environment shared by every analysis phase."""

    compilation_identity: GroupCompilationIdentity
    helper_namespace: str
    source_callable_session: SourceCallableSession | None
    resolved_environment: SourceEnvironment
    role: RuntimeRole
    allow_root_input: bool


def _resolve_group_definitions(source_module: SourceModuleSnapshot, inherited_local_functions) -> _GroupSource:
    """Resolve source declarations and aliases after original import parsing."""
    raw_stmts = source_module.tree.body
    raw_body_stmts, import_pairs, package_imports = _extract_function_imports(raw_stmts)

    local_function_defs = dict(inherited_local_functions or {})
    for name, fn in source_module.definitions.items():
        if name in local_function_defs:
            raise CompileError(
                f"Duplicate function {name!r} at line {fn.lineno}, "
                f"column {fn.col_offset + 1}"
            )
        local_function_defs[name] = fn
    resolved_source_module = resolve_source_module(source_module, inherited_definitions=inherited_local_functions)
    for alias, ref in resolved_source_module.definition_aliases.items():
        if alias in local_function_defs:
            raise CompileError(f"Source function alias {alias!r} conflicts with a declaration")
        local_function_defs[alias] = local_function_defs[ref.name]

    return _GroupSource(
        module=source_module, resolved=resolved_source_module, local_functions=local_function_defs,
        raw_stmts=raw_stmts, raw_body_stmts=raw_body_stmts, import_pairs=import_pairs,
        package_imports=package_imports,
    )


def _validate_group_import_scope(source: _GroupSource, imported, package_bindings, classes):
    """Validate registered names and direct-composition directives after import admission."""
    reserved_name_labels = _registered_name_labels(source.local_functions, imported, package_bindings, classes)
    binding_validation_stmts = _without_definition_alias_declarations(
        source.raw_body_stmts, source.resolved,
    )
    _validate_registered_name_bindings(
        binding_validation_stmts + [stmt for stmt in source.raw_stmts if isinstance(stmt, ast.ClassDef)],
        reserved_name_labels,
        top_level_function_names=source.local_functions,
    )
    _validate_interface_directive_placement(source.raw_body_stmts)
    # The existing user-owned base tree has no implicit root interface.
    # A source function has its own independent signature/return interface.
    for statement in source.module.statements:
        for node in ast.walk(statement):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id == "panel"):
                raise CompileError(
                    f"Root interface declaration {node.func.id}() is unsupported "
                    f"in direct composition at line {node.lineno}"
                )

    return reserved_name_labels


def _prepare_group_imports(
    source: _GroupSource, run: _GroupRun, inherited_imported_library_functions,
    inherited_package_namespaces, inherited_local_namespaces,
) -> _GroupImports:
    """Select packages and source imports without moving discovery or freezing into semantics."""
    run.resolved_environment.catalog("examples").names()
    package_bindings = _validate_package_import_bindings(
        source.package_imports,
        source.raw_body_stmts,
        source.local_functions,
        run.resolved_environment,
        inherited_package_bindings=inherited_package_namespaces,
    )
    local_directories = {}
    classes = {name: decl.typ for name, decl in source.module.classes.items()}
    if classes.keys() & package_bindings.keys():
        raise CompileError("Class name conflicts with package import")
    imported = _validate_import_bindings(
        source.import_pairs,
        source.raw_body_stmts,
        source.local_functions,
        run.resolved_environment,
        inherited_imports=inherited_imported_library_functions,
        additional_reserved_names=frozenset(package_bindings) | frozenset(classes),
        class_bindings=classes, inherited_local_namespaces=inherited_local_namespaces,
        directory_bindings=local_directories,
        allow_local_runtime=True,
        source_callable_session=run.source_callable_session,
    )
    reserved_name_labels = _validate_group_import_scope(source, imported, package_bindings, classes)
    return _GroupImports(imported, package_bindings, local_directories, classes, reserved_name_labels)


def _prepare_group_entries(source: _GroupSource, run: _GroupRun):
    """Preflight captured definitions and construct the graph before lowering the root body."""
    source_module = source.module
    preprocessed = source.resolved.preprocessed
    if run.source_callable_session is not None:
        run.source_callable_session.preflight_module_contracts(
            source_module, preprocessed.final_compile_time.values,
        )
    else:
        for name, fn in source_module.definitions.items():
            owner = source_module.definition_ref(name).stable_key()
            validate_source_definition_contract(
                fn, owner_scope=owner, declaration_owner=owner,
                compile_time_values=preprocessed.final_compile_time.values,
                module_origin=source_module.module_id.origin,
            )
    source_call_graph = resolve_source_call_graph(source.resolved)
    return preprocessed, source_call_graph


def _lower_group_body(
    stmts, source: _GroupSource, preprocessed: PreprocessedBody, reserved_name_labels, callable_environment,
    run: _GroupRun,
):
    """Build the original body contexts and lower with the same borrowed environment/session."""
    identity = run.compilation_identity
    return lower_basic_body(
        stmts,
        owner=BodyOwner(
            owner_scope=identity.owner_scope,
            declaration_owner=identity.declaration_owner,
            physical_owner_scope=identity.physical_owner_scope,
            source_definition_owner=identity.definition_owner,
            helper_namespace=run.helper_namespace,
            root_source=source.module.source,
        ),
        entry=BodyEntryState(
            runtime_bindings={},
            compile_time=preprocessed.initial_compile_time,
            reserved_name_labels=reserved_name_labels,
        ),
        effects=CompileTimeEffects(
            before=preprocessed.effects_before,
            trailing=preprocessed.trailing_effects,
        ),
        services=BodyServices(
            callable_environment=callable_environment,
            source_callable_session=run.source_callable_session,
            extension_registry=run.resolved_environment.extension_registry,
        ),
        mode=BodyMode(
            geometry_mode=False,
            runtime_role=run.role,
            allow_root_output=True,
            allow_root_input=run.allow_root_input,
        ),
    )


def _prepare_group_body(
    source: _GroupSource, imports: _GroupImports, preprocessed: PreprocessedBody, run: _GroupRun,
):
    """Construct callable and body inputs only after entry preflight and graph validation."""
    stmts = list(preprocessed.statements)
    # Root statements have no implicit inputs or outputs. Only typed def
    # signatures and final return values create physical function interfaces.
    callable_environment = CallableEnvironment(
        callable_builtins=frozenset(IR_CAPABLE_BUILTIN_NAMES),
        local_functions=source.local_functions,
        imported_functions=imports.imported,
        package_namespaces=imports.package_bindings,
        local_namespaces=imports.local_directories,
        local_definition_refs=source.resolved.definition_refs, class_types=imports.classes,
    )
    body_compilation = _lower_group_body(
        stmts, source, preprocessed, imports.reserved_name_labels, callable_environment, run,
    )
    return stmts, body_compilation


def _finish_group_compilation(
    source, compilation_identity, stmts, body_compilation, source_call_graph,
) -> SemanticGroupCompilation:
    """Freeze the normalized source and final semantic artifact after body preparation."""
    interface = GroupInterfaceContract((), ())
    return SemanticGroupCompilation(
        source=source,
        identity=compilation_identity,
        normalized_lowered_source=normalized_statements(stmts),
        body=body_compilation.body,
        interface=interface,
        geometry_mode=False,
        extension_dependencies=body_compilation.extension_dependencies,
        source_call_graph=source_call_graph,
    )


def analyze_group_source(
    source: str,
    *,
    compilation_identity: GroupCompilationIdentity,
    resolved_environment: SourceEnvironment,
    inherited_local_functions=None,
    inherited_imported_library_functions=None,
    inherited_package_namespaces=None,
    inherited_local_namespaces=None,
    helper_namespace: str = "NodeForge Group",
    source_callable_session=None,
    source_module: SourceModuleSnapshot | None = None,
    direct_composition: bool = True,
    runtime_role=None,
    allow_root_input=False,
) -> SemanticGroupCompilation:
    """Compile one source snapshot to typed group IR before any Blender mutation."""
    role, source_module, source_callable_session = _capture_group_source(
        source, compilation_identity, resolved_environment, source_callable_session,
        source_module, direct_composition, runtime_role,
    )
    run = _GroupRun(
        compilation_identity, helper_namespace, source_callable_session, resolved_environment,
        role, allow_root_input,
    )
    group_source = _resolve_group_definitions(source_module, inherited_local_functions)
    imports = _prepare_group_imports(
        group_source, run, inherited_imported_library_functions, inherited_package_namespaces,
        inherited_local_namespaces,
    )
    preprocessed, graph = _prepare_group_entries(group_source, run)
    stmts, body = _prepare_group_body(group_source, imports, preprocessed, run)
    return _finish_group_compilation(source, compilation_identity, stmts, body, graph)


__all__ = [
    "SemanticGroupCompilation",
    "analyze_group_source",
]
