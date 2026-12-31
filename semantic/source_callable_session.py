"""Root-scoped source callable preparation and snapshot cache."""

from __future__ import annotations

from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Mapping, cast

if TYPE_CHECKING:
    from .call_resolution import CallableEnvironment
    from .group import SemanticGroupCompilation

from .source_snapshots import SourceModuleSnapshot
from ..core.source_catalog import LibraryEntryRecord

from .callable_contracts import SourceCallableContract, SourceCallableParameter, GroupInputContract, GroupOutputContract, normalize_callable_keyword
from ..core.compiler_identities import (
    FunctionId, GroupCompilationIdentity, ModuleId, library_function_id_for_record,
    inline_expansion_owner_scope,
)
from ..core.errors import CompileError, InternalCompilerError
from .source_callables import PreparedSourceCallable, SourceCallablePreparationKey
from .services import SelectedTextSource, SourceEnvironment

from .source_modules import parse_source_module, resolve_source_module
from ..core.source_catalog import _path_key
from .compile_time import detached_compile_time_mapping
from .source_definition_contract import validate_source_definition_contract
from .parsing import annotation_path, _extract_function_imports
from .class_declarations import resolve_visible_class
from ..core.class_types import ClassType, ClassField, ClassLayout, class_schema_id
from .constants import TYPE_TOKEN_NAMES
from .consteval import _const_eval, ConstEvalUnavailable
import ast
from .runtime_capabilities import RuntimeRole
from .ir import IRInputDeclaration, IRFunctionMaterialization, IRFunctionMaterializationMode

class SourceCallableSession:
    """Own one root-attempt source snapshot and owner-specific preparation cache."""

    def __init__(self, *, resolved_environment: SourceEnvironment) -> None:
        """Share one eager environment or compiler demand view through recursive preparation."""
        self.resolved_environment = resolved_environment
        self.source_snapshots: dict[FunctionId, str] = {}
        self.module_snapshots: dict[ModuleId, SourceModuleSnapshot] = {}
        self.module_environments: dict[ModuleId, tuple[CallableEnvironment, Mapping[str, object]]] = {}
        self.module_final_compile_time: dict[ModuleId, Mapping[str, object]] = {}
        self.validated_module_contracts: set[ModuleId] = set()
        self.class_layouts: dict[ClassType, ClassLayout] = {}
        self.class_schema_ids: dict[ClassType, str] = {}
        self._active_class_layouts: list[tuple[ClassType, str | None]] = []
        self.prepared: dict[SourceCallablePreparationKey, PreparedSourceCallable] = {}
        self._active_stack: list[FunctionId] = []

    def capture_source_module(self, record: LibraryEntryRecord) -> SourceModuleSnapshot:
        """Freeze a selected Local or Examples .nf module within this attempt."""
        if (record.namespace not in {"local", "examples"}
                or record.source_path is None or record.source_path.suffix != ".nf"):
            raise CompileError("Selected source module must be a Local/Examples .nf file")
        module_id = ModuleId(record.namespace.upper(), record.source_origin)
        snapshot = self.module_snapshots.get(module_id)
        if snapshot is None:
            snapshot = parse_source_module(record.source_path.read_text(encoding="utf-8"), module_id)
            self.module_snapshots[module_id] = snapshot
        return snapshot

    def capture_local_module(self, record: LibraryEntryRecord) -> SourceModuleSnapshot:
        """Retain the Local-specific entry point for source-module callers."""
        if record.namespace != "local":
            raise CompileError("Selected Local module must be a Local .nf source file")
        return self.capture_source_module(record)

    def _selected_package_snapshot(self, module: ModuleId) -> SourceModuleSnapshot:
        """Use the selected physical module from the environment's frozen exports."""
        package = self.resolved_environment.package_by_id(module.package_id)
        if package is None:
            raise CompileError('Selected package module definition is no longer exported')
        # Reload uses its saved physical module, never an ambiguous leaf
        # alias that may now belong to another package module.
        if package.failure is not None:
            package.failure.raise_error()
        snapshot = package.source_modules.get(module)
        if snapshot is None:
            raise CompileError('Selected package module definition is no longer exported')
        return snapshot

    def _selected_file_snapshot(self, module: ModuleId) -> SourceModuleSnapshot:
        """Read only the canonical Local or Examples origin selected by the index."""
        catalog = self.resolved_environment.catalog(module.kind.lower())
        catalog._raise_if_failed()
        index = catalog.local_index if module.kind == 'LOCAL' else catalog.examples_index
        record = None if index is None else index.find_origin(module.origin)
        if (record is None or record.source_path is None or record.source_path.suffix != '.nf'
                or _path_key(record.source_path) != module.origin):
            raise CompileError(f'Selected {module.kind} module source is unavailable: {module.origin}')
        snapshot = parse_source_module(record.source_path.read_text(encoding='utf-8'), module)
        return snapshot

    def snapshot_for_selected_definition(
        self, function_id: FunctionId, *, explicit_source: str | None = None, module_context: str | None = None,
        reader: SelectedTextSource | None = None,
    ) -> SourceModuleSnapshot:
        """Resolve the selected definition's current exact module revision once.

        Package selection uses environment-frozen exports; Local and Examples
        use their canonical index origins. ROOT_TEXT needs either an explicitly
        supplied revision/context or a unique live Text ID binding.
        """
        # Selected module-definition identities require a ModuleId at construction.
        module = cast(ModuleId, function_id.module)
        if module.kind == 'PACKAGE':
            snapshot = self._selected_package_snapshot(module)
        elif module.kind in {'LOCAL', 'EXAMPLES'}:
            snapshot = self._selected_file_snapshot(module)
        else:
            if explicit_source is not None:
                if module_context != module.origin:
                    raise CompileError('Selected Text/string Reload requires its original module context')
                snapshot = parse_source_module(explicit_source, module)
            else:
                source = reader(module) if reader is not None else None
                if source is None:
                    raise CompileError(
                        'Selected source has no unique live Text binding; '
                        'supply new source with its original module context'
                    )
                snapshot = parse_source_module(source, module)
        try:
            snapshot.definition_ref(function_id.name)
        except CompileError as exc:
            raise CompileError(f'Selected source module no longer declares {function_id.name!r}') from exc
        stored = self.module_snapshots.setdefault(module, snapshot)
        if stored is not snapshot:
            raise CompileError('Source revision changed during selected Reload')
        return snapshot

    def callable_environment_for_module(
        self, snapshot: SourceModuleSnapshot,
    ) -> tuple[CallableEnvironment, Mapping[str, object]]:
        """Resolve an imported module's own names once, without executing its body."""
        from .group import resolve_module_callable_environment
        stored = self.module_snapshots.setdefault(snapshot.module_id, snapshot)
        if stored is not snapshot:
            raise CompileError("Conflicting source revisions for one imported module")
        self.preflight_module_contracts(snapshot)
        result = self.module_environments.get(snapshot.module_id)
        if result is None:
            result = resolve_module_callable_environment(snapshot, self.resolved_environment, self)
            final_values = self.remember_module_final_compile_time(snapshot, result[1])
            result = result[0], final_values
            self.module_environments[snapshot.module_id] = result
        return result

    def remember_module_final_compile_time(
        self, snapshot: SourceModuleSnapshot, values: Mapping[str, object],
    ) -> Mapping[str, object]:
        """Freeze one defining module's final CT bindings for this source revision.

        This is not the caller's lexical state at any invocation point. Imported
        modules can have a different final value for the same symbol.
        """
        known = self.module_snapshots.setdefault(snapshot.module_id, snapshot)
        if known is not snapshot:
            raise CompileError("Conflicting module snapshot during CT context capture")
        existing = self.module_final_compile_time.get(snapshot.module_id)
        if existing is None:
            existing = MappingProxyType(detached_compile_time_mapping(values))
            self.module_final_compile_time[snapshot.module_id] = existing
        return existing

    def preflight_module_contracts(
        self, snapshot: SourceModuleSnapshot, final_values: Mapping[str, object] | None = None,
    ) -> Mapping[str, object]:
        """Validate every selected declaration once, before physical publication.

        Only source-level signature/shape restrictions are eager. Runtime body
        expression typing and extension execution remain demand-driven.
        """
        if final_values is None:
            final_values = resolve_source_module(snapshot).preprocessed.final_compile_time.values
        values = self.remember_module_final_compile_time(snapshot, final_values)
        if snapshot.module_id in self.validated_module_contracts:
            return values
        for declaration in snapshot.classes.values():
            self.resolve_class_layout(declaration.typ)
        definitions: list[tuple[str, ast.FunctionDef, ClassType | None]] = [(name, fn, None) for name, fn in snapshot.definitions.items()]
        definitions.extend((f"{decl.typ.name}.{name}", fn, decl.typ)
                           for decl in snapshot.classes.values() for name, fn in decl.methods.items())
        def resolve_type(token: ast.expr) -> ClassType:
            typ = self.resolve_class_annotation(snapshot, token)
            self.resolve_class_layout(typ)
            return typ
        for name, fn, self_type in definitions:
            definition_owner = snapshot.definition_ref(name).stable_key()
            validate_source_definition_contract(
                fn, owner_scope=definition_owner,
                declaration_owner=definition_owner,
                compile_time_values=values,
                module_origin=snapshot.module_id.origin,
                type_resolver=resolve_type,
                self_type=self_type,
            )
        self.validated_module_contracts.add(snapshot.module_id)
        return values

    def resolve_class_annotation(self, snapshot: SourceModuleSnapshot, token: ast.expr) -> ClassType:
        """Resolve only the import named by this type reference, without preflight recursion."""
        from .group import _validate_import_bindings, _validate_package_import_bindings
        path = annotation_path(token)
        if path is None:
            raise CompileError("Invalid class type annotation")
        first, *rest = path
        if not rest and first in snapshot.classes:
            return snapshot.classes[first].typ
        _, imports, packages = _extract_function_imports(snapshot.tree.body)
        selected = [item for item in imports if item.exposed_name == first]
        selected_packages = [item for item in packages if item.exposed_name == first]
        if selected and selected_packages:
            raise CompileError(f"Ambiguous class type reference {first!r}")
        classes, namespaces, package_bindings = {}, {}, {}
        if selected_packages and rest:
            package_bindings = _validate_package_import_bindings(selected_packages, (), {}, self.resolved_environment)
        elif selected:
            _validate_import_bindings(
                selected, (), {}, self.resolved_environment, class_bindings=classes,
                directory_bindings=namespaces, source_callable_session=self,
                allow_local_runtime=False, type_only=True,
            )
        typ = resolve_visible_class(path, classes, namespaces, package_bindings, self)
        if typ is not None:
            return typ
        raise CompileError(f"Unsupported function parameter annotation: {'.'.join(path)} (unknown class)")

    def resolve_class_layout(self, typ: ClassType, *, incoming_field: str | None = None) -> ClassLayout:
        """Resolve the finite field graph and memoize transitive layout identities."""
        if typ in self.class_layouts:
            return self.class_layouts[typ]
        if any(active == typ for active, _ in self._active_class_layouts):
            cycle_start = next(i for i, (active, _) in enumerate(self._active_class_layouts) if active == typ)
            cycle = (*self._active_class_layouts[cycle_start:], (typ, incoming_field))
            chain = " -> ".join(
                f"{owner}.{field}" for (owner, _), (_, field) in zip(cycle, cycle[1:])
            )
            raise CompileError(f"Recursive class fields are unsupported: {chain} -> {typ}")
        snapshot = self.module_snapshots[typ.module]
        declaration = snapshot.classes[typ.name]
        values = self.module_final_compile_time.get(typ.module)
        if values is None:
            values = self.remember_module_final_compile_time(
                snapshot, resolve_source_module(snapshot).preprocessed.final_compile_time.values,
            )
        self._active_class_layouts.append((typ, incoming_field))
        try:
            fields = []
            for field in declaration.fields:
                # Source snapshot capture already validated simple annotated targets.
                target = cast(ast.Name, field.target)
                token = field.annotation
                field_type = TYPE_TOKEN_NAMES.get(token.id) if isinstance(token, ast.Name) else None
                if field_type is None:
                    field_type = self.resolve_class_annotation(snapshot, token)
                if isinstance(field_type, ClassType):
                    self.resolve_class_layout(field_type, incoming_field=target.id)
                has_default = field.value is not None
                default = None
                if has_default:
                    if isinstance(field_type, ClassType):
                        raise CompileError(f"Class field {typ.name}.{target.id} cannot have a class default")
                    try:
                        default = _const_eval(field.value, values)
                    except ConstEvalUnavailable as exc:
                        raise CompileError(f"Field {typ.name}.{target.id} requires a compile-time default") from exc
                try:
                    fields.append(ClassField(target.id, field_type, has_default, default))
                except (ValueError, TypeError, CompileError) as exc:
                    raise CompileError(f"Invalid field {typ.name}.{target.id}: {exc}") from exc
            layout = ClassLayout(typ, tuple(fields))
            self.class_schema_ids[typ] = class_schema_id(layout, self.class_schema_ids)
            self.class_layouts[typ] = layout
            return layout
        finally:
            self._active_class_layouts.pop()

    @staticmethod
    def method_self_type(snapshot: SourceModuleSnapshot, name: str) -> ClassType | None:
        """Resolve a private declaration's implicit receiver without exposing it publicly."""
        if "." not in name:
            return None
        snapshot.definition_ref(name)
        return snapshot.classes[name.split(".")[0]].typ

    def type_resolver(self, environment: CallableEnvironment) -> Callable[[ast.expr], ClassType]:
        """Create a type resolver using the defining lexical namespace."""
        def resolve(token: ast.expr) -> ClassType:
            path = annotation_path(token)
            typ = resolve_visible_class(path, environment.class_types, environment.local_namespaces,
                                        environment.package_namespaces, self)
            if typ is None:
                raise CompileError(f"Unsupported function parameter annotation: {'.'.join(path or ())}")
            self.resolve_class_layout(typ)
            return typ
        return resolve

    def interface_class_schemas(
        self, inputs: tuple[GroupInputContract, ...], outputs: tuple[GroupOutputContract, ...],
    ) -> tuple[tuple[ClassType, str], ...]:
        """Detach the unique transitive schema IDs needed by the prepared interface."""
        types = {item.typ for item in (*inputs, *outputs) if isinstance(item.typ, ClassType)}
        for typ in types:
            self.resolve_class_layout(typ)
        return tuple((typ, self.class_schema_ids[typ]) for typ in types)

    def _source_snapshot(self, function_id: FunctionId, source_supplier) -> str:
        """Capture one coherent definition source snapshot for this root attempt."""
        source = self.source_snapshots.get(function_id)
        if source is None:
            source = source_supplier()
            if not isinstance(source, str):
                raise InternalCompilerError("Internal error: source-backed callable supplier did not return source text")
            self.source_snapshots[function_id] = source
        return source

    def _cache_library_preparation(
        self, key: SourceCallablePreparationKey, function_id: FunctionId,
        group: "SemanticGroupCompilation", source_record: LibraryEntryRecord,
    ) -> PreparedSourceCallable:
        """Build the library parameter contract and verify its physical cache owner."""
        parameters = tuple(
            SourceCallableParameter(
                input_index=input_index,
                source_name=item.source_name,
                display_name=item.display_name,
                keyword_key=normalize_callable_keyword(item.display_name),
                typ=item.typ,
                public=True,
            )
            for input_index, item in enumerate(group.interface.inputs)
        )
        contract = SourceCallableContract(function_id, parameters, group.interface.outputs)
        if contract.function_id != key.function_id or group.identity.owner_scope != key.owner_scope:
            raise InternalCompilerError("Internal error: prepared source callable cache key does not match semantic result")
        prepared = PreparedSourceCallable(contract, group, source_record)
        self.prepared[key] = prepared
        return prepared

    def _preparation_cache_hit(self, key: SourceCallablePreparationKey) -> PreparedSourceCallable | None:
        """Reuse a prepared owner or reject a recursive miss before source capture."""
        cached = self.prepared.get(key)
        if cached is not None:
            return cached
        if key.function_id in self._active_stack:
            chain = " -> ".join(item.name for item in self._active_stack + [key.function_id])
            raise CompileError(f"Recursive source function calls are not supported: {chain}")
        return None

    def _prepare(
        self,
        *,
        function_id: FunctionId,
        identity: GroupCompilationIdentity,
        source_supplier: Callable[[], str],
        helper_namespace: str,
        source_record: LibraryEntryRecord,
    ) -> PreparedSourceCallable:
        """Prepare/cache one exact library-source group and callable contract."""
        key = SourceCallablePreparationKey(function_id, identity.owner_scope)
        cached = self._preparation_cache_hit(key)
        if cached is not None:
            return cached
        source = self._source_snapshot(function_id, source_supplier)
        self._active_stack.append(function_id)
        try:
            from .group import analyze_group_source
            group = analyze_group_source(
                source,
                compilation_identity=identity,
                resolved_environment=self.resolved_environment,
                helper_namespace=helper_namespace,
                source_callable_session=self,
                runtime_role=RuntimeRole.NESTED,
            )
        finally:
            popped = self._active_stack.pop()
            if popped != function_id:
                raise InternalCompilerError("Internal error: source-call semantic activity stack was corrupted")
        if group.source != source:
            raise InternalCompilerError("Internal error: prepared source callable changed its captured source snapshot")
        return self._cache_library_preparation(key, function_id, group, source_record)

    def _cache_definition_preparation(
        self, key: SourceCallablePreparationKey, function_id: FunctionId,
        group: "SemanticGroupCompilation", source_record: LibraryEntryRecord | None,
    ) -> PreparedSourceCallable:
        """Build the definition contract from ordered declarations and cache it."""
        inputs = {item.source_name: (index, item) for index, item in enumerate(group.interface.inputs)}
        parameters = []
        for declaration in group.body.statements:
            if not isinstance(declaration, IRInputDeclaration):
                continue
            indexed = inputs.get(declaration.target_name)
            if indexed is None:
                raise InternalCompilerError(f"Internal error: function interface lost parameter {declaration.target_name!r}")
            input_index, contract = indexed
            parameters.append(SourceCallableParameter(
                input_index=input_index,
                source_name=declaration.target_name,
                display_name=contract.display_name,
                keyword_key=declaration.target_name,
                typ=contract.typ,
                public=True,
                has_default=contract.has_default,
                interface_origin=contract.interface_origin,
            ))
        prepared = PreparedSourceCallable(
            SourceCallableContract(function_id, tuple(parameters), group.interface.outputs),
            group,
            source_record,
        )
        self.prepared[key] = prepared
        return prepared

    def prepare_definition(
        self,
        *,
        function_id: FunctionId,
        identity: GroupCompilationIdentity,
        fn: ast.FunctionDef,
        callable_environment: "CallableEnvironment",
        compile_time_values: Mapping[str, object] | None,
        helper_namespace: str,
        source_record: LibraryEntryRecord | None = None,
        source_module: SourceModuleSnapshot | None = None,
        runtime_role: RuntimeRole | None = None,
    ) -> PreparedSourceCallable:
        """Compile one FunctionDef AST directly under its physical shared/unique owner."""

        from .function_bodies import compile_function_definition

        key = SourceCallablePreparationKey(function_id, identity.owner_scope)
        cached = self._preparation_cache_hit(key)
        if cached is not None:
            return cached
        source = ast.unparse(fn)
        if source_module is not None:
            stored = self.module_snapshots.setdefault(source_module.module_id, source_module)
            if stored is not source_module:
                raise CompileError("Source module revision changed during one compilation attempt")
        existing_source = self.source_snapshots.setdefault(function_id, source)
        if existing_source != source:
            raise CompileError("Source function changed during a single preparation attempt")
        self._active_stack.append(function_id)
        try:
            group = compile_function_definition(
                fn,
                compilation_identity=identity,
                callable_environment=callable_environment,
                resolved_environment=self.resolved_environment,
                compile_time_values=compile_time_values,
                source_callable_session=self,
                helper_namespace=helper_namespace,
                runtime_role=runtime_role,
                self_type=self.method_self_type(source_module, function_id.name) if source_module is not None else None,
            )
        finally:
            popped = self._active_stack.pop()
            if popped != function_id:
                raise InternalCompilerError("Internal error: source function compilation stack was corrupted")
        if group.identity.owner_scope != key.owner_scope:
            raise InternalCompilerError("Internal error: function body changed its physical owner")
        return self._cache_definition_preparation(key, function_id, group, source_record)

    def prepare_library(
        self,
        *,
        function_id: FunctionId,
        identity: GroupCompilationIdentity,
        record,
    ) -> PreparedSourceCallable:
        """Prepare one pure source-only catalog entry without importing Python modules."""
        if function_id != library_function_id_for_record(record):
            raise CompileError("Source preparation FunctionId does not match selected canonical record")
        source_path = getattr(record, "source_path", None)
        if source_path is None or getattr(record, "module_path", None) is not None:
            raise InternalCompilerError("Internal error: prepare_library requires a pure source-only record")
        return self._prepare(
            function_id=function_id,
            identity=identity,
            source_supplier=lambda: source_path.read_text(encoding="utf-8"),
            helper_namespace=getattr(record, "name", function_id.name),
            source_record=record,
        )

    def get_inline_prepared(self, materialization) -> PreparedSourceCallable:
        """Fetch an INLINE region using its ephemeral occurrence-scoped owner.

        The backend consumes the prepared IR; it must never ask a physical
        function-group materializer to create or locate an inline group.
        """
        if (not isinstance(materialization, IRFunctionMaterialization)
                or materialization.mode is not IRFunctionMaterializationMode.INLINE):
            raise InternalCompilerError("Internal error: inline preparation requires an INLINE source call")
        owner = inline_expansion_owner_scope(materialization.call_site)
        return self.get_prepared(SourceCallablePreparationKey(materialization.callee, owner))

    def get_prepared(self, key: SourceCallablePreparationKey) -> PreparedSourceCallable:
        """Return the exact cached owner-specific artifact required by backend lowering."""
        try:
            return self.prepared[key]
        except KeyError as exc:
            raise InternalCompilerError("Internal error: source-call backend requested an unprepared callable") from exc



__all__ = ["SourceCallableSession"]
