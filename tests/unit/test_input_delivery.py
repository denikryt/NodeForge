"""Pure Python contracts for deferred constant payloads and identity."""

import pytest

from NodeForge.blender.values import ConstantPayload, DeferredConstant, Value
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType


def test_deferred_payload_canonicalizes_numeric_and_vector_data():
    """Canonicalization preserves NFType and makes composites immutable."""
    scalar = DeferredConstant(NFType.FLOAT, 1.25)
    vector = DeferredConstant(NFType.VECTOR, (1, 2.5, -3))
    assert scalar.value == 1.25 and scalar.typ is NFType.FLOAT
    assert vector.value == (1.0, 2.5, -3.0)
    assert isinstance(vector.value, tuple)
    assert scalar._materialized is None and vector._owner_group is None
    assert vector is not DeferredConstant(NFType.VECTOR, vector.value)


@pytest.mark.parametrize("typ,value", [
    (NFType.BOOL, 1),
    (NFType.INT, 1.5),
    (NFType.VECTOR, (0.0, 1.0)),
    (NFType.COLOR, (-1.0, 0.0, 0.0, 1.0)),
    (NFType.ROTATION, (0.0, False, 0.0)),
    (NFType.GEOMETRY, "not a geometry"),
])
def test_invalid_deferred_payload_is_rejected_at_creation(typ, value):
    """Invalid typed values never reach a Blender node or a downstream consumer."""
    with pytest.raises(CompileError):
        ConstantPayload(typ, value)


def test_deferred_group_owner_is_pinned_and_never_crosses_trees():
    """Deferred constants may be shared within one tree but never reused across owners."""
    constant = DeferredConstant(NFType.INT, 7)
    tree_a, tree_b = object(), object()
    constant.bind_group(tree_a)
    constant.bind_group(tree_a)
    with pytest.raises(CompileError, match="cross physical node-tree"):
        constant.bind_group(tree_b)


def test_absent_binding_copy_is_independent_and_tree_local():
    """Independent binding copies share only tree-local intent, not identity/cache."""
    from NodeForge.blender.values import AbsentOperand
    from NodeForge.blender.input_delivery import require_output
    tree = object()
    a = AbsentOperand(NFType.INT, tree, {})
    b = a.copy(NFType.FLOAT)
    assert a is not b and b.typ is NFType.FLOAT and b.input_intents is a.input_intents
    with pytest.raises(CompileError, match="cross physical"):
        b.bind_group(object())
    with pytest.raises(CompileError, match="real physical output"):
        require_output(tree, a)


def test_materialize_if_present_preserves_absence_without_a_producer():
    """Absence is transported unchanged rather than allocated or consumed."""
    from NodeForge.blender.input_delivery import materialize_if_present
    from NodeForge.blender.values import AbsentOperand

    tree = object()
    absent = AbsentOperand(NFType.INT, tree, {})
    assert materialize_if_present(tree, absent) is absent
    assert absent.input_intents == {}


def test_materialize_if_present_keeps_required_output_contract(monkeypatch):
    """Present operands delegate to the strict output boundary with its options."""
    from NodeForge.blender import input_delivery

    tree = object()
    constant = DeferredConstant(NFType.INT, 7)
    result = Value(object(), NFType.INT)

    def required(group, operand, *, context, allow_native_conversion):
        assert group is tree and operand is constant
        assert context == "Group Output" and allow_native_conversion is True
        return result

    monkeypatch.setattr(input_delivery, "require_output", required)
    assert input_delivery.materialize_if_present(
        tree, constant, context="Group Output", allow_native_conversion=True,
    ) is result


def test_materialize_if_present_rejects_untyped_none():
    """Python None must not acquire the meaning of typed absence."""
    from NodeForge.blender.input_delivery import materialize_if_present

    with pytest.raises(CompileError, match="expected a typed backend operand"):
        materialize_if_present(object(), None)
