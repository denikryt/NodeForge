"""Immutable expression-analysis records and shared result-shape helpers."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from ..core.compiler_identities import BindingId
from ..core.errors import CompileError, InternalCompilerError
from ..core.extension_contracts import TypeSpec
from .extension_semantics import ExtensionSemanticPayload
from ..core.extension_values import ExtensionValue
from ..core.nf_types import NFType
from .call_resolution import AnalyzedCall, CallableEnvironment
from ..core.class_types import ClassLayout, RuntimeType
from .group_context import GroupContextSlot
from .runtime_bindings import RuntimeBindingSymbol
from .services import ExtensionRegistryView
from .values import (
    ArrayResultShape,
    ExtensionResultShape,
    NamedOutputsResultShape,
    ObjectInfoState,
    ObjectSemanticSnapshot,
    RuntimeResultShape,
    SemanticResultShape,
    StructuralArrayId,
    StructuralArraySnapshot,
    StructuralBindingSymbol,
    TupleResultShape,
)


@dataclass(frozen=True)
class SemanticConstant:
    """Detached immutable runtime-materializable view of one compile-time value."""

    kind: str
    typ: NFType | None = None
    value: object | None = None
    items: tuple["SemanticConstant", ...] = ()

    def __post_init__(self) -> None:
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
    extension_registry: ExtensionRegistryView | None = None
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

    def __post_init__(self) -> None:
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
    extension_registry: ExtensionRegistryView | None = None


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


def _require_runtime_type(fact: ExpressionFact, context: str) -> RuntimeType:
    """Return a runtime type or reject a structural result in *context*."""
    return _require_runtime_shape(fact, context).typ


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
