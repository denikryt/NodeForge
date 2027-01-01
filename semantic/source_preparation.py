"""Prepare source definitions and Mesh Compute entries without native Blender state."""

from __future__ import annotations

import ast
from typing import TYPE_CHECKING, Callable, cast

if TYPE_CHECKING:
    from .group import SemanticGroupCompilation

from ..core.class_types import ClassType
from ..core.compiler_identities import FunctionId, GroupCompilationIdentity, ModuleId, SourceDefinitionRef, module_definition_function_id
from ..core.errors import CompileError
from ..core.nf_types import NFType
from .function_instances import function_materialization_owner_scope, module_definition_owner_scope
from .function_signatures import compile_function_signature
from .ir import IRFunctionMaterialization, IRFunctionMaterializationMode
from .runtime_capabilities import RuntimeRole
from .source_callable_session import SourceCallableSession
from .source_callables import PreparedSourceCallable, serialize_local_signature, deserialize_module_parameter_signature
from .source_modules import parse_source_module, resolve_source_module, resolve_source_call_graph
from .source_snapshots import SourceModuleSnapshot


def requires_mesh_compute(prepared: SemanticGroupCompilation) -> bool:
    """Classify used runtime dependencies after semantic resolution, not import text."""
    return any(owner and owner[0] in {"local-runtime", "examples-runtime"}
               for owner, _ in prepared.extension_dependencies)


def resolve_mesh_compute_entry(source: str, module_id: ModuleId) -> tuple[SourceModuleSnapshot, SourceDefinitionRef]:
    """Reject executable roots and select the single entry before creating a source session."""
    snapshot = parse_source_module(source, module_id)
    resolved = resolve_source_module(snapshot)
    if resolved.has_executable_statements:
        raise CompileError(
            "Mesh Compute modifier requires a typed function entry; "
            "executable top-level statements are unsupported"
        )
    graph = resolve_source_call_graph(resolved)
    if len(graph.entries) != 1:
        raise CompileError(
            f"Mesh Compute modifier requires exactly one entry function; found {len(graph.entries)}"
        )
    definition = graph.entries[0]
    return snapshot, definition


def prepare_mesh_compute_definition(
    snapshot: SourceModuleSnapshot, definition: SourceDefinitionRef, session: SourceCallableSession,
    identity: GroupCompilationIdentity, *, name: str,
) -> SemanticGroupCompilation:
    """Prepare a ROOT-role entry and validate its Mesh Compute socket contract."""
    fn = snapshot.definition(definition)
    environment, compile_time_values = session.callable_environment_for_module(snapshot)
    signature = compile_function_signature(
        fn, owner_scope=identity.owner_scope,
        declaration_owner=identity.declaration_owner,
        compile_time_values=compile_time_values, type_resolver=session.type_resolver(environment),
    )
    types = {cast(str, item.target_name): item.typ for item in signature.declarations}
    function_id = module_definition_function_id(
        definition, serialize_local_signature(tuple(cast(str, item.target_name) for item in signature.declarations), types),
    )
    prepared = session.prepare_definition(
        function_id=function_id, identity=identity, fn=fn,
        callable_environment=environment, compile_time_values=compile_time_values,
        source_module=snapshot, helper_namespace=name,
        runtime_role=RuntimeRole.ROOT,
    ).group
    inputs, outputs = prepared.interface.inputs, prepared.interface.outputs
    if any(isinstance(item.typ, ClassType) for item in (*inputs, *outputs)):
        raise CompileError("Mesh Compute modifier entry cannot expose class sockets")
    if requires_mesh_compute(prepared) and (
            not inputs or inputs[0].typ is not NFType.GEOMETRY
            or inputs[0].has_default
            or any(item.typ is NFType.GEOMETRY for item in inputs[1:])
            or len(outputs) != 1 or outputs[0].typ is not NFType.GEOMETRY):
        raise CompileError(
            "Mesh Compute modifier entry must accept a required first Geometry parameter "
            "and return exactly one Geometry value"
        )
    return prepared


def prepare_standalone_definition(
    snapshot: SourceModuleSnapshot, definition: SourceDefinitionRef, fn: ast.FunctionDef,
    session: SourceCallableSession,
) -> tuple[PreparedSourceCallable, IRFunctionMaterialization]:
    """Prepare a selected standalone definition with its shared materialization identity."""
    environment, compile_time = session.callable_environment_for_module(snapshot)
    signature = compile_function_signature(
        fn, owner_scope=definition.stable_key(),
        declaration_owner=definition.stable_key(),
        compile_time_values=compile_time, type_resolver=session.type_resolver(environment),
    )
    types = {cast(str, item.target_name): item.typ for item in signature.declarations}
    function_id = module_definition_function_id(
        definition, serialize_local_signature(tuple(cast(str, item.target_name) for item in signature.declarations), types),
    )
    materialization = IRFunctionMaterialization(function_id, IRFunctionMaterializationMode.SHARED)
    owner_scope = function_materialization_owner_scope(materialization)
    identity = GroupCompilationIdentity(None, owner_scope, definition.stable_key(), function_id.stable_key())
    prepared = session.prepare_definition(
        function_id=function_id, identity=identity, fn=fn,
        callable_environment=environment, compile_time_values=compile_time,
        source_module=snapshot, helper_namespace=fn.name,
    )
    return prepared, materialization


def prepare_selected_module_definition(
    session: SourceCallableSession, function_id: FunctionId, instance_key: str, *,
    explicit_source: str | None, module_context: str | None,
    reader: Callable[[ModuleId], str | None],
) -> tuple[PreparedSourceCallable, str]:
    """Prepare the exact revision after verifying its saved specialization signature."""
    snapshot = session.snapshot_for_selected_definition(
        function_id, explicit_source=explicit_source, module_context=module_context,
        reader=reader,
    )
    fn = snapshot.definition(snapshot.definition_ref(function_id.name))
    signature_items = deserialize_module_parameter_signature(function_id.signature)
    types = dict(signature_items)
    environment, compile_time = session.callable_environment_for_module(snapshot)
    owner_scope = module_definition_owner_scope(function_id, instance_key=instance_key)
    identity = GroupCompilationIdentity(
        None, owner_scope, snapshot.definition_ref(function_id.name).stable_key(),
        function_id.stable_key(),
    )
    verified = compile_function_signature(
        fn, owner_scope=owner_scope, declaration_owner=function_id.stable_key(),
        compile_time_values=compile_time, type_resolver=session.type_resolver(environment),
        self_type=session.method_self_type(snapshot, function_id.name),
    )
    if tuple(item.target_name for item in verified.declarations) != tuple(name for name, _ in signature_items):
        raise CompileError('Selected module function signature is incompatible with saved specialization')
    if any(item.typ != types[cast(str, item.target_name)] for item in verified.declarations):
        raise CompileError('Selected module function types are incompatible with saved specialization')
    prepared = session.prepare_definition(
        function_id=function_id, identity=identity, fn=fn,
        callable_environment=environment,
        compile_time_values=compile_time, source_module=snapshot,
        helper_namespace=fn.name,
    )
    return prepared, owner_scope
