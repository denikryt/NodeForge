"""Shared low-level semantic-body fixture using real terminal return contracts."""

import ast

from NodeForge.semantic.body import BodyOwner, BodyEntryState, CompileTimeEffects, BodyServices, BodyMode, lower_basic_body
from NodeForge.semantic.source_callables import analyze_local_return_shape


def lower_test_body(statements, **kwargs):
    """Pass the ordinary function return shape when a fixture ends in return."""
    if statements and isinstance(statements[-1], ast.Return):
        fn = ast.FunctionDef(name="fixture", args=ast.arguments(posonlyargs=[], args=[], kwonlyargs=[],
                            kw_defaults=[], defaults=[]), body=list(statements), decorator_list=[])
        kwargs["terminal_return_shape"] = analyze_local_return_shape(fn)
    kwargs["allow_root_input"] = True
    return lower_body_fixture(statements, **kwargs)


def lower_body_fixture(
    stmts,
    *,
    initial_runtime_bindings,
    initial_compile_time,
    reserved_name_labels,
    callable_environment,
    owner_scope: str,
    declaration_owner: str | None = None,
    physical_owner_scope: str | None = None,
    geometry_mode: bool = False,
    initial_interface_input_origins=None,
    compile_time_effects_before=(),
    trailing_compile_time_effects=(),
    source_callable_session=None,
    source_definition_owner: str | None = None,
    helper_namespace: str = "Group",
    extension_registry=None,
    terminal_return_shape=None,
    runtime_role=None,
    lexical_owned_names=frozenset(),
    lexical_callable_aliases=frozenset(),
    allow_root_output=False,
    allow_root_input=False,
    root_source: str | None = None,
):
    """Build the production input contexts for low-level body fixtures."""
    return lower_basic_body(
        stmts,
        owner=BodyOwner(
            owner_scope=owner_scope,
            declaration_owner=declaration_owner,
            physical_owner_scope=physical_owner_scope,
            source_definition_owner=source_definition_owner,
            root_source=root_source,
            helper_namespace=helper_namespace,
        ),
        entry=BodyEntryState(
            runtime_bindings=initial_runtime_bindings,
            compile_time=initial_compile_time,
            reserved_name_labels=reserved_name_labels,
            interface_input_origins=initial_interface_input_origins or {},
            lexical_owned_names=lexical_owned_names,
            lexical_callable_aliases=lexical_callable_aliases,
        ),
        effects=CompileTimeEffects(
            before=compile_time_effects_before,
            trailing=trailing_compile_time_effects,
        ),
        services=BodyServices(
            callable_environment=callable_environment,
            source_callable_session=source_callable_session,
            extension_registry=extension_registry,
        ),
        mode=BodyMode(
            geometry_mode=geometry_mode,
            allow_root_input=allow_root_input,
            allow_root_output=allow_root_output,
            runtime_role=runtime_role,
            terminal_return_shape=terminal_return_shape,
        ),
    )
