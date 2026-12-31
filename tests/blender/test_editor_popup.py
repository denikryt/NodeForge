"""Blender-bound popup layout checks: no repeated parameters or clipped signature line."""

import pytest
from types import SimpleNamespace

from NodeForge.editor.blender_ui import _popup_rows
from NodeForge.editor.intelligence import Assistance, Output, Parameter, Signature, Suggestion


def test_parameter_rows_show_single_keyword_and_typed_return():
    """Keyword candidates reuse signature rows instead of repeating label and detail."""
    sig = Signature('circle_points', (
        Parameter('Count', 'Int', '16', 'count'),
        Parameter('Radius', 'Float', '1.0', 'radius'),
        Parameter('Start Angle', 'Float', '0.0', 'start_angle'),
    ), (Output('Geometry', 'Geometry'),))
    candidates = tuple(Suggestion(p.keyword + '=', p.keyword + '=', 'parameter', p.label())
                       for p in sig.parameters)
    rows = _popup_rows(Assistance(candidates=candidates, signatures=(sig,)), 1, 600)
    labels = [row[0] for row in rows]
    assert labels == [
        'circle_points(', '  count: Int = 16', '  radius: Float = 1.0',
        '  start_angle: Float = 0.0', ')', '→ Geometry: Geometry',
    ]
    assert rows[2][1] is True


def test_many_parameters_fit_vertically_and_keep_focus_visible():
    """A long signature limits its parameter rows and centers the active field."""
    sig = Signature('large', tuple(Parameter(f'param{i}', 'Int', keyword=f'param{i}')
                                   for i in range(24)), (Output('Result', 'Float'),))
    rows = _popup_rows(Assistance(signatures=(sig,), active_parameter=17), 0, 240)
    labels = [row[0] for row in rows]
    assert labels[0].startswith('large(  ')
    assert '  param17: Int' in labels
    assert labels[-1] == '→ Result: Float'
    assert 21 * len(rows) + 8 <= 240


def test_multiple_outputs_remain_separate_rows():
    """Multiple result sockets retain their names, types, and public ordering."""
    sig = Signature('split', (Parameter('mesh', 'Geometry', keyword='mesh'),), (
        Output('Mesh', 'Geometry'), Output('Distance', 'Float'), Output('Valid', 'Bool'),
    ))
    rows = _popup_rows(Assistance(signatures=(sig,)), 0, 480)
    assert [row[0] for row in rows][-4:] == [
        '→ 3 outputs:', '  Mesh: Geometry', '  Distance: Float', '  Valid: Bool',
    ]


class _FakeText:
    """Minimal Text snapshot with native selection and replacement semantics."""

    def __init__(self, source='nodes.', pointer=101):
        self.source = source
        self.pointer = pointer
        self.current_line_index = self.select_end_line_index = 0
        self.current_character = self.select_end_character = len(source)
        self.edits = []

    def cursor_set(self, character):
        self.current_character = self.select_end_character = character

    def select_set(self, line, start, end_line, end):
        self.current_line_index, self.current_character = line, start
        self.select_end_line_index, self.select_end_character = end_line, end

    def insert(self, *, text):
        self.edits.append(text)
        start = self.current_character
        self.source = self.source[:start] + text + self.source[self.select_end_character:]
        self.cursor_set(start + len(text))
        return {'FINISHED'}

    def as_pointer(self):
        return self.pointer

    def as_string(self):
        return self.source


@pytest.fixture
def popup_session(monkeypatch):
    """Run the real modal handler against an area-scoped, opt-in fake editor."""
    from NodeForge.editor import blender_ui as ui

    text = _FakeText()
    area = SimpleNamespace(
        as_pointer=lambda: 17,
        spaces=SimpleNamespace(active=SimpleNamespace(type='TEXT_EDITOR', text=text)),
        regions=[SimpleNamespace(type='WINDOW', tag_redraw=lambda: None)],
        tag_redraw=lambda: None,
    )
    window_manager = SimpleNamespace(nodeforge_assist_enabled=True)
    monkeypatch.setattr(ui, 'bpy', SimpleNamespace(
        context=SimpleNamespace(window_manager=window_manager),
        ops=SimpleNamespace(text=SimpleNamespace(insert=text.insert))))
    monkeypatch.setattr(ui._runtime, 'enabled', True)
    monkeypatch.setattr(ui._runtime, 'symbols', object())
    monkeypatch.setattr(ui._runtime, 'states', {})
    monkeypatch.setattr(ui._runtime, 'running_areas', {17})
    candidates = (Suggestion('mesh', 'mesh', 'function'), Suggestion('curve', 'curve', 'function'))
    calls = []

    def assistance(source, line, character, index, *, manual=False):
        calls.append((source, line, character, manual))
        return Assistance(candidates=candidates, line=line, replace_start=0, replace_end=len(source))

    monkeypatch.setattr(ui, 'cursor_assistance', assistance)
    context = SimpleNamespace(area=area, region=area.regions[0])
    operator = SimpleNamespace(area_pointer=17)
    operator.modal = lambda ctx, event: ui.NF_OT_editor_session.modal(operator, ctx, event)
    ui._refresh_state(area)

    def event(kind, *, unicode='', value='PRESS', ctrl=False, alt=False, oskey=False, shift=False):
        return SimpleNamespace(type=kind, value=value, unicode=unicode, ctrl=ctrl,
                               alt=alt, oskey=oskey, shift=shift)

    return ui, operator, context, text, calls, event


def test_open_and_caret_navigation_remain_passive(popup_session):
    """Opening, moving, or selecting text is not an automatic completion trigger."""
    ui, op, context, text, calls, event = popup_session
    state = ui._runtime.states[17]
    assert not state.help.candidates and not calls
    for key in ('UP_ARROW', 'DOWN_ARROW', 'LEFT_ARROW', 'RIGHT_ARROW', 'HOME', 'END', 'LEFTMOUSE'):
        assert op.modal(context, event(key)) == {'PASS_THROUGH'}
        text.cursor_set(2)
        ui._refresh_state(context.area)
        assert not state.help.candidates
    text.select_set(0, 0, 0, 2)
    assert op.modal(context, event('DOWN_ARROW', alt=True)) == {'RUNNING_MODAL'}
    assert not state.help.candidates and not calls


def test_actual_edit_opens_and_escape_keeps_hidden(popup_session):
    """A native edit, not a timer tick, opens assistance again after Escape."""
    ui, op, context, text, calls, event = popup_session
    state = ui._runtime.states[17]
    assert op.modal(context, event('TEXTINPUT', unicode='m', value='ANY')) == {'PASS_THROUGH'}
    text.insert(text='m')
    ui._refresh_state(context.area)
    assert state.help.candidates and calls[-1][-1] is False
    assert op.modal(context, event('ESC')) == {'RUNNING_MODAL'}
    for key in ('MOUSEMOVE', 'ESC', 'RIGHT_ARROW', 'LEFTMOUSE'):
        assert op.modal(context, event(key)) == {'PASS_THROUGH'}
        ui._refresh_state(context.area)
        assert not state.help.candidates
    assert op.modal(context, event('BACK_SPACE')) == {'PASS_THROUGH'}
    text.source = text.source[:-1]
    text.cursor_set(len(text.source))
    ui._refresh_state(context.area)
    assert state.help.candidates
    assert len(calls) == 2


def test_alt_arrows_open_and_navigate_current_suggestions(popup_session):
    """Only the exact Alt combinations operate the completion list."""
    ui, op, context, text, calls, event = popup_session
    state = ui._runtime.states[17]
    assert op.modal(context, event('DOWN_ARROW', alt=True)) == {'RUNNING_MODAL'}
    assert state.selection == 0 and calls[-1][-1] is True
    assert op.modal(context, event('DOWN_ARROW', alt=True)) == {'RUNNING_MODAL'}
    assert state.selection == 1
    assert op.modal(context, event('UP_ARROW', alt=True)) == {'RUNNING_MODAL'}
    assert state.selection == 0
    for modifiers in ({}, {'shift': True}, {'ctrl': True, 'shift': True}, {'alt': True, 'shift': True}):
        op.modal(context, event('DOWN_ARROW', alt=True))
        assert op.modal(context, event('DOWN_ARROW', **modifiers)) == {'PASS_THROUGH'}
        assert not state.help.candidates


def test_escape_dismisses_signature_only_and_pending_edit(popup_session):
    """Signature-only and not-yet-calculated popups both respect Escape."""
    ui, op, context, text, calls, event = popup_session
    state = ui._runtime.states[17]
    state.help = Assistance(signatures=(Signature('cube'),))
    assert op.modal(context, event('ESC')) == {'RUNNING_MODAL'}
    assert not state.help.signatures
    assert op.modal(context, event('TEXTINPUT', unicode='m', value='ANY')) == {'PASS_THROUGH'}
    text.insert(text='m')
    assert op.modal(context, event('ESC')) == {'RUNNING_MODAL'}
    ui._refresh_state(context.area)
    assert not state.help.candidates and not calls


@pytest.mark.parametrize('region_type', ['HEADER', 'UI', None])
def test_non_text_region_keys_do_not_change_popup_state(popup_session, region_type):
    """Only the text WINDOW region owns the popup shortcuts."""
    ui, op, context, text, calls, event = popup_session
    op.modal(context, event('DOWN_ARROW', alt=True))
    state = ui._runtime.states[17]
    original = (state.key, state.help, state.selection, state.pending_edit)
    context.region = SimpleNamespace(type=region_type) if region_type else None
    for key in ('RET', 'NUMPAD_ENTER', 'TAB', 'UP_ARROW', 'DOWN_ARROW', 'ESC', 'LEFTMOUSE', 'TEXTINPUT'):
        assert op.modal(context, event(key, alt=key == 'DOWN_ARROW')) == {'PASS_THROUGH'}
        assert (state.key, state.help, state.selection, state.pending_edit) == original
        assert text.source == 'nodes.' and not text.edits


def test_tab_replaces_whole_identifier_once(popup_session):
    """The replacement spans both sides of the caret and is one native edit."""
    ui, op, context, text, calls, event = popup_session
    text.cursor_set(2)
    assert op.modal(context, event('DOWN_ARROW', alt=True)) == {'RUNNING_MODAL'}
    assert op.modal(context, event('TAB')) == {'RUNNING_MODAL'}
    assert text.source == 'mesh' and text.edits == ['mesh']
    assert op.modal(context, event('TAB')) == {'PASS_THROUGH'}
    assert text.edits == ['mesh']
    ui._refresh_state(context.area)
    assert not ui._runtime.states[17].help.candidates


@pytest.mark.parametrize('key,modifiers', [
    ('RET', {}), ('NUMPAD_ENTER', {}), ('RET', {'ctrl': True, 'shift': True}),
    ('TAB', {'shift': True}), ('TAB', {'ctrl': True}), ('TAB', {'alt': True}),
])
def test_native_keys_are_not_consumed(popup_session, key, modifiers):
    """Enter, compile and modified Tab keep Blender's native behavior."""
    ui, op, context, text, calls, event = popup_session
    op.modal(context, event('DOWN_ARROW', alt=True))
    assert op.modal(context, event(key, **modifiers)) == {'PASS_THROUGH'}
    assert not text.edits and not ui._runtime.states[17].help.candidates


@pytest.mark.parametrize('mutation', ['caret', 'source', 'datablock', 'selection'])
def test_stale_completion_is_never_inserted(popup_session, mutation):
    """A change between timer ticks invalidates both insertion and navigation."""
    ui, op, context, text, calls, event = popup_session
    op.modal(context, event('DOWN_ARROW', alt=True))
    if mutation == 'caret':
        text.cursor_set(2)
    elif mutation == 'source':
        text.source += 'm'
    elif mutation == 'datablock':
        text.pointer = 102
    else:
        text.select_set(0, 1, 0, 3)
    assert op.modal(context, event('UP_ARROW', alt=True)) == {'PASS_THROUGH'}
    assert op.modal(context, event('TAB')) == {'PASS_THROUGH'}
    assert not text.edits
    ui._refresh_state(context.area)
    assert not ui._runtime.states[17].help.candidates


def test_adaptive_popup_width(monkeypatch):
    """Measure visible text, keep padding, and clamp to the actual editor width."""
    from NodeForge.editor import blender_ui as ui
    monkeypatch.setattr(ui, 'blf', SimpleNamespace(dimensions=lambda font, label: (len(label) * 8, 12)))
    rows = [('cube(', False, 'heading'), ('  size: Float = 1.0', False, 'parameter')]
    assert ui._popup_width(rows, 800) == 18 + 8 * len(rows[1][0])
    assert ui._popup_width(rows, 100) == 88
    assert ui._popup_width([('x' * 100, False, 'option')], 800) == 520


def test_source_outputs_share_popup_rows_and_preview_with_overflow():
    """AST-derived outputs feed the existing row renderer without a parallel formatter."""
    from NodeForge.editor.intelligence import _def_signatures, _return_preview
    source = """def many():
    result = node('X', outputs={'a': (ID('Mesh'), Geometry), 'b': (ID('Top'), Bool), 'c': (ID('Bottom'), Bool), 'd': (ID('Side'), Bool), 'e': (ID('UV Map'), Vector)})
    return result.a, result.b, result.c, result.d, result.e
"""
    signature = _def_signatures(source)['many'][0]
    rows = _popup_rows(Assistance(signatures=(signature,)), 0, 500)
    assert [row[0] for row in rows][-6:] == [
        '→ 5 outputs:', '  Mesh: Geometry', '  Top: Bool', '  Bottom: Bool',
        '  Side: Bool', '  … +1 outputs']
    assert _return_preview(signature) == '→ (Geometry, Bool, Bool, Bool, Vector)'


def test_real_blender_text_editor_completion_and_native_navigation():
    """Exercise real Text selection, native insertion, and graph-free modal handling."""
    import bpy
    from NodeForge.editor import blender_ui as ui
    from NodeForge.editor.intelligence import SymbolIndex
    from NodeForge.semantic.source_environment import ResolvedCatalog
    from NodeForge.environment.resolved_environment import ResolvedEnvironment

    area = bpy.context.screen.areas[0]
    old_type = area.type
    manager = bpy.context.window_manager
    initially_enabled = ui._runtime.enabled
    old_assist = getattr(manager, 'nodeforge_assist_enabled', False)
    before_groups = set(bpy.data.node_groups.keys())
    text = bpy.data.texts.new('NFTest_PopupRealEditor')
    other = bpy.data.texts.new('NFTest_PopupOtherText')
    pointer = area.as_pointer()
    original_symbols = ui._runtime.symbols
    try:
        if not initially_enabled:
            ui.register()
        ui._runtime.symbols = SymbolIndex(ResolvedEnvironment({
            name: ResolvedCatalog(name, {}) for name in ('functions', 'examples', 'local')}))
        manager.nodeforge_assist_enabled = True
        area.type = 'TEXT_EDITOR'
        area.spaces.active.text = text
        region = next(item for item in area.regions if item.type == 'WINDOW')
        operator = SimpleNamespace(area_pointer=pointer)
        ui._runtime.running_areas.add(pointer)

        def event(key, **modifiers):
            data = dict(type=key, value='PRESS', unicode='', ctrl=False,
                        alt=False, oskey=False, shift=False)
            data.update(modifiers)
            return SimpleNamespace(**data)

        def modal(key, **modifiers):
            return ui.NF_OT_editor_session.modal(operator, bpy.context, event(key, **modifiers))

        with bpy.context.temp_override(area=area, region=region):
            text.from_string('x = cube(size=1)\ny = cu')
            text.cursor_set(0, character=6)
            ui._refresh_state(area)
            state = ui._runtime.states[pointer]
            assert not state.help.candidates
            assert modal('DOWN_ARROW', alt=True) == {'RUNNING_MODAL'}
            assert any(item.insert == 'cube' for item in state.help.candidates)
            assert modal('TAB') == {'RUNNING_MODAL'}
            assert text.as_string() == 'x = cube(size=1)\ny = cu'
            assert text.current_character == 8
            assert modal('DOWN_ARROW') == {'PASS_THROUGH'}
            bpy.ops.text.move(type='NEXT_LINE')
            ui._refresh_state(area)
            assert not state.help.candidates

            text.from_string('cu')
            text.cursor_set(0, character=2)
            assert modal('TEXTINPUT', unicode='b', value='ANY') == {'PASS_THROUGH'}
            bpy.ops.text.insert(text='b')
            ui._refresh_state(area)
            assert state.help.candidates
            assert modal('ESC') == {'RUNNING_MODAL'}
            ui._refresh_state(area)
            assert not state.help.candidates
            assert modal('DOWN_ARROW', alt=True) == {'RUNNING_MODAL'}
            assert modal('RET') == {'PASS_THROUGH'}
            bpy.ops.text.line_break()
            ui._refresh_state(area)
            assert text.as_string() == 'cub\n' and not state.help.candidates

            text.from_string('x = cube(size=1')
            text.cursor_set(0, character=len(text.as_string()))
            assert modal('DOWN_ARROW', alt=True) == {'RUNNING_MODAL'}
            assert state.help.signatures and not state.help.candidates
            assert modal('ESC') == {'RUNNING_MODAL'}
            assert not state.help.signatures

            text.from_string('cu')
            text.cursor_set(0, character=2)
            assert modal('DOWN_ARROW', alt=True) == {'RUNNING_MODAL'}
            area.spaces.active.text = other
            other.from_string('cu')
            other.cursor_set(0, character=2)
            assert modal('TAB') == {'PASS_THROUGH'}
            assert other.as_string() == 'cu'
            ui._refresh_state(area)
            assert not state.help.candidates
    finally:
        ui._runtime.states.pop(pointer, None)
        ui._runtime.running_areas.discard(pointer)
        manager.nodeforge_assist_enabled = old_assist
        area.type = old_type
        bpy.data.texts.remove(text)
        bpy.data.texts.remove(other)
        if not initially_enabled:
            ui.unregister()
        ui._runtime.symbols = original_symbols
    assert set(bpy.data.node_groups.keys()) == before_groups


def test_raw_node_declared_selectors_match_blender_mesh_cube_sockets():
    """The supplied Blender 5.2 Mesh Cube exposes the declared Mesh/UV Map sockets."""
    import bpy
    from NodeForge.editor.intelligence import _def_signatures
    signatures = _def_signatures("""def mesh_cube():
    result = node('GeometryNodeMeshCube', outputs={'mesh': (ID('Mesh'), Geometry), 'uv': (ID('UV Map'), Vector)})
    return result.mesh, result.uv
""")
    tree = bpy.data.node_groups.new('NFTest_CompletionSocketNames', 'GeometryNodeTree')
    try:
        native = tree.nodes.new('GeometryNodeMeshCube')
        expected = [(socket.name, {'NodeSocketGeometry': 'Geometry',
                                   'NodeSocketVector': 'Vector'}[socket.bl_idname])
                    for socket in native.outputs if socket.name in {'Mesh', 'UV Map'}]
        assert [(o.name, o.typ) for o in signatures['mesh_cube'][0].outputs] == expected
        assert [socket.identifier for socket in native.outputs if socket.name in {'Mesh', 'UV Map'}] == [
            'Mesh', 'UV Map']
    finally:
        bpy.data.node_groups.remove(tree)


def test_class_method_popup_hides_self_and_displays_class_return():
    """The real class-aware editor projection fits the ordinary popup contract."""
    from NodeForge.editor.intelligence import SymbolIndex, cursor_assistance
    from NodeForge.environment.environment_resolution import resolve_environment
    source = """class Shape:
    width: Float
    def scaled(self, factor: Float = 1.0) -> Shape:
        return Shape(self.width*factor)
shape=Shape(2.0)
result=shape.scaled("""
    last = source.splitlines()[-1]
    hint = cursor_assistance(source, source.count("\n"), len(last), SymbolIndex(resolve_environment()))
    assert [parameter.name for parameter in hint.signatures[0].parameters] == ["factor"]
    rows = _popup_rows(hint, 0, 480)
    labels = [row[0] for row in rows]
    assert labels == ["scaled(", "  factor: Float = 1.0", ")", "→ Value: Shape"]
    assert not any("self" in label for label in labels)

def test_internal_assistance_failure_logs_traceback(popup_session, monkeypatch, caplog):
    """Keep the popup error string without discarding the original exception in logs."""
    from NodeForge.core.errors import InternalCompilerError
    ui, _op, context, _text, _calls, _event = popup_session
    error = InternalCompilerError('injected assistance failure')

    def fail(*args, **kwargs):
        raise error

    monkeypatch.setattr(ui, 'cursor_assistance', fail)
    ui._refresh_state(context.area, manual=True)
    assert ui._runtime.states[17].error == str(error)
    records = [record for record in caplog.records if record.name == ui.__name__]
    assert len(records) == 1
    assert records[0].exc_info == (type(error), error, error.__traceback__)


def test_refresh_discards_area_help_and_rebuilds_symbol_cache(popup_session, monkeypatch):
    """Reuse one symbol snapshot until explicit refresh clears all area assistance."""
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    from NodeForge.semantic.source_environment import ResolvedCatalog

    ui, _op, context, text, _calls, _event = popup_session
    environment = ResolvedEnvironment({
        name: ResolvedCatalog(name, {}) for name in ("functions", "examples", "local")
    })
    captures = []

    def capture_environment() -> ResolvedEnvironment:
        """Count environment captures independently of cursor assistance calls."""
        captures.append(environment)
        return environment

    monkeypatch.setattr(ui, 'resolve_environment', capture_environment)
    ui._runtime.symbols = None
    ui._refresh_state(context.area, manual=True)
    first = ui._runtime.symbols
    assert first is not None and first.environment is environment
    ui._refresh_state(context.area, manual=True)
    assert ui._runtime.symbols is first and captures == [environment]
    ui._runtime.states[18] = ui._EditorState(
        key=ui._snapshot(text), help=ui._runtime.states[17].help,
        selection=1, pending_edit=True, error='stale diagnostic',
    )
    result = ui.NF_OT_refresh_editor_symbols.execute(SimpleNamespace(), context)
    assert result == {'FINISHED'} and ui._runtime.symbols is None
    for state in ui._runtime.states.values():
        assert state.key is None and state.help == Assistance()
        assert state.selection == 0 and not state.pending_edit and state.error == ''
    ui._refresh_state(context.area, manual=True)
    assert captures == [environment, environment]
    assert ui._runtime.symbols is not first
