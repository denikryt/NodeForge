"""Materialize one typed Python extension occurrence in its own editable group."""

from __future__ import annotations

import hashlib
import json
import re
import bpy
from dataclasses import replace
from collections.abc import Sequence
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from bpy.types import (
        NodeInputs,
        NodeOutputs,
        Node,
        NodeSocket,
        NodeTree,
        NodeGroupInput,
        NodeGroupOutput,
        GeometryNodeGroup,
        GeometryNodeTree,
    )
    from ..core.class_types import RuntimeType
    from ..core.extension_contracts import ExtensionCallableSpec
    from ..extensions.registry import ExtensionRegistry
    from .ir_lowering import BlenderIRLoweringContext
    from .generated_resources import GeneratedResourceTransaction

from ..core.errors import CompileError, InternalCompilerError
from ..semantic.ir import IRCall, IRExtensionMaterializationMode
from .extension_backend import _selected_spec, lower_extension_call, _validate_argument_transport
from .group_authority import (
    find_unique_authoritative_group, forget, is_authority_ineligible_group,
    session_published_groups,
)
from .socket_types import socket_type_for_nf_type, validate_runtime_value_socket, node_inputs, node_outputs
from .values import AbsentOperand, BackendOperand, Value, make_value
from .input_delivery import deliver_input
from .interface import set_named_results, reconcile_group_interface
from ..semantic.callable_contracts import GroupInputContract, GroupOutputContract
from ..core.compiler_identities import InputDeclarationId
from ..core.extension_contracts import ExtensionCallableId

from .generated_resources import (
        build_manifest, capture_owned_resource_ids, cleanup_previous_after_commit,
        read_group_manifest,
    )


EXTENSION_AUTHORITY_PROP = 'nodeforge_extension_call_authority_v1'
EXTENSION_FINGERPRINT_PROP = 'nodeforge_extension_call_fingerprint_v1'


def _input_names(operation: IRCall, spec: ExtensionCallableSpec) -> tuple[str, ...]:
    """Provide one ordered physical input per retained IR runtime operand."""
    if operation.extension_state_type is not None:
        return tuple(f'Dependency_{index}' for index in range(len(operation.arguments)))
    params = tuple(spec.python_signature().parameters)
    names = []
    layout = dict(operation.structured_arguments)
    for argument in operation.arguments:
        if argument.parameter_index is None or argument.parameter_index >= len(params):
            raise CompileError('Invalid physical extension argument index')
        name = params[argument.parameter_index]
        if argument.parameter_index in layout:
            key = layout[argument.parameter_index][cast(int, argument.variadic_index)]
            name = f'{name}[{key}]'
            encoded = name.encode('utf-8')
            if len(encoded) > 63:
                name = encoded[:46].decode('utf-8', errors='ignore') + '~' + hashlib.sha256(encoded).hexdigest()[:16]
        elif argument.variadic_index is not None:
            name = f'{name}_{argument.variadic_index}'
        names.append(name)
    if len(names) != len(set(names)):
        raise CompileError('Extension runtime inputs must have distinct physical names')
    return tuple(names)


def _output_names(operation: IRCall, spec: ExtensionCallableSpec) -> tuple[str, ...]:
    """Use the selected result carrier, never its coincidental output count."""
    if operation.result_names is not None:
        return operation.result_names
    if spec.result.kind in {'NF_SET', 'DYNAMIC_RESULTS'}:
        if len(operation.results) != 1:
            raise CompileError('Extension scalar result has invalid arity')
        return ('Result',)
    return tuple(f'Result_{index}' for index in range(len(operation.results)))


def _fingerprint(operation: IRCall, spec: ExtensionCallableSpec, registry: ExtensionRegistry) -> str:
    """Fingerprint effective call shape, state and admitted owner implementation."""
    payload = (
        operation.target.extension_callable_id, operation.target.extension_overload_index,
        spec, tuple((a.parameter_index, a.variadic_index, a.value.typ) for a in operation.arguments),
        tuple((a.parameter_index, a.variadic_index, a.value, a.static_type) for a in operation.static_arguments),
        operation.structured_arguments,
        operation.extension_state_type, operation.extension_state,
        tuple(r.typ for r in operation.results), operation.result_names, spec.result.kind,
        registry.owner_fingerprint(cast(ExtensionCallableId, operation.target.extension_callable_id).owner),
    )
    return hashlib.sha256(repr(payload).encode('utf-8')).hexdigest()


def _socket_at(
    sockets: Sequence[NodeSocket] | NodeInputs | NodeOutputs,
    position: int,
    expected_type: RuntimeType,
    group: NodeTree,
    *,
    output: bool,
) -> NodeSocket:
    if position >= len(sockets):
        raise CompileError('Extension group socket count does not match typed Call IR')
    socket = sockets[position]
    validate_runtime_value_socket(socket, expected_type, group,
                                  context='extension group interface', require_output=output)
    return socket


class _ExtensionCallMaterializer:
    """Own one grouped extension occurrence through selection, publication and caller wiring."""

    def __init__(
        self,
        context: BlenderIRLoweringContext,
        operation: IRCall,
        operands: Sequence[BackendOperand],
        x: float,
        y: float,
    ) -> None:
        """Borrow one physical call occurrence and its operands without cloning caller state."""
        self.context = context
        self.operation = operation
        self.operands = operands
        self.x = x
        self.y = y

    def _select_call(self) -> None:
        """Validate the grouped occurrence and select its exact spec, interface names and authority identity."""
        materialization = self.operation.extension_materialization
        if materialization is None or materialization.mode is not IRExtensionMaterializationMode.GROUPED:
            raise InternalCompilerError('Internal error: grouped extension has no grouped materialization')
        self.materialization = materialization
        site = materialization.call_site
        if site is None:
            raise CompileError('Grouped extension requires a canonical physical call-site')
        self.site = site
        fc = self.context.function_materialization_context
        fm = self.context.function_materializer
        if fc is None or fm is None or fc.function_group_transaction is None:
            raise CompileError('Grouped extension requires a shared group publication transaction')
        self.fc = fc
        self.fm = fm
        self.transaction = fc.function_group_transaction
        registry = self.context.extension_registry
        if registry is None:
            raise CompileError('Grouped extension requires a resolved extension registry')
        self.registry = registry
        self.spec = _selected_spec(self.registry, self.operation)
        self._validate_operands()
        self.input_names = _input_names(self.operation, self.spec)
        self.output_names = _output_names(self.operation, self.spec)
        self.identity = self.site.owner_scope + ':' + repr((self.site.callee.owner, self.site.callee.name, self.site.ordinal))

    def _validate_operands(self) -> None:
        """Validate backend or semantic-state operands before authority lookup or graph mutation."""
        if self.operation.extension_state_type is None:
            _validate_argument_transport(self.spec, self.operation, self.operands, self.context.group, allow_absent=True)
        else:
            if len(self.operation.arguments) != len(self.operands):
                raise CompileError("Extension caller operand count does not match Call IR")
            for argument, operand in zip(self.operation.arguments, self.operands):
                if operand.typ is not argument.value.typ:
                    raise CompileError("Extension caller operand type does not match Call IR")
                if isinstance(operand, AbsentOperand):
                    operand.bind_group(self.context.group)

    def _input_contracts(self, layout: dict[int, tuple[str | int, ...]]) -> list[GroupInputContract]:
        """Build ordered physical input contracts with unchanged structured declaration identities."""
        inputs = []
        for name, argument in zip(self.input_names, self.operation.arguments):
            declaration = None
            if argument.parameter_index in layout:
                key = layout[argument.parameter_index][cast(int, argument.variadic_index)]
                parameter = self.spec.parameters[argument.parameter_index].name
                declaration = InputDeclarationId(self.identity, json.dumps((parameter, key), ensure_ascii=False, separators=(',', ':')), 0)
            inputs.append(GroupInputContract(None, name, argument.value.typ, None, False, declaration))
        return inputs

    def _output_contracts(self) -> list[GroupOutputContract]:
        """Build output contracts from the selected result carrier and exact semantic order."""
        outputs = [GroupOutputContract(index, name, result.typ,
                                       name if self.operation.result_names is not None else None)
                   for index, (name, result) in enumerate(zip(self.output_names, self.operation.results))]
        return outputs

    def _bound_operands(self, candidate: NodeTree, entry: Node) -> list[Value]:
        """Bind the validated child input sockets without invoking caller input delivery."""
        bound = []
        for index, argument in enumerate(self.operation.arguments):
            socket = _socket_at(node_outputs(entry), index, argument.value.typ, candidate, output=True)
            if socket.name != self.input_names[index]:
                raise CompileError('Extension group input order has changed')
            bound.append(make_value(socket, argument.value.typ))
        return bound

    def _connect_child_results(self, candidate: NodeTree, outlet: Node, result: Value | tuple[Value, ...]) -> None:
        """Validate every backend result and connect it before publishing authority metadata."""
        result_values = result if isinstance(result, tuple) else (result,)
        if len(result_values) != len(self.output_names):
            raise CompileError('Extension backend returned unexpected output arity')
        for index, (value, expected) in enumerate(zip(result_values, self.operation.results)):
            validate_runtime_value_socket(value.socket, expected.typ, candidate,
                                          context='extension grouped result', require_output=True)
            socket = _socket_at(node_inputs(outlet), index, expected.typ, candidate, output=False)
            if socket.name != self.output_names[index]:
                raise CompileError('Extension group output order has changed')
            candidate.links.new(value.socket, socket)

    def _populate(self, candidate: NodeTree, resources: GeneratedResourceTransaction) -> None:
        """Populate one transaction-owned candidate and publish its authority only after successful wiring."""
        set_named_results(candidate, self.operation.result_names is not None)
        layout = dict(self.operation.structured_arguments)
        candidate.nodes.clear()
        inputs = self._input_contracts(layout)
        outputs = self._output_contracts()
        reconcile_group_interface(candidate, inputs, outputs)
        entry = cast('NodeGroupInput', candidate.nodes.new('NodeGroupInput'))
        outlet = cast('NodeGroupOutput', candidate.nodes.new('NodeGroupOutput'))
        outlet.is_active_output = True
        if len(node_outputs(entry)) < len(self.operands) or len(node_inputs(outlet)) < len(self.output_names):
            raise CompileError('Extension group interface is incomplete')
        bound = self._bound_operands(candidate, entry)
        sub_context = replace(self.context, group=candidate, generated_resource_transaction=resources,
                              root_input_endpoint=None, input_intents={})
        result = lower_extension_call(sub_context, self.operation, bound, 0, -300)
        self._connect_child_results(candidate, outlet, result)
        candidate[EXTENSION_AUTHORITY_PROP] = self.identity
        candidate[EXTENSION_FINGERPRINT_PROP] = self.fingerprint

    def _prepare_group(self) -> None:
        """Publish one canonical child on a cache miss and cache it only after the backend returns."""
        self.cache = self.fc.function_group_cache
        self.cache_key = ('extension', self.identity)
        self.group = self.cache.get(self.cache_key)
        if self.group is None:
            self.existing = find_unique_authoritative_group(
                lambda candidate: candidate.get(EXTENSION_AUTHORITY_PROP) == self.identity,
                description=f'extension {self.site.callee.owner}::{self.site.callee.name} occurrence {self.site.ordinal}',
                transaction=self.transaction,
            )
            self.fingerprint = _fingerprint(self.operation, self.spec, self.registry)
            label = re.sub(r'[^A-Za-z0-9_.-]', '_', '.'.join((*self.site.callee.owner[-1:], self.site.callee.name)))
            self.group = self.fm._group_backend.publish_candidate(
                name=f'NodeForge.ext.{label}', existing_group=self.existing,
                build_tx=self.transaction, populate=self._populate,
            )
            self.cache[self.cache_key] = self.group

    def _deliver_caller_inputs(self, inputs: list[NodeSocket]) -> None:
        """Validate physical caller input order and types before delivering the borrowed operands."""
        for index, (operand, argument) in enumerate(zip(self.operands, self.operation.arguments)):
            if inputs[index].name != self.input_names[index] or inputs[index].is_output:
                raise CompileError('Extension group caller input layout does not match IR')
            if inputs[index].bl_idname != socket_type_for_nf_type(argument.value.typ):
                raise CompileError('Extension group caller input has wrong physical type')
            deliver_input(self.context.group, inputs[index], operand, context="extension caller input")

    def _project_caller_outputs(self, outputs: list[NodeSocket]) -> Value | tuple[Value, ...]:
        """Project caller outputs with unchanged scalar, tuple and named result transport."""
        results = []
        for index, expected in enumerate(self.operation.results):
            socket = validate_runtime_value_socket(outputs[index], expected.typ, self.context.group,
                                                   context='extension caller output', require_output=True)
            if socket.name != self.output_names[index]:
                raise CompileError('Extension group caller output layout does not match IR')
            results.append(make_value(socket, expected.typ))
        return results[0] if self.spec.result.kind == 'NF_SET' else tuple(results)

    def _create_caller(self) -> Value | tuple[Value, ...]:
        """Create one calling group node, then deliver operands and project validated result sockets."""
        node = cast('GeometryNodeGroup', self.context.group.nodes.new('GeometryNodeGroup'))
        node.location = (self.x, self.y)
        node.node_tree = cast("GeometryNodeTree", self.group)
        inputs = [s for s in node_inputs(node) if getattr(s, 'enabled', True) and not getattr(s, 'hide', False)]
        outputs = [s for s in node_outputs(node) if getattr(s, 'enabled', True) and not getattr(s, 'hide', False)]
        if len(inputs) != len(self.operands) or len(outputs) != len(self.operation.results):
            raise CompileError('Extension group physical interface has changed')
        self._deliver_caller_inputs(inputs)
        return self._project_caller_outputs(outputs)

    def materialize(self) -> Value | tuple[Value, ...]:
        """Run selection, transactional child preparation and caller realization in order."""
        self._select_call()
        self._prepare_group()
        return self._create_caller()


def materialize_extension_call(
    context: BlenderIRLoweringContext,
    operation: IRCall,
    operands: Sequence[BackendOperand],
    x: float,
    y: float,
) -> Value | tuple[Value, ...]:
    """Publish the canonical child and create its single calling GeometryNodeGroup."""
    return _ExtensionCallMaterializer(context, operation, operands, x, y).materialize()


def retire_unused_extension_groups() -> None:
    """Retire exact session-created extension groups after the transaction PONR.

    Authority metadata by itself cannot authorize deletion: .blend reloads and
    copied datablocks retain those strings. Only the backend's session-published
    registry proves this exact Blender ID was created by a committed build.
    """

    # Removing one child can make its own nested child eligible, so repeat
    # until no additional exact unreferenced extension group remains.
    while True:
        retired = False
        published = session_published_groups()
        direct_users = bpy.data.user_map(subset=published) if published else {}
        for group in published:
            if (not group.get(EXTENSION_AUTHORITY_PROP)
                    or not group.get(EXTENSION_FINGERPRINT_PROP)
                    or is_authority_ineligible_group(group)
                    or group.users != 0
                    or group.use_fake_user
                    or getattr(group, 'asset_data', None) is not None):
                continue
            # A copied group can retain identical authority metadata. With
            # more than one claimant, neither physical ID may be retired.
            authority = group.get(EXTENSION_AUTHORITY_PROP)
            if any(other != group and other.get(EXTENSION_AUTHORITY_PROP) == authority
                   for other in bpy.data.node_groups):
                continue
            # Preserve groups referenced by any Blender ID, including modifiers
            # and other groups. A removed parent may free its child next pass.
            if direct_users.get(group):
                continue
            old_manifest = read_group_manifest(group)
            captured = capture_owned_resource_ids(group, old_manifest) if old_manifest else ()
            bpy.data.node_groups.remove(group)
            forget(group)
            retired = True
            if old_manifest:
                cleanup_previous_after_commit(
                    old_manifest, build_manifest(old_manifest['owner_group_uuid'], []),
                    captured_ids=captured,
                )
        if not retired:
            return


__all__ = ['materialize_extension_call', 'retire_unused_extension_groups']
