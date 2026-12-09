"""Lexical authorization and detached metadata for root input declarations."""

import ast

from ..errors import CompileError
from ..nf_types import NFType
from ..result_keys import validate_named_result_key
from .builtin_calls import INPUT_DECLARATION_BUILTIN_NAMES, InputDeclarationSemantics
from .callable_contracts import canonicalize_group_input_default
from .compile_time import ConstVector
from .constants import TYPE_TOKEN_NAMES
from .consteval import ConstEvalUnavailable, _const_eval

CONFIGURABLE_INPUT_TYPES = frozenset({
    NFType.FLOAT, NFType.INT, NFType.BOOL, NFType.VECTOR, NFType.COLOR,
    NFType.ROTATION, NFType.STRING, NFType.OBJECT, NFType.MATERIAL,
})
_ROOT_KINDS = frozenset({"ROOT_TEXT", "LOCAL", "EXAMPLES"})
_VALUE_TYPES = {
    bool: NFType.BOOL, int: NFType.INT, float: NFType.FLOAT,
    str: NFType.STRING, ConstVector: NFType.VECTOR,
}


def is_input_call(node):
    """Recognize only the reserved unqualified directive."""
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "input"


def is_geometry_request(node):
    """Recognize the dedicated incoming Geometry form before declaration dispatch."""
    return (is_input_call(node) and len(node.args) == 1
            and isinstance(node.args[0], ast.Name) and node.args[0].id == "Geometry")


def _error(node, message):
    """Report a directive error at its original authored location."""
    return CompileError(f"input(): {message} at line {node.lineno}, column {node.col_offset + 1}")


def validate_label(node, label):
    """Validate an exact root interface label without normalizing its spelling."""
    try:
        validate_named_result_key(label)
    except ValueError as exc:
        raise _error(node, str(exc)) from exc
    return label


def _independent_arguments(call):
    """Return the single value expression and optional literal label."""
    if len(call.args) != 1 or isinstance(call.args[0], ast.Starred):
        raise _error(call, "expected one default value or type token")
    if len(call.keywords) > 1 or any(kw.arg != "name" for kw in call.keywords):
        raise _error(call, "only one name= keyword is supported")
    label = None
    if call.keywords:
        name = call.keywords[0].value
        if not isinstance(name, ast.Constant) or type(name.value) is not str:
            raise _error(call, "name= must be a literal string")
        label = validate_label(call, name.value)
    return call.args[0], label


def validate_root_inputs(statements, *, allowed, source, module_kind=None):
    """Check original source placement and bare-name reservation before CTFE.

    Capture validates syntax in mixed modules but never authorizes execution.
    """
    for statement in statements:
        assignment = (
            isinstance(statement, ast.Assign) and len(statement.targets) == 1
            and isinstance(statement.targets[0], ast.Name)
            and is_input_call(statement.value)
        )
        direct = statement.value if assignment else None
        parents = {child: parent for parent in ast.walk(statement) for child in ast.iter_child_nodes(parent)}
        for node in ast.walk(statement):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in INPUT_DECLARATION_BUILTIN_NAMES:
                diagnostic = ("obsolete group interface declaration" if isinstance(statement, ast.FunctionDef)
                              else "Unsupported legacy .nf interface")
                raise CompileError(f"{diagnostic} {node.func.id}() at line {node.lineno}, column {node.col_offset + 1}")
            if ((isinstance(node, ast.Name) and node.id == "input" and isinstance(node.ctx, ast.Store))
                    or (isinstance(node, ast.arg) and node.arg == "input")
                    or (isinstance(node, ast.FunctionDef) and node.name == "input" and module_kind != "PACKAGE")
                    or (isinstance(node, ast.alias) and (node.asname or node.name) == "input")):
                raise _error(node, "the bare name is reserved")
            if not is_input_call(node):
                continue
            if is_geometry_request(node):
                if node.keywords:
                    raise _error(node, "incoming Geometry does not accept keywords")
                if not allowed or not isinstance(statement, (ast.Assign, ast.Expr)):
                    raise _error(node, "incoming Geometry requires an authorized top-level expression")
                ancestor = parents.get(node)
                while ancestor is not None:
                    if isinstance(ancestor, (ast.IfExp, ast.BoolOp, ast.Lambda, ast.comprehension)):
                        raise _error(node, "incoming Geometry must be evaluated unconditionally")
                    ancestor = parents.get(ancestor)
                continue
            if not allowed or node is not direct:
                raise _error(node, "only supported in an authorized top-level root assignment")
            _, label = _independent_arguments(node)
            if label is None:
                spelling = ast.get_source_segment(source, statement.targets[0]) if source is not None else statement.targets[0].id
                validate_label(node, spelling)


def normalize_independent_input(call, target, *, source, consts):
    """Infer the exact configurable type and canonical detached default."""
    expression, label = _independent_arguments(call)
    if label is None:
        spelling = ast.get_source_segment(source, target) if source is not None else target.id
        label = validate_label(call, spelling)
    if isinstance(expression, ast.Name) and expression.id in TYPE_TOKEN_NAMES:
        typ = TYPE_TOKEN_NAMES[expression.id]
        if typ not in CONFIGURABLE_INPUT_TYPES:
            raise _error(call, f"{expression.id} is not a configurable input type")
        return InputDeclarationSemantics(label, typ, None)
    try:
        value = _const_eval(expression, consts)
    except ConstEvalUnavailable as exc:
        raise _error(call, "default must be a compile-time value") from exc
    typ = _VALUE_TYPES.get(type(value))
    if typ is None:
        raise _error(call, "default must have an unambiguous supported input type")
    return InputDeclarationSemantics(label, typ, canonicalize_group_input_default(typ, value))


class RootInputEffects:
    """Own accepted input declarations and buffer hidden expression declarations."""

    def __init__(self, identities):
        """Associate one declaration owner with an enclosing root body."""
        self.identities = identities
        self.geometry = None

    def expression(self):
        """Create a fresh expression-local effect buffer."""
        return RootInputExpressionEffects(self)


class RootInputExpressionEffects:
    """Reserve hidden identities without publishing declarations during speculation."""

    def __init__(self, owner):
        """Begin an isolated set of expression declaration effects."""
        self.owner = owner
        self.pending = []

    def geometry_binding(self):
        """Supply the same hidden Geometry binding throughout the body."""
        from .ir import IRInputDeclaration
        declaration = self.owner.geometry or next(iter(self.pending), None)
        if declaration is None:
            identities = self.owner.identities
            declaration = IRInputDeclaration(
                identities.allocate_binding_id(),
                identities.allocate_input_declaration_id("<incoming-geometry>"),
                None, "Geometry", NFType.GEOMETRY,
            )
            self.pending.append(declaration)
        return declaration.target_binding_id

    def commit(self, used_bindings, statements):
        """Publish only declarations referenced by the accepted expression program."""
        for declaration in self.pending:
            if declaration.target_binding_id in used_bindings:
                statements.append(declaration)
                self.owner.geometry = declaration
