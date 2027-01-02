"""Blender integration coverage for native NodeForge interface panels."""

from helpers import *


def _interface_inputs(group):
    """Return input interface sockets keyed by display name."""
    return {
        item.name: item
        for item in group.interface.items_tree
        if getattr(item, "item_type", None) == "SOCKET" and getattr(item, "in_out", None) == "INPUT"
    }


def _interface_panels(group):
    """Return real interface panels, excluding Blender's unnamed synthetic root."""
    return [
        item
        for item in group.interface.items_tree
        if getattr(item, "item_type", None) == "PANEL" and getattr(item, "name", "")
    ]


def _parent_name(item):
    """Return a readable interface parent name across Blender root representations."""
    return getattr(getattr(item, "parent", None), "name", "") or ""


def _panel_children(group, panel_name):
    """Return direct child item names for one native interface panel."""
    return [item.name for item in group.interface.items_tree if _parent_name(item) == panel_name]


def _expect_message(source, expected, name):
    """Compile source and require a controlled CompileError containing expected text."""
    try:
        compiler.create_expression_group(source, name)
    except CompileError as exc:
        check(expected in str(exc), f"{name}: expected {expected!r}, got {exc!s}")
        return
    raise AssertionError(f"{name} did not raise CompileError")


def test_interface_panel_basic_grouping_defaults_and_real_group_node():
    source = '''
def nf_fixture(a: Float['A'] = 1.0, b: Int['B'] = 2):
    panel([a, b], name="Main")
    a = a
    return (a,)
'''
    group = compile_group(source, "NFTest_panel_basic")
    panels = _interface_panels(group)
    check([panel.name for panel in panels] == ["Main"], f"unexpected panels: {[p.name for p in panels]}")
    check(bool(panels[0].default_closed) is False, "omitted collapsed did not remain False")
    inputs = _interface_inputs(group)
    check(_parent_name(inputs["A"]) == "Main", "A is not parented to Main")
    check(_parent_name(inputs["B"]) == "Main", "B is not parented to Main")
    check(_panel_children(group, "Main") == ["A", "B"], f"wrong Main order: {_panel_children(group, 'Main')}")
    check(abs(float(inputs["A"].default_value) - 1.0) < 1e-6, "A default changed by panel grouping")
    check(int(inputs["B"].default_value) == 2, "B default changed by panel grouping")

    wrapper = bpy.data.node_groups.new("NFTest_panel_basic_wrapper", "GeometryNodeTree")
    group_node = wrapper.nodes.new("GeometryNodeGroup")
    group_node.node_tree = group
    check(group_node.bl_idname == "GeometryNodeGroup", "fixture is not a real GeometryNodeGroup")
    check(group_node.node_tree is group or group_node.node_tree == group, "group node is not backed by panelized group")
    check([socket.name for socket in group_node.inputs] == ["A", "B"], "real group-node input order changed")


def test_interface_panel_multiple_panels_ungrouped_and_collapsed():
    source = '''
def nf_fixture(loose: Float['Loose'], a: Float['A'], b: Float['B'], c: Float['C']):
    panel([b, a], name="First")
    panel([c], name="Second", collapsed=True)
    loose = loose
    return (loose,)
'''
    group = compile_group(source, "NFTest_panel_multiple")
    panels = _interface_panels(group)
    check([panel.name for panel in panels] == ["First", "Second"], f"wrong panel order: {[p.name for p in panels]}")
    check(bool(panels[1].default_closed) is True, "collapsed=True did not set default_closed")
    inputs = _interface_inputs(group)
    check(_parent_name(inputs["Loose"]) == "", "ungrouped input did not remain at root")
    check(_panel_children(group, "First") == ["B", "A"], f"wrong First order: {_panel_children(group, 'First')}")
    check(_panel_children(group, "Second") == ["C"], "Second membership is wrong")

    wrapper = bpy.data.node_groups.new("NFTest_panel_multiple_wrapper", "GeometryNodeTree")
    group_node = wrapper.nodes.new("GeometryNodeGroup")
    group_node.node_tree = group
    physical_order = [socket.name for socket in group_node.inputs]
    check(
        physical_order == ["Loose", "B", "A", "C"],
        f"panelized callable order mismatch: {physical_order}",
    )


def test_interface_panel_rejects_implicit_external_input():
    """Only declared function parameters can appear in a panel prefix."""
    _expect_message('''
def nf_fixture(loose: Float['Loose']):
    panel([source_value], name="Inputs")
    return loose
''', "is not a function parameter", "NFTest_panel_implicit_rejected")


def test_interface_panel_rejects_invalid_members_and_arguments():
    cases = [
        ('''
def nf_fixture():
    panel([value], name="Bad")
    value = 1
    value = value
    return (value,)
''', "is not a function parameter"),
        ('''
def nf_fixture(x: Float['X']):
    panel([x * 2], name="Bad")
    x = x
    return (x,)
''', "simple parameter names"),
        ('''
def nf_fixture(x: Float['X']):
    panel(x, name="Bad")
    x = x
    return (x,)
''', "expects exactly one positional list or tuple"),
        ('''
def nf_fixture(x: Float['X']):
    panel([], name="Bad")
    x = x
    return (x,)
''', "requires one or more simple parameter names"),
        ('''
def nf_fixture(x: Float['X']):
    panel([x])
    x = x
    return (x,)
''', "panel() requires name="),
        ('''
def nf_fixture(x: Float['X']):
    panel([x], name="Bad", collapsed=1)
    x = x
    return (x,)
''', "collapsed must be Bool"),
        ('''
def nf_fixture(x: Float['X']):
    panel([x], name="Bad", extra=True)
    x = x
    return (x,)
''', "panel() unknown keyword"),
    ]
    for index, (source, message) in enumerate(cases):
        _expect_message(source, message, f"NFTest_panel_invalid_{index}")




def test_interface_panel_duplicate_membership_uses_resolved_socket_identity():
    cases = [
        '''
def nf_fixture(x: Float['X']):
    panel([x], name="One")
    panel([x], name="Two")
    x = x
    return (x,)
''',
        '''
def nf_fixture(a: Float['A']):
    panel([a, b], name="Bad")
    b = a
    a = a
    return (a,)
''',
        '''
def nf_fixture(a: Float['A']):
    panel([a], name="One")
    panel([b], name="Two")
    b = a
    a = a
    return (a,)
''',
    ]
    before = {group.name for group in bpy.data.node_groups}
    for index, source in enumerate(cases):
        _expect_message(source, "panel()", f"NFTest_panel_duplicate_{index}")
    after = {group.name for group in bpy.data.node_groups}
    leaked = sorted(name for name in after - before if name.startswith("NFTest_panel_duplicate_"))
    check(not leaked, f"failed panel builds leaked partial node groups: {leaked}")


def test_interface_panel_rejects_computed_and_local_function_outputs_as_members():
    _expect_message('''
def nf_fixture(source: Float['Source']):
    panel([x], name="Bad")
    x = source * 2
    return x
''', "is not a function parameter", "NFTest_panel_foreign_socket")


def test_interface_panel_duplicate_names_and_reserved_binding():
    _expect_message(
        '''
def nf_fixture(a: Float['A'], b: Float['B']):
    panel([a], name="Same")
    panel([b], name="Same")
    a = a
    return (a,)
''',
        "duplicate panel name: Same",
        "NFTest_panel_duplicate_name",
    )
    _expect_message('''
def nf_fixture():
    panel = 1
    x = 1
    return (x,)
''', "Cannot assign to panel", "NFTest_panel_reserved_binding")


def test_copy_interface_preserves_nested_native_panel_hierarchy():
    source = bpy.data.node_groups.new("NFTest_panel_nested_source", "GeometryNodeTree")
    outer = source.interface.new_panel(name="Outer", description="outer description", default_closed=False)
    first = source.interface.new_socket(name="First", in_out="INPUT", socket_type="NodeSocketFloat")
    source.interface.move_to_parent(first, outer, 0)
    inner = source.interface.new_panel(name="Inner", description="inner description", default_closed=True)
    source.interface.move_to_parent(inner, outer, 1)
    nested = source.interface.new_socket(name="Nested", in_out="INPUT", socket_type="NodeSocketInt")
    nested.default_value = 7
    source.interface.move_to_parent(nested, inner, 0)
    last = source.interface.new_socket(name="Last", in_out="INPUT", socket_type="NodeSocketFloat")
    source.interface.move_to_parent(last, outer, 2)
    source.interface.new_socket(name="Result", in_out="OUTPUT", socket_type="NodeSocketFloat")

    destination = bpy.data.node_groups.new("NFTest_panel_nested_destination", "GeometryNodeTree")
    destination = source.copy()

    panels = {panel.name: panel for panel in _interface_panels(destination)}
    check(set(panels) == {"Outer", "Inner"}, f"nested copy panels missing: {set(panels)}")
    check(_parent_name(panels["Outer"]) == "", "Outer did not remain root-level")
    check(_parent_name(panels["Inner"]) == "Outer", "Inner nesting was lost")
    check(
        _panel_children(destination, "Outer") == _panel_children(source, "Outer"),
        f"Outer sibling order changed: {_panel_children(source, 'Outer')} -> {_panel_children(destination, 'Outer')}",
    )
    check(_panel_children(destination, "Inner") == _panel_children(source, "Inner"), "Inner membership changed")
    check(panels["Outer"].description == "outer description", "Outer description was not copied")
    check(panels["Inner"].description == "inner description", "Inner description was not copied")
    check(bool(panels["Inner"].default_closed) is True, "nested default_closed was not copied")
    inputs = _interface_inputs(destination)
    check(int(inputs["Nested"].default_value) == 7, "nested socket default was not copied")


def test_interface_panel_rejects_aliases_and_keeps_parameter_identity():
    """Panel references name formal parameters, not local aliases or values."""
    group = compile_group('''
def nf_fixture(x: Float['X']):
    panel([x], name="Inputs")
    y = x
    return y
''', "NFTest_panel_exact_parameter")
    check(_parent_name(_interface_inputs(group)["X"]) == "Inputs", "declared input was not grouped")
    bpy.data.node_groups.remove(group)
    _expect_message('''
def nf_fixture(x: Float['X']):
    panel([y], name="Alias")
    y = x
    return y
''', "is not a function parameter", "NFTest_panel_alias_rejected")
    _expect_message('''
def nf_fixture(x: Float['X'], flag: Bool['Flag']):
    panel([y], name="Bad")
    if flag:
        y = x
    else:
        y = x
    return y
''', "is not a function parameter", "NFTest_panel_switch_alias")
    _expect_message('''
def nf_fixture(x: Float['X']):
    for i in repeat_range(1):
        x = x
    panel([x], name="Late")
    return x
''', "panel()", "NFTest_panel_after_repeat")


def test_reconciliation_rejects_ambiguous_native_fallback_without_guessing_ids():
    """Duplicate old name/type matches are replaced by one newly allocated native socket."""
    from NodeForge.blender.interface import reconcile_group_interface
    from NodeForge.core.nf_types import NFType
    from NodeForge.semantic.callable_contracts import GroupInputContract

    group = bpy.data.node_groups.new('NFInterfaceAmbiguousFallback', 'GeometryNodeTree')
    try:
        first = group.interface.new_socket(name='Value', in_out='INPUT', socket_type='NodeSocketFloat')
        second = group.interface.new_socket(name='Value', in_out='INPUT', socket_type='NodeSocketFloat')
        old_ids = {first.identifier, second.identifier}
        inputs, outputs = reconcile_group_interface(
            group, (GroupInputContract(None, 'Value', NFType.FLOAT, None, False, None),), (),
        )
        assert isinstance(inputs, tuple) and isinstance(outputs, tuple)
        assert len(inputs) == 1 and outputs == ()
        assert inputs[0].identifier not in old_ids
        assert [(item.identifier, item.name) for item in group.interface.items_tree] == [(inputs[0].identifier, 'Value')]
    finally:
        bpy.data.node_groups.remove(group)


def test_reconciliation_retains_declaration_ids_across_rename_reorder_and_panel_defaults():
    """Logical provenance retains physical IDs while final panel positions receive fresh metadata."""
    from NodeForge.blender import interface
    from NodeForge.core.compiler_identities import InputDeclarationId
    from NodeForge.core.nf_types import NFType
    from NodeForge.semantic.callable_contracts import GroupInputContract, GroupOutputContract
    from NodeForge.semantic.ir import IRPanelDeclaration

    group = bpy.data.node_groups.new('NFInterfaceDeclarationOrder', 'GeometryNodeTree')
    left = InputDeclarationId('interface:test', 'left', 0)
    right = InputDeclarationId('interface:test', 'right', 0)
    try:
        original = (GroupInputContract('left', 'Left', NFType.FLOAT, 1.0, True, left),
                    GroupInputContract('right', 'Right', NFType.FLOAT, 2.0, True, right))
        result = (GroupOutputContract(0, 'Result', NFType.FLOAT),)
        inputs, outputs = interface.reconcile_group_interface(group, original, result)
        ids = (inputs[0].identifier, inputs[1].identifier, outputs[0].identifier)
        changed = (GroupInputContract('right', 'Right renamed', NFType.FLOAT, 4.0, True, right),
                   GroupInputContract('left', 'Left renamed', NFType.FLOAT, 3.0, True, left))
        inputs, outputs = interface.reconcile_group_interface(
            group, changed, result, panels=(IRPanelDeclaration((left,), 'Moved', True),),
        )
        assert (inputs[0].identifier, inputs[1].identifier, outputs[0].identifier) == (ids[1], ids[0], ids[2])
        assert [item.name for item in inputs] == ['Right renamed', 'Left renamed']
        assert [item.default_value for item in inputs] == [4.0, 3.0]
        assert _parent_name(inputs[0]) == '' and _parent_name(inputs[1]) == 'Moved'
        assert _interface_panels(group)[0].default_closed is True
        records = interface._get_group_input_declarations(group)
        assert set(records) == {left.stable_key(), right.stable_key()}
        for declaration, item, default in ((right, inputs[0], 4.0), (left, inputs[1], 3.0)):
            record = records[declaration.stable_key()]
            assert record['declaration_id'] == declaration
            assert record['display_name'] == item.name and record['default'] == default
            assert record['socket_type'] == 'NodeSocketFloat' and record['occurrence'] == 0
    finally:
        bpy.data.node_groups.remove(group)


@pytest.mark.parametrize('phase', ['panels', 'metadata'])
def test_interface_reconciliation_failure_preserves_published_schema_and_external_users(monkeypatch, phase):
    """Mutation failures in the working interface cannot alter the published tree or its users."""
    from NodeForge.blender import interface

    source = '''def nf_fixture(left: Float["Left"] = 1.0, right: Float["Right"] = 2.0) -> Float:
    panel([left], name="First")
    return left + right
'''
    changed = '''def nf_fixture(left: Float["Left renamed"] = 3.0, right: Float["Right"] = 4.0) -> Float:
    panel([right], name="Moved", collapsed=True)
    return left + right
'''
    group = compile_group(source, 'NFInterfaceFailedReconcile')
    consumer = bpy.data.node_groups.new('NFInterfaceFailedReconcileUser', 'GeometryNodeTree')
    try:
        call = consumer.nodes.new('GeometryNodeGroup')
        call.node_tree = group
        call.inputs[0].default_value = 9.0
        sink = consumer.nodes.new('ShaderNodeMath')
        consumer.links.new(call.outputs[0], sink.inputs[0])
        pointer = group.as_pointer()
        before = interface._interface_signature(group)
        declarations = interface._get_group_input_declarations(group)
        defaults = interface._get_group_input_defaults(group)
        groups_before = {item.as_pointer() for item in bpy.data.node_groups}
        failure = RuntimeError('interface reconciliation mutation failed')
        target = '_create_interface_panel' if phase == 'panels' else 'write_class_socket_contracts'
        original = getattr(interface, target)
        candidates = []

        def fail(candidate, *args, **kwargs):
            """Fail after native changes at the selected existing transaction boundary."""
            original(candidate, *args, **kwargs)
            assert candidate.as_pointer() != pointer
            if phase == 'metadata':
                values = [item.default_value for item in candidate.interface.items_tree
                          if item.item_type == 'SOCKET' and item.in_out == 'INPUT']
                assert sorted(values) == [3.0, 4.0]
            candidates.append(candidate.as_pointer())
            raise failure

        monkeypatch.setattr(interface, target, fail)
        with pytest.raises(RuntimeError) as caught:
            compiler.update_expression_group(group, changed)
        assert caught.value is failure and len(candidates) == 1
        assert group.as_pointer() == call.node_tree.as_pointer() == pointer
        assert interface._interface_signature(group) == before
        assert interface._get_group_input_declarations(group) == declarations
        assert interface._get_group_input_defaults(group) == defaults
        assert call.inputs[0].default_value == 9.0
        assert len(consumer.links) == 1
        assert consumer.links[0].from_socket == call.outputs[0] and consumer.links[0].to_socket == sink.inputs[0]
        assert {item.as_pointer() for item in bpy.data.node_groups} == groups_before
    finally:
        bpy.data.node_groups.remove(consumer)
        bpy.data.node_groups.remove(group)


def test_idproperty_conversion_failure_keeps_mapping_and_identity_fallbacks(caplog):
    """Failed sequence detection still tries mapping conversion, then the original value."""
    import logging
    from NodeForge.blender import interface

    error = RuntimeError('IDProperty probe sentinel')

    class FlakyItems:
        """Emulate a transient IDProperty access failure followed by an items lookup."""

        def __init__(self, mapping_available):
            """Choose whether the existing mapping fallback can read the value."""
            self.reads = 0
            self.mapping_available = mapping_available

        @property
        def items(self):
            """Fail sequence detection and optionally expose mapping data on retry."""
            self.reads += 1
            if self.reads == 1:
                raise error
            if not self.mapping_available:
                raise RuntimeError('IDProperty mapping sentinel')
            return lambda: [('nested', (1, 2))]

    for mapping_available in (True, False):
        value = FlakyItems(mapping_available)
        caplog.clear()
        with caplog.at_level(logging.DEBUG, logger=interface.__name__):
            result = interface._idprop_to_plain(value)
        if mapping_available:
            assert result == {'nested': [1, 2]}
        else:
            assert result is value
        record, = caplog.records
        assert record.levelno == logging.DEBUG
        assert 'FlakyItems' in record.getMessage() and 'IDProperty sequence' in record.getMessage()
        assert record.exc_info[1] is error
