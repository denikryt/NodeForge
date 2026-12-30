"""Physical Blender group assembly for prepared semantic compilations."""

from __future__ import annotations

from typing import TYPE_CHECKING, Iterable, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree, NodeGroupInput, NodeGroupOutput, NodeTreeInterfaceSocket, NodeSocket
    from .group_build_request import GroupPublicationBackend
    from .generated_resources import GeneratedResourceTransaction
    from ..extensions.registry import ExtensionRegistry
    from ..semantic.function_instances import FunctionCompilationFrame

from contextlib import AbstractContextManager, nullcontext
import hashlib
import logging

from ..semantic.constants import TYPE_GEOMETRY
from ..core.nf_types import NFType
from ..core.errors import InternalCompilerError
from ..core.compiler_identities import BindingId
from .values import Value, AbsentOperand, make_value
from .input_delivery import deliver_input, _WritableDefaultSocket
from .socket_types import node_inputs, node_outputs
from .interface import _tree_interface
from .constant_nodes import _new_node
from .nodes import _socket_type_for
from .storage import _store_group_source
from .interface import reconcile_group_interface, _runtime_output_for_interface_item, set_named_results
from ..semantic.ir import IRInputDeclaration, IRPanelDeclaration
from ..semantic.class_socket_contracts import (
    FUNCTION_INTERFACE_CONTRACT_PROP, read_class_socket_contracts,
)
from ..semantic.function_instances import (
    FUNCTION_ROOT_OWNER_ID_PROP,
    function_group_owner_scope as make_function_group_owner_scope,
    interface_contract,
    stamp_function_metadata,
)
from ..semantic.group import SemanticGroupCompilation
from .ir_lowering import BlenderIRLoweringContext, lower_body
from .function_materializer import FunctionMaterializationContext, FunctionMaterializer
from ..semantic.group_context import GroupContextSlot
from ..core.value_defaults import canonicalize_group_input_default
from .group_backend import BlenderGroupBuildRequest

from ..core.class_types import ClassType, runtime_type_payload

_logger = logging.getLogger(__name__)

def _assert_prepared_interface_parity(group: NodeTree, prepared: SemanticGroupCompilation) -> None:
    """Assert realized public sockets match the frontend-owned final callable contract."""
    physical_inputs = [
        cast("NodeTreeInterfaceSocket", item) for item in _tree_interface(group).items_tree
        if getattr(item, "item_type", None) == "SOCKET" and getattr(item, "in_out", None) == "INPUT"
    ]
    physical_outputs = [
        cast("NodeTreeInterfaceSocket", item) for item in _tree_interface(group).items_tree
        if getattr(item, "item_type", None) == "SOCKET" and getattr(item, "in_out", None) == "OUTPUT"
    ]
    if len(physical_inputs) != len(prepared.interface.inputs):
        raise InternalCompilerError("Internal error: physical input count disagrees with semantic interface")
    if len(physical_outputs) != len(prepared.interface.outputs):
        raise InternalCompilerError("Internal error: physical output count disagrees with semantic interface")
    expected = {(item.in_out, item.identifier): (contract.typ, dict(prepared.interface.class_schemas)[contract.typ])
                for physical, contracts in ((physical_inputs, prepared.interface.inputs),
                                            (physical_outputs, prepared.interface.outputs))
                for item, contract in zip(physical, contracts) if isinstance(contract.typ, ClassType)}
    if read_class_socket_contracts(group) != expected:
        raise InternalCompilerError("Internal error: physical class metadata disagrees with the prepared interface")
    for physical, contract in zip(physical_inputs, prepared.interface.inputs):
        if getattr(physical, "name", "") != contract.display_name:
            raise InternalCompilerError("Internal error: physical input order/name disagrees with semantic interface")
        socket_type = getattr(physical, "socket_type", "") or getattr(physical, "bl_socket_idname", "")
        if socket_type != _socket_type_for(contract.typ):
            raise InternalCompilerError("Internal error: physical input type disagrees with semantic interface")
        if contract.default is not None:
            if not hasattr(physical, "default_value"):
                raise InternalCompilerError("Internal error: semantic input default has no physical default")
            # Blender reads Rotation defaults as Euler; semantic defaults are numeric triples.
            physical_default = canonicalize_group_input_default(
                cast(NFType, contract.typ),
                tuple(cast(Iterable[float], cast(_WritableDefaultSocket, physical).default_value))
                if contract.typ in {NFType.COLOR, NFType.ROTATION}
                else cast(_WritableDefaultSocket, physical).default_value,
            )
            if physical_default != contract.default:
                raise InternalCompilerError("Internal error: physical input default disagrees with semantic interface")
    for physical, contract in zip(physical_outputs, prepared.interface.outputs):
        if getattr(physical, "name", "") != contract.display_name:
            raise InternalCompilerError("Internal error: physical output order/name disagrees with semantic interface")
        socket_type = getattr(physical, "socket_type", "") or getattr(physical, "bl_socket_idname", "")
        if socket_type != _socket_type_for(contract.typ):
            raise InternalCompilerError("Internal error: physical output type disagrees with semantic interface")


def _populate_group(
    group: NodeTree,
    request: BlenderGroupBuildRequest,
    *,
    generated_resource_transaction: GeneratedResourceTransaction | None = None,
    group_backend: GroupPublicationBackend | None = None,
) -> NodeTree:
    """Materialize one already-prepared group without parsing or semantic reanalysis."""
    if not isinstance(request, BlenderGroupBuildRequest):
        raise TypeError("request must be BlenderGroupBuildRequest")
    prepared = request.prepared_compilation
    identity = prepared.identity
    named = any(output.result_name is not None for output in prepared.interface.outputs)
    set_named_results(group, named)
    try:
        group.color_tag = "CONVERTER"
    except Exception:
        _logger.warning("Could not set group color_tag for %s", request.name, exc_info=True)
    if identity.root_owner_id is not None:
        group[FUNCTION_ROOT_OWNER_ID_PROP] = identity.root_owner_id
    _store_group_source(group, prepared.source)
    group.nodes.clear()
    declarations = {statement.declaration_id: statement for statement in prepared.body.statements
                    if isinstance(statement, IRInputDeclaration)}
    panels = tuple(statement for statement in prepared.body.statements
                   if isinstance(statement, IRPanelDeclaration))
    inputs, outputs = reconcile_group_interface(
        group, prepared.interface.inputs, prepared.interface.outputs,
        panels=panels, class_schemas=prepared.interface.class_schemas,
    )
    group_input = cast("NodeGroupInput", _new_node(group, "NodeGroupInput", -1100, 0))
    group_output = cast("NodeGroupOutput", _new_node(group, "NodeGroupOutput", 1100, 0))
    group_output.is_active_output = True
    runtime_values = {}
    geometry_value = None
    for contract, item in zip(prepared.interface.inputs, inputs):
        origin = contract.interface_origin
        value = make_value(_runtime_output_for_interface_item(group_input, group, item), contract.typ)
        if origin is None:
            if prepared.geometry_mode and contract.typ is TYPE_GEOMETRY:
                geometry_value = value
            continue
        if origin in declarations:
            runtime_values[declarations[origin].target_binding_id] = value
        elif isinstance(origin, BindingId):
            runtime_values[origin] = value
    if prepared.geometry_mode and geometry_value is None:
        raise InternalCompilerError("Internal error: prepared Geometry input did not materialize")

    session = request.source_callable_session
    materializer = FunctionMaterializer(group_backend=cast("GroupPublicationBackend", group_backend))
    materialization_context = FunctionMaterializationContext(
        function_group_cache=request.function_group_cache if request.function_group_cache is not None else {},
        function_group_transaction=request.function_group_transaction,
        function_compilation_trace=request.function_compilation_trace,
        source_callable_session=session,
    )
    lowering_context = BlenderIRLoweringContext(
        group=group,
        runtime_bindings=runtime_values,
        group_context_values=(
            {GroupContextSlot.CURRENT_GEOMETRY: geometry_value}
            if geometry_value is not None else {}
        ),
        source_callable_session=session,
        function_materializer=materializer,
        function_materialization_context=materialization_context,
        helper_namespace=request.helper_namespace or request.name,
        extension_registry=(
            cast("ExtensionRegistry", session.resolved_environment.extension_registry)
            if session is not None
            else None
        ),
        generated_resource_transaction=generated_resource_transaction,
    )

    trace_context: AbstractContextManager[FunctionCompilationFrame | None] = nullcontext(None)
    if request.function_compilation_inputs is not None and request.function_compilation_trace is not None:
        own_inputs = dict(request.function_compilation_inputs)
        own_inputs["named_results"] = named
        own_inputs["lowered_source"] = prepared.normalized_lowered_source
        # Source text alone cannot capture changed constants baked into typed IR.
        # Frozen IR records have deterministic value-based representations, so
        # this digest tracks effective operations without hashing unrelated siblings.
        own_inputs["semantic_ir"] = hashlib.sha256(
            repr(prepared.body).encode("utf-8")
        ).hexdigest()
        if prepared.interface.class_schemas:
            own_inputs["class_schemas"] = [(runtime_type_payload(typ), schema_id) for typ, schema_id in prepared.interface.class_schemas]
        trace_context = request.function_compilation_trace.group(identity.declaration_owner, own_inputs)

    with trace_context as frame:
        if frame is not None:
            for owner_key, fingerprint in prepared.extension_dependencies:
                frame.record_dependency_identity(
                    make_function_group_owner_scope("EXTENSION", *owner_key),
                    fingerprint,
                )
        body_result = lower_body(
            lowering_context,
            prepared.body,
            runtime_values,
            base_depth=1,
        )

        if prepared.geometry_mode:
            current_geometry = body_result.group_context_values.get(GroupContextSlot.CURRENT_GEOMETRY)
            if not isinstance(current_geometry, (Value, AbsentOperand)) or current_geometry.typ is not TYPE_GEOMETRY:
                raise InternalCompilerError("Internal error: prepared geometry body lost current Geometry value")
            socket = next(s for s in node_inputs(group_output) if s.identifier == outputs[0].identifier)
            if isinstance(current_geometry, AbsentOperand):
                deliver_input(group, socket, current_geometry, context="Group Output")
            else:
                group.links.new(current_geometry.socket, socket)

        body_outputs = (
            body_result.explicit_outputs
            if body_result.explicit_outputs
            else ((body_result.auto_output,) if body_result.auto_output is not None else ())
        )
        expected_outputs = prepared.interface.outputs[1:] if prepared.geometry_mode else prepared.interface.outputs
        if len(body_outputs) != len(expected_outputs):
            raise InternalCompilerError("Internal error: physical body output count disagrees with semantic summary")
        out_items = outputs[1:] if prepared.geometry_mode else outputs
        for (_source_name, value), contract, item in zip(body_outputs, expected_outputs, out_items):
            if value.typ != contract.typ:
                raise InternalCompilerError("Internal error: physical output type disagrees with semantic output contract")
            socket = next(s for s in node_inputs(group_output) if s.identifier == item.identifier)
            if isinstance(value, AbsentOperand):
                deliver_input(group, socket, value, context="Group Output")
            else:
                group.links.new(cast(Value, value).socket, socket)

        _assert_prepared_interface_parity(group, prepared)
        # Detached class-aware groups also need a published interface snapshot.
        if prepared.interface.class_schemas or FUNCTION_INTERFACE_CONTRACT_PROP in group:
            group[FUNCTION_INTERFACE_CONTRACT_PROP] = interface_contract(group)
        if frame is not None:
            result = frame.finish(interface_contract(group))
            if not result.freshness_unproven:
                stamp_function_metadata(
                    group,
                    instance_key=request.function_instance_key,
                    definition_owner=identity.definition_owner,
                    fingerprint=result.fingerprint,
                )
    return group



__all__ = ["_populate_group"]
