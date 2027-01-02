"""Shared body environments and ordered CT handoff using the canonical body adapter."""

import ast
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.core.compiler_identities import BindingId
from NodeForge.core.nf_types import NFType
from NodeForge.semantic.runtime_bindings import RuntimeBindingSymbol
from NodeForge.tests.unit.body_fixture import lower_test_body as lower_basic_body


def _callables(**overrides):
    """Build a detached callable environment with explicit namespace overrides."""
    data = dict(
        callable_builtins=frozenset(IR_CAPABLE_BUILTIN_NAMES),
        local_functions={},
        imported_functions={},
    )
    data.update(overrides)
    return CallableEnvironment(**data)


def _stmts(source):
    """Parse source into its original statement nodes."""
    return ast.parse(source, mode="exec").body


def _lower(
    source, *, bindings=None, constants=None, reserved=None, callables=None,
    geometry_mode=False, input_origins=None,
):
    """Lower one body through the canonical production-context test adapter."""
    return lower_basic_body(
        _stmts(source),
        initial_runtime_bindings=bindings or {},
        initial_compile_time=CompileTimeSnapshot(constants or {}),
        reserved_name_labels=reserved or {},
        callable_environment=callables or _callables(),
        owner_scope="scope",
        geometry_mode=geometry_mode,
        initial_interface_input_origins=input_origins or {},
    )


def _preprocessed_lower(source, *, bindings=None, callables=None):
    """Lower source through the real ordered preprocessing handoff."""
    from NodeForge.semantic.residualization import _preprocess_compile_time

    preprocessed = _preprocess_compile_time(_stmts(source))
    result = lower_basic_body(
        list(preprocessed.statements),
        initial_runtime_bindings=bindings or {},
        initial_compile_time=preprocessed.initial_compile_time,
        reserved_name_labels={},
        callable_environment=callables or _callables(),
        owner_scope="scope",
        compile_time_effects_before=preprocessed.effects_before,
        trailing_compile_time_effects=preprocessed.trailing_effects,
    )
    return preprocessed, result


def _binding(name, local_id, typ=NFType.FLOAT):
    """Create a named runtime slot with deterministic owner-local identity."""
    return name, RuntimeBindingSymbol(BindingId("scope", local_id), typ)
