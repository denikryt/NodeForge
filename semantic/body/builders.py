"""GeometryBuilder ownership and IR contribution operations."""

from __future__ import annotations

import ast

from ...core.compiler_identities import BindingId
from ...core.errors import CompileError, InternalCompilerError
from ...core.nf_types import NFType
from ..compile_time import CompileTimeState
from ..geometry_builder import GeometryBuilderState, join_binding_program as builder_join_binding_program
from ..ir import IRBindLeaves, IRLeafBinding, IRValue
from ..values import RuntimeResultShape
from .bindings import clear_nonbuilder_name_ownership
from .state import _AnalyzedBodyExpression, _BodySemanticState


def commit_construction(active: _BodySemanticState, active_compile_time: CompileTimeState, name: str) -> None:
    """Publish one fully validated fresh frontend-only builder state atomically."""
    binding_id = active.identities.allocate_binding_id()
    clear_nonbuilder_name_ownership(active, name)
    active_compile_time.discard(name)
    active.builder_states[name] = GeometryBuilderState(binding_id)


def read_names(node, active: _BodySemanticState) -> tuple[str, ...]:
    """Return deterministic builder names reached through legal ``.geometry`` reads."""
    names = []
    seen = set()
    for child in ast.walk(node):
        if (
            isinstance(child, ast.Attribute)
            and child.attr == "geometry"
            and isinstance(child.value, ast.Name)
            and child.value.id in active.builder_states
            and child.value.id not in seen
        ):
            seen.add(child.value.id)
            names.append(child.value.id)
    return tuple(names)


def constructor_targets(stmts) -> set[str]:
    """Return source names directly rebound to fresh builders in a statement region."""
    targets = set()
    for statement in stmts:
        for child in ast.walk(statement):
            if (
                isinstance(child, ast.Assign)
                and len(child.targets) == 1
                and isinstance(child.targets[0], ast.Name)
                and isinstance(child.value, ast.Call)
                and isinstance(child.value.func, ast.Name)
                and child.value.func.id == "geometry_builder"
            ):
                targets.add(child.targets[0].id)
    return targets


def ensure_current(active: _BodySemanticState, name: str, statement_sink: list) -> BindingId:
    """Materialize one frontend builder snapshot into its stable hidden Geometry slot."""
    state_record = active.builder_states.get(name)
    if state_record is None:
        raise CompileError(f"Unknown name: {name}")
    if state_record.has_current:
        return state_record.state_binding_id
    program = builder_join_binding_program(state_record.pending_binding_ids)
    if not isinstance(program.result, IRValue):
        raise InternalCompilerError("Internal error: GeometryBuilder snapshot did not produce Geometry")
    statement_sink.append(
        IRBindLeaves(
            program,
            (IRLeafBinding(program.result, state_record.state_binding_id, NFType.GEOMETRY),),
        )
    )
    active.builder_states[name] = state_record.current()
    return state_record.state_binding_id


def persist_geometry_argument(
    active: _BodySemanticState,
    analyzed: _AnalyzedBodyExpression,
    statement_sink: list,
    *,
    diagnostic: str,
) -> BindingId:
    """Persist one validated Geometry expression into a hidden frontend-owned binding."""
    if not isinstance(analyzed.result_shape, RuntimeResultShape) or analyzed.result_shape.typ is not NFType.GEOMETRY:
        raise CompileError(diagnostic)
    if not isinstance(analyzed.program.result, IRValue):
        raise CompileError(diagnostic)
    binding_id = active.identities.allocate_binding_id()
    statement_sink.append(
        IRBindLeaves(
            analyzed.program,
            (IRLeafBinding(analyzed.program.result, binding_id, NFType.GEOMETRY),),
        )
    )
    active.adopt_object_snapshot(analyzed.object_semantics)
    return binding_id


def append_binding(active: _BodySemanticState, name: str, binding_id: BindingId, statement_sink: list) -> None:
    """Apply one builder contribution while preserving pre/post-snapshot Join topology."""
    state_record = active.builder_states[name]
    if not state_record.has_current:
        active.builder_states[name] = state_record.with_pending(binding_id)
        return
    program = builder_join_binding_program((state_record.state_binding_id, binding_id))
    statement_sink.append(
        IRBindLeaves(
            program,
            (IRLeafBinding(program.result, state_record.state_binding_id, NFType.GEOMETRY),),
        )
    )
    active.changed_runtime_ids.add(state_record.state_binding_id)
