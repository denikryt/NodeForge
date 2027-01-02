"""Analyze extension callable contracts using expression-local frontend services."""

from __future__ import annotations

import ast
import inspect
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from types import MappingProxyType
from typing import cast

from ..core.compiler_identities import BindingId
from ..core.errors import CompileError, InternalCompilerError
from ..core.evaluation_modes import EvaluationMode
from ..core.extension_result_api import ResultRuntimeArg, ResultStaticArg
from ..core.extension_semantic_api import RuntimeRef
from ..core.extension_contracts import (
    ExtensionParameterSpec, ExtensionCallableId, ExtensionCallableSpec, ExtensionTypeId, TypeSpec, is_structured_parameter_type_spec,
)
from .services import ExtensionRegistryView
from .extension_semantics import (
    ExtensionDependencySource,
    ExtensionExecutionForm,
    ExtensionSemanticPayload,
    SemanticInvocation,
    compact_extension_semantic_payload,
    classify_extension_execution,
    semantic_type_compatible,
)
from ..core.extension_values import (
    AmbiguousStaticNFType,
    select_declared_nf_type,
    static_nf_type,
    type_spec_accepts_nf,
)
from ..core.nf_types import NFType
from .call_modifiers import FunctionCallModifiers, reject_unsupported_modifiers, unsupported_unique
from .call_resolution import (
    AnalyzedCall,
    AnalyzedCallOperand,
    AnalyzedStaticCallOperand,
    CallResultSpec,
    NamedOutputsCallResult,
    ResolvedCallable,
    RuntimeCallResult,
    TupleCallResult,
)
from ..core.value_defaults import canonicalize_group_input_default
from ..core.class_types import ClassType
from .consteval import ConstEvalUnavailable, _const_eval
from .evaluation_resolution import CompileTimeSelection, RuntimeRequired, resolve_argument_evaluation
from .expression_facts import ExpressionFact, SemanticEnvironment, _require_runtime_type, _semantic_result_shape
from .extension_input_promotion import (
    ExtensionArguments,
    PromotedArgument,
    bind_extension_candidate,
    prepare_extension_arguments,
)
from .ir import IRExtensionMaterialization, IRExtensionMaterializationMode
from .root_inputs import PromotionRequest
from .values import ExtensionResultShape, SemanticResultShape

from ..core.result_keys import validate_named_result_key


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


_BackendCandidate = tuple[int, ExtensionCallableSpec, inspect.BoundArguments]
_AcquiredOperands = dict[int, CompileTimeSelection | ResultRuntimeArg]
_StructuredOperands = dict[str, tuple[tuple[int | str, ...], tuple[ast.expr | ResultStaticArg, ...]]]


def _analyze_extension_backend_call(
    node: ast.Call,
    cleaned_call: ast.Call,
    resolved: ResolvedCallable,
    environment: SemanticEnvironment,
    analyze: Callable[[ast.AST], ExpressionFact],
    call_result_shape: Callable[[CallResultSpec], SemanticResultShape],
    extension_materialization,
):
    """Bind, acquire, select and materialize a backend-only extension call."""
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
    # ResolvedCallable validates EXTENSION targets at construction.
    callable_id = cast(ExtensionCallableId, resolved.target)
    family = registry.callable_specs(callable_id)
    candidates, promotion_errors = _bind_backend_candidates(family, arguments, name)
    acquired, structured = _acquire_backend_operands(
        candidates, len(family), arguments, environment, name, analyze,
    )
    selected = _select_backend_candidate(candidates, acquired, structured, promotion_errors, name)
    return _backend_call_fact(
        node, resolved, environment, arguments, registry, len(family), selected,
        acquired, structured, call_result_shape, extension_materialization,
    )


def _bind_backend_candidates(
    family: tuple[ExtensionCallableSpec, ...], arguments: ExtensionArguments, name: str,
) -> tuple[list[_BackendCandidate], list[str]]:
    """Bind all syntactically eligible overloads without evaluating ordinary operands."""
    candidates: list[_BackendCandidate] = []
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

    return candidates, promotion_errors


def _static_leaf(value, item_spec):
    """Select and detach one already acquired static value."""
    typ = select_declared_nf_type(item_spec, static_nf_type(value, declared=item_spec))
    return ResultStaticArg(typ, canonicalize_group_input_default(typ, value))


def _required_backend_modes(
    candidates: list[_BackendCandidate], explicit_nodes: tuple[ast.AST, ...], name: str,
) -> dict[int, EvaluationMode]:
    """Require all syntactically bound overloads to agree before acquiring operands."""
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

    return required_modes


@dataclass
class _BackendOperandAcquisition:
    """Own acquired operands and structured leaves for one backend call attempt."""

    environment: SemanticEnvironment
    name: str
    analyze: Callable[[ast.AST], ExpressionFact]
    acquired: _AcquiredOperands = field(default_factory=dict)
    structured: _StructuredOperands = field(default_factory=dict)

    def acquire(self, source_node: ast.expr, mode: EvaluationMode) -> CompileTimeSelection | ResultRuntimeArg:
        """Acquire a source occurrence once under the already agreed evaluation mode."""
        try:
            selection = resolve_argument_evaluation(source_node, self.environment.const_eval_values, mode)
        except ConstEvalUnavailable as exc:
            raise CompileError(f"{self.name}() argument must be available at compile time") from exc
        if isinstance(selection, CompileTimeSelection):
            return selection
        if not isinstance(selection, RuntimeRequired):
            raise InternalCompilerError("Internal error: extension evaluation selector returned unsupported state")
        fact = self.analyze(source_node)
        actual_type = _require_runtime_type(fact, f"{self.name}() argument")
        if isinstance(actual_type, ClassType):
            raise CompileError(f"{self.name}() cannot accept class-typed runtime arguments")
        return ResultRuntimeArg(actual_type)

    def dictionary_keys(self, source_node: ast.Dict) -> list[str]:
        """Validate authored dictionary keys before acquiring any value leaf."""
        keys = []
        for key_node in source_node.keys:
            try:
                key = _const_eval(key_node, self.environment.const_eval_values)
                if type(key) is not str:
                    raise ValueError("Structured keys must be compile-time strings")
                validate_named_result_key(key)
            except (ValueError, ConstEvalUnavailable) as exc:
                raise CompileError(f"Invalid structured dictionary key: {exc}") from exc
            if key in keys:
                raise CompileError(f"Duplicate structured dictionary key {key!r}")
            keys.append(key)
        return keys

    def structured_operand(self, source_node: ast.AST, mode: EvaluationMode, parameter: ExtensionParameterSpec) -> None:
        """Acquire structured keys before leaves and preserve their source order."""
        # Structured TypeSpec construction requires a nonempty item contract.
        item_spec = cast(TypeSpec, parameter.type_spec.item)
        if parameter.type_spec.kind == "DICT_STR":
            if not isinstance(source_node, ast.Dict) or any(key is None for key in source_node.keys):
                raise CompileError("Structured dictionary requires a dictionary display without expansion")
            keys = self.dictionary_keys(source_node)
            leaves = source_node.values
        elif isinstance(source_node, ast.List):
            keys = tuple(range(len(source_node.elts)))
            leaves = source_node.elts
        else:
            if mode is EvaluationMode.RUNTIME_ONLY:
                raise CompileError("Runtime-only structured list requires a list display")
            try:
                values = _const_eval(source_node, self.environment.const_eval_values)
            except ConstEvalUnavailable as exc:
                raise CompileError("Structured list must be a display or compile-time list") from exc
            if type(values) is not list:
                raise CompileError("Structured list requires a list value")
            self.structured[parameter.name] = (tuple(range(len(values))), tuple(_static_leaf(v, item_spec) for v in values))
            return
        acquired_leaves = []
        for leaf in leaves:
            if isinstance(leaf, ast.Starred):
                raise CompileError("Structured list does not support expansion")
            selection = self.acquire(leaf, mode)
            if isinstance(selection, CompileTimeSelection):
                acquired_leaves.append(_static_leaf(selection.value, item_spec))
            else:
                if not type_spec_accepts_nf(item_spec, selection.typ):
                    raise CompileError(f"{self.name}() structured leaf type {str(selection.typ)} is not accepted")
                self.acquired[id(leaf)] = selection
                acquired_leaves.append(leaf)
        self.structured[parameter.name] = (tuple(keys), tuple(acquired_leaves))


def _acquire_backend_operands(
    candidates: list[_BackendCandidate], family_size: int, arguments: ExtensionArguments,
    environment: SemanticEnvironment, name: str, analyze: Callable[[ast.AST], ExpressionFact],
) -> tuple[_AcquiredOperands, _StructuredOperands]:
    """Acquire each explicit operand once with the agreed evaluation mode."""
    explicit_nodes = arguments.ordinary_nodes
    required_modes = _required_backend_modes(candidates, explicit_nodes, name)
    acquisition = _BackendOperandAcquisition(environment, name, analyze)
    structured_sources = {}
    if family_size == 1:
        _, spec, bound = candidates[0]
        for parameter in spec.parameters:
            if is_structured_parameter_type_spec(parameter.type_spec):
                value = bound.arguments[parameter.name]
                if isinstance(value, ast.AST):
                    structured_sources[id(value)] = parameter
                else:
                    keys = tuple(key for key, _ in value) if parameter.type_spec.kind == "DICT_STR" else tuple(range(len(value)))
                    leaves = tuple(leaf for _, leaf in value) if parameter.type_spec.kind == "DICT_STR" else value
                    acquisition.structured[parameter.name] = (keys, leaves)

    for source_node in explicit_nodes:
        mode = required_modes[id(source_node)]
        parameter = structured_sources.get(id(source_node))
        if parameter is None:
            # Ordinary nodes originate from the normalized call's AST expression arguments.
            acquisition.acquired[id(source_node)] = acquisition.acquire(cast(ast.expr, source_node), mode)
            continue
        acquisition.structured_operand(source_node, mode, parameter)
    return acquisition.acquired, acquisition.structured


@dataclass
class _BackendCandidateMatcher:
    """Retain candidate-local ambiguity until both overload passes finish."""

    acquired: _AcquiredOperands
    structured: _StructuredOperands
    deferred_ambiguity: AmbiguousStaticNFType | None = None

    def matches(self, item: _BackendCandidate, *, exact: bool) -> bool:
        """Match a complete overload, deferring declared static union ambiguity."""
        _index, spec, bound = item
        parameters = {parameter.name: parameter for parameter in spec.parameters}
        candidate_ambiguity: AmbiguousStaticNFType | None = None
        for parameter_name, value in bound.arguments.items():
            parameter = parameters[parameter_name]
            if parameter_name in self.structured:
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
                    selection = self.acquired[id(occurrence)]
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
            self.deferred_ambiguity = candidate_ambiguity
            return False
        return True



def _select_backend_candidate(
    candidates: list[_BackendCandidate], acquired: _AcquiredOperands,
    structured: _StructuredOperands, promotion_errors: list[str], name: str,
) -> _BackendCandidate:
    """Select an exact match before compatible overloads, preserving ambiguity diagnostics."""
    matcher = _BackendCandidateMatcher(acquired, structured)
    exact_candidates = [item for item in candidates if matcher.matches(item, exact=True)]
    if len(exact_candidates) == 1:
        selected = exact_candidates[0]
    elif len(exact_candidates) > 1:
        raise CompileError(f"{name}() call is ambiguous between multiple exact extension overloads")
    else:
        compatible = [item for item in candidates if matcher.matches(item, exact=False)]
        if len(compatible) != 1:
            if not compatible:
                if matcher.deferred_ambiguity is not None:
                    raise CompileError(f"{name}() {matcher.deferred_ambiguity}") from matcher.deferred_ambiguity
                diagnostic = f"{name}() argument types do not match any declared extension overload"
                if promotion_errors:
                    diagnostic += ": " + "; ".join(dict.fromkeys(promotion_errors))
                raise CompileError(diagnostic)
            raise CompileError(f"{name}() call is ambiguous between multiple compatible extension overloads")
        selected = compatible[0]

    return selected


@dataclass
class _BackendCallOperands:
    """Collect physical transport and resolver arguments in declaration order."""

    effects: object | None
    acquired: _AcquiredOperands
    structured: _StructuredOperands
    runtime_nodes: list[ast.expr | BindingId] = field(default_factory=list)
    runtime_operands: list[AnalyzedCallOperand] = field(default_factory=list)
    static_operands: list[AnalyzedStaticCallOperand] = field(default_factory=list)
    resolver_arguments: dict[str, object] = field(default_factory=dict)
    structured_arguments: list[tuple[int, tuple[int | str, ...]]] = field(default_factory=list)

    def pack_structured(self, parameter_index: int, parameter: ExtensionParameterSpec) -> None:
        """Pack acquired structured leaves without analyzing their source again."""
        keys, leaves = self.structured[parameter.name]
        self.structured_arguments.append((parameter_index, keys))
        resolved_leaves = []
        for ordinal, leaf in enumerate(leaves):
            if isinstance(leaf, ResultStaticArg):
                self.static_operands.append(AnalyzedStaticCallOperand(parameter_index, leaf.value, ordinal, leaf.typ))
                resolved_leaves.append(leaf)
            else:
                selection = self.acquired[id(leaf)]
                self.runtime_nodes.append(leaf)
                self.runtime_operands.append(AnalyzedCallOperand(parameter.name, selection.typ, parameter_index, ordinal))
                resolved_leaves.append(selection)
        self.resolver_arguments[parameter.name] = (dict(zip(keys, resolved_leaves))
            if parameter.type_spec.kind == "DICT_STR" else resolved_leaves)

    def pack_parameter(
        self, parameter_index: int, parameter: ExtensionParameterSpec, selected_bound: inspect.BoundArguments,
    ) -> None:
        """Pack a fixed or variadic parameter, preserving promotions and omitted slots."""
        effects = self.effects
        value = selected_bound.arguments.get(parameter.name, ()) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else selected_bound.arguments.get(parameter.name)
        occurrences = tuple(value) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else (value,)
        resolved_items = []
        for variadic_index, occurrence in enumerate(occurrences):
            transport_variadic = variadic_index if parameter.kind is inspect.Parameter.VAR_POSITIONAL else None
            if isinstance(occurrence, PromotedArgument):
                declaration = occurrence.declaration
                binding = effects.allocate_promotion(occurrence.marker, parameter.name, declaration)
                self.runtime_nodes.append(binding)
                self.runtime_operands.append(AnalyzedCallOperand(parameter.name, declaration.typ, parameter_index))
                resolved_items.append(ResultRuntimeArg(declaration.typ))
                continue
            if occurrence is None:
                if parameter.default is not None or parameter.kind is inspect.Parameter.VAR_POSITIONAL:
                    raise InternalCompilerError("Internal error: selected extension binding lost fixed parameter")
                # A fixed positional slot is retained for physical signature reconstruction.
                self.static_operands.append(AnalyzedStaticCallOperand(parameter_index, None, None))
                resolved_items.append(None)
                continue
            if isinstance(occurrence, ast.AST):
                selection = self.acquired[id(occurrence)]
                if isinstance(selection, ResultRuntimeArg):
                    resolved_items.append(selection)
                    self.runtime_nodes.append(occurrence)
                    self.runtime_operands.append(
                        AnalyzedCallOperand(parameter.name, selection.typ, parameter_index, transport_variadic)
                    )
                else:
                    leaf = _static_leaf(selection.value, parameter.type_spec)
                    resolved_items.append(leaf)
                    self.static_operands.append(
                        AnalyzedStaticCallOperand(parameter_index, leaf.value, transport_variadic)
                    )
            else:
                if parameter.default_type is None:
                    raise InternalCompilerError("Internal error: selected extension default has no canonical type")
                self.static_operands.append(
                    AnalyzedStaticCallOperand(parameter_index, occurrence, transport_variadic)
                )
                resolved_items.append(ResultStaticArg(parameter.default_type, occurrence))
        self.resolver_arguments[parameter.name] = (
            tuple(resolved_items) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else resolved_items[0]
        )



def _backend_call_fact(
    node: ast.Call, resolved: ResolvedCallable, environment: SemanticEnvironment,
    arguments: ExtensionArguments, registry: ExtensionRegistryView, family_size: int,
    selected: _BackendCandidate, acquired: _AcquiredOperands, structured: _StructuredOperands,
    call_result_shape: Callable[[CallResultSpec], SemanticResultShape], extension_materialization: IRExtensionMaterialization | None,
) -> ExpressionFact:
    """Build ordered physical operands, resolve the result and accept bulk promotions."""
    effects = environment.root_input_effects
    selected_index, selected_spec, selected_bound = selected
    operands = _BackendCallOperands(effects, acquired, structured)
    for parameter_index, parameter in enumerate(selected_spec.parameters):
        if parameter.name in structured:
            operands.pack_structured(parameter_index, parameter)
            continue
        operands.pack_parameter(parameter_index, parameter, selected_bound)

    overload_index = selected_index if family_size > 1 else None
    resolved_schema = None
    if selected_spec.result.kind == "DYNAMIC_RESULTS":
        resolved_schema = registry.invoke_result_resolver(
            selected_spec.id, MappingProxyType(operands.resolver_arguments), overload_index=overload_index,
        )
    result_spec = _extension_result_spec(selected_spec, resolved_schema)
    analyzed_call = AnalyzedCall(
        target=resolved,
        runtime_operands=tuple(operands.runtime_operands),
        options=(),
        result=result_spec,
        static_operands=tuple(operands.static_operands),
        structured_arguments=tuple(operands.structured_arguments),
        extension_overload_index=overload_index,
        extension_materialization=extension_materialization,
    )
    if arguments.bulk is not None:
        effects.bulk_calls.add(node)
    return ExpressionFact(
        call_result_shape(result_spec),
        analyzed_call=analyzed_call,
        call_operand_nodes=tuple(operands.runtime_nodes),
    )


def _common_semantic_list_item_type_spec(
    type_specs: tuple[TypeSpec, ...],
    registry: ExtensionRegistryView,
) -> TypeSpec:
    """Infer the common nominal RECORD TypeSpec for one non-empty semantic list literal."""
    if not type_specs:
        raise ValueError("semantic list type inference requires at least one TypeSpec")
    if any(type_spec.kind != "RECORD" for type_spec in type_specs):
        raise CompileError("Package semantic list literal elements must be package-defined semantic records")
    # RECORD TypeSpec requires a nominal type ID.
    record_type = registry.most_specific_common_nominal_base(
        cast(ExtensionTypeId, type_spec.record_type) for type_spec in type_specs
    )
    return TypeSpec("RECORD", record_type=record_type)


def _infer_semantic_list_literal_payload(
    payloads: tuple[ExtensionSemanticPayload, ...],
    registry: ExtensionRegistryView,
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


def _pack_contextual_semantic_list(
    expression: ast.List, expected: TypeSpec, *, analyze: Callable[[ast.AST], ExpressionFact],
    facts: dict[ast.AST, ExpressionFact], invocation: SemanticInvocation,
    registry: ExtensionRegistryView, call_name: str,
) -> tuple[object, ...]:
    """Import recursively typed record leaves in their original source order."""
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

    return tuple(packed_items)


def _contextual_semantic_list_payload(
    expression: ast.expr,
    expected: TypeSpec,
    *,
    analyze: Callable[[ast.AST], ExpressionFact],
    facts: dict[ast.AST, ExpressionFact],
    invocation: SemanticInvocation,
    registry: ExtensionRegistryView,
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

    packed_items = _pack_contextual_semantic_list(
        expression, expected, analyze=analyze, facts=facts, invocation=invocation,
        registry=registry, call_name=call_name,
    )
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
    analyze: Callable[[ast.AST], ExpressionFact],
    facts: dict[ast.AST, ExpressionFact],
    call_result_shape: Callable[[CallResultSpec], SemanticResultShape],
    spec: ExtensionCallableSpec,
    semantic_return: TypeSpec,
    execution_form: ExtensionExecutionForm,
    extension_materialization,
):
    """Analyze one non-overloaded semantic-capable extension call without body persistence."""
    name = resolved.source_name
    if execution_form is ExtensionExecutionForm.SEMANTIC_ONLY:
        reject_unsupported_modifiers(name, modifiers)
    arguments, bound = _bind_semantic_arguments(cleaned_call, spec, environment, name, analyze)
    registry = environment.extension_registry
    if registry is None:
        raise InternalCompilerError("Internal error: semantic extension call has no immutable extension registry")
    invocation = SemanticInvocation(registry)

    _bind_semantic_invocation(bound, spec, environment, name, registry, invocation, analyze, facts)
    resolved_schema, semantic_payload = _invoke_and_pack_semantic(spec, bound, registry, invocation, semantic_return)
    return _semantic_call_fact(
        node, resolved, environment, arguments, spec, semantic_return, execution_form,
        resolved_schema, semantic_payload, call_result_shape, extension_materialization,
    )


def _bind_semantic_arguments(
    cleaned_call: ast.Call, spec: ExtensionCallableSpec, environment: SemanticEnvironment,
    name: str, analyze: Callable[[ast.AST], ExpressionFact],
) -> tuple[ExtensionArguments, inspect.BoundArguments]:
    """Prepare promotion requests, expand semantic lists and bind the declared signature."""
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
                cast(TypeSpec, payload.type_spec.item),  # LIST has an item contract.
                item,
                payload.dependencies,
            )
            normalized_args.append(child)

    arguments = replace(arguments, args=tuple(normalized_args))
    try:
        bound = bind_extension_candidate(spec, arguments, name)
    except TypeError as exc:
        raise CompileError(f"{name}() arguments do not match its declared extension signature") from exc

    return arguments, bound


@dataclass
class _SemanticInvocationBinder:
    """Own one invocation's dependency imports and per-occurrence acquisition services."""

    environment: SemanticEnvironment
    name: str
    registry: ExtensionRegistryView
    invocation: SemanticInvocation
    analyze: Callable[[ast.AST], ExpressionFact]
    facts: dict[ast.AST, ExpressionFact]
    effects: object | None

    def nf_operand(self, occurrence: ast.AST, parameter: ExtensionParameterSpec) -> object:
        """Resolve evaluation mode once, then bind a constant or persistent runtime reference."""
        type_spec = parameter.type_spec
        try:
            selection = resolve_argument_evaluation(occurrence, self.environment.const_eval_values, parameter.evaluation_mode)
        except ConstEvalUnavailable as exc:
            raise CompileError(f'{self.name}() argument must be available at compile time') from exc
        if isinstance(selection, CompileTimeSelection):
            actual_type = static_nf_type(selection.value, declared=type_spec)
            if not type_spec_accepts_nf(type_spec, actual_type):
                raise CompileError(f'{self.name}() argument type {actual_type} is not accepted by its extension contract')
            expected_type = select_declared_nf_type(type_spec, actual_type)
            return canonicalize_group_input_default(expected_type, selection.value)
        elif isinstance(selection, RuntimeRequired):
            fact = self.analyze(occurrence)
            actual_type = _require_runtime_type(fact, f'{self.name}() argument')
            if not type_spec_accepts_nf(type_spec, actual_type):
                raise CompileError(f'{self.name}() argument type {actual_type} is not accepted by its extension contract')
            source = ExtensionDependencySource(occurrence, actual_type)
            return self.invocation.runtime_ref_for_source(source)
        else:
            raise InternalCompilerError('Internal error: unsupported extension evaluation selection')

    def occurrence(self, occurrence: object, parameter: ExtensionParameterSpec) -> object:
        """Acquire one semantic argument under its declared public TypeSpec."""
        effects = self.effects
        type_spec = parameter.type_spec
        if isinstance(occurrence, PromotedArgument):
            declaration = occurrence.declaration
            binding = effects.allocate_promotion(occurrence.marker, parameter.name, declaration)
            source = ExtensionDependencySource(binding, declaration.typ)
            return self.invocation.runtime_ref_for_source(source)
        if occurrence is None:
            if type_spec.kind != 'NF_SET' or parameter.default is not None:
                raise InternalCompilerError('Internal error: semantic extension binding lost fixed parameter')
            # An omitted typed parameter has no semantic dependency or type.
            return None
        if isinstance(occurrence, ExtensionSemanticPayload):
            payload = occurrence
            if type_spec.kind not in {'RECORD', 'LIST'}:
                raise CompileError(f'{self.name}() caller-side * semantic item is incompatible with parameter contract')
            if not semantic_type_compatible(payload.type_spec, type_spec, self.registry):
                raise CompileError(f'{self.name}() caller-side * semantic item has incompatible declared type')
            return self.invocation.reconstruct_payload(payload)
        if not isinstance(occurrence, ast.AST):
            if parameter.type_spec.kind != 'NF_SET' or parameter.default_type is None:
                raise InternalCompilerError('Internal error: semantic extension default lost canonical NF contract')
            return occurrence
        if type_spec.kind == 'NF_SET':
            return self.nf_operand(occurrence, parameter)
        elif type_spec.kind == 'RECORD':
            fact = self.analyze(occurrence)
            payload = fact.semantic_payload
            if payload is None or not isinstance(fact.result_shape, ExtensionResultShape):
                raise CompileError(f'{self.name}() expects a package-defined semantic record')
            if not self.registry.is_nominal_subtype(fact.result_shape.type_id, cast(ExtensionTypeId, type_spec.record_type)):
                raise CompileError(f'{self.name}() semantic record argument has incompatible nominal type')
            return self.invocation.reconstruct_payload(payload)
        elif type_spec.kind == 'LIST':
            payload = _contextual_semantic_list_payload(
                occurrence, type_spec, analyze=self.analyze, facts=self.facts,
                invocation=self.invocation, registry=self.registry, call_name=self.name,
            )
            return self.invocation.reconstruct_payload(payload)
        else:
            raise InternalCompilerError('Internal error: unsupported public semantic extension parameter TypeSpec')


def _bind_semantic_invocation(
    bound: inspect.BoundArguments, spec: ExtensionCallableSpec, environment: SemanticEnvironment,
    name: str, registry: ExtensionRegistryView, invocation: SemanticInvocation,
    analyze: Callable[[ast.AST], ExpressionFact], facts: dict[ast.AST, ExpressionFact],
) -> None:
    """Acquire bound values in declaration order and populate the invocation."""
    binder = _SemanticInvocationBinder(environment, name, registry, invocation, analyze, facts, environment.root_input_effects)
    for parameter in spec.parameters:
        bound_value = (
            bound.arguments.get(parameter.name, ())
            if parameter.kind is inspect.Parameter.VAR_POSITIONAL
            else bound.arguments.get(parameter.name)
        )
        occurrences = tuple(bound_value) if parameter.kind is inspect.Parameter.VAR_POSITIONAL else (bound_value,)
        acquired_items: list[object] = []
        for occurrence in occurrences:
            acquired_items.append(binder.occurrence(occurrence, parameter))

        if parameter.kind is inspect.Parameter.VAR_POSITIONAL:
            bound.arguments[parameter.name] = tuple(acquired_items)
        else:
            bound.arguments[parameter.name] = acquired_items[0]


def _invoke_and_pack_semantic(
    spec: ExtensionCallableSpec, bound: inspect.BoundArguments, registry: ExtensionRegistryView,
    invocation: SemanticInvocation, semantic_return: TypeSpec,
) -> tuple[NFType | tuple[tuple[str, NFType], ...] | None, ExtensionSemanticPayload]:
    """Resolve dynamic results, invoke semantic code once and compact the packed payload."""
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
    return resolved_schema, semantic_payload


def _semantic_call_fact(
    node: ast.Call, resolved: ResolvedCallable, environment: SemanticEnvironment,
    arguments: ExtensionArguments, spec: ExtensionCallableSpec, semantic_return: TypeSpec,
    execution_form: ExtensionExecutionForm, resolved_schema: NFType | tuple[tuple[str, NFType], ...] | None,
    semantic_payload: ExtensionSemanticPayload, call_result_shape: Callable[[CallResultSpec], SemanticResultShape],
    extension_materialization,
) -> ExpressionFact:
    """Publish semantic-only or executable facts and the original bulk authorization."""
    effects = environment.root_input_effects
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


def _analyze_single_extension_call(
    node: ast.Call, cleaned_call: ast.Call, resolved: ResolvedCallable, modifiers: FunctionCallModifiers,
    environment: SemanticEnvironment, analyze: Callable[[ast.AST], ExpressionFact],
    facts: dict[ast.AST, ExpressionFact], call_result_shape: Callable[[CallResultSpec], SemanticResultShape],
    registry: ExtensionRegistryView, spec: ExtensionCallableSpec, semantic_return: TypeSpec | None,
) -> ExpressionFact:
    """Select the single declaration's execution form before binding or invoking it."""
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
            node, cleaned_call, resolved, environment, analyze, call_result_shape, physical,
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


def _analyze_extension_call(
    node: ast.Call,
    cleaned_call: ast.Call,
    resolved: ResolvedCallable,
    modifiers: FunctionCallModifiers,
    environment: SemanticEnvironment,
    analyze: Callable[[ast.AST], ExpressionFact],
    facts: dict[ast.AST, ExpressionFact],
    call_result_shape: Callable[[CallResultSpec], SemanticResultShape],
) -> ExpressionFact:
    """Dispatch backend-only or semantic-capable extension calls by normalized contract."""
    registry = environment.extension_registry
    if registry is None:
        raise InternalCompilerError("Internal error: extension call has no immutable extension registry")
    # ResolvedCallable validates EXTENSION targets at construction.
    callable_id = cast(ExtensionCallableId, resolved.target)
    family = registry.callable_specs(callable_id)
    semantic_return = registry.semantic_return_type(callable_id)
    if modifiers.unique_was_explicit:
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

    # The normalized registry publishes only nonempty callable families.
    assert family
    spec = family[0]
    return _analyze_single_extension_call(
        node, cleaned_call, resolved, modifiers, environment, analyze, facts, call_result_shape,
        registry, spec, semantic_return,
    )
