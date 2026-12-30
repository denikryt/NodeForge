"""Structural array planning, validation and publication on active body state."""

from __future__ import annotations

import ast

from ...core.compiler_identities import BindingId
from ...core.errors import CompileError, InternalCompilerError
from ...core.class_types import ClassType
from ..constants import TYPE_OBJECT
from ..ir import IRResult, IRArray, IRBindLeaves, IRLeafBinding, IRNamedOutputs, IRTuple, IRValue
from ..values import (
    StructuralArrayItem, ArrayResultShape, NamedOutputsResultShape, ObjectSemanticId, RuntimeResultShape,
    StructuralArrayId, StructuralArrayRef, StructuralArrayState, StructuralBindingKind,
    StructuralBindingSymbol, StructuralLeafBinding, StructuralRuntimeLeaf, TupleResultShape,
)
from .state import _AnalyzedBodyExpression, _BodyIdentityAllocator, _BodySemanticState


def validate_array_graph(states, root_id: StructuralArrayId) -> None:
    """Reject direct or indirect structural-array cycles before state publication."""
    visiting = set()
    visited = set()

    def visit(array_id):
        if array_id in visiting:
            raise CompileError("recursive structural arrays are not supported")
        if array_id in visited:
            return
        state_record = states.get(array_id)
        if state_record is None:
            raise InternalCompilerError("Internal error: structural array references missing state")
        visiting.add(array_id)
        for item in state_record.items:
            if isinstance(item, StructuralArrayRef):
                visit(item.array_id)
        visiting.remove(array_id)
        visited.add(array_id)

    visit(root_id)


def _expression_fact(analyzed: _AnalyzedBodyExpression, node):
    """Return one analyzed expression fact when the AST node belongs to this expression."""
    analysis = analyzed.analysis
    if analysis is None:
        return None
    return analysis.facts.get(node)


def _plan_runtime_item(
    identities: _BodyIdentityAllocator, result: IRResult, shape: RuntimeResultShape,
    object_updates: dict[BindingId, ObjectSemanticId],
) -> tuple[StructuralRuntimeLeaf, tuple[IRLeafBinding, ...]]:
    """Plan a scalar leaf and record its existing Object identity after allocation."""
    if isinstance(shape.typ, ClassType):
        raise CompileError("Structural arrays cannot contain class values")
    if not isinstance(result, IRValue):
        raise InternalCompilerError("Internal error: runtime structural item has no IRValue")
    binding_id = identities.allocate_binding_id()
    leaf = StructuralRuntimeLeaf(binding_id, shape.typ)
    binding = IRLeafBinding(result, binding_id, shape.typ)
    if shape.typ is TYPE_OBJECT:
        if not isinstance(shape.object_id, ObjectSemanticId):
            raise InternalCompilerError("Internal error: Object array leaf has no ObjectSemanticId")
        object_updates[binding_id] = shape.object_id
    return leaf, (binding,)



def _plan_structural_item(
    identities: _BodyIdentityAllocator, result: IRResult, shape: TupleResultShape | NamedOutputsResultShape,
    object_updates: dict[BindingId, ObjectSemanticId],
) -> tuple[StructuralBindingSymbol, tuple[IRLeafBinding, ...]]:
    """Plan tuple or named leaves in projection order without publishing body state."""
    if isinstance(shape, TupleResultShape):
        if not isinstance(result, IRTuple):
            raise InternalCompilerError("Internal error: tuple structural item has invalid IR result")
        kind = StructuralBindingKind.TUPLE
        keyed = [(("index", index), child_shape, child) for index, (child_shape, child) in enumerate(zip(shape.items, result.items))]
    else:
        if not isinstance(result, IRNamedOutputs):
            raise InternalCompilerError("Internal error: named-output structural item has invalid IR result")
        result_by_name = dict(result.items)
        kind = StructuralBindingKind.NAMED_OUTPUTS
        keyed = []
        for item_name, child_shape in shape.items:
            child = result_by_name.get(item_name)
            if child is None:
                raise InternalCompilerError("Internal error: named-output structural result is incomplete")
            keyed.append((("name", item_name), child_shape, child))
    leaves = []
    bindings = []
    for projection_key, child_shape, child in keyed:
        binding_id = identities.allocate_binding_id()
        leaves.append(StructuralLeafBinding(projection_key, binding_id, child_shape.typ))
        bindings.append(IRLeafBinding(child, binding_id, child_shape.typ))
        if child_shape.typ is TYPE_OBJECT:
            if not isinstance(child_shape.object_id, ObjectSemanticId):
                raise InternalCompilerError("Internal error: Object structural leaf has no ObjectSemanticId")
            object_updates[binding_id] = child_shape.object_id
    return StructuralBindingSymbol(kind, tuple(leaves)), tuple(bindings)



def _plan_array_item(
    identities: _BodyIdentityAllocator, node: ast.AST | None, result: IRResult, shape: ArrayResultShape,
    analyzed: _AnalyzedBodyExpression, planned_states: dict[StructuralArrayId, StructuralArrayState],
    object_updates: dict[BindingId, ObjectSemanticId],
) -> tuple[StructuralArrayRef, tuple[IRLeafBinding, ...]]:
    """Plan recursive children before registering their newly allocated parent array state."""
    if not isinstance(result, IRArray):
        raise InternalCompilerError("Internal error: array structural item has invalid IR result")
    if len(result.items) != len(shape.items):
        raise InternalCompilerError("Internal error: array IR/result-shape length mismatch")
    array_id = identities.allocate_array_id()
    child_nodes = ()
    if isinstance(node, (ast.List, ast.Tuple)):
        child_nodes = tuple(node.elts)
    if child_nodes and len(child_nodes) != len(shape.items):
        raise InternalCompilerError("Internal error: array AST/result-shape length mismatch")
    items = []
    bindings = []
    for index, (child_result, child_shape) in enumerate(zip(result.items, shape.items)):
        child_node = child_nodes[index] if child_nodes else None
        item, item_bindings = plan_persisted_item(
            identities, child_node,
            child_result,
            child_shape,
            analyzed,
            planned_states,
            object_updates,
        )
        items.append(item)
        bindings.extend(item_bindings)
    planned_states[array_id] = StructuralArrayState(tuple(items))
    return StructuralArrayRef(array_id), tuple(bindings)



def plan_persisted_item(
    identities: _BodyIdentityAllocator,
    node: ast.AST | None,
    result: IRResult,
    shape: object,
    analyzed: _AnalyzedBodyExpression,
    planned_states: dict[StructuralArrayId, StructuralArrayState],
    object_updates: dict[BindingId, ObjectSemanticId],
) -> tuple[StructuralArrayItem, tuple[IRLeafBinding, ...]]:
    """Plan one persistent structural item and its leaf bindings without mutating body state."""
    node_fact = _expression_fact(analyzed, node) if node is not None else None
    if isinstance(shape, ArrayResultShape) and node_fact is not None and node_fact.array_id is not None:
        return StructuralArrayRef(node_fact.array_id), ()

    if isinstance(shape, RuntimeResultShape):
        return _plan_runtime_item(identities, result, shape, object_updates)

    if isinstance(shape, (TupleResultShape, NamedOutputsResultShape)):
        return _plan_structural_item(identities, result, shape, object_updates)

    if isinstance(shape, ArrayResultShape):
        return _plan_array_item(identities, node, result, shape, analyzed, planned_states, object_updates)

    raise InternalCompilerError("Internal error: unsupported structural result shape")


def plan_array_result(expr, analyzed: _AnalyzedBodyExpression, active: _BodySemanticState):
    """Plan array identity/state plus exact IR leaf publications for one expression result."""
    if not isinstance(analyzed.result_shape, ArrayResultShape) or not isinstance(analyzed.program.result, IRArray):
        raise InternalCompilerError("Internal error: array persistence requires an IRArray result")
    root_fact = _expression_fact(analyzed, expr)
    if root_fact is not None and root_fact.array_id is not None:
        return root_fact.array_id, {}, None, {}

    planned_states: dict[StructuralArrayId, StructuralArrayState] = {}
    object_updates: dict[BindingId, ObjectSemanticId] = {}
    root_ref, bindings = plan_persisted_item(
        active.identities, expr,
        analyzed.program.result,
        analyzed.result_shape,
        analyzed,
        planned_states,
        object_updates,
    )
    if not isinstance(root_ref, StructuralArrayRef):
        raise InternalCompilerError("Internal error: array persistence did not produce an array identity")
    combined_states = dict(active.array_states)
    combined_states.update(planned_states)
    validate_array_graph(combined_states, root_ref.array_id)
    # Construct the IR statement before any Object/body-state publication so constructor
    # invariants cannot require rollback inside one source statement.
    bind_statement = IRBindLeaves(analyzed.program, tuple(bindings)) if bindings else None
    return root_ref.array_id, planned_states, bind_statement, object_updates


def commit_array_plan(
    active: _BodySemanticState,
    analyzed: _AnalyzedBodyExpression,
    planned_states,
    object_updates,
) -> None:
    """Publish one fully validated structural-array plan atomically to frontend state."""
    active.adopt_object_snapshot(analyzed.object_semantics)
    active.array_states.update(planned_states)
    active.object_ids_by_binding.update(object_updates)
