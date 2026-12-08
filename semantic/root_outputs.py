"""Lexical root output declarations and prepared root graph ownership."""

import ast

from ..errors import CompileError
from ..result_keys import validate_named_result_key
from .ir import (IRAssign, IRBindLeaves, IRBinding, IRCall, IRCallableKind,
                 IRDiscardExpression, IRFinalExpression, IROutput)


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


def root_compile_mode(body):
    """Conservatively classify graph ownership from prepared IR, without lowering."""
    if not body.statements:
        return "GROUPS_ONLY"
    if not has_root_outputs(body):
        return "ROOT_REPLACEMENT"
    for statement in body.statements:
        if not isinstance(statement, (IRAssign, IRBindLeaves, IRDiscardExpression,
                                      IRFinalExpression, IROutput)):
            return "ROOT_REPLACEMENT"
        for op in statement.value.operations:
            if isinstance(op, IRBinding):
                continue
            if (isinstance(op, IRCall) and op.target.kind is IRCallableKind.BUILTIN
                    and op.target.name == "node" and dict(op.options).get("bl_idname") == "NodeGroupInput"
                    and not op.arguments):
                continue
            return "ROOT_REPLACEMENT"
    return "GROUPS_ONLY"
