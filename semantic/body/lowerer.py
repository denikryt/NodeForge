"""Construct compiler-owned Semantic IR for executable function bodies.

The lowering attempt owns shared expression services, identities, entry state and
body results. Statement handlers operate on a recursive block cursor. Unsupported
categories reject the complete body before Blender lowering begins.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, fields, is_dataclass, replace
from typing import Sequence, cast

from ..expression_facts import SemanticEnvironment
from ..services import ExtensionRegistryView
from ..root_inputs import RootInputExpressionEffects

from . import bindings as binding_ops, builders as builder_ops
from .context import BodyOwner, BodyEntryState, CompileTimeEffects, BodyServices, BodyMode
from .state import _AnalyzedBodyExpression, _BodyIdentityAllocator, _BodySemanticState
from .statements import _BlockCursor, lower_assign, lower_augassign, lower_expr, lower_for, lower_if, lower_return

from ..builtin_calls import (
    BuiltinCallSemantics, analyze_contextual_store_call,
    analyze_contextual_set_position_call,
)
from ..constants import TYPE_OBJECT
from ..compile_time import CompileTimeSnapshot, CompileTimeState
from ...core.errors import CompileError, InternalCompilerError
from ..extension_semantics import ExtensionDependencySource, ExtensionSemanticPayload
from ...core.nf_types import NFType
from ...core.class_types import RuntimeType
from ..group_context import GroupContextAvailabilityCursor, GroupContextSlot
from ..analysis import analyze_expression, build_semantic_environment
from ..ir import (
    IRBodyStatement, IRAssign,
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
    IRLeafBinding,
    IRIf,
    IRRepeat,
    IROutput,
    IRProgram,
    IRValue,
    IRBinding,
)
from ..lowering import lower_analyzed_dependency_sources, lower_analyzed_expression
from ..values import (
    ArrayResultShape,
    NamedOutputsResultShape,
    ObjectInfoState,
    RuntimeResultShape,
    StructuralArraySnapshot,
    TupleResultShape,
)

from ..root_inputs import RootInputEffects, validate_root_inputs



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
        self.state = self._initial_body_state(entry)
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

    def _initial_body_state(self, entry: BodyEntryState) -> _BodySemanticState:
        """Create the root's mutable domains around the already allocated shared identities."""
        return _BodySemanticState(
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

    def _runtime_expression_environment(
        self, expr: ast.expr, active: _BodySemanticState, active_compile_time: CompileTimeState,
        statement_sink: list[IRBodyStatement], extension_registry: ExtensionRegistryView | None,
    ) -> tuple[SemanticEnvironment, RootInputExpressionEffects | None]:
        """Materialize required builders before capturing the expression's immutable environment."""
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
        return environment, expression_inputs

    def analyze_runtime_expression(
        self, expr: ast.expr, active: _BodySemanticState, active_compile_time: CompileTimeState,
        statement_sink: list[IRBodyStatement],
    ) -> _AnalyzedBodyExpression:
        """Analyze and lower an expression against the current active state."""
        extension_registry = self.services.extension_registry
        environment, expression_inputs = self._runtime_expression_environment(
            expr, active, active_compile_time, statement_sink, extension_registry,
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

    def _persist_dependency_bindings(
        self, payload: ExtensionSemanticPayload, carrier_values: tuple[IRValue, ...],
    ) -> tuple[ExtensionSemanticPayload, list[IRLeafBinding]]:
        """Allocate hidden bindings only for transient dependencies in their original order."""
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
        return persistent_payload, leaf_bindings

    def persist_extension_payload(
        self,
        analyzed: _AnalyzedBodyExpression,
        active: _BodySemanticState,
        statements: list[IRBodyStatement],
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
        persistent_payload, leaf_bindings = self._persist_dependency_bindings(payload, carrier_values)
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

    def _contextual_geometry_program(
        self, semantics: BuiltinCallSemantics, runtime_sources: list[IRProgram | None], builtin_name: str,
    ) -> IRProgram:
        """Rebase accepted operands before emitting the contextual read, call and write."""
        operations = []
        arguments = []
        next_id = 0
        for operand_meta, source in zip(semantics.operands, runtime_sources):
            if source is None:
                value = IRValue(next_id, NFType.GEOMETRY)
                next_id += 1
                operations.append(IRContextRead(value, 1, GroupContextSlot.CURRENT_GEOMETRY))
            else:
                # Dataclass rebasing preserves the admitted IRProgram record type.
                rebased = cast(IRProgram, _rebase_ir_data(source, next_id))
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


    def build_contextual_call_program(
        self, call: ast.Call, active: _BodySemanticState, active_compile_time: CompileTimeState,
        statement_sink: list[IRBodyStatement], *, builtin_name: str,
    ) -> IRProgram:
        """Build one contextual geometry statement from existing typed builtin semantics."""
        runtime_sources: list[IRProgram | None] = []

        def add_runtime(child: ast.expr, parameter_name: str | None, context: str) -> RuntimeType:
            """Acquire each contextual operand once, including the implicit Geometry source."""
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
        return self._contextual_geometry_program(semantics, runtime_sources, builtin_name)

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
                lower_for(self, cursor, stmt)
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


def lower_basic_body(
    stmts: Sequence[ast.stmt], *,
    owner: BodyOwner, entry: BodyEntryState,
    effects: CompileTimeEffects, services: BodyServices, mode: BodyMode,
) -> BasicBodyCompilation:
    """Lower one whole eligible source body to compiler-owned structured Semantic IR."""
    return BodyLowerer(stmts, owner=owner, entry=entry, effects=effects, services=services, mode=mode).run()


__all__ = ["BasicBodyCompilation", "BodyOutputSummary", "lower_basic_body"]
