"""Parametrized source-to-Blender expression characterization baselines."""

from __future__ import annotations

import shutil

import bpy
import pytest

from . import harness
from .harness import (
    assert_case_result,
    load_case_baseline,
    load_manifest,
    run_case,
)


CASES = load_manifest()


@pytest.mark.parametrize("case", CASES, ids=[case["id"] for case in CASES])
def test_expression_characterization_case(case):
    """Compile one DSL fixture in Blender and compare its normalized observable result."""
    case_id = case["id"]
    actual = run_case(case)
    expected = load_case_baseline(case_id)
    assert_case_result(case_id, actual, expected)


def test_harness_literal_payload_changes_snapshot():
    """Literal payload changes must change the behavior snapshot even with identical topology."""
    group = bpy.data.node_groups.new("NFCharHarnessLiteral", "GeometryNodeTree")
    try:
        node = group.nodes.new("ShaderNodeValue")
        node.outputs[0].default_value = 1.0
        first = harness.group_snapshot(group)
        node.outputs[0].default_value = 999.0
        second = harness.group_snapshot(group)
        assert first != second
        assert first["nodes"][0]["payload"] == {"value": 1.0}
        assert second["nodes"][0]["payload"] == {"value": 999.0}
    finally:
        bpy.data.node_groups.remove(group)


def test_harness_ignores_inactive_defaults_and_keeps_semantic_defaults():
    """Snapshots exclude Blender-only defaults while retaining NodeForge-written defaults."""
    group = bpy.data.node_groups.new("NFCharHarnessDefaults", "GeometryNodeTree")
    try:
        math = group.nodes.new("ShaderNodeMath")
        math.operation = "ADD"
        math.inputs[-1].default_value = 0.123
        combine = group.nodes.new("ShaderNodeCombineXYZ")
        combine.inputs[1].default_value = 7.5
        snapshot = harness.group_snapshot(group)
        math_row = next(row for row in snapshot["nodes"] if row["bl_idname"] == "ShaderNodeMath")
        combine_row = next(row for row in snapshot["nodes"] if row["bl_idname"] == "ShaderNodeCombineXYZ")
        assert "defaults" not in math_row
        assert 7.5 in combine_row["defaults"].values()
    finally:
        bpy.data.node_groups.remove(group)


def test_harness_socket_refs_are_unique_for_duplicate_socket_names():
    """Socket references remain unique when Blender exposes duplicate display names."""
    group = bpy.data.node_groups.new("NFCharHarnessSockets", "GeometryNodeTree")
    try:
        node = group.nodes.new("FunctionNodeCompare")
        refs = [harness._socket_ref(node.inputs, socket) for socket in node.inputs]
        assert len(refs) == len(set(refs))
    finally:
        bpy.data.node_groups.remove(group)


def test_harness_rejects_actual_outcome_that_disagrees_with_manifest():
    """Recorder/test execution cannot bless a graph as an expected compile failure."""
    case = next(entry for entry in CASES if entry["id"] == "literal_float")
    wrong = dict(case, outcome="compile_error")
    with pytest.raises(AssertionError, match="expected outcome"):
        run_case(wrong)


def test_harness_removes_all_node_groups_created_by_case(monkeypatch):
    """Case isolation removes a root group before its referenced helper dependency."""
    before = harness._group_pointer_set()

    def fake_compile(source, name):
        root = bpy.data.node_groups.new(name, "GeometryNodeTree")
        helper = bpy.data.node_groups.new(name + "_helper", "GeometryNodeTree")
        call = root.nodes.new("GeometryNodeGroup")
        call.node_tree = helper
        return root

    monkeypatch.setattr(harness.compiler, "create_expression_group", fake_compile)
    case = next(entry for entry in CASES if entry["id"] == "literal_float")
    result = run_case(case)
    assert result["kind"] == "graph"
    assert harness._group_pointer_set() == before


def test_harness_pre_record_allows_only_selected_missing_baseline(monkeypatch, tmp_path):
    """Pre-record validation permits a selected missing baseline but strict validation does not."""
    expected_dir = tmp_path / "expected"
    expected_dir.mkdir()
    selected = CASES[0]["id"]
    for entry in CASES:
        if entry["id"] == selected:
            continue
        shutil.copy2(harness.EXPECTED_DIR / f"{entry['id']}.json", expected_dir / f"{entry['id']}.json")
    monkeypatch.setattr(harness, "EXPECTED_DIR", expected_dir)
    chosen = harness.select_cases(case_id=selected, pre_record=True)
    assert [entry["id"] for entry in chosen] == [selected]
    with pytest.raises(ValueError, match="missing baseline"):
        harness.select_cases(case_id=selected, pre_record=False)


def test_harness_validates_minimal_baseline_document_shape():
    """Baseline validation rejects malformed graph and compile-error documents."""
    harness._validate_baseline_document(
        {"kind": "graph", "graph": {"interface": [], "nodes": [], "links": []}},
        "synthetic_graph",
    )
    harness._validate_baseline_document(
        {"kind": "compile_error", "exception": "CompileError", "message": "boom"},
        "synthetic_error",
    )
    with pytest.raises(ValueError, match="exactly kind and graph"):
        harness._validate_baseline_document(
            {"kind": "graph", "graph": {"interface": [], "nodes": [], "links": []}, "extra": 1},
            "synthetic_graph",
        )
    with pytest.raises(ValueError, match="interface, nodes and links"):
        harness._validate_baseline_document(
            {"kind": "graph", "graph": {"interface": [], "nodes": []}},
            "synthetic_graph",
        )
    with pytest.raises(ValueError, match="exactly kind, exception and message"):
        harness._validate_baseline_document(
            {"kind": "compile_error", "exception": "CompileError", "message": "boom", "extra": 1},
            "synthetic_error",
        )


def test_top_level_baselines_pin_sharing_and_import_side_effects():
    """Prevent re-recording snapshots that silently lose shared/unique identity."""
    shared = load_case_baseline("top_level_import_shared_unique")["graph"]
    references = [node["group"] for node in shared["nodes"]]
    assert references[0]["id"] == references[1]["id"]
    assert references[0]["id"] != references[2]["id"]
    assert [ref["unique"] for ref in references] == [False, False, True]

    aliases = load_case_baseline("top_level_import_alias_identity")["graph"]
    assert aliases["nodes"][0]["group"]["id"] == aliases["nodes"][1]["group"]["id"]

    imported = load_case_baseline("top_level_import_multi")["graph"]
    assert [node["bl_idname"] for node in imported["nodes"]] == [
        "GeometryNodeGroup", "GeometryNodeGroup",
    ]
    stretch = imported["nodes"][1]["group"]["graph"]
    nested = [node["group"]["id"] for node in stretch["nodes"] if "group" in node]
    assert nested == [imported["nodes"][0]["group"]["id"]]


def test_top_level_baselines_pin_nesting_and_independent_functions():
    """A definition chain materializes three levels; independent shadowed defs are placed."""
    definitions = load_case_baseline("top_level_definition_chain")
    assert [node["definition"] for node in definitions["graph"]["nodes"]] == ["entry", "independent"]
    published = {item["name"]: item["graph"] for item in definitions["definitions"]}
    assert {"entry", "independent", "leaf", "middle"} == set(published)
    entry_graph = published["entry"]
    middle = next(node["group"]["graph"] for node in entry_graph["nodes"] if "group" in node)
    leaf = next(node["group"]["graph"] for node in middle["nodes"] if "group" in node)
    assert any(node["bl_idname"] == "ShaderNodeMath" for node in leaf["nodes"])

    shadowed = load_case_baseline("top_level_lexical_shadowing")["graph"]
    assert len(shadowed["nodes"]) == 2
    assert shadowed["nodes"][0]["group"]["id"] != shadowed["nodes"][1]["group"]["id"]
    assert all(node["bl_idname"] != "GeometryNodeGroup"
               for node in shadowed["nodes"][0]["group"]["graph"]["nodes"])


def test_top_level_baselines_pin_interface_outputs_and_existing_links():
    """Check semantic details that can be lost by blindly regenerating JSON baselines."""
    panel = load_case_baseline("top_level_panel_defaults")
    assert [node["definition"] for node in panel["graph"]["nodes"]] == [panel["definitions"][0]["name"]]
    interface = panel["definitions"][0]["graph"]["interface"]
    assert [(item["name"], item["default"]) for item in interface if item["in_out"] == "INPUT"] == [
        ("Bias", 3.0), ("Amount", 2.0),
    ]

    outputs = load_case_baseline("top_level_tuple_outputs")["graph"]
    interface = outputs["nodes"][0]["group"]["graph"]["interface"]
    assert [item["name"] for item in interface if item["in_out"] == "OUTPUT"] == [
        "Twice", "Plus One",
    ]
    assert len(outputs["links"]) == 2

    preserved = load_case_baseline("top_level_preserve_user_link")["graph"]
    assert [node["bl_idname"] for node in preserved["nodes"]] == ["GeometryNodeMeshCube"]
    assert preserved["links"] == []  # root-producing Compile replaces all ordinary nodes


def test_groups_only_baselines_place_entries_and_share_helper():
    """The root contains the two entry groups and they share a nested helper."""
    baseline = load_case_baseline("top_level_shared_entries")
    assert [node["definition"] for node in baseline["graph"]["nodes"]] == ["first", "second"]
    groups = {row["name"]: row["graph"] for row in baseline["definitions"]}
    assert set(groups) == {"_common", "first", "second"}
    helper_graph = groups["_common"]
    assert any(node["bl_idname"] == "ShaderNodeMath" for node in helper_graph["nodes"])
    for name in ("first", "second"):
        assert any(node["bl_idname"] == "GeometryNodeGroup" for node in groups[name]["nodes"])


def test_top_level_baseline_pins_explicit_and_independent_function_groups():
    """A→B→C and direct C share one leaf; independent D and E are placed."""
    graph = load_case_baseline("top_level_reachable_subgraph")["graph"]
    root_nodes = graph["nodes"]
    assert [node["bl_idname"] for node in root_nodes] == [
        "GeometryNodeMeshCube", "GeometryNodeGroup",
        "GeometryNodeGroup", "GeometryNodeMeshCube",
        "GeometryNodeGroup", "GeometryNodeGroup",
    ]
    assert graph["links"] == [
        {"from": ["n0", "Mesh"], "to": ["n1", "Socket_0"]},
        {"from": ["n0", "Mesh"], "to": ["n2", "Socket_0"]},
    ]

    a = root_nodes[1]["group"]
    b = next(node["group"] for node in a["graph"]["nodes"] if "group" in node)
    c = next(node["group"] for node in b["graph"]["nodes"] if "group" in node)
    direct_c = root_nodes[2]["group"]
    wrapper = root_nodes[5]["group"]["graph"]
    assert [node["group"] for node in wrapper["nodes"] if "group" in node] == [{"id": b["id"], "unique": False}]
    assert len({a["id"], b["id"], c["id"]}) == 3
    assert direct_c == {"id": c["id"], "unique": False}
    assert [node["bl_idname"] for node in c["graph"]["nodes"]] == [
        "NodeGroupInput", "NodeGroupOutput", "GeometryNodeTransform",
    ]


def test_extension_baselines_pin_inline_vs_grouped_topology():
    """The same owner must not silently acquire or lose a physical group boundary."""
    inline = load_case_baseline('extension_inline_root')['graph']
    assert [node['bl_idname'] for node in inline['nodes']] == [
        'ShaderNodeValue', 'ShaderNodeMath', 'ShaderNodeMath',
    ]
    assert [node['properties'].get('operation') for node in inline['nodes'][1:]] == [
        'MULTIPLY', 'MULTIPLY',
    ]
    assert len(inline['links']) == 2

    grouped = load_case_baseline('extension_grouped_root')['graph']
    children = [node['group'] for node in grouped['nodes'] if 'group' in node]
    assert len(children) == 2
    assert children[0]['id'] != children[1]['id']
    assert all(any(n['bl_idname'] == 'ShaderNodeMath'
                   for n in child['graph']['nodes']) for child in children)
    assert len(grouped['links']) == 2

    mixed = load_case_baseline('extension_inline_and_grouped')['graph']
    assert [node['bl_idname'] for node in mixed['nodes']] == [
        'ShaderNodeValue', 'ShaderNodeMath', 'GeometryNodeGroup', 'ShaderNodeMath',
    ]
    assert len(mixed['links']) == 3

    nested = load_case_baseline('extension_nested_function')['graph']
    root_group, = [node['group'] for node in nested['nodes'] if 'group' in node]
    inner = root_group['graph']
    assert any(node['bl_idname'] == 'ShaderNodeMath' for node in inner['nodes'])
    child, = [node['group'] for node in inner['nodes'] if 'group' in node]
    assert any(node['bl_idname'] == 'ShaderNodeMath' for node in child['graph']['nodes'])


def test_extension_baselines_pin_dynamic_typed_outputs_and_semantic_dependencies():
    """Call-specific result types, named arity and compacted semantic input are observable."""
    heterogeneous = load_case_baseline('extension_dynamic_mixed')['graph']
    child, = [node['group']['graph'] for node in heterogeneous['nodes'] if 'group' in node]
    assert [(item['name'], item['socket_type']) for item in child['interface']
            if item['in_out'] == 'OUTPUT'] == [
        ('scalar', 'NodeSocketFloat'), ('vector', 'NodeSocketVector'),
    ]
    assert any(node['bl_idname'] == 'ShaderNodeSeparateXYZ' for node in heterogeneous['nodes'])

    singleton = load_case_baseline('extension_dynamic_singleton')['graph']
    child_groups = [node['group']['graph'] for node in singleton['nodes'] if 'group' in node]
    assert len(child_groups) == 2
    signatures = [[item['socket_type'] for item in group['interface']
                   if item['in_out'] == 'OUTPUT'] for group in child_groups]
    assert signatures == [['NodeSocketVector'], ['NodeSocketFloat']]
    assert [item['name'] for group in child_groups for item in group['interface']
            if item['in_out'] == 'OUTPUT'] == ['value', 'value']

    semantic = load_case_baseline('extension_semantic_dependency')['graph']
    child, = [node['group']['graph'] for node in semantic['nodes'] if 'group' in node]
    assert [(item['name'], item['socket_type']) for item in child['interface']
            if item['in_out'] == 'INPUT'] == [('Dependency_0', 'NodeSocketFloat')]
    assert len(semantic['links']) == 1


def test_extension_baselines_pin_capture_rotation_both_materialization_paths():
    """Dynamic capture items must survive root transfer and grouped publication."""
    root = load_case_baseline('extension_capture_rotation')['graph']
    grouped, = [node['group']['graph'] for node in root['nodes'] if 'group' in node]
    expected_items = [
        {'name': 'Spin', 'data_type': 'QUATERNION'},
        {'name': 'Amount', 'data_type': 'FLOAT'},
    ]
    for graph in (root, grouped):
        capture, = [node for node in graph['nodes']
                    if node['bl_idname'] == 'GeometryNodeCaptureAttribute']
        assert capture['capture_items'] == expected_items
        assert capture['properties']['domain'] == 'POINT'
        assert list(capture['defaults'].values()) == [0.5]
        assert any(link['to'][0] == capture['id'] and link['from'][1] == 'Rotation'
                   for link in graph['links'])

    error = load_case_baseline('extension_invalid_inline_modifier')
    assert error['kind'] == 'compile_error'
    assert error['exception'] == 'CompileError'
    assert '__inline__ must be a compile-time Bool' in error['message']


def test_harness_capture_items_change_snapshot():
    """Changes to capture item types cannot be invisible to characterization JSON."""
    group = bpy.data.node_groups.new('NFCharHarnessCaptureItems', 'GeometryNodeTree')
    try:
        node = group.nodes.new('GeometryNodeCaptureAttribute')
        node.capture_items.clear()
        node.capture_items.new('FLOAT', 'Value')
        first = harness.group_snapshot(group)
        node.capture_items.clear()
        node.capture_items.new('ROTATION', 'Value')
        second = harness.group_snapshot(group)
        assert first != second
        assert first['nodes'][0]['capture_items'][0]['data_type'] == 'FLOAT'
        assert second['nodes'][0]['capture_items'][0]['data_type'] == 'QUATERNION'
    finally:
        bpy.data.node_groups.remove(group)



def test_explicit_result_characterization_invariants():
    """Check declared output shapes and shared physical producers independently of goldens."""
    def entry(case):
        return next(d["graph"] for d in run_case(case)["definitions"] if d["name"] == "entry")

    def children(graph):
        return [n["group"]["graph"] for n in graph["nodes"] if "graph" in n.get("group", {})]

    def outputs(graph):
        return [(i["name"], i["socket_type"]) for i in graph["interface"] if i["in_out"] == "OUTPUT"]

    def output_sources(graph):
        output, = [n["id"] for n in graph["nodes"] if n["bl_idname"] == "NodeGroupOutput"]
        return [tuple(l["from"]) for l in graph["links"] if l["to"][0] == output]

    one = entry("source_named_singleton")
    child, = children(one)
    assert outputs(child) == [("value", "NodeSocketFloat")]
    a, b = output_sources(one)
    assert a == b
    assert sum(n["bl_idname"] == "ShaderNodeMath" for n in child["nodes"]) == 1

    multi = entry("extension_dynamic_explicit_shapes")
    assert [outputs(c) for c in children(multi)] == [
        [("Result", "NodeSocketFloat")], [("value", "NodeSocketFloat")],
        [("scaled", "NodeSocketFloat"), ("original", "NodeSocketFloat")],
    ]
    assert len(set(output_sources(multi))) == 4  # five leaves, two use one socket

    native = children(entry("nodes_dynamic_output_shapes"))
    assert [outputs(c) for c in native] == [
        [("Result", "NodeSocketInt")], [("Result", "NodeSocketInt")],
        [(k, "NodeSocketInt") for k in ("point_count", "edge_count", "face_count", "face_corner_count")],
        [("Result", "NodeSocketFloat")], [("Result", "NodeSocketVector")],
    ]
    assert [output_sources(c)[0][1] for c in (native[0], native[1], native[3], native[4])] == [
        "Point Count", "Instance Count", "Value", "Vector",
    ]
    collections = children(entry("nodes_named_multi_collection"))
    assert outputs(collections[1])[-1] == ("Two Words", "NodeSocketFloat")
    assert outputs(collections[2])[-1] == ("Two Words", "NodeSocketBool")
    assert outputs(collections[3]) == [("Result", "NodeSocketFloat")]


def test_structured_parameter_characterization_invariants():
    """Pin runtime-only child inputs, exact native item identity and shared projections."""
    def entry(case):
        return next(d['graph'] for d in run_case(case)['definitions'] if d['name'] == 'entry')

    generic = entry('extension_structured_parameters')
    child, = [n['group']['graph'] for n in generic['nodes'] if 'group' in n]
    assert [(i['name'],i['socket_type']) for i in child['interface'] if i['in_out'] == 'INPUT'] == [
        ('items[x]','NodeSocketFloat'), ('extra[0]','NodeSocketFloat')]
    assert sum(n['bl_idname'] == 'ShaderNodeMath' for n in child['nodes']) == 3
    assert sum(n['bl_idname'] == 'ShaderNodeMath' for n in generic['nodes']) == 3
    outlet, = [n['id'] for n in generic['nodes'] if n['bl_idname'] == 'NodeGroupOutput']
    assert len({tuple(l['from']) for l in generic['links'] if l['to'][0] == outlet}) == 2
    native = entry('nodes_structured_mixed')
    child, = [n['group']['graph'] for n in native['nodes'] if 'group' in n]
    assert [i['name'] for i in child['interface'] if i['in_out'] == 'INPUT'] == ['geometry','elements[X, y]']
    capture, = [n for n in child['nodes'] if n['bl_idname'] == 'GeometryNodeCaptureAttribute']
    assert capture['capture_items'] == [{'data_type':'FLOAT','name':'X, y'}, {'data_type':'FLOAT','name':'weight'}, {'data_type':'FLOAT_VECTOR','name':'rest'}]
    assert capture['defaults']['Value_1'] == .75
    assert {l['to'][1] for l in child['links'] if l['to'][0] == capture['id']} == {'Geometry','Value'}
    assert not any(n['bl_idname'] == 'ShaderNodeValue' for n in child['nodes'])
    menu, = [n for n in native['nodes'] if n['bl_idname'] == 'GeometryNodeMenuSwitch']
    assert menu['enum_items'] == ['One, two','Third']
    assert len([l for l in native['links'] if l['to'][0] == menu['id']]) == 2


def test_root_input_baselines_pin_interface_and_promotion():
    """Keep socket types, promotion overrides and shared Geometry visible in the baselines."""
    types = load_case_baseline("root_input_types")["graph"]
    inputs = [item for item in types["interface"] if item["in_out"] == "INPUT"]
    assert [(item["name"], item["socket_type"]) for item in inputs] == [
        ("Geometry", "NodeSocketGeometry"), ("Size", "NodeSocketFloat"),
        ("count", "NodeSocketInt"), ("enabled", "NodeSocketBool"),
        ("offset", "NodeSocketVector"), ("text", "NodeSocketString"),
        ("color", "NodeSocketColor"), ("rotation", "NodeSocketRotation"),
        ("obj", "NodeSocketObject"), ("material", "NodeSocketMaterial"),
    ]
    assert [item["default"] for item in inputs[1:6]] == [
        2.5, 3, True, [1.0, 2.0, 3.0], "Text",
    ]

    grouped = load_case_baseline("root_input_grouped_promotion")["graph"]
    child = next(node["group"]["graph"] for node in grouped["nodes"] if "group" in node)
    assert [(item["name"], item["default"]) for item in grouped["interface"]
            if item["in_out"] == "INPUT"] == [("Width", 4.0), ("Height", 1.0), ("count", 3)]
    assert [(item["name"], item["default"]) for item in child["interface"]
            if item["in_out"] == "INPUT"] == [("Size", 2.0), ("Height", 1.0), ("count", 3)]
    imported = load_case_baseline("root_input_imported_promotion")["graph"]
    assert [(item["name"], item["default"]) for item in imported["interface"]
            if item["in_out"] == "INPUT"] == [("Size", 2.5)]
    empty = load_case_baseline("root_input_empty_bulk")["graph"]
    assert not any(item["in_out"] == "INPUT" for item in empty["interface"])

    shared = load_case_baseline("root_input_shared_geometry")["graph"]
    inlet, = (node["id"] for node in shared["nodes"] if node["bl_idname"] == "NodeGroupInput")
    outlet, = (node["id"] for node in shared["nodes"] if node["bl_idname"] == "NodeGroupOutput")
    sources = [link["from"] for link in shared["links"] if link["to"][0] == outlet]
    assert len(sources) == 3 and all(source == [inlet, "Socket_0"] for source in sources)


def test_root_input_baselines_pin_physical_root_ownership():
    """A re-record cannot silently normalize away lost manual nodes or physical producers."""
    for case in ("root_input_unused_static_inline", "root_input_unused_constant_vector",
                 "root_input_nested_constant_vector", "root_input_single_join"):
        graph = load_case_baseline(case)["graph"]
        assert [node["bl_idname"] for node in graph["nodes"]] == [
            "ShaderNodeMath", "ShaderNodeMath", "NodeGroupOutput", "NodeGroupInput",
        ], case
        assert {"from": ["n0", "Value"], "to": ["n1", "Value"]} in graph["links"], case

    for case, producer in (("root_input_inline_default_output", "ShaderNodeValue"),
                           ("root_input_materialized_vector", "ShaderNodeCombineXYZ"),
                           ("root_input_runtime_vector", "ShaderNodeCombineXYZ")):
        graph = load_case_baseline(case)["graph"]
        ordinary = [node for node in graph["nodes"]
                    if node["bl_idname"] not in {"NodeGroupInput", "NodeGroupOutput"}]
        assert [node["bl_idname"] for node in ordinary] == [producer], case
    runtime = load_case_baseline("root_input_runtime_vector")["graph"]
    assert {"from": ["n1", "Socket_1"], "to": ["n2", "X"]} in runtime["links"]
    materialized = load_case_baseline("root_input_materialized_vector")["graph"]
    assert materialized["nodes"][1]["defaults"] == {"X": 2.0, "Y": 0.0, "Z": 0.0}


def test_harness_repeat_items_change_snapshot():
    """Native zone item type and order are observable independently of links."""
    group = bpy.data.node_groups.new("NFCharRepeatItems", "GeometryNodeTree")
    try:
        node = group.nodes.new("GeometryNodeRepeatOutput")
        node.repeat_items.clear()
        node.repeat_items.new("BUNDLE", "leaf")
        node.repeat_items.new("INT", "count")
        first = harness.group_snapshot(group)["nodes"][0]
        assert first["repeat_items"] == [
            {"name": "leaf", "socket_type": "BUNDLE"},
            {"name": "count", "socket_type": "INT"},
        ]
        node.repeat_items.move(0, 1)
        second = harness.group_snapshot(group)["nodes"][0]
        assert second["repeat_items"] == list(reversed(first["repeat_items"]))
        node.repeat_items[1].socket_type = "FLOAT"
        third = harness.group_snapshot(group)["nodes"][0]
        assert third["repeat_items"][1] == {"name": "leaf", "socket_type": "FLOAT"}
        assert third != second
    finally:
        bpy.data.node_groups.remove(group)


def test_class_control_flow_characterizations_have_logical_graph_contracts():
    """Check zone state, Switch type and method group transport independently of baselines."""
    cases = {case["id"]: case for case in CASES}
    branch = run_case(cases["classes_if_and_unrolled"])["graph"]
    switches = [row for row in branch["nodes"] if row["bl_idname"] == "GeometryNodeSwitch"]
    assert len(switches) == 2
    assert all(row["properties"]["input_type"] == "BUNDLE" for row in switches)
    assert sum(row["bl_idname"] == "NodeCombineBundle" for row in branch["nodes"]) == 6

    repeat = run_case(cases["classes_repeat_nested_store"])["graph"]
    zone = next(row for row in repeat["nodes"] if row["bl_idname"] == "GeometryNodeRepeatOutput")
    assert zone["repeat_items"] == [{"name": "leaf", "socket_type": "BUNDLE"}]
    assert sum(row["bl_idname"] == "NodeStoreBundleItem" for row in repeat["nodes"]) == 2

    interpolation = run_case(cases["classes_repeat_interpolation"])["graph"]
    plant = next(row["group"]["graph"] for row in interpolation["nodes"] if row["bl_idname"] == "GeometryNodeGroup")
    zone = next(row for row in plant["nodes"] if row["bl_idname"] == "GeometryNodeRepeatOutput")
    assert zone["repeat_items"] == [{"name": "geometry", "socket_type": "GEOMETRY"}]
    methods = {row["method"]: row for row in plant["nodes"] if "method" in row}
    assert set(methods) == {"Leaf.interpolate", "Leaf.mesh"}
    assert methods["Leaf.interpolate"]["label"] == "Leaf.start.interpolate"
    assert methods["Leaf.mesh"]["label"] == "Leaf.leaf.mesh"
    assert any(link["from"][0] == methods["Leaf.interpolate"]["id"]
               and link["to"][0] == methods["Leaf.mesh"]["id"] for link in plant["links"])
