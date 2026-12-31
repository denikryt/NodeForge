"""Name ownership and lexical binding operations on active body state."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Mapping, cast

from ...core.compiler_identities import BindingId
from ...core.errors import InternalCompilerError
from ...core.nf_types import NFType
from ..compile_time import CompileTimeState
from ..constants import TYPE_OBJECT
from ..consteval import ConstEvalUnavailable, _const_eval
from ..ir import IRBindLeaves, IRBinding, IRLeafBinding, IRLiteral, IRProgram, IRValue
from ...core.value_defaults import normalize_float_constant, normalize_int_constant
from ..residualization import CompileTimeEffect, CompileTimeAppendExpression, CompileTimeBindExpression, CompileTimeForEffect
from ..runtime_bindings import RuntimeBindingSymbol, validate_runtime_binding_target
from ..values import (
    NamedOutputsResultShape, ObjectInfoState, ObjectSemanticId, RuntimeResultShape,
    StructuralArrayId, StructuralArrayRef, StructuralBindingKind, StructuralBindingSymbol,
    StructuralLeafBinding, StructuralRuntimeLeaf, TupleResultShape,
)
from .state import _BodySemanticState


def bind_compile_time_name(
    active: _BodySemanticState,
    active_compile_time: CompileTimeState,
    name: str,
    value,
) -> None:
    """Publish one compile-time-owned rebind after clearing stale body ownership."""
    clear_nonbuilder_name_ownership(active, name)
    active_compile_time.bind(name, value)


def _replay_compile_time_loop(
    effect: CompileTimeForEffect, active: _BodySemanticState, active_compile_time: CompileTimeState,
) -> None:
    """Replay erased iterations and restore the outer lexical target even on failure."""
    had_old_target = active_compile_time.contains(effect.target)
    old_target = active_compile_time.get(effect.target)
    old_extension = active.extension_bindings.pop(effect.target, None)
    try:
        try:
            iterable = _const_eval(effect.iterable_expression, active_compile_time.values)
        except ConstEvalUnavailable as exc:
            raise InternalCompilerError(
                "Internal error: erased compile-time loop iterable became unavailable during replay"
            ) from exc
        iterator = iter(cast(Iterable[object], iterable))
        for effects in effect.iteration_effects:
            try:
                item = next(iterator)
            except StopIteration as exc:
                raise InternalCompilerError(
                    "Internal error: erased compile-time loop replay produced fewer iterations than preprocessing"
                ) from exc
            active_compile_time.bind(effect.target, item)
            replay_compile_time_effects(effects, active, active_compile_time)
        try:
            next(iterator)
        except StopIteration:
            pass
        else:
            raise InternalCompilerError(
                "Internal error: erased compile-time loop replay produced more iterations than preprocessing"
            )
    finally:
        if had_old_target:
            active_compile_time.bind(effect.target, old_target)
        else:
            active_compile_time.discard(effect.target)
        if old_extension is not None:
            active.extension_bindings[effect.target] = old_extension


def replay_compile_time_effect(
    effect: CompileTimeEffect, active: _BodySemanticState, active_compile_time: CompileTimeState
) -> None:
    """Replay one erased preprocessing action against source-ordered CT and body ownership state."""
    if isinstance(effect, CompileTimeBindExpression):
        try:
            value = _const_eval(effect.expression, active_compile_time.values)
        except ConstEvalUnavailable as exc:
            raise InternalCompilerError("Internal error: erased compile-time assignment became unavailable during replay") from exc
        bind_compile_time_name(active, active_compile_time, effect.name, value)
        return
    if isinstance(effect, CompileTimeForEffect):
        _replay_compile_time_loop(effect, active, active_compile_time)
        return
    if isinstance(effect, CompileTimeAppendExpression):
        target = active_compile_time.get(effect.name)
        if not isinstance(target, list):
            raise InternalCompilerError("Internal error: erased compile-time append lost its list target during replay")
        try:
            value = _const_eval(effect.expression, active_compile_time.values)
        except ConstEvalUnavailable as exc:
            raise InternalCompilerError("Internal error: erased compile-time append became unavailable during replay") from exc
        target.append(value)
        return
    raise TypeError(f"unsupported compile-time preprocessing effect: {type(effect).__name__}")


def replay_compile_time_effects(
    effects, active: _BodySemanticState, active_compile_time: CompileTimeState
) -> None:
    """Replay one ordered erased-effect batch without replacing the active CT/body state."""
    for effect in effects:
        replay_compile_time_effect(effect, active, active_compile_time)


def clear_binding_object(active: _BodySemanticState, binding_id: BindingId) -> None:
    """Remove Object provenance for a retired runtime binding."""
    active.object_ids_by_binding.pop(binding_id, None)


def clear_nonbuilder_name_ownership(active: _BodySemanticState, name: str) -> None:
    """Remove non-builder semantic ownership for one source name."""
    runtime = active.runtime_bindings.pop(name, None)
    if runtime is not None:
        clear_binding_object(active, runtime.binding_id)
        active.interface_input_origins.pop(runtime.binding_id, None)
    structural = active.structural_bindings.pop(name, None)
    if structural is not None:
        for leaf in structural.leaves:
            clear_binding_object(active, leaf.binding_id)
    active.array_bindings.pop(name, None)
    active.extension_bindings.pop(name, None)


def bind_runtime(active: _BodySemanticState, name: str, shape: RuntimeResultShape, *, changed=True) -> RuntimeBindingSymbol:
    """Publish a runtime binding while removing stale ownership."""
    current = active.runtime_bindings.get(name)
    binding_id = current.binding_id if current is not None else active.identities.reserve_ordinary(name)
    active.array_bindings.pop(name, None)
    active.extension_bindings.pop(name, None)
    old_structural = active.structural_bindings.pop(name, None)
    if old_structural is not None:
        for leaf in old_structural.leaves:
            clear_binding_object(active, leaf.binding_id)
    symbol = RuntimeBindingSymbol(binding_id, shape.typ)
    active.runtime_bindings[name] = symbol
    clear_binding_object(active, binding_id)
    active.interface_input_origins.pop(binding_id, None)
    if shape.typ is TYPE_OBJECT:
        active.object_ids_by_binding[binding_id] = shape.object_id
    if changed:
        active.changed_runtime_ids.add(binding_id)
    return symbol


def bind_input(active: _BodySemanticState, name: str, typ) -> RuntimeBindingSymbol:
    """Allocate Object metadata if needed and publish an input binding."""
    object_id = None
    if typ is TYPE_OBJECT:
        object_id = active.identities.allocate_object_id()
        active.object_states[object_id] = ObjectInfoState()
    return bind_runtime(active, name, RuntimeResultShape(typ, object_id), changed=True)


def bind_structural(active: _BodySemanticState, name: str, shape) -> StructuralBindingSymbol:
    """Publish structural leaves in stable reserved binding slots."""
    active.array_bindings.pop(name, None)
    active.extension_bindings.pop(name, None)
    runtime = active.runtime_bindings.pop(name, None)
    if runtime is not None:
        clear_binding_object(active, runtime.binding_id)
        active.interface_input_origins.pop(runtime.binding_id, None)
    previous = active.structural_bindings.get(name)
    previous_by_key = {} if previous is None else {leaf.projection_key: leaf for leaf in previous.leaves}
    if isinstance(shape, TupleResultShape):
        kind = StructuralBindingKind.TUPLE
        keyed_shapes = [(('index', index), item) for index, item in enumerate(shape.items)]
    elif isinstance(shape, NamedOutputsResultShape):
        kind = StructuralBindingKind.NAMED_OUTPUTS
        keyed_shapes = [(('name', item_name), item_shape) for item_name, item_shape in shape.items]
    else:
        raise TypeError("fixed structural binding requires tuple or named-output shape")
    leaves = []
    active_ids = set()
    for projection_key, leaf_shape in keyed_shapes:
        previous_leaf = previous_by_key.get(projection_key)
        binding_id = previous_leaf.binding_id if previous_leaf is not None else active.identities.reserve_structural(name, projection_key)
        active_ids.add(binding_id)
        clear_binding_object(active, binding_id)
        if leaf_shape.typ is TYPE_OBJECT:
            active.object_ids_by_binding[binding_id] = leaf_shape.object_id
        leaves.append(StructuralLeafBinding(projection_key, binding_id, leaf_shape.typ))
    if previous is not None:
        for leaf in previous.leaves:
            if leaf.binding_id not in active_ids:
                clear_binding_object(active, leaf.binding_id)
    symbol = StructuralBindingSymbol(kind, tuple(leaves))
    active.structural_bindings[name] = symbol
    return symbol


def _clear_name_runtime_structural(active: _BodySemanticState, name: str) -> None:
    """Deactivate runtime/fixed-structural/extension ownership before another category publishes."""
    active.extension_bindings.pop(name, None)
    runtime = active.runtime_bindings.pop(name, None)
    if runtime is not None:
        clear_binding_object(active, runtime.binding_id)
        active.interface_input_origins.pop(runtime.binding_id, None)
    structural = active.structural_bindings.pop(name, None)
    if structural is not None:
        for leaf in structural.leaves:
            clear_binding_object(active, leaf.binding_id)


def bind_array_alias(active: _BodySemanticState, name: str, array_id: StructuralArrayId) -> None:
    """Bind one source name to an existing body-owned structural-array identity."""
    if array_id not in active.array_states:
        raise InternalCompilerError("Internal error: structural array alias references missing state")
    _clear_name_runtime_structural(active, name)
    active.array_bindings[name] = array_id


def snapshot_lexical_name(active: _BodySemanticState, active_compile_time: CompileTimeState, name: str):
    """Capture one loop-target name across all frontend ownership domains."""
    runtime = active.runtime_bindings.get(name)
    structural = active.structural_bindings.get(name)
    binding_ids = []
    if runtime is not None:
        binding_ids.append(runtime.binding_id)
    if structural is not None:
        binding_ids.extend(leaf.binding_id for leaf in structural.leaves)
    object_bindings = {
        binding_id: active.object_ids_by_binding[binding_id]
        for binding_id in binding_ids
        if binding_id in active.object_ids_by_binding
    }
    runtime_origin = (
        active.interface_input_origins.get(runtime.binding_id)
        if runtime is not None
        else None
    )
    return (
        runtime,
        structural,
        active.array_bindings.get(name),
        active.extension_bindings.get(name),
        active_compile_time.contains(name),
        active_compile_time.get(name),
        object_bindings,
        runtime_origin,
    )


def restore_lexical_name(active: _BodySemanticState, active_compile_time: CompileTimeState, name: str, snapshot) -> None:
    """Restore one loop-target name without disturbing non-target loop mutations."""
    runtime, structural, array_id, extension_binding, had_const, const_value, object_bindings, runtime_origin = snapshot
    current_runtime = active.runtime_bindings.get(name)
    if current_runtime is not None:
        active.interface_input_origins.pop(current_runtime.binding_id, None)
    active.runtime_bindings.pop(name, None)
    active.structural_bindings.pop(name, None)
    active.array_bindings.pop(name, None)
    active.extension_bindings.pop(name, None)
    if runtime is not None:
        active.runtime_bindings[name] = runtime
        if runtime_origin is not None:
            active.interface_input_origins[runtime.binding_id] = runtime_origin
        else:
            active.interface_input_origins.pop(runtime.binding_id, None)
    elif structural is not None:
        active.structural_bindings[name] = structural
    elif array_id is not None:
        active.array_bindings[name] = array_id
    elif extension_binding is not None:
        active.extension_bindings[name] = extension_binding
    active.object_ids_by_binding.update(object_bindings)
    if had_const:
        active_compile_time.bind(name, const_value)
    else:
        active_compile_time.discard(name)


def _bind_loop_runtime_leaf(
    active: _BodySemanticState, active_compile_time: CompileTimeState, name: str, item: StructuralRuntimeLeaf,
    temp_binding_id: BindingId,
) -> IRBindLeaves:
    """Bind one runtime structural leaf to a lexical loop-target slot without Blender work."""
    _clear_name_runtime_structural(active, name)
    active.array_bindings.pop(name, None)
    active_compile_time.discard(name)
    active.runtime_bindings[name] = RuntimeBindingSymbol(temp_binding_id, item.typ)
    source_origin = active.interface_input_origins.get(item.binding_id)
    if source_origin is not None:
        active.interface_input_origins[temp_binding_id] = source_origin
    else:
        active.interface_input_origins.pop(temp_binding_id, None)
    clear_binding_object(active, temp_binding_id)
    if item.typ is TYPE_OBJECT:
        object_id = active.object_ids_by_binding.get(item.binding_id)
        if not isinstance(object_id, ObjectSemanticId):
            raise InternalCompilerError("Internal error: Object array loop item has no ObjectSemanticId")
        active.object_ids_by_binding[temp_binding_id] = object_id
    source = IRValue(0, item.typ)
    program = IRProgram((IRBinding(source, 0, item.binding_id),), source)
    return IRBindLeaves(program, (IRLeafBinding(source, temp_binding_id, item.typ),))


def _bind_loop_literal(
    active: _BodySemanticState, active_compile_time: CompileTimeState, name: str,
    item: bool | int | float | str, temp_binding_id: BindingId,
) -> IRBindLeaves:
    """Materialize one builder-loop literal through the canonical scalar literal contract."""
    # Builder-loop literal materialization follows the canonical numeric literal
    # contract while preserving the existing node-emission behavior of this narrow path.
    if type(item) is bool:
        typ = NFType.BOOL
        literal = item
    elif type(item) is int:
        typ = NFType.INT
        literal = normalize_int_constant(item)
    elif type(item) is float:
        typ = NFType.FLOAT
        literal = normalize_float_constant(item)
    else:
        typ = NFType.STRING
        literal = item
    _clear_name_runtime_structural(active, name)
    active.array_bindings.pop(name, None)
    active_compile_time.discard(name)
    active.runtime_bindings[name] = RuntimeBindingSymbol(temp_binding_id, typ)
    clear_binding_object(active, temp_binding_id)
    result = IRValue(0, typ)
    program = IRProgram((IRLiteral(result, 0, literal),), result)
    return IRBindLeaves(program, (IRLeafBinding(result, temp_binding_id, typ),))


def bind_loop_item(
    active: _BodySemanticState,
    active_compile_time: CompileTimeState,
    name: str,
    item: object,
    temp_binding_id: BindingId,
    *,
    reserved_name_labels: Mapping[str, str],
    materialize_literal: bool = False,
) -> IRBindLeaves | None:
    """Bind one compile-time/structural iteration item and return optional runtime publication IR."""
    validate_runtime_binding_target(
        name, reserved_name_labels, temporary_loop_target=True,
    )
    if materialize_literal and isinstance(item, (bool, int, float, str)):
        return _bind_loop_literal(active, active_compile_time, name, item, temp_binding_id)
    if isinstance(item, StructuralRuntimeLeaf):
        return _bind_loop_runtime_leaf(active, active_compile_time, name, item, temp_binding_id)
    if isinstance(item, StructuralBindingSymbol):
        active.runtime_bindings.pop(name, None)
        active.array_bindings.pop(name, None)
        active.extension_bindings.pop(name, None)
        active.structural_bindings[name] = item
        active_compile_time.discard(name)
        return None
    if isinstance(item, StructuralArrayRef):
        active_compile_time.discard(name)
        bind_array_alias(active, name, item.array_id)
        return None
    active.runtime_bindings.pop(name, None)
    active.structural_bindings.pop(name, None)
    active.array_bindings.pop(name, None)
    active.extension_bindings.pop(name, None)
    active_compile_time.bind(name, item)
    return None
