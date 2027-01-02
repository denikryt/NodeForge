"""Shared immutable environments, IR builders and backend doubles for IR tests."""

import ast
from types import MappingProxyType
import pytest
from NodeForge.semantic.compile_time import CompileTimeSnapshot
from NodeForge.semantic.constants import TYPE_OBJECT
from NodeForge.blender import ir_lowering as blender_ir_lowering
from NodeForge.blender import geometry as geometry_backend
from NodeForge.blender.values import Value
from NodeForge.core.compiler_identities import BindingId
from NodeForge.semantic.ir import (
    IRCall,
    IRCallableKind,
    IRCallableTarget,
    IRLiteral,
    IRProgram,
    IRValue,
)
from NodeForge.semantic.builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from NodeForge.semantic.call_resolution import CallableEnvironment
from NodeForge.semantic.analysis import (
    RuntimeBindingSymbol,
    SemanticEnvironment,
    analyze_expression,
    build_semantic_constant_snapshot,
)
from NodeForge.semantic.values import (
    ObjectInfoState,
    ObjectSemanticId,
    ObjectSemanticSnapshot,
    StructuralArraySnapshot,
)
from NodeForge.semantic.lowering import lower_analyzed_expression


def _empty_callable_environment():
    """Return an empty immutable callable namespace for non-call semantic tests."""
    return CallableEnvironment(frozenset(), {}, {}, {})


_TEST_BINDING_LOCAL_IDS = {}


def _test_binding_id(name):
    """Return one stable test binding-slot identity across independent programs."""
    local_id = _TEST_BINDING_LOCAL_IDS.setdefault(name, len(_TEST_BINDING_LOCAL_IDS))
    return BindingId("test-owner", local_id)


def _expr(source):
    """Parse one expression fixture."""
    return ast.parse(source, mode="eval").body


def _environment(*, bindings=None, consts=None, labels=None, backend_helpers=(), builtins=None, systems=None, local_functions=None, imported_functions=None, object_registry=True, structural_arrays=None):
    """Build one immutable semantic environment for pure IR tests.

    Object-focused frontend tests opt into the same persistent registry that
    ``lower_basic_body()`` owns.
    """
    from types import MappingProxyType, SimpleNamespace

    semantic_constants, const_eval_values = build_semantic_constant_snapshot(CompileTimeSnapshot(consts or {}))
    runtime_bindings = {
        name: RuntimeBindingSymbol(_test_binding_id(name), typ)
        for name, typ in (bindings or {}).items()
    }
    object_semantics = None
    if object_registry:
        object_ids = {}
        states = {}
        next_id = 0
        for symbol in runtime_bindings.values():
            if symbol.typ is TYPE_OBJECT:
                object_id = ObjectSemanticId(next_id)
                next_id += 1
                object_ids[symbol.binding_id] = object_id
                states[object_id] = ObjectInfoState()
        object_semantics = ObjectSemanticSnapshot(object_ids, states, next_id)
    return SemanticEnvironment(
        MappingProxyType(runtime_bindings),
        semantic_constants,
        const_eval_values,
        MappingProxyType(dict(labels or {})),
        callable_environment=CallableEnvironment(
            frozenset(IR_CAPABLE_BUILTIN_NAMES) if builtins is None else frozenset(builtins),
            local_functions or {},
            imported_functions or {},
            systems or {},
        ),
        structural_arrays=structural_arrays or StructuralArraySnapshot({}, {}),
        object_semantics=object_semantics,
    )


def _lower(source, *, bindings=None, consts=None, labels=None, backend_helpers=(), builtins=None, systems=None, local_functions=None, imported_functions=None, object_registry=True):
    """Analyze and lower one source expression through the pure frontend phases."""
    expr = _expr(source)
    analysis = analyze_expression(
        expr,
        _environment(bindings=bindings, consts=consts, labels=labels, backend_helpers=backend_helpers, builtins=builtins, systems=systems, local_functions=local_functions, imported_functions=imported_functions, object_registry=object_registry),
    )
    return lower_analyzed_expression(expr, analysis)


def _operations(program, operation_type):
    """Return operations of one concrete IR record type."""
    return [operation for operation in program.operations if isinstance(operation, operation_type)]


def _producer_map(program):
    """Map program-local result IDs to the operations that produce them."""
    return {operation.result.id: operation for operation in program.operations}


def _literal_program(typ, value):
    """Build one single-literal program for structured control-flow invariant tests."""
    result = IRValue(0, typ)
    return IRProgram((IRLiteral(result, 0, value),), result)


def _backend_context(backend, bindings=None, group=None):
    """Build an immutable explicit backend context for unit lowering tests."""
    from types import MappingProxyType, SimpleNamespace

    return backend.BlenderIRLoweringContext(
        object() if group is None else group,
        MappingProxyType(dict(bindings or {})),
    )


def _backend_bindings(bindings):
    """Map source-ordered test bindings to the BindingIds emitted by _environment()."""
    return {
        _test_binding_id(name): value
        for name, value in bindings.items()
    }


def _raw_call(*, mode, results, outputs=None, output=None, typ=None, inputs=(), options=()):
    """Construct one hand-authored raw-node IR call for invariant tests."""
    base = (
        ("bl_idname", "ShaderNodeSeparateXYZ"),
        ("props", ()),
        ("inputs", inputs),
        ("raw_output_mode", mode.value),
        ("output", output),
        ("typ", typ),
        ("outputs", outputs),
    )
    return IRCall(
        tuple(results),
        0,
        IRCallableTarget(IRCallableKind.BUILTIN, "node"),
        (),
        base + tuple(options),
        mode,
        result_names=tuple(row[0] for row in outputs) if outputs else None,
    )


class _SampleSocket:
    """Minimal named Sample Index socket for helper-boundary unit coverage."""

    def __init__(self, name):
        self.name = name
        self.default_value = None


@pytest.fixture(autouse=True)
def _sample_index_untyped_socket_compatibility(monkeypatch):
    """Sample Index helper unit stubs lack Blender RNA ownership/type metadata.

    The dedicated Blender tests exercise strict deliver_input validation.
    """
    original = geometry_backend.deliver_input
    from NodeForge.blender import input_delivery
    require_original = blender_ir_lowering.require_output

    def mock_require_output(group, operand, *, context="constant", allow_native_conversion=False):
        from NodeForge.blender.values import DeferredConstant
        if not hasattr(group, "bl_rna"):
            if isinstance(operand, Value):
                return operand
            if isinstance(operand, DeferredConstant):
                return Value(object(), operand.typ)
        return require_original(group, operand, context=context,
                                allow_native_conversion=allow_native_conversion)

    monkeypatch.setattr(blender_ir_lowering, "require_output", mock_require_output)
    monkeypatch.setattr(input_delivery, "require_output", mock_require_output)

    def mock_sample_delivery(group, socket, operand, *, context="node input"):
        if isinstance(socket, _SampleSocket):
            if isinstance(operand, Value):
                group.links.new(operand.socket, socket)
            else:
                socket.default_value = operand.value if hasattr(operand, "value") else operand
            return None
        return original(group, socket, operand, context=context)

    monkeypatch.setattr(geometry_backend, "deliver_input", mock_sample_delivery)


class _SampleNode:
    """Sample Index stand-in that exposes dynamic sockets only after data_type is set."""

    def __init__(self):
        self._data_type = None
        self.domain = None
        self.clamp = None
        self._inputs = {name: _SampleSocket(name) for name in ("Geometry", "Value", "Index")}
        self.outputs = {"Value": _SampleSocket("Value")}

    @property
    def data_type(self):
        return self._data_type

    @data_type.setter
    def data_type(self, value):
        self._data_type = value

    @property
    def inputs(self):
        if self._data_type is None:
            raise AssertionError("Sample Index sockets accessed before data_type")
        return self._inputs


class _SampleLinks(list):
    """Record links made by the Sample Index helper."""

    def new(self, source, target):
        self.append((source, target))
