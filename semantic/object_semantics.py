"""Expression-local Object identity and configuration state."""

from types import MappingProxyType
from typing import Mapping

from ..core.compiler_identities import BindingId
from ..core.errors import InternalCompilerError
from .values import ObjectInfoState, ObjectSemanticId, ObjectSemanticSnapshot


class ObjectSemanticRegistry:
    """Own a working copy of one body-provided Object semantic snapshot."""

    def __init__(self, snapshot: ObjectSemanticSnapshot) -> None:
        """Copy the body state without mutating its maps or allocator."""
        self._object_ids_by_binding = MappingProxyType(dict(snapshot.object_ids_by_binding))
        self._states = dict(snapshot.states)
        self._next_object_id = snapshot.next_object_id

    @property
    def object_ids_by_binding(self) -> Mapping[BindingId, ObjectSemanticId]:
        """Expose binding provenance for structural shape reconstruction."""
        return self._object_ids_by_binding

    def object_id_for_binding(self, binding_id: BindingId) -> ObjectSemanticId | None:
        """Look up the existing identity of a runtime binding."""
        return self._object_ids_by_binding.get(binding_id)

    def allocate(self) -> ObjectSemanticId:
        """Issue the next identity with its default Object Info state."""
        object_id = ObjectSemanticId(self._next_object_id)
        self._next_object_id += 1
        self._states[object_id] = ObjectInfoState()
        return object_id

    def get_state(self, object_id: ObjectSemanticId) -> ObjectInfoState | None:
        """Look up the configuration of an existing Object identity."""
        return self._states.get(object_id)

    def update_state(self, object_id: ObjectSemanticId, state: ObjectInfoState) -> None:
        """Replace the configuration without changing identity or allocation order."""
        if object_id not in self._states:
            raise InternalCompilerError("Internal error: cannot update an unknown ObjectSemanticId")
        self._states[object_id] = state

    def snapshot(self) -> ObjectSemanticSnapshot:
        """Return detached immutable state for the body to adopt if accepted."""
        return ObjectSemanticSnapshot(self._object_ids_by_binding, self._states, self._next_object_id)
