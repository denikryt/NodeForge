"""Pure Python semantic resolution and type checking for migrated expressions."""

from __future__ import annotations

import ast
import inspect
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import Mapping

from ..compiler_identities import (
    BindingId,
    GroupCompilationIdentity,
    local_function_id,
    module_definition_function_id,
)
from .call_resolution import (
    AnalyzedCall,
    AnalyzedCallOperand,
    AnalyzedStaticCallOperand,
    CallableEnvironment,
    CallableKind,
    ContextReadCallResult,
    NamedOutputsCallResult,
    ProjectedCallResult,
    ResolvedCallable,
    RuntimeCallResult,
    TupleCallResult,
    non_callable_source_binding_error,
    package_candidates_for_unqualified,
    local_directory_candidates_for_unqualified,
    resolve_package_callable,
    resolve_local_callable,
    resolve_simple_callable,
)
from .builtin_calls import (
    IR_CAPABLE_BUILTIN_NAMES,
    INPUT_DECLARATION_BUILTIN_NAMES,
    INPUT_DECLARATION_PLACEMENT_ERROR,
    analyze_builtin_call,
)
from ..function_instances import function_materialization_owner_scope
from .call_modifiers import FunctionCallModifiers, extract_function_call_modifiers, reject_unsupported_modifiers
from .constants import (
    OBJECT_PROPERTY_TYPES,
    TYPE_BOOL,
    TYPE_FLOAT,
    TYPE_GEOMETRY,
    TYPE_INT,
    TYPE_OBJECT,
    TYPE_STRING,
    TYPE_TOKEN_NAMES,
    TYPE_VECTOR,
    _ALLOWED_CONSTS,
    _BIN_OPS,
    _BOOLEAN_OPS,
    _COMPARE_OPS,
)
from .consteval import NOT_FOLDABLE, ConstEvalUnavailable, _const_eval, try_runtime_fold
from .compile_time import CompileTimeSnapshot, detached_compile_time_mapping, _is_const_vector
from ..errors import CompileError, InternalCompilerError
from ..nf_types import NFType
from .class_types import ClassType, ClassLayout, RuntimeType, physical_type
from .class_declarations import ClassStoreExpression
from ..nf_types import NUMERIC_NF_TYPES
from ..extension_result_api import ResultRuntimeArg, ResultStaticArg
from ..extension_semantic_api import RuntimeRef
from .numeric_semantics import (
    INT_MIN,
    normalize_float_constant,
    normalize_int_constant,
    resolve_numeric_binary,
    resolve_numeric_unary_minus,
)
from .runtime_bindings import RuntimeBindingSymbol
from .group_context import GroupContextSlot
from .callable_contracts import (
    bind_imported_source_arguments,
    SourceCallableParameter,
    canonicalize_group_input_default,
    source_argument_type_matches,
)
from .ir import (
    IRFunctionMaterialization, IRFunctionMaterializationMode,
    IRExtensionMaterialization, IRExtensionMaterializationMode,
)
from ..evaluation_modes import EvaluationMode
from .evaluation_resolution import CompileTimeSelection, RuntimeRequired, resolve_argument_evaluation
from .extension_input_promotion import PromotedArgument, bind_extension_candidate, prepare_extension_arguments
from .root_inputs import PromotionRequest
from ..extensions.contracts import (
    ExtensionCallableSpec,
    TypeSpec,
    is_structured_parameter_type_spec,
)
from ..extensions.semantics import (
    ExtensionDependencySource,
    ExtensionExecutionForm,
    ExtensionSemanticPayload,
    SemanticInvocation,
    compact_extension_semantic_payload,
    classify_extension_execution,
    semantic_type_compatible,
)
from ..extensions.values import (
    AmbiguousStaticNFType,
    ExtensionValue,
    select_declared_nf_type,
    static_nf_type,
    type_spec_accepts_nf,
)
from .source_callables import (
    serialize_local_signature,
    has_source_value_binding,
)
from ..type_capabilities import SWITCH_INPUT_TYPES
from .object_semantics import ObjectSemanticRegistry
from .values import (
    ArrayResultShape,
    ExtensionResultShape,
    NamedOutputsResultShape,
    ObjectInfoState,
    ObjectSemanticId,
    ObjectSemanticSnapshot,
    RuntimeResultShape,
    SemanticResultShape,
    StructuralArrayId,
    StructuralArrayRef,
    StructuralArraySnapshot,
    StructuralBindingSymbol,
    StructuralRuntimeLeaf,
    TupleResultShape,
)


_RESERVED_VALUE_LABELS = {
    "DSL builtin",
    "imported function",
    "local function",
    "backend helper",
    "embedded-system constructor",
    "reserved helper",
}


@dataclass(frozen=True)
class SemanticConstant:
    """Detached immutable runtime-materializable view of one compile-time value."""

    kind: str
    typ: NFType | None = None
    value: object | None = None
    items: tuple["SemanticConstant", ...] = ()

    def __post_init__(self):
        """Reject non-canonical runtime type identities when a type is present."""
        if self.typ is not None and not isinstance(self.typ, NFType):
            raise TypeError("typ must be an NFType or None")


@dataclass(frozen=True)
class SemanticEnvironment:
    """Immutable semantic metadata snapshot used by one expression analysis."""

    runtime_bindings: Mapping[str, RuntimeBindingSymbol]
    constants: Mapping[str, SemanticConstant]
    const_eval_values: Mapping[str, object]
    reserved_name_labels: Mapping[str, str]
    callable_environment: CallableEnvironment
    structural_bindings: Mapping[str, StructuralBindingSymbol] = field(default_factory=lambda: MappingProxyType({}))
    structural_arrays: StructuralArraySnapshot = field(default_factory=lambda: StructuralArraySnapshot({}, {}))
    builder_bindings: Mapping[str, BindingId] = field(default_factory=lambda: MappingProxyType({}))
    extension_bindings: Mapping[str, ExtensionSemanticPayload] = field(default_factory=lambda: MappingProxyType({}))
    object_semantics: ObjectSemanticSnapshot | None = None
    available_group_context_slots: frozenset[GroupContextSlot] = frozenset()
    source_callable_session: object | None = None
    source_definition_owner: str | None = None
    source_owner_scope: str | None = None
    source_call_site_allocator: object | None = None
    extension_call_site_allocator: object | None = None
    physical_owner_scope: str | None = None
    helper_namespace: str = "Group"
    extension_registry: object | None = None
    runtime_role: object = None
    lexical_owned_names: frozenset[str] = frozenset()
    lexical_callable_aliases: frozenset[str] = frozenset()
    root_input_effects: object | None = None


@dataclass(frozen=True)
class ResolvedName:
    """Describe how one reached source name resolved in the semantic frontend."""

    kind: str
    typ: RuntimeType | None
    name: str | None = None
    value: object | None = None
    binding_id: BindingId | None = None
    structural_binding: StructuralBindingSymbol | None = None
    array_id: StructuralArrayId | None = None

    def __post_init__(self):
        """Reject inconsistent canonical source-name resolution metadata."""
        if self.typ is not None and not isinstance(self.typ, RuntimeType):
            raise TypeError("typ must be an NFType or ClassType or None")
        if self.kind == "structural_array":
            if self.typ is not None or not isinstance(self.array_id, StructuralArrayId):
                raise ValueError("structural_array resolution requires array_id and no runtime type")
            if self.binding_id is not None or self.structural_binding is not None:
                raise ValueError("structural_array resolution cannot carry runtime/fixed structural binding metadata")
        elif self.array_id is not None:
            raise ValueError("array_id is valid only for structural_array resolution")


@dataclass(frozen=True)
class ExpressionFact:
    """Store normalized semantic facts and result shape for one AST expression."""

    result_shape: SemanticResultShape
    operation: str | None = None
    compare_operations: tuple[str, ...] = ()
    resolved_name: ResolvedName | None = None
    literal_value: object | None = None
    analyzed_call: AnalyzedCall | None = None
    call_operand_nodes: tuple[ast.expr | BindingId, ...] = ()
    object_info_state: ObjectInfoState | None = None
    array_id: StructuralArrayId | None = None
    semantic_payload: ExtensionSemanticPayload | None = None
    class_layout: ClassLayout | None = None
    class_arguments: tuple[ast.expr | None, ...] = ()


@dataclass(frozen=True)
class ExpressionAnalysis:
    """Ephemeral AST-associated semantic facts plus detached frontend semantic snapshots."""

    root: ast.expr
    facts: Mapping[ast.AST, ExpressionFact]
    object_semantics: ObjectSemanticSnapshot | None = None
    available_group_context_slots: frozenset[GroupContextSlot] = frozenset()
    source_callable_session: object | None = None
    source_definition_owner: str | None = None
    source_owner_scope: str | None = None
    source_call_site_allocator: object | None = None
    helper_namespace: str = "Group"
    structural_arrays: StructuralArraySnapshot = field(default_factory=lambda: StructuralArraySnapshot({}, {}))
    used_extension_owners: frozenset[tuple[str, ...]] = frozenset()
    extension_registry: object | None = None



def _is_number_type(typ):
    """Return whether *typ* follows the existing scalar Math-node contract."""
    return typ in NUMERIC_NF_TYPES


def _require_runtime_shape(fact: ExpressionFact, context: str) -> RuntimeResultShape:
    """Return a runtime shape or reject a structural result in *context*."""
    shape = fact.result_shape
    if isinstance(shape, RuntimeResultShape):
        return shape
    if context == "if-expression result" and isinstance(shape, ArrayResultShape):
        raise CompileError("if-expression cannot return arrays")
    if isinstance(shape, TupleResultShape):
        raise CompileError(
            f"{context} received a tuple of {len(shape.items)} values; unpack it or select an element by a compile-time index"
        )
    if isinstance(shape, NamedOutputsResultShape):
        raise CompileError(f"Named multi-output results are structural and cannot be used in {context}")
    raise CompileError(f"{context} requires a runtime value")


def _require_runtime_type(fact, context):
    """Return a runtime type or reject a structural result in *context*."""
    return _require_runtime_shape(fact, context).typ


def _is_array_result(fact):
    """Return whether one analyzed expression yields compiler-structural array data."""
    return isinstance(fact.result_shape, ArrayResultShape)


def _validate_known_int_domain(expr, environment):
    """Reject hard Int-domain errors when one typed numeric expression is statically known.

    This is semantic validation only. A successful compile-time evaluation does not
    replace the runtime expression or authorize graph folding.
    """
    try:
        _const_eval(expr, environment.const_eval_values)
    except ConstEvalUnavailable:
        return


def _validate_binary(op_type, left_typ, right_typ):
    """Return the type-directed result for one semantically valid binary operation."""
    operation = _BIN_OPS.get(op_type)
    if operation is None:
        raise CompileError(f"Unsupported binary operator: {op_type.__name__}")
    numeric_result = resolve_numeric_binary(operation, left_typ, right_typ)
    if numeric_result is not None:
        return numeric_result
    if op_type in {ast.Add, ast.Sub} and left_typ == TYPE_VECTOR and right_typ == TYPE_VECTOR:
        return TYPE_VECTOR
    if op_type is ast.Mult:
        if left_typ == TYPE_VECTOR and _is_number_type(right_typ):
            return TYPE_VECTOR
        if _is_number_type(left_typ) and right_typ == TYPE_VECTOR:
            return TYPE_VECTOR
        if left_typ == TYPE_VECTOR and right_typ == TYPE_VECTOR:
            return TYPE_VECTOR
    if op_type is ast.Div and left_typ == TYPE_VECTOR and _is_number_type(right_typ):
        return TYPE_VECTOR
    raise CompileError(f"Unsupported operation between {left_typ} and {right_typ}")


def _validate_compare(left_typ, right_typ):
    """Apply the current comparison type contract without backend materialization."""
    if _is_number_type(left_typ) and _is_number_type(right_typ):
        return
    if left_typ == right_typ and left_typ in {TYPE_BOOL, TYPE_VECTOR}:
        return
    raise CompileError("Comparison inputs must both be numeric, both Bool, or both Vector")


def _normalize_semantic_constant_inner(value, active):
    """Return one semantic constant plus whether its container graph contains a cycle."""
    if type(value) is bool:
        return SemanticConstant("scalar", TYPE_BOOL, value), False
    if type(value) is int:
        return SemanticConstant("scalar", TYPE_INT, normalize_int_constant(value)), False
    if type(value) is float:
        return SemanticConstant("scalar", TYPE_FLOAT, normalize_float_constant(value)), False
    if isinstance(value, str):
        return SemanticConstant("scalar", TYPE_STRING, value), False
    if _is_const_vector(value) or (
        isinstance(value, (list, tuple))
        and len(value) == 3
        and all(isinstance(item, (int, float)) and not isinstance(item, bool) for item in value)
    ):
        return (
            SemanticConstant(
                "vector",
                TYPE_VECTOR,
                tuple(normalize_float_constant(item) for item in value),
            ),
            False,
        )
    if isinstance(value, (list, tuple)):
        identity = id(value)
        if identity in active:
            return SemanticConstant("unsupported"), True
        active.add(identity)
        try:
            normalized_items = tuple(
                _normalize_semantic_constant_inner(item, active)
                for item in value
            )
        finally:
            active.remove(identity)
        if any(cyclic for _, cyclic in normalized_items):
            return SemanticConstant("unsupported"), True
        return SemanticConstant(
            "array",
            items=tuple(item for item, _ in normalized_items),
        ), False
    return SemanticConstant("unsupported"), False


def _normalize_semantic_constant(value):
    """Return the immutable semantic runtime view of one detached compile-time constant, cycle-safely."""
    constant, _ = _normalize_semantic_constant_inner(value, set())
    return constant


def build_semantic_constant_snapshot(compile_time: CompileTimeSnapshot):
    """Build detached semantic and const-eval mappings from one compile-time snapshot."""
    if not isinstance(compile_time, CompileTimeSnapshot):
        raise TypeError("compile_time must be a CompileTimeSnapshot")
    values = compile_time.values
    semantic = {
        name: _normalize_semantic_constant(value)
        for name, value in values.items()
    }
    const_eval_values = detached_compile_time_mapping(values)
    return MappingProxyType(semantic), MappingProxyType(const_eval_values)


def _shape_for_constant(constant):
    """Return the recursive semantic result shape for one supported constant."""
    if constant.kind in {"scalar", "vector"}:
        return RuntimeResultShape(constant.typ)
    if constant.kind == "array":
        return ArrayResultShape(tuple(_shape_for_constant(item) for item in constant.items))
    raise CompileError("Unsupported compile-time value in runtime expression")


def _call_result_types(result):
    """Return runtime leaf types from one normalized call result contract."""
    if isinstance(result, RuntimeCallResult):
        return (result.typ,)
    if isinstance(result, TupleCallResult):
        return tuple(result.types)
    if isinstance(result, NamedOutputsCallResult):
        return tuple(typ for _name, typ in result.items)
    if isinstance(result, ProjectedCallResult):
        return tuple(result.types)
    if isinstance(result, ContextReadCallResult):
        return (result.typ,)
    raise InternalCompilerError("Internal error: unsupported analyzed call result contract")




def _source_result_spec(contract):
    """Preserve the explicit carrier and ordered leaves of a prepared source call."""
    outputs = contract.outputs
    if not outputs:
        raise CompileError(f"Source function {contract.function_id.name}() has no outputs")
    if outputs[0].result_name is not None:
        return NamedOutputsCallResult(tuple((output.result_name, output.typ) for output in outputs))
    types = tuple(output.typ for output in outputs)
    return RuntimeCallResult(types[0]) if len(types) == 1 else TupleCallResult(types)


def _extension_result_spec(spec: ExtensionCallableSpec, resolved_schema=None):
    """Convert one exact extension result TypeSpec to the existing analyzed call shape."""
    if spec.result.kind == "DYNAMIC_RESULTS":
        if resolved_schema is None:
            raise InternalCompilerError("Internal error: dynamic extension result has not been resolved")
        if type(resolved_schema) is NFType:
            return RuntimeCallResult(resolved_schema)
        return NamedOutputsCallResult(tuple(resolved_schema))
    if spec.result.kind == "NAMED_RESULTS":
        return NamedOutputsCallResult(spec.result.named_items)
    if spec.result.kind == "NF_SET":
        return RuntimeCallResult(next(iter(spec.result.nf_types)))
    return TupleCallResult(tuple(next(iter(item.nf_types)) for item in spec.result.items))


def _extension_explicit_modes(spec: ExtensionCallableSpec, bound: inspect.BoundArguments) -> dict[int, EvaluationMode]:
    """Map explicit source AST occurrence identity to the candidate-required evaluation mode."""
    modes: dict[int, EvaluationMode] = {}
    by_name = {parameter.name: parameter for parameter in spec.parameters}
    for name, value in bound.arguments.items():
        parameter = by_name[name]
        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            for item in value:
                if isinstance(item, ast.AST):
                    modes[id(item)] = parameter.evaluation_mode
        elif isinstance(value, ast.AST):
            modes[id(value)] = parameter.evaluation_mode
    return modes


def _extension_materialization(modifiers, environment, resolved):
    """Freeze physical extension mode and occurrence once during semantic analysis."""
    from .call_modifiers import unsupported_unique

    name = resolved.source_name
    if modifiers.unique_was_explicit:
        raise unsupported_unique(name)
    mode = (IRExtensionMaterializationMode.GROUPED if modifiers.inline is False
            else IRExtensionMaterializationMode.INLINE)
    allocator = environment.extension_call_site_allocator
    site = allocator(resolved.target) if callable(allocator) else None
    if mode is IRExtensionMaterializationMode.GROUPED and site is None:
        raise InternalCompilerError("Internal error: grouped extension requires physical occurrence identity")
    return IRExtensionMaterialization(mode, site)


def _analyze_extension_backend_call(
    node: ast.Call,
    cleaned_call: ast.Call,
    resolved: ResolvedCallable,
    environment: SemanticEnvironment,
    analyze,
    call_result_shape,
    extension_materialization,
):
    """Preserve the reviewed backend-only extension acquisition/overload path."""
    name = resolved.source_name
    if any(isinstance(argument, ast.Starred) for argument in cleaned_call.args):
        raise CompileError(f"{name}() does not support caller-side * argument expansion")
    effects = environment.root_input_effects
    arguments = prepare_extension_arguments(
        cleaned_call.args, cleaned_call.keywords, name, effects, environment.const_eval_values,
    )

    registry = environment.extension_registry
    if registry is None:
        raise InternalCompilerError("Internal error: extension call has no immutable extension registry")
    family = registry.callable_specs(resolved.target)
    candidates: list[tuple[int, ExtensionCallableSpec, inspect.BoundArguments]] = []
    promotion_errors = []
    for index, spec in enumerate(family):
        try:
            bound = bind_extension_candidate(spec, arguments, name)
        except InternalCompilerError:
            raise
        except CompileError as exc:
            promotion_errors.append(str(exc))
            continue
        except TypeError:
            continue
        candidates.append((index, spec, bound))
    if not candidates:
        if promotion_errors:
            raise CompileError("; ".join(dict.fromkeys(promotion_errors)))
        raise CompileError(f"{name}() arguments do not match any declared extension signature")

    explicit_nodes = arguments.ordinary_nodes
    candidate_modes = [_extension_explicit_modes(spec, bound) for _idx, spec, bound in candidates]
    required_modes: dict[int, EvaluationMode] = {}
    for source_node in explicit_nodes:
        modes = {mapping.get(id(source_node)) for mapping in candidate_modes}
        if None in modes:
            raise InternalCompilerError("Internal error: syntactically bound extension candidate lost source argument")
        if len(modes) != 1:
            raise CompileError(
                f"{name}() overload candidates require conflicting EvaluationMode for one source argument"
            )
        required_modes[id(source_node)] = next(iter(modes))

    # Acquire each explicit source expression once before type-based selection.
    # Untyped triples follow each candidate's declared NF_SET.
    # Defaults are already detached contract data.
    acquired: dict[int, CompileTimeSelection | ResultRuntimeArg] = {}
    structured = {}
    structured_sources = {}
    if len(family) == 1:
        _, spec, bound = candidates[0]
        for parameter in spec.parameters:
            if is_structured_parameter_type_spec(parameter.type_spec):
                value = bound.arguments[parameter.name]
                if isinstance(value, ast.AST):
                    structured_sources[id(value)] = parameter
                else:
                    keys = tuple(key for key, _ in value) if parameter.type_spec.kind == "DICT_STR" else tuple(range(len(value)))
                    leaves = tuple(leaf for _, leaf in value) if parameter.type_spec.kind == "DICT_STR" else value
                    structured[parameter.name] = (keys, leaves)

    def acquire(source_node, mode):
        """Acquire one source leaf with the existing scalar evaluation policy."""
        try:
            selection = resolve_argument_evaluation(source_node, environment.const_eval_values, mode)
        except ConstEvalUnavailable as exc:
            raise CompileError(f"{name}() argument must be available at compile time") from exc
        if isinstance(selection, CompileTimeSelection):
            return selection
        if not isinstance(selection, RuntimeRequired):
            raise InternalCompilerError("Internal error: extension evaluation selector returned unsupported state")
        fact = analyze(source_node)
        actual_type = _require_runtime_type(fact, f"{name}() argument")
        if isinstance(actual_type, ClassType):
            raise CompileError(f"{name}() cannot accept class-typed runtime arguments")
        return ResultRuntimeArg(actual_type)

    def static_leaf(value, item_spec):
        """Select and detach one already acquired static value."""
        typ = select_declared_nf_type(item_spec, static_nf_type(value, declared=item_spec))
        return ResultStaticArg(typ, canonicalize_group_input_default(typ, value))

    for source_node in explicit_nodes:
        mode = required_modes[id(source_node)]
        parameter = structured_sources.get(id(source_node))
        if parameter is None:
            acquired[id(source_node)] = acquire(source_node, mode)
            continue
        item_spec = parameter.type_spec.item
        if parameter.type_spec.kind == "DICT_STR":
            from ..result_keys import validate_named_result_key
            if not isinstance(source_node, ast.Dict) or any(key is None for key in source_node.keys):
                raise CompileError("Structured dictionary requires a dictionary display without expansion")
            keys = []
            for key_node in source_node.keys:
                try:
                    key = _const_eval(key_node, environment.const_eval_values)
                    if type(key) is not str:
                        raise ValueError("Structured keys must be compile-time strings")
                    validate_named_result_key(key)
                except (ValueError, ConstEvalUnavailable) as exc:
                    raise CompileError(f"Invalid structured dictionary key: {exc}") from exc
                if key in keys:
                    raise CompileError(f"Duplicate structured dictionary key {key!r}")
                keys.append(key)
            leaves = source_node.values
        elif isinstance(source_node, ast.List):
            keys = tuple(range(len(source_node.elts)))
            leaves = source_node.elts
        else:
            if mode is EvaluationMode.RUNTIME_ONLY:
                raise CompileError("Runtime-only structured list requires a list display")
            try:
                values = _const_eval(source_node, environment.const_eval_values)
            except ConstEvalUnavailable as exc:
                raise CompileError("Structured list must be a display or compile-time list") from exc
            if type(values) is not list:
                raise CompileError("Structured list requires a list value")
            structured[parameter.name] = (tuple(range(len(values))), tuple(static_leaf(v, item_spec) for v in values))
            continue
        acquired_leaves = []
        for leaf in leaves:
            if isinstance(leaf, ast.Starred):
                raise CompileError("Structured list does not support expansion")
            selection = acquire(leaf, mode)
            if isinstance(selection, CompileTimeSelection):
                acquired_leaves.append(static_leaf(selection.value, item_spec))
            else:
                if not type_spec_accepts_nf(item_spec, selection.typ):
                    raise CompileError(f"{name}() structured leaf type {str(selection.typ)} is not accepted")
                acquired[id(leaf)] = selection
                acquired_leaves.append(leaf)
        structured[parameter.name] = (tuple(keys), tuple(acquired_leaves))

    deferred_ambiguity: AmbiguousStaticNFType | None = None

    def candidate_matches(item, *, exact: bool) -> bool:
        """Match a complete overload, deferring declared static union ambiguity."""
        nonlocal deferred_ambiguity
        _index, spec, bound = item
        parameters = {parameter.name: parameter for parameter in spec.parameters}
        candidate_ambiguity: AmbiguousStaticNFType | None = None
        for parameter_name, value in bound.arguments.items():
            parameter = parameters[parameter_name]
            if parameter_name in structured:
                # Structured declarations are admitted only in single-signature families;
                # their leaves were checked during acquisition.
                continue
            occurrences = tuple(value) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else (value,)
            for occurrence in occurrences:
                if isinstance(occurrence, PromotedArgument):
                    # Inherited type/default is candidate-specific, not independent evidence.
                    if occurrence.evidence is None:
                        continue
                    actual_type = occurrence.evidence
                elif isinstance(occurrence, ast.AST):
                    selection = acquired[id(occurrence)]
                    if isinstance(selection, CompileTimeSelection):
                        try:
                            actual_type = static_nf_type(selection.value, declared=parameter.type_spec)
                        except AmbiguousStaticNFType as exc:
                            # Other arguments can still make this candidate ineligible.
                            candidate_ambiguity = exc
                            continue
                        except InternalCompilerError:
                            raise
                        except CompileError:
                            return False
                    else:
                        actual_type = selection.typ
                else:
                    if occurrence is None and parameter.default is None:
                        # Omitted typed inputs carry no type evidence for overload selection.
                        continue
                    if parameter.default_type is None:
                        raise InternalCompilerError("Internal error: extension bound default lost canonical type")
                    actual_type = parameter.default_type
                if not type_spec_accepts_nf(parameter.type_spec, actual_type, exact=exact):
                    return False
        if candidate_ambiguity is not None:
            deferred_ambiguity = candidate_ambiguity
            return False
        return True

    exact_candidates = [item for item in candidates if candidate_matches(item, exact=True)]
    if len(exact_candidates) == 1:
        selected = exact_candidates[0]
    elif len(exact_candidates) > 1:
        raise CompileError(f"{name}() call is ambiguous between multiple exact extension overloads")
    else:
        compatible = [item for item in candidates if candidate_matches(item, exact=False)]
        if len(compatible) != 1:
            if not compatible:
                if deferred_ambiguity is not None:
                    raise CompileError(f"{name}() {deferred_ambiguity}") from deferred_ambiguity
                diagnostic = f"{name}() argument types do not match any declared extension overload"
                if promotion_errors:
                    diagnostic += ": " + "; ".join(dict.fromkeys(promotion_errors))
                raise CompileError(diagnostic)
            raise CompileError(f"{name}() call is ambiguous between multiple compatible extension overloads")
        selected = compatible[0]

    selected_index, selected_spec, selected_bound = selected
    runtime_nodes: list[ast.expr | BindingId] = []
    runtime_operands: list[AnalyzedCallOperand] = []
    static_operands: list[AnalyzedStaticCallOperand] = []
    resolver_arguments: dict[str, object] = {}
    structured_arguments = []
    for parameter_index, parameter in enumerate(selected_spec.parameters):
        if parameter.name in structured:
            keys, leaves = structured[parameter.name]
            structured_arguments.append((parameter_index, keys))
            resolved_leaves = []
            for ordinal, leaf in enumerate(leaves):
                if isinstance(leaf, ResultStaticArg):
                    static_operands.append(AnalyzedStaticCallOperand(parameter_index, leaf.value, ordinal, leaf.typ))
                    resolved_leaves.append(leaf)
                else:
                    selection = acquired[id(leaf)]
                    runtime_nodes.append(leaf)
                    runtime_operands.append(AnalyzedCallOperand(parameter.name, selection.typ, parameter_index, ordinal))
                    resolved_leaves.append(selection)
            resolver_arguments[parameter.name] = (dict(zip(keys, resolved_leaves))
                if parameter.type_spec.kind == "DICT_STR" else resolved_leaves)
            continue
        value = selected_bound.arguments.get(parameter.name, ()) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else selected_bound.arguments.get(parameter.name)
        occurrences = tuple(value) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else (value,)
        resolved_items = []
        for variadic_index, occurrence in enumerate(occurrences):
            transport_variadic = variadic_index if parameter.kind is inspect.Parameter.VAR_POSITIONAL else None
            if isinstance(occurrence, PromotedArgument):
                declaration = occurrence.declaration
                binding = effects.allocate_promotion(occurrence.marker, parameter.name, declaration)
                runtime_nodes.append(binding)
                runtime_operands.append(AnalyzedCallOperand(parameter.name, declaration.typ, parameter_index))
                resolved_items.append(ResultRuntimeArg(declaration.typ))
                continue
            if occurrence is None:
                if parameter.default is not None or parameter.kind is inspect.Parameter.VAR_POSITIONAL:
                    raise InternalCompilerError("Internal error: selected extension binding lost fixed parameter")
                # A fixed positional slot is retained for physical signature reconstruction.
                static_operands.append(AnalyzedStaticCallOperand(parameter_index, None, None))
                resolved_items.append(None)
                continue
            if isinstance(occurrence, ast.AST):
                selection = acquired[id(occurrence)]
                if isinstance(selection, ResultRuntimeArg):
                    resolved_items.append(selection)
                    runtime_nodes.append(occurrence)
                    runtime_operands.append(
                        AnalyzedCallOperand(parameter.name, selection.typ, parameter_index, transport_variadic)
                    )
                else:
                    leaf = static_leaf(selection.value, parameter.type_spec)
                    resolved_items.append(leaf)
                    static_operands.append(
                        AnalyzedStaticCallOperand(parameter_index, leaf.value, transport_variadic)
                    )
            else:
                if parameter.default_type is None:
                    raise InternalCompilerError("Internal error: selected extension default has no canonical type")
                static_operands.append(
                    AnalyzedStaticCallOperand(parameter_index, occurrence, transport_variadic)
                )
                resolved_items.append(ResultStaticArg(parameter.default_type, occurrence))
        resolver_arguments[parameter.name] = (
            tuple(resolved_items) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else resolved_items[0]
        )

    overload_index = selected_index if len(family) > 1 else None
    resolved_schema = None
    if selected_spec.result.kind == "DYNAMIC_RESULTS":
        resolved_schema = registry.invoke_result_resolver(
            selected_spec.id, MappingProxyType(resolver_arguments), overload_index=overload_index,
        )
    result_spec = _extension_result_spec(selected_spec, resolved_schema)
    analyzed_call = AnalyzedCall(
        target=resolved,
        runtime_operands=tuple(runtime_operands),
        options=(),
        result=result_spec,
        static_operands=tuple(static_operands),
        structured_arguments=tuple(structured_arguments),
        extension_overload_index=overload_index,
        extension_materialization=extension_materialization,
    )
    if arguments.bulk is not None:
        effects.bulk_calls.add(node)
    return ExpressionFact(
        call_result_shape(result_spec),
        analyzed_call=analyzed_call,
        call_operand_nodes=tuple(runtime_nodes),
    )



def _semantic_result_shape(type_spec: TypeSpec, stored: object) -> SemanticResultShape:
    """Describe the concrete expression-local shape of one packed semantic result."""
    if type_spec.kind == "RECORD":
        if not isinstance(stored, ExtensionValue):
            raise InternalCompilerError("Internal error: semantic RECORD result did not pack to ExtensionValue")
        return ExtensionResultShape(stored.type_id)
    if type_spec.kind == "LIST":
        if not isinstance(stored, tuple):
            raise InternalCompilerError("Internal error: semantic LIST result did not pack to immutable tuple storage")
        return ArrayResultShape(tuple(_semantic_result_shape(type_spec.item, item) for item in stored))
    raise InternalCompilerError("Internal error: non-semantic result requested semantic result shape")


def _common_semantic_list_item_type_spec(
    type_specs: tuple[TypeSpec, ...],
    registry,
) -> TypeSpec:
    """Infer the common nominal RECORD TypeSpec for one non-empty semantic list literal."""
    if not type_specs:
        raise ValueError("semantic list type inference requires at least one TypeSpec")
    if any(type_spec.kind != "RECORD" for type_spec in type_specs):
        raise CompileError("Package semantic list literal elements must be package-defined semantic records")
    record_type = registry.most_specific_common_nominal_base(
        type_spec.record_type for type_spec in type_specs
    )
    return TypeSpec("RECORD", record_type=record_type)


def _infer_semantic_list_literal_payload(
    payloads: tuple[ExtensionSemanticPayload, ...],
    registry,
) -> ExtensionSemanticPayload:
    """Combine semantic list-literal elements through existing payload import and compaction rules."""
    item_type = _common_semantic_list_item_type_spec(
        tuple(payload.type_spec for payload in payloads),
        registry,
    )
    invocation = SemanticInvocation(registry)
    items = tuple(invocation.import_payload_value(payload) for payload in payloads)
    return compact_extension_semantic_payload(
        TypeSpec("LIST", item=item_type),
        items,
        invocation.dependencies,
    )


def _contextual_semantic_list_payload(
    expression: ast.expr,
    expected: TypeSpec,
    *,
    analyze,
    facts,
    invocation: SemanticInvocation,
    registry,
    call_name: str,
) -> ExtensionSemanticPayload:
    """Acquire one semantic LIST, preserving its declared TypeSpec even for empty literals."""
    if expected.kind != "LIST":
        raise InternalCompilerError("Internal error: semantic list acquisition received non-LIST TypeSpec")

    if not isinstance(expression, ast.List):
        fact = analyze(expression)
        payload = fact.semantic_payload
        if payload is None:
            raise CompileError(f"{call_name}() expects a frontend semantic list value")
        if not semantic_type_compatible(payload.type_spec, expected, registry):
            raise CompileError(f"{call_name}() semantic list argument has incompatible declared record type")
        return payload

    existing = facts.get(expression)
    if existing is not None and existing.semantic_payload is not None:
        payload = existing.semantic_payload
        if not semantic_type_compatible(payload.type_spec, expected, registry):
            raise CompileError(f"{call_name}() semantic list argument has incompatible declared record type")
        return payload

    packed_items: list[object] = []
    for child in expression.elts:
        if expected.item.kind == "LIST":
            child_payload = _contextual_semantic_list_payload(
                child,
                expected.item,
                analyze=analyze,
                facts=facts,
                invocation=invocation,
                registry=registry,
                call_name=call_name,
            )
        elif expected.item.kind == "RECORD":
            child_fact = analyze(child)
            child_payload = child_fact.semantic_payload
            if child_payload is None or child_payload.type_spec.kind != "RECORD":
                raise CompileError(f"{call_name}() semantic list elements must be package-defined semantic records")
            if not semantic_type_compatible(child_payload.type_spec, expected.item, registry):
                raise CompileError(f"{call_name}() semantic list element has incompatible record type")
        else:
            raise InternalCompilerError("Internal error: public semantic LIST must recursively contain RECORD leaves")
        packed_items.append(invocation.import_payload_value(child_payload))

    payload = compact_extension_semantic_payload(expected, tuple(packed_items), invocation.dependencies)
    facts[expression] = ExpressionFact(
        _semantic_result_shape(payload.type_spec, payload.value),
        semantic_payload=payload,
    )
    return payload


def _analyze_extension_semantic_call(
    node: ast.Call,
    cleaned_call: ast.Call,
    resolved: ResolvedCallable,
    modifiers,
    environment: SemanticEnvironment,
    analyze,
    facts,
    call_result_shape,
    spec: ExtensionCallableSpec,
    semantic_return: TypeSpec,
    execution_form: ExtensionExecutionForm,
    extension_materialization,
):
    """Analyze one non-overloaded semantic-capable extension call without body persistence."""
    name = resolved.source_name
    if execution_form is ExtensionExecutionForm.SEMANTIC_ONLY:
        reject_unsupported_modifiers(name, modifiers)
    effects = environment.root_input_effects
    arguments = prepare_extension_arguments(
        cleaned_call.args, cleaned_call.keywords, name, effects, environment.const_eval_values,
    )

    normalized_args: list[ast.expr | PromotionRequest | ExtensionSemanticPayload] = []
    for argument in arguments.args:
        if not isinstance(argument, ast.Starred):
            normalized_args.append(argument)
            continue
        starred_fact = analyze(argument.value)
        payload = starred_fact.semantic_payload
        if payload is None or payload.type_spec.kind != "LIST":
            raise CompileError(f"{name}() caller-side * requires a package semantic LIST value")
        if not isinstance(payload.value, tuple):
            raise InternalCompilerError("Internal error: semantic LIST payload storage is malformed")
        for item in payload.value:
            child = compact_extension_semantic_payload(
                payload.type_spec.item,
                item,
                payload.dependencies,
            )
            normalized_args.append(child)

    arguments = replace(arguments, args=tuple(normalized_args))
    try:
        bound = bind_extension_candidate(spec, arguments, name)
    except TypeError as exc:
        raise CompileError(f"{name}() arguments do not match its declared extension signature") from exc

    registry = environment.extension_registry
    if registry is None:
        raise InternalCompilerError("Internal error: semantic extension call has no immutable extension registry")
    invocation = SemanticInvocation(registry)

    for parameter in spec.parameters:
        bound_value = (
            bound.arguments.get(parameter.name, ())
            if parameter.kind is inspect.Parameter.VAR_POSITIONAL
            else bound.arguments.get(parameter.name)
        )
        occurrences = tuple(bound_value) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else (bound_value,)
        acquired_items: list[object] = []
        type_spec = parameter.type_spec
        for occurrence in occurrences:
            if isinstance(occurrence, PromotedArgument):
                declaration = occurrence.declaration
                binding = effects.allocate_promotion(occurrence.marker, parameter.name, declaration)
                source = ExtensionDependencySource(binding, declaration.typ)
                acquired_items.append(invocation.runtime_ref_for_source(source))
                continue
            if occurrence is None:
                if type_spec.kind != "NF_SET" or parameter.default is not None:
                    raise InternalCompilerError("Internal error: semantic extension binding lost fixed parameter")
                # An omitted typed parameter has no semantic dependency or type.
                acquired_items.append(None)
                continue
            if isinstance(occurrence, ExtensionSemanticPayload):
                payload = occurrence
                if type_spec.kind not in {"RECORD", "LIST"}:
                    raise CompileError(f"{name}() caller-side * semantic item is incompatible with parameter contract")
                if not semantic_type_compatible(payload.type_spec, type_spec, registry):
                    raise CompileError(f"{name}() caller-side * semantic item has incompatible declared type")
                acquired_items.append(invocation.reconstruct_payload(payload))
                continue
            if not isinstance(occurrence, ast.AST):
                if parameter.type_spec.kind != "NF_SET" or parameter.default_type is None:
                    raise InternalCompilerError("Internal error: semantic extension default lost canonical NF contract")
                acquired_items.append(occurrence)
                continue

            if type_spec.kind == "NF_SET":
                try:
                    selection = resolve_argument_evaluation(
                        occurrence,
                        environment.const_eval_values,
                        parameter.evaluation_mode,
                    )
                except ConstEvalUnavailable as exc:
                    raise CompileError(f"{name}() argument must be available at compile time") from exc
                if isinstance(selection, CompileTimeSelection):
                    actual_type = static_nf_type(selection.value, declared=type_spec)
                    if not type_spec_accepts_nf(type_spec, actual_type):
                        raise CompileError(f"{name}() argument type {actual_type} is not accepted by its extension contract")
                    expected_type = select_declared_nf_type(type_spec, actual_type)
                    acquired_items.append(canonicalize_group_input_default(expected_type, selection.value))
                elif isinstance(selection, RuntimeRequired):
                    fact = analyze(occurrence)
                    actual_type = _require_runtime_type(fact, f"{name}() argument")
                    if not type_spec_accepts_nf(type_spec, actual_type):
                        raise CompileError(f"{name}() argument type {actual_type} is not accepted by its extension contract")
                    source = ExtensionDependencySource(occurrence, actual_type)
                    acquired_items.append(invocation.runtime_ref_for_source(source))
                else:
                    raise InternalCompilerError("Internal error: unsupported extension evaluation selection")
            elif type_spec.kind == "RECORD":
                fact = analyze(occurrence)
                payload = fact.semantic_payload
                if payload is None or not isinstance(fact.result_shape, ExtensionResultShape):
                    raise CompileError(f"{name}() expects a package-defined semantic record")
                if not registry.is_nominal_subtype(fact.result_shape.type_id, type_spec.record_type):
                    raise CompileError(f"{name}() semantic record argument has incompatible nominal type")
                acquired_items.append(invocation.reconstruct_payload(payload))
            elif type_spec.kind == "LIST":
                payload = _contextual_semantic_list_payload(
                    occurrence,
                    type_spec,
                    analyze=analyze,
                    facts=facts,
                    invocation=invocation,
                    registry=registry,
                    call_name=name,
                )
                acquired_items.append(invocation.reconstruct_payload(payload))
            else:
                raise InternalCompilerError("Internal error: unsupported public semantic extension parameter TypeSpec")

        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            bound.arguments[parameter.name] = tuple(acquired_items)
        else:
            bound.arguments[parameter.name] = acquired_items[0]

    resolved_schema = None
    if spec.result.kind == "DYNAMIC_RESULTS":
        resolver_arguments = {}
        for parameter in spec.parameters:
            value = bound.arguments[parameter.name]
            occurrences = tuple(value) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else (value,)
            argument_items = []
            for item in occurrences:
                if item is None and parameter.type_spec.kind == "NF_SET" and parameter.default is None:
                    argument_items.append(None)
                elif parameter.type_spec.kind != "NF_SET":
                    argument_items.append(invocation.clone_semantic_argument(parameter.type_spec, item))
                elif isinstance(item, RuntimeRef):
                    argument_items.append(ResultRuntimeArg(item.typ))
                else:
                    actual = static_nf_type(item, declared=parameter.type_spec)
                    argument_items.append(ResultStaticArg(select_declared_nf_type(parameter.type_spec, actual), item))
            resolver_arguments[parameter.name] = (
                tuple(argument_items) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else argument_items[0]
            )
        resolved_schema = registry.invoke_result_resolver(spec.id, MappingProxyType(resolver_arguments))

    semantic_value = registry.invoke_semantic(spec.id, *bound.args, **bound.kwargs)
    packed = invocation.pack_result(semantic_return, semantic_value)
    semantic_payload = compact_extension_semantic_payload(semantic_return, packed, invocation.dependencies)
    packed = semantic_payload.value
    dependencies = semantic_payload.dependencies

    if execution_form is ExtensionExecutionForm.SEMANTIC_ONLY:
        fact = ExpressionFact(
            _semantic_result_shape(spec.result, packed),
            semantic_payload=semantic_payload,
        )
        # Semantic-only calls may vanish during dependency compaction. Authority
        # belongs to the accepted expression, not to its retained runtime leaves.
        if arguments.bulk is not None:
            effects.semantic_bulk_authored = True
        return fact

    if execution_form is not ExtensionExecutionForm.SEMANTIC_THEN_BACKEND:
        raise InternalCompilerError("Internal error: semantic extension call has unexpected execution form")
    result_spec = _extension_result_spec(spec, resolved_schema)
    runtime_operands = tuple(AnalyzedCallOperand(None, source.typ) for source in dependencies)
    analyzed_call = AnalyzedCall(
        target=resolved,
        runtime_operands=runtime_operands,
        options=(),
        result=result_spec,
        extension_state_type=semantic_return,
        extension_state=packed,
        extension_materialization=extension_materialization,
    )
    if arguments.bulk is not None:
        effects.bulk_calls.add(node)
    return ExpressionFact(
        call_result_shape(result_spec),
        analyzed_call=analyzed_call,
        call_operand_nodes=tuple(source.source for source in dependencies),
    )


def _analyze_extension_call(
    node: ast.Call,
    cleaned_call: ast.Call,
    resolved: ResolvedCallable,
    modifiers,
    environment: SemanticEnvironment,
    analyze,
    facts,
    call_result_shape,
):
    """Dispatch backend-only or semantic-capable extension calls by normalized contract."""
    registry = environment.extension_registry
    if registry is None:
        raise InternalCompilerError("Internal error: extension call has no immutable extension registry")
    family = registry.callable_specs(resolved.target)
    semantic_return = registry.semantic_return_type(resolved.target)
    if modifiers.unique_was_explicit:
        from .call_modifiers import unsupported_unique
        raise unsupported_unique(resolved.source_name)
    if len(family) > 1:
        if semantic_return is not None:
            raise CompileError(f"Overloaded extension callable {resolved.source_name}() cannot define semantic.py implementation")
        return _analyze_extension_backend_call(
            node,
            cleaned_call,
            resolved,
            environment,
            analyze,
            call_result_shape,
            _extension_materialization(modifiers, environment, resolved),
        )

    spec = family[0]
    execution_form = classify_extension_execution(
        spec,
        semantic_return,
        has_implementation=registry.has_implementation(spec.id),
    )
    if execution_form is ExtensionExecutionForm.SEMANTIC_ONLY:
        reject_unsupported_modifiers(resolved.source_name, modifiers)
    physical = (None if execution_form is ExtensionExecutionForm.SEMANTIC_ONLY
                else _extension_materialization(modifiers, environment, resolved))
    if execution_form is ExtensionExecutionForm.BACKEND_ONLY:
        return _analyze_extension_backend_call(
            node,
            cleaned_call,
            resolved,
            environment,
            analyze,
            call_result_shape,
            physical,
        )
    if semantic_return is None:
        raise InternalCompilerError("Internal error: semantic execution form has no semantic return contract")
    return _analyze_extension_semantic_call(
        node,
        cleaned_call,
        resolved,
        modifiers,
        environment,
        analyze,
        facts,
        call_result_shape,
        spec,
        semantic_return,
        execution_form,
        physical,
    )

def _unregistered_keyword_error(name):
    """Create the established diagnostic for keywords on an unresolved call."""
    return CompileError(
        f"Keyword arguments are only supported for builtins, library functions, local functions or local backend helpers; {name} is not registered as one"
    )




def build_semantic_environment(
    *,
    runtime_bindings,
    compile_time,
    reserved_name_labels,
    callable_environment,
    structural_bindings=None,
    structural_arrays=None,
    builder_bindings=None,
    extension_bindings=None,
    object_semantics=None,
    available_group_context_slots=frozenset(),
    source_callable_session=None,
    source_definition_owner=None,
    source_owner_scope=None,
    source_call_site_allocator=None,
    extension_call_site_allocator=None,
    physical_owner_scope=None,
    helper_namespace="Group",
    extension_registry=None,
    runtime_role=None,
    lexical_owned_names=frozenset(),
    lexical_callable_aliases=frozenset(),
    root_input_effects=None,
):
    """Build one immutable expression environment from detached compiler-owned snapshots."""
    structural_bindings = {} if structural_bindings is None else dict(structural_bindings)
    structural_arrays = StructuralArraySnapshot({}, {}) if structural_arrays is None else structural_arrays
    if not isinstance(structural_arrays, StructuralArraySnapshot):
        raise TypeError("structural_arrays must be a StructuralArraySnapshot")
    runtime_bindings = dict(runtime_bindings)
    builder_bindings = {} if builder_bindings is None else dict(builder_bindings)
    if not all(isinstance(value, BindingId) for value in builder_bindings.values()):
        raise TypeError("builder_bindings values must be BindingId records")
    extension_bindings = {} if extension_bindings is None else dict(extension_bindings)
    if not all(isinstance(value, ExtensionSemanticPayload) for value in extension_bindings.values()):
        raise TypeError("extension_bindings values must be ExtensionSemanticPayload records")
    if any(
        any(not dependency.is_persistent for dependency in payload.dependencies)
        for payload in extension_bindings.values()
    ):
        raise ValueError("extension_bindings payload dependencies must be BindingId-backed")
    ownership_sets = (
        set(runtime_bindings), set(structural_bindings), set(structural_arrays.bindings),
        set(builder_bindings), set(extension_bindings),
    )
    if any(ownership_sets[i] & ownership_sets[j] for i in range(len(ownership_sets)) for j in range(i + 1, len(ownership_sets))):
        raise InternalCompilerError("Internal error: source name is active in multiple semantic binding domains")
    if object_semantics is not None and not isinstance(object_semantics, ObjectSemanticSnapshot):
        raise TypeError("object_semantics must be an ObjectSemanticSnapshot or None")
    if object_semantics is not None:
        object_ids = object_semantics.object_ids_by_binding
        object_states = object_semantics.states
        active_types = {symbol.binding_id: symbol.typ for symbol in runtime_bindings.values()}
        for structural in structural_bindings.values():
            for leaf in structural.leaves:
                active_types[leaf.binding_id] = leaf.typ
        for binding_id, typ in active_types.items():
            if typ is NFType.OBJECT:
                object_id = object_ids.get(binding_id)
                if not isinstance(object_id, ObjectSemanticId):
                    raise InternalCompilerError("Internal error: active Object binding has no ObjectSemanticId")
                if object_id not in object_states:
                    raise InternalCompilerError("Internal error: active Object binding references missing ObjectInfoState")
            elif binding_id in object_ids:
                raise InternalCompilerError("Internal error: non-Object binding has ObjectSemanticId")
    semantic_constants, const_eval_values = build_semantic_constant_snapshot(compile_time)
    from .runtime_capabilities import RuntimeRole
    role = RuntimeRole.ROOT if runtime_role is None else RuntimeRole(runtime_role)
    return SemanticEnvironment(
        runtime_role=role,
        lexical_owned_names=frozenset(lexical_owned_names),
        lexical_callable_aliases=frozenset(lexical_callable_aliases),
        root_input_effects=root_input_effects,
        runtime_bindings=MappingProxyType(runtime_bindings),
        constants=semantic_constants,
        const_eval_values=const_eval_values,
        reserved_name_labels=MappingProxyType(dict(reserved_name_labels)),
        callable_environment=callable_environment,
        structural_bindings=MappingProxyType(structural_bindings),
        structural_arrays=structural_arrays,
        builder_bindings=MappingProxyType(builder_bindings),
        extension_bindings=MappingProxyType(extension_bindings),
        object_semantics=object_semantics,
        available_group_context_slots=frozenset(available_group_context_slots),
        source_callable_session=source_callable_session,
        source_definition_owner=source_definition_owner,
        source_owner_scope=source_owner_scope,
        source_call_site_allocator=source_call_site_allocator,
        extension_call_site_allocator=extension_call_site_allocator,
        physical_owner_scope=physical_owner_scope,
        helper_namespace=str(helper_namespace or "Group"),
        extension_registry=extension_registry,
    )


def _resolve_source_materialization(
    function_id, modifiers, declared_inline_default: bool, source_call_site_allocator,
) -> IRFunctionMaterialization:
    """Choose an occurrence mode exactly once before source-body preparation."""
    effective_inline = declared_inline_default if modifiers.inline is None else modifiers.inline
    if type(effective_inline) is not bool:
        raise InternalCompilerError("Internal error: source inline default is not Bool")
    if effective_inline and modifiers.unique:
        raise CompileError("__inline__=True and __unique__=True cannot be combined")
    mode = (IRFunctionMaterializationMode.INLINE if effective_inline else
            IRFunctionMaterializationMode.UNIQUE if modifiers.unique else
            IRFunctionMaterializationMode.SHARED)
    call_site = source_call_site_allocator(function_id) if mode is not IRFunctionMaterializationMode.SHARED else None
    return IRFunctionMaterialization(function_id, mode, call_site)


def _source_materialization_owner_scope(materialization) -> str:
    """Keep inline semantic identity out of physical instance-key derivation."""
    if materialization.mode is IRFunctionMaterializationMode.INLINE:
        from ..compiler_identities import inline_expansion_owner_scope
        return inline_expansion_owner_scope(materialization.call_site)
    return function_materialization_owner_scope(materialization)


class ExpressionAnalyzer:
    """Own the working facts and Object state of one expression analysis."""

    def __init__(self, environment: SemanticEnvironment) -> None:
        """Initialize a fresh working copy of the expression's semantic environment."""
        self.facts: dict[ast.AST, ExpressionFact] = {}
        if not isinstance(environment, SemanticEnvironment):
            raise TypeError("environment must be a SemanticEnvironment")
        self.environment = environment
        self.available_group_context_slots: set[GroupContextSlot] = set(environment.available_group_context_slots)
        self.used_extension_owners: set[tuple[str, ...]] = set()
        if not all(isinstance(slot, GroupContextSlot) for slot in self.available_group_context_slots):
            raise TypeError("available_group_context_slots must contain GroupContextSlot values")
        self.objects = None if environment.object_semantics is None else ObjectSemanticRegistry(environment.object_semantics)

    def run(self, expr: ast.expr) -> ExpressionAnalysis:
        """Analyze the root and return detached facts and semantic snapshots."""
        self.analyze(expr)
        snapshot = None if self.objects is None else self.objects.snapshot()
        return ExpressionAnalysis(
            root=expr,
            facts=MappingProxyType(dict(self.facts)),
            object_semantics=snapshot,
            available_group_context_slots=frozenset(self.available_group_context_slots),
            source_callable_session=self.environment.source_callable_session,
            source_definition_owner=self.environment.source_definition_owner,
            source_owner_scope=self.environment.source_owner_scope,
            source_call_site_allocator=self.environment.source_call_site_allocator,
            helper_namespace=self.environment.helper_namespace,
            structural_arrays=self.environment.structural_arrays,
            used_extension_owners=frozenset(self.used_extension_owners),
            extension_registry=self.environment.extension_registry,
        )

    def require_body_object_semantics(self) -> ObjectSemanticRegistry:
        """Reject Object analysis that lacks the persistent body-owned semantic registry."""
        if self.objects is None:
            raise InternalCompilerError(
                "Internal error: Object expression analysis requires body-owned Object semantic state"
            )
        return self.objects

    def allocate_object_id(self) -> ObjectSemanticId:
        """Allocate an expression-local identity from the body-provided watermark."""
        if self.objects is None:
            raise InternalCompilerError("Internal error: Object identity allocation requires body-owned semantic state")
        return self.objects.allocate()

    def record(self, node: ast.AST, fact: ExpressionFact) -> ExpressionFact:
        """Store a fact under the original AST node and return it."""
        self.facts[node] = fact
        return fact

    def runtime_fact(self, typ: RuntimeType, *, object_id: ObjectSemanticId | None = None, **kwargs) -> ExpressionFact:
        """Construct a runtime fact, requiring provenance for Object results."""
        if typ is NFType.OBJECT and object_id is None:
            raise InternalCompilerError("Internal error: Object runtime fact requires ObjectSemanticId")
        return ExpressionFact(RuntimeResultShape(typ, object_id), **kwargs)

    def call_result_shape(self, result) -> SemanticResultShape:
        """Build the normalized result shape and allocate any Object leaves."""
        types = _call_result_types(result)
        if any(typ is NFType.OBJECT for typ in types):
            self.require_body_object_semantics()
        shapes = tuple(
            RuntimeResultShape(typ, self.allocate_object_id() if typ is NFType.OBJECT else None)
            for typ in types
        )
        if isinstance(result, RuntimeCallResult):
            return shapes[0]
        if isinstance(result, TupleCallResult):
            return TupleResultShape(shapes)
        if isinstance(result, NamedOutputsCallResult):
            return NamedOutputsResultShape(tuple((name, shape) for (name, _), shape in zip(result.items, shapes)))
        if isinstance(result, ProjectedCallResult):
            return shapes[result.exposed_index]
        if isinstance(result, ContextReadCallResult):
            return shapes[0]
        raise InternalCompilerError("Internal error: unsupported analyzed call result contract")

    def analyze_source_argument(self, child, declaration, name, *, context):
        """Resolve a typed marker directly to BindingId, or analyze an ordinary operand."""
        from .root_inputs import is_input_call, is_geometry_request
        if is_input_call(child) and not is_geometry_request(child):
            effects = self.environment.root_input_effects
            if effects is None:
                raise CompileError("input() promotion requires an authorized root body")
            binding_id = effects.promote(child, declaration, self.environment.const_eval_values)
            return binding_id, declaration.typ, NOT_FOLDABLE
        # The implicit method receiver has already been analyzed for dispatch.
        child_fact = self.facts.get(child) or self.analyze(child)
        if child_fact.semantic_payload is not None:
            if context == "module definition argument":
                raise CompileError(f"{name}() arguments must have supported runtime types")
            raise CompileError(f"{name}() arguments cannot be package semantic values")
        if isinstance(child_fact.result_shape, ArrayResultShape):
            raise CompileError(f"{name}() arguments must have supported runtime types")
        actual = _require_runtime_type(child_fact, context)
        return child, actual, try_runtime_fold(child, self.environment.const_eval_values)

    def bind_typed_source_arguments(self, signature, call, name, occurrence, *, context):
        """Bind and type-check typed source arguments in logical declaration order."""
        from .root_inputs import bind_root_source_arguments
        declarations = {item.target_name: item for item in signature.declarations}
        templates = tuple(
            SourceCallableParameter(
                input_index=index, source_name=item.target_name, display_name=item.target_name,
                keyword_key=item.target_name, typ=item.typ,
                public=True, has_default=item.has_default,
            )
            for index, item in enumerate(signature.declarations)
        )
        bound_pairs = bind_root_source_arguments(
            templates, call, name, self.environment.root_input_effects, occurrence=occurrence,
        )
        bound_nodes = {}
        for parameter, child in bound_pairs:
            declaration = declarations[parameter.source_name]
            # Bind first so explicit None still occupies its source argument slot,
            # including duplicate checks and exclusion from bulk input promotion.
            if isinstance(child, ast.Constant) and child.value is None:
                if not declaration.has_default or declaration.default is not None:
                    raise CompileError(
                        f"{name}() parameter {parameter.source_name!r} accepts None only with a declared = None default"
                    )
                continue
            operand, actual, folded = self.analyze_source_argument(child, declaration, name, context=context)
            if not source_argument_type_matches(declaration.typ, actual):
                raise CompileError(f"{name}() parameter {parameter.source_name!r} expects {declaration.typ}, got {actual}")
            bound_nodes[parameter.source_name] = (operand, actual, folded)
        return bound_nodes

    def typed_source_call_fact(self, name, resolved, bound_nodes, prepared, function_id, materialization, receiver_path=None):
        """Map logical arguments to the prepared physical contract and build the call fact."""
        physical_parameters = {parameter.source_name: parameter for parameter in prepared.contract.parameters}
        runtime_nodes = []
        runtime_operands = []
        static_operands = []
        # The binder already emits logical declaration order, not panel order.
        for parameter_name, (child, actual, folded) in bound_nodes.items():
            parameter = physical_parameters.get(parameter_name)
            if parameter is None:
                raise InternalCompilerError(f"Internal error: typed source semantic contract lost parameter {parameter_name!r}")
            if not source_argument_type_matches(parameter.typ, actual):
                raise CompileError(f"{name}() parameter {parameter_name!r} expects {parameter.typ}, got {actual}")
            if folded is NOT_FOLDABLE:
                runtime_nodes.append(child)
                runtime_operands.append(AnalyzedCallOperand(parameter_name, actual, parameter.input_index))
            else:
                static_operands.append(AnalyzedStaticCallOperand(parameter.input_index, folded))
        result_spec = _source_result_spec(prepared.contract)
        return ExpressionFact(
            self.call_result_shape(result_spec),
            analyzed_call=AnalyzedCall(
                target=resolved, runtime_operands=tuple(runtime_operands), options=(),
                result=result_spec, source_function_id=function_id,
                materialization=materialization, static_operands=tuple(static_operands), receiver_path=receiver_path,
            ),
            call_operand_nodes=tuple(runtime_nodes),
        )

    def _call_module_definition(self, node, name, resolved, cleaned_call, modifiers, *, receiver_path=None):
        """Bind and prepare an ordinary source definition or an implicit-receiver method."""
        from .function_signatures import compile_function_signature
        session = self.environment.source_callable_session
        if session is None or not callable(self.environment.source_call_site_allocator):
            raise InternalCompilerError("Internal error: module call requires source session and occurrence allocator")
        binding = resolved.target
        snapshot = binding.snapshot
        fn = snapshot.definition(binding.definition)
        if fn.args.posonlyargs or fn.args.vararg or fn.args.kwarg or fn.args.kwonlyargs or fn.args.kw_defaults:
            raise CompileError(f"{name}() accepts only ordinary named parameters")
        # Use the defining module's lexical imports and final CT values.
        module_env, values = session.callable_environment_for_module(snapshot)
        owner = binding.definition.stable_key()
        signature = compile_function_signature(
            fn, owner_scope=owner, declaration_owner=owner, compile_time_values=values,
            type_resolver=session.type_resolver(module_env),
            self_type=session.method_self_type(snapshot, binding.definition.name),
        )
        bound = self.bind_typed_source_arguments(
            signature, cleaned_call, name, node, context="module definition argument",
        )
        types = {item.target_name: item.typ for item in signature.declarations}
        function_id = module_definition_function_id(
            binding.definition, serialize_local_signature(tuple(types), types),
        )
        materialization = _resolve_source_materialization(
            function_id, modifiers, signature.inline_default, self.environment.source_call_site_allocator,
        )
        scope = _source_materialization_owner_scope(materialization)
        identity = GroupCompilationIdentity(
            None, scope, owner, function_id.stable_key(),
            physical_owner_scope=(
                self.environment.physical_owner_scope
                if materialization.mode is IRFunctionMaterializationMode.INLINE else scope
            ),
        )
        prepared = session.prepare_definition(
            function_id=function_id, identity=identity, fn=fn,
            callable_environment=module_env, compile_time_values=values,
            helper_namespace=binding.definition.name, source_record=binding.record, source_module=snapshot,
        )
        return self.typed_source_call_fact(
            name, resolved, bound, prepared, function_id, materialization, receiver_path=receiver_path,
        )

    def analyze_method_call(self, node, receiver_type):
        """Resolve a private method and insert the already analyzed receiver."""
        from .class_declarations import annotation_path
        from .source_bindings import SourceDefinitionBinding
        session = self.environment.source_callable_session
        if session is None or not callable(self.environment.source_call_site_allocator):
            raise InternalCompilerError("Internal error: method call requires source session and occurrence allocator")
        snapshot = session.module_snapshots[receiver_type.module]
        declaration = snapshot.classes[receiver_type.name]
        method = node.func.attr
        if method not in declaration.methods:
            raise CompileError(f"Unknown method {receiver_type.name}.{method}")
        name = f"{receiver_type.name}.{method}"
        definition = snapshot.definition_ref(name)
        cleaned, modifiers = extract_function_call_modifiers(node, name, self.environment.const_eval_values)
        if any(keyword.arg == "self" for keyword in cleaned.keywords):
            raise CompileError(f"{name}() cannot accept an explicit self argument")
        cleaned.args.insert(0, node.func.value)
        resolved = ResolvedCallable(CallableKind.MODULE_DEFINITION, name,
            SourceDefinitionBinding(snapshot.module_id.kind.lower(), name, None, definition, snapshot))
        return self._call_module_definition(
            node, name, resolved, cleaned, modifiers, receiver_path=annotation_path(node.func.value),
        )

    def analyze(self, node: object) -> ExpressionFact:
        """Dispatch supported expressions in their original isinstance order."""
        if isinstance(node, ClassStoreExpression):
            return self._analyze_class_store(node)
        if isinstance(node, ast.Constant):
            return self._analyze_constant(node)
        if isinstance(node, ast.Name):
            return self._analyze_name(node)
        if isinstance(node, ast.List):
            return self._analyze_list(node)
        if isinstance(node, ast.Tuple):
            return self._analyze_tuple(node)
        if isinstance(node, ast.Attribute):
            return self._analyze_attribute(node)
        if isinstance(node, ast.Subscript):
            return self._analyze_subscript(node)
        if isinstance(node, ast.BinOp):
            return self._analyze_binary(node)
        if isinstance(node, ast.UnaryOp):
            return self._analyze_unary(node)
        if isinstance(node, ast.BoolOp):
            return self._analyze_boolean(node)
        if isinstance(node, ast.Compare):
            return self._analyze_compare(node)
        if isinstance(node, ast.IfExp):
            return self._analyze_if_expression(node)
        if isinstance(node, ast.Call):
            return self._analyze_call(node)

        raise CompileError(f"Unsupported expression element: {type(node).__name__}")

    def _analyze_class_store(self, node: ClassStoreExpression) -> ExpressionFact:
        """Resolve a functional class field store."""
        root = self.analyze(node.root)
        root_type = _require_runtime_type(root, "class field assignment")
        if not isinstance(root_type, ClassType):
            raise CompileError("Class field assignment requires an existing class instance")
        typ = root_type
        for name in node.path:
            if not isinstance(typ, ClassType):
                raise CompileError(f"Class field path cannot traverse {typ}")
            layout = self.environment.source_callable_session.resolve_class_layout(typ)
            field = next((item for item in layout.fields if item.name == name), None)
            if field is None:
                raise CompileError(f"Unknown field {typ.name}.{name}")
            typ = field.typ
        replacement = _require_runtime_type(self.analyze(node.value), "class field assignment value")
        if not source_argument_type_matches(typ, replacement):
            raise CompileError(f"Class field {'.'.join(node.path)} expects {typ}, got {replacement}")
        return self.record(node, self.runtime_fact(root_type, operation="class_store", literal_value=typ))

    def _analyze_constant(self, node: ast.Constant) -> ExpressionFact:
        """Analyze a supported scalar constant."""
        if type(node.value) is bool:
            return self.record(node, self.runtime_fact(TYPE_BOOL, literal_value=node.value))
        if type(node.value) is int:
            value = normalize_int_constant(node.value)
            return self.record(node, self.runtime_fact(TYPE_INT, literal_value=value))
        if type(node.value) is float:
            value = normalize_float_constant(node.value)
            return self.record(node, self.runtime_fact(TYPE_FLOAT, literal_value=value))
        if isinstance(node.value, str):
            return self.record(node, self.runtime_fact(TYPE_STRING, literal_value=node.value))
        raise CompileError("Only numeric, boolean and string constants are supported")

    def _analyze_name(self, node: ast.Name) -> ExpressionFact:
        """Resolve a source name in its existing namespace and ownership order."""
        if node.id in TYPE_TOKEN_NAMES:
            raise CompileError(f"Type token {node.id} may only be used in node(...) type declarations")
        if (node.id in self.environment.callable_environment.local_namespaces
                and node.id not in self.environment.lexical_owned_names
                and node.id not in self.environment.runtime_bindings and node.id not in self.environment.const_eval_values):
            raise CompileError(f"Local directory namespace {node.id!r} cannot be used as a value")
        if node.id in self.environment.callable_environment.package_namespaces and node.id not in self.environment.lexical_owned_names:
            raise CompileError(f"Package namespace {node.id!r} cannot be used as a value")
        if node.id in self.environment.runtime_bindings:
            symbol = self.environment.runtime_bindings[node.id]
            if symbol.typ is NFType.OBJECT:
                object_id = self.require_body_object_semantics().object_id_for_binding(symbol.binding_id)
                if not isinstance(object_id, ObjectSemanticId):
                    raise InternalCompilerError("Internal error: Object runtime binding has no ObjectSemanticId")
            else:
                object_id = None
            resolved = ResolvedName(
                "runtime_binding",
                symbol.typ,
                name=node.id,
                binding_id=symbol.binding_id,
            )
            return self.record(node, self.runtime_fact(symbol.typ, object_id=object_id, resolved_name=resolved))
        if node.id in self.environment.structural_bindings:
            structural = self.environment.structural_bindings[node.id]
            if any(leaf.typ is NFType.OBJECT for leaf in structural.leaves):
                self.require_body_object_semantics()
            shape = structural.result_shape({} if self.objects is None else self.objects.object_ids_by_binding)
            resolved = ResolvedName(
                "structural_binding",
                None,
                name=node.id,
                structural_binding=structural,
            )
            return self.record(node, ExpressionFact(shape, resolved_name=resolved))
        if node.id in self.environment.structural_arrays.bindings:
            array_id = self.environment.structural_arrays.bindings[node.id]
            object_map = {} if self.objects is None else self.objects.object_ids_by_binding
            shape = self.environment.structural_arrays.result_shape(array_id, object_map)
            resolved = ResolvedName(
                "structural_array",
                None,
                name=node.id,
                array_id=array_id,
            )
            return self.record(node, ExpressionFact(shape, resolved_name=resolved, array_id=array_id))
        if node.id in self.environment.builder_bindings:
            raise CompileError("geometry_builder cannot escape script scope")
        if node.id in self.environment.extension_bindings:
            payload = self.environment.extension_bindings[node.id]
            return self.record(
                node,
                ExpressionFact(
                    _semantic_result_shape(payload.type_spec, payload.value),
                    semantic_payload=payload,
                ),
            )
        if node.id in self.environment.lexical_owned_names and node.id not in self.environment.constants:
            raise CompileError(
                f"Local name {node.id!r} used before assignment "
                f"at line {node.lineno}, column {node.col_offset + 1}"
            )
        if node.id in self.environment.constants:
            constant = self.environment.constants[node.id]
            if constant.kind == "unsupported":
                raise CompileError("Unsupported compile-time value in runtime expression")
            resolved = ResolvedName(
                "semantic_constant",
                constant.typ,
                name=node.id,
                value=constant,
            )
            return self.record(node, ExpressionFact(_shape_for_constant(constant), resolved_name=resolved))
        if node.id in _ALLOWED_CONSTS:
            value = normalize_float_constant(_ALLOWED_CONSTS[node.id])
            resolved = ResolvedName("allowed_constant", TYPE_FLOAT, name=node.id, value=value)
            return self.record(node, self.runtime_fact(TYPE_FLOAT, resolved_name=resolved, literal_value=value))
        label = self.environment.reserved_name_labels.get(node.id)
        if label in _RESERVED_VALUE_LABELS:
            raise CompileError(f"Name {node.id} is registered as {label} and cannot be used as a value")
        raise CompileError(f"Unknown name: {node.id}")

    def _analyze_list(self, node: ast.List) -> ExpressionFact:
        """Analyze list items in source order."""
        items = []
        semantic_payloads: list[ExtensionSemanticPayload | None] = []
        for child in node.elts:
            item = self.analyze(child)
            items.append(item.result_shape)
            semantic_payloads.append(item.semantic_payload)
        semantic_count = sum(payload is not None for payload in semantic_payloads)
        if semantic_count:
            if semantic_count != len(semantic_payloads):
                raise CompileError(
                    "A list literal cannot mix package semantic values with ordinary values"
                )
            if self.environment.extension_registry is None:
                raise InternalCompilerError("Internal error: semantic list literal has no immutable extension registry")
            payload = _infer_semantic_list_literal_payload(
                tuple(payload for payload in semantic_payloads if payload is not None),
                self.environment.extension_registry,
            )
            return self.record(
                node,
                ExpressionFact(
                    _semantic_result_shape(payload.type_spec, payload.value),
                    semantic_payload=payload,
                ),
            )
        return self.record(node, ExpressionFact(ArrayResultShape(tuple(items))))

    def _analyze_tuple(self, node: ast.Tuple) -> ExpressionFact:
        """Analyze tuple items in source order."""
        items = []
        for child in node.elts:
            item = self.analyze(child)
            items.append(item.result_shape)
        return self.record(node, ExpressionFact(ArrayResultShape(tuple(items))))

    def _analyze_attribute(self, node: ast.Attribute) -> ExpressionFact:
        """Resolve attribute access and Object properties."""
        if isinstance(node.value, ast.Name) and node.value.id in self.environment.builder_bindings:
            if node.attr != "geometry":
                raise CompileError("geometry_builder supports only .geometry")
            binding_id = self.environment.builder_bindings[node.value.id]
            resolved = ResolvedName(
                "runtime_binding",
                TYPE_GEOMETRY,
                name=node.value.id,
                binding_id=binding_id,
            )
            return self.record(node, self.runtime_fact(TYPE_GEOMETRY, resolved_name=resolved))
        base = self.analyze(node.value)
        if isinstance(base.result_shape, NamedOutputsResultShape):
            shape = base.result_shape.get(node.attr)
            resolved_name = None
            structural = base.resolved_name.structural_binding if base.resolved_name is not None else None
            if structural is not None:
                leaf = structural.leaf_by_name(node.attr)
                resolved_name = ResolvedName(
                    "runtime_binding",
                    leaf.typ,
                    name=base.resolved_name.name,
                    binding_id=leaf.binding_id,
                )
            return self.record(
                node,
                ExpressionFact(
                    shape,
                    operation="named_output",
                    literal_value=node.attr,
                    resolved_name=resolved_name,
                ),
            )
        base_shape = _require_runtime_shape(base, "attribute access")
        base_typ = base_shape.typ
        if isinstance(base_typ, ClassType):
            layout = self.environment.source_callable_session.resolve_class_layout(base_typ)
            field = next((item for item in layout.fields if item.name == node.attr), None)
            if field is None:
                raise CompileError(f"Unknown field {base_typ.name}.{node.attr}")
            return self.record(node, self.runtime_fact(
                field.typ, operation="class_field", class_layout=layout,
                object_id=self.allocate_object_id() if field.typ is NFType.OBJECT else None,
            ))
        if base_typ == TYPE_OBJECT:
            registry = self.require_body_object_semantics()
            if node.attr not in OBJECT_PROPERTY_TYPES:
                raise CompileError("Object values support only .geometry, .location, .rotation and .scale")
            object_id = base_shape.object_id
            if not isinstance(object_id, ObjectSemanticId):
                raise InternalCompilerError("Internal error: Object property receiver has no ObjectSemanticId")
            state = registry.get_state(object_id)
            if not isinstance(state, ObjectInfoState):
                raise InternalCompilerError("Internal error: Object property receiver has no ObjectInfoState")
            property_state = state
            registry.update_state(
                object_id,
                ObjectInfoState(
                    transform_space=state.transform_space,
                    as_instance=state.as_instance,
                    resolved=True,
                ),
            )
            return self.record(
                node,
                self.runtime_fact(
                    OBJECT_PROPERTY_TYPES[node.attr],
                    operation=node.attr,
                    object_info_state=property_state,
                ),
            )
        if node.attr in {"x", "y", "z"}:
            if base_typ != TYPE_VECTOR:
                raise CompileError(".x/.y/.z can only be used on Vector values")
            return self.record(node, self.runtime_fact(TYPE_FLOAT, operation=node.attr))
        raise CompileError("Only .x, .y and .z vector attributes are supported")

    def _analyze_subscript(self, node: ast.Subscript) -> ExpressionFact:
        """Analyze a structural or runtime projection."""
        base = self.analyze(node.value)
        if isinstance(base.result_shape, NamedOutputsResultShape):
            try:
                key = _const_eval(node.slice, self.environment.const_eval_values)
            except ConstEvalUnavailable as exc:
                raise CompileError("named result lookup requires a compile-time string key") from exc
            if not isinstance(key, str) or not key:
                raise CompileError("named result lookup requires a non-empty string key")
            shape = base.result_shape.get(key)
            resolved_name = None
            structural = base.resolved_name.structural_binding if base.resolved_name is not None else None
            if structural is not None:
                leaf = structural.leaf_by_name(key)
                resolved_name = ResolvedName(
                    "runtime_binding",
                    leaf.typ,
                    name=base.resolved_name.name,
                    binding_id=leaf.binding_id,
                )
            return self.record(
                node,
                ExpressionFact(
                    shape,
                    operation="named_output",
                    literal_value=key,
                    resolved_name=resolved_name,
                ),
            )
        if isinstance(base.result_shape, TupleResultShape):
            try:
                index = _const_eval(node.slice, self.environment.const_eval_values)
            except ConstEvalUnavailable as exc:
                raise CompileError("tuple result indexing requires a compile-time integer index") from exc
            if not isinstance(index, int) or isinstance(index, bool):
                raise CompileError("tuple result indexing requires a compile-time integer index")
            try:
                selected_shape = base.result_shape.items[index]
            except IndexError as exc:
                raise CompileError(
                    f"tuple result index {index} is out of range for {len(base.result_shape.items)} values"
                ) from exc
            resolved_name = None
            structural = base.resolved_name.structural_binding if base.resolved_name is not None else None
            if structural is not None:
                leaf = structural.leaf_by_index(index)
                resolved_name = ResolvedName(
                    "runtime_binding",
                    leaf.typ,
                    name=base.resolved_name.name,
                    binding_id=leaf.binding_id,
                )
            return self.record(
                node,
                ExpressionFact(
                    selected_shape,
                    operation="tuple_index",
                    literal_value=index,
                    resolved_name=resolved_name,
                ),
            )
        try:
            index = _const_eval(node.slice, self.environment.const_eval_values)
        except ConstEvalUnavailable as exc:
            raise CompileError("array/vector indexing currently requires a compile-time integer index") from exc
        if type(index) is not int:
            raise CompileError("array/vector indexing currently requires a compile-time integer index")
        if isinstance(base.result_shape, ArrayResultShape):
            try:
                selected_shape = base.result_shape.items[index]
            except IndexError as exc:
                raise CompileError("array index out of range") from exc
            resolved_name = None
            selected_array_id = None
            if base.array_id is not None:
                array_state = self.environment.structural_arrays.states.get(base.array_id)
                if array_state is None:
                    raise InternalCompilerError("Internal error: analyzed array provenance references missing state")
                try:
                    selected_item = array_state.items[index]
                except IndexError as exc:
                    raise InternalCompilerError("Internal error: analyzed array index became invalid") from exc
                if isinstance(selected_item, StructuralArrayRef):
                    selected_array_id = selected_item.array_id
                    resolved_name = ResolvedName(
                        "structural_array",
                        None,
                        name=base.resolved_name.name if base.resolved_name is not None else None,
                        array_id=selected_array_id,
                    )
                elif isinstance(selected_item, StructuralRuntimeLeaf):
                    resolved_name = ResolvedName(
                        "runtime_binding",
                        selected_item.typ,
                        name=base.resolved_name.name if base.resolved_name is not None else None,
                        binding_id=selected_item.binding_id,
                    )
                elif isinstance(selected_item, StructuralBindingSymbol):
                    resolved_name = ResolvedName(
                        "structural_binding",
                        None,
                        name=base.resolved_name.name if base.resolved_name is not None else None,
                        structural_binding=selected_item,
                    )
            return self.record(
                node,
                ExpressionFact(
                    selected_shape,
                    operation="array_index",
                    literal_value=index,
                    resolved_name=resolved_name,
                    array_id=selected_array_id,
                ),
            )
        base_typ = _require_runtime_type(base, "subscript")
        if base_typ == TYPE_VECTOR:
            if index not in (0, 1, 2):
                raise CompileError("vector index must be 0, 1 or 2")
            return self.record(node, self.runtime_fact(TYPE_FLOAT, operation=("x", "y", "z")[index]))
        raise CompileError("indexing is supported for arrays and Vector values only")

    def _analyze_binary(self, node: ast.BinOp) -> ExpressionFact:
        """Analyze a binary operation."""
        left = self.analyze(node.left)
        right = self.analyze(node.right)
        left_typ = _require_runtime_type(left, "binary expression")
        right_typ = _require_runtime_type(right, "binary expression")
        op_type = type(node.op)
        typ = _validate_binary(op_type, left_typ, right_typ)
        if typ is TYPE_INT:
            _validate_known_int_domain(node, self.environment)
        return self.record(node, self.runtime_fact(typ, operation=_BIN_OPS[op_type]))

    def _analyze_unary(self, node: ast.UnaryOp) -> ExpressionFact:
        """Analyze a unary operation."""
        if (
            isinstance(node.op, ast.USub)
            and isinstance(node.operand, ast.Constant)
            and type(node.operand.value) is int
            and node.operand.value == -INT_MIN
        ):
            return self.record(
                node,
                self.runtime_fact(TYPE_INT, operation="SIGNED_INT_LITERAL", literal_value=INT_MIN),
            )
        operand = self.analyze(node.operand)
        if isinstance(node.op, ast.UAdd):
            return self.record(node, ExpressionFact(operand.result_shape, operation="+", array_id=operand.array_id))
        operand_typ = _require_runtime_type(operand, "unary expression")
        if isinstance(node.op, ast.USub):
            numeric_type = resolve_numeric_unary_minus(operand_typ)
            if numeric_type is not None:
                if numeric_type is TYPE_INT:
                    _validate_known_int_domain(node, self.environment)
                return self.record(node, self.runtime_fact(numeric_type, operation="-"))
            if operand_typ == TYPE_VECTOR:
                return self.record(node, self.runtime_fact(TYPE_VECTOR, operation="-"))
            raise CompileError(f"Unsupported unary operator: {type(node.op).__name__}")
        if isinstance(node.op, ast.Not):
            if operand_typ != TYPE_BOOL:
                raise CompileError("not expects Bool")
            return self.record(node, self.runtime_fact(TYPE_BOOL, operation="not"))
        raise CompileError(f"Unsupported unary operator: {type(node.op).__name__}")

    def _analyze_boolean(self, node: ast.BoolOp) -> ExpressionFact:
        """Analyze a Boolean operation."""
        if not node.values:
            raise InternalCompilerError("Internal error: boolean expression has no operands")
        first = self.analyze(node.values[0])
        if len(node.values) < 2:
            return self.record(node, ExpressionFact(first.result_shape))
        op = _BOOLEAN_OPS.get(type(node.op))
        if not op:
            raise CompileError("Unsupported boolean operator")
        current_typ = _require_runtime_type(first, "boolean expression")
        for child in node.values[1:]:
            nxt = self.analyze(child)
            next_typ = _require_runtime_type(nxt, "boolean expression")
            if current_typ != TYPE_BOOL or next_typ != TYPE_BOOL:
                raise CompileError("Boolean operations expect Bool values")
            current_typ = TYPE_BOOL
        return self.record(node, self.runtime_fact(TYPE_BOOL, operation=op))

    def _analyze_compare(self, node: ast.Compare) -> ExpressionFact:
        """Analyze an ordered comparison."""
        if len(node.ops) < 1 or len(node.comparators) < 1:
            raise CompileError("Invalid comparison")
        normalized_ops = []
        left_expr = node.left
        for op_node, right_expr in zip(node.ops, node.comparators):
            left = self.analyze(left_expr)
            right = self.analyze(right_expr)
            op = _COMPARE_OPS.get(type(op_node))
            if not op:
                raise CompileError("Unsupported comparison operator")
            _validate_compare(
                _require_runtime_type(left, "comparison"),
                _require_runtime_type(right, "comparison"),
            )
            normalized_ops.append(op)
            left_expr = right_expr
        return self.record(node, self.runtime_fact(TYPE_BOOL, compare_operations=tuple(normalized_ops)))

    def _analyze_if_expression(self, node: ast.IfExp) -> ExpressionFact:
        """Analyze the condition and both result operands."""
        condition = self.analyze(node.test)
        true_value = self.analyze(node.body)
        false_value = self.analyze(node.orelse)
        condition_typ = _require_runtime_type(condition, "if-expression condition")
        if _is_array_result(true_value) or _is_array_result(false_value):
            raise CompileError("if-expression cannot return arrays")
        true_typ = _require_runtime_type(true_value, "if-expression result")
        false_typ = _require_runtime_type(false_value, "if-expression result")
        if condition_typ != TYPE_BOOL:
            raise CompileError("select(cond, true, false): cond must be Bool")
        if false_typ != true_typ:
            raise CompileError("select() true/false values must have same type")
        if physical_type(false_typ) not in SWITCH_INPUT_TYPES:
            raise CompileError("select() result type is not supported")
        return self.record(node, self.runtime_fact(true_typ, operation="select"))

    def _analyze_call(self, node: ast.Call) -> ExpressionFact:
        """Classify the call form before resolving and analyzing its operands."""
        constructor = self._try_class_constructor(node)
        if constructor is not None:
            return constructor
        from .root_inputs import is_geometry_request
        if is_geometry_request(node):
            if self.environment.root_input_effects is None or node.keywords:
                raise CompileError("input(Geometry) requires an authorized root expression without keywords")
            binding_id = self.environment.root_input_effects.geometry_binding()
            return self.record(node, self.runtime_fact(TYPE_GEOMETRY, resolved_name=ResolvedName(
                "runtime_binding", TYPE_GEOMETRY, binding_id=binding_id)))
        if isinstance(node.func, ast.Attribute):
            return self._resolve_attribute_call(node, node.func)
        if isinstance(node.func, ast.Name):
            return self._resolve_simple_call(node, node.func)
        raise CompileError("Only simple or package-qualified function calls are supported")

    def _try_class_constructor(self, node: ast.Call) -> ExpressionFact | None:
        """Analyze a visible class constructor, or leave a non-class call for normal resolution."""
        from .class_declarations import annotation_path, resolve_visible_class, bind_constructor_arguments
        path = annotation_path(node.func)
        env = self.environment.callable_environment
        if path and path[0] not in self.environment.runtime_bindings and path[0] not in self.environment.lexical_owned_names and path[0] not in self.environment.const_eval_values and self.environment.source_callable_session is not None:
            typ = resolve_visible_class(path, env.class_types, env.local_namespaces, env.package_namespaces, self.environment.source_callable_session)
            if typ is not None:
                layout = self.environment.source_callable_session.resolve_class_layout(typ)
                bound = {param.input_index: operand for param, operand in bind_constructor_arguments(node, layout)}
                for index, child in bound.items():
                    field = layout.fields[index]
                    actual = _require_runtime_type(self.analyze(child), "class constructor field")
                    if not source_argument_type_matches(field.typ, actual):
                        raise CompileError(f"{typ.name}() field {field.name!r} expects {field.typ}, got {actual}")
                return self.record(node, self.runtime_fact(typ, operation="class_construct", class_layout=layout,
                                                   class_arguments=tuple(bound.get(i) for i in range(len(layout.fields)))))
        return None

    def _resolve_attribute_call(self, node: ast.Call, attribute: ast.Attribute) -> ExpressionFact:
        """Resolve a namespace target or analyze the method receiver exactly once."""
        receiver_root = attribute
        attribute_path = []
        while isinstance(receiver_root, ast.Attribute):
            attribute_path.append(receiver_root.attr)
            receiver_root = receiver_root.value
        if (
            isinstance(attribute.value, ast.Attribute)
            and isinstance(receiver_root, ast.Name)
            and receiver_root.id in self.environment.callable_environment.local_namespaces
            and receiver_root.id not in self.environment.lexical_owned_names
            and receiver_root.id not in self.environment.runtime_bindings
            and receiver_root.id not in self.environment.const_eval_values
        ):
            namespace = self.environment.callable_environment.local_namespaces[receiver_root.id].namespace
            raise CompileError(f"Nested {namespace.title()} namespace calls are unsupported; use a direct nested import or an explicit directory alias")
        if (
            isinstance(attribute.value, ast.Name)
            and attribute.value.id in self.environment.callable_environment.local_namespaces
            and attribute.value.id not in self.environment.lexical_owned_names
            and attribute.value.id not in self.environment.runtime_bindings
            and attribute.value.id not in self.environment.const_eval_values
        ):
            alias = attribute.value.id
            name = f"{alias}.{attribute.attr}"
            resolved = resolve_local_callable(alias, attribute.attr, self.environment.callable_environment)
            cleaned_call, modifiers = extract_function_call_modifiers(node, name, self.environment.const_eval_values)
        elif (
            isinstance(receiver_root, ast.Name)
            and receiver_root.id in self.environment.callable_environment.package_namespaces
            and receiver_root.id not in self.environment.lexical_owned_names
            and receiver_root.id not in self.environment.runtime_bindings
            and receiver_root.id not in self.environment.const_eval_values
        ):
            # Resolve the entire physical package namespace in one step.
            # Module/directory segments never become DSL runtime values.
            package_alias = receiver_root.id
            member = ".".join(reversed(attribute_path))
            name = f"{package_alias}.{member}"
            resolved = resolve_package_callable(
                package_alias, member, self.environment.callable_environment
            )
            cleaned_call, modifiers = extract_function_call_modifiers(
                node, name, self.environment.const_eval_values
            )
        else:
            if (isinstance(receiver_root, ast.Name)
                    and receiver_root.id in {"local", "examples", "packages"}
                    and receiver_root.id not in self.environment.lexical_owned_names
                    and receiver_root.id not in self.environment.reserved_name_labels
                    and not has_source_value_binding(
                        receiver_root.id,
                        runtime_bindings=self.environment.runtime_bindings,
                        compile_time_values=self.environment.const_eval_values,
                        structural_binding_names=self.environment.structural_bindings,
                        structural_array_names=self.environment.structural_arrays.bindings,
                        builder_binding_names=self.environment.builder_bindings,
                        extension_binding_names=self.environment.extension_bindings,
                    )):
                namespace = receiver_root.id
                member = attribute_path[-1]
                raise CompileError(
                    f"Namespace {namespace!r} is not imported; use "
                    f"'from {namespace} import {member}' and call its declared function."
                )
            receiver = self.analyze(attribute.value)
            if isinstance(receiver.result_shape, RuntimeResultShape) and isinstance(receiver.result_shape.typ, ClassType):
                return self.record(node, self.analyze_method_call(node, receiver.result_shape.typ))
            return self._call_object_info(node, attribute, receiver)
        return self._dispatch_call(node, name, resolved, cleaned_call, modifiers)

    def _call_object_info(self, node: ast.Call, attribute: ast.Attribute, receiver: ExpressionFact) -> ExpressionFact:
        """Validate and update the configuration of the already analyzed Object receiver."""
        if attribute.attr != "info":
            raise CompileError("Object values support only the .info() method")
        registry = self.require_body_object_semantics()
        receiver_shape = _require_runtime_shape(receiver, ".info() receiver")
        if receiver_shape.typ != TYPE_OBJECT:
            raise CompileError(".info() can only be used on Object values")
        object_id = receiver_shape.object_id
        if not isinstance(object_id, ObjectSemanticId):
            raise InternalCompilerError("Internal error: Object.info receiver has no ObjectSemanticId")
        state = registry.get_state(object_id)
        if not isinstance(state, ObjectInfoState):
            raise InternalCompilerError("Internal error: Object.info receiver has no ObjectInfoState")
        if state.resolved:
            raise CompileError("Object.info() cannot be changed after Object Info has been resolved")
        if node.args:
            raise CompileError("Object.info() accepts only keyword arguments")
        if any(kw.arg is None for kw in node.keywords):
            raise CompileError("Object.info() does not support **kwargs")
        kws = {kw.arg: kw.value for kw in node.keywords}
        extra = set(kws) - {"transform_space", "as_instance"}
        if extra:
            raise CompileError("Object.info() accepts only transform_space= and as_instance=")
        transform_space = state.transform_space
        as_instance = state.as_instance
        if "transform_space" in kws:
            try:
                transform_space = _const_eval(kws["transform_space"], self.environment.const_eval_values)
            except ConstEvalUnavailable as exc:
                raise CompileError("Object.info() transform_space must be 'ORIGINAL' or 'RELATIVE'") from exc
            if transform_space not in {"ORIGINAL", "RELATIVE"}:
                raise CompileError("Object.info() transform_space must be 'ORIGINAL' or 'RELATIVE'")
        if "as_instance" in kws:
            try:
                as_instance = _const_eval(kws["as_instance"], self.environment.const_eval_values)
            except ConstEvalUnavailable as exc:
                raise CompileError("Object.info() as_instance must be a compile-time Bool") from exc
            if type(as_instance) is not bool:
                raise CompileError("Object.info() as_instance must be a compile-time Bool")
        new_state = ObjectInfoState(transform_space=transform_space, as_instance=as_instance, resolved=False)
        registry.update_state(object_id, new_state)
        target = ResolvedCallable(CallableKind.OBJECT_INFO, "Object.info", target="Object.info")
        analyzed_call = AnalyzedCall(
            target=target,
            runtime_operands=(AnalyzedCallOperand("receiver", TYPE_OBJECT),),
            options=(),
            result=RuntimeCallResult(TYPE_OBJECT),
        )
        return self.record(
            node,
            self.runtime_fact(
                TYPE_OBJECT,
                object_id=object_id,
                analyzed_call=analyzed_call,
                call_operand_nodes=(attribute.value,),
                object_info_state=new_state,
            ),
        )

    def _resolve_simple_call(self, node: ast.Call, target: ast.Name) -> ExpressionFact:
        """Resolve a bare name with lexical shadowing and namespace diagnostics."""
        name = target.id
        outer_callable_shadowed = (
            (name in self.environment.runtime_bindings or name in self.environment.const_eval_values)
            and (name in self.environment.callable_environment.local_functions
                 or name in self.environment.callable_environment.imported_functions
                 or name in self.environment.callable_environment.package_namespaces
                 or name in self.environment.callable_environment.local_namespaces)
        )
        if outer_callable_shadowed or (name in self.environment.lexical_owned_names and (
            name not in self.environment.lexical_callable_aliases
            or name in self.environment.runtime_bindings
            or name in self.environment.const_eval_values
        )):
            raise CompileError(
                f"Cannot call {name!r}: local source value is not callable "
                f"at line {node.lineno}, column {node.col_offset + 1}"
            )
        if (name in self.environment.callable_environment.local_namespaces
                and name not in self.environment.runtime_bindings
                and name not in self.environment.const_eval_values):
            from .source_bindings import SourceModuleNamespaceBinding
            binding = self.environment.callable_environment.local_namespaces[name]
            namespace = binding.namespace.title()
            if isinstance(binding, SourceModuleNamespaceBinding):
                definitions = binding.snapshot.definitions
                member = binding.record.name
                if member not in definitions and len(definitions) == 1:
                    member = next(iter(definitions))
                hint = (f"call {name}.{member}(...) or import the function directly"
                        if member in definitions else
                        "import a declared function directly or call a module member")
                raise CompileError(f"{namespace} module {name!r} is not callable; {hint}.")
            raise CompileError(
                f"{namespace} directory {name!r} is not callable; "
                "import a function from a specific .nf file."
            )
        if name in self.environment.callable_environment.package_namespaces:
            raise CompileError(
                f"Package namespace {name!r} cannot be called directly; use {name}.<member>(...)"
            )
        package_candidates = package_candidates_for_unqualified(
            name, self.environment.callable_environment
        )
        if (package_candidates or local_directory_candidates_for_unqualified(
            name, self.environment.callable_environment
        )) and has_source_value_binding(
            name,
            runtime_bindings=self.environment.runtime_bindings,
            compile_time_values=self.environment.const_eval_values,
            structural_binding_names=self.environment.structural_bindings,
            structural_array_names=self.environment.structural_arrays.bindings,
            builder_binding_names=self.environment.builder_bindings,
            extension_binding_names=self.environment.extension_bindings,
        ):
            raise non_callable_source_binding_error(name, self.environment.callable_environment)
        resolved = resolve_simple_callable(name, self.environment.callable_environment)
        cleaned_call, modifiers = extract_function_call_modifiers(
            node, name, self.environment.const_eval_values
        )
        if not isinstance(resolved, ResolvedCallable):
            reject_unsupported_modifiers(name, modifiers)
            if cleaned_call.keywords:
                raise _unregistered_keyword_error(name)
            raise CompileError(f"Unsupported function: {name}")
        return self._dispatch_call(node, name, resolved, cleaned_call, modifiers)

    def _dispatch_call(self, node: ast.Call, name: str, resolved: ResolvedCallable, cleaned_call: ast.Call, modifiers: FunctionCallModifiers) -> ExpressionFact:
        """Normalize the resolved target and select its callable-kind handler."""
        if resolved.kind is CallableKind.TOP_LEVEL_ONLY:
            reject_unsupported_modifiers(name, modifiers)
            if cleaned_call.keywords:
                raise _unregistered_keyword_error(name)
            raise CompileError(f"{name}() is only supported as a top-level call")
        if resolved.kind is CallableKind.LOCAL_FUNCTION and name in self.environment.callable_environment.local_definition_refs:
            # A top-level declaration belongs to a canonical source module,
            # even when invoked before its text or through a local alias.
            from .source_bindings import SourceDefinitionBinding
            ref = self.environment.callable_environment.local_definition_refs[name]
            session = self.environment.source_callable_session
            snapshot = None if session is None else session.module_snapshots.get(ref.module)
            if snapshot is None:
                raise InternalCompilerError("Internal error: local module function has no authoritative source snapshot")
            binding = SourceDefinitionBinding("module", ref.name, None, ref, snapshot)
            resolved = ResolvedCallable(CallableKind.MODULE_DEFINITION, name, binding)

        if resolved.kind is CallableKind.BUILTIN:
            return self._call_builtin(node, name, resolved, cleaned_call, modifiers)
        if resolved.kind is CallableKind.MODULE_DEFINITION:
            return self.record(node, self._call_module_definition(
                node, name, resolved, cleaned_call, modifiers,
            ))
        if resolved.kind is CallableKind.LOCAL_FUNCTION:
            return self._call_local_function(node, name, resolved, cleaned_call, modifiers)
        if resolved.kind is CallableKind.EXTENSION:
            return self._call_extension(node, name, resolved, cleaned_call, modifiers)
        if resolved.kind is CallableKind.LIBRARY:
            return self._call_library(node, name, resolved, cleaned_call, modifiers)
        raise InternalCompilerError(f"Internal error: unsupported resolved callable category {resolved.kind}")

    def _call_builtin(self, node: ast.Call, name: str, resolved: ResolvedCallable, cleaned_call: ast.Call, modifiers: FunctionCallModifiers) -> ExpressionFact:
        """Bind built-in arguments and record result shapes and group-context effects."""
        reject_unsupported_modifiers(name, modifiers)
        if name in INPUT_DECLARATION_BUILTIN_NAMES:
            raise CompileError(INPUT_DECLARATION_PLACEMENT_ERROR)
        if name not in IR_CAPABLE_BUILTIN_NAMES:
            raise InternalCompilerError(f"Internal error: unclassified callable builtin {name!r}")
        runtime_nodes = []

        # join(array) is an existing compiler-structural calling form: normalize a
        # stored semantic array into the same ordered scalar runtime operands used by
        # join(geo_a, geo_b, ...). IRCallArgument remains runtime-scalar only.
        if name == "join" and len(cleaned_call.args) == 1 and not isinstance(
            cleaned_call.args[0], (ast.List, ast.Tuple)
        ):
            source_array = cleaned_call.args[0]
            source_fact = self.analyze(source_array)
            if isinstance(source_fact.result_shape, ArrayResultShape):
                if source_fact.result_shape.items:
                    expanded = []
                    for index in range(len(source_fact.result_shape.items)):
                        selector = ast.Subscript(
                            value=source_array,
                            slice=ast.Constant(value=index),
                            ctx=ast.Load(),
                        )
                        ast.copy_location(selector, source_array)
                        expanded.append(selector)
                    cleaned_call = ast.Call(
                        func=cleaned_call.func,
                        args=expanded,
                        keywords=list(cleaned_call.keywords),
                    )
                    ast.copy_location(cleaned_call, node)
                else:
                    # Preserve join([]): a single empty literal is the established
                    # syntax that normalizes to zero Geometry operands.
                    empty = ast.List(elts=[], ctx=ast.Load())
                    ast.copy_location(empty, source_array)
                    cleaned_call = ast.Call(
                        func=cleaned_call.func,
                        args=[empty],
                        keywords=list(cleaned_call.keywords),
                    )
                    ast.copy_location(cleaned_call, node)

        def add_runtime(child, parameter_name, context):
            child_fact = self.analyze(child)
            typ = _require_runtime_type(child_fact, context)
            if isinstance(typ, ClassType):
                raise CompileError(f"{context}: built-in cannot accept a class value")
            runtime_nodes.append(child)
            return typ

        builtin = analyze_builtin_call(
            name, cleaned_call, self.environment.const_eval_values, add_runtime,
            runtime_binding_names=self.environment.runtime_bindings,
        )
        if isinstance(builtin.result, ContextReadCallResult):
            if builtin.result.slot not in self.available_group_context_slots:
                if builtin.result.slot is GroupContextSlot.GRID_UV:
                    raise CompileError("grid_uv() requires a preceding grid(width, height) call")
                raise InternalCompilerError("Internal error: unavailable group-context slot read")
        analyzed_call = AnalyzedCall(
            target=resolved,
            runtime_operands=builtin.operands,
            options=builtin.options,
            result=builtin.result,
        )
        result_shape = self.call_result_shape(builtin.result)
        if isinstance(builtin.result, ProjectedCallResult):
            for slot, _result_index in builtin.result.context_writes:
                self.available_group_context_slots.add(slot)
        return self.record(
            node,
            ExpressionFact(
                result_shape,
                analyzed_call=analyzed_call,
                call_operand_nodes=tuple(runtime_nodes),
            ),
        )

    def _call_local_function(self, node: ast.Call, name: str, resolved: ResolvedCallable, cleaned_call: ast.Call, modifiers: FunctionCallModifiers) -> ExpressionFact:
        """Bind, materialize and prepare an ordinary local source definition."""
        session = self.environment.source_callable_session
        if session is None or not callable(self.environment.source_call_site_allocator):
            raise InternalCompilerError("Internal error: local source call has no semantic source-call session")
        fn = self.environment.callable_environment.local_functions[name]
        if not isinstance(fn, ast.FunctionDef):
            raise InternalCompilerError(f"Internal error: local function {name!r} is not an AST definition")
        from .function_signatures import compile_function_signature
        if fn.args.posonlyargs or fn.args.vararg or fn.args.kwarg or fn.args.kwonlyargs or fn.args.kw_defaults:
            raise CompileError(f"{name}() accepts only ordinary named parameters")
        definition_owner = self.environment.source_definition_owner or self.environment.source_owner_scope
        if not definition_owner:
            raise InternalCompilerError("Internal error: source call has no definition owner")
        preliminary_signature = compile_function_signature(
            fn, owner_scope=definition_owner, declaration_owner=definition_owner,
            compile_time_values=self.environment.const_eval_values, type_resolver=session.type_resolver(self.environment.callable_environment),
        )
        bound_nodes = self.bind_typed_source_arguments(
            preliminary_signature, cleaned_call, name, node, context="source function argument",
        )
        signature_types = {item.target_name: item.typ for item in preliminary_signature.declarations}
        signature = serialize_local_signature(tuple(signature_types), signature_types)
        function_id = local_function_id(definition_owner, fn.name, signature)
        materialization = _resolve_source_materialization(
            function_id, modifiers, preliminary_signature.inline_default,
            self.environment.source_call_site_allocator,
        )
        owner_scope = _source_materialization_owner_scope(materialization)
        identity = GroupCompilationIdentity(
            root_owner_id=None,
            owner_scope=owner_scope,
            definition_owner=function_id.definition_owner,
            declaration_owner=function_id.stable_key(),
            physical_owner_scope=(self.environment.physical_owner_scope if
                materialization.mode is IRFunctionMaterializationMode.INLINE else owner_scope),
        )
        prepared = session.prepare_definition(
            function_id=function_id,
            identity=identity,
            fn=fn,
            callable_environment=self.environment.callable_environment,
            compile_time_values=self.environment.const_eval_values,
            helper_namespace=self.environment.helper_namespace,
        )
        return self.record(node, self.typed_source_call_fact(
            name, resolved, bound_nodes, prepared, function_id, materialization,
        ))

    def _call_extension(self, node: ast.Call, name: str, resolved: ResolvedCallable, cleaned_call: ast.Call, modifiers: FunctionCallModifiers) -> ExpressionFact:
        """Analyze an extension call and record its dependency owner."""
        from .runtime_capabilities import RuntimeRole
        if (self.environment.runtime_role is RuntimeRole.NESTED
                and resolved.target.owner[0] in {"local-runtime", "examples-runtime"}):
            raise CompileError(
                f"{name}() is a root-only Mesh Compute callback "
                "and cannot run inside a nested function group; use Install Mesh Compute for a modifier entry"
            )
        extension_fact = _analyze_extension_call(
            node,
            cleaned_call,
            resolved,
            modifiers,
            self.environment,
            self.analyze,
            self.facts,
            self.call_result_shape,
        )
        self.used_extension_owners.add(tuple(resolved.target.owner))
        return self.record(node, extension_fact)

    def _call_library(self, node: ast.Call, name: str, resolved: ResolvedCallable, cleaned_call: ast.Call, modifiers: FunctionCallModifiers) -> ExpressionFact:
        """Prepare a library call and map its arguments to the physical contract."""
        session = self.environment.source_callable_session
        if session is None or not callable(self.environment.source_call_site_allocator):
            raise InternalCompilerError("Internal error: imported source call has no semantic source-call session")
        binding = resolved.target
        library_record = binding.record
        if (
            getattr(library_record, "interface_path", None) is not None
            and getattr(library_record, "source_path", None) is not None
        ):
            # Mixed source.nf + interface.py owners are outside the supported callable model.
            # Reject the owner before source preparation or backend dispatch rather than selecting one side implicitly.
            raise CompileError(
                f"{name}() uses an unsupported mixed source.nf + interface.py package owner"
            )
        if getattr(library_record, "source_path", None) is None or getattr(library_record, "module_path", None) is not None:
            raise CompileError(
                f"{name}() uses unsupported Extension API v1 native execution; "
                "migrate the owner to interface.py (EXTENSION_API = 2)"
            )
        function_id = resolved.library_function_id
        if binding.namespace == "local":
            from ..function_instances import direct_library_owner_scope_for_id
            # Keep the definition owner canonical so unmarked nested
            # helpers can remain shared across unique occurrences.
            definition_owner = direct_library_owner_scope_for_id(function_id)
            materialization = _resolve_source_materialization(
                function_id, modifiers, False, self.environment.source_call_site_allocator,
            )
            owner_scope = (definition_owner if materialization.mode is IRFunctionMaterializationMode.SHARED
                           else _source_materialization_owner_scope(materialization))
            if materialization.mode is IRFunctionMaterializationMode.SHARED:
                materialization = None  # Existing direct Local catalog group ownership.
            identity = GroupCompilationIdentity(
                None, owner_scope, definition_owner, function_id.stable_key(),
                physical_owner_scope=(self.environment.physical_owner_scope if
                    materialization.mode is IRFunctionMaterializationMode.INLINE else owner_scope),
            )
        else:
            materialization = _resolve_source_materialization(
                function_id, modifiers, False, self.environment.source_call_site_allocator,
            )
            owner_scope = _source_materialization_owner_scope(materialization)
            identity = GroupCompilationIdentity(
                None, owner_scope, function_id.stable_key(), function_id.stable_key(),
                physical_owner_scope=(self.environment.physical_owner_scope if
                    materialization.mode is IRFunctionMaterializationMode.INLINE else owner_scope),
            )
        prepared = session.prepare_library(
            function_id=function_id,
            identity=identity,
            record=library_record,
        )
        public_parameters = tuple(parameter for parameter in prepared.contract.parameters if parameter.public)
        bound_pairs = bind_imported_source_arguments(
            public_parameters,
            tuple(cleaned_call.args),
            tuple((keyword.arg, keyword.value) for keyword in cleaned_call.keywords),
            name,
        )
        bound: list[tuple[object, ast.expr, NFType]] = []
        for parameter, child in bound_pairs:
            child_fact = self.analyze(child)
            if child_fact.semantic_payload is not None:
                raise CompileError(
                    f"{name}() source function arguments cannot be package semantic values"
                )
            actual_type = _require_runtime_type(child_fact, "function-library argument")
            if not source_argument_type_matches(parameter.typ, actual_type):
                raise CompileError(
                    f"{name}() input {parameter.display_name!r} expects {parameter.typ}, got {actual_type}"
                )
            bound.append((parameter, child, actual_type))
        runtime_nodes = []
        runtime_operands = []
        static_operands = []
        for parameter, child, actual_type in bound:
            folded = try_runtime_fold(child, self.environment.const_eval_values)
            if folded is NOT_FOLDABLE:
                runtime_nodes.append(child)
                runtime_operands.append(
                    AnalyzedCallOperand(parameter.display_name, actual_type, parameter.input_index)
                )
            else:
                static_operands.append(AnalyzedStaticCallOperand(parameter.input_index, folded))
        result_spec = _source_result_spec(prepared.contract)
        analyzed_call = AnalyzedCall(
            target=resolved,
            runtime_operands=tuple(runtime_operands),
            options=(),
            result=result_spec,
            source_function_id=function_id,
            materialization=materialization,
            static_operands=tuple(static_operands),
        )
        return self.record(
            node,
            ExpressionFact(
                self.call_result_shape(result_spec),
                analyzed_call=analyzed_call,
                call_operand_nodes=tuple(runtime_nodes),
            ),
        )


def analyze_expression(expr: ast.expr, environment: SemanticEnvironment) -> ExpressionAnalysis:
    """Resolve and type-check one complete expression with detached semantic state."""
    return ExpressionAnalyzer(environment).run(expr)


__all__ = [
    "RuntimeBindingSymbol",
    "SemanticConstant",
    "SemanticEnvironment",
    "ResolvedName",
    "ExpressionFact",
    "ExpressionAnalysis",
    "build_semantic_constant_snapshot",
    "build_semantic_environment",
    "analyze_expression",
]
