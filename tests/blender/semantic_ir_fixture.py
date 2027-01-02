"""Shared physical IR builders and graph assertions for Blender regression modules."""

from helpers import *
import ast
from types import MappingProxyType, SimpleNamespace
from NodeForge.blender.ir_lowering import BlenderIRLoweringContext, lower_expression as lower_ir_program
from NodeForge.semantic.constants import TYPE_BOOL, TYPE_BUNDLE, TYPE_FLOAT, TYPE_GEOMETRY, TYPE_INT, TYPE_MATERIAL, TYPE_OBJECT, TYPE_STRING, TYPE_VECTOR
from NodeForge.core.errors import CompileError
from NodeForge.core.compiler_identities import BindingId
from NodeForge.blender.nodes import _socket_type_for
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.analysis import RuntimeBindingSymbol, SemanticEnvironment, analyze_expression, build_semantic_constant_snapshot
from NodeForge.semantic.lowering import lower_analyzed_expression
from NodeForge.semantic.ir import IRBinary, IRBinding, IRBoolBinary, IRCompare, IRConditional, IRLiteral, IRObjectProperty, IRUnary, IRVectorComponent, IRVectorLiteral
from NodeForge.blender.values import make_value


def _empty_callable_environment():
    """Return an empty immutable callable namespace for non-call semantic tests."""
    return CallableEnvironment(frozenset(), {}, {}, {})


def _nodes(group, bl_idname, operation=None):
    """Return nodes matching one Blender node type and optional operation enum."""
    result = [node for node in group.nodes if getattr(node, "bl_idname", "") == bl_idname]
    if operation is not None:
        result = [node for node in result if getattr(node, "operation", None) == operation]
    return result


def _linked_numeric_inputs(group, node):
    """Return numeric values feeding the first two inputs of one Math node."""
    values = []
    for socket in node.inputs[:2]:
        link = next((item for item in group.links if item.to_node == node and item.to_socket == socket), None)
        if link is None:
            # The same source-order value can now reside directly in the Math
            # input default, without a redundant producer.
            values.append(float(socket.default_value))
            continue
        source = link.from_node
        if source.bl_idname == "FunctionNodeInputInt":
            values.append(float(source.integer))
        else:
            values.append(float(link.from_socket.default_value))
    return sorted(values)


def _pointer(value):
    """Return stable in-process identity for a Blender RNA wrapper."""
    try:
        return int(value.as_pointer())
    except Exception:
        return id(value)


def _body_programs(body):
    """Yield expression IR programs embedded in one straight-line IRBody."""
    for statement in body.statements:
        program = getattr(statement, "value", None)
        if hasattr(program, "operations"):
            yield program


_CONTRACT_TYPES = (
    TYPE_FLOAT,
    TYPE_INT,
    TYPE_VECTOR,
    TYPE_BOOL,
    TYPE_GEOMETRY,
    TYPE_MATERIAL,
    TYPE_OBJECT,
    TYPE_STRING,
    TYPE_BUNDLE,
)


_CONTRACT_BINDING_IDS = {}


def _contract_binding_id(name):
    """Return one stable binding identity shared by contract analysis/materialization."""
    local_id = _CONTRACT_BINDING_IDS.setdefault(name, len(_CONTRACT_BINDING_IDS))
    return BindingId("semantic-ir-contract", local_id)


def _contract_environment(bindings):
    """Build one immutable runtime-only environment for backend contract discovery."""
    runtime_bindings = {
        name: RuntimeBindingSymbol(_contract_binding_id(name), typ)
        for name, typ in bindings.items()
    }
    semantic_constants, const_eval_values = build_semantic_constant_snapshot(CompileTimeSnapshot({}))
    return SemanticEnvironment(
        runtime_bindings=MappingProxyType(runtime_bindings),
        constants=semantic_constants,
        const_eval_values=const_eval_values,
        reserved_name_labels=MappingProxyType({}),
        callable_environment=_empty_callable_environment(),
    )


def _dispatch_operation_signature(operation):
    """Return the test-only Semantic-IR input shape seen by backend dispatch."""
    if isinstance(operation, IRLiteral):
        return ("IRLiteral", operation.result.typ)
    if isinstance(operation, IRUnary):
        return ("IRUnary", operation.op, operation.operand.typ, operation.result.typ)
    if isinstance(operation, IRBinary):
        return (
            "IRBinary", operation.op, operation.left.typ, operation.right.typ,
            operation.result.typ,
        )
    if isinstance(operation, IRCompare):
        return (
            "IRCompare", operation.op, operation.left.typ, operation.right.typ,
            operation.result.typ,
        )
    if isinstance(operation, IRBoolBinary):
        return (
            "IRBoolBinary", operation.op, operation.left.typ, operation.right.typ,
            operation.result.typ,
        )
    if isinstance(operation, IRConditional):
        return (
            "IRConditional", operation.condition.typ, operation.true_value.typ,
            operation.result.typ,
        )
    if isinstance(operation, IRVectorComponent):
        return (
            "IRVectorComponent", operation.value.typ, operation.component,
            operation.result.typ,
        )
    if isinstance(operation, IRVectorLiteral):
        return ("IRVectorLiteral", operation.result.typ, operation.components)
    if isinstance(operation, IRObjectProperty):
        return ("IRObjectProperty", operation.value.typ, operation.property_name, operation.result.typ)
    if isinstance(operation, IRBinding):
        return None
    raise AssertionError(f"unexpected contract operation: {type(operation).__name__}")


def _program_dispatch_signature(program):
    """Return only IR fields that are inputs to migrated backend decision logic."""
    result = []
    for operation in program.operations:
        signature = _dispatch_operation_signature(operation)
        if signature is not None:
            result.append(signature)
    return tuple(result)


def _accepted_contract_case(source, bindings):
    """Return emitted IR for an analyzer-accepted source case, else ``None``."""
    expr = ast.parse(source, mode="eval").body
    try:
        analysis = analyze_expression(expr, _contract_environment(bindings))
    except CompileError:
        return None
    if analysis is None:
        return None
    return lower_analyzed_expression(expr, analysis)


def _all_contract_source_cases():
    """Yield finite migrated frontend domains without encoding validity."""
    for source in ("1", "1.5", "True", '"name"'):
        yield source, {}
    for typ in _CONTRACT_TYPES:
        for operator in ("+", "-", "not "):
            yield f"{operator}a", {"a": typ}
    for left_typ in _CONTRACT_TYPES:
        for right_typ in _CONTRACT_TYPES:
            for operator in ("+", "-", "*", "/", "and", "or", "<", "<=", ">", ">=", "==", "!="):
                yield f"a {operator} b", {"a": left_typ, "b": right_typ}
    for condition_typ in _CONTRACT_TYPES:
        for true_typ in _CONTRACT_TYPES:
            for false_typ in _CONTRACT_TYPES:
                yield "a if flag else b", {
                    "flag": condition_typ,
                    "a": true_typ,
                    "b": false_typ,
                }
    for typ in _CONTRACT_TYPES:
        for component in ("x", "y", "z"):
            yield f"a.{component}", {"a": typ}
    for property_name in ("geometry", "location", "rotation", "scale"):
        yield f"a.{property_name}", {"a": TYPE_OBJECT}


def _lower_contract_program_on_real_blender(program, bindings, name):
    """Lower one analyzer-owned program through the explicit context on real Blender RNA."""
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    for binding_name, typ in bindings.items():
        group.interface.new_socket(
            name=binding_name,
            in_out="INPUT",
            socket_type=_socket_type_for(typ),
        )
    group_input = group.nodes.new("NodeGroupInput")
    runtime_bindings = MappingProxyType({
        _contract_binding_id(binding_name): make_value(group_input.outputs[binding_name], typ)
        for binding_name, typ in bindings.items()
    })
    context = BlenderIRLoweringContext(group, runtime_bindings)
    from NodeForge.blender.values import DeferredConstant
    from NodeForge.blender.input_delivery import require_output
    result = lower_ir_program(context, program)
    if isinstance(result, DeferredConstant):
        result = require_output(group, result, context="standalone expression result")
    return group, result


def _link_to_socket(group, socket):
    """Return the unique link targeting *socket* in one contract graph."""
    links = [link for link in group.links if _pointer(link.to_socket) == _pointer(socket)]
    check(len(links) == 1, f"expected one link to socket {socket.name!r}, got {len(links)}")
    return links[0]


def _result_link(group):
    """Return the unique link feeding the contract group's ``Result`` output."""
    outputs = _nodes(group, "NodeGroupOutput")
    check(len(outputs) == 1, f"expected one Group Output, got {len(outputs)}")
    result_inputs = [socket for socket in outputs[0].inputs if socket.name == "Result"]
    check(len(result_inputs) == 1, "contract group has no unique Result output socket")
    return _link_to_socket(group, result_inputs[0])


def _check_binding_source(link, binding_name):
    """Assert that one backend operand link comes from the expected group input."""
    check(
        getattr(link.from_node, "bl_idname", "") == "NodeGroupInput",
        f"operand {binding_name!r} is not sourced from the Group Input",
    )
    check(
        link.from_socket.name == binding_name,
        f"operand expected {binding_name!r}, got source socket {link.from_socket.name!r}",
    )


def _binding_name_by_value(program):
    """Map program-local binding value ids to test source labels for topology checks."""
    names_by_id = {_contract_binding_id(name): name for name in _CONTRACT_BINDING_IDS}
    return {
        operation.result.id: names_by_id[operation.binding_id]
        for operation in program.operations
        if isinstance(operation, IRBinding)
    }


def _check_operand_source(group, socket, value, binding_names):
    """Assert a backend operand socket is wired from the IR binding that produced *value*."""
    name = binding_names.get(value.id)
    check(name is not None, f"contract operand v{value.id} is not a direct runtime binding")
    _check_binding_source(_link_to_socket(group, socket), name)


def _expected_compare_data_type(left_type, right_type):
    """Return the Blender Compare mode required by the semantic operand types."""
    if left_type == right_type == TYPE_INT:
        return "INT"
    if left_type in {TYPE_FLOAT, TYPE_INT} and right_type in {TYPE_FLOAT, TYPE_INT}:
        return "FLOAT"
    if left_type == right_type == TYPE_BOOL:
        return "INT"
    if left_type == right_type == TYPE_VECTOR:
        return "VECTOR"
    raise AssertionError(f"unexpected analyzer-accepted comparison types: {left_type}, {right_type}")


def _expected_switch_input_type(result_type):
    """Return the Blender Switch mode corresponding to one Semantic IR result type."""
    return {
        TYPE_FLOAT: "FLOAT",
        TYPE_INT: "INT",
        TYPE_VECTOR: "VECTOR",
        TYPE_BOOL: "BOOLEAN",
        TYPE_GEOMETRY: "GEOMETRY",
        TYPE_STRING: "STRING",
        TYPE_BUNDLE: "BUNDLE",
    }[result_type]


def _check_literal_realization(group, operation, result_link):
    """Validate the concrete Blender realization of one migrated runtime literal."""
    node = result_link.from_node
    if operation.result.typ == TYPE_FLOAT:
        check(node.bl_idname == "ShaderNodeValue", "Float literal did not realize as ShaderNodeValue")
        check(
            abs(float(result_link.from_socket.default_value) - float(operation.value)) < 1e-8,
            "Float literal value changed at the Blender boundary",
        )
        return
    if operation.result.typ == TYPE_INT:
        check(node.bl_idname == "FunctionNodeInputInt", "Int literal did not realize as FunctionNodeInputInt")
        check(int(node.integer) == int(operation.value), "Int literal value changed at the Blender boundary")
        return
    if operation.result.typ == TYPE_STRING:
        check(node.bl_idname == "FunctionNodeInputString", "String literal did not realize as FunctionNodeInputString")
        check(node.string == operation.value, "String literal value changed at the Blender boundary")
        return
    if operation.result.typ == TYPE_BOOL:
        check(node.bl_idname == "FunctionNodeInputBool", "Physical Bool output must use native Bool producer")
        check(bool(node.boolean) is bool(operation.value), "Bool literal changed at physical output boundary")
        return
    raise AssertionError(f"unexpected literal type {operation.result.typ}")


def _check_unary_realization(group, operation, result_link, binding_names):
    """Validate operation, output and operand wiring for one unary IR operation."""
    node = result_link.from_node
    if operation.op == "+":
        _check_binding_source(result_link, binding_names[operation.operand.id])
        return
    if operation.op == "not":
        check(node.bl_idname == "FunctionNodeBooleanMath", "not did not realize as Boolean Math")
        check(node.operation == "NOT", "Boolean NOT operation enum changed")
        _check_operand_source(group, node.inputs[0], operation.operand, binding_names)
        return
    check(operation.op == "-", f"unexpected unary op {operation.op!r}")
    if operation.operand.typ == TYPE_INT:
        check(node.bl_idname == "FunctionNodeIntegerMath", "Int unary - did not realize as Integer Math")
        check(node.operation == "NEGATE", "Int unary - operation enum changed")
        _check_operand_source(group, node.inputs[0], operation.operand, binding_names)
        return
    if operation.operand.typ == TYPE_FLOAT:
        check(node.bl_idname == "ShaderNodeMath", "Float unary - did not realize as Math")
        check(node.operation == "SUBTRACT", "Float unary - operation enum changed")
        check(not node.inputs[0].is_linked and abs(float(node.inputs[0].default_value)) < 1e-8,
              "Float unary - zero was not written as Math input default")
        _check_operand_source(group, node.inputs[1], operation.operand, binding_names)
        return
    check(operation.operand.typ == TYPE_VECTOR, "unexpected analyzer-accepted unary - type")
    check(node.bl_idname == "ShaderNodeVectorMath", "Vector unary - did not realize as Vector Math")
    check(node.operation == "SCALE", "Vector unary - operation enum changed")
    _check_operand_source(group, node.inputs[0], operation.operand, binding_names)
    check(not node.inputs[3].is_linked and abs(float(node.inputs[3].default_value) + 1.0) < 1e-8,
          "Vector unary - scale must use Vector Math input default")


def _check_binary_realization(group, operation, result_link, binding_names):
    """Validate type-directed backend realization and ordered binary operands."""
    node = result_link.from_node
    left_type = operation.left.typ
    right_type = operation.right.typ
    numeric_types = {TYPE_FLOAT, TYPE_INT}
    if left_type in numeric_types and right_type in numeric_types:
        if operation.result.typ == TYPE_INT:
            check(node.bl_idname == "FunctionNodeIntegerMath", "Int binary op did not realize as Integer Math")
            expected_operation = {
                "ADD": "ADD",
                "SUBTRACT": "SUBTRACT",
                "MULTIPLY": "MULTIPLY",
                "FLOOR_DIVIDE": "DIVIDE_FLOOR",
                "MODULO": "FLOORED_MODULO",
            }[operation.op]
            check(node.operation == expected_operation, "Integer Math operation enum differs from Semantic IR")
            _check_operand_source(group, node.inputs[0], operation.left, binding_names)
            _check_operand_source(group, node.inputs[1], operation.right, binding_names)
            return
        check(operation.result.typ == TYPE_FLOAT, "scalar numeric operation produced an unexpected result type")
        if operation.op == "FLOOR_DIVIDE":
            check(node.bl_idname == "ShaderNodeMath" and node.operation == "FLOOR", "Float // final node is not Math FLOOR")
            quotient_link = _link_to_socket(group, node.inputs[0])
            quotient = quotient_link.from_node
            check(quotient.bl_idname == "ShaderNodeMath" and quotient.operation == "DIVIDE", "Float // lost DIVIDE -> FLOOR topology")
            _check_operand_source(group, quotient.inputs[0], operation.left, binding_names)
            _check_operand_source(group, quotient.inputs[1], operation.right, binding_names)
            return
        check(node.bl_idname == "ShaderNodeMath", "Float/mixed binary op did not realize as Math")
        expected_operation = "FLOORED_MODULO" if operation.op == "MODULO" else operation.op
        check(node.operation == expected_operation, "Float/mixed Math operation enum differs from Semantic IR")
        _check_operand_source(group, node.inputs[0], operation.left, binding_names)
        _check_operand_source(group, node.inputs[1], operation.right, binding_names)
        return
    check(operation.result.typ == TYPE_VECTOR, "non-numeric IRBinary produced an unexpected type")
    check(node.bl_idname == "ShaderNodeVectorMath", "Vector binary op did not realize as Vector Math")
    if operation.op in {"ADD", "SUBTRACT"} or (operation.op == "MULTIPLY" and left_type == right_type == TYPE_VECTOR):
        check(node.operation == operation.op, "Vector Math operation enum differs from Semantic IR")
        _check_operand_source(group, node.inputs[0], operation.left, binding_names)
        _check_operand_source(group, node.inputs[1], operation.right, binding_names)
        return
    if operation.op == "MULTIPLY":
        check(node.operation == "SCALE", "scalar/Vector multiplication did not realize as SCALE")
        if left_type == TYPE_VECTOR:
            vector_value, scalar_value = operation.left, operation.right
        else:
            check(right_type == TYPE_VECTOR, "unexpected analyzer-accepted MULTIPLY shape")
            vector_value, scalar_value = operation.right, operation.left
        _check_operand_source(group, node.inputs[0], vector_value, binding_names)
        _check_operand_source(group, node.inputs[3], scalar_value, binding_names)
        return
    check(
        operation.op == "DIVIDE" and left_type == TYPE_VECTOR and right_type in numeric_types,
        "unexpected Vector binary realization",
    )
    check(node.operation == "SCALE", "Vector / scalar final node is not SCALE")
    _check_operand_source(group, node.inputs[0], operation.left, binding_names)
    reciprocal_link = _link_to_socket(group, node.inputs[3])
    reciprocal = reciprocal_link.from_node
    check(reciprocal.bl_idname == "ShaderNodeMath", "Vector / scalar reciprocal did not use Math")
    check(reciprocal.operation == "DIVIDE", "Vector / scalar reciprocal operation changed")
    check(not reciprocal.inputs[0].is_linked, "Vector / scalar reciprocal has redundant 1.0 producer")
    check(abs(float(reciprocal.inputs[0].default_value) - 1.0) < 1e-8,
          "Vector / scalar reciprocal default changed")
    _check_operand_source(group, reciprocal.inputs[1], operation.right, binding_names)


def _check_compare_realization(group, operation, result_link, binding_names):
    """Validate Compare operation, type mode and ordered operand wiring."""
    node = result_link.from_node
    check(node.bl_idname == "FunctionNodeCompare", "IRCompare did not realize as FunctionNodeCompare")
    check(node.operation == operation.op, "Compare operation enum differs from Semantic IR")
    check(
        node.data_type == _expected_compare_data_type(operation.left.typ, operation.right.typ),
        "Compare data_type does not match Semantic IR operand types",
    )
    _check_operand_source(group, node.inputs[0], operation.left, binding_names)
    _check_operand_source(group, node.inputs[1], operation.right, binding_names)


def _check_bool_binary_realization(group, operation, result_link, binding_names):
    """Validate Boolean operation and operand wiring from the complete IR signature."""
    node = result_link.from_node
    check(operation.left.typ == operation.right.typ == operation.result.typ == TYPE_BOOL, "invalid IRBoolBinary types")
    check(node.bl_idname == "FunctionNodeBooleanMath", "IRBoolBinary did not realize as Boolean Math")
    check(node.operation == operation.op, "Boolean Math operation enum differs from Semantic IR")
    _check_operand_source(group, node.inputs[0], operation.left, binding_names)
    _check_operand_source(group, node.inputs[1], operation.right, binding_names)


def _check_conditional_realization(group, operation, result_link, binding_names):
    """Validate Switch mode plus condition/false/true socket ordering."""
    node = result_link.from_node
    check(node.bl_idname == "GeometryNodeSwitch", "IRConditional did not realize as GeometryNodeSwitch")
    check(node.input_type == _expected_switch_input_type(operation.result.typ), "Switch input_type differs from Semantic IR result type")
    _check_operand_source(group, node.inputs[0], operation.condition, binding_names)
    _check_operand_source(group, node.inputs[1], operation.false_value, binding_names)
    _check_operand_source(group, node.inputs[2], operation.true_value, binding_names)


def _check_vector_component_realization(group, operation, result_link, binding_names):
    """Validate Separate XYZ input and the exact component output selected by lowering."""
    node = result_link.from_node
    check(node.bl_idname == "ShaderNodeSeparateXYZ", "IRVectorComponent did not realize as Separate XYZ")
    _check_operand_source(group, node.inputs[0], operation.value, binding_names)
    expected_index = {"x": 0, "y": 1, "z": 2}[operation.component]
    check(
        _pointer(result_link.from_socket) == _pointer(node.outputs[expected_index]),
        f"Separate XYZ selected the wrong output for .{operation.component}",
    )


def _check_program_realization(group, program, result):
    """Assert that the final analyzer-owned IR operation is realized exactly on Blender RNA."""
    semantic_operations = [operation for operation in program.operations if not isinstance(operation, IRBinding)]
    check(semantic_operations, "contract representative has no semantic operation")
    operation = semantic_operations[-1]
    check(operation.result.id == program.result.id, "contract representative final IR operation does not produce program result")
    result_link = SimpleNamespace(from_node=result.socket.node, from_socket=result.socket)
    binding_names = _binding_name_by_value(program)

    if isinstance(operation, IRLiteral):
        _check_literal_realization(group, operation, result_link)
    elif isinstance(operation, IRUnary):
        _check_unary_realization(group, operation, result_link, binding_names)
    elif isinstance(operation, IRBinary):
        _check_binary_realization(group, operation, result_link, binding_names)
    elif isinstance(operation, IRCompare):
        _check_compare_realization(group, operation, result_link, binding_names)
    elif isinstance(operation, IRBoolBinary):
        _check_bool_binary_realization(group, operation, result_link, binding_names)
    elif isinstance(operation, IRConditional):
        _check_conditional_realization(group, operation, result_link, binding_names)
    elif isinstance(operation, IRVectorComponent):
        _check_vector_component_realization(group, operation, result_link, binding_names)
    elif isinstance(operation, IRObjectProperty):
        node = result_link.from_node
        check(node.bl_idname == "GeometryNodeObjectInfo", "IRObjectProperty did not realize as Object Info")
        expected_socket = {"geometry": "Geometry", "location": "Location", "rotation": "Rotation", "scale": "Scale"}[operation.property_name]
        check(result_link.from_socket.name == expected_socket, "Object Info property output changed")
    else:
        raise AssertionError(f"unexpected final contract operation: {type(operation).__name__}")
