"""Pure whole-group semantic preparation for NodeForge source-backed compilation."""

from __future__ import annotations

import ast
from dataclasses import dataclass

from .builtin_calls import INPUT_DECLARATION_BUILTIN_NAMES, IR_CAPABLE_BUILTIN_NAMES
from . import builtin_registry
from .call_resolution import CallableEnvironment
from .callable_contracts import GroupInterfaceContract
from ..core.compiler_identities import GroupCompilationIdentity, ModuleId
from .constants import TYPE_TOKEN_NAMES, _ALLOWED_CONSTS
from ..core.errors import CompileError, InternalCompilerError
from ..extensions.contracts import ExtensionCallableId
from .source_bindings import (
    LibraryBinding, PackageNamespaceBinding, LocalDirectoryNamespaceBinding,
    SourceModuleNamespaceBinding, SourceDefinitionBinding,
)
from ..extensions.registry import library_owner_key
from .parsing import _assigned_names, _binding_names, _extract_function_imports, normalized_statements
from .source_modules import (
    SourceModuleSnapshot,
    SourceCallGraph,
    parse_source_module,
    resolve_source_module,
    resolve_source_call_graph,
)
from .runtime_bindings import allows_existing_top_level_shadow, format_reserved_binding_label
from .body import BodyOwner, BodyEntryState, CompileTimeEffects, BodyServices, BodyMode, lower_basic_body
from .ir import IRBody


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


def _validate_import_bindings(
    import_pairs,
    body_stmts,
    local_function_defs,
    resolved_environment,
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
    imported: dict[str, LibraryBinding | SourceDefinitionBinding] = {}
    directories = {}
    classes = {} if class_bindings is None else class_bindings
    local_bindings = _binding_names(body_stmts)
    reserved_names = (
        set(builtin_registry.BUILTIN_NAMES)
        | {"output", "store", "panel"}
        | set(_ALLOWED_CONSTS)
        | set(TYPE_TOKEN_NAMES)
        | set(additional_reserved_names)
    )

    def validate_pair(namespace, canonical_name, exposed_name, *, inherited=False, inherited_record=None, flat_only=False, has_explicit_alias=False):
        """Validate one imported catalog binding against the frozen environment."""
        base_namespace = namespace.split(".")[0]
        catalog = resolved_environment.catalog(base_namespace)
        catalog._raise_if_failed()
        index = catalog.local_index if base_namespace == "local" else catalog.examples_index
        source_member = None
        if inherited_record is not None and index is not None:
            record = index.find_origin(inherited_record.source_origin)
        elif base_namespace == "local" and index is not None:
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
            from ..local_index import LocalDirectoryCandidate
            if path and not isinstance(selected, LocalDirectoryCandidate):
                # The module itself is a file; the imported name selects a def.
                record = selected
                source_member = canonical_name
            elif path:
                record = index.resolve_path(path + (canonical_name,))
            else:
                record = selected
        elif base_namespace == "examples" and index is not None:
            path = tuple(namespace.split(".")[1:])
            if not path:
                record = catalog.select_import(namespace, canonical_name, flat_only=flat_only)
            else:
                # An Examples extension owner can occupy a file and directory
                # position simultaneously. Explicit directory-member imports
                # resolve the directory; a file-qualified member resolves the
                # module only when the path is not a directory.
                from ..local_index import LocalDirectoryCandidate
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
        if record is None:
            raise CompileError(f"Unknown {namespace} import: {canonical_name}")
        if inherited_record is not None and inherited_record is not record:
            raise InternalCompilerError("Internal error: inherited library binding does not match resolved environment")
        from ..local_index import LocalDirectoryCandidate
        if (base_namespace in {"local", "examples"}
                and getattr(record, "source_path", None) is not None
                and record.source_path.suffix == ".nf"):

            if source_callable_session is None:
                from .source_callable_session import SourceCallableSession
                capture_session = SourceCallableSession(resolved_environment=resolved_environment)
            else:
                capture_session = source_callable_session
            snapshot = capture_session.capture_source_module(record)
            if not type_only:
                capture_session.preflight_module_contracts(snapshot)
            if source_member is None:
                binding = SourceModuleNamespaceBinding(exposed_name, record, snapshot, namespace=base_namespace)
                if exposed_name in classes or exposed_name in imported or exposed_name in directories or exposed_name in local_bindings or exposed_name in local_function_defs or exposed_name in reserved_names:
                    raise CompileError(f"{base_namespace.title()} module import alias {exposed_name!r} conflicts with an existing binding")
                directories[exposed_name] = binding
            else:
                if exposed_name in classes or exposed_name in imported or exposed_name in directories or exposed_name in local_bindings or exposed_name in local_function_defs or exposed_name in reserved_names:
                    raise CompileError(f"{base_namespace.title()} function import alias {exposed_name!r} conflicts with an existing binding")
                if source_member in snapshot.classes:
                    classes[exposed_name] = snapshot.classes[source_member].typ
                else:
                    imported[exposed_name] = SourceDefinitionBinding(base_namespace, source_member, record, snapshot.definition_ref(source_member), snapshot)
            return
        if isinstance(record, LocalDirectoryCandidate):
            if exposed_name in classes or exposed_name in imported or exposed_name in directories:
                raise CompileError(f"Duplicate function import name: {exposed_name}")
            if exposed_name in _assigned_names(body_stmts) or exposed_name in local_function_defs:
                raise CompileError(f"Directory import name conflicts with local binding: {exposed_name}")
            if exposed_name in reserved_names:
                raise CompileError(f"Directory import name conflicts with reserved name: {exposed_name}")
            directories[exposed_name] = LocalDirectoryNamespaceBinding(
                exposed_name, index, record, expose_unqualified=False,
                namespace=base_namespace,
            )
            return
        if (base_namespace == "local" and getattr(record, "source_path", None) is not None
                and record.source_path.suffix == ".nodeforge"):
            raise CompileError("Legacy .nodeforge modules are unsupported; use .nf")
        namespace = base_namespace
        extension_callable_id = None
        if getattr(record, "kind", None) == "runtime":
            if flat_only or inherited or not allow_local_runtime:
                raise CompileError("Python Mesh Compute requires an explicit import in the root .nf script")
            if not hasattr(resolved_environment, "admit_local_runtime"):
                raise CompileError(
                    "Python Mesh Compute must be compiled from a root .nf script "
                    "with Install Mesh Compute; it cannot be added as a library node group"
                )
            extension_callable_id = resolved_environment.admit_local_runtime(record)
        elif getattr(record, "interface_path", None) is not None and getattr(record, "source_path", None) is None:
            extension_callable_id = ExtensionCallableId(library_owner_key(record), canonical_name)
            if not resolved_environment.extension_registry.contains(extension_callable_id):
                raise InternalCompilerError("Internal error: selected native library extension is missing from registry")
        binding = LibraryBinding(namespace, canonical_name, record, extension_callable_id)
        if exposed_name in classes or exposed_name in imported or exposed_name in directories:
            if inherited and imported.get(exposed_name) == binding:
                return
            raise CompileError(f"Duplicate function import name: {exposed_name}")
        if exposed_name in local_bindings or exposed_name in local_function_defs:
            raise CompileError(f"Function import name conflicts with local binding: {exposed_name}")
        if exposed_name in reserved_names:
            raise CompileError(f"Function import name conflicts with reserved name: {exposed_name}")
        imported[exposed_name] = binding

    for import_request in import_pairs:
        namespace = import_request.module
        if import_request.is_star:
            if namespace.split(".")[0] == "local":
                raise CompileError("Local star imports are unsupported; select a file module or an explicit function member")
            for library_name in sorted(resolved_environment.catalog(namespace).names(), key=str.lower):
                if namespace == "local":
                    flat = resolved_environment.catalog("local").local_index.flat_candidates.get(library_name, ())
                    # Local runtime sources need a particular explicit import.
                    if flat and all(resolved_environment.catalog("local").local_index.by_origin[origin].kind == "runtime" for origin in flat):
                        continue
                validate_pair(namespace, library_name, library_name, flat_only=True)
        else:
            validate_pair(namespace, import_request.canonical_name, import_request.exposed_name,
                          has_explicit_alias=import_request.has_explicit_alias)
    for exposed_name, inherited_binding in dict(inherited_imports or {}).items():
        if isinstance(inherited_binding, SourceDefinitionBinding):
            if exposed_name in classes or exposed_name in imported or exposed_name in directories or exposed_name in local_function_defs:
                raise CompileError(f"Inherited Local function {exposed_name!r} conflicts with a source declaration")
            imported[exposed_name] = inherited_binding
        elif isinstance(inherited_binding, LibraryBinding):
            validate_pair(
                inherited_binding.namespace,
                inherited_binding.canonical_name,
                exposed_name,
                inherited=True,
                inherited_record=inherited_binding.record,
            )
        else:
            raise InternalCompilerError("Internal error: inherited library binding is not owner-resolved")
    for alias, binding in dict(inherited_local_namespaces or {}).items():
        if not isinstance(binding, (LocalDirectoryNamespaceBinding, SourceModuleNamespaceBinding)) or binding.source_name != alias:
            raise InternalCompilerError("Internal error: invalid inherited source namespace")
        if isinstance(binding, SourceModuleNamespaceBinding):
            if alias in classes or alias in directories or alias in imported or alias in local_function_defs or alias in reserved_names:
                raise CompileError(f"Inherited Local module {alias!r} conflicts with an existing binding")
            directories[alias] = binding
            continue
        catalog = resolved_environment.catalog(binding.namespace)
        index = catalog.local_index if binding.namespace == "local" else catalog.examples_index
        if binding.index_snapshot is not index:
            raise InternalCompilerError(f"Internal error: inherited {binding.namespace.title()} namespace does not match resolved environment")
        if alias in classes or alias in imported or alias in reserved_names or alias in _assigned_names(body_stmts) or alias in local_function_defs:
            raise CompileError(f"Local namespace import name conflicts with source binding: {alias}")
        if alias in directories and directories[alias] != binding:
            raise CompileError(f"Duplicate Local namespace import name: {alias}")
        directories[alias] = binding
    if directory_bindings is not None:
        directory_bindings.update(directories)
    return imported


def _validate_package_import_bindings(
    requests,
    body_stmts,
    local_function_defs,
    resolved_environment,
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

    def add_binding(import_name, exposed_name, *, inherited=False, inherited_binding=None):
        namespace = resolved_environment.package_by_import_name(import_name)
        if namespace is None:
            raise CompileError(f"Unknown package import: {import_name}")
        binding = PackageNamespaceBinding(exposed_name, namespace)
        if inherited_binding is not None:
            if not isinstance(inherited_binding, PackageNamespaceBinding):
                raise InternalCompilerError("Internal error: inherited package binding is not resolved")
            if inherited_binding.namespace is not namespace or inherited_binding.source_name != exposed_name:
                raise InternalCompilerError("Internal error: inherited package binding does not match resolved environment")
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

    for request in requests:
        add_binding(request.import_name, request.exposed_name)
    for exposed_name, inherited_binding in dict(inherited_package_bindings or {}).items():
        add_binding(
            inherited_binding.namespace.import_name,
            exposed_name,
            inherited=True,
            inherited_binding=inherited_binding,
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


def _check_registered_binding(name, labels, *, context="assign", allow_existing_shadow=False, in_local_function=False):
    """Reject source bindings that collide with non-shadowable registered names."""
    label = labels.get(name)
    if label is None:
        return
    if allow_existing_shadow and allows_existing_top_level_shadow(label):
        return
    if in_local_function and label in {"local function", "imported function", "imported package"}:
        # A function body owns its parameters and ordinary local targets;
        # module function/import bindings remain available to other scopes.
        return
    if context == "parameter":
        raise CompileError(f"Local function parameter {name} is {format_reserved_binding_label(label)}")
    raise CompileError(f"Cannot assign to {name}: name is {format_reserved_binding_label(label)}")


def _validate_registered_name_bindings(stmts, labels, *, top_level_function_names=None,
                                       qualified_package_definitions=False):
    """Validate raw AST binding sites before preprocessing can erase them.

    Frozen package definitions are addressed by qualified identity, so their
    declared name may coincide with a core builtin without changing core
    lookup precedence at the caller. Root/local declarations keep the usual
    reservation rule.
    """
    top_level_function_names = set(top_level_function_names or ())

    def check_target(target, *, allow_existing_shadow=False, in_local_function=False):
        """Validate one assignment target against reserved compiler-owned names."""
        if isinstance(target, ast.Name):
            _check_registered_binding(target.id, labels, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
        elif isinstance(target, ast.Attribute):
            from .class_declarations import class_store_target
            _check_registered_binding(class_store_target(target)[0], labels, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for item in target.elts:
                check_target(item, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)

    def visit(stmt, *, top_level=False, in_local_function=False, method=False):
        """Traverse one statement while preserving top-level/local shadowing rules."""
        allow_existing_shadow = not in_local_function
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                check_target(target, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.AugAssign):
            check_target(stmt.target, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.For):
            check_target(stmt.target, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
            for sub in stmt.body:
                visit(sub, in_local_function=in_local_function)
            for sub in stmt.orelse:
                visit(sub, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.If):
            for sub in stmt.body:
                visit(sub, in_local_function=in_local_function)
            for sub in stmt.orelse:
                visit(sub, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.FunctionDef):
            package_builtin_definition = (
                qualified_package_definitions and top_level
                and stmt.name in top_level_function_names
                and labels.get(stmt.name) == "DSL builtin"
            )
            if not method and not package_builtin_definition and not (
                top_level and stmt.name in top_level_function_names
                and labels.get(stmt.name) == "local function"
            ):
                _check_registered_binding(stmt.name, labels)
            for arg in list(stmt.args.posonlyargs) + list(stmt.args.args) + list(stmt.args.kwonlyargs):
                if arg.arg == "__inline__":
                    continue  # Validated by the canonical signature frontend.
                if arg.arg == "__unique__":
                    raise CompileError("Local function parameter __unique__ is reserved by the compiler")
                _check_registered_binding(arg.arg, labels, context="parameter", in_local_function=True)
            if stmt.args.vararg is not None:
                _check_registered_binding(stmt.args.vararg.arg, labels, context="parameter", in_local_function=True)
            if stmt.args.kwarg is not None:
                _check_registered_binding(stmt.args.kwarg.arg, labels, context="parameter", in_local_function=True)
            for sub in stmt.body:
                visit(sub, in_local_function=True)

    for stmt in stmts:
        if isinstance(stmt, ast.ClassDef):
            for member in stmt.body:
                if isinstance(member, ast.FunctionDef):
                    visit(member, method=True)
        else:
            visit(stmt, top_level=True)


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


def resolve_module_callable_environment(source_module, resolved_environment, source_callable_session):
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
        callable_builtins=frozenset(IR_CAPABLE_BUILTIN_NAMES | INPUT_DECLARATION_BUILTIN_NAMES),
        local_functions=definitions,
        imported_functions=imported,
        package_namespaces=package_bindings,
        local_namespaces=namespaces,
        local_definition_refs=resolved.definition_refs, class_types=classes,
    ), resolved.preprocessed.final_compile_time.values


def analyze_group_source(
    source: str,
    *,
    compilation_identity: GroupCompilationIdentity,
    resolved_environment,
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
    if not isinstance(compilation_identity, GroupCompilationIdentity):
        raise TypeError("compilation_identity must be GroupCompilationIdentity")
    if not direct_composition:
        raise CompileError(
            'The generated-root DSL is unsupported; compile top-level statements '
            'directly into an existing base tree or materialize a typed def'
        )
    from .runtime_capabilities import RuntimeRole
    role = RuntimeRole.ROOT if runtime_role is None else RuntimeRole(runtime_role)
    if source_module is None:
        source_module = parse_source_module(
            source, ModuleId("ROOT_TEXT", compilation_identity.definition_owner)
        )
    elif source_module.source != source:
        raise CompileError("Source module snapshot does not match the requested source revision")
    if source_callable_session is None and (source_module.classes or source_module.imports):
        from .source_callable_session import SourceCallableSession
        source_callable_session = SourceCallableSession(resolved_environment=resolved_environment)
    if source_callable_session is not None:
        stored = source_callable_session.module_snapshots.setdefault(source_module.module_id, source_module)
        if stored is not source_module:
            raise CompileError("Conflicting source module revisions inside one compilation attempt")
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
    body_stmts = list(source_module.statements)
    resolved_source_module = resolve_source_module(source_module, inherited_definitions=inherited_local_functions)
    for alias, ref in resolved_source_module.definition_aliases.items():
        if alias in local_function_defs:
            raise CompileError(f"Source function alias {alias!r} conflicts with a declaration")
        local_function_defs[alias] = local_function_defs[ref.name]

    resolved_environment.catalog("examples").names()
    package_bindings = _validate_package_import_bindings(
        package_imports,
        raw_body_stmts,
        local_function_defs,
        resolved_environment,
        inherited_package_bindings=inherited_package_namespaces,
    )
    local_directories = {}
    classes = {name: decl.typ for name, decl in source_module.classes.items()}
    if classes.keys() & package_bindings.keys():
        raise CompileError("Class name conflicts with package import")
    imported = _validate_import_bindings(
        import_pairs,
        raw_body_stmts,
        local_function_defs,
        resolved_environment,
        inherited_imports=inherited_imported_library_functions,
        additional_reserved_names=frozenset(package_bindings) | frozenset(classes),
        class_bindings=classes, inherited_local_namespaces=inherited_local_namespaces,
        directory_bindings=local_directories,
        allow_local_runtime=True,
        source_callable_session=source_callable_session,
    )
    reserved_name_labels = _registered_name_labels(local_function_defs, imported, package_bindings, classes)
    binding_validation_stmts = _without_definition_alias_declarations(
        raw_body_stmts, resolved_source_module,
    )
    _validate_registered_name_bindings(
        binding_validation_stmts + [stmt for stmt in raw_stmts if isinstance(stmt, ast.ClassDef)],
        reserved_name_labels,
        top_level_function_names=local_function_defs,
    )
    _validate_interface_directive_placement(raw_body_stmts)
    # The existing user-owned base tree has no implicit root interface.
    # A source function has its own independent signature/return interface.
    obsolete = set(INPUT_DECLARATION_BUILTIN_NAMES) | {"panel"}
    for statement in source_module.statements:
        for node in ast.walk(statement):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                    and node.func.id in obsolete):
                raise CompileError(
                    f"Root interface declaration {node.func.id}() is unsupported "
                    f"in direct composition at line {node.lineno}"
                )

    preprocessed = resolved_source_module.preprocessed
    if source_callable_session is not None:
        source_callable_session.preflight_module_contracts(
            source_module, preprocessed.final_compile_time.values,
        )
    else:
        from .source_definition_contract import validate_source_definition_contract
        for name, fn in source_module.definitions.items():
            owner = source_module.definition_ref(name).stable_key()
            validate_source_definition_contract(
                fn, owner_scope=owner, declaration_owner=owner,
                compile_time_values=preprocessed.final_compile_time.values,
                module_origin=source_module.module_id.origin,
            )
    source_call_graph = resolve_source_call_graph(resolved_source_module)
    stmts = list(preprocessed.statements)
    # Root statements have no implicit inputs or outputs. Only typed def
    # signatures and final return values create physical function interfaces.
    geometry_mode = False
    callable_environment = CallableEnvironment(
        callable_builtins=frozenset(IR_CAPABLE_BUILTIN_NAMES | INPUT_DECLARATION_BUILTIN_NAMES),
        local_functions=local_function_defs,
        imported_functions=imported,
        package_namespaces=package_bindings,
        local_namespaces=local_directories,
        local_definition_refs=resolved_source_module.definition_refs, class_types=classes,
    )
    body_compilation = lower_basic_body(
        stmts,
        owner=BodyOwner(
            owner_scope=compilation_identity.owner_scope,
            declaration_owner=compilation_identity.declaration_owner,
            physical_owner_scope=compilation_identity.physical_owner_scope,
            source_definition_owner=compilation_identity.definition_owner,
            helper_namespace=helper_namespace,
            root_source=source_module.source,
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
            source_callable_session=source_callable_session,
            extension_registry=resolved_environment.extension_registry,
        ),
        mode=BodyMode(
            geometry_mode=geometry_mode,
            runtime_role=role,
            allow_root_output=True,
            allow_root_input=allow_root_input,
        ),
    )
    interface = GroupInterfaceContract((), ())
    return SemanticGroupCompilation(
        source=source,
        identity=compilation_identity,
        normalized_lowered_source=normalized_statements(stmts),
        body=body_compilation.body,
        interface=interface,
        geometry_mode=geometry_mode,
        extension_dependencies=body_compilation.extension_dependencies,
        source_call_graph=source_call_graph,
    )


__all__ = [
    "SemanticGroupCompilation",
    "analyze_group_source",
]
