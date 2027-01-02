"""Expression Object state must preserve identity and detach accepted snapshots."""

import pytest

from NodeForge.core.compiler_identities import BindingId
from NodeForge.core.errors import InternalCompilerError
from NodeForge.semantic.object_semantics import ObjectSemanticRegistry
from NodeForge.semantic.values import ObjectInfoState, ObjectSemanticId, ObjectSemanticSnapshot

pytestmark = pytest.mark.unit


def test_registry_preserves_aliases_and_allocates_from_body_watermark():
    first, alias = BindingId("body", 0), BindingId("body", 1)
    original_id = ObjectSemanticId(3)
    original = ObjectSemanticSnapshot(
        {first: original_id, alias: original_id}, {original_id: ObjectInfoState()}, 10,
    )
    registry = ObjectSemanticRegistry(original)

    assert registry.object_id_for_binding(first) == registry.object_id_for_binding(alias) == original_id
    assert registry.object_id_for_binding(BindingId("body", 2)) is None
    assert registry.get_state(ObjectSemanticId(9)) is None
    with pytest.raises(TypeError):
        registry.object_ids_by_binding[first] = ObjectSemanticId(9)

    allocated = registry.allocate()
    assert allocated == ObjectSemanticId(10)
    assert registry.get_state(allocated) == ObjectInfoState()
    configured = ObjectInfoState(transform_space="RELATIVE", as_instance=False)
    registry.update_state(original_id, configured)
    accepted = registry.snapshot()
    assert accepted.object_ids_by_binding == original.object_ids_by_binding
    assert accepted.states[original_id] == configured
    assert accepted.next_object_id == 11

    registry.update_state(original_id, ObjectInfoState(resolved=True))
    assert registry.allocate() == ObjectSemanticId(11)
    later = registry.snapshot()
    assert later.next_object_id == 12
    assert later.states[original_id] == ObjectInfoState(resolved=True)
    assert accepted.states[original_id] == configured
    assert accepted.next_object_id == 11
    assert ObjectSemanticId(11) not in accepted.states
    assert original.states == {original_id: ObjectInfoState()}
    assert original.next_object_id == 10


def test_registry_cannot_update_an_unallocated_identity():
    original = ObjectSemanticSnapshot({}, {}, 4)
    registry = ObjectSemanticRegistry(original)

    with pytest.raises(InternalCompilerError, match="unknown ObjectSemanticId"):
        registry.update_state(ObjectSemanticId(4), ObjectInfoState(resolved=True))

    assert registry.snapshot() == original
    assert registry.allocate() == ObjectSemanticId(4)
