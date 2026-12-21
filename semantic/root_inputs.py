"""Lexical authorization and detached metadata for root input declarations."""

import ast
from dataclasses import dataclass

from ..core.errors import CompileError
from ..core.nf_types import NFType
from ..core.result_keys import validate_named_result_key
from .builtin_calls import INPUT_DECLARATION_BUILTIN_NAMES
from ..core.value_defaults import canonicalize_group_input_default
from ..core.value_defaults import ConstVector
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


@dataclass(frozen=True)
class InputDeclarationSemantics:
    """Detached configurable input label, runtime type, and optional default."""

    display_name: str
    typ: NFType
    default: object | None



@dataclass(frozen=True)
class PromotionRequest:
    """One detached marker and its independently evaluated override, if supplied."""

    marker: ast.Call
    has_override: bool
    value: object
    label: str | None


def parse_promotion_request(marker, consts):
    """Evaluate an explicit override once, independently of the selected parameter."""
    expression, label = _input_arguments(marker, require_value=False)
    value = None
    if expression is not None:
        try:
            value = _const_eval(expression, consts)
        except ConstEvalUnavailable as exc:
            raise _error(marker, "parameter override must be a compile-time value") from exc
    return PromotionRequest(marker, expression is not None, value, label)


def normalize_promotion(request, parameter_name, display_name, typ, default):
    """Validate one typed promotion without allocating identities or effects."""
    marker = request.marker
    if typ not in CONFIGURABLE_INPUT_TYPES:
        raise _error(marker, f"parameter {parameter_name!r} of type {typ} cannot be promoted")
    label = validate_label(marker, request.label if request.label is not None else display_name)
    if request.has_override:
        if typ in {NFType.OBJECT, NFType.MATERIAL}:
            raise _error(marker, f"parameter {parameter_name!r} does not accept a source default")
        default = canonicalize_group_input_default(typ, request.value)
    return InputDeclarationSemantics(label, typ, default)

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


def _input_arguments(call, *, require_value):
    """Return the single value expression and optional literal label."""
    if len(call.args) > 1 or (require_value and not call.args) or any(isinstance(arg, ast.Starred) for arg in call.args):
        raise _error(call, "expected one default value or type token")
    if len(call.keywords) > 1 or any(kw.arg != "name" for kw in call.keywords):
        raise _error(call, "only one name= keyword is supported")
    label = None
    if call.keywords:
        name = call.keywords[0].value
        if not isinstance(name, ast.Constant) or type(name.value) is not str:
            raise _error(call, "name= must be a literal string")
        label = validate_label(call, name.value)
    return (call.args[0] if call.args else None), label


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
            if not allowed or not isinstance(statement, (ast.Assign, ast.Expr)):
                raise _error(node, "requires an authorized top-level expression")
            ancestor = parents.get(node)
            while ancestor is not None:
                if isinstance(ancestor, (ast.IfExp, ast.BoolOp, ast.Lambda, ast.comprehension)):
                    raise _error(node, "must be evaluated unconditionally")
                ancestor = parents.get(ancestor)
            if is_geometry_request(node):
                if node.keywords:
                    raise _error(node, "incoming Geometry does not accept keywords")
                continue
            if node is not direct:
                parent = parents.get(node)
                if isinstance(parent, ast.keyword):
                    if parent.arg in {"__inline__", "__unique__"} or not isinstance(parents.get(parent), ast.Call):
                        raise _error(node, "not a runtime parameter")
                    if parent.arg is None and (node.args or node.keywords):
                        raise _error(node, "**input() must be empty")
                elif not isinstance(parent, ast.Call) or node not in parent.args:
                    raise _error(node, "must be a direct assignment or complete source call argument")
                _input_arguments(node, require_value=False)
                continue
            _, label = _input_arguments(node, require_value=True)
            if label is None:
                spelling = ast.get_source_segment(source, statement.targets[0]) if source is not None else statement.targets[0].id
                validate_label(node, spelling)


def normalize_independent_input(call, target, *, source, consts):
    """Infer the exact configurable type and canonical detached default."""
    expression, label = _input_arguments(call, require_value=True)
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
        self.labels = set()
        self.authored = False

    def expression(self):
        """Create a fresh expression-local effect buffer."""
        return RootInputExpressionEffects(self)


class RootInputExpressionEffects:
    """Reserve hidden identities without publishing declarations during speculation."""

    def __init__(self, owner):
        """Begin an isolated set of expression declaration effects."""
        self.owner = owner
        self.pending = []
        self.pending_geometry = None
        self.promotions = {}
        self.bulk_calls = set()
        self.semantic_bulk_authored = False

    def geometry_binding(self):
        """Supply the same hidden Geometry binding throughout the body."""
        from .ir import IRInputDeclaration
        declaration = self.owner.geometry or self.pending_geometry
        if declaration is None:
            identities = self.owner.identities
            declaration = IRInputDeclaration(
                identities.allocate_binding_id(),
                identities.allocate_input_declaration_id("<incoming-geometry>"),
                None, "Geometry", NFType.GEOMETRY,
            )
            self.pending.append(declaration)
            self.pending_geometry = declaration
        return declaration.target_binding_id

    def promote(self, marker, declaration, consts):
        """Normalize one marker with the authoritative typed parameter metadata."""
        key = marker, declaration.target_name
        existing = self.promotions.get(key)
        if existing is not None:
            return existing.target_binding_id
        typ = declaration.typ
        if typ not in CONFIGURABLE_INPUT_TYPES:
            raise _error(marker, f"parameter {declaration.target_name!r} of type {typ} cannot be promoted")
        if typ in {NFType.OBJECT, NFType.MATERIAL}:
            expr, _ = _input_arguments(marker, require_value=False)
            if expr is not None:
                raise _error(marker, f"parameter {declaration.target_name!r} does not accept a source default")
        request = parse_promotion_request(marker, consts)
        normalized = normalize_promotion(
            request, declaration.target_name, declaration.display_name, typ, declaration.default,
        )
        return self.allocate_promotion(marker, declaration.target_name, normalized)

    def allocate_promotion(self, marker, parameter_name, normalized):
        """Allocate or reuse the declaration for one accepted marker and parameter."""
        from .ir import IRInputDeclaration
        key = marker, parameter_name
        existing = self.promotions.get(key)
        if existing is not None:
            return existing.target_binding_id
        identities = self.owner.identities
        declared = IRInputDeclaration(
            identities.allocate_binding_id(),
            identities.allocate_input_declaration_id("<promotion:" + parameter_name + ">"),
            None, normalized.display_name, normalized.typ, normalized.default,
            normalized.default is not None,
        )
        self.pending.append(declared)
        self.promotions[key] = declared
        return declared.target_binding_id

    def commit(self, used_bindings, statements, accepted_nodes=()):
        """Publish only referenced declarations, in accepted semantic traversal order."""
        for declaration in self.pending:
            if declaration.target_binding_id not in used_bindings:
                continue
            if declaration.typ is NFType.GEOMETRY:
                self.owner.geometry = declaration
            else:
                if declaration.display_name in self.owner.labels:
                    raise CompileError(f"input(): duplicate input label {declaration.display_name!r}")
                self.owner.labels.add(declaration.display_name)
            self.owner.authored = True
            statements.append(declaration)
        if self.semantic_bulk_authored or self.bulk_calls.intersection(accepted_nodes):
            self.owner.authored = True


def bind_root_source_arguments(parameters, call, name, effects, *, occurrence):
    """Bind explicit operands before inserting typed requests for unbound parameters."""
    from .callable_contracts import bind_unified_source_arguments
    keywords = []
    bulk = None
    for kw in call.keywords:
        if kw.arg is None and is_input_call(kw.value):
            if effects is None or kw.value.args or kw.value.keywords or bulk is not None:
                raise _error(kw.value, "expected one authorized empty **input() marker")
            bulk = kw.value
        else:
            keywords.append((kw.arg, kw.value))
    if any(isinstance(arg, ast.Starred) for arg in call.args):
        raise CompileError(f"{name}() does not support starred arguments")
    if bulk is None:
        return bind_unified_source_arguments(parameters, tuple(call.args), tuple(keywords), name)

    def missing_marker(_parameter):
        """Represent a missing argument directly, never as a synthetic AST call."""
        return bulk

    bound = bind_unified_source_arguments(parameters, tuple(call.args), tuple(keywords), name,
                                         fill_unbound=missing_marker)
    effects.bulk_calls.add(occurrence)
    return bound
