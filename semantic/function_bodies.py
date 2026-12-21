"""Compile FunctionDef bodies directly from AST to typed nested-group IR.

This is the function-body counterpart to unified module declaration collection.
It consumes original AST nodes, not generated ``input_*`` / ``output()`` source.
"""

from __future__ import annotations

import ast
from .services import SourceEnvironment
from typing import Mapping

from ..core.compiler_identities import GroupCompilationIdentity
from ..core.errors import CompileError
from .call_resolution import CallableEnvironment
from .callable_contracts import GroupInterfaceContract, GroupOutputContract
from ..core.class_types import source_argument_type_matches
from .compile_time import CompileTimeSnapshot, detached_compile_time_mapping
from .source_definition_contract import validate_source_definition_contract
from .ir import IRBody
from .parsing import normalized_statements
from .source_modules import collect_source_definition_aliases
from .source_bindings import collect_function_lexical_inventory
from .residualization import _preprocess_compile_time
from .runtime_bindings import RuntimeBindingSymbol
from .body import BodyOwner, BodyEntryState, CompileTimeEffects, BodyServices, BodyMode, lower_basic_body


def compile_function_definition(
    fn: ast.FunctionDef,
    *,
    compilation_identity: GroupCompilationIdentity,
    callable_environment: CallableEnvironment,
    resolved_environment: SourceEnvironment,
    compile_time_values: Mapping[str, object] | None = None,
    source_callable_session=None,
    helper_namespace: str = "Function",
    runtime_role=None, self_type=None,
):
    """Compile one nested function body without synthesizing textual DSL.

    Parameters enter the semantic engine as typed runtime bindings. Their
    physical sockets are emitted from the same IRInputDeclaration objects as
    the signature contract. A terminal return publishes only declared outputs.
    """
    from .group import SemanticGroupCompilation
    from .runtime_capabilities import RuntimeRole

    if not isinstance(compilation_identity, GroupCompilationIdentity):
        raise TypeError("Function compilation requires GroupCompilationIdentity")
    if not isinstance(callable_environment, CallableEnvironment):
        raise TypeError("Function compilation requires CallableEnvironment")
    if not isinstance(fn, ast.FunctionDef):
        raise TypeError("Function compilation requires FunctionDef")
    values = detached_compile_time_mapping(compile_time_values or {})
    type_resolver = source_callable_session.type_resolver(callable_environment) if source_callable_session is not None else None
    signature, shape = validate_source_definition_contract(
        fn, owner_scope=compilation_identity.owner_scope,
        declaration_owner=compilation_identity.declaration_owner,
        compile_time_values=values, type_resolver=type_resolver, self_type=self_type,
    )
    inventory = collect_function_lexical_inventory(
        fn, callable_environment.local_definition_refs,
    )
    body_stmts, aliases = collect_source_definition_aliases(
        fn.body, callable_environment.local_functions,
        require_local_assignment_order=True,
        verified_local_aliases=inventory.source_aliases,
    )
    if aliases:
        # Both static graph construction and runtime lowering resolve aliases to
        # their original AST declaration, never to another inferred function.
        functions = dict(callable_environment.local_functions)
        refs = dict(callable_environment.local_definition_refs)
        for alias, canonical in aliases.items():
            functions[alias] = functions[canonical]
            if canonical in refs:
                refs[alias] = refs[canonical]
        callable_environment = CallableEnvironment(
            callable_environment.callable_builtins, functions,
            callable_environment.imported_functions,
            callable_environment.package_namespaces, callable_environment.local_namespaces, refs,
            callable_environment.class_types,
        )
    preprocessed = _preprocess_compile_time(
        body_stmts,
        initial_compile_time=values,
        shadowed_names=inventory.owned_names,
        runtime_range_names=(item.target_name for item in signature.declarations),
    )
    if not preprocessed.statements or preprocessed.statements[-1] is not fn.body[-1]:
        raise CompileError(f"{fn.name}() return must remain terminal after preprocessing")
    bindings = {
        declaration.target_name: RuntimeBindingSymbol(declaration.target_binding_id, declaration.typ)
        for declaration in signature.declarations
    }
    origins = {declaration.target_binding_id: declaration.declaration_id for declaration in signature.declarations}
    # The body analyzer uses its existing source-bindings/lexical rules; a function
    # neither adds implicit geometry I/O nor inherits external runtime sockets.
    reserved = {
        name: "local function" for name in callable_environment.local_functions
        if name not in inventory.owned_names
    }
    reserved.update({name: "imported function" for name in callable_environment.imported_functions
                     if name not in inventory.owned_names})
    reserved.update({name: "imported package" for name in callable_environment.package_namespaces
                     if name not in inventory.owned_names})
    reserved.update({name: "local directory" for name in callable_environment.local_namespaces
                     if name not in inventory.owned_names})
    reserved.update({name: "class type" for name in callable_environment.class_types})
    body = lower_basic_body(
        list(preprocessed.statements),
        owner=BodyOwner(
            owner_scope=compilation_identity.owner_scope,
            declaration_owner=compilation_identity.declaration_owner,
            physical_owner_scope=compilation_identity.physical_owner_scope,
            source_definition_owner=compilation_identity.definition_owner,
            helper_namespace=helper_namespace,
        ),
        entry=BodyEntryState(
            runtime_bindings=bindings,
            compile_time=preprocessed.initial_compile_time,
            reserved_name_labels=reserved,
            interface_input_origins=origins,
            lexical_owned_names=inventory.owned_names,
            lexical_callable_aliases=frozenset(
                name for name in inventory.source_aliases
                if name not in inventory.parameters
            ),
        ),
        effects=CompileTimeEffects(
            before=preprocessed.effects_before,
            trailing=preprocessed.trailing_effects,
        ),
        services=BodyServices(
            callable_environment=callable_environment,
            source_callable_session=source_callable_session,
            extension_registry=resolved_environment.extension_registry,
        ),
        mode=BodyMode(
            terminal_return_shape=shape,
            runtime_role=RuntimeRole.NESTED if runtime_role is None else RuntimeRole(runtime_role),
        ),
    )
    explicit = body.output_summary.explicit_outputs
    if len(explicit) != len(shape.elements):
        raise CompileError(f"{fn.name}() return output count changed during semantic preparation")
    outputs = []
    for index, (element, (name, typ)) in enumerate(zip(shape.elements, explicit)):
        if element.index != index or element.socket_name != name:
            raise CompileError(f"{fn.name}() return output label or position changed during semantic preparation")
        outputs.append(GroupOutputContract(index, name, typ, element.result_name))
    outputs = tuple(outputs)
    if fn.returns is not None:
        if len(outputs) != 1:
            raise CompileError(f"{fn.name}() scalar return annotation is incompatible with tuple return")
        from .function_signatures import resolve_parameter_annotation
        declared, _ = resolve_parameter_annotation(fn.returns, type_resolver=type_resolver)
        if declared is None:
            raise CompileError(f"{fn.name}() return annotation must be one runtime type")
        if not source_argument_type_matches(declared, outputs[0].typ):
            raise CompileError(f"{fn.name}() returns {outputs[0].typ}, not declared {declared}")
    # Parameter declarations are body IR so the normal Blender group lowering
    # constructs sockets and validates the matching provenance without special paths.
    result_body = IRBody(tuple(signature.declarations) + body.body.statements)
    return SemanticGroupCompilation(
        source=ast.unparse(fn),
        identity=compilation_identity,
        normalized_lowered_source=normalized_statements(fn.body),
        body=result_body,
        interface=GroupInterfaceContract(signature.physical_inputs, outputs,
            source_callable_session.interface_class_schemas(signature.physical_inputs, outputs) if source_callable_session else ()),
        geometry_mode=False,
        extension_dependencies=body.extension_dependencies,
    )


__all__ = ["compile_function_definition"]
