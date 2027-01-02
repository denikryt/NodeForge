"""Pure Python emission of value-based Semantic IR from analyzed AST facts."""

from __future__ import annotations

import ast

from ..core.compiler_identities import BindingId
from .constants import TYPE_BOOL, TYPE_OBJECT
from ..core.class_types import RuntimeType
from .call_resolution import (
    AnalyzedCall,
    CallableKind,
    ContextReadCallResult,
    NamedOutputsCallResult,
    ProjectedCallResult,
    RuntimeCallResult,
    TupleCallResult,
)
from ..core.errors import CompileError, InternalCompilerError
from .analysis import ExpressionAnalysis, ExpressionFact, SemanticConstant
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
    IRResult,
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

    def __init__(self) -> None:
        self._next_value_id = 0
        self._operations = []

    def new_value(self, typ: RuntimeType) -> IRValue:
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

    def finish(self, result: IRResult) -> IRProgram:
        """Freeze the emitted operations and final result into one IR program."""
        return IRProgram(tuple(self._operations), result)


class _ExpressionLowerer:
    """Emit one expression using invocation-local facts, allocation and acceptance state."""

    def __init__(self, analysis: ExpressionAnalysis, accepted_nodes: set[ast.AST] | None) -> None:
        """Own one emission attempt and borrow its caller-owned acceptance set."""
        self.analysis = analysis
        self.accepted_nodes = accepted_nodes
        self.builder = _IRBuilder()

    def _fact(self, node: ast.AST) -> ExpressionFact:
        """Recover the original fact or report a missing semantic occurrence."""
        try:
            return self.analysis.facts[node]
        except KeyError as exc:
            raise InternalCompilerError(
                f"Internal error: missing semantic fact for {type(node).__name__}"
            ) from exc

    def _runtime_type(self, node_fact: ExpressionFact) -> RuntimeType:
        """Require a scalar result shape for a runtime operation."""
        shape = node_fact.result_shape
        if not isinstance(shape, RuntimeResultShape):
            raise InternalCompilerError("Internal error: runtime IR operation received an array result")
        return shape.typ

    def _emit_constant(self, constant: SemanticConstant, depth):
        """Emit detached constants recursively at the selected expression depth."""
        if constant.kind == "scalar":
            result = self.builder.new_value(constant.typ)
            return self.builder.emit(IRLiteral(result, depth, constant.value))
        if constant.kind == "vector":
            result = self.builder.new_value(constant.typ)
            return self.builder.emit(IRVectorLiteral(result, depth, constant.value))
        if constant.kind == "array":
            return IRArray(tuple(self._emit_constant(item, depth) for item in constant.items))
        raise CompileError("Unsupported compile-time value in runtime expression")

    def _emit_structural_binding(self, structural, depth):
        """Reconstruct a fixed tuple or named result from persistent bindings."""
        emitted = []
        for leaf in structural.leaves:
            result = self.builder.new_value(leaf.typ)
            emitted.append(self.builder.emit(IRBinding(result, depth, leaf.binding_id)))
        if structural.kind is StructuralBindingKind.TUPLE:
            return IRTuple(tuple(emitted))
        return IRNamedOutputs(
            tuple((leaf.projection_key[1], value) for leaf, value in zip(structural.leaves, emitted))
        )

    def _emit_structural_array(self, array_id: StructuralArrayId, depth, active=frozenset()):
        """Reconstruct a stored array and reject recursive or missing state."""
        if array_id in active:
            raise CompileError("recursive structural arrays are not supported")
        state = self.analysis.structural_arrays.states.get(array_id)
        if state is None:
            raise InternalCompilerError("Internal error: structural array lowering references missing state")
        items = []
        next_active = active | frozenset({array_id})
        for item in state.items:
            if isinstance(item, StructuralRuntimeLeaf):
                result = self.builder.new_value(item.typ)
                items.append(self.builder.emit(IRBinding(result, depth, item.binding_id)))
            elif isinstance(item, StructuralBindingSymbol):
                items.append(self._emit_structural_binding(item, depth))
            elif isinstance(item, StructuralArrayRef):
                items.append(self._emit_structural_array(item.array_id, depth, next_active))
            else:
                raise InternalCompilerError("Internal error: unsupported structural array item")
        return IRArray(tuple(items))

    def _emit_runtime_source(self, source, typ: RuntimeType, depth):
        """Emit an AST occurrence or persistent binding without re-analysis."""
        if isinstance(source, BindingId):
            result = self.builder.new_value(typ)
            return self.builder.emit(IRBinding(result, depth, source))
        if not isinstance(source, ast.expr):
            raise TypeError("runtime source must be ast.expr or BindingId")
        value = self.emit(source, depth)
        if not isinstance(value, IRValue):
            raise InternalCompilerError("Internal error: extension runtime dependency lowered to a structural result")
        if value.typ != typ:
            raise InternalCompilerError("Internal error: extension runtime dependency type changed during IR lowering")
        return value

    def _emit_class_store(self, node, node_fact: ExpressionFact, depth):
        """Emit a functional field update before ordinary AST classification."""
        base = self.emit(node.root, depth + 1)
        item = self.emit(node.value, depth + 1)
        return self.builder.emit(IRClassStore(self.builder.new_value(self._runtime_type(node_fact)), depth,
                                          base, item, tuple(node.path), node_fact.literal_value))

    def _emit_literal(self, node, node_fact: ExpressionFact, depth):
        """Emit one analyzed scalar literal."""
        result = self.builder.new_value(self._runtime_type(node_fact))
        return self.builder.emit(IRLiteral(result, depth, node_fact.literal_value))

    def _emit_name(self, node, node_fact: ExpressionFact, depth):
        """Resolve binding, structural and constant name facts."""
        resolved = node_fact.resolved_name
        if resolved is None:
            raise InternalCompilerError("Internal error: analyzed name has no resolution fact")
        if resolved.kind == "runtime_binding":
            if resolved.binding_id is None:
                raise InternalCompilerError("Internal error: resolved runtime binding has no BindingId")
            result = self.builder.new_value(self._runtime_type(node_fact))
            return self.builder.emit(IRBinding(result, depth, resolved.binding_id))
        if resolved.kind == "structural_binding":
            structural = resolved.structural_binding
            if structural is None:
                raise InternalCompilerError("Internal error: resolved structural binding has no descriptor")
            return self._emit_structural_binding(structural, depth)
        if resolved.kind == "structural_array":
            if resolved.array_id is None:
                raise InternalCompilerError("Internal error: resolved structural array has no StructuralArrayId")
            return self._emit_structural_array(resolved.array_id, depth)
        if resolved.kind == "semantic_constant":
            if not isinstance(resolved.value, SemanticConstant):
                raise InternalCompilerError("Internal error: semantic constant resolution has invalid payload")
            return self._emit_constant(resolved.value, depth)
        if resolved.kind == "allowed_constant":
            result = self.builder.new_value(self._runtime_type(node_fact))
            return self.builder.emit(IRLiteral(result, depth, node_fact.literal_value))
        raise InternalCompilerError(f"Internal error: unsupported resolved-name kind {resolved.kind!r}")

    def _emit_attribute(self, node, node_fact: ExpressionFact, depth):
        """Select named, class, Object or vector attribute results."""
        if node_fact.resolved_name is not None and node_fact.resolved_name.kind == "runtime_binding":
            resolved = node_fact.resolved_name
            if resolved.binding_id is None:
                raise InternalCompilerError("Internal error: structural projection has no BindingId")
            result = self.builder.new_value(self._runtime_type(node_fact))
            return self.builder.emit(IRBinding(result, depth, resolved.binding_id))
        value = self.emit(node.value, depth + 1)
        if isinstance(value, IRNamedOutputs):
            if node_fact.operation != "named_output":
                raise InternalCompilerError("Internal error: named-output attribute has invalid semantic operation")
            try:
                return value.get(node_fact.literal_value)
            except KeyError as exc:
                raise InternalCompilerError("Internal error: analyzed raw output selection became invalid") from exc
        if not isinstance(value, IRValue):
            raise InternalCompilerError("Internal error: attribute base lowered to a structural result")
        result = self.builder.new_value(self._runtime_type(node_fact))
        if node_fact.operation == "class_field":
            return self.builder.emit(IRClassField(result, depth, node_fact.class_layout, value, node.attr))
        if value.typ == TYPE_OBJECT:
            state = node_fact.object_info_state
            if state is None:
                raise InternalCompilerError("Internal error: Object property has no semantic configuration")
            return self.builder.emit(
                IRObjectProperty(
                    result,
                    depth,
                    value,
                    node_fact.operation,
                    state.transform_space,
                    state.as_instance,
                )
            )
        return self.builder.emit(IRVectorComponent(result, depth, value, node_fact.operation))

    def _emit_subscript(self, node, node_fact: ExpressionFact, depth):
        """Select stored structural results or a vector component."""
        if node_fact.array_id is not None:
            return self._emit_structural_array(node_fact.array_id, depth)
        if node_fact.resolved_name is not None and node_fact.resolved_name.kind == "runtime_binding":
            resolved = node_fact.resolved_name
            if resolved.binding_id is None:
                raise InternalCompilerError("Internal error: structural projection has no BindingId")
            result = self.builder.new_value(self._runtime_type(node_fact))
            return self.builder.emit(IRBinding(result, depth, resolved.binding_id))
        if node_fact.resolved_name is not None and node_fact.resolved_name.kind == "structural_binding":
            structural = node_fact.resolved_name.structural_binding
            if structural is None:
                raise InternalCompilerError("Internal error: selected fixed structural result has no descriptor")
            return self._emit_structural_binding(structural, depth)
        base = self.emit(node.value, depth + 1)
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
        result = self.builder.new_value(self._runtime_type(node_fact))
        return self.builder.emit(IRVectorComponent(result, depth, base, node_fact.operation))

    def _emit_binary(self, node, node_fact: ExpressionFact, depth):
        """Emit binary operands in source order before their operation."""
        left = self.emit(node.left, depth + 1)
        right = self.emit(node.right, depth + 1)
        if not isinstance(left, IRValue) or not isinstance(right, IRValue):
            raise InternalCompilerError("Internal error: binary operand lowered to an array result")
        result = self.builder.new_value(self._runtime_type(node_fact))
        return self.builder.emit(IRBinary(result, depth, node_fact.operation, left, right))

    def _emit_unary(self, node, node_fact: ExpressionFact, depth):
        """Preserve signed literals and structural unary identity."""
        if is_negative_numeric_literal(node):
            result = self.builder.new_value(self._runtime_type(node_fact))
            return self.builder.emit(IRLiteral(result, depth, _const_eval(node, {})))
        if node_fact.operation == "SIGNED_INT_LITERAL":
            result = self.builder.new_value(self._runtime_type(node_fact))
            return self.builder.emit(IRLiteral(result, depth, node_fact.literal_value))
        operand = self.emit(node.operand, depth + 1)
        if isinstance(node.op, ast.UAdd):
            return operand
        if not isinstance(operand, IRValue):
            raise InternalCompilerError("Internal error: unary operand lowered to an array result")
        result = self.builder.new_value(self._runtime_type(node_fact))
        return self.builder.emit(IRUnary(result, depth, node_fact.operation, operand))

    def _emit_boolean(self, node, node_fact: ExpressionFact, depth):
        """Emit pairwise boolean operations in source order."""
        if len(node.values) < 2:
            return self.emit(node.values[0], depth + 1)
        current = self.emit(node.values[0], depth + 1)
        if not isinstance(current, IRValue):
            raise InternalCompilerError("Internal error: boolean operand lowered to an array result")
        for child in node.values[1:]:
            nxt = self.emit(child, depth + 1)
            if not isinstance(nxt, IRValue):
                raise InternalCompilerError("Internal error: boolean operand lowered to an array result")
            result = self.builder.new_value(TYPE_BOOL)
            current = self.builder.emit(IRBoolBinary(result, depth, node_fact.operation, current, nxt))
        return current

    def _emit_comparison(self, node, node_fact: ExpressionFact, depth):
        """Preserve duplicated middle expressions in chained comparisons."""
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
            left = self.emit(left_expr, depth + 1)
            right = self.emit(right_expr, depth + 1)
            if not isinstance(left, IRValue) or not isinstance(right, IRValue):
                raise InternalCompilerError("Internal error: comparison operand lowered to an array result")
            result = self.builder.new_value(TYPE_BOOL)
            comparisons.append(self.builder.emit(IRCompare(result, depth, op, left, right)))
            left_expr = right_expr
        current = comparisons[0]
        for nxt in comparisons[1:]:
            result = self.builder.new_value(TYPE_BOOL)
            current = self.builder.emit(IRBoolBinary(result, depth, "AND", current, nxt))
        return current

    def _emit_conditional(self, node, node_fact: ExpressionFact, depth):
        """Emit condition and both values before the conditional operation."""
        condition = self.emit(node.test, depth + 1)
        true_value = self.emit(node.body, depth + 1)
        false_value = self.emit(node.orelse, depth + 1)
        if not all(isinstance(value, IRValue) for value in (condition, true_value, false_value)):
            raise InternalCompilerError("Internal error: conditional operand lowered to an array result")
        result = self.builder.new_value(self._runtime_type(node_fact))
        return self.builder.emit(IRConditional(result, depth, condition, true_value, false_value))

    def _emit_class_construct(self, node_fact: ExpressionFact, depth):
        """Emit supplied fields and defaults in declaration order."""
        layout = node_fact.class_layout
        operands = []
        for field, child in zip(layout.fields, node_fact.class_arguments):
            if child is None:
                value = self.builder.new_value(field.typ)
                self.builder.emit(IRLiteral(value, depth + 1, field.default))
            else:
                value = self.emit(child, depth + 1)
            operands.append(value)
        result = self.builder.new_value(layout.typ)
        return self.builder.emit(IRClassConstruct(result, depth, layout, tuple(operands)))

    def _emit_object_info(self, node_fact: ExpressionFact, depth):
        """Return the configured Object receiver without a backend call."""
        if len(node_fact.call_operand_nodes) != 1:
            raise InternalCompilerError("Internal error: Object.info semantic call has invalid receiver metadata")
        receiver = self.emit(node_fact.call_operand_nodes[0], depth + 1)
        if not isinstance(receiver, IRValue) or receiver.typ is not TYPE_OBJECT:
            raise InternalCompilerError("Internal error: Object.info receiver lowered to invalid IR value")
        return receiver

    def _call_arguments(self, analyzed: AnalyzedCall, node_fact: ExpressionFact, depth):
        """Bind runtime operands in their analyzed source order."""
        if len(analyzed.runtime_operands) != len(node_fact.call_operand_nodes):
            raise InternalCompilerError("Internal error: analyzed call operand metadata is inconsistent")
        arguments = []
        for operand_meta, operand_node in zip(analyzed.runtime_operands, node_fact.call_operand_nodes):
            operand = self._emit_runtime_source(operand_node, operand_meta.typ, depth + 1)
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

        return tuple(arguments)

    def _call_target(self, analyzed: AnalyzedCall):
        """Translate the already-resolved callable owner into an IR target."""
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

        return target

    def _call_results(self, analyzed: AnalyzedCall):
        """Allocate ordered scalar leaves and their exposed result carrier."""
        if isinstance(analyzed.result, RuntimeCallResult):
            results = (self.builder.new_value(analyzed.result.typ),)
            structural_result = results[0]
        elif isinstance(analyzed.result, TupleCallResult):
            results = tuple(self.builder.new_value(typ) for typ in analyzed.result.types)
            structural_result = IRTuple(results)
        elif isinstance(analyzed.result, NamedOutputsCallResult):
            results = tuple(self.builder.new_value(typ) for _, typ in analyzed.result.items)
            structural_result = IRNamedOutputs(
                tuple((name, value) for (name, _), value in zip(analyzed.result.items, results))
            )
        elif isinstance(analyzed.result, ProjectedCallResult):
            results = tuple(self.builder.new_value(typ) for typ in analyzed.result.types)
            structural_result = results[analyzed.result.exposed_index]
        else:
            raise InternalCompilerError("Internal error: unsupported analyzed call result")

        return results, structural_result

    def _raw_output_mode(self, target, options):
        """Require the normalized raw-node output mode when applicable."""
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
        return raw_mode

    def _extension_state(self, analyzed: AnalyzedCall, arguments):
        """Detach and validate extension state against the exact runtime operands."""
        extension_state_type = analyzed.extension_state_type
        extension_state = analyzed.extension_state
        if extension_state_type is not None:
            extension_state = _detach_extension_state(extension_state, analyzed.runtime_operands)
            if self.analysis.extension_registry is None:
                raise InternalCompilerError("Internal error: semantic-state extension lowering lost ExtensionRegistry")
            validate_extension_ir_state(
                extension_state_type,
                extension_state,
                tuple(arguments),
                self.analysis.extension_registry,
            )
        return extension_state_type, extension_state

    def _emit_call_operation(self, analyzed: AnalyzedCall, target, arguments, results, depth):
        """Publish the normalized call after all dependencies and results are allocated."""
        options = tuple(analyzed.options)
        raw_mode = self._raw_output_mode(target, options)
        static_arguments = tuple(
            IRStaticCallArgument(item.parameter_index, item.value, item.variadic_index, item.static_type)
            for item in analyzed.static_operands
        )
        extension_state_type, extension_state = self._extension_state(analyzed, arguments)
        self.builder.emit_operation(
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

    def _emit_call(self, node, node_fact: ExpressionFact, depth):
        """Emit one semantic call with source-ordered dependencies and context effects."""
        if node_fact.operation == "class_construct":
            return self._emit_class_construct(node_fact, depth)
        resolved = node_fact.resolved_name
        if resolved is not None and resolved.kind == "runtime_binding":
            return self._emit_runtime_source(resolved.binding_id, self._runtime_type(node_fact), depth)
        analyzed = node_fact.analyzed_call
        if analyzed is None:
            raise InternalCompilerError("Internal error: semantic call fact has no normalized call payload")
        if analyzed.target.kind is CallableKind.OBJECT_INFO:
            return self._emit_object_info(node_fact, depth)
        arguments = self._call_arguments(analyzed, node_fact, depth)
        target = self._call_target(analyzed)
        if isinstance(analyzed.result, ContextReadCallResult):
            if arguments:
                raise InternalCompilerError("Internal error: context-read call cannot have runtime arguments")
            result = self.builder.new_value(analyzed.result.typ)
            self.builder.emit_operation(IRContextRead(result, depth, analyzed.result.slot))
            return result
        results, structural_result = self._call_results(analyzed)
        self._emit_call_operation(analyzed, target, arguments, results, depth)
        if isinstance(analyzed.result, ProjectedCallResult):
            for slot, result_index in analyzed.result.context_writes:
                self.builder.emit_operation(IRContextWrite(depth, slot, results[result_index]))
        return structural_result

    def emit(self, node, depth):
        """Dispatch analyzed forms explicitly while retaining accepted AST identities."""
        if self.accepted_nodes is not None:
            self.accepted_nodes.add(node)
        node_fact = self._fact(node)
        if node_fact.operation == "class_store":
            return self._emit_class_store(node, node_fact, depth)
        if isinstance(node, ast.Constant):
            return self._emit_literal(node, node_fact, depth)
        if isinstance(node, ast.Name):
            return self._emit_name(node, node_fact, depth)
        if isinstance(node, (ast.List, ast.Tuple)):
            return IRArray(tuple(self.emit(child, depth + 1) for child in node.elts))
        if isinstance(node, ast.Attribute):
            return self._emit_attribute(node, node_fact, depth)
        if isinstance(node, ast.Subscript):
            return self._emit_subscript(node, node_fact, depth)
        if isinstance(node, ast.Call):
            return self._emit_call(node, node_fact, depth)
        if isinstance(node, ast.BinOp):
            return self._emit_binary(node, node_fact, depth)
        if isinstance(node, ast.UnaryOp):
            return self._emit_unary(node, node_fact, depth)
        if isinstance(node, ast.BoolOp):
            return self._emit_boolean(node, node_fact, depth)
        if isinstance(node, ast.Compare):
            return self._emit_comparison(node, node_fact, depth)
        if isinstance(node, ast.IfExp):
            return self._emit_conditional(node, node_fact, depth)
        raise InternalCompilerError(f"Internal error: analyzed AST node {type(node).__name__} has no IR emitter")

    def run(self, expr, dependency_sources):
        """Finish the original expression or only the selected dependency roots."""
        if dependency_sources is not None:
            dependency_sources = tuple(dependency_sources)
            if not dependency_sources:
                raise ValueError("dependency_sources must contain at least one runtime source")
            values = tuple(self._emit_runtime_source(source, typ, 0) for source, typ in dependency_sources)
            result = values[0] if len(values) == 1 else IRTuple(values)
            return self.builder.finish(result)
        result = self.emit(expr, 0)
        return self.builder.finish(result)



def lower_analyzed_expression(expr, analysis, *, dependency_sources=None, accepted_nodes=None):
    """Emit one ordered IRProgram from analyzed facts or selected runtime dependency roots."""
    if not isinstance(analysis, ExpressionAnalysis) or analysis.root is not expr:
        raise InternalCompilerError("Internal error: invalid Semantic IR expression analysis")
    return _ExpressionLowerer(analysis, accepted_nodes).run(expr, dependency_sources)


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
