"""Per-block statement state, control flow, and small statement handlers."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import Callable, Mapping

from ...compiler_identities import BindingId
from ...errors import CompileError, InternalCompilerError
from ...extensions.semantics import ExtensionSemanticPayload
from ..class_types import RuntimeType
from ..compile_time import CompileTimeState
from ..consteval import ConstEvalUnavailable, _const_eval
from ..control_flow import BranchMergePolicy, RuntimeIfResult, RuntimeMergeSymbol, lower_runtime_if, require_repeat_state_assignment
from ..ir import IRAssign, IRBody, IROutput, IRValue
from ..runtime_bindings import RuntimeBindingSymbol, validate_runtime_binding_target
from ..source_callables import LocalReturnShape
from ..values import ArrayResultShape, NamedOutputsResultShape, RuntimeResultShape, SemanticResultShape, TupleResultShape
from . import bindings as binding_ops
from . import builders as builder_ops
from .state import _AnalyzedBodyExpression, _BodySemanticState


@dataclass
class _BlockCursor:
    """Own the working IR and policy for one recursive source block."""

    active: _BodySemanticState
    active_compile_time: CompileTimeState
    control_policy: BranchMergePolicy | None
    repeat_merge_ids: tuple[BindingId, ...] | None
    repeat_merge_symbols: tuple[RuntimeMergeSymbol, ...]
    runtime_if_builder_baseline: dict[str, BindingId] | None
    root: bool
    statements: list = field(default_factory=list, init=False)
    repeat_type_by_binding_id: dict[BindingId, RuntimeType] = field(init=False)

    def __post_init__(self) -> None:
        """Index the carried types once at the block boundary."""
        self.repeat_type_by_binding_id = (
            {symbol.binding_id: symbol.typ for symbol in self.repeat_merge_symbols}
            if self.control_policy is BranchMergePolicy.REPEAT
            else {}
        )

    def emit(self, statement) -> None:
        """Append executable IR and make its backend auto-output result authoritative."""
        self.statements.append(statement)
        self.active.clear_auto_final_output = False

    def emit_many(self, items) -> None:
        """Append executable IR while preserving a frontend-only clear across an empty batch."""
        items = tuple(items)
        self.statements.extend(items)
        if items:
            self.active.clear_auto_final_output = False

    def validate_repeat_state_rebinding(
        self,
        name: str,
        assigned: SemanticResultShape,
    ) -> None:
        """Reject type or binding-category changes before mutating a Repeat carried state."""
        current = self.active.runtime_bindings.get(name)
        if current is None:
            return
        expected_type = self.repeat_type_by_binding_id.get(current.binding_id)
        if expected_type is None:
            return
        if isinstance(assigned, RuntimeResultShape):
            require_repeat_state_assignment(name, expected_type, assigned.typ)
            return
        if isinstance(assigned, ArrayResultShape):
            actual = "ARRAY"
        elif isinstance(assigned, TupleResultShape):
            actual = "TUPLE"
        elif isinstance(assigned, NamedOutputsResultShape):
            actual = "NAMED_OUTPUTS"
        else:
            raise InternalCompilerError("Internal error: unsupported semantic assignment result shape")
        raise CompileError(f"repeat_range state {name!r} changed type from {expected_type} to {actual}")

    def validate_repeat_extension_rebinding(
        self,
        name: str, analyzed: _AnalyzedBodyExpression
    ) -> None:
        """Reject runtime-carried Repeat state changing into extension semantic ownership."""
        if analyzed.semantic_payload is None:
            return
        current = self.active.runtime_bindings.get(name)
        if current is None or current.binding_id not in self.repeat_type_by_binding_id:
            return
        raise CompileError(
            f"repeat_range state {name!r} cannot change from runtime state to package semantic value"
        )


def _merge_runtime_if_extension_bindings(active: _BodySemanticState, result) -> dict[str, ExtensionSemanticPayload]:
    """Join package semantic body state after the ordinary runtime-if merge is already valid."""
    base = active.extension_bindings
    true_state = result.true_state
    false_state = result.false_state

    def has_other_owner(state: _BodySemanticState, name: str) -> bool:
        """Return whether one branch owns *name* through a non-extension body category."""
        return any((
            name in state.runtime_bindings,
            name in state.structural_bindings,
            name in state.array_bindings,
            name in state.builder_states,
        ))

    merged = dict(base)
    names = set(base) | set(true_state.extension_bindings) | set(false_state.extension_bindings)
    for name in names:
        incoming = base.get(name)
        true_value = true_state.extension_bindings.get(name)
        false_value = false_state.extension_bindings.get(name)
        if true_value is not None and false_value is not None:
            if true_value != false_value:
                raise CompileError(
                    f"runtime if branches produce different package semantic values for {name!r}"
                )
            merged[name] = true_value
            continue
        if true_value is None and false_value is None:
            if incoming is not None:
                raise CompileError(
                    f"runtime if branches disagree on package semantic ownership for {name!r}"
                )
            merged.pop(name, None)
            continue
        missing_state = false_state if true_value is not None else true_state
        if incoming is not None or has_other_owner(missing_state, name):
            raise CompileError(
                f"runtime if branches disagree on package semantic ownership for {name!r}"
            )
        # One-sided branch-local semantic values do not escape the runtime join.
        merged.pop(name, None)
    return merged


def _runtime_if_invalidated_incoming_runtime_bindings(
    incoming_runtime_bindings: dict[str, RuntimeBindingSymbol],
    true_state: _BodySemanticState,
    false_state: _BodySemanticState,
) -> tuple[tuple[str, RuntimeBindingSymbol], ...]:
    """Return incoming ordinary runtime bindings that do not survive both exits.

    Survival is an identity property: both runtime exits must still expose the
    exact incoming ``BindingId`` under the same source lookup name. Ownership
    changes to structural, builder, array, or extension state therefore remove
    the stale parent runtime mapping instead of synthesizing a cross-category join.
    """
    invalidated = []
    for name, incoming in incoming_runtime_bindings.items():
        true_symbol = true_state.runtime_bindings.get(name)
        false_symbol = false_state.runtime_bindings.get(name)
        if (
            true_symbol is not None
            and false_symbol is not None
            and true_symbol.binding_id == incoming.binding_id
            and false_symbol.binding_id == incoming.binding_id
        ):
            continue
        invalidated.append((name, incoming))
    return tuple(invalidated)


def lower_if(
    cursor: _BlockCursor, stmt: ast.If, *,
    terminal_return_shape: LocalReturnShape | None,
    accept_expression: Callable[[ast.expr, _BodySemanticState, CompileTimeState, list], _AnalyzedBodyExpression],
    lower_block: Callable[..., IRBody],
) -> None:
    """Select a compile-time function branch or lower a runtime conditional."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    control_policy = cursor.control_policy
    repeat_merge_ids = cursor.repeat_merge_ids
    repeat_merge_symbols = cursor.repeat_merge_symbols
    runtime_if_builder_baseline = cursor.runtime_if_builder_baseline
    try:
        static_condition = _const_eval(stmt.test, active_compile_time.values)
    except (ConstEvalUnavailable, CompileError):
        static_condition = None
    if terminal_return_shape is not None and type(static_condition) is bool:
        # Reachability must agree with source call-graph analysis.
        # Do not generate runtime IF nodes for compile-time branches.
        chosen = stmt.body if static_condition else stmt.orelse
        selected_body = lower_block(
            chosen, active, active_compile_time,
            control_policy=control_policy,
            repeat_merge_ids=repeat_merge_ids,
            repeat_merge_symbols=repeat_merge_symbols,
            runtime_if_builder_baseline=runtime_if_builder_baseline,
            root=False,
        )
        cursor.emit_many(selected_body.statements)
        return
    _lower_runtime_if(cursor, stmt, accept_expression=accept_expression, lower_block=lower_block)


def _lower_runtime_if(
    cursor: _BlockCursor, stmt: ast.If, *,
    accept_expression: Callable[[ast.expr, _BodySemanticState, CompileTimeState, list], _AnalyzedBodyExpression],
    lower_block: Callable[..., IRBody],
) -> None:
    """Prepare shared builder inputs and lower both forked runtime branches."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    control_policy = cursor.control_policy
    repeat_merge_ids = cursor.repeat_merge_ids
    repeat_merge_symbols = cursor.repeat_merge_symbols
    policy = control_policy or BranchMergePolicy.TOP_LEVEL
    if policy is BranchMergePolicy.TOP_LEVEL:
        branch_region = tuple(stmt.body) + tuple(stmt.orelse)
        replaced_names = builder_ops.constructor_targets(branch_region)
        module = ast.Module(body=list(branch_region), type_ignores=[])
        for builder_name in builder_ops.read_names(module, active):
            if builder_name not in replaced_names:
                builder_ops.ensure_current(active, builder_name, statements)
    branch_builder_baseline = {
        name: state_record.state_binding_id
        for name, state_record in active.builder_states.items()
    }
    def branch_has_fresh_builder_identity(branch_state: _BodySemanticState) -> bool:
        if policy is not BranchMergePolicy.TOP_LEVEL:
            return False
        for builder_name, state_record in branch_state.builder_states.items():
            inherited_id = branch_builder_baseline.get(builder_name)
            if inherited_id is None or state_record.state_binding_id != inherited_id:
                return True
        return False

    incoming_runtime_bindings = dict(active.runtime_bindings)
    result = lower_runtime_if(
        stmt,
        base_state=active,
        compile_time=active_compile_time,
        policy=policy,
        analyze_condition=lambda expr, branch_state, branch_compile_time: accept_expression(
            expr, branch_state, branch_compile_time, statements
        ),
        lower_branch=lambda branch, branch_state, branch_compile_time, branch_policy: lower_block(
            branch,
            branch_state,
            branch_compile_time,
            control_policy=branch_policy,
            repeat_merge_ids=repeat_merge_ids,
            repeat_merge_symbols=repeat_merge_symbols,
            runtime_if_builder_baseline=branch_builder_baseline,
            root=False,
        ),
        merge_binding_ids=repeat_merge_ids,
        merge_symbols=repeat_merge_symbols,
        identity_assignment_merge_eligible=lambda true_state, false_state: (
            branch_has_fresh_builder_identity(true_state)
            or branch_has_fresh_builder_identity(false_state)
        ),
    )
    _publish_runtime_if(cursor, result, policy, branch_builder_baseline, incoming_runtime_bindings)


def _publish_runtime_if(
    cursor: _BlockCursor,
    result: RuntimeIfResult,
    policy: BranchMergePolicy,
    branch_builder_baseline: dict[str, BindingId],
    incoming_runtime_bindings: dict[str, RuntimeBindingSymbol],
) -> None:
    """Validate convergence and publish the existing runtime/CT merge in order."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    # A builder identity created/replaced independently in both runtime branches is not
    # mergeable as one frontend identity. Preserve the diagnostic instead of silently
    # treating two fresh branch-local identities as equivalent. One-sided branch-local
    # construction is discarded with its branch state.
    if policy is BranchMergePolicy.TOP_LEVEL:
        common_builder_names = set(result.true_state.builder_states) & set(result.false_state.builder_states)
        for builder_name in sorted(common_builder_names):
            inherited_id = branch_builder_baseline.get(builder_name)
            true_id = result.true_state.builder_states[builder_name].state_binding_id
            false_id = result.false_state.builder_states[builder_name].state_binding_id
            true_is_local = inherited_id is None or true_id != inherited_id
            false_is_local = inherited_id is None or false_id != inherited_id
            if true_is_local and false_is_local:
                raise CompileError("geometry_builder cannot escape script scope")

    merged_extension_bindings = _merge_runtime_if_extension_bindings(active, result)
    cursor.emit(result.statement)
    active_compile_time.replace(result.merged_compile_time)
    active.extension_bindings = merged_extension_bindings

    invalidated_runtime_bindings = _runtime_if_invalidated_incoming_runtime_bindings(
        incoming_runtime_bindings, result.true_state, result.false_state
    )
    for name, incoming_symbol in invalidated_runtime_bindings:
        current = active.runtime_bindings.get(name)
        if current is None or current.binding_id != incoming_symbol.binding_id:
            raise InternalCompilerError(
                "Internal error: runtime-if parent binding changed before convergence publication"
            )
        active.runtime_bindings.pop(name)
        binding_ops.clear_binding_object(active, incoming_symbol.binding_id)
        active.interface_input_origins.pop(incoming_symbol.binding_id, None)

    # Runtime merge publication is independent of compile-time state.
    for merge in result.statement.merges:
        builder_state = active.builder_states.get(merge.source_name)
        if builder_state is not None and builder_state.state_binding_id == merge.binding_id:
            active.changed_runtime_ids.add(merge.binding_id)
            continue
        active.runtime_bindings[merge.source_name] = RuntimeBindingSymbol(merge.binding_id, merge.typ)
        active.structural_bindings.pop(merge.source_name, None)
        active.array_bindings.pop(merge.source_name, None)
        active.extension_bindings.pop(merge.source_name, None)
        active.changed_runtime_ids.add(merge.binding_id)
        active.explicitly_assigned_runtime_ids.add(merge.binding_id)
        binding_ops.clear_binding_object(active, merge.binding_id)
        active.interface_input_origins.pop(merge.binding_id, None)


def lower_augassign(
    cursor: _BlockCursor, stmt: ast.AugAssign, *, reserved_name_labels: Mapping[str, str],
    accept_expression: Callable[[ast.expr, _BodySemanticState, CompileTimeState, list], _AnalyzedBodyExpression],
) -> None:
    """Rewrite a simple augmented assignment and publish its runtime binding."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    if not isinstance(stmt.target, ast.Name):
        raise CompileError("Only simple augmented assignments like name += value are supported")
    target = stmt.target.id
    validate_runtime_binding_target(target, reserved_name_labels)
    current = active.runtime_bindings.get(target)
    if current is None and (target in active.structural_bindings or target in active.array_bindings):
        bin_expr = ast.BinOp(left=ast.Name(id=target, ctx=ast.Load()), op=stmt.op, right=stmt.value)
        accept_expression(bin_expr, active, active_compile_time, statements)
        raise InternalCompilerError("Internal error: structural augmented assignment unexpectedly produced a runtime value")
    if current is None:
        raise CompileError(f"Unknown name for augmented assignment: {target}")
    bin_expr = ast.BinOp(left=ast.Name(id=target, ctx=ast.Load()), op=stmt.op, right=stmt.value)
    analyzed = accept_expression(bin_expr, active, active_compile_time, statements)
    if not isinstance(analyzed.result_shape, RuntimeResultShape) or not isinstance(analyzed.program.result, IRValue):
        raise InternalCompilerError("Internal error: augmented assignment lowered to a structural result")
    active_compile_time.discard(target)
    cursor.validate_repeat_state_rebinding(target, analyzed.result_shape)
    symbol = binding_ops.bind_runtime(active, target, analyzed.result_shape, changed=True)
    active.explicitly_assigned_runtime_ids.add(symbol.binding_id)
    cursor.emit(IRAssign(symbol.binding_id, target, analyzed.program))


def lower_return(
    cursor: _BlockCursor, stmt: ast.Return, is_final: bool, *, terminal_return_shape: LocalReturnShape | None,
    accept_expression: Callable[[ast.expr, _BodySemanticState, CompileTimeState, list], _AnalyzedBodyExpression],
) -> None:
    """Emit terminal function outputs under the existing return contract."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    root = cursor.root
    if not root or terminal_return_shape is None or not is_final:
        raise CompileError("return is permitted only as a function's final statement")
    for element in terminal_return_shape.elements:
        analyzed = accept_expression(element.expression, active, active_compile_time, statements)
        if not isinstance(analyzed.result_shape, RuntimeResultShape) or not isinstance(analyzed.program.result, IRValue):
            raise CompileError(f"return element {element.index + 1} must produce one runtime value")
        cursor.emit(IROutput(element.socket_name, analyzed.program))
