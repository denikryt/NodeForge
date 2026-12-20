"""Validate the immutable body-lowering boundary and attempt-local dependencies."""

import ast
from dataclasses import FrozenInstanceError, replace

import pytest

from NodeForge.compiler_identities import BindingId, InputDeclarationId
from NodeForge.errors import InternalCompilerError
from NodeForge.extensions.registry import ExtensionRegistry
from NodeForge.nf_types import NFType
from NodeForge.semantic.body import (
    BodyEntryState, BodyMode, BodyOwner, BodyServices, CompileTimeEffects, lower_basic_body,
)
from NodeForge.semantic.body import lowerer
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.residualization import CompileTimeBindExpression
from NodeForge.semantic.runtime_bindings import RuntimeBindingSymbol


def _entry(**overrides):
    """Construct an empty entry with optional explicit state."""
    return BodyEntryState(**({"runtime_bindings": {}, "compile_time": CompileTimeSnapshot({}),
                              "reserved_name_labels": {}} | overrides))


def _lower(source="", *, entry=None, effects=None, registry=None):
    """Exercise the actual lowering boundary with only the necessary services."""
    return lower_basic_body(
        ast.parse(source).body,
        owner=BodyOwner(owner_scope="scope"),
        entry=entry or _entry(),
        effects=effects or CompileTimeEffects(),
        services=BodyServices(callable_environment=CallableEnvironment(frozenset(), {}, {}),
                              extension_registry=registry),
        mode=BodyMode(),
    )


def test_context_defaults_and_detachment():
    """Caller-owned containers cannot subsequently modify the input records."""
    binding = BindingId("scope", 0)
    symbol = RuntimeBindingSymbol(binding, NFType.INT)
    bindings = {"x": symbol}
    labels = {"reserved": "function"}
    origins = {binding: InputDeclarationId("scope", "x", 0)}
    names = {"x"}
    aliases = {"alias"}
    entry = _entry(runtime_bindings=bindings, reserved_name_labels=labels,
                   interface_input_origins=origins, lexical_owned_names=names,
                   lexical_callable_aliases=aliases)
    for container in (bindings, labels, origins, names, aliases):
        container.clear()
    assert dict(entry.runtime_bindings) == {"x": symbol}
    assert dict(entry.reserved_name_labels) == {"reserved": "function"}
    assert dict(entry.interface_input_origins) == {binding: InputDeclarationId("scope", "x", 0)}
    assert entry.lexical_owned_names == frozenset({"x"})
    assert entry.lexical_callable_aliases == frozenset({"alias"})
    with pytest.raises(TypeError):
        entry.runtime_bindings["other"] = symbol
    effect = CompileTimeBindExpression("n", ast.Constant(value=1))
    before, trailing = [[effect]], [effect]
    effects = CompileTimeEffects(before=before, trailing=trailing)
    before[0].clear()
    before.clear()
    trailing.clear()
    assert effects.before == ((effect,),)
    assert effects.trailing == (effect,)
    owner, mode = BodyOwner(owner_scope="scope"), BodyMode()
    callables = CallableEnvironment(frozenset(), {}, {})
    services = BodyServices(callable_environment=callables)
    assert owner.helper_namespace == "Group"
    assert owner.declaration_owner is owner.physical_owner_scope is owner.source_definition_owner is owner.root_source is None
    assert not (mode.geometry_mode or mode.allow_root_input or mode.allow_root_output)
    assert mode.runtime_role is mode.terminal_return_shape is None
    assert services.callable_environment is callables
    assert services.extension_registry is services.source_callable_session is None
    assert CompileTimeEffects().before == CompileTimeEffects().trailing == ()
    for record, field, value in ((owner, "owner_scope", "other"), (entry, "compile_time", None),
                                 (effects, "before", ()), (services, "extension_registry", None),
                                 (mode, "geometry_mode", True)):
        with pytest.raises(FrozenInstanceError):
            setattr(record, field, value)
    assert _lower().extension_dependencies == ()


def test_entry_rejects_invalid_local_state():
    """Local identity, provenance and snapshot checks preserve their error contracts."""
    binding = BindingId("scope", 0)
    symbol = RuntimeBindingSymbol(binding, NFType.INT)
    with pytest.raises(InternalCompilerError, match="duplicate body-entry BindingId"):
        _entry(runtime_bindings={"a": symbol, "b": symbol})
    with pytest.raises(InternalCompilerError, match="provenance references a non-entry binding"):
        _entry(runtime_bindings={"a": symbol}, interface_input_origins={BindingId("scope", 1): binding})
    with pytest.raises(TypeError, match="provenance must use InterfaceInputOrigin identities"):
        _entry(runtime_bindings={"a": symbol}, interface_input_origins={binding: "invalid"})
    with pytest.raises(TypeError, match="initial_compile_time must be a CompileTimeSnapshot"):
        _entry(compile_time={})


def test_lowering_checks_cross_context_invariants():
    """Owner and statement alignment remain lowering-time validations."""
    with pytest.raises(InternalCompilerError, match="body runtime binding owner scope mismatch"):
        _lower(entry=_entry(runtime_bindings={"x": RuntimeBindingSymbol(BindingId("other", 0), NFType.INT)}))
    with pytest.raises(InternalCompilerError, match="compile-time effect/source alignment mismatch"):
        _lower(effects=CompileTimeEffects(before=((),)))


def test_extension_dependencies_are_sorted_unique_and_attempt_local(monkeypatch):
    """Repeated owners deduplicate; conflicting fingerprints do not leak to later attempts."""
    registry = ExtensionRegistry.empty()
    owners = frozenset({("package", "z"), ("package", "a")})
    original = lowerer.analyze_expression

    def analyze(*args, **kwargs):
        """Expose multiple admitted-owner observations without changing expression facts."""
        return replace(original(*args, **kwargs), used_extension_owners=owners)

    fingerprints = {owner: owner[-1] for owner in owners}
    calls = []

    def fingerprint(owner):
        """Track repeated observations of the same owner."""
        calls.append(owner)
        return fingerprints[owner]

    monkeypatch.setattr(lowerer, "analyze_expression", analyze)
    monkeypatch.setattr(registry, "owner_fingerprint", fingerprint)
    source = "x = 1\nx + 2"
    result = _lower(source, registry=registry)
    assert result.extension_dependencies == ((("package", "a"), "a"), (("package", "z"), "z"))
    assert all(calls.count(owner) > 1 for owner in owners)

    def conflicting(owner):
        """Simulate an inconsistent owner fingerprint within one attempt."""
        calls.append(owner)
        return str(len(calls))

    monkeypatch.setattr(registry, "owner_fingerprint", conflicting)
    with pytest.raises(InternalCompilerError, match="one extension owner produced conflicting fingerprints"):
        _lower(source, registry=registry)
    monkeypatch.setattr(registry, "owner_fingerprint", fingerprint)
    assert _lower(source, registry=registry).extension_dependencies == result.extension_dependencies
