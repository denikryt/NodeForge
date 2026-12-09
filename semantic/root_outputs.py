"""Lexical root output declarations and prepared root graph ownership."""

import ast

from ..errors import CompileError
from ..nf_types import NFType
from .inline_arguments import inline_parameter_specs, inline_parameter_is_direct_single_sink
from .value_materialization import (join_is_identity, named_vector_requires_output,
                                    vector_components_are_deferred)
from ..result_keys import validate_named_result_key
from .ir import (IRAssign, IRBindLeaves, IRBinding, IRCall, IRCallableKind,
                 IRDiscardExpression, IRFinalExpression, IROutput, IRInputDeclaration,
                 IRFunctionMaterializationMode, IRLiteral, IRVectorLiteral, IRPanelDeclaration)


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


def _structural_inline_call(operation, session, deferred_values):
    """Check argument delivery and return realization in the exact inline occurrence."""
    prepared = session.get_inline_prepared(operation.materialization)
    body = prepared.group.body
    deferred_origins = set()
    for parameter, origin, mode, operand in inline_parameter_specs(operation, prepared):
        deferred = mode != "runtime" or operand.id in deferred_values
        if not deferred:
            # The physical inline binder widens an Int socket via Math, even
            # when no statement subsequently reads the parameter.
            if parameter.typ is NFType.FLOAT and operand.typ is NFType.INT:
                return False
            continue
        if (parameter.typ is not NFType.STRING
                and not inline_parameter_is_direct_single_sink(body, origin)):
            return False
        deferred_origins.add(origin)
    deferred_bindings = {
        statement.target_binding_id for statement in body.statements
        if isinstance(statement, IRInputDeclaration)
        and statement.declaration_id in deferred_origins
    }
    return _structural_body(body, session, deferred_bindings=deferred_bindings, inline=True)


def _structural_body(body, session, *, deferred_bindings=(), inline=False):
    """Prove the structural subset creates no ordinary physical node.

    Track only deferred-versus-physical values; this is not constant evaluation
    or a second lowering pass. A nonstructural operation immediately ends the
    proof. Inline calls materialize their returned values, including defaults.
    """
    deferred_bindings = set(deferred_bindings)
    explicit_deferred = []
    auto_deferred = False
    for statement in body.statements:
        if isinstance(statement, IRInputDeclaration):
            if statement.target_name is not None:
                auto_deferred = statement.target_binding_id in deferred_bindings
            continue
        if isinstance(statement, IRPanelDeclaration):
            auto_deferred = False
            continue
        if not isinstance(statement, (IRAssign, IRBindLeaves, IRDiscardExpression,
                                      IRFinalExpression, IROutput)):
            return False
        deferred_values = set()
        program = statement.value
        for op in program.operations:
            if isinstance(op, IRBinding):
                if op.binding_id in deferred_bindings:
                    deferred_values.add(op.result.id)
                continue
            if isinstance(op, (IRLiteral, IRVectorLiteral)):
                deferred_values.add(op.result.id)
                continue
            if isinstance(op, IRCall) and op.target.kind is IRCallableKind.BUILTIN:
                if (op.target.name == "node" and dict(op.options).get("bl_idname") == "NodeGroupInput"
                        and not op.arguments):
                    continue
                if op.target.name == "vector" and vector_components_are_deferred(
                    op, lambda index: op.arguments[index].value.id in deferred_values
                ):
                    deferred_values.add(op.results[0].id)
                    continue
                if op.target.name == "join" and join_is_identity(len(op.arguments)):
                    # Geometry is already a physical socket, including incoming Geometry.
                    continue
            if (session is not None and isinstance(op, IRCall) and op.materialization is not None
                    and op.materialization.mode is IRFunctionMaterializationMode.INLINE
                    and _structural_inline_call(op, session, deferred_values)):
                # A successful inline call always returns physical outputs.
                continue
            return False

        if isinstance(statement, IRAssign):
            auto_deferred = program.result.id in deferred_values
            if auto_deferred and named_vector_requires_output(program):
                # Named vector construction intentionally realizes its identity.
                return False
            deferred_bindings.discard(statement.binding_id)
            if auto_deferred:
                deferred_bindings.add(statement.binding_id)
        elif isinstance(statement, IRBindLeaves):
            for binding in statement.bindings:
                deferred_bindings.discard(binding.destination)
                if binding.source.id in deferred_values:
                    deferred_bindings.add(binding.destination)
            auto_deferred = False
        elif isinstance(statement, IROutput):
            explicit_deferred.append(program.result.id in deferred_values)
            auto_deferred = False
        elif isinstance(statement, IRFinalExpression):
            auto_deferred = program.result.id in deferred_values
        else:
            auto_deferred = False

    # Inline returns prefer explicit results. Root lower_body realizes both
    # explicit outputs and the final automatic result.
    return not any(explicit_deferred) and (not auto_deferred or (inline and bool(explicit_deferred)))


def root_compile_mode(body, session=None):
    """Classify prepared ordinary graph ownership independently of authored directions."""
    if not body.statements:
        return "GROUPS_ONLY"
    if not body.root_input_authored and not has_root_outputs(body):
        return "ROOT_REPLACEMENT"
    return "GROUPS_ONLY" if _structural_body(body, session) else "ROOT_REPLACEMENT"
