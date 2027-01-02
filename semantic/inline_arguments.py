"""Shared prepared-IR inline argument mapping and deferred delivery policy."""

from typing import cast

from ..core.compiler_identities import InputDeclarationId
from ..core.errors import InternalCompilerError
from .ir import (
    IRBody, IRProgram, IRBinary, IRBinding, IRBoolBinary, IRCall, IRCallableKind, IRCompare,
    IRConditional, IRIf, IRInputDeclaration, IRRepeat, IRUnary, IRVectorComponent, IRClassConstruct, IRClassField, IRClassStore,
)


def _inline_reference_has_single_sink(program: IRProgram, ref: int) -> bool:
    """Admit exactly one supported immediate consumer of a parameter reference."""
    used = 0
    for op in program.operations:
        if isinstance(op, IRBinding):
            continue
        if isinstance(op, IRCall):
            hits = [index for index, arg in enumerate(op.arguments) if arg.value.id == ref]
            if hits:
                if op.target.kind is not IRCallableKind.BUILTIN or len(hits) != 1:
                    return False
                if op.target.name not in {
                    "node", "vector", "cube", "points", "point", "line", "grid",
                    "set_position", "transform", "instance_on_points",
                    "store_named_attribute", "sample_index",
                } and "vector_operation" not in dict(op.options):
                    return False
                if op.target.name == "node":
                    # IRCall._validate_raw_inputs has already validated tuple pairs.
                    raw = cast(tuple[tuple[object, object], ...], dict(op.options).get("inputs", ()))
                    if sum(spec == ("runtime", hits[0]) for _selector, spec in raw) != 1:
                        return False
                used += 1
            continue
        if isinstance(op, IRClassStore):
            used += int(op.value.id == ref) + int(op.item.id == ref)
            continue
        if isinstance(op, IRClassConstruct):
            used += sum(value.id == ref for value in op.operands)
            continue
        for attribute in ("operand", "left", "right", "condition", "true_value", "false_value", "value"):
            if getattr(getattr(op, attribute, None), "id", None) == ref:
                if not isinstance(op, (IRUnary, IRBinary, IRBoolBinary, IRCompare,
                                       IRConditional, IRVectorComponent, IRClassField)):
                    return False
                used += 1
    # A reference without an admitted consumer may be part of a structural
    # expression; avoid assuming that such a value is unused.
    return used == 1


def inline_parameter_is_direct_single_sink(body: IRBody, declaration_id: InputDeclarationId) -> bool:
    """Prove one parameter reaches at most one supported, immediate IR consumer.

    Only the prepared typed body is inspected. Loops/branches, nested source
    forwarding, output-only values, and multiple uses retain one shared physical
    producer per invocation (#59). This does not build a new flattened IR pass.
    """
    declarations = (stmt for stmt in body.statements if isinstance(stmt, IRInputDeclaration))
    binding_id = next((stmt.target_binding_id for stmt in declarations
                       if stmt.declaration_id == declaration_id), None)
    if binding_id is None:
        return False
    consumers = 0
    for stmt in body.statements:
        if isinstance(stmt, (IRIf, IRRepeat)):
            return False
        program = getattr(stmt, "value", None)
        if program is None or not hasattr(program, "operations"):
            continue
        refs = [op.result.id for op in program.operations
                if isinstance(op, IRBinding) and op.binding_id == binding_id]
        if not refs:
            continue
        if len(refs) > 1 or getattr(program.result, "id", None) in refs:
            return False
        ref = refs[0]
        if not _inline_reference_has_single_sink(program, ref):
            return False
        consumers += 1
        if consumers > 1:
            return False
    return consumers <= 1


def inline_parameter_specs(operation, prepared):
    """Resolve explicit runtime/static inputs and omitted defaults by physical index."""
    contract = prepared.contract
    interface = prepared.group.interface
    by_position = {}
    for parameter in contract.parameters:
        position = parameter.input_index
        if position >= len(interface.inputs) or position in by_position:
            raise InternalCompilerError("Internal error: inline callable has an invalid physical input index")
        origin = interface.inputs[position].interface_origin
        if origin is None or not isinstance(origin, InputDeclarationId):
            raise InternalCompilerError("Internal error: inline parameter lacks a declaration identity")
        if parameter.interface_origin is not None and parameter.interface_origin != origin:
            raise InternalCompilerError("Internal error: inline callable parameter declaration identity mismatch")
        by_position[position] = (parameter, interface.inputs[position], origin)

    specified = {}
    for arg in operation.arguments:
        position = arg.parameter_index
        if position not in by_position or position in specified:
            raise InternalCompilerError("Internal error: inline call has invalid or duplicated runtime input position")
        specified[position] = ("runtime", arg.value)
    for arg in operation.static_arguments:
        position = arg.parameter_index
        if position not in by_position or position in specified:
            raise InternalCompilerError("Internal error: inline call has invalid or duplicated static input position")
        specified[position] = ("static", arg.value)

    for position, (parameter, interface_input, origin) in by_position.items():
        mode, arg = specified.get(position, ("default", interface_input.default))
        if mode == "default" and not interface_input.has_default:
            raise InternalCompilerError(f"Internal error: missing required inline input {parameter.display_name!r}")
        if mode == "default" and arg is None:
            mode = "absent"
        yield parameter, origin, mode, arg
