"""Root identities, forkable body state and analyzed expression handoff."""

from __future__ import annotations

from dataclasses import dataclass, field

from ...core.compiler_identities import (
    BindingId,
    CallSiteId,
    ExtensionCallSiteId,
    FunctionId,
    InputDeclarationId,
    InterfaceInputOrigin,
)
from ...core.extension_contracts import ExtensionCallableId
from ..extension_semantics import ExtensionSemanticPayload
from ..geometry_builder import GeometryBuilderState
from ..ir import IRProgram
from ..runtime_bindings import RuntimeBindingSymbol
from ..values import (
    ObjectInfoState, ObjectSemanticId, ObjectSemanticSnapshot,
    StructuralArrayId, StructuralArraySnapshot, StructuralArrayState, StructuralBindingSymbol,
)


@dataclass
class _BodyIdentityAllocator:
    """Own non-rewinding identities shared by all semantic forks in one root body."""

    owner_scope: str
    declaration_owner: str
    next_local_id: int
    ordinary_reservations: dict[str, BindingId]
    structural_reservations: dict[tuple[str, tuple[str, int | str]], BindingId]
    input_declaration_ordinals: dict[str, int]
    call_occurrence_ordinals: dict[FunctionId, int]
    physical_owner_scope: str = ""
    extension_occurrence_ordinals: dict[ExtensionCallableId, int] = field(default_factory=dict)
    next_object_id: int = 0
    next_array_id: int = 0

    def allocate_binding_id(self) -> BindingId:
        """Allocate one monotonic body-local BindingId."""
        binding_id = BindingId(self.owner_scope, self.next_local_id)
        self.next_local_id += 1
        return binding_id

    def reserve_ordinary(self, name: str) -> BindingId:
        """Return the stable body-local slot reserved for one source name."""
        binding_id = self.ordinary_reservations.get(name)
        if binding_id is None:
            binding_id = self.allocate_binding_id()
            self.ordinary_reservations[name] = binding_id
        return binding_id

    def reserve_structural(self, name: str, projection_key: tuple[str, int | str]) -> BindingId:
        """Return the stable body-local slot for one fixed structural leaf."""
        key = (name, projection_key)
        binding_id = self.structural_reservations.get(key)
        if binding_id is None:
            binding_id = self.allocate_binding_id()
            self.structural_reservations[key] = binding_id
        return binding_id

    def allocate_input_declaration_id(self, target_name: str) -> InputDeclarationId:
        """Allocate one durable declaration identity without branch-local rewind."""
        ordinal = self.input_declaration_ordinals.get(target_name, 0)
        self.input_declaration_ordinals[target_name] = ordinal + 1
        return InputDeclarationId(self.declaration_owner, target_name, ordinal)

    @staticmethod
    def _next_occurrence[T: (FunctionId, ExtensionCallableId)](occurrences: dict[T, int], callee: T) -> int:
        """Advance one shared, non-rewinding source or extension occurrence counter."""
        ordinal = occurrences.get(callee, 0)
        occurrences[callee] = ordinal + 1
        return ordinal

    def allocate_extension_call_site_id(self, callee: ExtensionCallableId) -> ExtensionCallSiteId:
        """Allocate a physical occurrence across all structured-body forks."""
        if not isinstance(callee, ExtensionCallableId):
            raise TypeError("extension callee must be an ExtensionCallableId")
        return ExtensionCallSiteId(
            self.physical_owner_scope or self.owner_scope,
            callee, self._next_occurrence(self.extension_occurrence_ordinals, callee),
        )

    def allocate_call_site_id(self, callee: FunctionId) -> CallSiteId:
        """Allocate one monotonic owner-scoped source-call occurrence identity."""
        if not isinstance(callee, FunctionId):
            raise TypeError("callee must be a FunctionId")
        return CallSiteId(self.owner_scope, callee,
                          self._next_occurrence(self.call_occurrence_ordinals, callee))

    def allocate_object_id(self) -> ObjectSemanticId:
        """Allocate one monotonic Object semantic identity."""
        object_id = ObjectSemanticId(self.next_object_id)
        self.next_object_id += 1
        return object_id

    def allocate_array_id(self) -> StructuralArrayId:
        """Allocate one monotonic body-local structural-array identity."""
        array_id = StructuralArrayId(self.next_array_id)
        self.next_array_id += 1
        return array_id


@dataclass(kw_only=True)
class _BodySemanticState:
    """Store forkable active frontend state for one structured body point."""

    runtime_bindings: dict[str, RuntimeBindingSymbol]
    structural_bindings: dict[str, StructuralBindingSymbol]
    array_bindings: dict[str, StructuralArrayId]
    array_states: dict[StructuralArrayId, StructuralArrayState]
    builder_states: dict[str, GeometryBuilderState]
    extension_bindings: dict[str, ExtensionSemanticPayload]
    object_ids_by_binding: dict[BindingId, ObjectSemanticId]
    object_states: dict[ObjectSemanticId, ObjectInfoState]
    interface_input_origins: dict[BindingId, InterfaceInputOrigin]
    panel_member_origins: dict[InterfaceInputOrigin, str]
    panel_names: set[str]
    identities: _BodyIdentityAllocator
    changed_runtime_ids: set[BindingId]
    explicitly_assigned_runtime_ids: set[BindingId]
    lexical_iteration_ids: set[BindingId]
    clear_auto_final_output: bool

    def fork(self) -> "_BodySemanticState":
        """Copy active state while retaining the shared non-rewinding allocator."""
        return _BodySemanticState(
            runtime_bindings=dict(self.runtime_bindings),
            structural_bindings=dict(self.structural_bindings),
            array_bindings=dict(self.array_bindings),
            array_states=dict(self.array_states),
            builder_states=dict(self.builder_states),
            extension_bindings=dict(self.extension_bindings),
            object_ids_by_binding=dict(self.object_ids_by_binding),
            object_states=dict(self.object_states),
            interface_input_origins=dict(self.interface_input_origins),
            # panel declarations are root-only; branch states share the attempt-owned
            # membership/name registries instead of forking semantic panel ownership.
            panel_member_origins=self.panel_member_origins,
            panel_names=self.panel_names,
            identities=self.identities,
            changed_runtime_ids=set(),
            explicitly_assigned_runtime_ids=set(),
            lexical_iteration_ids=set(self.lexical_iteration_ids),
            clear_auto_final_output=self.clear_auto_final_output,
        )


    def array_snapshot(self) -> StructuralArraySnapshot:
        """Build one detached expression-facing structural-array snapshot."""
        return StructuralArraySnapshot(self.array_bindings, self.array_states)

    def object_snapshot(self) -> ObjectSemanticSnapshot:
        """Build an expression snapshot from active mappings and the root watermark."""
        return ObjectSemanticSnapshot(
            self.object_ids_by_binding,
            self.object_states,
            self.identities.next_object_id,
        )

    def adopt_object_snapshot(self, snapshot: ObjectSemanticSnapshot) -> None:
        """Adopt branch-local mappings and advance the shared Object identity watermark."""
        self.object_ids_by_binding = dict(snapshot.object_ids_by_binding)
        self.object_states = dict(snapshot.states)
        self.identities.next_object_id = max(self.identities.next_object_id, snapshot.next_object_id)


@dataclass(frozen=True)
class _AnalyzedBodyExpression:
    """Carry one analyzed body expression as either executable IR or frontend semantic state."""

    program: IRProgram | None
    result_shape: object
    object_semantics: ObjectSemanticSnapshot
    analysis: object | None = None
    semantic_payload: ExtensionSemanticPayload | None = None
    root_input_effects: object | None = None

    def __post_init__(self) -> None:
        """Require exactly one root representation: executable IR or package semantic payload."""
        has_program = self.program is not None
        has_payload = self.semantic_payload is not None
        if has_program == has_payload:
            raise ValueError("body expression requires exactly one of program or semantic_payload")
