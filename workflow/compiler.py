"""Public compiler facade and root build orchestration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Never, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree, Object, Text

from .root_update import publish_prepared_root
from ..semantic.services import SourceEnvironment
from ..core.source_catalog import LibraryEntryRecord

from ..core.errors import CompileError
from ..blender.library_groups import (
    materialize_library_entry_group_for_record,
    resolve_reloadable_library_entry,
    update_materialized_library_entry_group_for_record,
)
from ..semantic.source_callable_session import SourceCallableSession
from ..semantic.group import SemanticGroupCompilation, analyze_group_source
from ..semantic.source_modules import (
    parse_source_module,
    resolve_source_module,
    resolve_source_call_graph,
)
from ..semantic.source_snapshots import SourceModuleSnapshot
from ..blender.direct_composition import (
    PreparedDefinitionEntry, validate_prepared_direct, prepare_definition_entries,
)
from ..core.compiler_identities import (
    ModuleId, SourceDefinitionRef, GroupCompilationIdentity, TEXT_MODULE_CONTEXT_PROP,
    parse_module_definition_function_id,
)
from ..blender.group_assembly import _populate_group
from ..blender.group_backend import BlenderGroupBackend, BlenderGroupBuildTransaction
from ..blender.group_build_request import BlenderGroupBuildRequest
from ..environment.environment_resolution import resolve_environment, _make_compilation_environment

from uuid import uuid4
from ..semantic.function_instances import (
    COMPOSITION_ROOT_ID_PROP, function_group_owner_scope, new_root_owner_id,
    validate_root_owner_id, FunctionCompilationTrace,
)
from ..blender.group_authority import (
    validate_base_target, _validate_composition_root_owner_id, resolve_selected_module_authority,
)
from ..core.source_catalog import _path_key
from ..semantic.root_outputs import root_compile_mode
from ..semantic.ir import IRFunctionMaterialization, IRFunctionMaterializationMode
from ..blender.function_materializer import (
        FunctionMaterializer, FunctionMaterializationContext,
    )
from ..environment.catalog import exact_catalog_record, read_selected_nf_script
import os
import uuid
from ..blender.mesh_compute.runtime import (
    suspend_modifier_binding, suspend_saved_runtime_binding, resume_modifier_binding,
    saved_runtime_status,
)
from ..blender import generated_resources
from ..blender.mesh_compute.modifier_lifecycle import (
    validate_install_target, validate_reload_target, attach_install_candidate,
    attach_reload_candidate, retire_previous_root,
)
from ..semantic.source_preparation import (
    resolve_mesh_compute_entry, prepare_mesh_compute_definition, prepare_standalone_definition,
    prepare_selected_module_definition, requires_mesh_compute,
)


def _new_group_backend(resolved_environment: SourceEnvironment | None = None) -> BlenderGroupBackend:
    """Build a root environment per session, or reuse a supplied eager snapshot."""
    def new_session() -> SourceCallableSession:
        """Reuse the eager snapshot or capture a fresh demand view when requested."""
        environment = resolved_environment if resolved_environment is not None else _make_compilation_environment()
        return SourceCallableSession(resolved_environment=environment)

    def prepare(
        source: str, *, compilation_identity: GroupCompilationIdentity,
        source_callable_session: SourceCallableSession | None = None, **kwargs: object,
    ) -> Never:
        """Raw-source backend compilation no longer has a supported root contract."""
        raise CompileError(
            'Raw-source backend preparation is unsupported; '
            'compile an individual def to typed IR before Blender publication'
        )

    return BlenderGroupBackend(
        populate_candidate=_populate_group,
        prepare_compilation=prepare,
        source_callable_session_factory=new_session,
    )


def _prepare_mesh_compute_root(
    backend: BlenderGroupBackend, source: str, *, name: str, existing_group: NodeTree | None = None,
) -> tuple[SemanticGroupCompilation, SourceCallableSession]:
    """Resolve physical identity, select the entry, then prepare it in one source session."""
    identity = backend.resolve_root_compilation_identity(existing_group)
    module_id = ModuleId("ROOT_TEXT", f"mesh-compute:{identity.root_owner_id}")
    snapshot, definition = resolve_mesh_compute_entry(source, module_id)
    session = backend.new_source_callable_session()
    prepared = prepare_mesh_compute_definition(snapshot, definition, session, identity, name=name)
    return prepared, session


def create_expression_group(source: str, name: str = "NodeForge Group") -> NodeTree:
    """Materialize exactly one standalone unified `.nf` definition.

    This API no longer accepts a generated-root script or implicit root I/O.
    Use ``compile_source_in_tree`` for executable top-level composition.
    """

    snapshot = parse_source_module(source, ModuleId("ROOT_TEXT", f"standalone:{uuid4().hex}"))
    resolved = resolve_source_module(snapshot)
    if resolved.has_executable_statements or len(snapshot.definitions) != 1:
        raise CompileError(
            "Creating a standalone Function Node Group requires exactly one def "
            "and no executable top-level statements; use direct composition otherwise"
        )
    definition = snapshot.definition_ref(next(iter(snapshot.definitions)))
    group = _materialize_standalone_module_definition(snapshot, definition, _new_group_backend())
    group.name = name
    return group


@dataclass(frozen=True)
class PreparedDirectSource:
    """One exact, single-use direct-source compilation attempt."""

    prepared: SemanticGroupCompilation
    backend: BlenderGroupBackend
    session: SourceCallableSession
    snapshot: SourceModuleSnapshot
    entries: tuple[PreparedDefinitionEntry, ...]
    physical_root_id: str
    expected_target: NodeTree | None
    original_root_id: str | None
    mode: str
    _consumed: bool = field(default=False, init=False, repr=False, compare=False)


def prepare_direct_source(
    source: str, target: NodeTree | None = None, *, module_context: str | None = None,
    source_module_id: ModuleId | None = None, resolved_environment: SourceEnvironment | None = None,
) -> PreparedDirectSource:
    """Validate the root and required entries before any physical graph construction."""

    if not isinstance(source, str) or not source.strip():
        raise CompileError('Compile Script requires a nonblank selected Text source')
    if target is not None:
        validate_base_target(target)
    if source_module_id is not None:
        if module_context is not None:
            raise CompileError('Text and disk source identities are mutually exclusive')
        if (not isinstance(source_module_id, ModuleId)
                or source_module_id.kind not in {'LOCAL', 'EXAMPLES'}
                or _path_key(source_module_id.origin) != source_module_id.origin):
            raise CompileError('Direct source requires a canonical LOCAL or EXAMPLES module identity')
        module_id = source_module_id
        anchored = True
    else:
        anchored = (isinstance(module_context, str) and bool(module_context.strip())
                    and module_context == module_context.strip())
        if not anchored and target is None:
            raise CompileError('Targetless preparation requires a stable module_context')
        module_id = ModuleId('ROOT_TEXT', cast(str, module_context) if anchored else f'base-tree:{cast("NodeTree", target).name}')
    snapshot = parse_source_module(source, module_id)
    if snapshot.definitions and not anchored:
        raise CompileError('Source definitions require a stable module_context')

    stored_root_id = target.get(COMPOSITION_ROOT_ID_PROP) if target is not None else None
    original_root_id = validate_root_owner_id(stored_root_id) if stored_root_id else None
    physical_root_id = original_root_id or new_root_owner_id()
    backend = _new_group_backend(resolved_environment)
    session = backend.new_source_callable_session()
    owner_scope = function_group_owner_scope('COMPOSITION', module_id.stable_key())
    identity = GroupCompilationIdentity(
        None, owner_scope, owner_scope, owner_scope,
        physical_owner_scope=function_group_owner_scope('ROOT', physical_root_id),
    )
    prepared = analyze_group_source(
        source, compilation_identity=identity,
        resolved_environment=session.resolved_environment,
        source_callable_session=session, source_module=snapshot,
        direct_composition=True, allow_root_input=True,
    )
    validate_prepared_direct(prepared)
    entries = prepare_definition_entries(prepared, session, snapshot)
    mode = root_compile_mode(prepared.body, session.get_inline_prepared)
    if target is not None and mode == 'ROOT_REPLACEMENT':
        _validate_composition_root_owner_id(target, physical_root_id)
    return PreparedDirectSource(prepared, backend, session, snapshot, entries,
                                physical_root_id, target, original_root_id, mode)


@dataclass(frozen=True)
class RootCompileResult:
    """One compilation outcome, with boundary-link losses and newly placed groups."""

    target: NodeTree
    outcome: str
    skipped_boundary_links: int = 0
    placed_function_groups: tuple[str, ...] = ()

    @property
    def published_tree(self) -> NodeTree:
        """Return the actual live authoritative root, including on a no-op."""
        return self.target


def compile_source_in_tree(
    source: str, target: NodeTree, *, module_context: str | None = None,
    resolved_environment: SourceEnvironment | None = None,
) -> RootCompileResult:
    """Replace root nodes for physical statements or place missing definition groups.

    The semantic body is the sole mode selector; no source text or historical
    root state decides which physical graph owns this invocation.
    """
    validate_base_target(target)
    attempt = prepare_direct_source(source, target, module_context=module_context,
                                     resolved_environment=resolved_environment)
    return publish_prepared_source(attempt, target)


def publish_prepared_source(attempt: PreparedDirectSource, target: NodeTree) -> RootCompileResult:
    """Consume the exact prepared attempt against its admitted base tree."""

    if not isinstance(attempt, PreparedDirectSource) or attempt._consumed:
        raise CompileError('Prepared direct source must be used exactly once')
    object.__setattr__(attempt, '_consumed', True)
    validate_base_target(target)
    if attempt.expected_target is not None and attempt.expected_target != target:
        raise CompileError('Prepared direct source target changed')
    stored = target.get(COMPOSITION_ROOT_ID_PROP)
    current_root_id = validate_root_owner_id(stored) if stored else None
    if current_root_id != attempt.original_root_id:
        raise CompileError('Prepared direct source root owner changed')
    if attempt.mode == 'ROOT_REPLACEMENT':
        _validate_composition_root_owner_id(target, attempt.physical_root_id)
    updated = publish_prepared_root(
        attempt.prepared, target, attempt.backend, attempt.session,
        entries=attempt.entries, root_owner_uuid=attempt.physical_root_id, mode=attempt.mode,
    )
    return RootCompileResult(updated.target, attempt.mode, updated.skipped_boundary_links,
                             updated.placed_function_groups)


def compile_script_auto(
    source: str, owner: NodeTree | None = None, name: str = "NodeForge Group", *,
    module_context: str | None = None,
) -> tuple[NodeTree, bool]:
    """Compile top-level `.nf` only into the explicitly supplied base node tree.

    ``name`` is retained for callers, not used to create a generated root.
    Mesh Object/modifier installation belongs to the separate Mesh Compute
    runtime contract and is not an implicit fallback for this operation.
    """
    if getattr(owner, 'bl_idname', None) != 'GeometryNodeTree':
        raise CompileError(
            'Unified Compile Script requires an existing base GeometryNodeTree; '
            'generated-root and modifier compilation are unsupported'
        )
    result = compile_source_in_tree(source, cast("NodeTree", owner), module_context=module_context)
    return result.published_tree, False


def _materialize_standalone_module_definition(
    snapshot: SourceModuleSnapshot, definition: SourceDefinitionRef, backend: BlenderGroupBackend,
) -> NodeTree:
    """Build one selected `.nf` definition through the shared nested-group owner.

    This is a user-requested Add, not a module import or initial base-tree
    composition. Executable top-level source statements are never evaluated.
    """

    fn = snapshot.definition(definition)
    session = backend.new_source_callable_session()
    prepared, materialization = prepare_standalone_definition(snapshot, definition, fn, session)
    tx = BlenderGroupBuildTransaction()
    context = FunctionMaterializationContext(
        function_group_cache={}, function_group_transaction=tx,
        function_compilation_trace=FunctionCompilationTrace(),
        source_callable_session=session,
    )
    try:
        materialized = FunctionMaterializer(group_backend=backend).materialize_module(
            prepared, materialization, context,
        )
        tx.commit()
    except Exception:
        tx.rollback()
        raise
    return materialized.group


def _resolve_selected_catalog_record(
    namespace: str, source_origin: str, package_id: str = "", *,
    resolved_environment: SourceEnvironment | None = None,
) -> tuple[LibraryEntryRecord, SourceEnvironment]:
    """Resolve the exact selection in one admitted environment, never by display name."""
    if namespace not in {"local", "examples"}:
        raise CompileError("Expected a selected Local or Examples source")
    environment = resolved_environment if resolved_environment is not None else _make_compilation_environment()
    selected = environment.catalog(namespace)
    selected._raise_if_failed()
    index = selected.local_index if namespace == "local" else selected.examples_index
    record = exact_catalog_record(() if index is None else index.all_records(),
                                  namespace, source_origin, package_id)
    return record, environment


def resolve_catalog_script(
    namespace: str, source_origin: str, package_id: str = "", *,
    resolved_environment: SourceEnvironment | None = None,
) -> tuple[LibraryEntryRecord, str, SourceEnvironment]:
    """Capture one admitted ordinary .nf source plus its exact environment."""
    record, environment = _resolve_selected_catalog_record(
        namespace, source_origin, package_id, resolved_environment=resolved_environment)
    return record, read_selected_nf_script(record), environment


def create_selected_library_group_auto(
    namespace: str, source_origin: str, owner: Object | None = None, package_id: str = "", *,
    editor_available: bool = True, resolved_environment: SourceEnvironment | None = None,
) -> tuple[NodeTree, bool]:
    """Compile the exact selected Local/Examples root without guessing its owner.

    Ordinary catalog entries keep their existing reusable materialization path;
    an explicitly used Python callback installs the root modifier instead.
    """
    record, environment = _resolve_selected_catalog_record(
        namespace, source_origin, package_id, resolved_environment=resolved_environment)
    if (record.source_path is not None and record.source_path.suffix == ".nf"
            and record.kind == "script"):

        source = read_selected_nf_script(record)
        module_id = ModuleId(namespace.upper(), record.source_origin)
        snapshot = parse_source_module(source, module_id)
        graph = resolve_source_call_graph(resolve_source_module(snapshot))
        if len(graph.entries) != 1:
            raise CompileError(
                f"Selected {namespace} module has {len(graph.entries)} entry definitions; "
                "Add a specific function from a script instead of guessing its entry"
            )
        backend = _new_group_backend(environment)
        session = backend.new_source_callable_session()
        bindings, _compile_time = session.callable_environment_for_module(snapshot)
        if any(getattr(getattr(binding, "record", None), "kind", None) == "runtime"
               for binding in bindings.imported_functions.values()):
            prepared, runtime_session = _prepare_mesh_compute_root(
                backend, source, name=record.name,
            )
            if requires_mesh_compute(prepared):
                if getattr(owner, "type", None) != "MESH":
                    raise CompileError("Mesh Compute requires a selected Mesh Object")
                return _install_prepared_mesh_compute_modifier(
                    backend, prepared, runtime_session, owner, name=record.name,
                ), True
        if not editor_available:
            raise CompileError("Open a Geometry Nodes editor to add a module function")
        return _materialize_standalone_module_definition(
            snapshot, graph.entries[0], backend,
        ), False
    if not editor_available:
        raise CompileError("Open a Geometry Nodes editor to add a library node group")
    return materialize_library_entry_group_for_record(record, _new_group_backend(environment)), False


def create_library_catalog_group(namespace: str, name: str) -> NodeTree:
    """Create a name-unique catalog group; Functions callers should pass owner identity."""
    environment = resolve_environment()
    if namespace == "functions":
        matches = [(package_id, export) for package_id, owner in environment.package_namespaces.items()
                   for export in owner.canonical_records()
                   if export.qualified_name == name or (
                       "." not in name and export.name == name
                   )]
        if len(matches) > 1:
            owners = ", ".join(sorted(f"{package_id}/{item.qualified_name}" for package_id, item in matches))
            raise CompileError(
                f"Ambiguous functions library entry {name!r}: {owners}. Select a package owner explicitly."
            )
        if matches:
            return create_package_function_group(matches[0][0], matches[0][1].qualified_name)
        record = None
    else:
        record = environment.catalog(namespace).find(name)
    if record is None:
        raise CompileError(f"Unknown {namespace} library entry: {name}")
    if (namespace in {"local", "examples"} and record.kind == "script"
            and record.source_path is not None and record.source_path.suffix == ".nf"):
        group, _ = create_selected_library_group_auto(
            namespace, record.source_origin, package_id=record.package_id or "",
            resolved_environment=environment,
        )
        return group
    return materialize_library_entry_group_for_record(record, _new_group_backend(environment))


def create_examples_source_group(source_origin: str, package_id: str = "") -> NodeTree:
    """Materialize exactly the Examples leaf/owner selected by its UI source path."""
    environment = resolve_environment()
    selected = environment.catalog("examples")
    selected._raise_if_failed()
    origin = _path_key(source_origin)
    record = None if selected.examples_index is None else selected.examples_index.find_origin(origin)
    if (record is None or record.package_id != package_id or record.source_path is None
            or record.kind == "runtime"):
        raise CompileError(f"Current Examples source is unavailable: {source_origin}")
    if record.kind == "script" and record.source_path.suffix == ".nf":
        group, _ = create_selected_library_group_auto(
            "examples", record.source_origin, package_id=package_id,
            resolved_environment=environment,
        )
        return group
    return materialize_library_entry_group_for_record(record, _new_group_backend(environment))


def create_examples_mesh_compute_modifier(source_origin: str, package_id: str, owner: Object) -> NodeTree:
    """Compile an exact Examples .nf source as a root Mesh Compute modifier."""
    record, source, environment = resolve_catalog_script("examples", source_origin, package_id)
    return create_mesh_compute_modifier(source, owner, resolved_environment=environment)


def create_local_source_group(source_origin: str) -> NodeTree:
    """Materialize the exact Local source selected by its canonical browser path."""
    environment = resolve_environment()
    selected = environment.catalog("local")
    selected._raise_if_failed()
    origin = os.path.normcase(os.path.normpath(source_origin))
    record = None if selected.local_index is None else selected.local_index.find_origin(origin)
    if record is None:
        raise CompileError(f"Current Local source is unavailable: {source_origin}")
    if (record.kind == "script" and record.source_path is not None
            and record.source_path.suffix == ".nf"):
        group, _ = create_selected_library_group_auto(
            "local", record.source_origin, resolved_environment=environment,
        )
        return group
    return materialize_library_entry_group_for_record(record, _new_group_backend(environment))


def create_package_function_group(package_id: str, name: str) -> NodeTree:
    """Add one exact package function, using its frozen `.nf` definition when present."""
    environment = resolve_environment()
    namespace = environment.package_by_id(package_id)
    export = None if namespace is None else (
        namespace.find_path(name) if "." in name else namespace.find(name)
    )
    if export is None or export.record is None:
        raise CompileError(f"Unknown package function {package_id}/{name}")
    if export.definition is None:
        raise CompileError(
            f"Native Extension API v2 callable {package_id}/{name} is callable from "
            "source but cannot be added as a standalone Library group; "
            "declare a source-backed .nf wrapper"
        )
    backend = _new_group_backend(environment)
    return _materialize_standalone_module_definition(
        cast(SourceModuleSnapshot, export.source_snapshot), cast(SourceDefinitionRef, export.definition), backend,
    )


def ensure_source_text_context(text: Text | None, *, persist: bool = True) -> str:
    """Return one save/reopen-stable live Text origin for new source definitions.

    The Text ID owns the binding, not the user-managed base node tree. Copied
    Text IDs inheriting the same property are ambiguous until explicitly fixed.
    """
    import bpy

    if text is None or not any(item is text for item in bpy.data.texts):
        raise CompileError('A live Blender Text is required for source binding')
    identity = str(text.get(TEXT_MODULE_CONTEXT_PROP) or '')
    existing = bool(identity)
    if not existing:
        identity = 'text:' + uuid.uuid4().hex
    if not identity.startswith('text:') or sum(
        str(candidate.get(TEXT_MODULE_CONTEXT_PROP) or '') == identity
        for candidate in bpy.data.texts
    ) != int(existing):
        raise CompileError('Source Text identity is duplicated or invalid')
    if persist and not existing:
        text[TEXT_MODULE_CONTEXT_PROP] = identity
    return identity


def _read_selected_text_source(module: ModuleId) -> str | None:
    """Capture a unique live Text revision by its saved source identity."""
    import bpy

    matches = [text for text in bpy.data.texts
               if str(text.get(TEXT_MODULE_CONTEXT_PROP) or '') == module.origin]
    if not module.origin.startswith('text:') or len(matches) != 1:
        return None
    return matches[0].as_string()


def _reload_selected_module_definition(
    group: NodeTree, backend: BlenderGroupBackend, *,
    explicit_source: str | None = None, module_context: str | None = None,
) -> NodeTree:
    """Reload an exact MODULE_DEF specialization into its selected datablock."""
    function_id, instance_key = resolve_selected_module_authority(group)
    session = backend.new_source_callable_session()
    prepared, owner_scope = prepare_selected_module_definition(
        session, function_id, instance_key,
        explicit_source=explicit_source, module_context=module_context, reader=_read_selected_text_source,
    )
    transaction = BlenderGroupBuildTransaction()
    context = FunctionMaterializationContext(
        function_group_cache={}, function_group_transaction=transaction,
        function_compilation_trace=FunctionCompilationTrace(),
        source_callable_session=session,
    )
    materialization = IRFunctionMaterialization(function_id, IRFunctionMaterializationMode.SHARED)
    try:
        result = FunctionMaterializer(group_backend=backend).materialize_module(
            prepared, materialization, context,
            selected_group=group, selected_instance_key=instance_key,
        )
        if result.group is not transaction.working_for(group) or result.owner_scope != owner_scope:
            raise CompileError('Selected module Reload changed physical group ownership')
        transaction.commit()
    except Exception:
        transaction.rollback()
        raise
    return result.group


def update_library_catalog_group(
    group: NodeTree, namespace: str | None = None, name: str | None = None, *, source: str | None = None,
    module_context: str | None = None,
) -> NodeTree:
    """Reload the exact selected source function and return its live native group."""
    environment = resolve_environment()
    if str(group.get('nodeforge_module_definition') or ''):
        if namespace is not None or name is not None:
            raise CompileError('MODULE_DEF Reload uses its canonical source definition, not a catalog name')
        return _reload_selected_module_definition(
            group, _new_group_backend(environment),
            explicit_source=source, module_context=module_context,
        )
    if source is not None or module_context is not None:
        raise CompileError('Explicit source Reload is supported only for MODULE_DEF groups')
    record = resolve_reloadable_library_entry(
        group, namespace, name, resolved_environment=environment
    )
    return update_materialized_library_entry_group_for_record(
        record, group, _new_group_backend(environment)
    )


def update_expression_group(group: NodeTree, source: str) -> NodeTree:
    """Update a selected standalone Function Node Group from unified source.

    Updating generated-root scripts is deliberately unsupported. Canonical
    module definitions instead use the same selected in-place Reload boundary.
    """
    if not str(group.get('nodeforge_module_definition') or ''):
        raise CompileError(
            'Update requires a canonical MODULE_DEF Function Node Group; '
            'legacy generated-root scripts are unsupported'
        )
    function_id = parse_module_definition_function_id(group['nodeforge_module_definition'])
    if cast(ModuleId, function_id.module).kind != 'ROOT_TEXT':
        raise CompileError('Use source Reload for Local, Examples and package definitions')
    return update_library_catalog_group(
        group, source=source, module_context=cast(ModuleId, function_id.module).origin,
    )


def create_mesh_compute_modifier(
    source: str, owner: Object | None, name: str = "NodeForge Mesh Compute", *,
    resolved_environment: SourceEnvironment | None = None,
) -> NodeTree:
    """Compile a trusted root onto a private modifier with transactional rollback."""
    if owner is None or getattr(owner, "type", None) != "MESH":
        raise CompileError("Mesh Compute requires a selected Mesh Object")
    validate_install_target(owner)
    backend = _new_group_backend(resolved_environment)
    prepared, session = _prepare_mesh_compute_root(backend, source, name=name)
    if not requires_mesh_compute(prepared):
        raise CompileError("Mesh Compute modifier requires an imported Mesh Compute function")
    return _install_prepared_mesh_compute_modifier(backend, prepared, session, owner, name=name)


def _install_prepared_mesh_compute_modifier(
    backend: BlenderGroupBackend, prepared: SemanticGroupCompilation, session: SourceCallableSession,
    owner: Object | None, *, name: str,
) -> NodeTree:
    """Install an already-prepared runtime root using the existing atomic cutover."""
    if owner is None or getattr(owner, "type", None) != "MESH":
        raise CompileError("Mesh Compute requires a selected Mesh Object")
    target_modifier = validate_install_target(owner)
    if not requires_mesh_compute(prepared):
        raise CompileError("Mesh Compute modifier requires an imported runtime function")
    build_tx = BlenderGroupBuildTransaction()

    def finalize(group: NodeTree) -> None:
        """Attach the candidate modifier and runtime to this build transaction."""
        attach_install_candidate(group, owner, target_modifier, build_tx, name=name)

    request = BlenderGroupBuildRequest(
        prepared_compilation=prepared,
        name=name,
        source_callable_session=session,
        helper_namespace=name,
        function_group_transaction=build_tx,
        mesh_compute_modifier_target=owner,
    )
    try:
        group = backend.create_or_update(request, finalize_before_commit=finalize)
        build_tx.commit()
        return group
    except BaseException:
        build_tx.rollback()
        raise


def update_mesh_compute_modifier(source: str, owner: Object) -> NodeTree:
    """Reload a private Mesh Compute root by swapping a fresh, prepared group.

    The previous root's nodes, published proxy Mesh and callback remain untouched
    through compilation. The existing group transaction coordinates the reversible
    modifier/FCurve cutover with binding activation at its single commit PONR.
    """
    # An ordinary Reload retains the existing callback until commit. After a
    # .blend reopen there is no trusted callback; the validated saved root is
    # instead held in MISSING_RUNTIME with an already empty published Mesh.
    if saved_runtime_status(owner) == 'MISSING_RUNTIME':
        previous = None
        modifier, old_group = suspend_saved_runtime_binding(owner)
    else:
        previous = suspend_modifier_binding(owner)
        modifier, old_group = previous.modifier, previous.group
    build_tx = BlenderGroupBuildTransaction()
    captured_old = ()
    old_manifest = None
    try:
        validate_reload_target(owner, modifier, old_group)
        old_manifest = generated_resources.read_group_manifest(old_group)
        captured_old = generated_resources.capture_owned_resource_ids(old_group, old_manifest)
        backend = _new_group_backend()
        # Keep the durable root owner ID but build a *new* provisional physical
        # Tree; do not mutate the authoritative group or its actual mesh output.
        prepared, session = _prepare_mesh_compute_root(
            backend, source, name=old_group.name, existing_group=old_group,
        )
        if not requires_mesh_compute(prepared):
            raise CompileError("Reload Compute requires an imported Mesh Compute function")

        def finalize(new_group: NodeTree) -> None:
            """Attach migrated inputs and runtime activation to this build transaction."""
            attach_reload_candidate(new_group, owner, modifier, old_group, build_tx)

        request = BlenderGroupBuildRequest(
            prepared_compilation=prepared, name=old_group.name,
            source_callable_session=session, helper_namespace=old_group.name,
            function_group_transaction=build_tx, mesh_compute_modifier_target=owner,
            mesh_compute_replaced_group=old_group,
        )
        result = backend.create_or_update(request, finalize_before_commit=finalize)
        build_tx.commit()
    except BaseException as error:
        try:
            build_tx.rollback()
        finally:
            if not getattr(error, "may_have_mutated", False):
                resume_modifier_binding(modifier)
        raise

    # Commit has completed; failures from resource retirement are warnings, not
    # precommit rollbacks. This stage cannot touch the active new runtime group.
    try:
        retire_previous_root(previous, old_group, result, old_manifest, captured_old)
    finally:
        resume_modifier_binding(modifier)
    return result


__all__ = [
    "CompileError",
    "create_expression_group",
    "compile_script_auto",
    "create_selected_library_group_auto",
    "create_mesh_compute_modifier",
    "update_mesh_compute_modifier",
    "update_expression_group",
    "update_library_catalog_group",
    "create_library_catalog_group",
    "create_package_function_group",
]