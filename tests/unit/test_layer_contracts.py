"""Regression checks for shared contract ownership and public type identity."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.core.value_defaults import canonicalize_group_input_default


def test_public_type_and_value_contracts_share_canonical_definitions():
    """Physical and semantic callers use the same public type and validation objects."""
    from NodeForge import EvaluationMode, nf_types, result_keys
    from NodeForge.core import evaluation_modes, nf_types as types, result_keys as keys
    from NodeForge.core import value_defaults
    from NodeForge.semantic import callable_contracts, compile_time, numeric_semantics

    assert nf_types.NFType is types.NFType
    assert nf_types.NUMERIC_NF_TYPES is types.NUMERIC_NF_TYPES
    assert nf_types.serialize_nf_type is types.serialize_nf_type
    assert nf_types.deserialize_nf_type is types.deserialize_nf_type
    assert result_keys.validate_named_result_key is keys.validate_named_result_key
    assert result_keys.is_exact_attribute_key is keys.is_exact_attribute_key
    assert EvaluationMode is evaluation_modes.EvaluationMode
    assert compile_time.ConstVector is value_defaults.ConstVector
    assert numeric_semantics.normalize_float_constant is value_defaults.normalize_float_constant
    assert callable_contracts.canonicalize_group_input_default is canonicalize_group_input_default


def test_core_imports_without_blender_or_numpy():
    """Import the relocated contracts in a fresh ordinary Python process."""
    root = Path(__file__).resolve().parents[2]
    code = """
import sys
from NodeForge.core import class_types, compiler_identities, errors, value_defaults
from NodeForge import nf_types
assert nf_types.NFType is value_defaults.NFType
assert 'bpy' not in sys.modules
assert 'numpy' not in sys.modules
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


def test_shared_default_normalization_preserves_binary32_and_carriers():
    """Detached defaults keep exact scalar and vector normalization."""
    assert canonicalize_group_input_default(NFType.FLOAT, 0.1) == 0.10000000149011612
    assert canonicalize_group_input_default(NFType.VECTOR, [1, 2, 3]) == (1.0, 2.0, 3.0)
    assert canonicalize_group_input_default(NFType.INT, -2147483648) == -2147483648


@pytest.mark.parametrize(
    ("typ", "value", "message"),
    [
        (NFType.INT, True, "signed 32-bit range"),
        (NFType.FLOAT, float("inf"), "finite and binary32-representable"),
        (NFType.COLOR, (1, 0, -1, 1), "component 2 must be finite and nonnegative"),
    ],
)
def test_shared_default_normalization_rejects_invalid_inputs(typ, value, message):
    """Relocated definitions retain the exact failure boundary."""
    with pytest.raises(CompileError, match=message):
        canonicalize_group_input_default(typ, value)
