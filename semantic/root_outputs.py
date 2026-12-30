"""Lexical root output declarations and prepared root graph ownership."""

import ast
from typing import Mapping, Protocol

from .source_callables import PreparedSourceCallable

from ..core.errors import CompileError
from ..core.nf_types import NFType
from .inline_arguments import inline_parameter_specs, inline_parameter_is_direct_single_sink
from .value_materialization import (join_is_identity, named_vector_requires_output,
                                    vector_components_are_deferred)
from ..core.result_keys import validate_named_result_key
from ..core.compiler_identities import BindingId
from .ir import (IRBody, IRProgram, IRAssign, IRBindLeaves, IRBinding, IRCall, IRCallableKind,
                 IRDiscardExpression, IRFinalExpression, IROutput, IRInputDeclaration,
                 IRFunctionMaterialization, IRFunctionMaterializationMode, IRLiteral, IRVectorLiteral, IRPanelDeclaration)


class _InlinePreparation(Protocol):
    """Borrow already prepared inline regions without depending on their compiler."""

    def get_inline_prepared(self, materialization: IRFunctionMaterialization) -> PreparedSourceCallable:
        """Return the region captured for this inline occurrence."""
        ...


def is_output_call(node):
    """Identify the reserved bare-name directive, independent of qualified calls."""
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "output"


def _error(call, message):
    """Attach the authored call's original location to a directive diagnostic."""
    return CompileError(f"output(): {message} at line {call.lineno}, column {call.col_offset + 1}")


def output_items(call, *, source):
    """Resolve exact authored labels without changing normalized expression bindings."""
    if call.keywords or not call.args or any(isinstance(arg, ast.Starred) for arg in call.args):
        raise _error(call, "expected positional Geometry arguments or a named dictionary")
    if len(call.args) == 1:
        value = call.args[0]
        if isinstance(value, ast.Dict):
            if not value.keys or any(not isinstance(key, ast.Constant) or not isinstance(key.value, str)
                                     for key in value.keys):
                raise _error(call, "expected a nonempty dictionary with literal string keys")
            items = tuple((key.value, expr) for key, expr in zip(value.keys, value.values))
        else:
            items = (("Geometry", value),)
    elif len(call.args) == 2 and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        raise _error(call, "legacy output(name, value) syntax is unsupported; use a named dictionary")
    elif all(isinstance(arg, ast.Name) for arg in call.args):
        # Python normalizes Name.id to NFKC. Socket names are literal labels,
        # not binding identities, so recover their spelling from source spans.
        if source is None:
            raise _error(call, "original source is required for positional output labels")
        items = tuple((ast.get_source_segment(source, arg), arg) for arg in call.args)
        if any(name is None for name, _ in items):
            raise _error(call, "cannot recover positional output label from source")
    else:
        raise _error(call, "multiple arguments must be variable names; use a named dictionary for expressions")
    seen = set()
    for name, expr in items:
        try:
            validate_named_result_key(name)
        except ValueError as error:
            raise _error(call, str(error)) from error
        if name in seen:
            raise _error(call, f"duplicate output label {name!r}")
        if isinstance(expr, (ast.Dict, ast.List, ast.Tuple, ast.Starred)):
            raise _error(call, "expected a single Geometry value")
        seen.add(name)
    return items


def validate_root_outputs(statements, *, allowed, source):
    """Validate lexical placement and labels before any source residualization."""
    seen = set()
    for statement in statements:
        direct = statement.value if isinstance(statement, ast.Expr) and is_output_call(statement.value) else None
        for node in ast.walk(statement):
            if not is_output_call(node):
                continue
            if not allowed or node is not direct:
                raise _error(node, "only supported as a top-level call in a root script")
            for name, _ in output_items(node, source=source):
                if name in seen:
                    raise _error(node, f"duplicate output label {name!r}")
                seen.add(name)


def has_root_outputs(body):
    """Return whether the prepared root declares the entire OUTPUT direction."""
    return any(isinstance(statement, IROutput) for statement in body.statements)


def _structural_inline_call(operation, session, values):
    """Prove a same-tree call creates no ordinary nodes and classify each result."""
    prepared = session.get_inline_prepared(operation.materialization)
    body = prepared.group.body
    origins = {}
    for parameter, origin, mode, operand in inline_parameter_specs(operation, prepared):
        kind = values.get(operand.id, "physical") if mode == "runtime" else (
            "absent" if mode == "absent" else "deferred"
        )
        if kind == "physical":
            # A real Int socket widens via a Math node even if unused.
            if parameter.typ is NFType.FLOAT and operand.typ is NFType.INT:
                return None
        elif kind == "deferred":
            if (parameter.typ is not NFType.STRING
                    and not inline_parameter_is_direct_single_sink(body, origin)):
                return None
        origins[origin] = kind
    bindings = {
        stmt.target_binding_id: origins[stmt.declaration_id]
        for stmt in body.statements if isinstance(stmt, IRInputDeclaration)
    }
    return _structural_body(body, session, bindings=bindings, inline=True)


def _structural_vector_is_deferred(operation: IRCall, values: Mapping[int, str]) -> bool:
    """Classify vector components using this operation's admitted runtime operands."""
    return vector_components_are_deferred(
        operation, lambda index: values.get(operation.arguments[index].value.id) == "deferred",
    )


def _structural_program_values(
    program: IRProgram, session: "_InlinePreparation | None",
    bindings: Mapping[BindingId, str],
) -> dict[int, str] | None:
    """Classify a program in order, stopping at its first physical operation."""
    values = {}
    for op in program.operations:
        if isinstance(op, IRBinding):
            values[op.result.id] = bindings.get(op.binding_id, "physical")
            continue
        if isinstance(op, (IRLiteral, IRVectorLiteral)):
            values[op.result.id] = "deferred"
            continue
        if isinstance(op, IRCall) and op.target.kind is IRCallableKind.BUILTIN:
            if (op.target.name == "node" and dict(op.options).get("bl_idname") == "NodeGroupInput"
                    and not op.arguments):
                continue
            if op.target.name == "vector" and _structural_vector_is_deferred(op, values):
                values[op.results[0].id] = "deferred"
                continue
            if op.target.name == "join" and join_is_identity(len(op.arguments)):
                values[op.results[0].id] = values.get(op.arguments[0].value.id, "physical")
                continue
        if (session is not None and isinstance(op, IRCall) and op.materialization is not None
                and op.materialization.mode is IRFunctionMaterializationMode.INLINE):
            kinds = _structural_inline_call(op, session, values)
            if kinds is not None and len(kinds) == len(op.results):
                values.update((result.id, kind) for result, kind in zip(op.results, kinds))
                continue
        return None

    return values


def _structural_body(
    body: IRBody, session: "_InlinePreparation | None", *,
    bindings: Mapping[BindingId, str] | None = None, inline: bool = False,
) -> tuple[str, ...] | None:
    """Return result kinds for a structural-only body, or None if not proven."""
    bindings = dict(bindings or {})
    explicit = []
    auto = None
    for statement in body.statements:
        if isinstance(statement, IRInputDeclaration):
            if statement.target_name is not None:
                auto = bindings.get(statement.target_binding_id, "physical")
            continue
        if isinstance(statement, IRPanelDeclaration):
            auto = None
            continue
        if not isinstance(statement, (IRAssign, IRBindLeaves, IRDiscardExpression,
                                      IRFinalExpression, IROutput)):
            return None
        program = statement.value
        values = _structural_program_values(program, session, bindings)
        if values is None:
            return None

        if isinstance(statement, IRAssign):
            auto = values.get(program.result.id, "physical")
            if auto == "deferred" and named_vector_requires_output(program):
                return None
            bindings[statement.binding_id] = auto
        elif isinstance(statement, IRBindLeaves):
            for binding in statement.bindings:
                bindings[binding.destination] = values.get(binding.source.id, "physical")
            auto = None
        elif isinstance(statement, IROutput):
            explicit.append(values.get(program.result.id, "physical"))
            auto = None
        elif isinstance(statement, IRFinalExpression):
            auto = values.get(program.result.id, "physical")
        else:
            auto = None

    # Concrete returns still require producers; absence has no producer.
    results = tuple(explicit) if inline and explicit else tuple(explicit) + (
        (auto,) if auto is not None else ()
    )
    return None if "deferred" in results else results


def root_compile_mode(body, session=None):
    """Classify prepared ordinary graph ownership independently of authored directions."""
    if not body.statements:
        return "GROUPS_ONLY"
    if not body.root_input_authored and not has_root_outputs(body):
        return "ROOT_REPLACEMENT"
    return "GROUPS_ONLY" if _structural_body(body, session) is not None else "ROOT_REPLACEMENT"
