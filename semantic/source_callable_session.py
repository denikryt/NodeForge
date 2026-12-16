"""Root-scoped source callable preparation and snapshot cache."""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from .callable_contracts import SourceCallableContract, SourceCallableParameter, normalize_callable_keyword
from ..compiler_identities import FunctionId, GroupCompilationIdentity, ModuleId
from ..errors import CompileError
from .source_callables import PreparedSourceCallable, SourceCallablePreparationKey

class SourceCallableSession:
    """Own one root-attempt source snapshot and owner-specific preparation cache."""

    def __init__(self, *, resolved_environment) -> None:
        """Share one eager environment or compiler demand view through recursive preparation."""
        self.resolved_environment = resolved_environment
        self.source_snapshots: dict[FunctionId, str] = {}
        self.module_snapshots = {}
        self.module_environments = {}
        self.module_final_compile_time = {}
        self.validated_module_contracts = set()
        self.class_layouts = {}
        self.class_schema_ids = {}
        self._active_class_layouts = []
        self.prepared: dict[SourceCallablePreparationKey, PreparedSourceCallable] = {}
        self._active_stack: list[FunctionId] = []

    def capture_source_module(self, record):
        """Freeze a selected Local or Examples .nf module within this attempt."""
        from .source_modules import parse_source_module
        if (record.namespace not in {"local", "examples"}
                or record.source_path is None or record.source_path.suffix != ".nf"):
            raise CompileError("Selected source module must be a Local/Examples .nf file")
        module_id = ModuleId(record.namespace.upper(), record.source_origin)
        snapshot = self.module_snapshots.get(module_id)
        if snapshot is None:
            snapshot = parse_source_module(record.source_path.read_text(encoding="utf-8"), module_id)
            self.module_snapshots[module_id] = snapshot
        return snapshot

    def capture_local_module(self, record):
        """Retain the Local-specific entry point for source-module callers."""
        if record.namespace != "local":
            raise CompileError("Selected Local module must be a Local .nf source file")
        return self.capture_source_module(record)

    def snapshot_for_selected_definition(
        self, function_id: FunctionId, *, explicit_source=None, module_context=None,
    ):
        """Resolve the selected definition's current exact module revision once.

        Package selection uses environment-frozen exports; Local and Examples
        use their canonical index origins. ROOT_TEXT needs either an explicitly
        supplied revision/context or a unique live Text ID binding.
        """
        from .source_modules import parse_source_module
        from ..catalog import _path_key
        module = function_id.module
        if module.kind == 'PACKAGE':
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
        elif module.kind in {'LOCAL', 'EXAMPLES'}:
            catalog = self.resolved_environment.catalog(module.kind.lower())
            catalog._raise_if_failed()
            index = catalog.local_index if module.kind == 'LOCAL' else catalog.examples_index
            record = None if index is None else index.find_origin(module.origin)
            if (record is None or record.source_path is None or record.source_path.suffix != '.nf'
                    or _path_key(record.source_path) != module.origin):
                raise CompileError(f'Selected {module.kind} module source is unavailable: {module.origin}')
            snapshot = parse_source_module(record.source_path.read_text(encoding='utf-8'), module)
        else:
            if explicit_source is not None:
                if module_context != module.origin:
                    raise CompileError('Selected Text/string Reload requires its original module context')
                snapshot = parse_source_module(explicit_source, module)
            else:
                from ..compiler_identities import TEXT_MODULE_CONTEXT_PROP
                import bpy
                matches = [text for text in bpy.data.texts
                           if str(text.get(TEXT_MODULE_CONTEXT_PROP) or '') == module.origin]
                if not module.origin.startswith('text:') or len(matches) != 1:
                    raise CompileError(
                        'Selected source has no unique live Text binding; '
                        'supply new source with its original module context'
                    )
                snapshot = parse_source_module(matches[0].as_string(), module)
        try:
            snapshot.definition_ref(function_id.name)
        except CompileError as exc:
            raise CompileError(f'Selected source module no longer declares {function_id.name!r}') from exc
        stored = self.module_snapshots.setdefault(module, snapshot)
        if stored is not snapshot:
            raise CompileError('Source revision changed during selected Reload')
        return snapshot

    def callable_environment_for_module(self, snapshot):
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

    def remember_module_final_compile_time(self, snapshot, values):
        """Freeze one defining module's final CT bindings for this source revision.

        This is not the caller's lexical state at any invocation point. Imported
        modules can have a different final value for the same symbol.
        """
        from .compile_time import detached_compile_time_mapping
        known = self.module_snapshots.setdefault(snapshot.module_id, snapshot)
        if known is not snapshot:
            raise CompileError("Conflicting module snapshot during CT context capture")
        existing = self.module_final_compile_time.get(snapshot.module_id)
        if existing is None:
            existing = MappingProxyType(detached_compile_time_mapping(values))
            self.module_final_compile_time[snapshot.module_id] = existing
        return existing

    def preflight_module_contracts(self, snapshot, final_values=None):
        """Validate every selected declaration once, before physical publication.

        Only source-level signature/shape restrictions are eager. Runtime body
        expression typing and extension execution remain demand-driven.
        """
        if final_values is None:
            from .source_modules import resolve_source_module
            final_values = resolve_source_module(snapshot).preprocessed.final_compile_time.values
        values = self.remember_module_final_compile_time(snapshot, final_values)
        if snapshot.module_id in self.validated_module_contracts:
            return values
        from .source_definition_contract import validate_source_definition_contract
        for declaration in snapshot.classes.values():
            self.resolve_class_layout(declaration.typ)
        definitions = [(name, fn, None) for name, fn in snapshot.definitions.items()]
        definitions.extend((f"{decl.typ.name}.{name}", fn, decl.typ)
                           for decl in snapshot.classes.values() for name, fn in decl.methods.items())
        def resolve_type(token):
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

    def resolve_class_annotation(self, snapshot, token):
        """Resolve only the import named by this type reference, without preflight recursion."""
        from .class_declarations import annotation_path, resolve_visible_class
        from .parsing import _extract_function_imports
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

    def resolve_class_layout(self, typ, *, incoming_field=None):
        """Resolve the finite field graph and memoize transitive layout identities."""
        from .class_types import ClassType, ClassField, ClassLayout, class_schema_id
        from .constants import TYPE_TOKEN_NAMES
        from .source_modules import resolve_source_module
        from .consteval import _const_eval, ConstEvalUnavailable
        import ast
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
                token = field.annotation
                field_type = TYPE_TOKEN_NAMES.get(token.id) if isinstance(token, ast.Name) else None
                if field_type is None:
                    field_type = self.resolve_class_annotation(snapshot, token)
                if isinstance(field_type, ClassType):
                    self.resolve_class_layout(field_type, incoming_field=field.target.id)
                has_default = field.value is not None
                default = None
                if has_default:
                    if isinstance(field_type, ClassType):
                        raise CompileError(f"Class field {typ.name}.{field.target.id} cannot have a class default")
                    try:
                        default = _const_eval(field.value, values)
                    except ConstEvalUnavailable as exc:
                        raise CompileError(f"Field {typ.name}.{field.target.id} requires a compile-time default") from exc
                try:
                    fields.append(ClassField(field.target.id, field_type, has_default, default))
                except (ValueError, TypeError, CompileError) as exc:
                    raise CompileError(f"Invalid field {typ.name}.{field.target.id}: {exc}") from exc
            layout = ClassLayout(typ, tuple(fields))
            self.class_schema_ids[typ] = class_schema_id(layout, self.class_schema_ids)
            self.class_layouts[typ] = layout
            return layout
        finally:
            self._active_class_layouts.pop()

    @staticmethod
    def method_self_type(snapshot, name):
        """Resolve a private declaration's implicit receiver without exposing it publicly."""
        if "." not in name:
            return None
        snapshot.definition_ref(name)
        return snapshot.classes[name.split(".")[0]].typ

    def type_resolver(self, environment):
        """Create a type resolver using the defining lexical namespace."""
        from .class_declarations import annotation_path, resolve_visible_class
        def resolve(token):
            path = annotation_path(token)
            typ = resolve_visible_class(path, environment.class_types, environment.local_namespaces,
                                        environment.package_namespaces, self)
            if typ is None:
                raise CompileError(f"Unsupported function parameter annotation: {'.'.join(path or ())}")
            self.resolve_class_layout(typ)
            return typ
        return resolve

    def interface_class_schemas(self, inputs, outputs):
        """Detach the unique transitive schema IDs needed by the prepared interface."""
        from .class_types import ClassType
        types = {item.typ for item in (*inputs, *outputs) if isinstance(item.typ, ClassType)}
        for typ in types:
            self.resolve_class_layout(typ)
        return tuple((typ, self.class_schema_ids[typ]) for typ in types)

    def defining_module_compile_time(self, snapshot):
        """Resolve only the authoritative final CT context for one module."""
        cached = self.module_final_compile_time.get(snapshot.module_id)
        if cached is not None:
            if self.module_snapshots.get(snapshot.module_id) is not snapshot:
                raise CompileError("Conflicting module snapshot for defining CT context")
            return cached
        self.callable_environment_for_module(snapshot)
        return self.module_final_compile_time[snapshot.module_id]

    def _source_snapshot(self, function_id: FunctionId, source_supplier) -> str:
        """Capture one coherent definition source snapshot for this root attempt."""
        source = self.source_snapshots.get(function_id)
        if source is None:
            source = source_supplier()
            if not isinstance(source, str):
                raise CompileError("Internal error: source-backed callable supplier did not return source text")
            self.source_snapshots[function_id] = source
        return source

    def _prepare(
        self,
        *,
        function_id: FunctionId,
        identity: GroupCompilationIdentity,
        source_supplier,
        helper_namespace: str,
        source_record,
    ) -> PreparedSourceCallable:
        """Prepare/cache one exact library-source group and callable contract."""
        key = SourceCallablePreparationKey(function_id, identity.owner_scope)
        cached = self.prepared.get(key)
        if cached is not None:
            return cached
        if function_id in self._active_stack:
            chain = " -> ".join(item.name for item in self._active_stack + [function_id])
            raise CompileError(f"Recursive source function calls are not supported: {chain}")
        source = self._source_snapshot(function_id, source_supplier)
        self._active_stack.append(function_id)
        try:
            from .group import analyze_group_source
            from .runtime_capabilities import RuntimeRole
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
                raise CompileError("Internal error: source-call semantic activity stack was corrupted")
        if group.source != source:
            raise CompileError("Internal error: prepared source callable changed its captured source snapshot")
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
            raise CompileError("Internal error: prepared source callable cache key does not match semantic result")
        prepared = PreparedSourceCallable(contract, group, source_record)
        self.prepared[key] = prepared
        return prepared

    def prepare_definition(
        self,
        *,
        function_id: FunctionId,
        identity: GroupCompilationIdentity,
        fn,
        callable_environment,
        compile_time_values,
        helper_namespace: str,
        source_record=None,
        source_module=None,
        runtime_role=None,
    ) -> PreparedSourceCallable:
        """Compile one FunctionDef AST directly under its physical shared/unique owner."""
        import ast

        from .function_bodies import compile_function_definition

        key = SourceCallablePreparationKey(function_id, identity.owner_scope)
        cached = self.prepared.get(key)
        if cached is not None:
            return cached
        if function_id in self._active_stack:
            chain = " -> ".join(item.name for item in self._active_stack + [function_id])
            raise CompileError(f"Recursive source function calls are not supported: {chain}")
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
                raise CompileError("Internal error: source function compilation stack was corrupted")
        if group.identity.owner_scope != key.owner_scope:
            raise CompileError("Internal error: function body changed its physical owner")
        from .ir import IRInputDeclaration
        inputs = {item.source_name: (index, item) for index, item in enumerate(group.interface.inputs)}
        parameters = []
        for declaration in group.body.statements:
            if not isinstance(declaration, IRInputDeclaration):
                continue
            indexed = inputs.get(declaration.target_name)
            if indexed is None:
                raise CompileError(f"Internal error: function interface lost parameter {declaration.target_name!r}")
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

    def prepare_library(
        self,
        *,
        function_id: FunctionId,
        identity: GroupCompilationIdentity,
        record,
    ) -> PreparedSourceCallable:
        """Prepare one pure source-only catalog entry without importing Python modules."""
        from ..compiler_identities import library_function_id_for_record
        if function_id != library_function_id_for_record(record):
            raise CompileError("Source preparation FunctionId does not match selected canonical record")
        source_path = getattr(record, "source_path", None)
        if source_path is None or getattr(record, "module_path", None) is not None:
            raise CompileError("Internal error: prepare_library requires a pure source-only record")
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
        from ..compiler_identities import inline_expansion_owner_scope
        from .ir import IRFunctionMaterialization, IRFunctionMaterializationMode
        if (not isinstance(materialization, IRFunctionMaterialization)
                or materialization.mode is not IRFunctionMaterializationMode.INLINE):
            raise CompileError("Internal error: inline preparation requires an INLINE source call")
        owner = inline_expansion_owner_scope(materialization.call_site)
        return self.get_prepared(SourceCallablePreparationKey(materialization.callee, owner))

    def get_prepared(self, key: SourceCallablePreparationKey) -> PreparedSourceCallable:
        """Return the exact cached owner-specific artifact required by backend lowering."""
        try:
            return self.prepared[key]
        except KeyError as exc:
            raise CompileError("Internal error: source-call backend requested an unprepared callable") from exc



__all__ = ["SourceCallableSession"]
