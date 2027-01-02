"""Per-block statement state, control flow, and statement handlers."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Callable, Mapping

from ...core.compiler_identities import BindingId, InterfaceInputOrigin
from ...core.errors import CompileError, InternalCompilerError
from ..extension_semantics import ExtensionSemanticPayload
from ...core.nf_types import NFType
from ...core.type_capabilities import REPEAT_ITEM_TYPES
from ..builtin_calls import _check_extra, _kw_dict
from ...core.class_types import ClassType, RuntimeType, physical_type
from ..constants import TYPE_OBJECT
from ..compile_time import CompileTimeState
from ..consteval import ConstEvalUnavailable, _const_eval, _is_compile_time_owned_assignment_rhs
from ..control_flow import (
    BranchMergePolicy, RuntimeIfResult, RuntimeMergeSymbol, lower_runtime_if,
    parse_repeat_range_for, repeat_body_has_nonruntime_for, repeat_mutation_names,
    require_repeat_state_assignment,
)
from ..geometry_builder import GeometryBuilderState, validate_geometry_builder_constructor
from ..group_context import GroupContextSlot
from ..ir import (
    IRAssign, IRArray, IRBindLeaves, IRBinding, IRBody, IRCall, IRCallableKind,
    IRDiscardExpression, IRFinalExpression, IRInputDeclaration, IRLeafBinding,
    IRLiteral, IRNamedOutputs, IROutput, IRPanelDeclaration, IRProgram, IRRepeat, IRRepeatState, IRTuple, IRValue,
)
from ..parsing import _literal_string
from ..runtime_bindings import RuntimeBindingSymbol, validate_runtime_binding_target
from ..source_callables import LocalReturnShape
from ..values import (
    ArrayResultShape,
    NamedOutputsResultShape,
    RuntimeResultShape,
    SemanticResultShape,
    StructuralArrayRef,
    StructuralArrayState,
    TupleResultShape,
)
from . import arrays as array_ops, bindings as binding_ops, builders as builder_ops
from .state import _AnalyzedBodyExpression, _BodySemanticState

from ..root_inputs import is_input_call, is_geometry_request, normalize_independent_input
from ..class_declarations import ClassStoreExpression
from ..root_outputs import output_items

if TYPE_CHECKING:
    from .lowerer import BodyLowerer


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


def _prepare_runtime_if_builders(
    cursor: _BlockCursor, stmt: ast.If, policy: BranchMergePolicy,
) -> dict[str, BindingId]:
    """Materialize inherited builder reads before capturing the branch identity baseline."""
    active = cursor.active
    statements = cursor.statements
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
    return branch_builder_baseline


def _lower_runtime_if(
    cursor: _BlockCursor, stmt: ast.If, *,
    accept_expression: Callable[[ast.expr, _BodySemanticState, CompileTimeState, list], _AnalyzedBodyExpression],
    lower_block: Callable[..., IRBody],
) -> None:
    """Prepare shared builder inputs and lower both forked runtime branches."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    policy = cursor.control_policy or BranchMergePolicy.TOP_LEVEL
    repeat_merge_ids = cursor.repeat_merge_ids
    repeat_merge_symbols = cursor.repeat_merge_symbols
    branch_builder_baseline = _prepare_runtime_if_builders(cursor, stmt, policy)
    def branch_has_fresh_builder_identity(branch_state: _BodySemanticState) -> bool:
        """Recognize a branch-local builder against the captured entry identities."""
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


def _validate_branch_builder_convergence(
    result: RuntimeIfResult, policy: BranchMergePolicy, branch_builder_baseline: Mapping[str, BindingId],
) -> None:
    """Reject independently created builder identities before any parent publication."""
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
    _validate_branch_builder_convergence(result, policy, branch_builder_baseline)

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


def _top_level_simple_call(stmt):
    """Return a direct ``name(...)`` expression call when present."""
    if not isinstance(stmt, ast.Expr) or not isinstance(stmt.value, ast.Call):
        return None
    call = stmt.value
    if not isinstance(call.func, ast.Name):
        return None
    return call


def tuple_target_names(target_node: ast.Tuple | ast.List) -> list[str]:
    """Validate one supported flat tuple/list unpack target and return its names."""
    if any(isinstance(item, ast.Starred) for item in target_node.elts):
        raise CompileError("Starred tuple unpacking is not supported")
    if not target_node.elts or not all(isinstance(item, ast.Name) for item in target_node.elts):
        raise CompileError("Tuple unpacking target must be a flat sequence of names")
    names = [item.id for item in target_node.elts]
    if len(set(names)) != len(names):
        raise CompileError("Tuple unpacking target names must be unique")
    return names


def _program_is_binding_identity(program: IRProgram, binding_id: BindingId) -> bool:
    """Return whether lowering *program* preserves the exact backend binding identity."""
    if len(program.operations) != 1 or not isinstance(program.operations[0], IRBinding):
        return False
    operation = program.operations[0]
    return operation.binding_id == binding_id and program.result == operation.result


def _program_binding_source(program: IRProgram) -> BindingId | None:
    """Return the exact forwarded BindingId for a one-operation identity program."""
    if len(program.operations) != 1 or not isinstance(program.operations[0], IRBinding):
        return None
    operation = program.operations[0]
    return operation.binding_id if program.result == operation.result else None


def lower_assign(lowerer: BodyLowerer, cursor: _BlockCursor, stmt: ast.Assign) -> None:
    """Dispatch assignments after target and ownership validation."""

    active = cursor.active
    control_policy = cursor.control_policy
    if len(stmt.targets) != 1:
        raise CompileError("Assignment supports one name or one flat unpacking target")
    target_node = stmt.targets[0]
    if isinstance(target_node, ast.Attribute):
        _lower_attribute_assignment(lowerer, cursor, stmt, target_node)
        return
    if isinstance(target_node, (ast.Tuple, ast.List)):
        _lower_unpack_assignment(lowerer, cursor, stmt, target_node)
        return
    if not isinstance(target_node, ast.Name):
        raise CompileError("Only simple assignments like name = value are supported")
    target = target_node.id
    validate_runtime_binding_target(target, lowerer.entry.reserved_name_labels)
    if control_policy is not None and target in active.array_bindings:
        raise CompileError("Structural array rebinding inside runtime control flow is not supported")

    is_builder_constructor = (
        isinstance(stmt.value, ast.Call)
        and isinstance(stmt.value.func, ast.Name)
        and stmt.value.func.id == "geometry_builder"
    )
    if target in active.builder_states and not is_builder_constructor:
        raise CompileError("Cannot assign over geometry_builder binding")

    if is_input_call(stmt.value) and not is_geometry_request(stmt.value):
        _lower_input_assignment(lowerer, cursor, stmt, target_node)
        return
    if is_builder_constructor:
        _lower_builder_construction(cursor, stmt, target)
        return
    _lower_value_assignment(lowerer, cursor, stmt, target)


def _lower_attribute_assignment(
    lowerer: BodyLowerer,
    cursor: _BlockCursor,
    stmt: ast.Assign,
    target_node: ast.Attribute,
) -> None:
    """Lower a class field store and publish its runtime root binding."""

    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    expr = ClassStoreExpression(target_node, stmt.value)
    target = expr.root.id
    validate_runtime_binding_target(target, lowerer.entry.reserved_name_labels)
    analyzed = lowerer.accept_expression(expr, active, active_compile_time, statements)
    active_compile_time.discard(target)
    cursor.validate_repeat_state_rebinding(target, analyzed.result_shape)
    symbol = binding_ops.bind_runtime(active, target, analyzed.result_shape, changed=True)
    active.explicitly_assigned_runtime_ids.add(symbol.binding_id)
    cursor.emit(IRAssign(symbol.binding_id, target, analyzed.program))


def _lower_unpack_assignment(
    lowerer: BodyLowerer,
    cursor: _BlockCursor,
    stmt: ast.Assign,
    target_node: ast.Tuple | ast.List,
) -> None:
    """Validate flat unpack targets and emit their ordered runtime leaf bindings."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    names = tuple_target_names(target_node)
    for name in names:
        validate_runtime_binding_target(name, lowerer.entry.reserved_name_labels)
        if name in active.builder_states:
            raise CompileError("Cannot assign over geometry_builder binding")
    analyzed = lowerer.accept_expression(stmt.value, active, active_compile_time, statements)
    if not isinstance(analyzed.result_shape, TupleResultShape) or not isinstance(analyzed.program.result, IRTuple):
        raise CompileError(f"Cannot unpack scalar result into {len(names)} names")
    if len(analyzed.result_shape.items) != len(names):
        raise CompileError(f"Tuple unpacking expected {len(names)} values, got {len(analyzed.result_shape.items)}")
    bindings = []
    for name, source, shape in zip(names, analyzed.program.result.items, analyzed.result_shape.items):
        active_compile_time.discard(name)
        cursor.validate_repeat_state_rebinding(name, shape)
        symbol = binding_ops.bind_runtime(active, name, shape, changed=True)
        bindings.append(IRLeafBinding(source, symbol.binding_id, shape.typ))
    cursor.emit(IRBindLeaves(analyzed.program, tuple(bindings)))


def _lower_input_assignment(
    lowerer: BodyLowerer,
    cursor: _BlockCursor,
    stmt: ast.Assign,
    target_node: ast.Name,
) -> None:
    """Publish an authorized root input and record its declaration origin."""

    active = cursor.active
    active_compile_time = cursor.active_compile_time
    root = cursor.root
    target = target_node.id
    if not root or not lowerer.mode.allow_root_input:
        raise CompileError("input() requires an authorized root body")
    if target in lowerer.root_input_targets:
        raise CompileError(f"input(): duplicate declaration target {target!r}")
    input_semantics = normalize_independent_input(
        stmt.value, target_node, source=lowerer.owner.root_source, consts=active_compile_time.values,
    )
    if input_semantics.display_name in lowerer.root_input_names:
        raise CompileError(f"input(): duplicate input label {input_semantics.display_name!r}")
    lowerer.input_effects.authored = True
    lowerer.root_input_targets.add(target)
    lowerer.root_input_names.add(input_semantics.display_name)
    active_compile_time.discard(target)
    symbol = binding_ops.bind_input(active, target, input_semantics.typ)
    declaration_id = lowerer.identities.allocate_input_declaration_id(target)
    active.interface_input_origins[symbol.binding_id] = declaration_id
    cursor.emit(IRInputDeclaration(
        target_binding_id=symbol.binding_id, declaration_id=declaration_id,
        target_name=target, display_name=input_semantics.display_name,
        typ=input_semantics.typ, default=input_semantics.default,
        has_default=input_semantics.default is not None,
    ))


def _lower_builder_construction(cursor: _BlockCursor, stmt: ast.Assign, target: str) -> None:
    """Validate and establish frontend builder state."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    control_policy = cursor.control_policy
    validate_geometry_builder_constructor(stmt.value)
    if control_policy is BranchMergePolicy.REPEAT:
        if target in active.builder_states:
            raise CompileError("Cannot assign over geometry_builder binding")
        raise CompileError("geometry_builder() must be assigned to a simple name")
    builder_ops.commit_construction(active, active_compile_time, target)
    # Constructor is frontend-only but historically clears implicit final-output selection.
    active.clear_auto_final_output = True


def _lower_value_assignment(
    lowerer: BodyLowerer,
    cursor: _BlockCursor,
    stmt: ast.Assign,
    target: str,
) -> None:
    """Resolve compile-time ownership, then dispatch the analyzed result by category."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    control_policy = cursor.control_policy
    compile_time_value = None
    has_compile_time_value = False
    if control_policy is BranchMergePolicy.REPEAT:
        # Repeat assignments are runtime-state operations. Invalidate the assigned name in
        # compile-time state instead of publishing a newly const-evaluated value so carried
        # state cannot become a stale compile-time constant after Repeat construction.
        pass
    elif isinstance(stmt.value, ast.List) and not stmt.value.elts:
        # Empty-list declarations establish body-owned structural-array identity.
        # They are deliberately residual even though CTFE can evaluate the literal.
        pass
    else:
        try:
            compile_time_value = _const_eval(stmt.value, active_compile_time.values)
        except ConstEvalUnavailable:
            pass
        except CompileError:
            raise
        else:
            has_compile_time_value = True
            if _is_compile_time_owned_assignment_rhs(stmt.value):
                binding_ops.bind_compile_time_name(active, active_compile_time, target, compile_time_value)
                return
    analyzed = lowerer.analyze_runtime_expression(stmt.value, active, active_compile_time, statements)
    cursor.validate_repeat_extension_rebinding(target, analyzed)
    if analyzed.semantic_payload is not None:
        _publish_extension_assignment(lowerer, cursor, target, analyzed)
        return
    cursor.validate_repeat_state_rebinding(target, analyzed.result_shape)
    if isinstance(analyzed.result_shape, ArrayResultShape):
        _publish_array_assignment(cursor, stmt, target, analyzed)
        return
    _publish_binding_assignment(cursor, stmt, target, analyzed, has_compile_time_value, compile_time_value)


def _publish_extension_assignment(
    lowerer: BodyLowerer,
    cursor: _BlockCursor,
    target: str,
    analyzed: _AnalyzedBodyExpression,
) -> None:
    """Persist package semantic payload and publish its source-name ownership."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    active.adopt_object_snapshot(analyzed.object_semantics)
    persistent_payload, persistence_statement = lowerer.persist_extension_payload(analyzed, active, statements)
    binding_ops.clear_nonbuilder_name_ownership(active, target)
    active_compile_time.discard(target)
    active.extension_bindings[target] = persistent_payload
    if persistence_statement is not None:
        cursor.emit(persistence_statement)


def _publish_array_assignment(
    cursor: _BlockCursor,
    stmt: ast.Assign,
    target: str,
    analyzed: _AnalyzedBodyExpression,
) -> None:
    """Plan and validate the structural array before publishing its alias."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    array_id, planned_states, bind_statement, object_updates = array_ops.plan_array_result(
        stmt.value,
        analyzed,
        active,
    )
    array_ops.commit_array_plan(active, analyzed, planned_states, object_updates)
    active_compile_time.discard(target)
    binding_ops.bind_array_alias(active, target, array_id)
    if bind_statement is not None:
        cursor.emit(bind_statement)


def _publish_binding_assignment(
    cursor: _BlockCursor,
    stmt: ast.Assign,
    target: str,
    analyzed: _AnalyzedBodyExpression,
    has_compile_time_value: bool,
    compile_time_value: object,
) -> None:
    """Publish runtime or fixed structural bindings with existing provenance and CT effects."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    control_policy = cursor.control_policy
    active.adopt_object_snapshot(analyzed.object_semantics)
    if isinstance(analyzed.result_shape, RuntimeResultShape) and isinstance(analyzed.program.result, IRValue):
        existing = active.runtime_bindings.get(target)
        source_binding_id = _program_binding_source(analyzed.program)
        source_origin = active.interface_input_origins.get(source_binding_id) if source_binding_id is not None else None
        unchanged = existing is not None and _program_is_binding_identity(analyzed.program, existing.binding_id)
        symbol = binding_ops.bind_runtime(active, target, analyzed.result_shape, changed=not unchanged)
        if source_origin is not None:
            active.interface_input_origins[symbol.binding_id] = source_origin
        active.explicitly_assigned_runtime_ids.add(symbol.binding_id)
        cursor.emit(IRAssign(symbol.binding_id, target, analyzed.program))
        if control_policy is BranchMergePolicy.REPEAT or isinstance(stmt.value, ast.List) and not stmt.value.elts:
            active_compile_time.discard(target)
        elif has_compile_time_value:
            active_compile_time.bind(target, compile_time_value)
        else:
            active_compile_time.discard(target)
        return
    if isinstance(analyzed.result_shape, (TupleResultShape, NamedOutputsResultShape)) and isinstance(analyzed.program.result, (IRTuple, IRNamedOutputs)):
        structural = binding_ops.bind_structural(active, target, analyzed.result_shape)
        sources = analyzed.program.result.items if isinstance(analyzed.program.result, IRTuple) else tuple(value for _name, value in analyzed.program.result.items)
        bindings = tuple(IRLeafBinding(source, leaf.binding_id, leaf.typ) for source, leaf in zip(sources, structural.leaves))
        cursor.emit(IRBindLeaves(analyzed.program, bindings))
        if has_compile_time_value:
            active_compile_time.bind(target, compile_time_value)
        else:
            active_compile_time.discard(target)
        return
    raise InternalCompilerError("Internal error: unsupported semantic assignment result shape")


def lower_expr(lowerer: BodyLowerer, cursor: _BlockCursor, stmt: ast.Expr, is_final: bool) -> None:
    """Dispatch expression statements in source-language precedence order."""
    active = cursor.active
    call = _top_level_simple_call(stmt)
    if call is not None and call.func.id == "output":
        _lower_output(lowerer, cursor, call)
        return

    if (
        isinstance(stmt.value, ast.Call)
        and isinstance(stmt.value.func, ast.Attribute)
        and isinstance(stmt.value.func.value, ast.Name)
        and stmt.value.func.value.id in active.builder_states
    ):
        _lower_builder_mutation(lowerer, cursor, stmt.value)
        return

    if call is not None and call.func.id == "panel":
        _lower_panel(cursor, call)
        return
    if call is not None and call.func.id in {"store", "set_position"}:
        _lower_contextual_geometry(lowerer, cursor, call)
        return
    if (
        isinstance(stmt.value, ast.Call)
        and isinstance(stmt.value.func, ast.Attribute)
        and stmt.value.func.attr == "append"
        and isinstance(stmt.value.func.value, ast.Name)
        and not isinstance(getattr(active.runtime_bindings.get(stmt.value.func.value.id), "typ", None), ClassType)
    ):
        _lower_array_append(lowerer, cursor, stmt.value)
        return
    _lower_ordinary_expression(lowerer, cursor, stmt, is_final)


def _lower_output(lowerer: BodyLowerer, cursor: _BlockCursor, call: ast.Call) -> None:
    """Validate root output declarations and emit their geometry values in order."""

    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    root = cursor.root
    if not root or not lowerer.mode.allow_root_output:
        raise CompileError("output() is only supported as a top-level call in a root script")
    for out_name, value_expr in output_items(call, source=lowerer.owner.root_source):
        if out_name in lowerer.output_names:
            raise CompileError(f"output(): duplicate output label {out_name!r}")
        lowerer.output_names.add(out_name)
        analyzed = lowerer.accept_expression(value_expr, active, active_compile_time, statements)
        if (not isinstance(analyzed.result_shape, RuntimeResultShape)
                or not isinstance(analyzed.program.result, IRValue)
                or analyzed.program.result.typ is not NFType.GEOMETRY):
            raise CompileError("output() requires a single Geometry runtime value")
        cursor.emit(IROutput(out_name, analyzed.program))


def _extend_builder_from_array(
    lowerer: BodyLowerer, cursor: _BlockCursor, builder_name: str, analyzed: _AnalyzedBodyExpression,
) -> None:
    """Validate the complete Geometry array before allocating or publishing builder leaves."""
    active = cursor.active
    statements = cursor.statements
    if not isinstance(analyzed.result_shape, ArrayResultShape) or not isinstance(analyzed.program.result, IRArray):
        raise CompileError("builder.extend(...) expects an array of Geometry values")
    if len(analyzed.result_shape.items) != len(analyzed.program.result.items):
        raise InternalCompilerError("Internal error: builder.extend array shape mismatch")
    for item_shape, item_result in zip(analyzed.result_shape.items, analyzed.program.result.items):
        if not isinstance(item_shape, RuntimeResultShape) or item_shape.typ is not NFType.GEOMETRY or not isinstance(item_result, IRValue):
            raise CompileError("builder.extend(...) expects an array of Geometry values")
    # Validate the complete array before publishing any builder mutation.
    bindings = []
    for item_result in analyzed.program.result.items:
        binding_id = lowerer.identities.allocate_binding_id()
        bindings.append((item_result, binding_id))
    if bindings:
        cursor.emit(
            IRBindLeaves(
                analyzed.program,
                tuple(IRLeafBinding(result, binding_id, NFType.GEOMETRY) for result, binding_id in bindings),
            )
        )
    active.adopt_object_snapshot(analyzed.object_semantics)
    for _result, binding_id in bindings:
        builder_ops.append_binding(active, builder_name, binding_id, statements)


def _lower_builder_mutation(lowerer: BodyLowerer, cursor: _BlockCursor, method_call: ast.Call) -> None:
    """Validate builder add/extend and publish geometry in source order."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    control_policy = cursor.control_policy
    runtime_if_builder_baseline = cursor.runtime_if_builder_baseline
    builder_name = method_call.func.value.id
    method = method_call.func.attr
    state_record = active.builder_states[builder_name]
    if method not in {"add", "extend"}:
        raise CompileError("geometry_builder supports only add(), extend(), and .geometry")
    if control_policy is BranchMergePolicy.TOP_LEVEL and runtime_if_builder_baseline is not None:
        inherited_id = runtime_if_builder_baseline.get(builder_name)
        if inherited_id is not None and inherited_id == state_record.state_binding_id:
            raise CompileError("geometry_builder mutations inside runtime if are supported only inside repeat_range(...)")
    if len(method_call.args) != 1 or method_call.keywords:
        if method == "add":
            raise CompileError("builder.add(...) expects one positional Geometry argument")
        raise CompileError("builder.extend(...) expects one positional array argument")
    if method == "add":
        analyzed = lowerer.analyze_runtime_expression(method_call.args[0], active, active_compile_time, statements)
        binding_id = builder_ops.persist_geometry_argument(
            active, analyzed, statements, diagnostic="builder.add(...) expects Geometry"
        )
        builder_ops.append_binding(active, builder_name, binding_id, statements)
    else:
        analyzed = lowerer.analyze_runtime_expression(method_call.args[0], active, active_compile_time, statements)
        _extend_builder_from_array(lowerer, cursor, builder_name, analyzed)
    # Builder mutation clears implicit final-output selection even when no executable
    # IR is needed (for example, extend([])).
    active.clear_auto_final_output = True


def _panel_member_origins(
    active: _BodySemanticState, members_expr: ast.List | ast.Tuple,
) -> list[InterfaceInputOrigin]:
    """Validate all membership and duplicate rules before recording a panel."""
    member_origins = []
    seen_origins = set()
    for member in members_expr.elts:
        name = member.id
        symbol = active.runtime_bindings.get(name)
        origin = active.interface_input_origins.get(symbol.binding_id) if symbol is not None else None
        if origin is None:
            raise CompileError(f"panel() item {name} is not a group input")
        if origin in seen_origins:
            raise CompileError(f"panel() duplicate input: {name}")
        existing_panel = active.panel_member_origins.get(origin)
        if existing_panel is not None:
            raise CompileError(f'panel() item {name} already belongs to panel "{existing_panel}"')
        seen_origins.add(origin)
        member_origins.append(origin)
    return member_origins


def _lower_panel(cursor: _BlockCursor, call: ast.Call) -> None:
    """Validate interface panel membership before recording the ordered origins."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    root = cursor.root
    if not root:
        raise CompileError("panel() is a top-level interface declaration")
    if len(call.args) != 1:
        raise CompileError("panel() expects exactly one positional list or tuple of group inputs")
    members_expr = call.args[0]
    if not isinstance(members_expr, (ast.List, ast.Tuple)):
        raise CompileError("panel() first argument must be a list or tuple of input variable names")
    if not members_expr.elts:
        raise CompileError("panel() requires at least one input")
    if not all(isinstance(member, ast.Name) for member in members_expr.elts):
        raise CompileError("panel() items must be simple input variable names")
    kws = _kw_dict(call)
    _check_extra(kws, {"name", "collapsed"})
    if "name" not in kws:
        raise CompileError("panel() requires name=")
    panel_name = _literal_string(kws["name"], "panel() name", active_compile_time.values)
    collapsed = False
    if "collapsed" in kws:
        try:
            collapsed = _const_eval(kws["collapsed"], active_compile_time.values)
        except ConstEvalUnavailable as exc:
            raise CompileError("panel() collapsed= must be a compile-time bool") from exc
        if type(collapsed) is not bool:
            raise CompileError("panel() collapsed= must be a compile-time bool")
    if panel_name in active.panel_names:
        raise CompileError(f"panel() duplicate panel name: {panel_name}")
    member_origins = _panel_member_origins(active, members_expr)
    active.panel_names.add(panel_name)
    for origin in member_origins:
        active.panel_member_origins[origin] = panel_name
    cursor.emit(IRPanelDeclaration(tuple(member_origins), panel_name, collapsed))
    active.clear_auto_final_output = True


def _lower_contextual_geometry(lowerer: BodyLowerer, cursor: _BlockCursor, call: ast.Call) -> None:
    """Emit a contextual geometry update and clear implicit final output."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    if GroupContextSlot.CURRENT_GEOMETRY not in lowerer.group_context_cursor.available_slots:
        raise CompileError(f"{call.func.id}() requires geometry mode")
    builtin_name = "store_named_attribute" if call.func.id == "store" else "set_position"
    program = lowerer.build_contextual_call_program(
        call, active, active_compile_time, statements, builtin_name=builtin_name
    )
    cursor.emit(IRDiscardExpression(program))
    active.clear_auto_final_output = True


def _lower_array_append(lowerer: BodyLowerer, cursor: _BlockCursor, append_call: ast.Call) -> None:
    """Validate and publish a structural array append atomically."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    control_policy = cursor.control_policy
    if len(append_call.args) != 1:
        raise CompileError("append must look like items.append(value)")
    array_name = append_call.func.value.id
    array_id = active.array_bindings.get(array_name)
    if array_id is None:
        compile_time_value = active_compile_time.get(array_name)
        if isinstance(compile_time_value, list):
            raise CompileError("append() cannot promote a compile-time list to a runtime structural array")
        raise CompileError(f"{array_name} is not an array")
    if control_policy is not None:
        raise CompileError("Structural array append inside runtime control flow is not supported")

    analyzed = lowerer.analyze_runtime_expression(append_call.args[0], active, active_compile_time, statements)
    planned_states = {}
    object_updates = {}
    item, bindings = array_ops.plan_persisted_item(
        active.identities, append_call.args[0],
        analyzed.program.result,
        analyzed.result_shape,
        analyzed,
        planned_states,
        object_updates,
    )
    current_state = active.array_states.get(array_id)
    if current_state is None:
        raise InternalCompilerError("Internal error: append receiver references missing structural array")
    proposed = StructuralArrayState(current_state.items + (item,))
    combined_states = dict(active.array_states)
    combined_states.update(planned_states)
    combined_states[array_id] = proposed
    array_ops.validate_array_graph(combined_states, array_id)
    bind_statement = IRBindLeaves(analyzed.program, tuple(bindings)) if bindings else None

    # All recursive/cycle and IR leaf-binding checks are complete before Object or
    # structural-array state is published for this source statement.
    active.adopt_object_snapshot(analyzed.object_semantics)
    active.array_states.update(planned_states)
    active.array_states[array_id] = proposed
    active.object_ids_by_binding.update(object_updates)
    active_compile_time.discard(array_name)
    if bind_statement is not None:
        cursor.emit(bind_statement)


def _lower_ordinary_expression(
    lowerer: BodyLowerer,
    cursor: _BlockCursor,
    stmt: ast.Expr,
    is_final: bool,
) -> None:
    """Accept standalone methods or the final runtime expression exactly once."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    analyzed = None
    if isinstance(stmt.value, ast.Call) and isinstance(stmt.value.func, ast.Attribute):
        analyzed = lowerer.accept_expression(stmt.value, active, active_compile_time, statements)
        operation = analyzed.program.operations[-1] if analyzed.program.operations else None
        method = (isinstance(operation, IRCall)
                  and operation.target.kind is IRCallableKind.SOURCE_FUNCTION
                  and operation.target.function_id.kind == "MODULE_DEF"
                  and "." in operation.target.function_id.name)
        if method:
            # A class method returning a record never mutates the caller.
            # A stand-alone call outside the final expression discards its result.
            if not is_final:
                cursor.emit(IRDiscardExpression(analyzed.program))
                return
        else:
            if stmt.value.func.attr != "info":
                raise CompileError("Object values support only the .info() method")
            if not isinstance(analyzed.result_shape, RuntimeResultShape) or analyzed.result_shape.typ is not TYPE_OBJECT:
                raise CompileError(".info() can only be used on Object values")
            cursor.emit(IRDiscardExpression(analyzed.program))
            return
    if not is_final:
        raise CompileError(
            "Only assignments, array append, for/if blocks, store(), set_position() and output() may appear before the final expression"
        )
    if analyzed is None:
        analyzed = lowerer.accept_expression(stmt.value, active, active_compile_time, statements)
    if isinstance(analyzed.result_shape, ArrayResultShape):
        raise CompileError("A final expression cannot be an array; use join(array) or index it")
    if not isinstance(analyzed.result_shape, RuntimeResultShape) or not isinstance(analyzed.program.result, IRValue):
        if isinstance(analyzed.result_shape, TupleResultShape):
            raise CompileError(
                f"final expression received a tuple of {len(analyzed.result_shape.items)} values; "
                "unpack it or select an element by a compile-time index"
            )
        if isinstance(analyzed.result_shape, NamedOutputsResultShape):
            raise CompileError("Named multi-output results are structural and cannot be used in final expression")
        raise CompileError("final expression requires a runtime value")
    cursor.emit(IRFinalExpression(analyzed.program))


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


def _iterable_items(expr, active: _BodySemanticState, active_compile_time: CompileTimeState):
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


def lower_for(lowerer: BodyLowerer, cursor: _BlockCursor, stmt: ast.For) -> None:
    """Select ordinary unrolling or a runtime Repeat Zone."""
    parsed = _parse_repeat_loop(lowerer, cursor, stmt)
    if parsed is None:
        _lower_ordinary_for(lowerer, cursor, stmt)
        return
    iterations_expr, repeat_body, iteration_name = parsed
    _lower_repeat(lowerer, cursor, iterations_expr, repeat_body, iteration_name)


def _parse_repeat_loop(
    lowerer: BodyLowerer,
    cursor: _BlockCursor,
    stmt: ast.For,
) -> tuple[ast.expr, list[ast.stmt], str] | None:
    """Recognize explicit Repeat and runtime range while leaving static ranges for unrolling."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    parsed = parse_repeat_range_for(stmt)
    if parsed is None and lowerer.mode.terminal_return_shape is not None:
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
    return parsed


def _lower_ordinary_for(lowerer: BodyLowerer, cursor: _BlockCursor, stmt: ast.For) -> None:
    """Unroll an iterable and restore lexical bindings and reservations even on failure."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    control_policy = cursor.control_policy
    repeat_merge_ids = cursor.repeat_merge_ids
    repeat_merge_symbols = cursor.repeat_merge_symbols
    runtime_if_builder_baseline = cursor.runtime_if_builder_baseline
    unpacking_target_names = _unpacking_loop_target_names(
        stmt.target, stmt.body,
        structural_iterable=isinstance(stmt.iter, ast.Name) and stmt.iter.id in active.array_bindings,
    )
    iterable_items = _iterable_items(stmt.iter, active, active_compile_time)
    target_names = unpacking_target_names or _ordinary_for_target_names(stmt.target)
    for name in target_names:
        validate_runtime_binding_target(
            name, lowerer.entry.reserved_name_labels, temporary_loop_target=True,
        )
        if name in active.builder_states:
            raise CompileError("Cannot assign over geometry_builder binding")

    lexical_snapshots = {
        name: binding_ops.snapshot_lexical_name(active, active_compile_time, name)
        for name in target_names
    }
    missing = object()
    ordinary_reservations = {
        name: lowerer.identities.ordinary_reservations.get(name, missing)
        for name in target_names
    }
    structural_reservations = {
        name: {
            key: value
            for key, value in lowerer.identities.structural_reservations.items()
            if key[0] == name
        }
        for name in target_names
    }
    temp_binding_ids = {name: lowerer.identities.allocate_binding_id() for name in target_names}
    for name in target_names:
        lowerer.identities.ordinary_reservations[name] = temp_binding_ids[name]
        for key in list(lowerer.identities.structural_reservations):
            if key[0] == name:
                lowerer.identities.structural_reservations.pop(key)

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
                    reserved_name_labels=lowerer.entry.reserved_name_labels,
                    materialize_literal=unpacking_target_names is not None,
                )
                if bound is not None:
                    prelude.append(bound)
            cursor.emit_many(prelude)
            lowered = lowerer.lower_statements(
                stmt.body,
                active,
                active_compile_time,
                control_policy=control_policy,
                repeat_merge_ids=repeat_merge_ids,
                repeat_merge_symbols=repeat_merge_symbols,
                runtime_if_builder_baseline=runtime_if_builder_baseline,
                root=False,
            )
            # The recursive block already owns the auto-output decision, including
            # frontend-only clears after its last emitted statement.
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
            for key in list(lowerer.identities.structural_reservations):
                if key[0] == name:
                    temp_id = lowerer.identities.structural_reservations.pop(key)
                    active.changed_runtime_ids.discard(temp_id)
                    binding_ops.clear_binding_object(active, temp_id)
            lowerer.identities.structural_reservations.update(structural_reservations[name])
            previous = ordinary_reservations[name]
            if previous is missing:
                lowerer.identities.ordinary_reservations.pop(name, None)
            else:
                lowerer.identities.ordinary_reservations[name] = previous


def _repeat_iterations(
    lowerer: BodyLowerer, cursor: _BlockCursor, iterations_expr: ast.expr,
    repeat_compile_time: CompileTimeState,
) -> _AnalyzedBodyExpression:
    """Resolve a constant Repeat count or accept its runtime expression exactly once."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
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
        iterations = lowerer.accept_expression(iterations_expr, active, active_compile_time, statements)
        if not isinstance(iterations.result_shape, RuntimeResultShape) or iterations.result_shape.typ is not NFType.INT:
            raise CompileError("repeat_range(n) expects an Int value")

    return iterations


def _lower_repeat(
    lowerer: BodyLowerer, cursor: _BlockCursor,
    iterations_expr: ast.expr, repeat_body: list[ast.stmt], iteration_name: str,
) -> None:
    """Lower the Repeat count, ordered state, body, and parent publication."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
    statements = cursor.statements
    validate_runtime_binding_target(
        iteration_name, lowerer.entry.reserved_name_labels, temporary_loop_target=True,
    )
    repeat_compile_time = active_compile_time.fork()
    # The index is a runtime lexical binding inside the Repeat Zone.
    # In particular, a module constant with this name must not fold
    # conditions in the loop body before runtime expression analysis.
    repeat_compile_time.discard(iteration_name)
    iterations = _repeat_iterations(lowerer, cursor, iterations_expr, repeat_compile_time)

    state_records, builder_state_ids = _prepare_repeat_states(cursor, repeat_body, iteration_name)
    iteration_binding_id = lowerer.identities.allocate_binding_id()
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
    repeat_ir_body = lowerer.lower_statements(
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

    _validate_repeat_exit(repeat_state, state_records, builder_state_ids)
    repeat = IRRepeat(iterations.program, iteration_binding_id, iteration_name, tuple(state_records), repeat_ir_body)
    cursor.emit(repeat)

    _publish_repeat_exit(cursor, repeat_compile_time, iteration_name, state_records, builder_state_ids)


def _repeat_candidate_names(cursor: _BlockCursor, repeat_body: list[ast.stmt]) -> tuple[str, ...]:
    """Check the Repeat grammar and semantic owners before planning carried state."""
    active = cursor.active
    statements = cursor.statements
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
    return candidate_names


def _prepare_repeat_states(
    cursor: _BlockCursor, repeat_body: list[ast.stmt], iteration_name: str,
) -> tuple[list[IRRepeatState], set[BindingId]]:
    """Scan mutations and construct ordered carried state after builder materialization."""
    active = cursor.active
    statements = cursor.statements
    candidate_names = _repeat_candidate_names(cursor, repeat_body)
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
    return state_records, builder_state_ids


def _validate_repeat_exit(
    repeat_state: _BodySemanticState, state_records: list[IRRepeatState],
    builder_state_ids: set[BindingId],
) -> None:
    """Require runtime carried types and builder identities to survive the body."""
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


def _publish_repeat_exit(
    cursor: _BlockCursor, repeat_compile_time: CompileTimeState, iteration_name: str,
    state_records: list[IRRepeatState], builder_state_ids: set[BindingId],
) -> None:
    """Publish carried state and CT effects while restoring the enclosing index."""
    active = cursor.active
    active_compile_time = cursor.active_compile_time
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
