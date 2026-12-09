"""Build an executable root directly in its final native working tree."""
from __future__ import annotations

from ..errors import CompileError
from ..function_instances import COMPOSITION_ROOT_ID_PROP
from .ir_lowering import RootInputEndpoint
from .root_update import _interface_signature


def build_working_root(prepared, original, backend, session, *, transaction,
                       root_owner_uuid, resource_transaction, mode="ROOT_REPLACEMENT"):
    """Build the executable body directly in the root's final native copy."""
    from .direct_composition import lower_prepared_root_body

    from .root_outputs import reconcile_root_outputs

    working = transaction.allocate_working(
        original=original, resource_transaction=resource_transaction,
    )
    if mode == "ROOT_REPLACEMENT":
        for node in tuple(working.nodes):
            if node.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}:
                working.nodes.remove(node)
    preserved_ordinary = {node.as_pointer() for node in working.nodes
                          if node.bl_idname not in {"NodeGroupInput", "NodeGroupOutput"}}
    output_plan = reconcile_root_outputs(working, prepared.body)
    signature = _interface_signature(working)
    structural = {node.as_pointer() for node in working.nodes
                  if node.bl_idname in {"NodeGroupInput", "NodeGroupOutput"}}
    endpoint = RootInputEndpoint(node=next(
        (node for node in working.nodes if node.bl_idname == "NodeGroupInput"), None,
    ))
    result, context = lower_prepared_root_body(
        prepared, working, backend, session, transaction=transaction,
        root_input_endpoint=endpoint,
        generated_resource_transaction=resource_transaction,
    )
    expected_structural = structural
    if endpoint.created_by_attempt:
        expected_structural = structural | {endpoint.node.as_pointer()}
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
    return working, context, output_plan, result.explicit_outputs
