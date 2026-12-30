"""Build an executable root directly in its final native working tree."""
from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree, NodeGroupInput
    from ..semantic.group import SemanticGroupCompilation
    from ..semantic.source_callable_session import SourceCallableSession
    from .group_backend import BlenderGroupBuildTransaction
    from .group_build_request import GroupPublicationBackend
    from .generated_resources import GeneratedResourceTransaction
    from .root_outputs import RootOutputPlan
    from .root_inputs import RootInputPlan
    from .values import BackendOperand
    from .ir_lowering import BlenderIRLoweringContext

from ..core.errors import CompileError
from ..semantic.function_instances import COMPOSITION_ROOT_ID_PROP
from .ir_lowering import RootInputEndpoint
from .interface import _interface_signature

from .direct_composition import lower_prepared_root_body
from .root_outputs import reconcile_root_outputs
from .root_inputs import reconcile_root_inputs, bind_root_inputs, verify_root_input_schema


def build_working_root(
    prepared: SemanticGroupCompilation,
    original: NodeTree,
    backend: GroupPublicationBackend,
    session: SourceCallableSession,
    *,
    transaction: BlenderGroupBuildTransaction,
    root_owner_uuid: str,
    resource_transaction: GeneratedResourceTransaction,
    mode: str = "ROOT_REPLACEMENT",
) -> tuple[
    NodeTree,
    BlenderIRLoweringContext,
    RootOutputPlan | None,
    tuple[tuple[str, BackendOperand], ...],
    RootInputPlan | None,
]:
    """Build the executable body directly in the root's final native copy."""


    working = transaction.allocate_working(
        original=original, resource_transaction=resource_transaction,
    )
    if mode == "ROOT_REPLACEMENT":
        for node in tuple(working.nodes):
            if node.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}:
                working.nodes.remove(node)
    preserved_ordinary = {node.as_pointer() for node in working.nodes
                          if node.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}}
    input_plan = reconcile_root_inputs(working, prepared.body)
    output_plan = reconcile_root_outputs(working, prepared.body)
    signature = _interface_signature(working)
    structural = {node.as_pointer() for node in working.nodes
                  if node.bl_idname in {"NodeGroupInput", "NodeGroupOutput"}}
    endpoint = RootInputEndpoint(node=next(
        (cast("NodeGroupInput", node) for node in working.nodes if node.bl_idname == "NodeGroupInput"), None,
    ))
    prebound = bind_root_inputs(working, input_plan, endpoint)
    result, context = lower_prepared_root_body(
        prepared, working, backend, session, transaction=transaction,
        root_input_endpoint=endpoint,
        generated_resource_transaction=resource_transaction, prebound_inputs=prebound,
    )
    expected_structural = structural
    if endpoint.created_by_attempt:
        expected_structural = structural | {cast("NodeGroupInput", endpoint.node).as_pointer()}
    actual_structural = {node.as_pointer() for node in working.nodes
                         if node.bl_idname in {"NodeGroupInput", "NodeGroupOutput"}}
    if actual_structural != expected_structural:
        raise CompileError("Working root body modified structural Group Input/Output nodes")
    if mode == "GROUPS_ONLY" and preserved_ordinary != {
            node.as_pointer() for node in working.nodes
            if node.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}}:
        raise CompileError("Structural-only root body modified ordinary nodes")
    if _interface_signature(working) != signature:
        raise CompileError("Working root body modified the native interface")
    if mode == "ROOT_REPLACEMENT" or resource_transaction.resources:
        working[COMPOSITION_ROOT_ID_PROP] = root_owner_uuid
    if input_plan is not None:
        verify_root_input_schema(working, input_plan, output_authored=output_plan is not None)
    return working, context, output_plan, result.explicit_outputs, input_plan
