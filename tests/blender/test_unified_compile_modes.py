"""Blender acceptance for a single Compile action and definition publication."""

from helpers import *

from NodeForge.workflow import root_update
from NodeForge.blender.direct_composition import materialize_definition_entries
from NodeForge.blender.function_materializer import FunctionMaterializationContext, FunctionMaterializer
from NodeForge.blender.group_backend import BlenderGroupBuildTransaction
from NodeForge.semantic.function_instances import FunctionCompilationTrace


def _base(name):
    """Return a fresh editable Geometry Nodes root."""
    return bpy.data.node_groups.new(name, 'GeometryNodeTree')


def _publish(source, root, *, origin):
    """Call the extracted publication mechanism without root node placement."""
    attempt = compiler.prepare_direct_source(
        source, root, module_context=origin,
    )
    tx = BlenderGroupBuildTransaction()
    context = FunctionMaterializationContext(
        function_group_cache={}, function_group_transaction=tx,
        function_compilation_trace=FunctionCompilationTrace(),
        source_callable_session=attempt.session,
    )
    try:
        groups = materialize_definition_entries(attempt.entries, FunctionMaterializer(group_backend=attempt.backend), context)
        tx.commit()
        return groups
    except Exception:
        tx.rollback()
        raise


def test_definition_entries_publish_without_root_nodes_and_reuse_on_rename():
    """A stable source context owns an updated authoritative group despite root renames."""
    root = _base('PR1_entries')
    cube = root.nodes.new('GeometryNodeMeshCube')
    before = cube.as_pointer()
    source = 'def calc(v: Float) -> Float:\n    return v + 1.0\n'
    first, = _publish(source, root, origin='text:pr1-entries')
    assert len(root.nodes) == 1 and root.nodes[0].as_pointer() == before
    first_name = first.name
    root.name = 'PR1_entries_renamed'
    second, = _publish('def calc(v: Float) -> Float:\n    return v * 2.0\n', root,
                        origin='text:pr1-entries')
    assert second.name == first_name
    assert any(node.bl_idname == 'ShaderNodeMath' and node.operation == 'MULTIPLY'
               for node in second.nodes)
    assert root.nodes[0].as_pointer() == before


@pytest.mark.parametrize('origin', [None, '', ' ', 'text: trailing ', 123])
def test_definition_without_stable_origin_rejected_before_build(origin):
    """Unanchored definitions cannot silently publish groups under a mutable name."""
    root = _base('PR1_unanchored')
    before_groups = {item.as_pointer() for item in bpy.data.node_groups}
    with pytest.raises(CompileError, match='stable module_context'):
        compiler.prepare_direct_source(
            'def calc(v: Float) -> Float:\n    return v + 1.0\n', root,
            module_context=origin,
        )
    assert {item.as_pointer() for item in bpy.data.node_groups} == before_groups


def test_unanchored_definition_free_source_is_allowed():
    """Pure root expressions and compile-time-only sources need no definition owner."""
    root = _base('PR1_definition_free')
    for source in ('FLAG = False', 'x = cube(1)'):
        prepared = compiler.prepare_direct_source(source, root).prepared
        assert prepared is not None


def test_unified_modes_replace_only_for_semantically_physical_top_level():
    """Group-only leaves manual ordinary nodes in place; root output replaces them."""
    root = _base('PR1_two_modes')
    manual = root.nodes.new('GeometryNodeMeshCube')
    manual_pointer = manual.as_pointer()
    group_only = compiler.compile_source_in_tree('FLAG = False', root)
    root = group_only.published_tree
    assert group_only.outcome == 'GROUPS_ONLY'
    assert group_only.target is root and group_only.skipped_boundary_links == 0
    assert {node.as_pointer() for node in root.nodes} == {manual_pointer}
    physical = compiler.compile_source_in_tree('a = cube(1)', root)
    root = physical.published_tree
    assert physical.outcome == 'ROOT_REPLACEMENT'
    assert len(root.nodes) == 1 and root.nodes[0].bl_idname == 'GeometryNodeMeshCube'
    assert root.nodes[0].as_pointer() != manual_pointer
    new_pointer = root.nodes[0].as_pointer()
    root = compiler.compile_source_in_tree('FLAG = False', root).published_tree
    assert root.nodes[0].as_pointer() == new_pointer
    root = compiler.compile_source_in_tree('a = cube(2)', root).published_tree
    assert sum(n.bl_idname == 'GeometryNodeMeshCube' for n in root.nodes) == 1


@pytest.mark.parametrize("attribute", [None, "color_tag", "label"])
def test_definition_publication_survives_optional_presentation_failure(monkeypatch, caplog, attribute):
    """Keep the compiled callable and placed node when a cosmetic RNA write fails."""
    root = _base(f"NFTest_presentation_{attribute}")
    source = 'def calc(v: Float) -> Float:\n    return v + 1.0\n'
    fault = RuntimeError(f"injected {attribute} write failure")
    if attribute is not None:
        cls = bpy.types.GeometryNodeTree if attribute == "color_tag" else bpy.types.GeometryNodeGroup
        original = cls.__setattr__

        def fail_write(self, name, value):
            """Fail only the selected cosmetic property assignment."""
            if name == attribute:
                raise fault
            return original(self, name, value)

        monkeypatch.setattr(cls, "__setattr__", fail_write)

    result = compile_root(source, root)
    root = result.published_tree
    assert result.outcome == "GROUPS_ONLY"
    node, = [node for node in root.nodes if node.bl_idname == "GeometryNodeGroup"]
    group = node.node_tree
    try:
        assert group is not None and group.get("nodeforge_module_definition")
        assert any(n.bl_idname == "ShaderNodeMath" and n.operation == "ADD" for n in group.nodes)
        assert len(node.inputs) == len(node.outputs) == 1
        assert node.inputs[0].name == "v" and node.outputs[0].name
        assert node.label if attribute != "label" else not node.label
        assert group.color_tag == ("NONE" if attribute == "color_tag" else "CONVERTER")
        records = [r for r in caplog.records if r.name in {
            "NodeForge.blender.group_assembly", "NodeForge.blender.library_groups",
        }]
        if attribute is None:
            assert not records
        else:
            assert any(attribute in record.getMessage() and record.exc_info is not None
                       and record.exc_info[1] is fault for record in records)
    finally:
        bpy.data.node_groups.remove(root)
        bpy.data.node_groups.remove(group)


def test_unified_groups_only_places_once_and_reuses_authority():
    """Keep existing nodes and links when recompiling a placed function group."""
    root = _base('PR1_group_only')
    manual = root.nodes.new('GeometryNodeMeshCube')
    root.nodes.active = manual
    saved = (manual.name, tuple(manual.location))
    source = 'def calc(v: Float) -> Float:\n    return v + 1.0\n'
    result = compiler.compile_source_in_tree(source, root, module_context='text:PR1-source')
    root = result.published_tree
    assert result.outcome == 'GROUPS_ONLY' and len(root.nodes) == 2
    manual = root.nodes[saved[0]]
    assert root.nodes.active.bl_idname == "GeometryNodeGroup"
    from NodeForge.semantic.function_instances import FUNCTION_DEFINITION_OWNER_PROP
    fn_group, = [g for g in bpy.data.node_groups if g.get('nodeforge_module_name') == 'calc'
                 and g.get(FUNCTION_DEFINITION_OWNER_PROP)
                 and 'text:PR1-source' in g.get('nodeforge_module_origin', '')]
    group_node, = [node for node in root.nodes if node.bl_idname == 'GeometryNodeGroup']
    assert group_node.node_tree == fn_group
    assert result.placed_function_groups == (fn_group.name,)
    assert tuple(group_node.location) == (0, 0)
    manual_math = root.nodes.new('ShaderNodeMath')
    root.links.new(group_node.outputs[0], manual_math.inputs[0])
    link_pointers = [(link.from_node.name, link.to_node.name) for link in root.links]
    group_name, math_name, fn_name = group_node.name, manual_math.name, fn_group.name
    root.name = 'PR1_group_only_renamed'
    recompiled = compiler.compile_source_in_tree('def calc(v: Float) -> Float:\n    return v * 2.0\n',
                                                 root, module_context='text:PR1-source')
    root = recompiled.published_tree
    assert recompiled.placed_function_groups == ()
    manual, group_node, manual_math = (root.nodes[name] for name in (saved[0], group_name, math_name))
    fn_group = bpy.data.node_groups[fn_name]
    assert group_node.node_tree is fn_group
    assert [(link.from_node.name, link.to_node.name) for link in root.links] == link_pointers
    assert manual_math.inputs[0].is_linked
    assert (manual.name, tuple(manual.location)) == saved
    assert sum(n.bl_idname == 'GeometryNodeGroup' for n in root.nodes) == 1
    assert any(n.bl_idname == 'ShaderNodeMath' and n.operation == 'MULTIPLY'
               for n in fn_group.nodes)
    result = compiler.compile_source_in_tree('FLAG = False', root)
    root = result.published_tree
    assert result.outcome == 'GROUPS_ONLY' and group_node.node_tree is fn_group


def test_required_id_default_capture_failure_preserves_original_group(monkeypatch):
    """A failed Object input read must not become a published empty user override."""
    from NodeForge.workflow import root_update

    source = ("def build(target: Object = None, size: Float = 1.0) -> Geometry:\n"
              "    return cube(size)\n")
    changed = source.replace("cube(size)", "cube(size * 2.0)")
    root = _base("NFTest_required_id_capture")
    owner = bpy.data.objects.new("NFTest_id_capture_owner", None)
    root = compiler.compile_source_in_tree(
        source, root, module_context="text:required-id-capture",
    ).published_tree
    node, = [item for item in root.nodes if item.bl_idname == "GeometryNodeGroup"]
    child = node.node_tree
    root_name, child_name = root.name, child.name
    socket = node.inputs["target"]
    socket.default_value = owner
    pointer = socket.as_pointer()
    before = {group.as_pointer() for group in bpy.data.node_groups}
    fault = RuntimeError("injected Object default capture failure")
    read_count = 0
    real_get = bpy.types.NodeSocketObject.__getattribute__

    def fail_read(item, name):
        """Fail the actual value read after the existing two capability checks."""
        nonlocal read_count
        if name == "default_value" and item.as_pointer() == pointer:
            read_count += 1
            if read_count == 3:
                raise fault
        return real_get(item, name)

    try:
        with monkeypatch.context() as patch:
            patch.setattr(bpy.types.NodeSocketObject, "__getattribute__", fail_read)
            with pytest.raises(root_update.RootUpdateError, match=str(fault)) as caught:
                compiler.compile_source_in_tree(changed, root, module_context="text:required-id-capture")
        assert caught.value.__cause__ is fault
        assert not caught.value.may_have_mutated
        assert read_count == 3
        assert {group.as_pointer() for group in bpy.data.node_groups} == before
        assert bpy.data.node_groups.get(root_name) == root
        assert node.node_tree == child and socket.default_value == owner
    finally:
        for name in (root_name, child_name):
            live = bpy.data.node_groups.get(name)
            if live is not None:
                bpy.data.node_groups.remove(live)
        bpy.data.objects.remove(owner)


def test_unified_groups_only_reuses_group_already_placed_by_user():
    """A manual instance of the same group already satisfies placement."""
    source = 'def evaluate(v: Float) -> Float:\n    return v + 1.0\n'
    origin = 'text:manual-instance'
    other_root = _base('manual_instance_source')
    other_root = compiler.compile_source_in_tree(source, other_root, module_context=origin).published_tree
    instance, = other_root.nodes
    root = _base('manual_instance_target')
    manual = root.nodes.new('GeometryNodeGroup')
    manual.node_tree = instance.node_tree
    manual.location = (120, 240)

    result = compiler.compile_source_in_tree(source, root, module_context=origin)
    root = result.published_tree

    assert result.placed_function_groups == ()
    assert list(root.nodes) == [manual]
    assert tuple(manual.location) == (120, 240)


def test_unified_groups_only_rolls_back_partial_placement(monkeypatch):
    """A placement error leaves the original tree and group datablocks in place."""
    from NodeForge.blender import direct_composition

    root = _base('placement_rollback')
    manual = root.nodes.new('GeometryNodeMeshCube')
    group_ids = {group.as_pointer() for group in bpy.data.node_groups}
    place = direct_composition.create_definition_entries

    def fail_after_first(target, groups, created_nodes):
        """Simulate a placement failure after one entry becomes visible."""
        place(target, groups[:1], created_nodes)
        raise RuntimeError('injected placement failure')

    monkeypatch.setattr(root_update, 'create_definition_entries', fail_after_first)
    with pytest.raises(CompileError, match='injected placement failure'):
        root = compiler.compile_source_in_tree(
            'def first() -> Geometry:\n    return cube(1)\n'
            'def second() -> Geometry:\n    return cube(2)\n',
            root, module_context='text:placement-rollback',
        ).published_tree

    assert list(root.nodes) == [manual]
    assert {group.as_pointer() for group in bpy.data.node_groups} == group_ids


def test_unified_definitions_require_stable_origin_even_with_root_statements():
    """A source owner must be anchored before any root or group publication."""
    root = _base('PR1_anchored_physical')
    manual = root.nodes.new('GeometryNodeMeshCube')
    source = 'def calc() -> Geometry:\n    return cube(1)\na = calc()\n'
    with pytest.raises(CompileError, match='stable module_context'):
        root = compiler.compile_source_in_tree(source, root).published_tree
    assert len(root.nodes) == 1 and root.nodes[0].as_pointer() == manual.as_pointer()


def _radius_root(name, *, with_input):
    """Make a base interface whose Radius native socket identifier is not zero."""
    tree = _base(name)
    unused = tree.interface.new_socket(name='Unused', in_out='INPUT', socket_type='NodeSocketFloat')
    item = tree.interface.new_socket(name='Radius', in_out='INPUT', socket_type='NodeSocketFloat')
    assert item.identifier != unused.identifier
    tree.interface.remove(unused)
    inlet = tree.nodes.new('NodeGroupInput') if with_input else None
    return tree, inlet, item.identifier


def test_canonical_root_input_reuses_manual_node_and_properties():
    """Repeated raw reads never edit an existing user's Group Input node."""
    root, inlet, identifier = _radius_root('PR1_existing_group_input', with_input=True)
    inlet.label = 'Keep label'
    inlet.location = (312, 450)
    name = inlet.name
    code = '''a = node("NodeGroupInput", output="Radius", typ=Float)
b = node("NodeGroupInput", output="Radius", typ=Float)
c = a + b
'''
    for _ in range(2):
        root = compiler.compile_source_in_tree(code, root).published_tree
        inputs = [node for node in root.nodes if node.bl_idname == 'NodeGroupInput']
        assert len(inputs) == 1 and inputs[0].name == name
        assert inputs[0].label == 'Keep label' and tuple(inputs[0].location) == (312, 450)
        assert inputs[0].outputs['Radius'].identifier == identifier
        math = [node for node in root.nodes if node.bl_idname == 'ShaderNodeMath']
        assert math and all(node.inputs[0].is_linked for node in math if node.operation == 'ADD')
    with pytest.raises(CompileError, match='differs'):
        root = compiler.compile_source_in_tree(
            'a = node("NodeGroupInput", props={"label":"Wrong"}, output="Radius", typ=Float)', root,
        ).published_tree
    assert root.nodes[name].label == 'Keep label'


def test_canonical_root_input_creates_one_and_remains_across_recompiles():
    """A missing physical Input is created lazily then reused by subsequent Compile."""
    root, _, identifier = _radius_root('PR1_missing_group_input', with_input=False)
    source = 'a = node("NodeGroupInput", props={"label": "Created"}, output="Radius", typ=Float)'
    root = compiler.compile_source_in_tree(source, root).published_tree
    inlet, = [node for node in root.nodes if node.bl_idname == 'NodeGroupInput']
    name = inlet.name
    assert inlet.label == 'Created' and inlet.outputs['Radius'].identifier == identifier
    root = compiler.compile_source_in_tree(source, root).published_tree
    assert [n.name for n in root.nodes if n.bl_idname == 'NodeGroupInput'] == [name]
    with pytest.raises(CompileError):
        root = compiler.compile_source_in_tree('a = node("NodeGroupInput", output="NO_SUCH_SOCKET", typ=Float)', root).published_tree
    assert [n.name for n in root.nodes if n.bl_idname == 'NodeGroupInput'] == [name]


def test_nested_inline_raw_input_shares_root_endpoint():
    """Inline source expansion references the caller's one physical input."""
    root, inlet, identifier = _radius_root('PR1_inline_group_input', with_input=True)
    code = '''def read_radius(__inline__=True) -> Float:
    return node("NodeGroupInput", output="Radius", typ=Float)
a = read_radius()
b = read_radius()
c = a + b
'''
    name = inlet.name
    root = compiler.compile_source_in_tree(code, root, module_context='text:pr1-inline').published_tree
    inlet = root.nodes[name]
    assert [n.as_pointer() for n in root.nodes if n.bl_idname == 'NodeGroupInput'] == [inlet.as_pointer()]
    assert inlet.outputs['Radius'].identifier == identifier


def test_canonical_root_input_chooses_first_manual_and_validates_named_outputs():
    """Named multi-socket reads reuse the first manual Input and leave other Inputs alone."""
    root, first, radius_id = _radius_root('PR1_two_manual_inputs', with_input=True)
    amount = root.interface.new_socket(name='Amount', in_out='INPUT', socket_type='NodeSocketFloat')
    second = root.nodes.new('NodeGroupInput')
    first.label = 'First remains'
    second.label = 'Second remains'
    second.location = (333, -444)
    stable = ((first.name, first.label), (second.name, second.label, tuple(second.location)))
    amount_id = amount.identifier
    source = 'pair = node("NodeGroupInput", outputs={"Radius": Float, "Amount": Float})\nresult = pair.Radius + pair.Amount\n'
    for _ in range(2):
        root = compiler.compile_source_in_tree(source, root).published_tree
        inputs = [n for n in root.nodes if n.bl_idname == 'NodeGroupInput']
        assert len(inputs) == 2
        assert (inputs[0].name, inputs[0].label) == stable[0]
        assert (inputs[1].name, inputs[1].label, tuple(inputs[1].location)) == stable[1]
        first, second = inputs
        assert first.outputs['Radius'].identifier == radius_id
        assert first.outputs['Amount'].identifier == amount_id
        math, = [n for n in root.nodes if n.bl_idname == 'ShaderNodeMath' and n.operation == 'ADD']
        assert {link.from_node.as_pointer() for link in root.links if link.to_node == math} == {first.as_pointer()}
    before = {n.as_pointer() for n in root.nodes}
    with pytest.raises(CompileError):
        root = compiler.compile_source_in_tree('pair = node("NodeGroupInput", outputs={"Radius": Vector})', root).published_tree
    assert {n.as_pointer() for n in root.nodes} == before
    assert first.label == 'First remains' and second.label == 'Second remains'


def test_unapproved_group_output_is_rejected_and_rolled_back(monkeypatch):
    """A structural Group Output cannot be smuggled into root cutover."""
    from NodeForge.blender import ir_lowering
    root, inlet, _ = _radius_root('PR1_rogue_output', with_input=True)
    ptrs = {node.as_pointer() for node in root.nodes}
    old = ir_lowering._cube_geometry

    def rogue(*args, **kwargs):
        """Inject a forbidden structural output after an otherwise valid geometry call."""
        result = old(*args, **kwargs)
        args[0].nodes.new('NodeGroupOutput')
        return result

    monkeypatch.setattr(ir_lowering, '_cube_geometry', rogue)
    with pytest.raises(CompileError, match='modified structural'):
        root = compiler.compile_source_in_tree('a = cube(1)', root).published_tree
    assert {node.as_pointer() for node in root.nodes} == ptrs


def test_groups_only_failed_transaction_rollback_requires_undo(monkeypatch):
    """An incomplete group rollback is surfaced through the root UI error type."""
    from NodeForge.workflow.root_update import RootUpdateError
    root = _base('PR1_group_rollback_failure')
    origin = 'text:PR1-rollback'
    root = compiler.compile_source_in_tree('def a(x: Float) -> Float:\n    return x + 1\n',
                                    root, module_context=origin).published_tree
    original = FunctionMaterializer.materialize_module
    seen = []

    def fail_after_update(self, prepared, materialization, context, **kwargs):
        """Fail the second entry after the first one updated its authority."""
        seen.append(prepared.contract.function_id.name)
        if seen[-1] == 'b':
            raise RuntimeError('second function failed')
        return original(self, prepared, materialization, context, **kwargs)

    def broken_rollback(self):
        """Expose the existing group transaction's uncertain rollback boundary."""
        from NodeForge.core.errors import CompileRecoveryError
        raise CompileRecoveryError(RuntimeError('group restoration failed'), phase='discard')

    monkeypatch.setattr(FunctionMaterializer, 'materialize_module', fail_after_update)
    monkeypatch.setattr(BlenderGroupBuildTransaction, 'rollback', broken_rollback)
    with pytest.raises(RootUpdateError, match='group restoration failed') as raised:
        root = compiler.compile_source_in_tree('''def a(x: Float) -> Float:
    return x * 2

def b(x: Float) -> Float:
    return x + 1
''', root, module_context=origin).published_tree
    assert seen == ['a', 'b'] and raised.value.may_have_mutated
    assert 'second function failed' in str(raised.value)
    assert isinstance(raised.value.__cause__.primary_error, RuntimeError)
    assert [node.node_tree.get('nodeforge_module_name') for node in root.nodes] == ['a']


def test_single_compile_operator_preserves_undo_and_selected_text_origin(monkeypatch):
    """The retained Compile operator uses the Text origin and retains uncertain Undo."""
    from types import SimpleNamespace
    from NodeForge.ui import operators_compile as ui_operators_compile
    from NodeForge.ui import registration as ui_registration
    from NodeForge.workflow.root_update import RootUpdateError
    from NodeForge.core.compiler_identities import TEXT_MODULE_CONTEXT_PROP
    root = _base('PR1_operator')
    text = bpy.data.texts.new('PR1_operator_text')
    text.write('def make() -> Geometry:\n    return cube(1)\n')
    reports = []
    operator = SimpleNamespace(expression='', report=lambda kind, msg: reports.append((kind, msg)))
    ctx = SimpleNamespace(space_data=SimpleNamespace(type='TEXT_EDITOR', text=text))
    from NodeForge.workflow.compile_workflow import TargetPlan
    monkeypatch.setattr(ui_operators_compile, 'resolve_compile_target', lambda context: TargetPlan(tree=bpy.data.node_groups['PR1_operator']))
    assert ui_operators_compile.NF_OT_compile_expression.execute(operator, ctx) == {'FINISHED'}
    origin = text.get(TEXT_MODULE_CONTEXT_PROP)
    assert isinstance(origin, str) and origin
    root = bpy.data.node_groups["PR1_operator"]
    node, = root.nodes
    assert node.node_tree.get('nodeforge_module_name') == 'make'
    assert any(f'Placed in {root.name}: {node.node_tree.name}' == msg for _, msg in reports)
    assert 'NF_OT_update_expression' not in {cls.__name__ for cls in ui_registration.classes}

    def uncertain(*args, **kwargs):
        """Simulate a group rollback that could not restore authoritative data."""
        raise RootUpdateError('group cleanup incomplete', may_have_mutated=True)

    monkeypatch.setattr(compiler, 'publish_prepared_source', uncertain)
    assert ui_operators_compile.NF_OT_compile_expression.execute(operator, ctx) == {'FINISHED'}
    assert text.get(TEXT_MODULE_CONTEXT_PROP) == origin
    assert any('group cleanup incomplete' in msg for _, msg in reports)


def test_public_root_compiler_exposes_only_unified_route():
    """Neither legacy append nor Update remains available as an API escape hatch."""
    assert callable(compiler.compile_source_in_tree)
    assert not hasattr(compiler, 'compose_source_initial')
    assert not hasattr(compiler, 'update_source_in_tree')
    root = _base('PR1_single_root_api')
    assert compiler.compile_script_auto('FLAG = False', root) == (root, False)
    with pytest.raises(CompileError, match='stable module_context'):
        compiler.compile_script_auto('def calc() -> Float:\n    return 1.0\n', root)


def test_internal_root_lowering_rejects_definitions_without_mutating_root():
    """Only the unified route can place groups for definition-only scripts."""
    from NodeForge.blender.direct_composition import lower_prepared_root_body

    root = _base('PR1_internal_definition_only_rejected')
    manual = root.nodes.new('GeometryNodeMeshCube')
    original_ptr = manual.as_pointer()
    source = 'def calc(v: Float) -> Float:\n    return v + 1.0\n'
    attempt = compiler.prepare_direct_source(
        source, root, module_context='text:pr1-internal-guard',
    )
    from NodeForge.blender.ir_lowering import RootInputEndpoint
    group_ptrs = {group.as_pointer() for group in bpy.data.node_groups}
    tx = BlenderGroupBuildTransaction()
    with pytest.raises(CompileError, match='physical top-level body'):
        lower_prepared_root_body(
            attempt.prepared, root, attempt.backend, attempt.session,
            transaction=tx, root_input_endpoint=RootInputEndpoint(),
        )
    tx.rollback()
    assert {group.as_pointer() for group in bpy.data.node_groups} == group_ptrs
    assert [node.as_pointer() for node in root.nodes] == [original_ptr]
    result = compiler.compile_source_in_tree(source, root, module_context="text:pr1-internal-guard")
    assert result.outcome == "GROUPS_ONLY"
    root = result.published_tree
    existing, placed = root.nodes
    assert existing.bl_idname == "GeometryNodeMeshCube"
    assert placed.bl_idname == 'GeometryNodeGroup'


def test_compile_operator_retains_undo_on_real_postcommit_cleanup_exception(monkeypatch):
    from types import SimpleNamespace
    from NodeForge.ui import operators_compile as ui_operators_compile
    from NodeForge.ui import registration as ui_registration
    from NodeForge.blender import group_backend

    root = _base('PR1_operator_postcommit')
    name = root.name
    text = bpy.data.texts.new('PR1_operator_postcommit_source')
    text.write('def calc(v: Float) -> Float:\n    return v + 1.0\n')
    reports = []
    operator = SimpleNamespace(expression='', report=lambda kind, msg: reports.append((kind, msg)))
    context = SimpleNamespace(space_data=SimpleNamespace(type='TEXT_EDITOR', text=text))
    from NodeForge.workflow.compile_workflow import TargetPlan
    monkeypatch.setattr(ui_operators_compile, 'resolve_compile_target', lambda _context: TargetPlan(tree=bpy.data.node_groups[name]))
    assert ui_operators_compile.NF_OT_compile_expression.execute(operator, context) == {'FINISHED'}
    text.clear()
    text.write('def calc(v: Float) -> Float:\n    return v * 2.0\n')

    def fail_retirement(self, row):
        raise RuntimeError('injected original retirement failure')

    monkeypatch.setattr(group_backend.BlenderGroupBuildTransaction, '_retire_native_original', fail_retirement)
    assert ui_operators_compile.NF_OT_compile_expression.execute(operator, context) == {'FINISHED'}
    assert any('injected original retirement failure' in msg for _, msg in reports)
