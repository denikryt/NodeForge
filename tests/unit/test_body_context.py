"""Validate the immutable body-lowering boundary and attempt-local dependencies."""

import ast
from dataclasses import FrozenInstanceError, replace

import pytest

from NodeForge.core.compiler_identities import BindingId, InputDeclarationId
from NodeForge.core.errors import InternalCompilerError
from NodeForge.extensions.registry import ExtensionRegistry
from NodeForge.core.nf_types import NFType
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


def test_body_lowerer_owns_one_attempt_and_borrows_services():
    """Separate attempts share only the supplied input records and service objects."""
    from NodeForge.semantic.builtin_registry import INPUT_DECLARATION_BUILTIN_NAMES
    from NodeForge.semantic.ir import IRFinalExpression, IRInputDeclaration

    stmts = ast.parse("x = input(1)\nx + n").body
    effect = CompileTimeBindExpression("n", ast.Constant(value=2))
    effects = CompileTimeEffects(before=((), (effect,)))
    registry = ExtensionRegistry.empty()
    callables = CallableEnvironment(INPUT_DECLARATION_BUILTIN_NAMES, {}, {})
    services = BodyServices(callable_environment=callables, extension_registry=registry)
    owner = BodyOwner(owner_scope="scope")
    entry = _entry()
    mode = BodyMode(allow_root_input=True)
    first, second = (
        lowerer.BodyLowerer(stmts, owner=owner, entry=entry, effects=effects,
                            services=services, mode=mode)
        for _ in range(2)
    )
    assert first.services is second.services is services
    assert first.services.callable_environment is callables
    assert first.services.extension_registry is registry
    assert first.state is not second.state
    assert first.compile_time is not second.compile_time
    assert first.identities is first.state.identities
    assert first.identities is first.input_effects.identities
    assert first.identities is not second.identities
    assert first.root_input_names is first.input_effects.labels
    assert first.root_input_names is not second.root_input_names
    assert first.group_context_cursor is not second.group_context_cursor
    assert first.extension_dependencies is not second.extension_dependencies

    result = first.run()
    assert isinstance(result.body.statements[0], IRInputDeclaration)
    assert isinstance(result.body.statements[-1], IRFinalExpression)
    assert result.final_compile_time.values["n"] == 2
    assert first.input_effects.authored
    assert not second.input_effects.authored
    assert not second.state.runtime_bindings
    assert not second.compile_time.values
    assert second.run() == result


def test_body_forks_copy_active_maps_and_share_nonrewinding_allocator():
    """Fork-local Object and array publications do not replace root mappings."""
    from NodeForge.semantic.values import (
        ObjectInfoState,
        ObjectSemanticId,
        ObjectSemanticSnapshot,
        StructuralArrayState,
    )

    binding = BindingId("scope", 4)
    attempt = lowerer.BodyLowerer(
        [], owner=BodyOwner(owner_scope="scope"),
        entry=_entry(runtime_bindings={"obj": RuntimeBindingSymbol(binding, NFType.OBJECT)}),
        effects=CompileTimeEffects(),
        services=BodyServices(callable_environment=CallableEnvironment(frozenset(), {}, {})),
        mode=BodyMode(),
    )
    root = attempt.state
    left, right = root.fork(), root.fork()
    assert left.identities is right.identities is root.identities
    assert left.panel_names is right.panel_names is root.panel_names
    assert left.panel_member_origins is right.panel_member_origins is root.panel_member_origins
    left.runtime_bindings.pop("obj")
    assert "obj" in root.runtime_bindings and "obj" in right.runtime_bindings
    assert left.identities.allocate_binding_id() == BindingId("scope", 5)
    assert right.identities.allocate_binding_id() == BindingId("scope", 6)
    initial_object = root.object_snapshot()
    assert initial_object.next_object_id == 1
    new_object = ObjectSemanticId(1)
    left.adopt_object_snapshot(ObjectSemanticSnapshot({}, {new_object: ObjectInfoState()}, 2))
    assert right.object_snapshot().next_object_id == 2
    assert new_object not in root.object_states and new_object not in right.object_states
    assert initial_object.next_object_id == 1
    root.adopt_object_snapshot(initial_object)
    assert root.object_snapshot().next_object_id == 2
    array_id = left.identities.allocate_array_id()
    left.array_states[array_id] = StructuralArrayState(())
    assert array_id not in root.array_states and array_id not in right.array_states
    assert right.identities.allocate_array_id().local_id == array_id.local_id + 1


def test_failed_ordinary_loop_restores_runtime_target_without_rewinding_ids():
    """A rejected loop body restores the incoming runtime identity and input origin."""
    from NodeForge.core.errors import CompileError

    binding = BindingId("scope", 4)
    origin = InputDeclarationId("scope", "target", 0)
    symbol = RuntimeBindingSymbol(binding, NFType.OBJECT)
    attempt = lowerer.BodyLowerer(
        ast.parse("for target in [1]:\n    bad = missing_name").body,
        owner=BodyOwner(owner_scope="scope"),
        entry=_entry(runtime_bindings={"target": symbol}, interface_input_origins={binding: origin}),
        effects=CompileTimeEffects(),
        services=BodyServices(callable_environment=CallableEnvironment(frozenset(), {}, {})),
        mode=BodyMode(),
    )
    original_objects = attempt.state.object_snapshot()
    with pytest.raises(CompileError, match="Unknown name: missing_name"):
        attempt.run()
    assert attempt.state.runtime_bindings == {"target": symbol}
    assert attempt.state.interface_input_origins == {binding: origin}
    assert attempt.state.object_snapshot() == original_objects
    assert attempt.identities.ordinary_reservations == {"target": binding}
    assert attempt.identities.next_local_id == 6
    assert not attempt.compile_time.contains("target")


def test_failed_ordinary_loop_restores_compile_time_alias():
    """Restoring a shadowed compile-time target preserves the exact mutable object."""
    from NodeForge.core.errors import CompileError

    shared = [1]
    attempt = lowerer.BodyLowerer(
        ast.parse("for target in [2]:\n    bad = missing_name").body,
        owner=BodyOwner(owner_scope="scope"),
        entry=_entry(compile_time=CompileTimeSnapshot({"target": shared, "alias": shared})),
        effects=CompileTimeEffects(),
        services=BodyServices(callable_environment=CallableEnvironment(frozenset(), {}, {})),
        mode=BodyMode(),
    )
    original = attempt.compile_time.get("target")
    with pytest.raises(CompileError, match="Unknown name: missing_name"):
        attempt.run()
    assert attempt.compile_time.get("target") is original
    assert attempt.compile_time.get("alias") is original
    assert original == [1]
    assert "target" not in attempt.identities.ordinary_reservations
    assert attempt.identities.next_local_id == 1


def test_failed_array_append_does_not_publish_planned_object_leaves_or_arrays():
    """Cycle rejection leaves the existing array and Object map intact after leaf planning."""
    from NodeForge.core.errors import CompileError

    binding = BindingId("scope", 0)
    attempt = lowerer.BodyLowerer(
        ast.parse("a = []\na.append([obj, a])").body,
        owner=BodyOwner(owner_scope="scope"),
        entry=_entry(runtime_bindings={"obj": RuntimeBindingSymbol(binding, NFType.OBJECT)}),
        effects=CompileTimeEffects(),
        services=BodyServices(callable_environment=CallableEnvironment(frozenset(), {}, {})),
        mode=BodyMode(),
    )
    objects = attempt.state.object_snapshot()
    with pytest.raises(CompileError, match="recursive structural arrays are not supported"):
        attempt.run()
    array_id = attempt.state.array_bindings["a"]
    assert set(attempt.state.array_states) == {array_id}
    assert attempt.state.array_states[array_id].items == ()
    assert attempt.state.object_snapshot() == objects
    # The rejected plan reserved IDs but never published its new leaf or array.
    assert attempt.identities.next_local_id == 2
    assert attempt.identities.next_array_id == 2


def test_failed_builder_extend_keeps_preexisting_pending_contribution():
    """Invalid array leaves cannot append a partial GeometryBuilder contribution."""
    from NodeForge.core.errors import CompileError
    from NodeForge.semantic.builtin_registry import IR_CAPABLE_BUILTIN_NAMES

    attempt = lowerer.BodyLowerer(
        ast.parse("builder = geometry_builder()\nbuilder.add(cube(1.0))\n"
                  "builder.extend([cube(2.0), 1.0])").body,
        owner=BodyOwner(owner_scope="scope"), entry=_entry(),
        effects=CompileTimeEffects(),
        services=BodyServices(callable_environment=CallableEnvironment(IR_CAPABLE_BUILTIN_NAMES, {}, {})),
        mode=BodyMode(),
    )
    with pytest.raises(CompileError, match="builder.extend"):
        attempt.run()
    builder = attempt.state.builder_states["builder"]
    assert builder.state_binding_id == BindingId("scope", 0)
    assert builder.pending_binding_ids == (BindingId("scope", 1),)
    assert not builder.has_current
    assert attempt.identities.next_local_id == 2


def test_block_cursor_keeps_emission_and_frontend_clear_local():
    """A nested block has its own statement sink and does not clear its parent's output decision."""
    from NodeForge.semantic.body.statements import _BlockCursor

    attempt = lowerer.BodyLowerer(
        [], owner=BodyOwner(owner_scope="scope"), entry=_entry(),
        effects=CompileTimeEffects(),
        services=BodyServices(callable_environment=CallableEnvironment(frozenset(), {}, {})),
        mode=BodyMode(),
    )
    attempt.state.clear_auto_final_output = True
    root = _BlockCursor(attempt.state, attempt.compile_time, None, None, (), None, True)
    child = _BlockCursor(root.active.fork(), root.active_compile_time.fork(), None, None, (), None, False)
    statement = _lower("1 + 2").body.statements[0]
    child.emit_many(())
    assert child.active.clear_auto_final_output
    child.emit(statement)
    assert child.statements == [statement]
    assert not child.active.clear_auto_final_output
    assert root.statements == []
    assert root.active.clear_auto_final_output
    assert child.active.identities is root.active.identities
    root.emit_many(child.statements)
    assert root.statements == [statement]
    assert not root.active.clear_auto_final_output
