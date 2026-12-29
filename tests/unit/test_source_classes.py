"""Pure compiler contracts for nominal source classes."""

import json
from types import SimpleNamespace

import pytest

from NodeForge.core.compiler_identities import (
    _canonical_json, BindingId, ModuleId, SourceDefinitionRef, module_definition_function_id,
    parse_module_definition_function_id,
)
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.core.class_types import (
    ClassType, ClassField, ClassLayout, class_schema_id, class_type_marker,
    physical_type, runtime_type_payload, runtime_type_from_payload,
)
from NodeForge.semantic.class_socket_contracts import (
    CLASS_SOCKET_CONTRACT_PROP, FUNCTION_INTERFACE_CONTRACT_PROP,
    interface_contract_payload, read_class_socket_contracts, write_class_socket_contracts,
)
from NodeForge.semantic.callable_contracts import GroupInputContract, GroupOutputContract, GroupInterfaceContract
from NodeForge.core.class_types import source_argument_type_matches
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


def _preflight(source, module=MODULE, session=None):
    from NodeForge.semantic.source_modules import parse_source_module
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    if session is None:
        session = SourceCallableSession(resolved_environment=None)
    snapshot = parse_source_module(source, module)
    session.preflight_module_contracts(snapshot)
    return snapshot, session


def test_class_declarations_forward_refs_defaults_and_methods():
    snapshot, session = _preflight("""
scale = 2.0
class Leaf:
    shape: Shape
    height: Float = scale
    def translate(self, other: Shape) -> Leaf:
        return self

class Shape:
    width: Float = scale + 1.0

scale = 4.0
def identity(x: Leaf) -> Leaf:
    return x
""")
    assert tuple(snapshot.classes) == ("Leaf", "Shape")
    assert tuple(snapshot.definitions) == ("identity",)
    assert snapshot.definition(snapshot.definition_ref("Leaf.translate")).name == "translate"
    leaf = session.class_layouts[LEAF]
    assert leaf.fields[0].typ == SHAPE
    assert leaf.fields[1].default == 4.0
    assert session.class_layouts[SHAPE].fields[0].default == 5.0
    assert session.resolve_class_layout(LEAF) is leaf
    assert len(session.class_schema_ids) == 2


@pytest.mark.parametrize("source, message", [
    ("class Shape:\n    Type: Float", "Invalid field"),
    ("class Shape:\n    width: Float\n    width: Int", "Duplicate class member"),
    ("class Shape:\n    shape: Shape", "Recursive class fields"),
    ("class Shape:\n    shape: Missing", "unknown class"),
    ("class Shape:\n    width: Float = missing", "compile-time default"),
    ("class Shape:\n    def point(self):\n        return 1", "at least one field"),
    ("class Shape:\n    width: Float\n    def point(x: Float):\n        return x", "first self"),
    ("class Shape:\n    data: Bundle = 1", "does not own a semantic group input default"),
    ("class Shape:\n    data: Float\ndef identity(shape: Shape = None):\n    return shape", "cannot have a default"),
])
def test_invalid_class_contracts(source, message):
    with pytest.raises(CompileError, match=message):
        _preflight(source)


def test_raw_bundle_field_has_exact_logical_type():
    """A raw Bundle remains a native type, distinct from a nominal class."""
    snapshot, session = _preflight("class Shape:\n    width: Float\nclass Wrapper:\n    data: Bundle")
    shape = snapshot.classes["Shape"].typ
    wrapper = snapshot.classes["Wrapper"].typ
    layout = session.class_layouts[wrapper]
    assert layout.fields[0].typ is NFType.BUNDLE
    assert not source_argument_type_matches(NFType.BUNDLE, shape)
    typed = ClassLayout(wrapper, (ClassField("data", shape),))
    assert class_schema_id(typed, session.class_schema_ids) != session.class_schema_ids[wrapper]


def test_class_marker_is_computed_once_per_prepared_layout(monkeypatch):
    """One session reuses the detached marker across resolutions of a class."""
    from NodeForge.core import class_types

    calls = []
    original = class_types.class_type_marker

    def marker(typ):
        calls.append(typ)
        return original(typ)

    monkeypatch.setattr(class_types, "class_type_marker", marker)
    snapshot, session = _preflight("class Shape:\n    width: Float = 1.0")
    typ = snapshot.classes["Shape"].typ
    layout = session.resolve_class_layout(typ)
    assert session.resolve_class_layout(typ) is layout
    assert layout.type_marker == original(typ)
    assert calls == [typ]
    for source in ("class Shape:\n    width: Float = 2.0", "class Shape:\n    width: Int"):
        _, edited = _preflight(source)
        assert edited.resolve_class_layout(typ).type_marker == layout.type_marker
    foreign = ClassLayout(ClassType(ModuleId("ROOT_TEXT", "foreign"), "Shape"), layout.fields)
    assert foreign.type_marker != layout.type_marker


def test_class_only_package_owner_type_lookup():
    from NodeForge.semantic.source_environment import ResolvedPackageNamespace
    from NodeForge.semantic.source_modules import parse_source_module
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    module = ModuleId("PACKAGE", "shape.nf", "flora")
    owner = parse_source_module("class Shape:\n    width: Float", module)
    typ = owner.classes["Shape"].typ
    namespace = ResolvedPackageNamespace(
        "flora", "flora", "Flora", "1", {},
        class_exports={"shape.Shape": typ}, source_modules={module: owner},
    )
    from types import SimpleNamespace
    env = SimpleNamespace(package_by_import_name=lambda name: namespace if name == "flora" else None)
    session = SourceCallableSession(resolved_environment=env)
    _, session = _preflight("from packages import flora as f\nclass Leaf:\n    shape: f.shape.Shape", session=session)
    assert session.class_layouts[LEAF].fields[0].typ == typ
    assert not namespace.canonical_records()
    assert namespace.find_class("Shape") == typ


def _local_class_environment(tmp_path, files):
    from NodeForge.environment import catalog
    from NodeForge.core.local_index import LocalSourceIndex
    from NodeForge.semantic.source_environment import ResolvedCatalog
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    for name, source in files.items():
        (tmp_path / name).write_text(source)
    index = LocalSourceIndex.from_discovery(*catalog.discover_local_sources((tmp_path,), ()))
    return ResolvedEnvironment({
        "local": ResolvedCatalog("local", {}, local_index=index),
        "examples": ResolvedCatalog("examples", {}),
        "functions": ResolvedCatalog("functions", {}),
    })


def test_mutual_imports_with_finite_layout_and_lazy_dependencies(tmp_path):
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    env = _local_class_environment(tmp_path, {
        "a.nf": "from local import b\nfrom local import missing\nclass Shape:\n    width: Float\n    def leaf(self) -> b.Leaf:\n        return b.Leaf(self)",
        "b.nf": "from local import a\nclass Leaf:\n    shape: a.Shape",
    })
    session = SourceCallableSession(resolved_environment=env)
    snapshot, _ = _preflight("from local.a import Shape as S\nclass Container:\n    shape: S", session=session)
    container = session.class_layouts[snapshot.classes["Container"].typ]
    shape = container.fields[0].typ
    owner = session.module_snapshots[shape.module]
    session.preflight_module_contracts(owner)
    assert len(session.class_layouts) == 3
    assert session.class_layouts[shape].fields[0].typ is NFType.FLOAT
    with pytest.raises(CompileError, match="missing"):
        session.callable_environment_for_module(owner)


@pytest.mark.parametrize("other_name", ["Leaf", "Shape"])
def test_cross_module_class_field_cycle(tmp_path, other_name):
    """Diagnose canonical module origins and field edges, even for equal names."""
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    env = _local_class_environment(tmp_path, {
        "a.nf": f"from local import b\nclass Shape:\n    child: b.{other_name}",
        "b.nf": f"from local import a\nclass {other_name}:\n    parent: a.Shape",
    })
    session = SourceCallableSession(resolved_environment=env)
    with pytest.raises(CompileError, match="Recursive class fields") as error:
        _preflight("from local import a\nclass Container:\n    value: a.Shape", session=session)
    message = str(error.value)
    assert "a.nf" in message and "b.nf" in message
    assert ").child" in message and ").parent" in message
    assert not session._active_class_layouts


def test_same_name_classes_and_aliases_are_nominal(tmp_path):
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    env = _local_class_environment(tmp_path, {
        "a.nf": "class Shape:\n    width: Float",
        "b.nf": "class Shape:\n    width: Float",
    })
    session = SourceCallableSession(resolved_environment=env)
    snap, _ = _preflight("""
from local.a import Shape as First
from local import a
from local.b import Shape as Second
class Container:
    first: First
    alias: a.Shape
    second: Second
""", session=session)
    fields = session.class_layouts[snap.classes["Container"].typ].fields
    assert fields[0].typ == fields[1].typ
    assert fields[0].typ != fields[2].typ
    bindings, _ = session.callable_environment_for_module(snap)
    assert bindings.class_types["First"] == fields[0].typ
    assert bindings.class_types["Second"] == fields[2].typ


def test_field_store_target_is_a_write_to_the_root_binding():
    import ast
    from NodeForge.semantic.parsing import class_store_target
    from NodeForge.semantic.parsing import _assigned_names, _binding_names
    from NodeForge.semantic.residualization import _flat_assignment_names
    stmt = ast.parse("leaf.shape.width = 2").body[0]
    assert class_store_target(stmt.targets[0]) == ("leaf", ("shape", "width"))
    assert _assigned_names([stmt]) == _binding_names([stmt]) == {"leaf"}
    assert _flat_assignment_names(stmt.targets[0]) == ("leaf",)
    for source in ("Shape().width", "leaf[0].width", "leaf"):
        with pytest.raises(CompileError):
            class_store_target(ast.parse(source, mode="eval").body)


def test_class_interface_schema_changes_without_changing_pass_through_ir():
    from NodeForge.core.compiler_identities import GroupCompilationIdentity
    from NodeForge.semantic.source_modules import parse_source_module
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.semantic.function_bodies import compile_function_definition
    from NodeForge.semantic.source_environment import ResolvedCatalog
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    env = ResolvedEnvironment({name: ResolvedCatalog(name, {}) for name in ("functions", "examples", "local")})
    source = "class Shape:\n    width: Float\nclass Leaf:\n    shape: Shape\ndef identity(value: Leaf) -> Leaf:\n    return value"
    def prepare(text):
        snapshot = parse_source_module(text, MODULE)
        session = SourceCallableSession(resolved_environment=env)
        callable_environment, values = session.callable_environment_for_module(snapshot)
        return compile_function_definition(snapshot.definitions["identity"],
            compilation_identity=GroupCompilationIdentity(None, "owner", "definition", "declaration"),
            callable_environment=callable_environment, resolved_environment=env,
            compile_time_values=values, source_callable_session=session)
    first = prepare(source)
    second = prepare(source.replace("Float", "Int"))
    assert first.body == second.body
    assert first.interface.inputs == second.interface.inputs
    assert first.interface.outputs == second.interface.outputs
    assert len(first.interface.class_schemas) == 1
    assert first.interface.class_schemas[0][0] == second.interface.class_schemas[0][0] == LEAF
    assert first.interface.class_schemas != second.interface.class_schemas


def test_method_vertices_are_dependency_only():
    from NodeForge.semantic.source_modules import (
        parse_source_module, resolve_source_module, resolve_source_call_graph,
    )
    snap = parse_source_module("""
class Shape:
    width: Float
    def value(self) -> Float:
        return helper(self.width)
def helper(x: Float) -> Float:
    return x
def entry(x: Float) -> Float:
    return x
""", MODULE)
    graph = resolve_source_call_graph(resolve_source_module(snap))
    assert set(item.name for item in graph.vertices) == {"Shape.value", "helper", "entry"}
    assert [(a.name, b.name) for a, b in graph.edges] == [("Shape.value", "helper")]
    assert tuple(item.name for item in graph.entries) == ("entry",)


def test_class_control_flow_ir_requires_exact_nominal_type():
    """A Bundle socket mapping cannot make unrelated logical operands interchangeable."""
    from NodeForge.semantic.ir import IRBranchMerge, IRConditional
    other = ClassType(MODULE, "Other")
    equal = ClassType(MODULE, "Shape")
    condition = IRValue(0, NFType.BOOL)
    left = IRValue(1, SHAPE)
    right = IRValue(2, equal)
    result = IRValue(3, SHAPE)
    assert IRConditional(result, 0, condition, left, right).result.typ == SHAPE
    assert IRBranchMerge(BindingId("scope", 1), "shape", SHAPE).typ == SHAPE
    for typ in (other, NFType.BUNDLE):
        with pytest.raises(ValueError, match="same logical type"):
            IRConditional(result, 0, condition, left, IRValue(2, typ))
        with pytest.raises(ValueError, match="same logical type"):
            IRConditional(IRValue(3, typ), 0, condition, left, right)


def test_repeat_mutation_discovery_deduplicates_nested_field_and_root_writes():
    """Nested field targets carry the outer record once, in first-write order."""
    import ast
    from NodeForge.semantic.control_flow import repeat_mutation_names
    statements = ast.parse("""
leaf.dimensions.width = 2.0
if flag:
    leaf = other
else:
    for j in repeat_range(2):
        leaf.dimensions.height = 4.0
        other.width = 1.0
leaf.dimensions.height = 3.0
""").body
    assert repeat_mutation_names(statements) == ("leaf", "other")


@pytest.mark.parametrize("explicit_self", [False, True])
def test_method_call_analyzes_receiver_once_before_binding(explicit_self):
    """A constructor receiver is reused, and explicit self fails before argument analysis."""
    import ast

    from NodeForge.core.compiler_identities import CallSiteId
    from NodeForge.semantic.source_environment import ResolvedCatalog
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    from NodeForge.semantic.analysis import ExpressionAnalyzer, SemanticEnvironment
    from NodeForge.semantic.call_resolution import CallableKind
    from NodeForge.semantic.source_callable_session import SourceCallableSession

    resolved_environment = ResolvedEnvironment({
        name: ResolvedCatalog(name, {}) for name in ("functions", "examples", "local")
    })
    session = SourceCallableSession(resolved_environment=resolved_environment)
    snapshot, session = _preflight("""
class Shape:
    width: Float
    def measure(self, offset: Float) -> Float:
        return self.width + offset
""", session=session)
    callable_environment, _ = session.callable_environment_for_module(snapshot)
    allocated = []

    def allocate(callee):
        """Record each unique source-call occurrence."""
        occurrence = CallSiteId("test:receiver", callee, len(allocated))
        allocated.append(occurrence)
        return occurrence

    environment = SemanticEnvironment(
        {
            "width": RuntimeBindingSymbol(BindingId("test:receiver", 0), NFType.FLOAT),
            "offset": RuntimeBindingSymbol(BindingId("test:receiver", 1), NFType.FLOAT),
        },
        {}, {}, {}, callable_environment,
        source_callable_session=session,
        source_call_site_allocator=allocate,
    )
    extra = ", self=missing" if explicit_self else ""
    root = ast.parse(f"Shape(width).measure(offset, __unique__=True{extra})", mode="eval").body
    receiver = root.func.value
    visited = []

    class RecordingAnalyzer(ExpressionAnalyzer):
        """Track visits made during this expression's analysis."""

        def analyze(self, node):
            """Record the original node before delegating."""
            visited.append(node)
            return super().analyze(node)

    analyzer = RecordingAnalyzer(environment)
    if explicit_self:
        with pytest.raises(CompileError, match="cannot accept an explicit self argument"):
            analyzer.run(root)
        assert visited == [root, receiver, receiver.args[0]]
        assert allocated == []
        assert not session.prepared
    else:
        analysis = analyzer.run(root)
        fact = analysis.facts[root]
        assert visited == [root, receiver, receiver.args[0], root.args[0]]
        assert tuple(analysis.facts) == (receiver.args[0], receiver, root.args[0], root)
        assert fact.analyzed_call.target.kind is CallableKind.MODULE_DEFINITION
        assert fact.call_operand_nodes == (receiver, root.args[0])
        assert len(allocated) == 1
        assert fact.analyzed_call.materialization.call_site == allocated[0]
        assert fact.result_shape == RuntimeResultShape(NFType.FLOAT)


class _ClassSocketGroup(dict):
    """Store Blender-style custom properties alongside a detached native interface."""

    def __init__(self, sockets):
        """Capture the realized socket order for metadata roundtrip tests."""
        super().__init__()
        self.interface = SimpleNamespace(items_tree=sockets)


def _class_socket_group():
    """Return one Bundle socket with serialized logical type and saved interface."""
    socket = SimpleNamespace(item_type="SOCKET", in_out="INPUT", identifier="Socket_0",
                             name="Shape", socket_type="NodeSocketBundle")
    group = _ClassSocketGroup([socket])
    schema = class_schema_id(ClassLayout(SHAPE, (ClassField("width", NFType.FLOAT),)), {})
    write_class_socket_contracts(group, [(socket, SHAPE, schema)])
    contracts = {("INPUT", "Socket_0"): (SHAPE, schema)}
    group[FUNCTION_INTERFACE_CONTRACT_PROP] = _canonical_json(interface_contract_payload(group, contracts))
    return group, contracts


def test_class_socket_metadata_roundtrip_preserves_identity_and_serialized_properties():
    """Reading verified native metadata retains the exact logical type and schema payload."""
    group, contracts = _class_socket_group()
    saved_properties = dict(group)
    assert read_class_socket_contracts(group, verify_saved=True) == contracts
    assert dict(group) == saved_properties


def test_class_socket_row_failure_precedes_invalid_saved_interface():
    """Invalid physical class rows fail before saved-interface JSON is decoded."""
    group, _ = _class_socket_group()
    rows = json.loads(group[CLASS_SOCKET_CONTRACT_PROP])
    rows[0]["schema"] = "invalid"
    group[CLASS_SOCKET_CONTRACT_PROP] = json.dumps(rows)
    group[FUNCTION_INTERFACE_CONTRACT_PROP] = "{"
    with pytest.raises(CompileError) as caught:
        read_class_socket_contracts(group, verify_saved=True)
    assert str(caught.value) == "Invalid NodeForge class socket metadata: Invalid class socket contract"
    assert isinstance(caught.value.__cause__, ValueError)


def test_class_socket_physical_capture_remains_outside_metadata_error_wrapper():
    """Malformed native interface access fails before invalid metadata is decoded."""
    group = _ClassSocketGroup([SimpleNamespace(item_type="SOCKET", in_out="INPUT")])
    group[CLASS_SOCKET_CONTRACT_PROP] = "{"
    with pytest.raises(AttributeError, match="identifier"):
        read_class_socket_contracts(group, verify_saved=True)


def test_class_socket_legacy_nonclass_saved_json_fallback():
    """Legacy malformed snapshots without class contracts keep their original fallback."""
    group = _ClassSocketGroup([])
    group[FUNCTION_INTERFACE_CONTRACT_PROP] = "{"
    assert read_class_socket_contracts(group, verify_saved=True) == {}
