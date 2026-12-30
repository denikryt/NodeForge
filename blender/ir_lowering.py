"""Materialize value-based NodeForge Semantic IR into Blender Geometry Nodes."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import (
    TYPE_CHECKING,
    Mapping,
    MutableMapping,
    Sequence,
    Iterable,
    TypeAlias,
    TypedDict,
    Literal,
    Protocol,
    cast,
)

if TYPE_CHECKING:
    from bpy.types import (
        NodeTree,
        NodeSocket,
        NodeGroupInput,
        GeometryNodeRepeatInput,
        GeometryNodeRepeatOutput,
        GeometryNodeGroup,
        GeometryNodeTree,
    )
    from bpy.stub_internal import rna_enums
    from ..semantic.callable_contracts import SourceCallableContract
    from ..core.source_catalog import LibraryEntryRecord
    from ..semantic.source_callables import PreparedSourceCallable
    from .function_materializer import MaterializedFunctionGroup
    from ..core.class_types import ClassType
    from ..semantic.source_callable_session import SourceCallableSession
    from ..extensions.registry import ExtensionRegistry
    from .generated_resources import GeneratedResourceTransaction

from .values import InputIntents
from .socket_types import node_inputs, node_outputs
from ..core.nf_types import NFType

from ..semantic.constants import TYPE_BOOL, TYPE_FLOAT, TYPE_GEOMETRY, TYPE_INT, TYPE_OBJECT, TYPE_STRING, TYPE_VECTOR
from ..core.class_types import RuntimeType, physical_type, source_argument_type_matches
from ..core.type_capabilities import REPEAT_ITEM_TYPES
from ..core.errors import CompileError, InternalCompilerError
from ..core.compiler_identities import BindingId, FunctionId, CallSiteId, inline_expansion_owner_scope
from ..semantic.group_context import GroupContextSlot
from ..semantic.inline_arguments import inline_parameter_specs, inline_parameter_is_direct_single_sink
from ..semantic.value_materialization import named_vector_requires_output, vector_components_are_deferred
from .nodes import (
    _boolean_math, _compare, _integer_math, _math, _separate_xyz, _switch, _vector_math, _id as
    _field_id, _index as _field_index, _normal as _field_normal, _position as _field_position,
)
from .input_delivery import (
    _combine_xyz_mixed, deliver_input, require_output, materialize_if_present, input_intent_key,
)
from .constant_nodes import _new_node
from .geometry import (
    _capture_attribute_geometry,
    _cube_geometry,
    _empty_geometry,
    _instance_on_points,
    _join_geometry,
    _line_geometry,
    _grid_geometry,
    _point_geometry,
    _points_geometry,
    _polyline_geometry,
    _realize_instances,
    _set_material_geometry,
    _set_position_geometry,
    _sample_index_geometry,
    _store_named_attribute_geometry,
    _transform_geometry,
)
from .object_info import resolve_object_property_explicit
from .raw_nodes import build_materialized_raw_node, read_existing_raw_group_input
from .extension_backend import lower_extension_call
from ..semantic.ir import (
    IRBinary, IRCall, IRCallableKind, IRNamedOutputs, IRTuple, IRBinding, IRBoolBinary,
    IRCompare, IRArray, IRConditional, IRContextRead, IRContextWrite, IRLiteral,
    IRObjectProperty, IRClassConstruct, IRClassField, IRClassStore, IRUnary, IRVectorComponent,
    IRVectorLiteral, IRAssign, IRBody, IRFinalExpression, IRInputDeclaration, IROutput,
    IRBindLeaves, IRDiscardExpression, IRIf, IRRepeat, IRPanelDeclaration,
    IRFunctionMaterializationMode, IRExtensionMaterializationMode, IRFunctionMaterialization,
    IRValue, IRProgram, IROperation, IRBodyStatement, IRResult,
)
from .values import AbsentOperand, BackendOperand, ObjectValue, Value, DeferredConstant, make_value
from ..semantic.function_instances import (
    FUNCTION_INSTANCE_KEY_PROP,
    direct_library_owner_scope_for_id,
    function_materialization_owner_scope,
    function_group_owner_scope,
    inline_semantic_fingerprint,
)
from .function_materializer import FunctionMaterializationContext, FunctionMaterializer
from ..semantic.source_callables import SourceCallablePreparationKey

from .class_bundles import construct_class, store_class_field, read_class_field


# Call options have already been normalized by semantic IR emission. These
# shapes describe that owner contract; the backend retains its dispatch order.
_Slot: TypeAlias = tuple[Literal["const"], object] | tuple[Literal["runtime"], int]
_RawInputSlot: TypeAlias = tuple[Literal["literal"], object] | tuple[Literal["runtime"], int] | tuple[Literal["multi"], tuple[int, ...]]
_BackendResult: TypeAlias = BackendOperand | tuple[BackendOperand, ...]
_ExpressionResult: TypeAlias = BackendOperand | list["_ExpressionResult"] | tuple[BackendOperand, ...] | dict[str, BackendOperand]


class _BranchLayout(TypedDict):
    """Keep the three recursive layout keyword arguments distinct."""

    repeat_origin: tuple[float, float] | None
    control_depth: int
    legacy_index_override: int | None


class _LibraryMaterialization(Protocol):
    """Describe the lazy library materializer's existing call boundary."""

    def __call__(
        self,
        record: LibraryEntryRecord,
        materializer: FunctionMaterializer,
        prepared_callable: PreparedSourceCallable,
        *,
        materialization: IRFunctionMaterialization | None,
        materialization_context: FunctionMaterializationContext,
    ) -> MaterializedFunctionGroup:
        """Build the already-prepared library callable under the selected policy."""
        ...


def _repeat_item_type_for_nf_type(typ: RuntimeType) -> str:
    """Map one supported semantic type to the exact Blender Repeat item token."""
    try:
        return REPEAT_ITEM_TYPES[physical_type(typ)]
    except KeyError as exc:
        raise CompileError(f"repeat_range state has unsupported type {typ}") from exc


def _socket_by_name(sockets: Iterable[NodeSocket], name: str) -> NodeSocket:
    """Return the Repeat Zone socket with the given display name."""
    for socket in sockets:
        if socket.name == name:
            return socket
    raise InternalCompilerError(f"Internal error: missing Repeat Zone socket {name!r}")


def _create_repeat_zone(
    group: NodeTree, state_specs: tuple[tuple[RuntimeType, str], ...], index_name: str, x: float = 0, y: float = 0
) -> tuple[GeometryNodeRepeatInput, GeometryNodeRepeatOutput]:
    """Create one physical Repeat Zone from already-typed semantic state specs."""
    ri = cast("GeometryNodeRepeatInput", _new_node(group, "GeometryNodeRepeatInput", x, y))
    ro = cast("GeometryNodeRepeatOutput", _new_node(group, "GeometryNodeRepeatOutput", x + 1120, y))
    if not ri.pair_with_output(ro):
        raise CompileError("Could not pair Repeat Zone nodes")
    ro.repeat_items.clear()

    # Semantic analysis validates compiler-owned names. Blender system socket names
    # remain a physical backend fact and are checked only after the zone exists.
    system_socket_names = {"Iterations", "Iteration"}
    for sockets in (node_inputs(ri), node_outputs(ri), node_inputs(ro), node_outputs(ro)):
        for socket in sockets:
            system_socket_names.add(socket.name)
    if index_name in system_socket_names:
        raise CompileError(
            f"repeat_range loop index name {index_name!r} conflicts with Repeat Zone socket name"
        )
    names = [name for _typ, name in state_specs]
    if len(names) != len(set(names)):
        raise CompileError("repeat_range state names must be unique")
    for name in names:
        if name in system_socket_names:
            raise CompileError(
                f"repeat_range state name {name!r} conflicts with Repeat Zone socket name"
            )
    for typ, name in state_specs:
        ro.repeat_items.new(cast("rna_enums.NodeSocketDataTypeItems", _repeat_item_type_for_nf_type(typ)), name)
    return ri, ro


@dataclass
class RootInputEndpoint:
    """One mutable root-only Group Input selection for a compilation attempt."""

    node: NodeGroupInput | None = None
    created_by_attempt: bool = False


@dataclass(frozen=True)
class BlenderIRLoweringContext:
    """Explicit Blender backend inputs for one Semantic IR lowering operation.

    Source semantic analysis must not receive this context. It contains only the
    target Geometry Nodes group and already-materialized runtime bindings needed
    to realize a validated Semantic IR program in Blender.
    """

    group: NodeTree
    runtime_bindings: Mapping[BindingId, BackendOperand]
    group_context_values: Mapping[GroupContextSlot, Value | AbsentOperand] | None = None
    source_callable_session: SourceCallableSession | None = None
    function_materializer: FunctionMaterializer | None = None
    function_materialization_context: FunctionMaterializationContext | None = None
    helper_namespace: str = "Group"
    extension_registry: ExtensionRegistry | None = None
    generated_resource_transaction: GeneratedResourceTransaction | None = None
    layout_origin: tuple[float, float] = (0.0, 0.0)
    root_input_endpoint: RootInputEndpoint | None = None
    input_intents: InputIntents | None = None
    class_projections: dict[tuple[int, ClassType], dict[str, NodeSocket]] | None = None

    def __post_init__(self) -> None:
        """Freeze value bindings while retaining explicit mutable backend-owned maps."""
        object.__setattr__(self, "runtime_bindings", MappingProxyType(dict(self.runtime_bindings)))
        initial = {} if self.group_context_values is None else dict(self.group_context_values)
        if not all(isinstance(slot, GroupContextSlot) and isinstance(value, (Value, AbsentOperand)) for slot, value in initial.items()):
            raise TypeError("group_context_values must map GroupContextSlot to a runtime operand")
        object.__setattr__(self, "group_context_values", initial)
        if self.class_projections is None:
            object.__setattr__(self, "class_projections", {})
        if self.input_intents is None:
            object.__setattr__(self, "input_intents", {})
        if len(self.layout_origin) != 2:
            raise ValueError("layout_origin must be a two-coordinate tuple")


def _position(depth: int) -> tuple[float, float]:
    """Return the existing expression-layout coordinates for *depth*."""
    return depth * 240, -depth * 90


def _materialized_value(materialized: dict[int, BackendOperand], value: IRValue) -> BackendOperand:
    """Return one already-materialized operand or raise a controlled invariant error."""
    try:
        return materialized[value.id]
    except KeyError as exc:
        raise InternalCompilerError(
            f"Internal error: Semantic IR value v{value.id} was used before materialization"
        ) from exc


def _store_result(materialized: dict[int, BackendOperand], result: IRValue, value: BackendOperand) -> None:
    """Validate and register one backend value for an IR result."""
    if not isinstance(value, BackendOperand):
        raise InternalCompilerError(
            f"Internal error: Semantic IR value v{result.id} has invalid backend type {type(value).__name__}"
        )
    if value.typ != result.typ:
        raise InternalCompilerError(
            f"Internal error: Semantic IR value v{result.id} expected type {result.typ}, got {value.typ}"
        )
    materialized[result.id] = value


def _lower_literal(
    context: BlenderIRLoweringContext, operation: IRLiteral, materialized: dict[int, BackendOperand], x: float, y: float
) -> None:
    """Keep a typed IR literal detached until a physical input/output needs it."""
    result = DeferredConstant(cast(NFType, operation.result.typ), operation.value)
    _store_result(materialized, operation.result, result)


def _lower_binding(
    context: BlenderIRLoweringContext,
    operation: IRBinding,
    materialized: dict[int, BackendOperand],
    runtime_bindings: Mapping[BindingId, BackendOperand],
) -> None:
    """Resolve one semantic runtime binding to its backend materialization."""
    value = runtime_bindings.get(operation.binding_id)
    if not isinstance(value, BackendOperand):
        raise InternalCompilerError(
            f"Internal error: Semantic IR binding {operation.binding_id!r} has no backend operand"
        )
    if value.typ != operation.result.typ:
        raise InternalCompilerError(
            f"Internal error: Semantic IR binding {operation.binding_id!r} changed type "
            f"from {operation.result.typ} to {value.typ}"
        )
    _store_result(materialized, operation.result, value)


def _lower_unary(
    context: BlenderIRLoweringContext, operation: IRUnary, materialized: dict[int, BackendOperand], x: float, y: float
) -> None:
    """Materialize one typed unary IR operation."""
    operand = _materialized_value(materialized, operation.operand)
    if operation.op == "-":
        if operation.operand.typ is TYPE_INT:
            result = _integer_math(context.group, "NEGATE", [operand], x, y)
        elif operation.operand.typ is TYPE_FLOAT:
            zero = DeferredConstant(TYPE_FLOAT, 0.0)
            result = _math(context.group, "SUBTRACT", [zero, operand], x, y)
        elif operation.operand.typ == TYPE_VECTOR:
            minus_one = DeferredConstant(TYPE_FLOAT, -1.0)
            result = _vector_math(context.group, "SCALE", [operand, minus_one], TYPE_VECTOR, x, y)
        else:
            raise InternalCompilerError(
                f"Internal error: unsupported Semantic IR unary '-' operand {operation.operand.typ}"
            )
    elif operation.op == "not":
        result = _boolean_math(context.group, "NOT", [operand], x, y)
    else:
        raise InternalCompilerError(f"Internal error: unsupported Semantic IR unary operation {operation.op!r}")
    _store_result(materialized, operation.result, result)


def _lower_binary(
    context: BlenderIRLoweringContext, operation: IRBinary, materialized: dict[int, BackendOperand], x: float, y: float
) -> None:
    """Materialize one typed binary IR operation."""
    left = _materialized_value(materialized, operation.left)
    right = _materialized_value(materialized, operation.right)
    numeric_types = {TYPE_FLOAT, TYPE_INT}
    if operation.left.typ in numeric_types and operation.right.typ in numeric_types:
        if operation.result.typ is TYPE_INT:
            if operation.left.typ is not TYPE_INT or operation.right.typ is not TYPE_INT:
                raise InternalCompilerError("Internal error: Int numeric result requires Int operands")
            integer_operation = {
                "ADD": "ADD",
                "SUBTRACT": "SUBTRACT",
                "MULTIPLY": "MULTIPLY",
                "MODULO": "FLOORED_MODULO",
                "FLOOR_DIVIDE": "DIVIDE_FLOOR",
            }.get(operation.op)
            if integer_operation is None:
                raise InternalCompilerError(
                    f"Internal error: unsupported Int Semantic IR binary operation {operation.op!r}"
                )
            result = _integer_math(context.group, cast("rna_enums.NodeIntegerMathItems", integer_operation), [left, right], x, y)
        elif operation.result.typ is TYPE_FLOAT:
            if operation.op == "FLOOR_DIVIDE":
                quotient = _math(context.group, "DIVIDE", [left, right], x, y)
                result = _math(context.group, "FLOOR", [quotient], x, y)
            elif operation.op == "MODULO":
                result = _math(context.group, "FLOORED_MODULO", [left, right], x, y)
            else:
                result = _math(context.group, cast("rna_enums.NodeMathItems", operation.op), [left, right], x, y)
        else:
            raise InternalCompilerError(
                f"Internal error: scalar numeric IR has non-numeric result type {operation.result.typ}"
            )
    elif operation.op in {"ADD", "SUBTRACT"} and operation.left.typ == TYPE_VECTOR and operation.right.typ == TYPE_VECTOR:
        result = _vector_math(context.group, cast("rna_enums.NodeVecMathItems", operation.op), [left, right], TYPE_VECTOR, x, y)
    elif operation.op == "MULTIPLY":
        if operation.left.typ == TYPE_VECTOR and operation.right.typ in numeric_types:
            result = _vector_math(context.group, "SCALE", [left, right], TYPE_VECTOR, x, y)
        elif operation.left.typ in numeric_types and operation.right.typ == TYPE_VECTOR:
            result = _vector_math(context.group, "SCALE", [right, left], TYPE_VECTOR, x, y)
        elif operation.left.typ == TYPE_VECTOR and operation.right.typ == TYPE_VECTOR:
            result = _vector_math(context.group, "MULTIPLY", [left, right], TYPE_VECTOR, x, y)
        else:
            raise InternalCompilerError(
                f"Internal error: unsupported Semantic IR binary lowering for "
                f"{operation.left.typ} {operation.op} {operation.right.typ}"
            )
    elif operation.op == "DIVIDE" and operation.left.typ == TYPE_VECTOR and operation.right.typ in numeric_types:
        inv = _math(context.group, "DIVIDE", [DeferredConstant(TYPE_FLOAT, 1.0), right], x, y)
        result = _vector_math(context.group, "SCALE", [left, inv], TYPE_VECTOR, x, y)
    else:
        raise InternalCompilerError(
            f"Internal error: unsupported Semantic IR binary lowering for "
            f"{operation.left.typ} {operation.op} {operation.right.typ}"
        )
    _store_result(materialized, operation.result, result)


def _lower_bool_binary(
    context: BlenderIRLoweringContext,
    operation: IRBoolBinary,
    materialized: dict[int, BackendOperand],
    x: float,
    y: float,
) -> None:
    """Materialize one pairwise Boolean IR operation."""
    left = _materialized_value(materialized, operation.left)
    right = _materialized_value(materialized, operation.right)
    result = _boolean_math(context.group, cast("rna_enums.NodeBooleanMathItems", operation.op), [left, right], x, y)
    _store_result(materialized, operation.result, result)


def _lower_compare(
    context: BlenderIRLoweringContext, operation: IRCompare, materialized: dict[int, BackendOperand], x: float, y: float
) -> None:
    """Materialize one typed comparison IR operation."""
    left = _materialized_value(materialized, operation.left)
    right = _materialized_value(materialized, operation.right)
    result = _compare(context.group, cast("rna_enums.NodeCompareOperationItems", operation.op), left, right, x, y)
    _store_result(materialized, operation.result, result)


def _lower_conditional(
    context: BlenderIRLoweringContext,
    operation: IRConditional,
    materialized: dict[int, BackendOperand],
    x: float,
    y: float,
) -> None:
    """Materialize one conditional IR operation with the established socket ordering."""
    condition = _materialized_value(materialized, operation.condition)
    true_value = _materialized_value(materialized, operation.true_value)
    false_value = _materialized_value(materialized, operation.false_value)
    result = _switch(context.group, condition, false_value, true_value, x, y)
    _store_result(materialized, operation.result, result)



def _lower_vector_literal(
    context: BlenderIRLoweringContext,
    operation: IRVectorLiteral,
    materialized: dict[int, BackendOperand],
    x: float,
    y: float,
) -> None:
    """Keep a literal Vector detached, preserving its typed components."""
    result = DeferredConstant(TYPE_VECTOR, tuple(operation.components))
    _store_result(materialized, operation.result, result)


def _lower_object_property(
    context: BlenderIRLoweringContext,
    operation: IRObjectProperty,
    materialized: dict[int, BackendOperand],
    x: float,
    y: float,
) -> None:
    """Materialize one validated Object property through the exact ObjectValue binding."""
    value = _materialized_value(materialized, operation.value)
    if not isinstance(value, (ObjectValue, AbsentOperand)) or value.typ is not TYPE_OBJECT:
        raise InternalCompilerError(
            f"Internal error: Semantic IR Object property expected ObjectValue, got {type(value).__name__}"
        )
    result = resolve_object_property_explicit(
        context.group,
        value,
        operation.property_name,
        transform_space=operation.transform_space,
        as_instance=operation.as_instance,
        x=x,
        y=y,
    )
    _store_result(materialized, operation.result, result)

def _lower_vector_component(
    context: BlenderIRLoweringContext,
    operation: IRVectorComponent,
    materialized: dict[int, BackendOperand],
    x: float,
    y: float,
) -> None:
    """Materialize one Vector component projection."""
    value = _materialized_value(materialized, operation.value)
    result = _separate_xyz(context.group, value, operation.component, x, y)
    _store_result(materialized, operation.result, result)



def _slot_value(slot: _Slot | None, operands: Sequence[BackendOperand]) -> object:
    """Resolve one normalized const/runtime call option against materialized operands."""
    if slot is None:
        return None
    mode, payload = slot
    if mode == "const":
        return payload
    if mode == "runtime":
        try:
            return operands[cast(int, payload)]
        except IndexError as exc:
            raise InternalCompilerError("Internal error: Call IR runtime option index is out of range") from exc
    raise InternalCompilerError(f"Internal error: unknown Call IR option mode {mode!r}")


def _store_call_results(
    materialized: dict[int, BackendOperand], operation: IRCall, backend_result: _BackendResult
) -> None:
    """Store one scalar or ordered tuple backend call result into declared IR results."""
    if isinstance(backend_result, tuple):
        values = backend_result
    else:
        values = (backend_result,)
    if len(values) != len(operation.results):
        raise InternalCompilerError(
            f"Internal error: Call IR {operation.target.name!r} produced {len(values)} values for {len(operation.results)} results"
        )
    for result, value in zip(operation.results, values):
        _store_result(materialized, result, value)


def _lower_field_call(name: str, group: NodeTree, x: float, y: float) -> _BackendResult | None:
    """Materialize direct field reads without changing their call precedence."""
    if name == "position":
        return _field_position(group, x, y)
    if name == "normal":
        return _field_normal(group, x, y)
    if name == "index":
        return _field_index(group, x, y)
    if name == "id":
        return _field_id(group, x, y)


def _lower_vector_call(
    operation: IRCall,
    operands: Sequence[BackendOperand],
    options: Mapping[str, object],
    group: NodeTree,
    x: float,
    y: float,
) -> _BackendResult | None:
    """Deliver vector components or vector-math operands with deferred identity intact."""
    name = operation.target.name
    if name == "vector":
        components = [_slot_value(slot, operands) for slot in cast("tuple[_Slot, ...]", options["components"])]
        if vector_components_are_deferred(
            operation, lambda index: isinstance(operands[index], DeferredConstant)
        ):
            return DeferredConstant(TYPE_VECTOR, tuple(
                component.value if isinstance(component, DeferredConstant) else component
                for component in components
            ))
        return _combine_xyz_mixed(group, cast(Sequence[BackendOperand | int | float], components), x, y)
    if "vector_operation" in options:
        result_type = operation.results[0].typ
        return _vector_math(group, cast("rna_enums.NodeVecMathItems", options["vector_operation"]), operands, result_type, x, y)


def _lower_primitive_call(
    name: str, operands: Sequence[BackendOperand], options: Mapping[str, object], group: NodeTree, x: float, y: float
) -> _BackendResult | None:
    """Materialize geometry primitives and validate the ordered grid result."""
    if name == "empty_geometry":
        return _empty_geometry(group, x, y)
    if name == "points":
        return _points_geometry(group, _slot_value(cast("_Slot", options["count"]), operands), x, y)
    if name == "point":
        return _point_geometry(group, _slot_value(cast("tuple[_Slot, ...]", options["slots"])[0], operands), x, y)
    if name == "line":
        slots = cast("tuple[_Slot, ...]", options["slots"])
        return _line_geometry(group, _slot_value(slots[0], operands), _slot_value(slots[1], operands), x, y)
    if name == "grid":
        slots = cast("tuple[_Slot, ...]", options["slots"])
        result = _grid_geometry(group, _slot_value(slots[0], operands), _slot_value(slots[1], operands), x, y)
        if not isinstance(result, tuple) or len(result) != 2:
            raise InternalCompilerError("Internal error: grid backend must return Geometry and UV values")
        if result[0].typ is not TYPE_GEOMETRY or result[1].typ is not TYPE_VECTOR:
            raise InternalCompilerError("Internal error: grid backend result types do not match Call IR")
        return result
    if name == "cube":
        return _cube_geometry(group, _slot_value(cast("_Slot", options["size"]), operands), x, y)
    if name == "polyline":
        return _polyline_geometry(group, [tuple(point) for point in cast("tuple[tuple[float, ...], ...]", options["points"])], x, y)


def _lower_attribute_call(
    name: str, operands: Sequence[BackendOperand], options: Mapping[str, object], group: NodeTree, x: float, y: float
) -> _BackendResult:
    """Deliver attribute fields and optional selection operands in their established order."""
    if name == "set_position":
        selection = operands[2] if len(operands) > 2 else None
        return _set_position_geometry(group, operands[0], operands[1], selection=selection, x=x, y=y)
    if name == "capture_attribute":
        selection = operands[2] if len(operands) > 2 else None
        return _capture_attribute_geometry(
            group,
            operands[0],
            materialize_if_present(group, operands[1], context="capture_attribute() field"),
            selection=materialize_if_present(group, selection, context="capture_attribute() selection") if selection is not None else None,
            domain=cast("str", options["domain"]),
            data_type=cast("str | None", options["data_type"]),
            x=x,
            y=y,
        )
    if name == "sample_index":
        return _sample_index_geometry(
            group,
            operands[0],
            materialize_if_present(group, operands[1], context="sample_index() field"),
            _slot_value(cast("_Slot", options["index"]), operands),
            domain=cast("str", options["domain"]),
            clamp=cast("bool", options["clamp"]),
            x=x,
            y=y,
        )
    return _lower_store_attribute_call(operands, options, group, x, y)


def _lower_geometry_call(
    operation: IRCall,
    operands: Sequence[BackendOperand],
    options: Mapping[str, object],
    group: NodeTree,
    x: float,
    y: float,
) -> _BackendResult | None:
    """Materialize geometry edits and instances from already normalized call options."""
    name = operation.target.name
    if name == "set_material":
        return _set_material_geometry(group, operands[0], cast(BackendOperand | str, _slot_value(cast("_Slot", options["material"]), operands)), x, y)
    if name == "join":
        return _join_geometry(group, operands, x, y)
    if name == "transform":
        return _transform_geometry(
            group,
            operands[0],
            translation=_slot_value(cast("_Slot | None", options["translation"]), operands),
            scale=_slot_value(cast("_Slot | None", options["scale"]), operands),
            rotation=_slot_value(cast("_Slot | None", options["rotation"]), operands),
            x=x,
            y=y,
        )
    if name == "instance_on_points":
        selection = None
        for index, argument in enumerate(operation.arguments):
            if argument.parameter_name == "selection":
                selection = operands[index]
                break
        return _instance_on_points(
            group,
            operands[0],
            operands[1],
            selection=materialize_if_present(group, selection, context="instance_on_points() selection") if selection is not None else None,
            scale=_slot_value(cast("_Slot | None", options["scale"]), operands),
            rotation=_slot_value(cast("_Slot | None", options["rotation"]), operands),
            realize=cast("bool", options["realize"]),
            x=x,
            y=y,
        )
    if name == "realize_instances":
        return _realize_instances(group, operands[0], x, y)


def _lower_store_attribute_call(
    operands: Sequence[BackendOperand], options: Mapping[str, object], group: NodeTree, x: float, y: float
) -> _BackendResult:
    """Deliver the selected named-attribute value and optional selection without re-inferring defaults."""
    name_mode = cast("_Slot", options["name_mode"])
    attr_name = _slot_value(name_mode, operands)
    value_index = 2 if name_mode[0] == "runtime" else 1
    value = operands[value_index]
    selection = operands[value_index + 1] if len(operands) > value_index + 1 else None
    if selection is not None:
        selection = materialize_if_present(group, selection, context="store_named_attribute() selection")
    return _store_named_attribute_geometry(
        group,
        operands[0],
        attr_name,
        value,
        selection=selection,
        domain=cast("str", options["domain"]),
        data_type_override=cast("str | None", options["data_type"]),
        x=x,
        y=y,
    )


def _raw_call_inputs(options: Mapping[str, object], operands: Sequence[BackendOperand]) -> list[tuple[object, object]]:
    """Resolve literal, runtime and multi-input raw operands before creating any node."""
    raw_inputs = []
    for selector, spec in cast("tuple[tuple[object, _RawInputSlot], ...]", options["inputs"]):
        mode, payload = spec
        if mode == "literal":
            value_spec = payload
        elif mode == "runtime":
            value_spec = operands[cast(int, payload)]
        elif mode == "multi":
            value_spec = [operands[index] for index in cast(tuple[int, ...], payload)]
        else:
            raise InternalCompilerError(f"Internal error: unknown raw-node input mode {mode!r}")
        raw_inputs.append((selector, value_spec))
    return raw_inputs


def _lower_root_input_call(
    group: NodeTree,
    options: Mapping[str, object],
    raw_inputs: list[tuple[object, object]],
    outputs: tuple[tuple[str, object, NFType], ...] | None,
    endpoint: RootInputEndpoint,
    x: float,
    y: float,
) -> Value | tuple[Value, ...]:
    """Authorize and reuse the single root Group Input endpoint for this attempt."""
    if endpoint.node is None:
        # Pre-existing stage inputs could only have been inserted by a
        # backend without source authorization. Do not adopt them.
        if any(item.bl_idname == 'NodeGroupInput' for item in group.nodes):
            raise CompileError('Root stage contains an unauthorized Group Input')
        result = build_materialized_raw_node(
            group, bl_idname='NodeGroupInput', props=dict(cast("tuple[tuple[str, object], ...]", options['props'])),
            inputs=raw_inputs, output=options['output'], typ=cast("NFType | None", options['typ']),
            outputs=list(outputs) if outputs is not None else None,
            x=x, y=y, context='node()',
        )
        endpoint.node = cast("NodeGroupInput", cast("NodeSocket", result[0].socket).node if isinstance(result, tuple) else cast("NodeSocket", result.socket).node)
        endpoint.created_by_attempt = True
        return result
    return read_existing_raw_group_input(
        endpoint.node, props=dict(cast("tuple[tuple[str, object], ...]", options['props'])), inputs=raw_inputs,
        output=options['output'], typ=cast("NFType | None", options['typ']),
        outputs=list(outputs) if outputs is not None else None,
        context='node()',
    )


def _lower_raw_call(
    context: BlenderIRLoweringContext,
    operands: Sequence[BackendOperand],
    options: Mapping[str, object],
    group: NodeTree,
    x: float,
    y: float,
) -> Value | tuple[Value, ...]:
    """Build a raw node after operand construction, delegating root endpoint authorization separately."""
    raw_inputs = _raw_call_inputs(options, operands)
    outputs = cast("tuple[tuple[str, object, NFType], ...] | None", options["outputs"])
    endpoint = getattr(context, 'root_input_endpoint', None)
    if cast("str", options['bl_idname']) == 'NodeGroupInput' and endpoint is not None:
        return _lower_root_input_call(group, options, raw_inputs, outputs, endpoint, x, y)
    return build_materialized_raw_node(
        group,
        bl_idname=cast("str", options["bl_idname"]),
        props=dict(cast("tuple[tuple[str, object], ...]", options["props"])),
        inputs=raw_inputs,
        output=options["output"],
        typ=cast("NFType | None", options["typ"]),
        outputs=list(outputs) if outputs is not None else None,
        x=x,
        y=y,
        context="node()",
    )


def _lower_builtin_call(
    context: BlenderIRLoweringContext, operation: IRCall, operands: Sequence[BackendOperand], x: float, y: float
) -> _BackendResult | None:
    """Materialize one AST-free compiler-owned builtin Call IR operation."""
    name = operation.target.name
    options = dict(operation.options)
    group = context.group
    if name in {"position", "normal", "index", "id"}:
        return _lower_field_call(name, group, x, y)
    if name == "vector" or "vector_operation" in options:
        return _lower_vector_call(operation, operands, options, group, x, y)
    if name in {"empty_geometry", "points", "point", "line", "grid", "cube", "polyline"}:
        return _lower_primitive_call(name, operands, options, group, x, y)
    if name in {"set_position", "capture_attribute", "sample_index", "store_named_attribute"}:
        return _lower_attribute_call(name, operands, options, group, x, y)
    if name in {"set_material", "join", "transform", "instance_on_points", "realize_instances"}:
        return _lower_geometry_call(operation, operands, options, group, x, y)
    if name == "node":
        return _lower_raw_call(context, operands, options, group, x, y)
    raise InternalCompilerError(f"Internal error: no Blender lowering for builtin Call IR {name!r}")


def _source_call_owner_scope(operation: IRCall) -> str:
    """Return the final physical owner already selected by source-call semantics."""
    function_id = operation.target.function_id
    if operation.materialization is not None:
        if operation.materialization.callee != function_id:
            raise InternalCompilerError("Internal error: source Call IR materialization target mismatch")
        return function_materialization_owner_scope(operation.materialization)
    if function_id is None or function_id.namespace != "local":
        raise InternalCompilerError("Internal error: source Call IR without materialization must be Local catalog")
    return direct_library_owner_scope_for_id(function_id)


def _inline_runtime_value(
    context: BlenderIRLoweringContext, expected: RuntimeType, actual: object, x: float, y: float
) -> BackendOperand:
    """Detach physical Values while retaining deferred arguments until use."""
    if not isinstance(actual, BackendOperand) or not source_argument_type_matches(expected, actual.typ):
        raise InternalCompilerError(f"Internal error: inline argument expects {expected}, got {getattr(actual, 'typ', None)}")
    if isinstance(actual, AbsentOperand):
        actual.bind_group(context.group)
        return actual.copy(cast(NFType, expected))
    if expected is TYPE_FLOAT and actual.typ is TYPE_INT:
        if isinstance(actual, DeferredConstant):
            return DeferredConstant(TYPE_FLOAT, actual.value)
        return _math(context.group, "ADD", [actual, DeferredConstant(TYPE_FLOAT, 0.0)], x, y)
    if isinstance(actual, Value):
        return make_value(actual.socket, actual.typ)
    return actual


def _inline_parameter_bindings(
    context: BlenderIRLoweringContext,
    operation: IRCall,
    operands: Sequence[BackendOperand],
    prepared: PreparedSourceCallable,
    x: float,
    y: float,
) -> dict[BindingId, BackendOperand]:
    """Bind physical interface positions to exact declaration identities once."""
    if len(operation.arguments) != len(operands):
        raise InternalCompilerError("Internal error: inline call runtime operand count changed")
    runtime_operands = {arg.parameter_index: value for arg, value in zip(operation.arguments, operands)}

    bound = {}
    for parameter, origin, mode, arg in inline_parameter_specs(operation, prepared):
        position = parameter.input_index
        if mode == "runtime":
            arg = runtime_operands[position]
        offset = position * 75
        if mode == "runtime":
            value = _inline_runtime_value(context, parameter.typ, arg, x - 180, y - offset)
        elif mode == "absent":
            value = AbsentOperand(parameter.typ, context.group, cast(InputIntents, context.input_intents))
        else:
            value = DeferredConstant(parameter.typ, arg)
        if isinstance(value, DeferredConstant) and not inline_parameter_is_direct_single_sink(
            prepared.group.body, origin
        ):
            if value.typ is TYPE_STRING:
                # Literal-only Menu sockets need the known String even when
                # other consumers require a shared physical String producer.
                value.share_runtime_consumers()
            else:
                # Eager realization preserves non-String sharing through
                # consumers that rewrap Bool or unpack numeric arguments.
                value = require_output(context.group, value,
                                       context=f"inline argument {parameter.display_name}")
        if origin in bound:
            raise InternalCompilerError("Internal error: inline declaration was bound more than once")
        bound[origin] = value

    # Neither the source AST order nor panel visual order is a valid binding key.
    declarations = tuple(statement for statement in prepared.group.body.statements
                         if isinstance(statement, IRInputDeclaration))
    if len(declarations) != len(bound) or {item.declaration_id for item in declarations} != set(bound):
        raise InternalCompilerError("Internal error: inline body input declarations disagree with its interface")
    runtime_bindings = {item.target_binding_id: bound[item.declaration_id] for item in declarations}
    if len(runtime_bindings) != len(declarations):
        raise InternalCompilerError("Internal error: inline body has repeated runtime binding identities")
    return runtime_bindings


def _lower_inline_source_call(
    context: BlenderIRLoweringContext,
    operation: IRCall,
    operands: Sequence[BackendOperand],
    prepared: PreparedSourceCallable,
    x: float,
    y: float,
) -> tuple[BackendOperand, ...]:
    """Evaluate one typed prepared body directly inside its immediate caller tree."""
    inputs = _inline_parameter_bindings(context, operation, operands, prepared, x, y)
    materialization = operation.materialization
    if materialization is None or materialization.call_site is None:
        raise InternalCompilerError("Internal error: inline call has no occurrence identity")
    ordinal = materialization.call_site.ordinal
    # Each sibling call receives its own deterministic vertical lane, including
    # calls reached from another bound region. No ephemeral node group is needed.
    child_origin = (x + 260, y - 380 - ordinal * 640)
    bound_context = BlenderIRLoweringContext(
        group=context.group,
        runtime_bindings={},
        group_context_values={slot: (value.copy() if isinstance(value, AbsentOperand) else make_value(value.socket, value.typ))
                              for slot, value in cast(MutableMapping[GroupContextSlot, Value | AbsentOperand], context.group_context_values).items()},
        source_callable_session=context.source_callable_session,
        function_materializer=context.function_materializer,
        function_materialization_context=context.function_materialization_context,
        helper_namespace=context.helper_namespace,
        extension_registry=context.extension_registry,
        generated_resource_transaction=context.generated_resource_transaction,
        layout_origin=child_origin,
        root_input_endpoint=context.root_input_endpoint,
        input_intents=cast(InputIntents, context.input_intents),
        class_projections=context.class_projections,
    )
    result = lower_body(bound_context, prepared.group.body, inputs, base_depth=0,
                        physical_outputs=False)
    outputs = result.explicit_outputs if result.explicit_outputs else (
        (result.auto_output,) if result.auto_output is not None else ()
    )
    if len(outputs) != len(prepared.contract.outputs):
        raise InternalCompilerError("Internal error: inline body result count disagrees with source contract")
    values = []
    for (_name, value), output in zip(outputs, prepared.contract.outputs):
        if value.typ != output.typ:
            raise InternalCompilerError("Internal error: inline return type disagrees with source contract")
        if isinstance(value, AbsentOperand):
            values.append(value.copy())
            continue
        physical = require_output(context.group, value, context="inline function return", allow_native_conversion=True)
        values.append(make_value(physical.socket, physical.typ))
    trace = getattr(context.function_materialization_context, "function_compilation_trace", None)
    frame = getattr(trace, "current", None)
    if frame is not None:
        # A region belongs to its currently materialized physical parent, so
        # nested inline and grouped dependencies share that parent's trace.
        frame.record_inline_dependency(operation.materialization, inline_semantic_fingerprint(prepared))
        for owner_key, fingerprint in prepared.group.extension_dependencies:
            frame.record_dependency_identity(
                function_group_owner_scope("EXTENSION", *owner_key), fingerprint,
            )
    return tuple(values)


def _select_source_callable(
    operation: IRCall, session: SourceCallableSession, function_id: FunctionId
) -> tuple[bool, PreparedSourceCallable, SourceCallableContract]:
    """Select one captured source preparation and validate its identity and exact result contract."""
    inline = (operation.materialization is not None
              and operation.materialization.mode is IRFunctionMaterializationMode.INLINE)
    if inline:
        prepared_callable = session.get_inline_prepared(cast(IRFunctionMaterialization, operation.materialization))
        owner_scope = inline_expansion_owner_scope(cast(CallSiteId, cast(IRFunctionMaterialization, operation.materialization).call_site))
    else:
        owner_scope = _source_call_owner_scope(operation)
        prepared_callable = session.get_prepared(SourceCallablePreparationKey(function_id, owner_scope))
    if prepared_callable.group.identity.owner_scope != owner_scope:
        raise InternalCompilerError("Internal error: prepared source callable owner mismatch")
    contract = prepared_callable.contract
    if contract.function_id != function_id:
        raise InternalCompilerError("Internal error: prepared source callable FunctionId mismatch")
    if len(contract.outputs) != len(operation.results):
        raise InternalCompilerError("Internal error: source-call result arity changed before Blender lowering")
    names = tuple(output.result_name for output in contract.outputs)
    expected_names = names if names and names[0] is not None else None
    if operation.result_names != expected_names:
        raise InternalCompilerError("Internal error: source-call result names changed before Blender lowering")
    for result, output in zip(operation.results, contract.outputs):
        if result.typ != output.typ:
            raise InternalCompilerError("Internal error: source-call result type changed before Blender lowering")
    return inline, prepared_callable, contract


def _materialize_source_group(
    context: BlenderIRLoweringContext,
    operation: IRCall,
    function_id: FunctionId,
    prepared_callable: PreparedSourceCallable,
    materializer: FunctionMaterializer,
    materialization_context: FunctionMaterializationContext,
    materialize_prepared_library_callable: _LibraryMaterialization,
) -> MaterializedFunctionGroup:
    """Materialize the selected module, local or library group under its existing policy."""
    if function_id.kind == "MODULE_DEF":
        if operation.materialization is None:
            raise CompileError("Module definition call requires a shared/unique materialization policy")
        materialized_group = materializer.materialize_module(
            prepared_callable, operation.materialization, materialization_context,
        )
    elif function_id.kind == "LOCAL_DEF":
        if operation.materialization is None:
            raise InternalCompilerError("Internal error: script-local function call requires materialization policy")
        from .local_functions import build_prepared_local_materialization_spec

        spec = build_prepared_local_materialization_spec(
            prepared_callable,
            operation.materialization,
            helper_namespace=context.helper_namespace,
        )
        materialized_group = materializer.materialize_local(spec, materialization_context)
    else:
        record = prepared_callable.source_record
        if record is None:
            raise InternalCompilerError("Internal error: prepared library callable lost its resolved source record")
        materialized_group = materialize_prepared_library_callable(
            cast("LibraryEntryRecord", record),
            materializer,
            prepared_callable,
            materialization=operation.materialization,
            materialization_context=materialization_context,
        )
    return materialized_group


def _deliver_source_arguments(
    context: BlenderIRLoweringContext,
    operation: IRCall,
    operands: Sequence[BackendOperand],
    prepared_callable: PreparedSourceCallable,
    physical_inputs: Sequence[NodeSocket],
) -> None:
    """Deliver authored static/runtime inputs and preserve omitted-operand intent semantics."""
    supplied = {argument.parameter_index for argument in (*operation.static_arguments, *operation.arguments)}
    for static in operation.static_arguments:
        if static.parameter_index >= len(physical_inputs):
            raise InternalCompilerError("Internal error: source-call static input position is out of range")
        cast(InputIntents, context.input_intents)[input_intent_key(physical_inputs[static.parameter_index])] = "actual"
        deliver_input(context.group, physical_inputs[static.parameter_index],
                      DeferredConstant(cast(NFType, getattr(static, "typ")), static.value) if hasattr(static, "typ") else static.value,
                      context="grouped static argument")
    for argument, value in zip(operation.arguments, operands):
        position = argument.parameter_index
        if position is None or position >= len(physical_inputs):
            raise InternalCompilerError("Internal error: source-call runtime input position is out of range")
        if not source_argument_type_matches(prepared_callable.group.interface.inputs[position].typ, value.typ):
            raise InternalCompilerError("Internal error: grouped source argument logical type mismatch")
        if not isinstance(value, AbsentOperand):
            cast(InputIntents, context.input_intents)[input_intent_key(physical_inputs[position])] = "actual"
        deliver_input(context.group, physical_inputs[position], value, context="grouped function argument")
    for position, declaration in enumerate(prepared_callable.group.interface.inputs):
        if position not in supplied and declaration.has_default and declaration.default is None:
            deliver_input(context.group, physical_inputs[position],
                          AbsentOperand(declaration.typ, context.group, cast(InputIntents, context.input_intents)),
                          context="omitted grouped argument")


def _source_output_values(
    operation: IRCall, contract: SourceCallableContract, physical_outputs: Sequence[NodeSocket]
) -> list[Value]:
    """Project physical source outputs by their validated semantic positions and types."""
    values = []
    for result, output in zip(operation.results, contract.outputs):
        if output.index >= len(physical_outputs):
            raise InternalCompilerError("Internal error: source-call output position is out of range")
        values.append(make_value(physical_outputs[output.index], result.typ))
    return values


def _lower_grouped_source_call(
    context: BlenderIRLoweringContext,
    operation: IRCall,
    operands: Sequence[BackendOperand],
    prepared_callable: PreparedSourceCallable,
    contract: SourceCallableContract,
    function_id: FunctionId,
    materializer: FunctionMaterializer,
    materialization_context: FunctionMaterializationContext,
    x: float,
    y: float,
) -> tuple[BackendOperand, ...]:
    """Create and wire one grouped source call after the inline fast path has returned."""
    from .library_groups import (
        _input_sockets as _group_node_inputs,
        _output_sockets as _group_node_outputs,
        apply_function_node_display_name,
        materialize_prepared_library_callable,
    )
    materialized_group = _materialize_source_group(context, operation, function_id, prepared_callable, materializer, materialization_context, materialize_prepared_library_callable)
    node = cast("GeometryNodeGroup", context.group.nodes.new("GeometryNodeGroup"))
    node.location = (x, y)
    node.node_tree = cast("GeometryNodeTree", materialized_group.group)
    apply_function_node_display_name(node, materialized_group.group)
    if function_id.kind == "MODULE_DEF" and "." in function_id.name:
        class_name, method = function_id.name.split(".")
        node.label = ".".join((class_name, *(operation.receiver_path or ()), method))
    physical_inputs = _group_node_inputs(node)
    _deliver_source_arguments(context, operation, operands, prepared_callable, physical_inputs)
    physical_outputs = _group_node_outputs(node)
    values = _source_output_values(operation, contract, physical_outputs)
    if operation.materialization is not None and operation.materialization.mode.value == "UNIQUE":
        node[FUNCTION_INSTANCE_KEY_PROP] = materialized_group.instance_key
    return tuple(values)


def _lower_source_call(
    context: BlenderIRLoweringContext, operation: IRCall, operands: Sequence[BackendOperand], x: float, y: float
) -> tuple[BackendOperand, ...]:
    """Materialize one prepared source callable and wire a GeometryNodeGroup by positions."""
    session = context.source_callable_session
    materializer = context.function_materializer
    materialization_context = context.function_materialization_context
    function_id = operation.target.function_id
    if session is None or materializer is None or materialization_context is None or function_id is None:
        raise InternalCompilerError("Internal error: source Call IR reached backend without source-call services")
    inline, prepared_callable, contract = _select_source_callable(operation, session, function_id)
    if inline:
        return _lower_inline_source_call(context, operation, operands, prepared_callable, x, y)
    return _lower_grouped_source_call(context, operation, operands, prepared_callable, contract, function_id, materializer, materialization_context, x, y)


def _lower_call(
    context: BlenderIRLoweringContext, operation: IRCall, materialized: dict[int, BackendOperand], x: float, y: float
) -> None:
    """Materialize one typed Call IR operation without source AST or Compiler state."""
    operands = [_materialized_value(materialized, argument.value) for argument in operation.arguments]
    if operation.target.kind is IRCallableKind.BUILTIN:
        result = _lower_builtin_call(context, operation, operands, x, y)
    elif operation.target.kind is IRCallableKind.SOURCE_FUNCTION:
        result = _lower_source_call(context, operation, operands, x, y)
    elif operation.target.kind is IRCallableKind.EXTENSION:
        if (operation.extension_materialization is not None and
                operation.extension_materialization.mode is IRExtensionMaterializationMode.GROUPED):
            from .extension_group_materializer import materialize_extension_call
            result = materialize_extension_call(context, operation,
                                               [materialize_if_present(context.group, v, context="grouped extension input") for v in operands], x, y)
        else:
            for index, (argument, operand) in enumerate(zip(operation.arguments, operands)):
                if isinstance(operand, AbsentOperand):
                    name = argument.parameter_name or str(index + 1)
                    raise CompileError(
                        f"{operation.target.name}() argument {name!r} is absent; "
                        "supply a real operand or explicitly use grouped materialization (__inline__=False)"
                    )
            result = lower_extension_call(context, operation,
                                          [require_output(context.group, v, context="extension input") for v in operands], x, y)
    else:
        raise InternalCompilerError(f"Internal error: unsupported Call IR target kind {operation.target.kind}")
    _store_call_results(materialized, operation, cast(_BackendResult, result))

def _execute_operation(
    context: BlenderIRLoweringContext,
    operation: IROperation,
    materialized: dict[int, BackendOperand],
    base_depth: int,
    runtime_bindings: Mapping[BindingId, BackendOperand] | None = None,
) -> None:
    """Dispatch one ordered IR operation to its Blender realization helper."""
    runtime_bindings = context.runtime_bindings if runtime_bindings is None else runtime_bindings
    effective_depth = base_depth + operation.depth
    x, y = _position(effective_depth)
    x += context.layout_origin[0]
    y += context.layout_origin[1]

    if isinstance(operation, IRLiteral):
        _lower_literal(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRBinding):
        _lower_binding(context, operation, materialized, runtime_bindings)
        return
    if isinstance(operation, IRUnary):
        _lower_unary(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRBinary):
        _lower_binary(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRBoolBinary):
        _lower_bool_binary(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRCompare):
        _lower_compare(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRConditional):
        _lower_conditional(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRVectorLiteral):
        _lower_vector_literal(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRClassConstruct):
        result = construct_class(context.group, operation.layout,
                                 [_materialized_value(materialized, value) for value in operation.operands], x, y)
        _store_result(materialized, operation.result, result)
        return
    if isinstance(operation, IRClassStore):
        result = store_class_field(context.group, operation, _materialized_value(materialized, operation.value),
                                   _materialized_value(materialized, operation.item), x, y)
        _store_result(materialized, operation.result, result)
        return
    if isinstance(operation, IRClassField):
        result = read_class_field(context.group, operation.layout, _materialized_value(materialized, operation.value),
                                  operation.name, cast("dict[tuple[int, ClassType], dict[str, NodeSocket]]", context.class_projections), x, y)
        _store_result(materialized, operation.result, result)
        return
    if isinstance(operation, IRObjectProperty):
        _lower_object_property(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRVectorComponent):
        _lower_vector_component(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRCall):
        _lower_call(context, operation, materialized, x, y)
        return
    if isinstance(operation, IRContextRead):
        value = cast(MutableMapping[GroupContextSlot, Value | AbsentOperand], context.group_context_values).get(operation.slot)
        if not isinstance(value, (Value, AbsentOperand)):
            raise InternalCompilerError(f"Internal error: unavailable backend group context {operation.slot.value}")
        _store_result(materialized, operation.result, value)
        return
    if isinstance(operation, IRContextWrite):
        value = _materialized_value(materialized, operation.value)
        cast(MutableMapping[GroupContextSlot, Value | AbsentOperand], context.group_context_values)[operation.slot] = materialize_if_present(context.group, value, context="group context")
        return
    raise InternalCompilerError(f"Internal error: unsupported Semantic IR operation {type(operation).__name__}")



def _lower_program_materialized(
    context: BlenderIRLoweringContext,
    program: IRProgram,
    runtime_bindings: Mapping[BindingId, BackendOperand],
    base_depth: int,
) -> dict[int, BackendOperand]:
    """Execute one expression program once and return its program-local materializations."""
    materialized: dict[int, BackendOperand] = {}
    for operation in program.operations:
        _execute_operation(context, operation, materialized, base_depth, runtime_bindings)
    return materialized


def _lower_program_result(
    context: BlenderIRLoweringContext,
    program: IRProgram,
    runtime_bindings: Mapping[BindingId, BackendOperand],
    base_depth: int,
) -> BackendOperand:
    """Execute one scalar expression program against an explicit body runtime map."""
    materialized = _lower_program_materialized(context, program, runtime_bindings, base_depth)
    return _materialized_value(materialized, cast(IRValue, program.result))


def _require_body_value_type(value: BackendOperand, expected_type: RuntimeType) -> BackendOperand:
    """Reject impossible backend/body semantic type mismatches before publication."""
    if not isinstance(value, BackendOperand):
        raise InternalCompilerError("Internal error: IRBody expression did not produce a backend operand")
    if value.typ != expected_type:
        raise InternalCompilerError(
            f"Internal error: IRBody backend type {value.typ} does not match semantic type {expected_type}"
        )
    return value


@dataclass(frozen=True)
class BodyLoweringResult:
    """Return body outputs plus the final backend binding map for recursive control flow."""

    explicit_outputs: tuple[tuple[str, BackendOperand], ...]
    auto_output: tuple[str, BackendOperand] | None
    runtime_bindings: Mapping[BindingId, BackendOperand]
    group_context_values: Mapping[GroupContextSlot, BackendOperand]

    def __post_init__(self) -> None:
        """Freeze detached backend binding and contextual-state snapshots."""
        object.__setattr__(self, "runtime_bindings", MappingProxyType(dict(self.runtime_bindings)))
        object.__setattr__(self, "group_context_values", MappingProxyType(dict(self.group_context_values)))


class _BodyLowerer:
    """Own detached bindings, output selection and layout state for one physical body invocation."""

    def __init__(
        self,
        context: BlenderIRLoweringContext,
        body: IRBody,
        runtime_bindings: Mapping[BindingId, BackendOperand],
        base_depth: int,
        *,
        repeat_origin: tuple[float, float] | None,
        control_depth: int,
        legacy_index_override: int | None,
    ) -> None:
        """Capture one body invocation and copy its incoming binding map once."""
        self.context = context
        self.body = body
        self.base_depth = base_depth
        self.repeat_origin = repeat_origin
        self.control_depth = control_depth
        self.legacy_index_override = legacy_index_override
        self.runtime_bindings = dict(runtime_bindings)
        self.explicit_outputs: list[tuple[str, BackendOperand]] = []
        self.auto_output: tuple[str, BackendOperand] | None = None

    def _input(self, statement: IRInputDeclaration) -> None:
        """Validate a prebound input and retain its optional auto-output name."""
        value = self.runtime_bindings.get(statement.target_binding_id)
        if not isinstance(value, BackendOperand) or value.typ != statement.typ:
            raise InternalCompilerError("Internal error: missing or incompatible prebound input")
        if statement.target_name is not None:
            self.auto_output = (statement.target_name, value)

    def _assign(self, statement: IRAssign) -> None:
        """Lower one assignment and preserve intentional named Vector producer identity."""
        value = _require_body_value_type(
            _lower_program_result(self.context, statement.value, self.runtime_bindings, self.base_depth),
            cast(IRValue, statement.value.result).typ,
        )
        if isinstance(value, DeferredConstant) and named_vector_requires_output(statement.value):
            # A named Vector constructor is an intentional source identity (#50).
            value = require_output(self.context.group, value, context="named Vector")
        self.runtime_bindings[statement.binding_id] = value
        self.auto_output = (statement.source_name, value)

    def _bind_leaves(self, statement: IRBindLeaves) -> None:
        """Bind materialized leaves in source order and clear automatic output selection."""
        materialized = _lower_program_materialized(self.context, statement.value, self.runtime_bindings, self.base_depth)
        for binding in statement.bindings:
            value = _require_body_value_type(_materialized_value(materialized, binding.source), binding.typ)
            self.runtime_bindings[binding.destination] = value
        self.auto_output = None

    def _discard(self, statement: IRDiscardExpression) -> None:
        """Lower a dependency-only expression before clearing automatic output selection."""
        _lower_program_materialized(self.context, statement.value, self.runtime_bindings, self.base_depth)
        self.auto_output = None

    def _output(self, statement: IROutput) -> None:
        """Append one explicit output after validating its physical semantic type."""
        value = _require_body_value_type(
            _lower_program_result(self.context, statement.value, self.runtime_bindings, self.base_depth),
            cast(IRValue, statement.value.result).typ,
        )
        self.explicit_outputs.append((statement.name, value))
        self.auto_output = None

    def _final(self, statement: IRFinalExpression) -> None:
        """Select the final expression as the automatic output."""
        value = _require_body_value_type(
            _lower_program_result(self.context, statement.value, self.runtime_bindings, self.base_depth),
            cast(IRValue, statement.value.result).typ,
        )
        self.auto_output = ("out", value)

    def _merge_if_bindings(
        self,
        statement: IRIf,
        condition: BackendOperand,
        true_result: BodyLoweringResult,
        false_result: BodyLoweringResult,
        switch_x: float,
        switch_y: float,
    ) -> None:
        """Merge validated branch values into the parent binding map at the captured switch position."""
        for merge in statement.merges:
            try:
                true_value = true_result.runtime_bindings[merge.binding_id]
                false_value = false_result.runtime_bindings[merge.binding_id]
            except KeyError as exc:
                raise InternalCompilerError("Internal error: IRIf merge binding missing from branch backend state") from exc
            if true_value.typ != merge.typ or false_value.typ != merge.typ:
                raise InternalCompilerError("Internal error: IRIf backend merge type does not match semantic contract")
            merged = _switch(
                self.context.group,
                condition,
                false_value,
                true_value,
                switch_x,
                switch_y,
            )
            self.runtime_bindings[merge.binding_id] = merged
            self.auto_output = (merge.source_name, merged)

    def _if(self, statement: IRIf) -> None:
        """Lower both branch copies with the original control depth before merging their values."""
        condition = _require_body_value_type(
            _lower_program_result(self.context, statement.condition, self.runtime_bindings, self.base_depth),
            TYPE_BOOL,
        )
        branch_kwargs: _BranchLayout = {
            "repeat_origin": self.repeat_origin,
            "control_depth": self.control_depth + 1 if self.repeat_origin is not None else self.control_depth,
            "legacy_index_override": self.layout_index if self.repeat_origin is None else None,
        }
        true_result = _lower_body_internal(
            self.context, statement.true_body, dict(self.runtime_bindings), self.base_depth + 1, **branch_kwargs
        )
        false_result = _lower_body_internal(
            self.context, statement.false_body, dict(self.runtime_bindings), self.base_depth + 1, **branch_kwargs
        )
        if self.repeat_origin is None:
            switch_x = 360 + self.layout_index * 160
            switch_y = -220 - self.layout_index * 70
        else:
            switch_x = self.repeat_origin[0] + 680 + self.control_depth * 120
            switch_y = self.repeat_origin[1] - 220
        switch_x += self.context.layout_origin[0]
        switch_y += self.context.layout_origin[1]
        self._merge_if_bindings(statement, condition, true_result, false_result, switch_x, switch_y)

    def _repeat_position(self) -> tuple[float, float]:
        """Compute Repeat coordinates from the captured parent origin and control depth."""
        if self.repeat_origin is None:
            repeat_x = 300 + self.layout_index * 160
            repeat_y = -380 - self.layout_index * 70
        else:
            repeat_x = self.repeat_origin[0] + 360 + self.control_depth * 180
            repeat_y = self.repeat_origin[1] - 500 - self.control_depth * 280
        repeat_x += self.context.layout_origin[0]
        repeat_y += self.context.layout_origin[1]
        return repeat_x, repeat_y

    def _repeat_entry(self, statement: IRRepeat, ri: GeometryNodeRepeatInput) -> None:
        """Validate and deliver Repeat entry values before constructing body bindings."""
        for state in statement.states:
            try:
                initial = self.runtime_bindings[state.binding_id]
            except KeyError as exc:
                raise InternalCompilerError(f"Internal error: missing Repeat entry state {state.source_name!r}") from exc
            if initial.typ != state.typ:
                raise InternalCompilerError("Internal error: Repeat backend entry type does not match semantic input type")
            initial = materialize_if_present(self.context.group, initial, context="Repeat entry state")
            deliver_input(self.context.group, _socket_by_name(node_inputs(ri), state.source_name), initial, context="Repeat entry state")

    def _repeat_bindings(self, statement: IRRepeat, ri: GeometryNodeRepeatInput) -> dict[BindingId, BackendOperand]:
        """Copy parent bindings and replace only the declared Repeat state and iteration slots."""
        body_bindings = dict(self.runtime_bindings)
        for state in statement.states:
            body_bindings[state.binding_id] = Value(_socket_by_name(node_outputs(ri), state.source_name), state.typ)
        body_bindings[statement.iteration_binding_id] = Value(node_outputs(ri)[0], TYPE_INT)
        return body_bindings

    def _repeat_exit(self, statement: IRRepeat, ro: GeometryNodeRepeatOutput, body_result: BodyLoweringResult) -> None:
        """Deliver Repeat exit values and publish only states admitted to the parent."""
        for state in statement.states:
            try:
                final_value = body_result.runtime_bindings[state.binding_id]
            except KeyError as exc:
                raise InternalCompilerError(f"Internal error: missing Repeat exit state {state.source_name!r}") from exc
            if final_value.typ != state.typ:
                raise InternalCompilerError("Internal error: Repeat backend exit type violates semantic state contract")
            final_value = materialize_if_present(self.context.group, final_value, context="Repeat exit state")
            deliver_input(self.context.group, _socket_by_name(node_inputs(ro), state.source_name), final_value, context="Repeat exit state")
            output_value = Value(_socket_by_name(node_outputs(ro), state.source_name), state.typ)
            if state.publish_to_parent:
                self.runtime_bindings[state.binding_id] = output_value
                self.auto_output = (state.source_name, output_value)

    def _repeat(self, statement: IRRepeat) -> None:
        """Lower the Repeat zone with unchanged entry, recursive body and exit publication order."""
        iterations = _require_body_value_type(
            _lower_program_result(self.context, statement.iterations, self.runtime_bindings, self.base_depth),
            TYPE_INT,
        )
        state_specs = tuple((state.typ, state.source_name) for state in statement.states)
        repeat_x, repeat_y = self._repeat_position()
        ri, ro = _create_repeat_zone(
            self.context.group,
            state_specs,
            statement.iteration_name,
            repeat_x,
            repeat_y,
        )
        iterations = materialize_if_present(self.context.group, iterations, context="Repeat iterations")
        deliver_input(self.context.group, node_inputs(ri)[0], iterations, context="Repeat iterations")
        self._repeat_entry(statement, ri)
        body_bindings = self._repeat_bindings(statement, ri)
        body_result = _lower_body_internal(
            self.context,
            statement.body,
            body_bindings,
            self.base_depth + 1,
            repeat_origin=(repeat_x, repeat_y),
            control_depth=0,
        )
        self._repeat_exit(statement, ro, body_result)

    def _statement(self, statement: IRBodyStatement) -> None:
        """Dispatch one validated IR statement without changing statement-family precedence."""
        if isinstance(statement, IRInputDeclaration):
            return self._input(statement)
        if isinstance(statement, IRAssign):
            return self._assign(statement)
        if isinstance(statement, IRBindLeaves):
            return self._bind_leaves(statement)
        if isinstance(statement, IRDiscardExpression):
            return self._discard(statement)
        if isinstance(statement, IROutput):
            return self._output(statement)
        if isinstance(statement, IRFinalExpression):
            return self._final(statement)
        if isinstance(statement, IRPanelDeclaration):
            self.auto_output = None
            return
        if isinstance(statement, IRIf):
            return self._if(statement)
        if isinstance(statement, IRRepeat):
            return self._repeat(statement)
        raise InternalCompilerError(f"Internal error: unsupported IRBody statement {type(statement).__name__}")

    def lower(self) -> BodyLoweringResult:
        """Lower source-ordered statements and freeze the final body output and binding snapshots."""
        for index, statement in enumerate(self.body.statements):
            self.layout_index = index if self.legacy_index_override is None else self.legacy_index_override
            self._statement(statement)
        return BodyLoweringResult(
            tuple(self.explicit_outputs),
            self.auto_output,
            self.runtime_bindings,
            cast(MutableMapping[GroupContextSlot, Value | AbsentOperand], self.context.group_context_values),
        )


def _lower_body_internal(
    context: BlenderIRLoweringContext,
    body: IRBody,
    runtime_bindings: Mapping[BindingId, BackendOperand],
    base_depth: int,
    *,
    repeat_origin: tuple[float, float] | None = None,
    control_depth: int = 0,
    legacy_index_override: int | None = None,
) -> BodyLoweringResult:
    """Recursively lower one validated structured IRBody against a detached binding map."""
    return _BodyLowerer(
        context, body, runtime_bindings, base_depth, repeat_origin=repeat_origin,
        control_depth=control_depth, legacy_index_override=legacy_index_override,
    ).lower()


def lower_body(
    context: BlenderIRLoweringContext,
    body: IRBody,
    initial_runtime_bindings: Mapping[BindingId, BackendOperand],
    base_depth: int = 1,
    *,
    physical_outputs: bool = True,
) -> BodyLoweringResult:
    """Lower one body; expose physical outputs for group assembly boundaries."""
    if not isinstance(body, IRBody):
        raise TypeError("body must be an IRBody")
    result = _lower_body_internal(context, body, initial_runtime_bindings, base_depth)
    if not physical_outputs:
        return result
    outputs = tuple(
        (name, materialize_if_present(context.group, value, context="Group Output", allow_native_conversion=True))
        for name, value in result.explicit_outputs
    )
    auto = None
    if result.auto_output is not None:
        name, value = result.auto_output
        auto = (name, materialize_if_present(context.group, value, context="Group auto output", allow_native_conversion=True))
    return BodyLoweringResult(outputs, auto, result.runtime_bindings, result.group_context_values)


def _materialize_program_result(materialized: dict[int, BackendOperand], result: IRResult) -> _ExpressionResult:
    """Reconstruct one IR expression result using ordinary Python structure."""
    if isinstance(result, IRArray):
        return [_materialize_program_result(materialized, item) for item in result.items]
    if isinstance(result, IRTuple):
        return tuple(_materialized_value(materialized, item) for item in result.items)
    if isinstance(result, IRNamedOutputs):
        return {name: _materialized_value(materialized, item) for name, item in result.items}
    return _materialized_value(materialized, result)

def lower_expression(context: BlenderIRLoweringContext, program: IRProgram, base_depth: int = 0) -> _ExpressionResult:
    """Execute one ordered Semantic IR program through an explicit Blender context."""
    materialized: dict[int, BackendOperand] = {}
    for operation in program.operations:
        _execute_operation(context, operation, materialized, base_depth)

    return _materialize_program_result(materialized, program.result)


__all__ = ["BlenderIRLoweringContext", "BodyLoweringResult", "lower_expression", "lower_body"]
