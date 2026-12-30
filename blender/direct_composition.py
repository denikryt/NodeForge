"""Lower prepared physical root IR using an externally managed build attempt."""

from __future__ import annotations

from typing import TYPE_CHECKING, Mapping, Iterable, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree, Node, GeometryNodeGroup, GeometryNodeTree
    from ..semantic.group import SemanticGroupCompilation
    from ..semantic.source_callable_session import SourceCallableSession
    from ..semantic.source_snapshots import SourceModuleSnapshot
    from ..core.compiler_identities import BindingId
    from ..core.class_types import RuntimeType
    from ..extensions.registry import ExtensionRegistry
    from .group_backend import BlenderGroupBuildTransaction
    from .generated_resources import GeneratedResourceTransaction
    from .ir_lowering import RootInputEndpoint, BodyLoweringResult
    from .values import BackendOperand
    from .group_build_request import GroupPublicationBackend

from dataclasses import dataclass

from ..core.errors import CompileError
from ..semantic.ir import IRFunctionMaterialization, IRFunctionMaterializationMode
from ..semantic.source_callables import PreparedSourceCallable, serialize_local_signature
from ..semantic.function_instances import (
    FunctionCompilationTrace, function_materialization_owner_scope,
)
from .function_materializer import FunctionMaterializationContext, FunctionMaterializer
from .ir_lowering import BlenderIRLoweringContext, lower_body

from ..core.compiler_identities import GroupCompilationIdentity, module_definition_function_id
from ..semantic.function_signatures import compile_function_signature
from ..semantic.source_modules import uninvoked_entries


def validate_prepared_direct(prepared: SemanticGroupCompilation) -> None:
    """Reject unsupported direct-root contracts before any node/group mutation."""
    if prepared.geometry_mode or prepared.interface.inputs or prepared.interface.outputs:
        raise CompileError('Direct composition may not declare a base tree interface')
    if any(owner and owner[0] in {'local-runtime', 'examples-runtime'}
           for owner, _fingerprint in prepared.extension_dependencies):
        raise CompileError('Mesh Compute requires a supported root modifier contract; '
                           'direct base-tree installation is unavailable; use Install Mesh Compute')


def lower_prepared_root_body(
    prepared: SemanticGroupCompilation,
    target: NodeTree,
    backend: GroupPublicationBackend,
    session: SourceCallableSession,
    *,
    transaction: BlenderGroupBuildTransaction,
    root_input_endpoint: RootInputEndpoint | None,
    generated_resource_transaction: GeneratedResourceTransaction | None = None,
    prebound_inputs: Mapping[BindingId, BackendOperand] | None = None,
) -> tuple[BodyLoweringResult, BlenderIRLoweringContext]:
    """Lower only prepared root IR; the calling updater owns the attempt.

    The transaction and canonical input endpoint belong to the same outer root
    attempt, including all nested inline expansions targeting this tree.
    """
    if not prepared.body.statements and not prepared.body.root_input_authored:
        raise CompileError(
            'Root lowering requires a physical top-level body; '
            'definition-only sources use GROUPS_ONLY publication'
        )
    context = BlenderIRLoweringContext(
        group=target,
        runtime_bindings={},
        source_callable_session=session,
        function_materializer=FunctionMaterializer(group_backend=backend),
        function_materialization_context=FunctionMaterializationContext(
            function_group_cache={},
            function_group_transaction=transaction,
            function_compilation_trace=FunctionCompilationTrace(),
            source_callable_session=session,
        ),
        helper_namespace=target.name,
        extension_registry=cast("ExtensionRegistry", session.resolved_environment.extension_registry),
        root_input_endpoint=root_input_endpoint,
        generated_resource_transaction=generated_resource_transaction,
    )
    return lower_body(context, prepared.body, prebound_inputs or {}, base_depth=1), context


@dataclass(frozen=True)
class PreparedDefinitionEntry:
    """One semantically resolved independent definition in source order."""

    callable: PreparedSourceCallable
    materialization: IRFunctionMaterialization


def prepare_definition_entries(
    prepared: SemanticGroupCompilation, session: SourceCallableSession, snapshot: SourceModuleSnapshot
) -> tuple[PreparedDefinitionEntry, ...]:
    """Prepare independent module definitions without allocating Blender data."""


    graph = prepared.source_call_graph
    if graph is None:
        raise CompileError('Direct compilation lacks a resolved call graph')
    entries = uninvoked_entries(graph, prepared.body)
    if not entries:
        return ()
    env, compile_time_values = session.callable_environment_for_module(snapshot)
    records = []
    for reference in entries:
        fn = snapshot.definitions[reference.name]
        signature = compile_function_signature(
            fn, owner_scope=reference.stable_key(),
            declaration_owner=reference.stable_key(),
            compile_time_values=compile_time_values,
            type_resolver=session.type_resolver(env),
        )
        types = {cast(str, item.target_name): item.typ for item in signature.declarations}
        function_id = module_definition_function_id(
            reference, serialize_local_signature(tuple(cast(str, item.target_name) for item in signature.declarations), types)
        )
        materialization = IRFunctionMaterialization(function_id, IRFunctionMaterializationMode.SHARED)
        owner_scope = function_materialization_owner_scope(materialization)
        identity = GroupCompilationIdentity(None, owner_scope, reference.stable_key(), function_id.stable_key())
        prepared_callable = session.prepare_definition(
            function_id=function_id, identity=identity, fn=fn,
            callable_environment=env,
            compile_time_values=compile_time_values, source_module=snapshot,
            helper_namespace=fn.name,
        )
        records.append(PreparedDefinitionEntry(prepared_callable, materialization))
    return tuple(records)


def materialize_definition_entries(
    entries: Iterable[PreparedDefinitionEntry],
    materializer: FunctionMaterializer,
    materialization_context: FunctionMaterializationContext,
) -> tuple[NodeTree, ...]:
    """Materialize prepared entries in order under the caller-owned transaction."""
    return tuple(materializer.materialize_module(
        entry.callable, entry.materialization, materialization_context,
    ).group for entry in entries)


def create_definition_entries(target: NodeTree, groups: Iterable[NodeTree], created_nodes: list[Node]) -> None:
    """Create missing independent entries; root reconciliation owns placement."""
    from .library_groups import apply_function_node_display_name

    existing = {
        cast('NodeTree', cast('GeometryNodeGroup', node).node_tree).as_pointer() for node in target.nodes
        if node.bl_idname == 'GeometryNodeGroup' and cast('GeometryNodeGroup', node).node_tree is not None
    }
    missing = [group for group in groups if group.as_pointer() not in existing]
    if not missing:
        return

    for group in missing:
        node = cast('GeometryNodeGroup', target.nodes.new('GeometryNodeGroup'))
        created_nodes.append(node)
        node.node_tree = cast("GeometryNodeTree", group)
        apply_function_node_display_name(node, group)
        node.select = False
