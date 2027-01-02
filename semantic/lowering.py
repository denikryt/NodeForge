"""Pure Python emission of value-based Semantic IR from analyzed AST facts."""

from __future__ import annotations

import ast

from ..core.compiler_identities import BindingId
from .constants import TYPE_BOOL, TYPE_OBJECT
from ..core.class_types import RuntimeType
from .call_resolution import (
    CallableKind,
    ContextReadCallResult,
    NamedOutputsCallResult,
    ProjectedCallResult,
    RuntimeCallResult,
    TupleCallResult,
)
from ..core.errors import CompileError, InternalCompilerError
from .analysis import ExpressionAnalysis, SemanticConstant
from .consteval import _const_eval, is_negative_numeric_literal
from .values import (
    RuntimeResultShape,
    StructuralArrayId,
    StructuralArrayRef,
    StructuralBindingKind,
    StructuralBindingSymbol,
    StructuralRuntimeLeaf,
)
from .ir import (
    IRArray,
    IRCall,
    IRCallArgument,
    IRCallOperandRef,
    IRStaticCallArgument,
    IRCallableKind,
    IRCallableTarget,
    IRBinary,
    IRBinding,
    IRBoolBinary,
    IRCompare,
    IRConditional,
    IRContextRead,
    IRContextWrite,
    IRLiteral,
    IRNamedOutputs,
    IRObjectProperty, IRClassConstruct, IRClassField, IRClassStore,
    IRProgram,
    IRRawNodeOutputMode,
    IRTuple,
    IRUnary,
    IRValue,
    IRVectorComponent,
    IRVectorLiteral,
    validate_extension_ir_state,
)
from ..core.extension_values import ExtensionDependencySlot, ExtensionValue


def _detach_extension_state(value, runtime_operands):
    """Replace frontend dependency slots with tagged IR operand references after actual-type verification."""
    if isinstance(value, ExtensionDependencySlot):
        if value.dependency_index >= len(runtime_operands):
            raise InternalCompilerError("Internal error: extension dependency slot is out of range")
        operand_meta = runtime_operands[value.dependency_index]
        if value.typ != operand_meta.typ:
            raise InternalCompilerError("Internal error: extension dependency slot actual type changed before IR detachment")
        return IRCallOperandRef(value.dependency_index)
    if isinstance(value, ExtensionValue):
        return ExtensionValue(value.type_id, _detach_extension_state(value.storage, runtime_operands))
    if isinstance(value, tuple):
        return tuple(_detach_extension_state(item, runtime_operands) for item in value)
    return value


class _IRBuilder:
    """Allocate program-local values and append operations in semantic order."""

    def __init__(self):
        self._next_value_id = 0
        self._operations = []

    def new_value(self, typ: RuntimeType):
        """Allocate the next deterministic value identity for *typ*."""
        if not isinstance(typ, RuntimeType):
            raise TypeError("typ must be an NFType")
        value = IRValue(self._next_value_id, typ)
        self._next_value_id += 1
        return value

    def emit(self, operation):
        """Append one operation after all of its dependencies have been emitted."""
        self._operations.append(operation)
        return operation.result

    def emit_operation(self, operation):
        """Append an operation whose public result is structural or multi-valued."""
        self._operations.append(operation)

    def finish(self, result):
        """Freeze the emitted operations and final result into one IR program."""
        return IRProgram(tuple(self._operations), result)


def lower_analyzed_expression(expr, analysis, *, dependency_sources=None, accepted_nodes=None):
    """Emit one ordered IRProgram from analyzed facts or selected runtime dependency roots."""
    if not isinstance(analysis, ExpressionAnalysis) or analysis.root is not expr:
        raise InternalCompilerError("Internal error: invalid Semantic IR expression analysis")

    builder = _IRBuilder()

    def fact(node):
        try:
            return analysis.facts[node]
        except KeyError as exc:
            raise InternalCompilerError(
                f"Internal error: missing semantic fact for {type(node).__name__}"
            ) from exc

    def runtime_type(node_fact):
        shape = node_fact.result_shape
        if not isinstance(shape, RuntimeResultShape):
            raise InternalCompilerError("Internal error: runtime IR operation received an array result")
        return shape.typ

    def emit_constant(constant: SemanticConstant, depth):
        """Emit one detached semantic constant recursively at a fixed expression depth."""
        if constant.kind == "scalar":
            result = builder.new_value(constant.typ)
            return builder.emit(IRLiteral(result, depth, constant.value))
        if constant.kind == "vector":
            result = builder.new_value(constant.typ)
            return builder.emit(IRVectorLiteral(result, depth, constant.value))
        if constant.kind == "array":
            return IRArray(tuple(emit_constant(item, depth) for item in constant.items))
        raise CompileError("Unsupported compile-time value in runtime expression")

    def emit_structural_binding(structural, depth):
        """Emit one fixed structural binding from persistent BindingId leaves."""
        emitted = []
        for leaf in structural.leaves:
            result = builder.new_value(leaf.typ)
            emitted.append(builder.emit(IRBinding(result, depth, leaf.binding_id)))
        if structural.kind is StructuralBindingKind.TUPLE:
            return IRTuple(tuple(emitted))
        return IRNamedOutputs(
            tuple((leaf.projection_key[1], value) for leaf, value in zip(structural.leaves, emitted))
        )

    def emit_structural_array(array_id: StructuralArrayId, depth, active=frozenset()):
        """Reconstruct one stored structural array from the immutable expression snapshot."""
        if array_id in active:
            raise CompileError("recursive structural arrays are not supported")
        state = analysis.structural_arrays.states.get(array_id)
        if state is None:
            raise InternalCompilerError("Internal error: structural array lowering references missing state")
        items = []
        next_active = active | frozenset({array_id})
        for item in state.items:
            if isinstance(item, StructuralRuntimeLeaf):
                result = builder.new_value(item.typ)
                items.append(builder.emit(IRBinding(result, depth, item.binding_id)))
            elif isinstance(item, StructuralBindingSymbol):
                items.append(emit_structural_binding(item, depth))
            elif isinstance(item, StructuralArrayRef):
                items.append(emit_structural_array(item.array_id, depth, next_active))
            else:
                raise InternalCompilerError("Internal error: unsupported structural array item")
        return IRArray(tuple(items))

    def emit_runtime_source(source, typ: RuntimeType, depth):
        """Emit one AST occurrence or already-persistent BindingId without semantic re-analysis."""
        if isinstance(source, BindingId):
            result = builder.new_value(typ)
            return builder.emit(IRBinding(result, depth, source))
        if not isinstance(source, ast.expr):
            raise TypeError("runtime source must be ast.expr or BindingId")
        value = emit(source, depth)
        if not isinstance(value, IRValue):
            raise InternalCompilerError("Internal error: extension runtime dependency lowered to a structural result")
        if value.typ != typ:
            raise InternalCompilerError("Internal error: extension runtime dependency type changed during IR lowering")
        return value

    def emit(node, depth):
        if accepted_nodes is not None:
            accepted_nodes.add(node)
        node_fact = fact(node)

        if node_fact.operation == "class_store":
            base = emit(node.root, depth + 1)
            item = emit(node.value, depth + 1)
            return builder.emit(IRClassStore(builder.new_value(runtime_type(node_fact)), depth,
                                              base, item, tuple(node.path), node_fact.literal_value))

        if isinstance(node, ast.Constant):
            result = builder.new_value(runtime_type(node_fact))
            return builder.emit(IRLiteral(result, depth, node_fact.literal_value))

        if isinstance(node, ast.Name):
            resolved = node_fact.resolved_name
            if resolved is None:
                raise InternalCompilerError("Internal error: analyzed name has no resolution fact")
            if resolved.kind == "runtime_binding":
                if resolved.binding_id is None:
                    raise InternalCompilerError("Internal error: resolved runtime binding has no BindingId")
                result = builder.new_value(runtime_type(node_fact))
                return builder.emit(IRBinding(result, depth, resolved.binding_id))
            if resolved.kind == "structural_binding":
                structural = resolved.structural_binding
                if structural is None:
                    raise InternalCompilerError("Internal error: resolved structural binding has no descriptor")
                return emit_structural_binding(structural, depth)
            if resolved.kind == "structural_array":
                if resolved.array_id is None:
                    raise InternalCompilerError("Internal error: resolved structural array has no StructuralArrayId")
                return emit_structural_array(resolved.array_id, depth)
            if resolved.kind == "semantic_constant":
                if not isinstance(resolved.value, SemanticConstant):
                    raise InternalCompilerError("Internal error: semantic constant resolution has invalid payload")
                return emit_constant(resolved.value, depth)
            if resolved.kind == "allowed_constant":
                result = builder.new_value(runtime_type(node_fact))
                return builder.emit(IRLiteral(result, depth, node_fact.literal_value))
            raise InternalCompilerError(f"Internal error: unsupported resolved-name kind {resolved.kind!r}")

        if isinstance(node, (ast.List, ast.Tuple)):
            return IRArray(tuple(emit(child, depth + 1) for child in node.elts))

        if isinstance(node, ast.Attribute):
            if node_fact.resolved_name is not None and node_fact.resolved_name.kind == "runtime_binding":
                resolved = node_fact.resolved_name
                if resolved.binding_id is None:
                    raise InternalCompilerError("Internal error: structural projection has no BindingId")
                result = builder.new_value(runtime_type(node_fact))
                return builder.emit(IRBinding(result, depth, resolved.binding_id))
            value = emit(node.value, depth + 1)
            if isinstance(value, IRNamedOutputs):
                if node_fact.operation != "named_output":
                    raise InternalCompilerError("Internal error: named-output attribute has invalid semantic operation")
                try:
                    return value.get(node_fact.literal_value)
                except KeyError as exc:
                    raise InternalCompilerError("Internal error: analyzed raw output selection became invalid") from exc
            if not isinstance(value, IRValue):
                raise InternalCompilerError("Internal error: attribute base lowered to a structural result")
            result = builder.new_value(runtime_type(node_fact))
            if node_fact.operation == "class_field":
                return builder.emit(IRClassField(result, depth, node_fact.class_layout, value, node.attr))
            if value.typ == TYPE_OBJECT:
                state = node_fact.object_info_state
                if state is None:
                    raise InternalCompilerError("Internal error: Object property has no semantic configuration")
                return builder.emit(
                    IRObjectProperty(
                        result,
                        depth,
                        value,
                        node_fact.operation,
                        state.transform_space,
                        state.as_instance,
                    )
                )
            return builder.emit(IRVectorComponent(result, depth, value, node_fact.operation))

        if isinstance(node, ast.Subscript):
            if node_fact.array_id is not None:
                return emit_structural_array(node_fact.array_id, depth)
            if node_fact.resolved_name is not None and node_fact.resolved_name.kind == "runtime_binding":
                resolved = node_fact.resolved_name
                if resolved.binding_id is None:
                    raise InternalCompilerError("Internal error: structural projection has no BindingId")
                result = builder.new_value(runtime_type(node_fact))
                return builder.emit(IRBinding(result, depth, resolved.binding_id))
            if node_fact.resolved_name is not None and node_fact.resolved_name.kind == "structural_binding":
                structural = node_fact.resolved_name.structural_binding
                if structural is None:
                    raise InternalCompilerError("Internal error: selected fixed structural result has no descriptor")
                return emit_structural_binding(structural, depth)
            base = emit(node.value, depth + 1)
            if isinstance(base, IRArray):
                try:
                    return base.items[node_fact.literal_value]
                except IndexError as exc:
                    raise InternalCompilerError("Internal error: analyzed array index became invalid") from exc
            if isinstance(base, IRTuple):
                try:
                    return base.items[node_fact.literal_value]
                except IndexError as exc:
                    raise InternalCompilerError("Internal error: analyzed tuple index became invalid") from exc
            if isinstance(base, IRNamedOutputs):
                try:
                    return base.get(node_fact.literal_value)
                except KeyError as exc:
                    raise InternalCompilerError("Internal error: analyzed raw output selection became invalid") from exc
            if not isinstance(base, IRValue):
                raise InternalCompilerError("Internal error: subscript base has invalid IR result")
            result = builder.new_value(runtime_type(node_fact))
            return builder.emit(IRVectorComponent(result, depth, base, node_fact.operation))

        if isinstance(node, ast.Call):
            if node_fact.operation == "class_construct":
                layout = node_fact.class_layout
                operands = []
                for field, child in zip(layout.fields, node_fact.class_arguments):
                    if child is None:
                        value = builder.new_value(field.typ)
                        builder.emit(IRLiteral(value, depth + 1, field.default))
                    else:
                        value = emit(child, depth + 1)
                    operands.append(value)
                result = builder.new_value(layout.typ)
                return builder.emit(IRClassConstruct(result, depth, layout, tuple(operands)))
            resolved = node_fact.resolved_name
            if resolved is not None and resolved.kind == "runtime_binding":
                return emit_runtime_source(resolved.binding_id, runtime_type(node_fact), depth)
            analyzed = node_fact.analyzed_call
            if analyzed is None:
                raise InternalCompilerError("Internal error: semantic call fact has no normalized call payload")
            if analyzed.target.kind is CallableKind.OBJECT_INFO:
                if len(node_fact.call_operand_nodes) != 1:
                    raise InternalCompilerError("Internal error: Object.info semantic call has invalid receiver metadata")
                receiver = emit(node_fact.call_operand_nodes[0], depth + 1)
                if not isinstance(receiver, IRValue) or receiver.typ is not TYPE_OBJECT:
                    raise InternalCompilerError("Internal error: Object.info receiver lowered to invalid IR value")
                return receiver
            if len(analyzed.runtime_operands) != len(node_fact.call_operand_nodes):
                raise InternalCompilerError("Internal error: analyzed call operand metadata is inconsistent")
            arguments = []
            for operand_meta, operand_node in zip(analyzed.runtime_operands, node_fact.call_operand_nodes):
                operand = emit_runtime_source(operand_node, operand_meta.typ, depth + 1)
                if operand.typ != operand_meta.typ:
                    raise InternalCompilerError("Internal error: analyzed call operand type changed during IR lowering")
                arguments.append(
                    IRCallArgument(
                        operand_meta.parameter_name,
                        operand,
                        operand_meta.parameter_index,
                        operand_meta.variadic_index,
                    )
                )

            if analyzed.target.kind is CallableKind.BUILTIN:
                target = IRCallableTarget(IRCallableKind.BUILTIN, analyzed.target.source_name)
            elif analyzed.target.kind in {CallableKind.LOCAL_FUNCTION, CallableKind.LIBRARY, CallableKind.MODULE_DEFINITION}:
                if analyzed.source_function_id is None:
                    raise InternalCompilerError("Internal error: source-backed call is missing FunctionId")
                target = IRCallableTarget(
                    IRCallableKind.SOURCE_FUNCTION,
                    analyzed.target.source_name,
                    analyzed.source_function_id,
                )
            elif analyzed.target.kind is CallableKind.EXTENSION:
                target = IRCallableTarget(
                    IRCallableKind.EXTENSION,
                    analyzed.target.source_name,
                    extension_callable_id=analyzed.target.target,
                    extension_overload_index=analyzed.extension_overload_index,
                )
            else:
                raise InternalCompilerError("Internal error: dynamic callable reached Semantic Call IR lowering")

            if isinstance(analyzed.result, ContextReadCallResult):
                if arguments:
                    raise InternalCompilerError("Internal error: context-read call cannot have runtime arguments")
                result = builder.new_value(analyzed.result.typ)
                builder.emit_operation(IRContextRead(result, depth, analyzed.result.slot))
                return result
            if isinstance(analyzed.result, RuntimeCallResult):
                results = (builder.new_value(analyzed.result.typ),)
                structural_result = results[0]
            elif isinstance(analyzed.result, TupleCallResult):
                results = tuple(builder.new_value(typ) for typ in analyzed.result.types)
                structural_result = IRTuple(results)
            elif isinstance(analyzed.result, NamedOutputsCallResult):
                results = tuple(builder.new_value(typ) for _, typ in analyzed.result.items)
                structural_result = IRNamedOutputs(
                    tuple((name, value) for (name, _), value in zip(analyzed.result.items, results))
                )
            elif isinstance(analyzed.result, ProjectedCallResult):
                results = tuple(builder.new_value(typ) for typ in analyzed.result.types)
                structural_result = results[analyzed.result.exposed_index]
            else:
                raise InternalCompilerError("Internal error: unsupported analyzed call result")

            options = tuple(analyzed.options)
            raw_mode = None
            if target.kind is IRCallableKind.BUILTIN and target.name == "node":
                option_map = dict(options)
                mode = option_map["raw_output_mode"]
                if mode == "SINGLE_OUTPUT":
                    raw_mode = IRRawNodeOutputMode.SINGLE_OUTPUT
                elif mode == "NAMED_OUTPUTS":
                    raw_mode = IRRawNodeOutputMode.NAMED_OUTPUTS
                else:
                    raise InternalCompilerError("Internal error: raw node Call IR is missing output mode")
            static_arguments = tuple(
                IRStaticCallArgument(item.parameter_index, item.value, item.variadic_index, item.static_type)
                for item in analyzed.static_operands
            )
            extension_state_type = analyzed.extension_state_type
            extension_state = analyzed.extension_state
            if extension_state_type is not None:
                extension_state = _detach_extension_state(extension_state, analyzed.runtime_operands)
                if analysis.extension_registry is None:
                    raise InternalCompilerError("Internal error: semantic-state extension lowering lost ExtensionRegistry")
                validate_extension_ir_state(
                    extension_state_type,
                    extension_state,
                    tuple(arguments),
                    analysis.extension_registry,
                )
            builder.emit_operation(
                IRCall(
                    results=results,
                    depth=depth,
                    target=target,
                    arguments=tuple(arguments),
                    options=options,
                    raw_output_mode=raw_mode,
                    materialization=analyzed.materialization,
                    extension_materialization=analyzed.extension_materialization,
                    static_arguments=static_arguments,
                    structured_arguments=analyzed.structured_arguments,
                    receiver_path=analyzed.receiver_path,
                    extension_state_type=extension_state_type,
                    extension_state=extension_state,
                    result_names=(tuple(name for name, _ in analyzed.result.items)
                                  if isinstance(analyzed.result, NamedOutputsCallResult) else None),
                )
            )
            if isinstance(analyzed.result, ProjectedCallResult):
                for slot, result_index in analyzed.result.context_writes:
                    builder.emit_operation(IRContextWrite(depth, slot, results[result_index]))
            return structural_result

        if isinstance(node, ast.BinOp):
            left = emit(node.left, depth + 1)
            right = emit(node.right, depth + 1)
            if not isinstance(left, IRValue) or not isinstance(right, IRValue):
                raise InternalCompilerError("Internal error: binary operand lowered to an array result")
            result = builder.new_value(runtime_type(node_fact))
            return builder.emit(IRBinary(result, depth, node_fact.operation, left, right))

        if isinstance(node, ast.UnaryOp):
            if is_negative_numeric_literal(node):
                result = builder.new_value(runtime_type(node_fact))
                return builder.emit(IRLiteral(result, depth, _const_eval(node, {})))
            if node_fact.operation == "SIGNED_INT_LITERAL":
                result = builder.new_value(runtime_type(node_fact))
                return builder.emit(IRLiteral(result, depth, node_fact.literal_value))
            operand = emit(node.operand, depth + 1)
            if isinstance(node.op, ast.UAdd):
                return operand
            if not isinstance(operand, IRValue):
                raise InternalCompilerError("Internal error: unary operand lowered to an array result")
            result = builder.new_value(runtime_type(node_fact))
            return builder.emit(IRUnary(result, depth, node_fact.operation, operand))

        if isinstance(node, ast.BoolOp):
            if len(node.values) < 2:
                return emit(node.values[0], depth + 1)
            current = emit(node.values[0], depth + 1)
            if not isinstance(current, IRValue):
                raise InternalCompilerError("Internal error: boolean operand lowered to an array result")
            for child in node.values[1:]:
                nxt = emit(child, depth + 1)
                if not isinstance(nxt, IRValue):
                    raise InternalCompilerError("Internal error: boolean operand lowered to an array result")
                result = builder.new_value(TYPE_BOOL)
                current = builder.emit(IRBoolBinary(result, depth, node_fact.operation, current, nxt))
            return current

        if isinstance(node, ast.Compare):
            if len(node_fact.compare_operations) != len(node.ops):
                raise InternalCompilerError("Internal error: comparison semantic operation count mismatch")
            comparisons = []
            left_expr = node.left
            # SEMANTIC_IR_VALUE_MIGRATION: Re-lower the shared middle source expression for
            # each comparison pair so this behavior-preserving phase emits distinct IR values
            # and preserves the current duplicated Geometry Nodes topology. Remove this rule
            # only in a dedicated topology-changing plan that defines IR value reuse and
            # updates the corresponding graph-shape contract tests.
            for op, right_expr in zip(node_fact.compare_operations, node.comparators):
                left = emit(left_expr, depth + 1)
                right = emit(right_expr, depth + 1)
                if not isinstance(left, IRValue) or not isinstance(right, IRValue):
                    raise InternalCompilerError("Internal error: comparison operand lowered to an array result")
                result = builder.new_value(TYPE_BOOL)
                comparisons.append(builder.emit(IRCompare(result, depth, op, left, right)))
                left_expr = right_expr
            current = comparisons[0]
            for nxt in comparisons[1:]:
                result = builder.new_value(TYPE_BOOL)
                current = builder.emit(IRBoolBinary(result, depth, "AND", current, nxt))
            return current

        if isinstance(node, ast.IfExp):
            condition = emit(node.test, depth + 1)
            true_value = emit(node.body, depth + 1)
            false_value = emit(node.orelse, depth + 1)
            if not all(isinstance(value, IRValue) for value in (condition, true_value, false_value)):
                raise InternalCompilerError("Internal error: conditional operand lowered to an array result")
            result = builder.new_value(runtime_type(node_fact))
            return builder.emit(IRConditional(result, depth, condition, true_value, false_value))

        raise InternalCompilerError(f"Internal error: analyzed AST node {type(node).__name__} has no IR emitter")

    if dependency_sources is not None:
        dependency_sources = tuple(dependency_sources)
        if not dependency_sources:
            raise ValueError("dependency_sources must contain at least one runtime source")
        values = tuple(emit_runtime_source(source, typ, 0) for source, typ in dependency_sources)
        result = values[0] if len(values) == 1 else IRTuple(values)
        return builder.finish(result)
    result = emit(expr, 0)
    return builder.finish(result)


def lower_analyzed_dependency_sources(analysis, sources, *, accepted_nodes=None):
    """Lower dependency roots and return their carrier plus ordered exact result leaves."""
    if not isinstance(analysis, ExpressionAnalysis):
        raise TypeError("analysis must be an ExpressionAnalysis")
    carrier = lower_analyzed_expression(analysis.root, analysis, dependency_sources=tuple(sources), accepted_nodes=accepted_nodes)
    result = carrier.result
    if isinstance(result, IRValue):
        leaves = (result,)
    elif isinstance(result, IRTuple):
        leaves = tuple(result.items)
    else:
        raise InternalCompilerError("Internal error: extension dependency carrier has invalid result shape")
    return carrier, leaves


__all__ = ["lower_analyzed_expression", "lower_analyzed_dependency_sources"]
