"""Physical materialization of editable reusable functions as Blender node groups.

The materializer consumes already-resolved compiler identities and materialization
policy. Source/catalog resolution and caller-node realization stay in their
feature modules, while physical GeometryNodeTree publication is delegated to an
explicit Blender group backend.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Callable, Mapping, MutableMapping, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree
    from .group_backend import BlenderGroupBuildTransaction, BlenderGroupBackend
    from ..semantic.function_instances import FunctionCompilationTrace
    from ..semantic.source_callable_session import SourceCallableSession
    from ..semantic.source_callables import PreparedSourceCallable
    from ..core.source_catalog import LibraryEntryRecord

from ..core.errors import CompileError, InternalCompilerError
from .group_build_request import BlenderGroupBuildRequest, FunctionGroupCache
from ..core.compiler_identities import FunctionId, ModuleId
from ..semantic.ir import IRFunctionMaterialization, IRFunctionMaterializationMode
from ..semantic.group import SemanticGroupCompilation
from ..semantic.function_instances import (
    direct_library_owner_scope_for_id, FUNCTION_INSTANCE_KEY_PROP,
    function_materialization_owner_scope, module_definition_owner_scope,
    instance_key_for_materialization, stamp_function_metadata, stored_fingerprint,
    FUNCTION_DEFINITION_OWNER_PROP,
)
from ..semantic.parsing import normalized_source



def _frozen_mapping(value: Mapping[str, object] | None) -> Mapping[str, object]:
    """Return an immutable shallow copy suitable for a materialization request."""
    return MappingProxyType(dict(value or {}))


@dataclass(frozen=True)
class FunctionMaterializationContext:
    """Borrow active compilation state for one nested materialization operation."""

    function_group_cache: FunctionGroupCache
    function_group_transaction: BlenderGroupBuildTransaction | None
    function_compilation_trace: FunctionCompilationTrace | None
    source_callable_session: SourceCallableSession | None = None


@dataclass(frozen=True)
class MaterializedFunctionGroup:
    """Return one materialized group together with its derived physical identity."""

    group: NodeTree
    instance_key: str
    owner_scope: str | None


@dataclass(frozen=True)
class LocalFunctionMaterializationSpec:
    """Resolved physical build request for one script-local reusable function."""

    materialization: IRFunctionMaterialization
    logical_namespace: str
    group_name: str
    prepared_compilation: SemanticGroupCompilation
    definition_owner: str
    own_inputs: Mapping[str, object]
    helper_namespace: str | None
    find_existing: Callable[..., NodeTree | None]
    is_live_group: Callable[[NodeTree], bool]
    finalize_group: Callable[[NodeTree, str | None, str], None]

    def __post_init__(self) -> None:
        """Freeze mappings and require one prepared source authority."""
        if not isinstance(self.prepared_compilation, SemanticGroupCompilation):
            raise TypeError("prepared_compilation must be SemanticGroupCompilation")
        object.__setattr__(self, "own_inputs", _frozen_mapping(self.own_inputs))


@dataclass(frozen=True)
class LibraryFunctionMaterializationSpec:
    """Resolved editable catalog definition ready for physical materialization."""

    namespace: str
    name: str
    record: LibraryEntryRecord
    prepared_compilation: SemanticGroupCompilation
    function_id: FunctionId
    source_callable_session: SourceCallableSession | None
    materialization: IRFunctionMaterialization | None
    group_name: str
    find_existing: Callable[..., NodeTree | None]
    write_package_metadata: Callable[[NodeTree, LibraryEntryRecord], None]

    def __post_init__(self) -> None:
        """Require one prepared source authority."""
        if not isinstance(self.prepared_compilation, SemanticGroupCompilation):
            raise TypeError("prepared_compilation must be SemanticGroupCompilation")


@dataclass(frozen=True)
class LibraryFunctionUpdateSpec:
    """Resolved selected-root editable catalog update request."""

    namespace: str
    name: str
    record: LibraryEntryRecord
    prepared_compilation: SemanticGroupCompilation
    function_id: FunctionId
    source_callable_session: SourceCallableSession | None
    group: NodeTree
    group_name: str
    write_package_metadata: Callable[[NodeTree, LibraryEntryRecord], None]
    instance_key: str = ""

    def __post_init__(self) -> None:
        """Require one prepared source authority."""
        if not isinstance(self.prepared_compilation, SemanticGroupCompilation):
            raise TypeError("prepared_compilation must be SemanticGroupCompilation")


class FunctionMaterializer:
    """Materialize canonical reusable-function definitions as Blender node groups."""

    def __init__(self, *, group_backend: BlenderGroupBackend) -> None:
        """Store the explicit physical GeometryNodeTree backend."""
        self._group_backend = group_backend


    def _module_identity(
        self,
        prepared_callable: PreparedSourceCallable,
        materialization: IRFunctionMaterialization,
        selected_group: NodeTree | None,
        selected_instance_key: str | None,
    ) -> tuple[FunctionId, str, str, SemanticGroupCompilation]:
        """Validate module identity and retain the selected or derived physical instance owner."""
        function_id = materialization.callee
        if function_id.kind != "MODULE_DEF" or prepared_callable.contract.function_id != function_id:
            raise CompileError("Module definition materialization identity mismatch")
        if selected_group is not None:
            if selected_instance_key is None:
                raise CompileError("Selected module Reload requires its preserved instance key")
            instance_key = selected_instance_key
            owner_scope = module_definition_owner_scope(function_id, instance_key=instance_key)
        else:
            instance_key = instance_key_for_materialization(materialization)
            owner_scope = function_materialization_owner_scope(materialization)
        prepared = prepared_callable.group
        if prepared.identity.owner_scope != owner_scope:
            raise CompileError("Prepared module definition has a different physical owner")
        return function_id, instance_key, owner_scope, prepared

    def _find_module_group(
        self,
        function_id: FunctionId,
        instance_key: str,
        selected_group: NodeTree | None,
        context: FunctionMaterializationContext,
        find_unique_authoritative_group: Callable[..., NodeTree | None],
    ) -> NodeTree | None:
        """Resolve the exact authoritative module instance through the active publication transaction."""
        existing = find_unique_authoritative_group(
            lambda candidate: (
                candidate.get(FUNCTION_DEFINITION_OWNER_PROP) == function_id.stable_key()
                and str(candidate.get(FUNCTION_INSTANCE_KEY_PROP) or "") == instance_key
            ),
            description=f"module {cast(ModuleId, function_id.module).stable_key()}::{function_id.name} "
                        f"specialization {function_id.signature} instance {instance_key or 'SHARED'}",
            selected=selected_group,
            transaction=context.function_group_transaction,
        )
        if selected_group is not None and existing is None:
            raise CompileError("Selected module definition is not an authoritative source owner")
        return existing

    def _finalize_module_group(
        self,
        group: NodeTree,
        function_id: FunctionId,
        instance_key: str,
        prepared: SemanticGroupCompilation,
        selected_group: NodeTree | None,
    ) -> None:
        """Stamp module metadata and revalidate the selected Reload identity before commit."""
        stamp_function_metadata(
            group, instance_key=instance_key,
            definition_owner=function_id.stable_key(),
            fingerprint=stored_fingerprint(group),
        )
        group["nodeforge_module_definition"] = function_id.stable_key()
        group["nodeforge_module_name"] = function_id.name
        group["nodeforge_module_origin"] = cast(ModuleId, function_id.module).stable_key()
        group["nodeforge_library_source"] = prepared.source
        if selected_group is not None:
            if (group.get(FUNCTION_DEFINITION_OWNER_PROP) != function_id.stable_key()
                    or group.get("nodeforge_module_definition") != function_id.stable_key()
                    or str(group.get(FUNCTION_INSTANCE_KEY_PROP) or "") != instance_key
                    or prepared.identity.owner_scope != module_definition_owner_scope(
                        function_id, instance_key=instance_key)):
                raise CompileError("Selected module Reload changed its canonical owner identity")

    def _module_build_request(
        self,
        prepared: SemanticGroupCompilation,
        function_id: FunctionId,
        existing: NodeTree | None,
        cache: FunctionGroupCache,
        context: FunctionMaterializationContext,
        own_inputs: Mapping[str, object],
        instance_key: str,
    ) -> BlenderGroupBuildRequest:
        """Capture module build inputs and borrowed services without changing backend request fields."""
        return BlenderGroupBuildRequest(
            prepared_compilation=prepared,
            name=function_id.name if "." in function_id.name else f"NodeForge.fn.{function_id.name}", existing_group=existing,
            function_group_cache=cache,
            function_group_transaction=context.function_group_transaction,
            function_compilation_trace=context.function_compilation_trace,
            function_compilation_inputs=own_inputs,
            function_instance_key=instance_key,
            source_callable_session=context.source_callable_session,
            preserve_if_equivalent=existing is not None,
        )

    def materialize_module(
        self,
        prepared_callable: PreparedSourceCallable,
        materialization: IRFunctionMaterialization,
        context: FunctionMaterializationContext,
        *,
        selected_group: NodeTree | None = None,
        selected_instance_key: str | None = None,
    ) -> MaterializedFunctionGroup:
        """Materialize a source-module definition through the native working backend.

        A definition has one canonical source identity and one inferred type
        specialization. Its physical owner additionally includes the optional
        unique occurrence key; no module-specific backing generation is made.
        """
        from .group_authority import find_unique_authoritative_group
        function_id, instance_key, owner_scope, prepared = self._module_identity(
            prepared_callable, materialization, selected_group, selected_instance_key,
        )
        cache_key = ("module-def", function_id, instance_key or "SHARED")
        cache = context.function_group_cache
        group = cache.get(cache_key)
        if group is not None and selected_group is None:
            self._record_dependency(context.function_compilation_trace, materialization, group)
            return MaterializedFunctionGroup(group, instance_key, owner_scope)
        existing = self._find_module_group(
            function_id, instance_key, selected_group, context, find_unique_authoritative_group,
        )
        own_inputs = {
            "kind": "module-def", "definition": function_id.stable_key(),
            "source": normalized_source(prepared.source),
        }
        def finalize(group: NodeTree) -> None:
            """Finalize metadata inside the backend's before-commit callback."""
            self._finalize_module_group(group, function_id, instance_key, prepared, selected_group)

        request = self._module_build_request(
            prepared, function_id, existing, cache, context, own_inputs, instance_key,
        )
        group = self._group_backend.create_or_update(request, finalize_before_commit=finalize)
        cache[cache_key] = group
        if selected_group is None:
            self._record_dependency(context.function_compilation_trace, materialization, group)
        return MaterializedFunctionGroup(group, instance_key, owner_scope)

    def materialize_local(
        self,
        spec: LocalFunctionMaterializationSpec,
        context: FunctionMaterializationContext,
    ) -> MaterializedFunctionGroup:
        """Create or reuse one script-local helper under the existing local contract."""
        if context is None:
            raise InternalCompilerError("Internal error: local reusable materialization requires compilation context")

        materialization = spec.materialization
        instance_key = instance_key_for_materialization(materialization)
        callee = materialization.callee
        owner_scope = function_materialization_owner_scope(materialization)
        if spec.prepared_compilation.identity.owner_scope != owner_scope:
            raise InternalCompilerError("Internal error: prepared local callable owner does not match materialization")
        cache_key = ("local-def", callee, instance_key or "SHARED")
        function_cache = context.function_group_cache
        function_group = function_cache.get(cache_key)
        if function_group is not None and spec.is_live_group(function_group):
            self._record_dependency(
                context.function_compilation_trace, materialization, function_group
            )
            return MaterializedFunctionGroup(function_group, instance_key, owner_scope)

        existing = spec.find_existing(
            namespace=spec.logical_namespace,
            function_name=callee.name,
            signature=callee.signature,
            definition_owner=spec.definition_owner,
            instance_key=instance_key,
            transaction=context.function_group_transaction,
        )
        request = BlenderGroupBuildRequest(
            prepared_compilation=spec.prepared_compilation,
            name=spec.group_name,
            existing_group=existing,
            helper_namespace=spec.helper_namespace,
            function_group_cache=function_cache,
            function_group_transaction=context.function_group_transaction,
            function_compilation_trace=context.function_compilation_trace,
            function_compilation_inputs=dict(spec.own_inputs),
            function_instance_key=instance_key,
            source_callable_session=context.source_callable_session,
            preserve_if_equivalent=existing is not None,
        )
        function_group = self._group_backend.create_or_update(
            request,
            finalize_before_commit=lambda group: spec.finalize_group(
                group, stored_fingerprint(group), instance_key
            ),
        )
        function_cache[cache_key] = function_group
        self._record_dependency(
            context.function_compilation_trace, materialization, function_group
        )
        return MaterializedFunctionGroup(function_group, instance_key, owner_scope)

    def _library_identity(
        self,
        spec: LibraryFunctionMaterializationSpec,
        context: FunctionMaterializationContext | None,
        materialization: IRFunctionMaterialization | None,
    ) -> tuple[str, bool, FunctionId, str, tuple[str, FunctionId, str]]:
        """Validate reusable-call context and choose the exact library owner and cache identity."""
        if materialization is not None:
            if context is None:
                raise InternalCompilerError("Internal error: reusable library materialization requires compilation context")
            if materialization.callee != spec.function_id:
                raise InternalCompilerError("Internal error: reusable-call materialization identity mismatch")
            instance_key = instance_key_for_materialization(materialization)
            use_reusable_cache = True
        else:
            instance_key = ""
            use_reusable_cache = False

        function_id = spec.function_id
        if materialization is not None:
            owner_scope = function_materialization_owner_scope(materialization)
        else:
            owner_scope = direct_library_owner_scope_for_id(function_id)
        if spec.prepared_compilation.identity.owner_scope != owner_scope:
            raise InternalCompilerError("Internal error: prepared library callable owner does not match materialization")
        cache_key = ("library", function_id, instance_key or "SHARED")
        return instance_key, use_reusable_cache, function_id, owner_scope, cache_key

    def _finalize_library_group(
        self,
        group: NodeTree,
        spec: LibraryFunctionMaterializationSpec,
        instance_key: str,
    ) -> None:
        """Write package metadata before canonical function metadata and source finalization."""
        spec.write_package_metadata(group, spec.record)
        stamp_function_metadata(
            group,
            instance_key=instance_key,
            definition_owner=spec.function_id.stable_key(),
            fingerprint=stored_fingerprint(group),
        )
        group["nodeforge_library_source"] = spec.prepared_compilation.source

    def _library_build_request(
        self,
        spec: LibraryFunctionMaterializationSpec,
        context: FunctionMaterializationContext | None,
        transaction: BlenderGroupBuildTransaction | None,
        trace: FunctionCompilationTrace | None,
        cache: FunctionGroupCache | None,
        own_inputs: Mapping[str, object],
        instance_key: str,
        existing: NodeTree | None,
    ) -> BlenderGroupBuildRequest:
        """Capture library provenance and borrowed publication services in the prepared build request."""
        return BlenderGroupBuildRequest(
            prepared_compilation=spec.prepared_compilation,
            name=spec.group_name,
            existing_group=existing,
            function_group_cache=cache,
            function_group_transaction=transaction,
            function_compilation_trace=trace,
            function_compilation_inputs=own_inputs,
            function_instance_key=instance_key,
            source_callable_session=(
                context.source_callable_session if context is not None else spec.source_callable_session
            ),
            preserve_if_equivalent=existing is not None,
        )

    def _build_library_group(
        self,
        spec: LibraryFunctionMaterializationSpec,
        context: FunctionMaterializationContext | None,
        namespace: str,
        materialization: IRFunctionMaterialization | None,
        instance_key: str,
        use_reusable_cache: bool,
        function_id: FunctionId,
        owner_scope: str,
        cache_key: tuple[str, FunctionId, str],
    ) -> MaterializedFunctionGroup:
        """Find the exact record, finalize the working group and publish cache/trace only after success."""
        transaction = context.function_group_transaction if context is not None else None
        trace = context.function_compilation_trace if context is not None else None
        cache = cast(FunctionMaterializationContext, context).function_group_cache if use_reusable_cache else None
        own_inputs = {
            "kind": "library",
            "namespace": namespace,
            "package_id": function_id.package_id,
            "package_version": getattr(spec.record, "package_version", "") or "",
            "name": spec.name,
            "source": normalized_source(spec.prepared_compilation.source),
        }
        if namespace == "local":
            own_inputs["source_origin"] = function_id.source_origin
        existing = spec.find_existing(spec.record, instance_key=instance_key, transaction=transaction)
        def finalize_before_commit(group: NodeTree) -> None:
            """Keep required package finalization inside the backend commit boundary."""
            self._finalize_library_group(group, spec, instance_key)

        request = self._library_build_request(
            spec, context, transaction, trace, cache, own_inputs, instance_key, existing,
        )
        group = self._group_backend.create_or_update(
            request,
            finalize_before_commit=finalize_before_commit,
        )
        if use_reusable_cache:
            cast(FunctionMaterializationContext, context).function_group_cache[cache_key] = group
        if materialization is not None:
            self._record_dependency(trace, materialization, group)
        return MaterializedFunctionGroup(group, instance_key, owner_scope)

    def materialize_library(
        self,
        spec: LibraryFunctionMaterializationSpec,
        context: FunctionMaterializationContext | None = None,
    ) -> MaterializedFunctionGroup:
        """Create or reuse one editable catalog group while preserving path semantics."""
        namespace = spec.namespace
        materialization = spec.materialization

        if (
            namespace == "local"
            and materialization is not None
            and materialization.mode is not IRFunctionMaterializationMode.UNIQUE
        ):
            raise InternalCompilerError("Internal error: Local reusable materialization must be unique")
        if namespace == "local" and materialization is None:
            group = self._materialize_local_catalog(spec, context)
            return MaterializedFunctionGroup(group, "", None)
        instance_key, use_reusable_cache, function_id, owner_scope, cache_key = self._library_identity(
            spec, context, materialization,
        )
        if use_reusable_cache:
            cache_context = cast(FunctionMaterializationContext, context)
            if cache_key in cache_context.function_group_cache:
                group = cache_context.function_group_cache[cache_key]
                self._record_dependency(
                    cache_context.function_compilation_trace, cast(IRFunctionMaterialization, materialization), group
                )
                return MaterializedFunctionGroup(group, instance_key, owner_scope)
        return self._build_library_group(
            spec, context, namespace, materialization, instance_key, use_reusable_cache,
            function_id, owner_scope, cache_key,
        )

    def _materialize_local_catalog(
        self,
        spec: LibraryFunctionMaterializationSpec,
        context: FunctionMaterializationContext | None,
    ) -> NodeTree:
        """Materialize one build-local Local catalog child with real freshness metadata."""
        local_owner = direct_library_owner_scope_for_id(spec.function_id)
        if spec.prepared_compilation.identity.owner_scope != local_owner:
            raise InternalCompilerError("Internal error: prepared Local catalog owner does not match physical policy")
        transaction = context.function_group_transaction if context is not None else None
        trace = context.function_compilation_trace if context is not None else None
        cache = context.function_group_cache if context is not None else None
        cache_key = ("local-catalog", spec.function_id)
        if cache is not None:
            cached = cache.get(cache_key)
            if cached is not None:
                fingerprint = stored_fingerprint(cached)
                if not fingerprint:
                    raise InternalCompilerError("Internal error: cached Local catalog group has no compilation fingerprint")
                self._record_dependency_identity(trace, local_owner, fingerprint)
                return cached

        own_inputs = {
            "kind": "library",
            "namespace": "local",
            "source_origin": spec.function_id.source_origin,
            "package_id": spec.function_id.package_id,
            "package_version": getattr(spec.record, "package_version", "") or "",
            "name": spec.name,
            "source": normalized_source(spec.prepared_compilation.source),
        }
        def finalize_before_commit(group: NodeTree) -> None:
            spec.write_package_metadata(group, spec.record)
            stamp_function_metadata(
                group,
                instance_key="",
                definition_owner=spec.function_id.stable_key(),
                fingerprint=stored_fingerprint(group),
            )
            group["nodeforge_library_source"] = spec.prepared_compilation.source

        request = BlenderGroupBuildRequest(
            prepared_compilation=spec.prepared_compilation,
            name=spec.group_name,
            function_group_transaction=transaction,
            function_compilation_trace=trace,
            function_compilation_inputs=own_inputs,
            source_callable_session=(
                context.source_callable_session if context is not None else spec.source_callable_session
            ),
        )
        group = self._group_backend.create_or_update(
            request,
            finalize_before_commit=finalize_before_commit,
        )
        fingerprint = stored_fingerprint(group)
        if not fingerprint:
            raise InternalCompilerError("Internal error: Local catalog materialization produced no compilation fingerprint")
        if cache is not None:
            cache[cache_key] = group
        self._record_dependency_identity(trace, local_owner, fingerprint)
        return group

    def update_library_group(self, spec: LibraryFunctionUpdateSpec) -> NodeTree:
        """Update one provenance-validated catalog root from prepared semantics."""
        stable_function_id = spec.function_id.stable_key()
        # The selected physical instance is authoritative; never regenerate or
        # silently reinterpret a unique occurrence as the shared instance.
        instance_key = str(spec.instance_key or "")
        if str(spec.group.get(FUNCTION_INSTANCE_KEY_PROP) or "") != instance_key:
            raise CompileError("Selected library group instance identity changed before Reload")
        expected_owner_scope = direct_library_owner_scope_for_id(spec.function_id, instance_key=instance_key)
        expected_definition_owner = (
            direct_library_owner_scope_for_id(spec.function_id) if spec.namespace == "local" else stable_function_id
        )
        identity = spec.prepared_compilation.identity
        if identity.owner_scope != expected_owner_scope:
            raise InternalCompilerError("Internal error: prepared library update owner does not match selected root")
        if identity.definition_owner != expected_definition_owner:
            raise InternalCompilerError("Internal error: prepared library update definition owner does not match selected root")
        if identity.declaration_owner != stable_function_id:
            raise InternalCompilerError("Internal error: prepared library update declaration owner does not match selected root")
        request = BlenderGroupBuildRequest(
            prepared_compilation=spec.prepared_compilation,
            name=spec.group_name,
            existing_group=spec.group,
            function_compilation_inputs={
                "kind": "library" if instance_key else "library-root",
                "namespace": spec.namespace,
                **({"source_origin": spec.function_id.source_origin} if spec.namespace == "local" else {}),
                "package_id": spec.function_id.package_id,
                "package_version": getattr(spec.record, "package_version", "") or "",
                "name": spec.name,
                "source": normalized_source(spec.prepared_compilation.source),
            },
            source_callable_session=spec.source_callable_session,
            function_instance_key=instance_key,
            preserve_if_equivalent=True,
        )

        def finalize_before_commit(group: NodeTree) -> None:
            spec.write_package_metadata(group, spec.record)
            stamp_function_metadata(
                group, instance_key=instance_key,
                definition_owner=stable_function_id,
                fingerprint=stored_fingerprint(group),
            )
            group["nodeforge_library_source"] = spec.prepared_compilation.source
            if (str(group.get(FUNCTION_INSTANCE_KEY_PROP) or "") != instance_key
                    or group.get("nodeforge_function_definition_owner") != stable_function_id
                    or spec.prepared_compilation.identity.owner_scope != expected_owner_scope):
                raise CompileError("Selected library Reload changed canonical owner identity before commit")

        return self._group_backend.create_or_update(
            request,
            finalize_before_commit=finalize_before_commit,
        )

    @staticmethod
    def _record_dependency_identity(
        trace: FunctionCompilationTrace | None, owner_scope: str, fingerprint: str | None
    ) -> None:
        """Record one realized dependency using canonical owner/fingerprint facts."""
        frame = getattr(trace, "current", None)
        if frame is not None:
            frame.record_dependency_identity(owner_scope, fingerprint)

    @staticmethod
    def _record_dependency(
        trace: FunctionCompilationTrace | None, materialization: IRFunctionMaterialization, group: NodeTree
    ) -> None:
        """Record one successful reusable access with its realized fingerprint."""
        frame = getattr(trace, "current", None)
        if frame is not None:
            frame.record_dependency(materialization, stored_fingerprint(group))


__all__ = [
    "FunctionMaterializationContext",
    "FunctionMaterializer",
    "LibraryFunctionMaterializationSpec",
    "LibraryFunctionUpdateSpec",
    "LocalFunctionMaterializationSpec",
    "MaterializedFunctionGroup",
]
