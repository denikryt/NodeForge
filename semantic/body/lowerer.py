"""Construct compiler-owned Semantic IR for executable function bodies.

The lowering attempt owns shared expression services, identities, entry state and
body results. Statement handlers operate on a recursive block cursor. Unsupported
categories reject the complete body before Blender lowering begins.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Sequence

from . import bindings as binding_ops
from . import builders as builder_ops
from .context import BodyOwner, BodyEntryState, CompileTimeEffects, BodyServices, BodyMode
from .state import _AnalyzedBodyExpression, _BodyIdentityAllocator, _BodySemanticState
from .statements import _BlockCursor, lower_assign, lower_augassign, lower_expr, lower_if, lower_return, tuple_target_names

from ..builtin_calls import (
    analyze_contextual_store_call,
    analyze_contextual_set_position_call,
)
from ..constants import TYPE_OBJECT
from ...type_capabilities import REPEAT_ITEM_TYPES
from ..consteval import (
    ConstEvalUnavailable,
    _const_eval,
)
from ..compile_time import CompileTimeSnapshot, CompileTimeState
from ...errors import CompileError, InternalCompilerError
from ...extensions.semantics import ExtensionDependencySource, ExtensionSemanticPayload
from ...nf_types import NFType
from ..class_types import RuntimeType, physical_type
from ..group_context import GroupContextAvailabilityCursor, GroupContextSlot
from ..runtime_bindings import RuntimeBindingSymbol, validate_runtime_binding_target
from ..analysis import analyze_expression, build_semantic_environment
from ..ir import (
    IRAssign,
    IRBindLeaves,
    IRBody,
    IRDiscardExpression,
    IRContextRead,
    IRContextWrite,
    IRCall,
    IRCallArgument,
    IRCallableKind,
    IRCallableTarget,
    IRPanelDeclaration,
    IRFinalExpression,
    IRInputDeclaration,
    IRLiteral,
    IRLeafBinding,
    IRIf,
    IRRepeat,
    IRRepeatState,
    IROutput,
    IRProgram,
    IRValue,
    IRBinding,
)
from ..lowering import lower_analyzed_dependency_sources, lower_analyzed_expression
from ..control_flow import (
    BranchMergePolicy,
    parse_repeat_range_for,
    repeat_body_has_nonruntime_for,
    repeat_mutation_names,
    require_repeat_state_assignment,
    RuntimeMergeSymbol,
)
from ..geometry_builder import GeometryBuilderState
from ..values import (
    ArrayResultShape,
    NamedOutputsResultShape,
    ObjectInfoState,
    RuntimeResultShape,
    StructuralArrayRef,
    StructuralArraySnapshot,
    TupleResultShape,
)



@dataclass(frozen=True)
class BodyOutputSummary:
    """Describe final frontend-owned group output selection without backend Values."""

    explicit_outputs: tuple[tuple[str, RuntimeType], ...]
    auto_output: tuple[str, RuntimeType] | None

    def __post_init__(self) -> None:
        """Freeze output order and require canonical semantic types."""
        object.__setattr__(self, "explicit_outputs", tuple(self.explicit_outputs))
        for item in self.explicit_outputs:
            if not isinstance(item, tuple) or len(item) != 2:
                raise TypeError("explicit_outputs must contain (name, NFType) pairs")
            name, typ = item
            if not isinstance(name, str) or not name or not isinstance(typ, RuntimeType):
                raise TypeError("explicit output summary entries require name and NFType")
        if self.auto_output is not None:
            if not isinstance(self.auto_output, tuple) or len(self.auto_output) != 2:
                raise TypeError("auto_output must be None or a (name, NFType) pair")
            name, typ = self.auto_output
            if not isinstance(name, str) or not name or not isinstance(typ, RuntimeType):
                raise TypeError("auto output summary requires name and NFType")


def _summarize_body_outputs(body: IRBody, *, clear_auto_final_output: bool) -> BodyOutputSummary:
    """Mirror existing backend output selection using semantic IR types only."""
    explicit_outputs: list[tuple[str, RuntimeType]] = []
    auto_output: tuple[str, RuntimeType] | None = None
    for statement in body.statements:
        if isinstance(statement, IRInputDeclaration):
            if statement.target_name is not None:
                auto_output = (statement.target_name, statement.typ)
        elif isinstance(statement, IRAssign):
            auto_output = (statement.source_name, statement.value.result.typ)
        elif isinstance(statement, (IRBindLeaves, IRDiscardExpression, IRPanelDeclaration)):
            auto_output = None
        elif isinstance(statement, IROutput):
            explicit_outputs.append((statement.name, statement.value.result.typ))
            auto_output = None
        elif isinstance(statement, IRFinalExpression):
            auto_output = ("out", statement.value.result.typ)
        elif isinstance(statement, IRIf):
            for merge in statement.merges:
                auto_output = (merge.source_name, merge.typ)
        elif isinstance(statement, IRRepeat):
            for state in statement.states:
                if state.publish_to_parent:
                    auto_output = (state.source_name, state.typ)
    if clear_auto_final_output:
        auto_output = None
    return BodyOutputSummary(tuple(explicit_outputs), auto_output)


@dataclass(frozen=True)
class BasicBodyCompilation:
    """Return one accepted body plus detached final frontend semantic state."""

    body: IRBody
    final_compile_time: CompileTimeSnapshot
    final_structural_arrays: StructuralArraySnapshot
    output_summary: BodyOutputSummary
    clear_auto_final_output: bool = False
    extension_dependencies: tuple[tuple[tuple[str, ...], str], ...] = ()

    def __post_init__(self) -> None:
        """Require immutable detached frontend snapshots."""
        if not isinstance(self.final_compile_time, CompileTimeSnapshot):
            raise TypeError("final_compile_time must be a CompileTimeSnapshot")
        if not isinstance(self.final_structural_arrays, StructuralArraySnapshot):
            raise TypeError("final_structural_arrays must be a StructuralArraySnapshot")
        if not isinstance(self.output_summary, BodyOutputSummary):
            raise TypeError("output_summary must be a BodyOutputSummary")
        if not isinstance(self.clear_auto_final_output, bool):
            raise TypeError("clear_auto_final_output must be a bool")



def _ordinary_for_target_names(target_node) -> list[str]:
    """Return the one simple-name target accepted by migrated ordinary-for semantics."""
    if isinstance(target_node, ast.Name):
        return [target_node.id]
    raise CompileError("Only simple compile-time for targets are supported")


def _unpacking_loop_target_names(target_node, body, *, structural_iterable=False) -> list[str] | None:
    """Accept flat targets for structural arrays and collection mutation loops."""
    if not isinstance(target_node, (ast.Tuple, ast.List)):
        return None
    has_collection_method = any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in {"add", "extend", "append"}
        and isinstance(node.func.value, ast.Name)
        for statement in body
        for node in ast.walk(statement)
    )
    if not structural_iterable and not has_collection_method:
        return None
    return tuple_target_names(target_node)


def _rebase_ir_data(value, offset: int):
    """Rebase program-local IRValue IDs while preserving all other semantic identities."""
    if isinstance(value, IRValue):
        return IRValue(value.id + offset, value.typ)
    if isinstance(value, tuple):
        return tuple(_rebase_ir_data(item, offset) for item in value)
    if isinstance(value, list):
        return [_rebase_ir_data(item, offset) for item in value]
    if is_dataclass(value) and value.__class__.__module__ == IRValue.__module__:
        changes = {field.name: _rebase_ir_data(getattr(value, field.name), offset) for field in fields(value)}
        return replace(value, **changes)
    return value


def _program_value_extent(program: IRProgram) -> int:
    """Return one plus the largest program-local IRValue id in *program*."""
    ids = []
    def visit(value):
        if isinstance(value, IRValue):
            ids.append(value.id)
        elif isinstance(value, tuple):
            for item in value:
                visit(item)
        elif is_dataclass(value) and value.__class__.__module__ == IRValue.__module__:
            for field in fields(value):
                visit(getattr(value, field.name))
    visit(program)
    return max(ids, default=-1) + 1


class BodyLowerer:
    """Own one root body lowering attempt and its shared semantic services."""

    def __init__(
        self, stmts: Sequence[ast.stmt], *, owner: BodyOwner, entry: BodyEntryState,
        effects: CompileTimeEffects, services: BodyServices, mode: BodyMode,
    ) -> None:
        """Validate the entry and initialize the single root state and allocator."""
        from ..root_inputs import RootInputEffects, validate_root_inputs

        self.stmts = stmts
        self.owner = owner
        self.entry = entry
        self.effects = effects
        self.services = services
        self.mode = mode
        validate_root_inputs(stmts, allowed=mode.allow_root_input, source=owner.root_source)
        if any(symbol.binding_id.owner_scope != owner.owner_scope for symbol in entry.runtime_bindings.values()):
            raise InternalCompilerError("Internal error: body runtime binding owner scope mismatch")
        local_ids = [symbol.binding_id.local_id for symbol in entry.runtime_bindings.values()]
        self.identities = _BodyIdentityAllocator(
            owner_scope=owner.owner_scope,
            declaration_owner=owner.declaration_owner or owner.owner_scope,
            next_local_id=max(local_ids, default=-1) + 1,
            ordinary_reservations={name: symbol.binding_id for name, symbol in entry.runtime_bindings.items()},
            structural_reservations={},
            input_declaration_ordinals={},
            call_occurrence_ordinals={},
            physical_owner_scope=owner.physical_owner_scope or owner.owner_scope,
        )
        self.input_effects = RootInputEffects(self.identities) if mode.allow_root_input else None
        self.compile_time = CompileTimeState(entry.compile_time.values)
        self.extension_dependencies: dict[tuple[str, ...], str] = {}
        if effects.before and len(effects.before) != len(stmts):
            raise InternalCompilerError("Internal error: compile-time effect/source alignment mismatch")
        self.compile_time_effects_before = effects.before or tuple(() for _ in stmts)
        self.state = _BodySemanticState(
            runtime_bindings=dict(entry.runtime_bindings),
            structural_bindings={},
            array_bindings={},
            array_states={},
            builder_states={},
            extension_bindings={},
            object_ids_by_binding={},
            object_states={},
            interface_input_origins=dict(entry.interface_input_origins),
            panel_member_origins={},
            panel_names=set(),
            identities=self.identities,
            changed_runtime_ids=set(),
            explicitly_assigned_runtime_ids=set(),
            lexical_iteration_ids=set(),
            clear_auto_final_output=False,
        )
        self.group_context_cursor = GroupContextAvailabilityCursor(
            {GroupContextSlot.CURRENT_GEOMETRY} if mode.geometry_mode else set()
        )
        for symbol in self.state.runtime_bindings.values():
            if symbol.typ is TYPE_OBJECT:
                object_id = self.identities.allocate_object_id()
                self.state.object_ids_by_binding[symbol.binding_id] = object_id
                self.state.object_states[object_id] = ObjectInfoState()

        self.output_names: set[str] = set()
        self.root_input_names: set[str] = self.input_effects.labels if self.input_effects else set()
        self.root_input_targets: set[str] = set()

    def run(self) -> BasicBodyCompilation:
        """Lower the root block, then publish its detached result."""
        body = self.lower_statements(self.stmts, self.state, self.compile_time, root=True)
        return self._finalize(body)

    def _finalize(self, body: IRBody) -> BasicBodyCompilation:
        """Return accepted IR, snapshots, output summary and ordered dependencies."""
        output_summary = _summarize_body_outputs(body, clear_auto_final_output=self.state.clear_auto_final_output)
        return BasicBodyCompilation(
            body,
            self.compile_time.snapshot(),
            self.state.array_snapshot(),
            output_summary,
            clear_auto_final_output=self.state.clear_auto_final_output,
            extension_dependencies=tuple(sorted(self.extension_dependencies.items())),
        )

    def _iterable_items(self, expr, active: _BodySemanticState, active_compile_time: CompileTimeState):
        """Resolve one ordinary compile-time/structural for iterable without backend materialization."""
        if isinstance(expr, ast.Name) and expr.id in active.array_bindings:
            array_id = active.array_bindings[expr.id]
            state_record = active.array_states.get(array_id)
            if state_record is None:
                raise InternalCompilerError("Internal error: structural array iterable references missing state")
            return tuple(state_record.items)
        try:
            raw = _const_eval(expr, active_compile_time.values)
        except ConstEvalUnavailable:
            raw = None
        if isinstance(raw, (list, tuple)):
            return tuple(raw)
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "range":
            raise CompileError("range(...) requires compile-time integer arguments; use repeat_range(...) for Repeat Zone loops")
        raise CompileError("for loop requires a compile-time iterable, an array, or repeat_range(...)")

    def analyze_runtime_expression(self, expr, active: _BodySemanticState, active_compile_time: CompileTimeState, statement_sink: list):
        """Analyze and lower an expression against the current active state."""
        extension_registry = self.services.extension_registry
        for builder_name in builder_ops.read_names(expr, active):
            builder_ops.ensure_current(active, builder_name, statement_sink)
        expression_inputs = self.input_effects.expression() if self.input_effects is not None else None
        environment = build_semantic_environment(
            runtime_bindings=active.runtime_bindings,
            structural_bindings=active.structural_bindings,
            structural_arrays=active.array_snapshot(),
            builder_bindings={name: state_record.state_binding_id for name, state_record in active.builder_states.items()},
            extension_bindings=active.extension_bindings,
            compile_time=active_compile_time.snapshot(),
            reserved_name_labels=self.entry.reserved_name_labels,
            callable_environment=self.services.callable_environment,
            object_semantics=active.object_snapshot(),
            available_group_context_slots=self.group_context_cursor.snapshot(),
            source_callable_session=self.services.source_callable_session,
            source_definition_owner=self.owner.source_definition_owner or self.owner.declaration_owner or self.owner.owner_scope,
            source_owner_scope=self.owner.owner_scope,
            source_call_site_allocator=self.identities.allocate_call_site_id,
            extension_call_site_allocator=self.identities.allocate_extension_call_site_id,
            physical_owner_scope=self.identities.physical_owner_scope,
            helper_namespace=self.owner.helper_namespace,
            extension_registry=extension_registry,
            runtime_role=self.mode.runtime_role,
            lexical_owned_names=self.entry.lexical_owned_names,
            lexical_callable_aliases=self.entry.lexical_callable_aliases,
            root_input_effects=expression_inputs,
        )
        analysis = analyze_expression(expr, environment)
        if analysis.object_semantics is None:
            raise InternalCompilerError("Internal error: body expression analysis lost Object semantic registry")
        if extension_registry is not None:
            for owner_key in analysis.used_extension_owners:
                fingerprint = extension_registry.owner_fingerprint(owner_key)
                previous = self.extension_dependencies.get(owner_key)
                if previous is not None and previous != fingerprint:
                    raise InternalCompilerError("Internal error: one extension owner produced conflicting fingerprints")
                self.extension_dependencies[owner_key] = fingerprint
        root_fact = analysis.facts[expr]
        self.group_context_cursor.replace(analysis.available_group_context_slots)
        if root_fact.semantic_payload is not None:
            return _AnalyzedBodyExpression(
                None,
                root_fact.result_shape,
                analysis.object_semantics,
                analysis,
                root_fact.semantic_payload,
                expression_inputs,
            )
        accepted_nodes = set() if expression_inputs is not None else None
        program = lower_analyzed_expression(expr, analysis, accepted_nodes=accepted_nodes)
        if expression_inputs is not None:
            expression_inputs.commit(
                {op.binding_id for op in program.operations if isinstance(op, IRBinding)},
                statement_sink, accepted_nodes)

        return _AnalyzedBodyExpression(
            program,
            root_fact.result_shape,
            analysis.object_semantics,
            analysis,
        )

    def persist_extension_payload(
        self,
        analyzed: _AnalyzedBodyExpression,
        active: _BodySemanticState,
        statements: list,
    ) -> tuple[ExtensionSemanticPayload, IRBindLeaves | None]:
        """Snapshot live transient semantic dependencies into fresh hidden body bindings."""
        payload = analyzed.semantic_payload
        if payload is None or analyzed.analysis is None:
            raise InternalCompilerError("Internal error: extension persistence requires analyzed semantic payload")
        transient = [
            dependency
            for dependency in payload.dependencies
            if not dependency.is_persistent
        ]
        carrier = None
        carrier_values: tuple[IRValue, ...] = ()
        accepted_nodes = set() if analyzed.root_input_effects is not None else None
        if transient:
            carrier, carrier_values = lower_analyzed_dependency_sources(
                analyzed.analysis,
                tuple((dependency.source, dependency.typ) for dependency in transient),
                accepted_nodes=accepted_nodes,
            )
            if len(carrier_values) != len(transient):
                raise InternalCompilerError("Internal error: extension dependency carrier result count changed")

        if analyzed.root_input_effects is not None:
            used = {dependency.source for dependency in payload.dependencies if dependency.is_persistent}
            if carrier is not None:
                used.update(op.binding_id for op in carrier.operations if isinstance(op, IRBinding))
            analyzed.root_input_effects.commit(used, statements, accepted_nodes)
        transient_values = iter(carrier_values)
        normalized: list[ExtensionDependencySource] = []
        leaf_bindings: list[IRLeafBinding] = []
        for dependency in payload.dependencies:
            if dependency.is_persistent:
                normalized.append(dependency)
                continue
            source_value = next(transient_values)
            binding_id = self.identities.allocate_binding_id()
            normalized.append(ExtensionDependencySource(binding_id, dependency.typ))
            leaf_bindings.append(IRLeafBinding(source_value, binding_id, dependency.typ))

        persistent_payload = ExtensionSemanticPayload(
            payload.type_spec,
            payload.value,
            tuple(normalized),
        )
        statement = None
        if leaf_bindings:
            if carrier is None:
                raise InternalCompilerError("Internal error: extension persistence lost its dependency carrier")
            statement = IRBindLeaves(carrier, tuple(leaf_bindings))
        return persistent_payload, statement

    def accept_expression(self, expr, active: _BodySemanticState, active_compile_time: CompileTimeState, statement_sink: list):
        """Accept runtime IR and adopt its detached Object snapshot."""
        analyzed = self.analyze_runtime_expression(expr, active, active_compile_time, statement_sink)
        if analyzed.semantic_payload is not None:
            raise CompileError("Package-defined semantic value cannot be used where a runtime value is required")
        active.adopt_object_snapshot(analyzed.object_semantics)
        return analyzed

    def build_contextual_call_program(self, call, active, active_compile_time, statement_sink, *, builtin_name):
        """Build one contextual geometry statement from existing typed builtin semantics."""
        runtime_sources = []

        def add_runtime(child, parameter_name, context):
            if isinstance(child, ast.Name) and child.id == "__nodeforge_current_geometry__":
                runtime_sources.append(None)
                return NFType.GEOMETRY
            analyzed = self.analyze_runtime_expression(child, active, active_compile_time, statement_sink)
            if not isinstance(analyzed.result_shape, RuntimeResultShape) or not isinstance(analyzed.program.result, IRValue):
                if isinstance(analyzed.result_shape, TupleResultShape):
                    raise CompileError(
                        f"{context} received a tuple of {len(analyzed.result_shape.items)} values; "
                        "unpack it or select an element by a compile-time index"
                    )
                if isinstance(analyzed.result_shape, NamedOutputsResultShape):
                    raise CompileError(f"Named multi-output results are structural and cannot be used in {context}")
                if context == "store() value" and isinstance(analyzed.result_shape, ArrayResultShape):
                    raise CompileError("store() value cannot be an array")
                raise CompileError(f"{context} requires a runtime value")
            active.adopt_object_snapshot(analyzed.object_semantics)
            runtime_sources.append(analyzed.program)
            return analyzed.result_shape.typ

        if builtin_name == "store_named_attribute":
            semantics = analyze_contextual_store_call(call, active_compile_time.values, add_runtime)
        else:
            semantics = analyze_contextual_set_position_call(call, active_compile_time.values, add_runtime)
        operations = []
        arguments = []
        next_id = 0
        for operand_meta, source in zip(semantics.operands, runtime_sources):
            if source is None:
                value = IRValue(next_id, NFType.GEOMETRY)
                next_id += 1
                operations.append(IRContextRead(value, 1, GroupContextSlot.CURRENT_GEOMETRY))
            else:
                rebased = _rebase_ir_data(source, next_id)
                operations.extend(rebased.operations)
                value = rebased.result
                if not isinstance(value, IRValue):
                    raise InternalCompilerError("Internal error: contextual builtin operand lowered to structural result")
                next_id += _program_value_extent(source)
            if value.typ != operand_meta.typ:
                raise InternalCompilerError("Internal error: contextual builtin operand type changed during lowering")
            arguments.append(IRCallArgument(operand_meta.parameter_name, value))
        if not hasattr(semantics.result, "typ") or semantics.result.typ is not NFType.GEOMETRY:
            raise InternalCompilerError("Internal error: contextual geometry builtin must return Geometry")
        result = IRValue(next_id, NFType.GEOMETRY)
        operations.append(
            IRCall(
                (result,),
                0,
                IRCallableTarget(IRCallableKind.BUILTIN, builtin_name),
                tuple(arguments),
                tuple(semantics.options),
            )
        )
        operations.append(IRContextWrite(0, GroupContextSlot.CURRENT_GEOMETRY, result))
        return IRProgram(tuple(operations), result)

    def lower_statements(
        self, source_stmts, active: _BodySemanticState, active_compile_time: CompileTimeState, *,
        control_policy=None, repeat_merge_ids=None, repeat_merge_symbols=(),
        runtime_if_builder_baseline=None, root=False,
    ) -> IRBody:
        """Lower one source block with its own cursor and explicit active state."""
        cursor = _BlockCursor(
            active, active_compile_time, control_policy, repeat_merge_ids,
            repeat_merge_symbols, runtime_if_builder_baseline, root,
        )
        for index, stmt in enumerate(source_stmts):
            if root:
                binding_ops.replay_compile_time_effects(self.compile_time_effects_before[index], active, active_compile_time)
            is_final = root and index == len(source_stmts) - 1
            if isinstance(stmt, ast.If):
                lower_if(cursor, stmt, terminal_return_shape=self.mode.terminal_return_shape,
                         accept_expression=self.accept_expression, lower_block=self.lower_statements)
            elif isinstance(stmt, ast.For):
                self._lower_for(cursor, stmt)
            elif isinstance(stmt, ast.Assign):
                lower_assign(self, cursor, stmt)
            elif isinstance(stmt, ast.AugAssign):
                lower_augassign(cursor, stmt, reserved_name_labels=self.entry.reserved_name_labels,
                                accept_expression=self.accept_expression)
            elif isinstance(stmt, ast.Expr):
                lower_expr(self, cursor, stmt, is_final)
            elif isinstance(stmt, ast.Return):
                lower_return(cursor, stmt, is_final, terminal_return_shape=self.mode.terminal_return_shape,
                             accept_expression=self.accept_expression)
            else:
                raise CompileError("Unsupported statement")
        if root:
            binding_ops.replay_compile_time_effects(self.effects.trailing, active, active_compile_time)
        return IRBody(tuple(cursor.statements), root_input_authored=root and bool(self.input_effects and self.input_effects.authored))

    def _lower_for(self, cursor: _BlockCursor, stmt: ast.For) -> None:
        """Lower an ordinary or runtime Repeat loop."""
        active = cursor.active
        active_compile_time = cursor.active_compile_time
        statements = cursor.statements
        control_policy = cursor.control_policy
        repeat_merge_ids = cursor.repeat_merge_ids
        repeat_merge_symbols = cursor.repeat_merge_symbols
        runtime_if_builder_baseline = cursor.runtime_if_builder_baseline
        parsed = parse_repeat_range_for(stmt)
        if parsed is None and self.mode.terminal_return_shape is not None:
            # A one-argument range over a runtime parameter uses the
            # existing Repeat Zone contract; static ranges still unroll.
            iterator = stmt.iter
            if (isinstance(iterator, ast.Call)
                    and isinstance(iterator.func, ast.Name)
                    and iterator.func.id == 'range'
                    and len(iterator.args) == 1 and not iterator.keywords
                    and not stmt.orelse and isinstance(stmt.target, ast.Name)
                    and isinstance(iterator.args[0], ast.Name)
                    and iterator.args[0].id in active.runtime_bindings
                    # A constant proven at this exact source point must
                    # keep ordinary range() unrolling, even if its
                    # assignment also has a runtime binding.
                    and not (type(active_compile_time.get(iterator.args[0].id)) is int)):
                parsed = iterator.args[0], stmt.body, stmt.target.id
        if parsed is None:
            unpacking_target_names = _unpacking_loop_target_names(
                stmt.target, stmt.body,
                structural_iterable=isinstance(stmt.iter, ast.Name) and stmt.iter.id in active.array_bindings,
            )
            iterable_items = self._iterable_items(stmt.iter, active, active_compile_time)
            target_names = unpacking_target_names or _ordinary_for_target_names(stmt.target)
            for name in target_names:
                validate_runtime_binding_target(
                    name, self.entry.reserved_name_labels, temporary_loop_target=True,
                )
                if name in active.builder_states:
                    raise CompileError("Cannot assign over geometry_builder binding")

            lexical_snapshots = {
                name: binding_ops.snapshot_lexical_name(active, active_compile_time, name)
                for name in target_names
            }
            missing = object()
            ordinary_reservations = {
                name: self.identities.ordinary_reservations.get(name, missing)
                for name in target_names
            }
            structural_reservations = {
                name: {
                    key: value
                    for key, value in self.identities.structural_reservations.items()
                    if key[0] == name
                }
                for name in target_names
            }
            temp_binding_ids = {name: self.identities.allocate_binding_id() for name in target_names}
            for name in target_names:
                self.identities.ordinary_reservations[name] = temp_binding_ids[name]
                for key in list(self.identities.structural_reservations):
                    if key[0] == name:
                        self.identities.structural_reservations.pop(key)

            try:
                for item in iterable_items:
                    if len(target_names) == 1:
                        assignments = (item,)
                    else:
                        if isinstance(item, StructuralArrayRef):
                            item = active.array_states[item.array_id].items
                        if not isinstance(item, (list, tuple)):
                            raise CompileError(f"Cannot unpack scalar compile-time loop item into {len(target_names)} names")
                        if len(item) != len(target_names):
                            raise CompileError(f"Tuple unpacking expected {len(target_names)} values, got {len(item)}")
                        assignments = tuple(item)
                    prelude = []
                    for name, value in zip(target_names, assignments):
                        bound = binding_ops.bind_loop_item(
                            active,
                            active_compile_time,
                            name, value,
                            temp_binding_ids[name],
                            reserved_name_labels=self.entry.reserved_name_labels,
                            materialize_literal=unpacking_target_names is not None,
                        )
                        if bound is not None:
                            prelude.append(bound)
                    cursor.emit_many(prelude)
                    lowered = self.lower_statements(
                        stmt.body,
                        active,
                        active_compile_time,
                        control_policy=control_policy,
                        repeat_merge_ids=repeat_merge_ids,
                        repeat_merge_symbols=repeat_merge_symbols,
                        runtime_if_builder_baseline=runtime_if_builder_baseline,
                        root=False,
                    )
                    statements.extend(lowered.statements)
            finally:
                for name in target_names:
                    active.changed_runtime_ids.discard(temp_binding_ids[name])
                    binding_ops.clear_binding_object(active, temp_binding_ids[name])
                    binding_ops.restore_lexical_name(
                        active,
                        active_compile_time,
                        name,
                        lexical_snapshots[name],
                    )
                    for key in list(self.identities.structural_reservations):
                        if key[0] == name:
                            temp_id = self.identities.structural_reservations.pop(key)
                            active.changed_runtime_ids.discard(temp_id)
                            binding_ops.clear_binding_object(active, temp_id)
                    self.identities.structural_reservations.update(structural_reservations[name])
                    previous = ordinary_reservations[name]
                    if previous is missing:
                        self.identities.ordinary_reservations.pop(name, None)
                    else:
                        self.identities.ordinary_reservations[name] = previous
            return
        iterations_expr, repeat_body, iteration_name = parsed
        validate_runtime_binding_target(
            iteration_name, self.entry.reserved_name_labels, temporary_loop_target=True,
        )
        repeat_compile_time = active_compile_time.fork()
        # The index is a runtime lexical binding inside the Repeat Zone.
        # In particular, a module constant with this name must not fold
        # conditions in the loop body before runtime expression analysis.
        repeat_compile_time.discard(iteration_name)
        try:
            repeat_count_constant = _const_eval(iterations_expr, repeat_compile_time.values)
        except ConstEvalUnavailable:
            repeat_count_constant = None
        if isinstance(repeat_count_constant, int) and not isinstance(repeat_count_constant, bool):
            count_value = IRValue(0, NFType.INT)
            iterations = _AnalyzedBodyExpression(
                IRProgram((IRLiteral(count_value, 0, repeat_count_constant),), count_value),
                RuntimeResultShape(NFType.INT),
                active.object_snapshot(),
            )
        else:
            iterations = self.accept_expression(iterations_expr, active, active_compile_time, statements)
            if not isinstance(iterations.result_shape, RuntimeResultShape) or iterations.result_shape.typ is not NFType.INT:
                raise CompileError("repeat_range(n) expects an Int value")

        if repeat_body_has_nonruntime_for(repeat_body):
            # Preserve the current Repeat grammar as a controlled frontend diagnostic.
            repeat_mutation_names(repeat_body, builder_names=active.builder_states)
            raise CompileError("repeat_range body supports assignments, builder methods, if blocks, and nested repeat_range loops")
        repeat_region = ast.Module(body=list(repeat_body), type_ignores=[])
        for builder_name in builder_ops.read_names(repeat_region, active):
            builder_ops.ensure_current(active, builder_name, statements)
        candidate_names = repeat_mutation_names(repeat_body, builder_names=active.builder_states)
        for name in candidate_names:
            if name in active.extension_bindings:
                raise CompileError(
                    f"repeat_range cannot carry or rebind package semantic value {name!r}"
                )
        state_records = []
        entry_symbols = dict(active.runtime_bindings)
        builder_state_ids = set()
        for name in candidate_names:
            builder_state = active.builder_states.get(name)
            if builder_state is not None:
                builder_ops.ensure_current(active, name, statements)
                builder_state = active.builder_states[name]
                builder_state_ids.add(builder_state.state_binding_id)
                state_records.append(
                    IRRepeatState(
                        binding_id=builder_state.state_binding_id,
                        source_name=name,
                        typ=NFType.GEOMETRY,
                        publish_to_parent=True,
                    )
                )
                continue
            symbol = entry_symbols.get(name)
            if symbol is None:
                continue
            if physical_type(symbol.typ) not in REPEAT_ITEM_TYPES:
                raise CompileError(f"repeat_range state {name!r} has unsupported type {symbol.typ}")
            state_records.append(
                IRRepeatState(
                    binding_id=symbol.binding_id,
                    source_name=name,
                    typ=symbol.typ,
                    publish_to_parent=symbol.binding_id not in active.lexical_iteration_ids,
                )
            )
        if not state_records:
            raise CompileError("repeat_range loop must update at least one existing variable or geometry_builder")
        state_names = [record.source_name for record in state_records]
        if iteration_name in state_names:
            raise CompileError("repeat_range loop index name cannot also be a state variable")

        iteration_binding_id = self.identities.allocate_binding_id()
        repeat_state = active.fork()
        repeat_state.runtime_bindings = dict(active.runtime_bindings)
        repeat_state.structural_bindings = dict(active.structural_bindings)
        repeat_state.object_ids_by_binding = dict(active.object_ids_by_binding)
        for record in state_records:
            if record.binding_id in builder_state_ids:
                repeat_state.builder_states[record.source_name] = GeometryBuilderState(record.binding_id, (), True)
            else:
                repeat_state.runtime_bindings[record.source_name] = RuntimeBindingSymbol(record.binding_id, record.typ)
        repeat_state.runtime_bindings[iteration_name] = RuntimeBindingSymbol(iteration_binding_id, NFType.INT)
        repeat_state.lexical_iteration_ids.add(iteration_binding_id)
        repeat_ir_body = self.lower_statements(
            repeat_body,
            repeat_state,
            repeat_compile_time,
            control_policy=BranchMergePolicy.REPEAT,
            repeat_merge_ids=tuple(record.binding_id for record in state_records),
            repeat_merge_symbols=tuple(
                RuntimeMergeSymbol(record.binding_id, record.source_name, record.typ)
                for record in state_records
            ),
            root=False,
        )
        for record in state_records:
            if record.binding_id in builder_state_ids:
                exit_builder = repeat_state.builder_states.get(record.source_name)
                if exit_builder is None or exit_builder.state_binding_id != record.binding_id:
                    raise InternalCompilerError(f"Internal error: missing GeometryBuilder Repeat state {record.source_name!r} after semantic body")
                continue
            exit_symbol = repeat_state.runtime_bindings.get(record.source_name)
            if exit_symbol is None:
                raise InternalCompilerError(f"Internal error: missing Repeat state {record.source_name!r} after semantic body")
            require_repeat_state_assignment(record.source_name, record.typ, exit_symbol.typ)
        repeat = IRRepeat(iterations.program, iteration_binding_id, iteration_name, tuple(state_records), repeat_ir_body)
        cursor.emit(repeat)
        # The runtime index exists only in the loop's lexical scope.
        # Publish other body CT effects while restoring the enclosing
        # binding (including a module constant of the same name).
        if active_compile_time.contains(iteration_name):
            repeat_compile_time.bind(iteration_name, active_compile_time.get(iteration_name))
        else:
            repeat_compile_time.discard(iteration_name)
        active_compile_time.replace(repeat_compile_time)
        for record in state_records:
            if not record.publish_to_parent:
                continue
            if record.binding_id in builder_state_ids:
                active.builder_states[record.source_name] = GeometryBuilderState(record.binding_id, (), True)
                active.changed_runtime_ids.add(record.binding_id)
                continue
            active.runtime_bindings[record.source_name] = RuntimeBindingSymbol(record.binding_id, record.typ)
            active.changed_runtime_ids.add(record.binding_id)
            binding_ops.clear_binding_object(active, record.binding_id)
            active.interface_input_origins.pop(record.binding_id, None)


def lower_basic_body(
    stmts: Sequence[ast.stmt], *,
    owner: BodyOwner, entry: BodyEntryState,
    effects: CompileTimeEffects, services: BodyServices, mode: BodyMode,
) -> BasicBodyCompilation:
    """Lower one whole eligible source body to compiler-owned structured Semantic IR."""
    return BodyLowerer(stmts, owner=owner, entry=entry, effects=effects, services=services, mode=mode).run()


__all__ = ["BasicBodyCompilation", "BodyOutputSummary", "lower_basic_body"]
