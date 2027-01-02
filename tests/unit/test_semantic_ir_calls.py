"""Normalized call IR, raw-node contracts and extension dispatch boundaries."""

import dataclasses
from types import MappingProxyType, SimpleNamespace
import pytest
from NodeForge.semantic.constants import (
    TYPE_BOOL,
    TYPE_FLOAT,
    TYPE_GEOMETRY,
    TYPE_INT,
    TYPE_OBJECT,
    TYPE_VECTOR,
)
from NodeForge.core.errors import CompileError, InternalCompilerError
from NodeForge.blender import ir_lowering as blender_ir_lowering
from NodeForge.blender import geometry as geometry_backend
from NodeForge.blender.values import Value
from NodeForge.semantic.group_context import GROUP_CONTEXT_SPECS, GroupContextSlot
from NodeForge.core.compiler_identities import CallSiteId, local_function_id
from NodeForge.semantic.ir import (
    IRCall,
    IRCallArgument,
    IRCallableKind,
    IRCallableTarget,
    IRNamedOutputs,
    IRRawNodeOutputMode,
    IRTuple,
    IRFunctionMaterialization,
    IRFunctionMaterializationMode,
    IRContextRead,
    IRContextWrite,
    IRObjectProperty,
    IRValue,
)
from NodeForge.semantic.call_resolution import ContextReadCallResult, ProjectedCallResult
from NodeForge.semantic.analysis import analyze_expression
from NodeForge.semantic.lowering import lower_analyzed_expression
from semantic_ir_fixture import (
    _SampleLinks,
    _SampleNode,
    _environment,
    _expr,
    _lower,
    _operations,
    _raw_call,
    _sample_index_untyped_socket_compatibility as _sample_index_untyped_socket_compatibility,
)


pytestmark = pytest.mark.unit


def test_function_materialization_ir_is_immutable_hashable_and_blender_independent():
    """Reusable-call materialization semantics stay typed and backend-independent."""
    function_id = local_function_id("owner", "helper", "x:FLOAT")
    call_site = CallSiteId("owner", function_id, 0)
    shared = IRFunctionMaterialization(function_id, IRFunctionMaterializationMode.SHARED)
    unique = IRFunctionMaterialization(function_id, IRFunctionMaterializationMode.UNIQUE, call_site)

    assert shared == IRFunctionMaterialization(function_id, IRFunctionMaterializationMode.SHARED)
    assert len({unique, IRFunctionMaterialization(function_id, IRFunctionMaterializationMode.UNIQUE, call_site)}) == 1
    with pytest.raises(dataclasses.FrozenInstanceError):
        shared.call_site = call_site

    field_names = {field.name for field in dataclasses.fields(IRFunctionMaterialization)}
    assert field_names == {"callee", "mode", "call_site"}


def test_function_materialization_ir_enforces_shared_unique_invariants():
    """Shared calls are callsite-less and unique calls target their exact callee."""
    first = local_function_id("owner", "first", "x:FLOAT")
    second = local_function_id("owner", "second", "x:FLOAT")
    first_site = CallSiteId("owner", first, 0)

    assert IRFunctionMaterialization(first, IRFunctionMaterializationMode.SHARED).call_site is None
    assert IRFunctionMaterialization(first, IRFunctionMaterializationMode.UNIQUE, first_site).call_site == first_site
    with pytest.raises(ValueError):
        IRFunctionMaterialization(first, IRFunctionMaterializationMode.SHARED, first_site)
    with pytest.raises(ValueError):
        IRFunctionMaterialization(first, IRFunctionMaterializationMode.UNIQUE)
    with pytest.raises(ValueError):
        IRFunctionMaterialization(second, IRFunctionMaterializationMode.UNIQUE, first_site)
    with pytest.raises(TypeError):
        IRFunctionMaterialization("first", IRFunctionMaterializationMode.SHARED)


def test_unknown_call_and_permanent_diagnostic_precedence_is_preserved():
    with pytest.raises(CompileError, match=r"Unsupported function: legacy_call"):
        _lower("legacy_call() + (True + 1)")
    with pytest.raises(CompileError, match="Unsupported operation between BOOL and INT"):
        _lower("(True + 1) + legacy_call()")
    with pytest.raises(CompileError, match="Unsupported operation between BOOL and INT"):
        _lower("(True + 1) if 1 else 2")
    with pytest.raises(CompileError, match=r"Unsupported function: legacy_call"):
        _lower("1 < legacy_call() < (True + 1)")


def test_unknown_calls_are_direct_semantic_errors():
    with pytest.raises(CompileError, match="Unsupported function: foo"):
        _lower("foo()")
    with pytest.raises(CompileError, match=r"Unsupported function: legacy_call"):
        _lower("legacy_call(a)", bindings={"a": TYPE_FLOAT})


def test_call_ir_rejects_noncanonical_types_ast_backend_and_mutable_payloads():
    """Call IR admits only NFType values and detached immutable option data."""
    from NodeForge.blender.values import Value

    with pytest.raises(TypeError, match="typ must be an NFType"):
        IRValue(0, "FLOAT")
    with pytest.raises(TypeError, match="IRCallArgument.value"):
        IRCallArgument("x", _expr("x"))
    target = IRCallableTarget(IRCallableKind.BUILTIN, "position")
    result = IRValue(0, TYPE_VECTOR)
    for payload in (_expr("x"), Value(object(), TYPE_FLOAT), [], {}):
        with pytest.raises(TypeError, match="detached immutable IR data"):
            IRCall((result,), 0, target, (), (("payload", payload),))


def test_call_ir_rejects_invalid_structural_members_and_targets():
    """Structural call results and callable targets remain explicit compiler-owned records."""
    with pytest.raises(TypeError, match="IRTuple"):
        IRTuple((object(),))
    with pytest.raises(TypeError, match="members must be IRValue"):
        IRNamedOutputs((("X", object()),))
    with pytest.raises(ValueError, match="unique names"):
        IRNamedOutputs((("X", IRValue(0, TYPE_FLOAT)), ("X", IRValue(1, TYPE_FLOAT))))
    with pytest.raises(TypeError, match="kind must be an IRCallableKind"):
        IRCallableTarget("BUILTIN", "position")
    with pytest.raises(TypeError, match="IRCallableTarget"):
        IRCall((IRValue(0, TYPE_FLOAT),), 0, object(), ())


def test_raw_call_ir_enforces_syntax_mode_and_declared_result_cardinality():
    """Raw-node output protocol is source-mode driven even for one named output."""
    scalar = _raw_call(
        mode=IRRawNodeOutputMode.SINGLE_OUTPUT,
        results=(IRValue(0, TYPE_FLOAT),),
        output="Value",
        typ=TYPE_FLOAT,
    )
    assert scalar.raw_output_mode is IRRawNodeOutputMode.SINGLE_OUTPUT

    named_one = _raw_call(
        mode=IRRawNodeOutputMode.NAMED_OUTPUTS,
        results=(IRValue(0, TYPE_FLOAT),),
        outputs=(("X", "X", TYPE_FLOAT),),
    )
    structural = IRNamedOutputs((("X", named_one.results[0]),))
    assert isinstance(structural, IRNamedOutputs)
    assert structural.get("X") is named_one.results[0]

    with pytest.raises(ValueError, match="result count"):
        _raw_call(
            mode=IRRawNodeOutputMode.NAMED_OUTPUTS,
            results=(IRValue(0, TYPE_FLOAT),),
            outputs=(("X", "X", TYPE_FLOAT), ("Y", "Y", TYPE_FLOAT)),
        )
    with pytest.raises(ValueError, match="unique output aliases"):
        _raw_call(
            mode=IRRawNodeOutputMode.NAMED_OUTPUTS,
            results=(IRValue(0, TYPE_FLOAT), IRValue(1, TYPE_FLOAT)),
            outputs=(("X", "X", TYPE_FLOAT), ("X", "Y", TYPE_FLOAT)),
        )
    with pytest.raises(ValueError, match="exactly one result"):
        _raw_call(
            mode=IRRawNodeOutputMode.SINGLE_OUTPUT,
            results=(IRValue(0, TYPE_FLOAT), IRValue(1, TYPE_FLOAT)),
            output="Value",
            typ=TYPE_FLOAT,
        )
    with pytest.raises(ValueError, match="requires named output metadata"):
        _raw_call(
            mode=IRRawNodeOutputMode.NAMED_OUTPUTS,
            results=(IRValue(0, TYPE_FLOAT),),
            outputs=None,
        )


def test_raw_call_ir_accepts_all_canonical_selector_forms():
    call = _raw_call(
        mode=IRRawNodeOutputMode.NAMED_OUTPUTS,
        results=(IRValue(0, TYPE_FLOAT), IRValue(1, TYPE_FLOAT), IRValue(2, TYPE_FLOAT)),
        outputs=(
            ("named", "Value", TYPE_FLOAT),
            ("positioned", 1, TYPE_FLOAT),
            ("identified", ("identifier", "Value_002"), TYPE_FLOAT),
        ),
        inputs=((0, ("literal", 1.0)), (("identifier", "Value_001"), ("literal", 2.0))),
    )
    assert dict(call.options)["outputs"][2][1] == ("identifier", "Value_002")


@pytest.mark.parametrize(
    "selector",
    ["", True, -1, ("identifier", ""), ("identifier",), ("other", "Value")],
)
def test_raw_call_ir_rejects_noncanonical_output_selectors(selector):
    with pytest.raises((TypeError, ValueError)):
        _raw_call(
            mode=IRRawNodeOutputMode.SINGLE_OUTPUT,
            results=(IRValue(0, TYPE_FLOAT),),
            output=selector,
            typ=TYPE_FLOAT,
        )


def test_raw_call_ir_rejects_duplicate_named_output_selectors():
    with pytest.raises(ValueError, match="unique output selectors"):
        _raw_call(
            mode=IRRawNodeOutputMode.NAMED_OUTPUTS,
            results=(IRValue(0, TYPE_FLOAT), IRValue(1, TYPE_FLOAT)),
            outputs=(("left", 0, TYPE_FLOAT), ("also_left", 0, TYPE_FLOAT)),
        )


def test_raw_call_ir_rejects_noncanonical_or_duplicate_input_selectors():
    with pytest.raises(ValueError, match="canonical socket selectors"):
        _raw_call(
            mode=IRRawNodeOutputMode.SINGLE_OUTPUT,
            results=(IRValue(0, TYPE_FLOAT),),
            output="Value",
            typ=TYPE_FLOAT,
            inputs=((True, ("literal", 1.0)),),
        )
    with pytest.raises(ValueError, match="input selectors must be unique"):
        _raw_call(
            mode=IRRawNodeOutputMode.SINGLE_OUTPUT,
            results=(IRValue(0, TYPE_FLOAT),),
            output="Value",
            typ=TYPE_FLOAT,
            inputs=((0, ("literal", 1.0)), (0, ("literal", 2.0))),
        )


def test_sample_index_uses_ordinary_builtin_call_ir_for_static_and_runtime_indices():
    """Sample Index needs no feature-specific IR for either index representation."""
    static_program = _lower(
        'sample_index(geo, value, 3, domain="face", clamp=True)',
        bindings={"geo": TYPE_GEOMETRY, "value": TYPE_VECTOR},
    )
    static_calls = _operations(static_program, IRCall)
    assert len(static_calls) == 1
    static_call = static_calls[0]
    assert static_call.target.kind is IRCallableKind.BUILTIN
    assert static_call.target.name == "sample_index"
    assert tuple(argument.value.typ for argument in static_call.arguments) == (
        TYPE_GEOMETRY,
        TYPE_VECTOR,
    )
    assert dict(static_call.options) == {
        "index": ("const", 3),
        "domain": "FACE",
        "clamp": True,
    }
    assert tuple(result.typ for result in static_call.results) == (TYPE_VECTOR,)

    runtime_program = _lower(
        "sample_index(geo, value, i)",
        bindings={"geo": TYPE_GEOMETRY, "value": TYPE_INT, "i": TYPE_INT},
    )
    runtime_call = _operations(runtime_program, IRCall)[0]
    assert tuple(argument.value.typ for argument in runtime_call.arguments) == (
        TYPE_GEOMETRY,
        TYPE_INT,
        TYPE_INT,
    )
    assert dict(runtime_call.options)["index"] == ("runtime", 2)
    assert tuple(result.typ for result in runtime_call.results) == (TYPE_INT,)

    import NodeForge.semantic.ir as semantic_ir_module

    assert not hasattr(semantic_ir_module, "IRSampleIndex")


@pytest.mark.parametrize(
    ("source", "bindings", "missing_key"),
    [
        ("sample_index(geo, value, 0)", {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}, "index"),
        ("sample_index(geo, value, 0)", {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}, "domain"),
        ("sample_index(geo, value, 0)", {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}, "clamp"),
        ('capture_attribute(geo, value)', {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}, "domain"),
        ('capture_attribute(geo, value)', {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}, "data_type"),
        ('store_named_attribute(geo, "name", value)', {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}, "domain"),
        ('store_named_attribute(geo, "name", value)', {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}, "data_type"),
        ("transform(geo)", {"geo": TYPE_GEOMETRY}, "translation"),
        ("transform(geo)", {"geo": TYPE_GEOMETRY}, "scale"),
        ("transform(geo)", {"geo": TYPE_GEOMETRY}, "rotation"),
        ("instance_on_points(instance, points)", {"instance": TYPE_GEOMETRY, "points": TYPE_GEOMETRY}, "scale"),
        ("instance_on_points(instance, points)", {"instance": TYPE_GEOMETRY, "points": TYPE_GEOMETRY}, "rotation"),
        ("instance_on_points(instance, points)", {"instance": TYPE_GEOMETRY, "points": TYPE_GEOMETRY}, "realize"),
        ('node("ShaderNodeValue", output="Value", typ=Float)', {}, "bl_idname"),
        ('node("ShaderNodeValue", output="Value", typ=Float)', {}, "props"),
        ('node("ShaderNodeValue", output="Value", typ=Float)', {}, "outputs"),
        ("cube()", {}, "size"),
    ],
)
def test_builtin_backend_rejects_missing_guaranteed_normalized_option(source, bindings, missing_key):
    """Blender lowering never reconstructs source defaults for guaranteed IR options."""
    call = _operations(_lower(source, bindings=bindings), IRCall)[0]
    bad = dataclasses.replace(
        call,
        options=tuple((name, value) for name, value in call.options if name != missing_key),
    )
    operands = [Value(object(), argument.value.typ) for argument in bad.arguments]
    with pytest.raises(KeyError, match=missing_key):
        blender_ir_lowering._lower_builtin_call(SimpleNamespace(group=object()), bad, operands, 0, 0)


def test_raw_call_ir_rejects_missing_inputs_metadata_at_ir_boundary():
    """Raw input selector invariants are authoritative before Blender lowering."""
    call = _operations(_lower('node("ShaderNodeValue", output="Value", typ=Float)'), IRCall)[0]
    with pytest.raises(TypeError, match="inputs metadata must be a tuple"):
        dataclasses.replace(
            call,
            options=tuple((name, value) for name, value in call.options if name != "inputs"),
        )


def test_builtin_backend_consumes_explicit_none_and_frontend_defaults_without_reconstructing_them(monkeypatch):
    """Explicit omission/default values cross IR lowering unchanged and by required key."""
    captures = {}

    def fake_transform(group, geo, *, translation, scale, rotation, x, y):
        captures["transform"] = (translation, scale, rotation)
        return Value(object(), TYPE_GEOMETRY)

    def fake_instances(group, instance, points, *, selection, scale, rotation, realize, x, y):
        captures["instances"] = (selection, scale, rotation, realize)
        return Value(object(), TYPE_GEOMETRY)

    def fake_capture(group, geometry, value, *, selection, domain, data_type, x, y):
        captures["capture"] = (selection, domain, data_type)
        return (Value(object(), TYPE_GEOMETRY), Value(object(), value.typ))

    monkeypatch.setattr(blender_ir_lowering, "_transform_geometry", fake_transform)
    monkeypatch.setattr(blender_ir_lowering, "_instance_on_points", fake_instances)
    monkeypatch.setattr(blender_ir_lowering, "_capture_attribute_geometry", fake_capture)

    for source, bindings in (
        ("transform(geo)", {"geo": TYPE_GEOMETRY}),
        ("instance_on_points(instance, points)", {"instance": TYPE_GEOMETRY, "points": TYPE_GEOMETRY}),
        ("capture_attribute(geo, value)", {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}),
    ):
        call = _operations(_lower(source, bindings=bindings), IRCall)[0]
        operands = [Value(object(), argument.value.typ) for argument in call.arguments]
        blender_ir_lowering._lower_builtin_call(SimpleNamespace(group=object()), call, operands, 0, 0)

    assert captures["transform"] == (None, None, None)
    assert captures["instances"] == (None, None, None, True)
    assert captures["capture"] == (None, "POINT", None)


def test_sample_index_backend_result_parity_is_owned_by_generic_call_storage():
    """Sample Index relies on the ordinary call-result arity/type authority."""
    call = _operations(
        _lower("sample_index(geo, value, 0)", bindings={"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}),
        IRCall,
    )[0]
    materialized = {}
    expected = Value(object(), TYPE_FLOAT)
    blender_ir_lowering._store_call_results(materialized, call, expected)
    assert materialized[call.results[0].id] is expected

    with pytest.raises(CompileError, match="expected type"):
        blender_ir_lowering._store_call_results({}, call, Value(object(), TYPE_INT))
    with pytest.raises(CompileError, match="produced 2 values for 1 results"):
        blender_ir_lowering._store_call_results(
            {}, call, (Value(object(), TYPE_FLOAT), Value(object(), TYPE_FLOAT))
        )


@pytest.mark.parametrize(
    ("value_type", "data_type"),
    [
        (TYPE_FLOAT, "FLOAT"),
        (TYPE_INT, "INT"),
        (TYPE_BOOL, "BOOLEAN"),
        (TYPE_VECTOR, "FLOAT_VECTOR"),
    ],
)
def test_sample_index_backend_helper_realizes_typed_constant_index_without_new_semantics(
    monkeypatch, value_type, data_type
):
    """Physical realization consumes frontend facts and keeps result type frontend-owned."""
    node = _SampleNode()
    created = []

    def new_node(group, bl_idname, x, y):
        created.append((group, bl_idname, x, y))
        return node

    monkeypatch.setattr(geometry_backend, "_new_node", new_node)
    group = SimpleNamespace(links=_SampleLinks())
    geometry = Value(object(), TYPE_GEOMETRY)
    value = Value(object(), value_type)
    result = geometry_backend._sample_index_geometry(
        group,
        geometry,
        value,
        2147483647,
        domain="face",
        clamp=True,
    )

    assert created and created[0][1] == "GeometryNodeSampleIndex"
    assert node.data_type == data_type
    assert node.domain == "FACE"
    assert node.clamp is True
    assert node.inputs["Index"].default_value == 2147483647
    assert result.socket is node.outputs["Value"]
    assert result.typ is value_type
    assert (geometry.socket, node.inputs["Geometry"]) in group.links
    assert (value.socket, node.inputs["Value"]) in group.links


def test_sample_index_backend_helper_links_runtime_int_index(monkeypatch):
    """Runtime Int is linked directly without a cast or constant fallback."""
    node = _SampleNode()
    monkeypatch.setattr(geometry_backend, "_new_node", lambda *_args: node)
    group = SimpleNamespace(links=_SampleLinks())
    runtime_index = Value(object(), TYPE_INT)
    geometry_backend._sample_index_geometry(
        group,
        Value(object(), TYPE_GEOMETRY),
        Value(object(), TYPE_FLOAT),
        runtime_index,
        domain="POINT",
        clamp=False,
    )
    assert (runtime_index.socket, node.inputs["Index"]) in group.links
    assert node.inputs["Index"].default_value is None


@pytest.mark.parametrize(
    ("value_type", "index", "domain", "clamp", "message"),
    [
        (TYPE_OBJECT, 0, "POINT", False, "value supports Float, Int, Bool and Vector"),
        (TYPE_FLOAT, True, "POINT", False, "signed 32-bit"),
        (TYPE_FLOAT, 2147483648, "POINT", False, "signed 32-bit"),
        (TYPE_FLOAT, Value(object(), TYPE_FLOAT), "POINT", False, "index must be Int"),
        (TYPE_FLOAT, 0, "", False, "Unsupported sample_index"),
        (TYPE_FLOAT, 0, "POINT", 1, "clamp= must be a compile-time Bool"),
    ],
)
def test_sample_index_backend_helper_rejects_malformed_inputs_before_node_creation(
    monkeypatch, value_type, index, domain, clamp, message
):
    """The nearest backend boundary rejects malformed internal state before graph mutation."""
    monkeypatch.setattr(
        geometry_backend,
        "_new_node",
        lambda *_args: (_ for _ in ()).throw(AssertionError("node creation must not run")),
    )
    with pytest.raises(CompileError, match=message):
        geometry_backend._sample_index_geometry(
            SimpleNamespace(links=_SampleLinks()),
            Value(object(), TYPE_GEOMETRY),
            Value(object(), value_type),
            index,
            domain=domain,
            clamp=clamp,
        )


def test_sample_index_ir_rejects_unsupported_value_before_ir_emission():
    """Unsupported sampled types never produce a backend-facing Sample Index IR call."""
    with pytest.raises(CompileError, match="value supports Float, Int, Bool and Vector"):
        _lower(
            "sample_index(geo, value, 0)",
            bindings={"geo": TYPE_GEOMETRY, "value": TYPE_OBJECT},
        )


def test_raw_node_semantic_lowering_requires_normalized_output_mode_key():
    """Missing raw output mode is malformed normalized semantics, not source omission."""
    expr = _expr('node("ShaderNodeValue", output="Value", typ=Float)')
    analysis = analyze_expression(expr, _environment())
    fact = analysis.facts[expr]
    call = fact.analyzed_call
    assert call is not None
    assert dict(call.options)["raw_output_mode"] == "SINGLE_OUTPUT"

    bad_call = dataclasses.replace(
        call,
        options=tuple((key, value) for key, value in call.options if key != "raw_output_mode"),
    )
    facts = dict(analysis.facts)
    facts[expr] = dataclasses.replace(fact, analyzed_call=bad_call)
    bad_analysis = dataclasses.replace(analysis, facts=MappingProxyType(facts))
    with pytest.raises(KeyError, match="raw_output_mode"):
        lower_analyzed_expression(expr, bad_analysis)


def test_raw_node_semantic_lowering_maps_both_explicit_output_modes():
    """The strict normalized key still maps to the two established IR enums."""
    single = _operations(
        _lower('node("ShaderNodeValue", output="Value", typ=Float)'),
        IRCall,
    )[0]
    named = _operations(
        _lower('node("ShaderNodeSeparateXYZ", outputs={"X": Float})'),
        IRCall,
    )[0]
    assert single.raw_output_mode is IRRawNodeOutputMode.SINGLE_OUTPUT
    assert named.raw_output_mode is IRRawNodeOutputMode.NAMED_OUTPUTS


def test_call_ir_all_analyzed_runtime_operand_and_result_types_are_nftype():
    """A representative migrated call preserves NFType identity through analysis and IR."""
    program = _lower("length(v) + 1.0", bindings={"v": TYPE_VECTOR})
    calls = _operations(program, IRCall)
    assert len(calls) == 1
    call = calls[0]
    assert all(isinstance(argument.value.typ, type(TYPE_FLOAT)) for argument in call.arguments)
    assert all(isinstance(result.typ, type(TYPE_FLOAT)) for result in call.results)


def test_mixed_core_calls_stay_on_ir_path_and_extension_categories_fail_directly():
    """Semantic Call IR owns core calls while Python extension categories stay behind their explicit boundary."""
    core_cases = [
        ("length(v) + 1.0", {"v": TYPE_VECTOR}),
        ("cube(scale * 2.0)", {"scale": TYPE_FLOAT}),
        ("condition and (length(v) > 0.0)", {"condition": TYPE_BOOL, "v": TYPE_VECTOR}),
        ('node("ShaderNodeValue", output="Value", typ=Float) * gain', {"gain": TYPE_FLOAT}),
        ('node("ShaderNodeSeparateXYZ", outputs={"X": Float}).X', {}),
        ('node("ShaderNodeSeparateXYZ", outputs={"X": Float})["X"]', {}),
        ("capture_attribute(geo, value)[1]", {"geo": TYPE_GEOMETRY, "value": TYPE_FLOAT}),
        ("obj.info().location", {"obj": TYPE_OBJECT}),
    ]
    for source, bindings in core_cases:
        program = _lower(source, bindings=bindings)
        assert program is not None, source
        if source == "obj.info().location":
            assert isinstance(program.operations[-1], IRObjectProperty)
            assert not _operations(program, IRCall)
        else:
            assert _operations(program, IRCall), source

    # Removed v1 SYSTEM/BACKEND_HELPER names are not callable categories in the
    # permanent semantic environment. Recognizable v1 owners are rejected at
    # package discovery before semantic analysis; unregistered names are ordinary errors.
    with pytest.raises(CompileError, match=r"Unsupported function: system_constructor"):
        _lower("system_constructor() + 1.0")
    with pytest.raises(CompileError, match=r"Unsupported function: backend_helper"):
        _lower("backend_helper(x) + 1.0", bindings={"x": TYPE_FLOAT})


def test_grid_is_semantic_ir_capable_and_grid_uv_requires_available_context():
    """Grid writes explicit hidden UV context through the permanent semantic path."""
    grid = _lower("grid(4, 3)")
    assert grid is not None
    calls = _operations(grid, IRCall)
    assert len(calls) == 1
    assert tuple(value.typ for value in calls[0].results) == (TYPE_GEOMETRY, TYPE_VECTOR)
    writes = _operations(grid, IRContextWrite)
    assert len(writes) == 1 and writes[0].slot is GroupContextSlot.GRID_UV
    assert grid.result.typ is TYPE_GEOMETRY

    with pytest.raises(CompileError, match=r"grid_uv\(\) requires a preceding grid\(width, height\) call"):
        _lower("grid_uv()")


def test_group_context_ir_and_call_contract_invariants():
    """Context slots and projected calls reject type/index drift before backend lowering."""
    assert GROUP_CONTEXT_SPECS[GroupContextSlot.CURRENT_GEOMETRY].typ is TYPE_GEOMETRY
    assert GROUP_CONTEXT_SPECS[GroupContextSlot.GRID_UV].typ is TYPE_VECTOR

    geometry = IRValue(0, TYPE_GEOMETRY)
    vector = IRValue(1, TYPE_VECTOR)
    assert IRContextRead(geometry, 0, GroupContextSlot.CURRENT_GEOMETRY).result is geometry
    assert IRContextWrite(0, GroupContextSlot.GRID_UV, vector).value is vector
    with pytest.raises(TypeError):
        IRContextRead(vector, 0, GroupContextSlot.CURRENT_GEOMETRY)
    with pytest.raises(TypeError):
        IRContextWrite(0, GroupContextSlot.CURRENT_GEOMETRY, vector)
    with pytest.raises(ValueError):
        IRContextRead(geometry, -1, GroupContextSlot.CURRENT_GEOMETRY)
    with pytest.raises(ValueError):
        IRContextWrite(-1, GroupContextSlot.GRID_UV, vector)

    projected = ProjectedCallResult(
        (TYPE_GEOMETRY, TYPE_VECTOR), 0, ((GroupContextSlot.GRID_UV, 1),)
    )
    assert projected.exposed_index == 0
    with pytest.raises(ValueError):
        ProjectedCallResult((TYPE_GEOMETRY,), 1)
    with pytest.raises(ValueError):
        ProjectedCallResult((TYPE_GEOMETRY,), 0, ((GroupContextSlot.CURRENT_GEOMETRY, 1),))
    with pytest.raises(TypeError):
        ProjectedCallResult((TYPE_GEOMETRY,), 0, ((GroupContextSlot.GRID_UV, 0),))
    assert ContextReadCallResult(GroupContextSlot.GRID_UV, TYPE_VECTOR).typ is TYPE_VECTOR
    with pytest.raises(TypeError):
        ContextReadCallResult(GroupContextSlot.GRID_UV, TYPE_FLOAT)


@pytest.mark.parametrize(
    ("changes", "error", "message"),
    [
        ({"depth": True, "target": None, "results": ()}, ValueError,
         "IRCall.depth must be a non-negative integer"),
        ({"results": (), "target": None}, TypeError,
         "IRCall requires one or more IRValue results"),
        ({"arguments": (object(),), "options": (("bad", []),)}, TypeError,
         "IRCall arguments must be IRCallArgument records"),
        ({"options": (("same", 1), ("same", [])), "result_names": ()}, TypeError,
         "IRCall option values must be detached immutable IR data"),
    ],
)
def test_ir_call_common_first_failure_precedes_later_invalid_fields(changes, error, message):
    """Common fields and each option value retain precedence over deferred checks."""
    fields = dict(results=(IRValue(0, TYPE_FLOAT),), depth=0,
                  target=IRCallableTarget(IRCallableKind.BUILTIN, "add"), arguments=())
    fields.update(changes)
    with pytest.raises(error) as caught:
        IRCall(**fields)
    assert str(caught.value) == message


@pytest.mark.parametrize(
    ("inputs", "outputs", "error", "message"),
    [
        (None, (("same", 0, TYPE_FLOAT), ("same", 0, TYPE_FLOAT)), TypeError,
         "raw node IRCall inputs metadata must be a tuple"),
        ((), (("same", 0, TYPE_FLOAT), ("same", 0, TYPE_FLOAT)), ValueError,
         "NAMED_OUTPUTS raw node IRCall requires unique output aliases"),
        ((), (("same", 0, TYPE_FLOAT), ("same", 0, "FLOAT")), TypeError,
         "NAMED_OUTPUTS types must be NFType members"),
        ((), (("first", 0, TYPE_FLOAT), ("second", 0, TYPE_FLOAT)), ValueError,
         "NAMED_OUTPUTS raw node IRCall requires unique output selectors"),
    ],
)
def test_raw_call_first_failure_precedes_duplicate_and_arity_checks(inputs, outputs, error, message):
    """Input and row guards run before duplicate aliases, selectors and result arity."""
    with pytest.raises(error) as caught:
        _raw_call(mode=IRRawNodeOutputMode.NAMED_OUTPUTS,
                  results=(IRValue(0, TYPE_FLOAT),), inputs=inputs, outputs=outputs)
    assert str(caught.value) == message


def test_single_raw_names_fail_before_wrong_result_count():
    """Single-output name rejection precedes arity and missing output metadata."""
    with pytest.raises(ValueError) as caught:
        IRCall((IRValue(0, TYPE_FLOAT), IRValue(1, TYPE_FLOAT)), 0,
               IRCallableTarget(IRCallableKind.BUILTIN, "node"), (),
               (("inputs", ()),), IRRawNodeOutputMode.SINGLE_OUTPUT,
               result_names=("first", "second"))
    assert str(caught.value) == "SINGLE_OUTPUT raw node IRCall cannot carry named results"


def _root_input_raw_call(input_spec, arguments=()):
    """Build one normalized Group Input read for endpoint lifecycle regression tests."""
    return IRCall(
        (IRValue(2, TYPE_FLOAT),), 0, IRCallableTarget(IRCallableKind.BUILTIN, "node"), arguments,
        (("bl_idname", "NodeGroupInput"), ("props", ()), ("inputs", ((0, input_spec),)),
         ("outputs", None), ("output", 0), ("typ", TYPE_FLOAT)),
        IRRawNodeOutputMode.SINGLE_OUTPUT,
    )


def test_raw_group_input_reuses_one_endpoint_and_keeps_operand_identity(monkeypatch):
    """Repeated authorized reads share one node and forward the original deferred operand."""
    from NodeForge.blender.values import DeferredConstant

    group = SimpleNamespace(nodes=[])
    endpoint = blender_ir_lowering.RootInputEndpoint()
    context = SimpleNamespace(group=group, root_input_endpoint=endpoint)
    operand = DeferredConstant(TYPE_FLOAT, 3.0)
    operation = _root_input_raw_call(("runtime", 0), (IRCallArgument(None, IRValue(1, TYPE_FLOAT)),))
    node = SimpleNamespace(bl_idname="NodeGroupInput")
    value = Value(SimpleNamespace(node=node), TYPE_FLOAT)
    calls = []

    def build(target, **kwargs):
        """Record the sole node creation and its operand identity."""
        assert target is group and kwargs["bl_idname"] == "NodeGroupInput"
        assert kwargs["inputs"][0][1] is operand
        calls.append("build")
        group.nodes.append(node)
        return value

    def read(selected, **kwargs):
        """Observe reuse of the captured endpoint without another node creation."""
        assert selected is node and kwargs["inputs"][0][1] is operand
        calls.append("read")
        return value

    monkeypatch.setattr(blender_ir_lowering, "build_materialized_raw_node", build)
    monkeypatch.setattr(blender_ir_lowering, "read_existing_raw_group_input", read)
    assert blender_ir_lowering._lower_builtin_call(context, operation, [operand], 10, 20) is value
    assert blender_ir_lowering._lower_builtin_call(context, operation, [operand], 30, 40) is value
    assert endpoint.node is node and endpoint.created_by_attempt is True
    assert group.nodes == [node] and calls == ["build", "read"]


@pytest.mark.parametrize(
    ("mode", "error", "message"),
    [
        ("invalid", InternalCompilerError, "Internal error: unknown raw-node input mode 'invalid'"),
        ("literal", CompileError, "Root stage contains an unauthorized Group Input"),
    ],
)
def test_raw_operands_fail_before_group_input_authorization(monkeypatch, mode, error, message):
    """Operand normalization retains precedence over unauthorized endpoint adoption."""
    group = SimpleNamespace(nodes=[SimpleNamespace(bl_idname="NodeGroupInput")])
    endpoint = blender_ir_lowering.RootInputEndpoint()
    context = SimpleNamespace(group=group, root_input_endpoint=endpoint)

    def unexpected(*args, **kwargs):
        """Reject any attempted mutation before raw input and authority validation."""
        raise AssertionError("unauthorized Group Input reached construction")

    monkeypatch.setattr(blender_ir_lowering, "build_materialized_raw_node", unexpected)
    operation = _root_input_raw_call((mode, 1.0))
    with pytest.raises(error) as caught:
        blender_ir_lowering._lower_builtin_call(context, operation, [], 0, 0)
    assert str(caught.value) == message
    assert endpoint.node is None and endpoint.created_by_attempt is False
    assert len(group.nodes) == 1


def test_raw_group_input_build_failure_does_not_publish_endpoint(monkeypatch):
    """A failed native creation leaves the endpoint unselected for outer rollback."""
    endpoint = blender_ir_lowering.RootInputEndpoint()
    context = SimpleNamespace(group=SimpleNamespace(nodes=[]), root_input_endpoint=endpoint)
    failure = RuntimeError("native Group Input creation failed")

    def fail(*args, **kwargs):
        """Inject the physical failure before the endpoint publication point."""
        raise failure

    monkeypatch.setattr(blender_ir_lowering, "build_materialized_raw_node", fail)
    with pytest.raises(RuntimeError) as caught:
        blender_ir_lowering._lower_builtin_call(context, _root_input_raw_call(("literal", 1.0)), [], 0, 0)
    assert caught.value is failure
    assert endpoint.node is None and endpoint.created_by_attempt is False
