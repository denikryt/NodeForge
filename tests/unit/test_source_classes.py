"""Pure compiler contracts for nominal source classes."""

import pytest

from NodeForge.compiler_identities import (
    BindingId, ModuleId, SourceDefinitionRef, module_definition_function_id,
    parse_module_definition_function_id,
)
from NodeForge.errors import CompileError
from NodeForge.nf_types import NFType
from NodeForge.semantic.class_types import (
    ClassType, ClassField, ClassLayout, class_schema_id, class_type_marker,
    physical_type, runtime_type_payload, runtime_type_from_payload,
)
from NodeForge.semantic.callable_contracts import (
    GroupInputContract, GroupOutputContract, GroupInterfaceContract,
    source_argument_type_matches,
)
from NodeForge.semantic.source_callables import (
    serialize_local_signature, deserialize_module_parameter_signature,
)
from NodeForge.semantic.ir import IRValue, IRRepeatState, IRLeafBinding
from NodeForge.semantic.values import (
    ArrayResultShape, RuntimeResultShape, TupleResultShape,
)
from NodeForge.semantic.runtime_bindings import RuntimeBindingSymbol
from NodeForge.semantic.control_flow import require_repeat_state_assignment
from NodeForge.blender.socket_types import socket_type_for_nf_type
from NodeForge.blender.values import Value, DeferredConstant, AbsentOperand


MODULE = ModuleId("ROOT_TEXT", "test:classes")
SHAPE = ClassType(MODULE, "Shape")
LEAF = ClassType(MODULE, "Leaf")


def test_nominal_types_and_physical_transport():
    """Equal declarations match by value; physical Bundle never implies equality."""
    equal = ClassType(MODULE, "Shape")
    foreign = ClassType(ModuleId("ROOT_TEXT", "other"), "Shape")
    assert source_argument_type_matches(SHAPE, equal)
    assert not source_argument_type_matches(SHAPE, foreign)
    assert not source_argument_type_matches(SHAPE, LEAF)
    assert not source_argument_type_matches(NFType.BUNDLE, SHAPE)
    assert not source_argument_type_matches(SHAPE, NFType.BUNDLE)
    assert physical_type(SHAPE) is NFType.BUNDLE
    assert socket_type_for_nf_type(SHAPE) == "NodeSocketBundle"
    assert class_type_marker(SHAPE) == class_type_marker(equal)
    assert class_type_marker(SHAPE) != class_type_marker(foreign)
    assert runtime_type_from_payload(runtime_type_payload(SHAPE)) == SHAPE
    with pytest.raises(ValueError):
        runtime_type_from_payload({"class": {"name": "Shape"}})


def test_schema_digest_transitive_order_and_defaults():
    """Changing nested field layout affects every ancestor; defaults are excluded."""
    shape = ClassLayout(SHAPE, (ClassField("width", NFType.FLOAT), ClassField("depth", NFType.INT)))
    same = ClassLayout(SHAPE, (ClassField("width", NFType.FLOAT, True, 2.0), shape.fields[1]))
    changed = ClassLayout(SHAPE, (ClassField("width", NFType.INT), shape.fields[1]))
    reversed_layout = ClassLayout(SHAPE, tuple(reversed(shape.fields)))
    renamed = ClassLayout(SHAPE, (ClassField("height", NFType.FLOAT), shape.fields[1]))
    original = class_schema_id(shape, {})
    assert class_schema_id(same, {}) == original
    assert all(class_schema_id(layout, {}) != original for layout in (changed, reversed_layout, renamed))
    leaf = ClassLayout(LEAF, (ClassField("a", SHAPE), ClassField("b", SHAPE)))
    assert class_schema_id(leaf, {SHAPE: original}) != class_schema_id(leaf, {SHAPE: class_schema_id(changed, {})})
    with pytest.raises(ValueError, match="nested class schema"):
        class_schema_id(leaf, {})
    with pytest.raises(ValueError):
        ClassField("Type", NFType.STRING)
    with pytest.raises(ValueError):
        ClassField("shape", SHAPE, True, 1)


def test_interface_schemas_are_unique_detached_rows():
    """One prepared schema entry covers several same-class interface sockets."""
    schema = class_schema_id(ClassLayout(SHAPE, (ClassField("x", NFType.FLOAT),)), {})
    first = GroupInputContract("a", "A", SHAPE, None, False, None)
    second = GroupInputContract("b", "B", SHAPE, None, False, None)
    out = GroupOutputContract(0, "Value", SHAPE)
    contract = GroupInterfaceContract((first, second), (out,), ((SHAPE, schema),))
    assert contract.class_schemas == ((SHAPE, schema),)
    for rows in ((), ((LEAF, schema),), ((SHAPE, schema), (SHAPE, schema)), ((SHAPE, "invalid"),)):
        with pytest.raises(ValueError):
            GroupInterfaceContract((first, second), (out,), rows)
    with pytest.raises(ValueError):
        GroupInputContract("a", "A", SHAPE, None, True, None)
    assert GroupInterfaceContract((), ()).class_schemas == ()


def test_canonical_method_owners_and_signature_roundtrips():
    """Methods reuse existing owner JSON; ordinary specialization encoding stays intact."""
    signature = serialize_local_signature(("self", "factor"), {"self": SHAPE, "factor": NFType.FLOAT})
    assert deserialize_module_parameter_signature(signature) == (("self", SHAPE), ("factor", NFType.FLOAT))
    assert serialize_local_signature(("factor",), {"factor": NFType.FLOAT}) == "factor:FLOAT"
    method = module_definition_function_id(SourceDefinitionRef(MODULE, "Shape.point"), signature)
    assert parse_module_definition_function_id(method.stable_key()) == method
    assert method != module_definition_function_id(SourceDefinitionRef(MODULE, "Leaf.point"), signature)
    for bad in ("Shape.", ".point", "Shape.point.extra", "Shape..point"):
        with pytest.raises(ValueError):
            SourceDefinitionRef(MODULE, bad)
    with pytest.raises(CompileError):
        deserialize_module_parameter_signature('v2:[["a","FLOAT"]]')


def test_class_leaf_is_runtime_value_but_never_constant_or_structural_array():
    """Canonical class leaves can cross IR bindings but not absence or array boundaries."""
    equal = ClassType(MODULE, "Shape")
    binding = BindingId("scope", 1)
    value = IRValue(0, SHAPE)
    assert RuntimeBindingSymbol(binding, SHAPE).typ == SHAPE
    assert IRLeafBinding(value, binding, equal).typ == SHAPE
    assert IRRepeatState(binding, "state", SHAPE, True).typ == SHAPE
    require_repeat_state_assignment("state", SHAPE, equal)
    with pytest.raises(CompileError):
        require_repeat_state_assignment("state", SHAPE, NFType.BUNDLE)
    assert TupleResultShape((RuntimeResultShape(SHAPE),)).items[0].typ == SHAPE
    with pytest.raises(CompileError, match="Structural arrays"):
        ArrayResultShape((TupleResultShape((RuntimeResultShape(SHAPE),)),))
    with pytest.raises((CompileError, TypeError)):
        DeferredConstant(SHAPE, 1)
    with pytest.raises(TypeError):
        AbsentOperand(SHAPE, None)
    with pytest.raises(TypeError):
        Value(None, SHAPE)


def test_class_values_rejected_at_external_boundaries():
    """Compiler-owned class leaves cannot be passed to a raw or extension ABI."""
    from NodeForge.semantic.ir import (
        IRArray, IRLiteral, IRTuple, IRCallableKind, IRCallableTarget, IRCall,
        IRCallArgument,
    )
    from NodeForge.blender.raw_nodes import build_materialized_raw_node
    from NodeForge.blender.extension_backend import lower_extension_call

    class_value = IRValue(0, SHAPE)
    with pytest.raises(TypeError, match="runtime literals"):
        IRLiteral(class_value, 0, None)
    with pytest.raises(ValueError, match="Structural arrays"):
        IRArray((IRTuple((class_value,)),))
    with pytest.raises(ValueError, match="boundary"):
        IRCall((IRValue(1, NFType.FLOAT),), 0, IRCallableTarget(IRCallableKind.BUILTIN, "node"),
               (IRCallArgument(None, class_value),))
    backend_value = Value(object(), SHAPE)
    with pytest.raises(CompileError, match="raw node inputs cannot accept class values"):
        build_materialized_raw_node(None, bl_idname="NodeGetBundleItem", props={},
                                    inputs=(("Bundle", backend_value),),
                                    output="Item", typ=NFType.FLOAT, outputs=None)
    with pytest.raises(CompileError, match="extension backend boundary"):
        lower_extension_call(None, None, (backend_value,), 0, 0)



def test_class_parameter_cannot_be_promoted_at_root():
    """Native Bundle socket availability does not authorize a class modifier input."""
    import ast
    from NodeForge.semantic.root_inputs import normalize_promotion, PromotionRequest

    marker = ast.parse("input()", mode="eval").body
    with pytest.raises(CompileError, match="cannot be promoted"):
        normalize_promotion(PromotionRequest(marker, False, None, None),
                            "shape", "Shape", SHAPE, None)
