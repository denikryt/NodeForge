"""Opt-in Text Editor completion UI; Blender events stay outside language services.

The draw handler presents passive hints, while one lightweight modal handler per
participating Text Editor handles only popup navigation/acceptance. Ordinary
text.insert keymaps remain untouched, unlike some third-party completers.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from collections.abc import Sequence

if TYPE_CHECKING:
    from bpy.types import Text, Area, Event, Context, Header, Menu, Operator, KeyMap, KeyMapItem
    from gpu.types import GPUShader

import logging
from dataclasses import dataclass, field
from math import ceil

import bpy
import blf
import gpu
from gpu_extras.batch import batch_for_shader

from ..core.errors import CompileError, InternalCompilerError
from .intelligence import Assistance, SymbolIndex, cursor_assistance

from ..environment.environment_resolution import resolve_environment


_logger = logging.getLogger(__name__)


@dataclass
class _EditorState:
    """Track the last cursor snapshot and popup selection for one editor area."""

    key: tuple[int, str, int, int, int, int] | None = None
    help: Assistance = Assistance()
    selection: int = 0
    pending_edit: bool = False
    error: str = ""


@dataclass
class _EditorRuntimeState:
    """Own area assistance, the symbol cache and successful UI registrations."""

    states: dict[int, _EditorState] = field(default_factory=dict)
    running_areas: set[int] = field(default_factory=set)
    symbols: SymbolIndex | None = None
    draw_handle: object | None = None
    enabled: bool = False
    registered_classes: list[type[Operator]] = field(default_factory=list)
    header_registered: bool = False
    property_registered: bool = False
    text_menu_registered: bool = False
    compile_keymap_items: list[tuple[KeyMap, KeyMapItem]] = field(default_factory=list)


_runtime = _EditorRuntimeState()


def _snapshot(text: Text) -> tuple[int, str, int, int, int, int]:
    """Capture the text, caret and selection used by a visible suggestion."""
    return (text.as_pointer(), text.as_string(), text.current_line_index, text.current_character,
            text.select_end_line_index, text.select_end_character)


def _dismiss(state: _EditorState, key: tuple[int, str, int, int, int, int] | None) -> None:
    """Hide both kinds of assistance and consume pending automatic triggers."""
    state.key = key
    state.help = Assistance()
    state.selection = 0
    state.pending_edit = False
    state.error = ""


def _refresh_state(area: Area, *, manual: bool = False) -> None:
    """Show assistance after actual editor edits or an explicit request, never caret movement."""
    space = area.spaces.active
    if space.type != 'TEXT_EDITOR' or not bpy.context.window_manager.nodeforge_assist_enabled or space.text is None:
        _runtime.states.pop(area.as_pointer(), None)
        return
    key = _snapshot(space.text)
    state = _runtime.states.setdefault(area.as_pointer(), _EditorState())
    previous = state.key
    if previous == key and not manual:
        state.pending_edit = False
        return
    edited = (state.pending_edit and previous is not None
              and previous[0] == key[0] and previous[1] != key[1])
    _dismiss(state, key)
    if key[2:4] == key[4:6] and (manual or edited):
        try:
            if _runtime.symbols is None:
                _runtime.symbols = SymbolIndex(resolve_environment())
            state.help = cursor_assistance(key[1], key[2], key[3], _runtime.symbols, manual=manual)
        except Exception as exc:
            if isinstance(exc, InternalCompilerError) or not isinstance(exc, CompileError):
                _logger.exception("Editor assistance failed: %s", exc)
            state.error = str(exc)
    for region in area.regions:
        if region.type == 'WINDOW':
            region.tag_redraw()


def _editor_tick() -> float | None:
    """Poll opt-in Text Editors without modifying Blender's insertion keymap."""
    if not _runtime.enabled:
        return None
    active = set()
    for window in bpy.context.window_manager.windows:
        for area in window.screen.areas:
            if area.type != 'TEXT_EDITOR' or not bpy.context.window_manager.nodeforge_assist_enabled:
                continue
            pointer = area.as_pointer()
            active.add(pointer)
            _refresh_state(area)
            if pointer in _runtime.running_areas:
                continue
            region = next((r for r in area.regions if r.type == 'WINDOW'), None)
            if region is None:
                continue
            try:
                with bpy.context.temp_override(window=window, area=area, region=region):
                    bpy.ops.nf.editor_session('INVOKE_DEFAULT')
            except RuntimeError:
                continue
    for pointer in tuple(_runtime.states):
        if pointer not in active:
            _runtime.states.pop(pointer, None)
    _runtime.running_areas.intersection_update(active)
    return 0.10


def _rect(
    shader: GPUShader, x: float, y: float, width: float, height: float, color: tuple[float, float, float, float],
) -> None:
    """Draw one GPU rectangle in Text Editor region coordinates."""
    coords = ((x, y), (x + width, y), (x + width, y + height), (x, y + height))
    batch = batch_for_shader(shader, 'TRIS', {'pos': coords}, indices=((0, 1, 2), (0, 2, 3)))
    shader.bind()
    shader.uniform_float('color', color)
    batch.draw(shader)


def _popup_rows(hint: Assistance, selection: int, region_height: int) -> list[tuple[str, bool, str]]:
    """Build compact, scroll-windowed rows without duplicating keyword parameters."""
    rows = []
    parameter_candidates = hint.candidates and all(item.kind == "parameter" for item in hint.candidates)
    if hint.signatures and hint.signatures[0].result_kind == "root_output":
        rows.extend((f"output({signature.parameters[0].name})", False, "heading")
                    for signature in hint.signatures)
        rows.append(("Top-level only · Geometry values", False, "muted"))
        rows.append(("Replaces all root outputs; no return value", False, "muted"))
    elif hint.signatures and hint.signatures[0].result_kind == "root_input":
        rows.extend((label, False, "heading") for label in (
            'input(value, name="Label")', 'input(Geometry)', 'input(Type)', 'input() / **input()',
        ))
        rows.append(("Root-only declaration or typed parameter promotion", False, "muted"))
        rows.append(("Replaces all root inputs", False, "muted"))
    elif hint.signatures:
        signature = hint.signatures[0]
        outputs = signature.outputs
        output_lines = min(len(outputs), 4)
        footer_lines = 1 + (1 if len(outputs) <= 1 else output_lines + 2)
        other_candidates = () if parameter_candidates else hint.candidates[:8]
        available = max(1, (region_height - 28) // 21 - footer_lines - 1 - len(other_candidates))
        visible = min(12, available, len(signature.parameters))

        focus = hint.active_parameter
        if parameter_candidates and hint.candidates:
            selected_keyword = hint.candidates[selection].insert.removesuffix("=")
            for i, parameter in enumerate(signature.parameters):
                if parameter.keyword == selected_keyword:
                    focus = i
                    break
        start = max(0, min(focus - visible // 2, len(signature.parameters) - visible))
        end = start + visible
        title = f"{signature.name}("
        if start or end < len(signature.parameters):
            title += f"  {start + 1}-{end}/{len(signature.parameters)}"
        rows.append((title, False, "heading"))
        for index in range(start, end):
            parameter = signature.parameters[index]
            # Display the actual insertable spelling rather than repeating the
            # human-readable source label after a second keyword prefix.
            name = parameter.keyword or parameter.name
            label = name
            if parameter.typ:
                label += f": {parameter.typ}"
            if parameter.default is not None:
                label += f" = {parameter.default}"
            selected = (parameter_candidates and parameter.keyword is not None
                        and hint.candidates[selection].insert == parameter.keyword + "=")
            role = "active" if index == hint.active_parameter else "parameter"
            rows.append(("  " + label, selected, role))
        rows.append((")", False, "heading"))
        if signature.result_kind == "dynamic":
            rows.append(("→ dynamic result (unresolved)", False, "result"))
        elif signature.result_kind == "named" and len(outputs) == 1:
            result = outputs[0]
            rows.append((f"→ {{{result.key}: {result.typ}}}", False, "result"))
        elif len(outputs) == 1:
            result = outputs[0]
            rows.append((f"→ {result.name}: {result.typ}", False, "result"))
        elif len(outputs) > 1:
            rows.append((f"→ {len(outputs)} {'named ' if signature.result_kind == 'named' else ''}outputs:", False, "result"))
            for output in outputs[:output_lines]:
                rows.append((f"  {output.name}: {output.typ}", False, "result"))
            if len(outputs) > output_lines:
                rows.append((f"  … +{len(outputs) - output_lines} outputs", False, "muted"))
        else:
            rows.append(("→ type unknown", False, "muted"))
        if len(hint.signatures) > 1:
            rows.append((f"+{len(hint.signatures) - 1} overload(s)", False, "muted"))
        if parameter_candidates:
            # Keywords unique to another overload must remain selectable.
            visible_keys = {param.keyword for param in signature.parameters}
            for index, item in enumerate(hint.candidates):
                if item.insert.removesuffix("=") not in visible_keys:
                    rows.append((item.label + "  (other overload)", index == selection, "option"))
    else:
        other_candidates = hint.candidates[:8]

    if not parameter_candidates:
        start = max(0, min(selection - 4, len(hint.candidates) - 8))
        if len(hint.candidates) > 8:
            rows.append((f"Suggestions {start + 1}-{min(start + 8, len(hint.candidates))} / {len(hint.candidates)}", False, "muted"))
        for index in range(start, min(start + 8, len(hint.candidates))):
            item = hint.candidates[index]
            label = item.label + (f"   {item.detail}" if item.detail else "")
            rows.append((label, index == selection, "option"))
    return rows


def _fit_text(label: str, max_width: float) -> str:
    """Clip individual long fields by their rendered width, preserving layout."""
    if blf.dimensions(0, label)[0] <= max_width:
        return label
    ellipsis = "…"
    low, high = 0, len(label)
    while low < high:
        mid = (low + high + 1) // 2
        if blf.dimensions(0, label[:mid] + ellipsis)[0] <= max_width:
            low = mid
        else:
            high = mid - 1
    return label[:low] + ellipsis


def _popup_width(rows: Sequence[tuple[str, bool, str]], region_width: int) -> int:
    """Size the popup to its rendered rows, bounded by the available editor width."""
    content = ceil(max((blf.dimensions(0, label)[0] for label, _, _ in rows), default=0)) + 18
    return min(520, max(1, region_width - 12), max(80, content))


def _draw_overlay() -> None:
    """Draw parameter rows and typed results beside the Blender text cursor."""
    context = bpy.context
    area = context.area
    region = context.region
    if area is None or region is None:
        return
    state = _runtime.states.get(area.as_pointer())
    if state is None:
        return
    hint = state.help
    if not hint.candidates and not hint.signatures and not state.error:
        return
    space = area.spaces.active
    text = space.text
    if text is None or state.key != _snapshot(text):
        return
    x, y = space.region_location_from_cursor(text.current_line_index, text.current_character)
    if x < 0 or y < 0:
        return
    blf.size(0, 12)
    rows = _popup_rows(hint, state.selection, region.height)
    if state.error:
        rows.insert(0, ("NodeForge: " + state.error, False, "muted"))
    if not rows:
        return
    if region.width <= 30:
        return
    width = _popup_width(rows, region.width)
    row_height = 21
    height = row_height * len(rows) + 8
    x = min(max(6, x), max(6, region.width - width - 6))
    y = max(6, min(y - height - 8, region.height - height - 6))
    shader = gpu.shader.from_builtin('UNIFORM_COLOR')
    gpu.state.blend_set('ALPHA')
    try:
        _rect(shader, x, y, width, height, (0.08, 0.10, 0.14, 0.96))
        for i, (label, selected, role) in enumerate(rows):
            baseline = y + height - row_height * (i + 1) - 1
            if selected:
                _rect(shader, x + 3, baseline - 4, width - 6, row_height, (0.21, 0.35, 0.52, 0.90))
            if role == "active":
                color = (0.74, 0.88, 1.0, 1.0)
            elif role in {"heading", "result"}:
                color = (0.65, 0.82, 1.0, 1.0)
            elif role == "muted":
                color = (0.65, 0.68, 0.73, 1.0)
            else:
                color = (0.94, 0.94, 0.94, 1.0)
            blf.position(0, x + 9, baseline, 0)
            blf.color(0, *color)
            blf.draw(0, _fit_text(label, width - 18))
    finally:
        gpu.state.blend_set('NONE')


def _editing_event(event: Event) -> bool:
    """Recognize native text changes without taking over Blender's insertion keymap."""
    if event.type == 'TEXTINPUT':
        return True
    if event.value != 'PRESS':
        return False
    if event.type in {'BACK_SPACE', 'DEL'}:
        return True
    if (event.ctrl or event.oskey) and not event.alt and event.type in {'Z', 'Y', 'V', 'X'}:
        return True
    return bool(event.unicode and event.unicode.isprintable() and
                not (event.ctrl or event.alt or event.oskey))


_NAVIGATION_KEYS = frozenset({'LEFT_ARROW', 'RIGHT_ARROW', 'UP_ARROW', 'DOWN_ARROW',
                              'HOME', 'END', 'PAGE_UP', 'PAGE_DOWN', 'HOME_KEY', 'END_KEY',
                              'LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE', 'RET', 'NUMPAD_ENTER', 'TAB'})



class NF_OT_editor_session(bpy.types.Operator):
    """Receive popup navigation while allowing normal Text Editor keys through."""

    bl_idname = 'nf.editor_session'
    bl_label = 'NodeForge Completion Session'
    bl_options = {'INTERNAL'}

    def invoke(self, context: Context, event: Event) -> set[str]:
        """Start one modal listener per Text Editor area."""
        self.area_pointer = context.area.as_pointer()
        if self.area_pointer in _runtime.running_areas:
            return {'CANCELLED'}
        _runtime.running_areas.add(self.area_pointer)
        context.window_manager.modal_handler_add(self)
        return {'RUNNING_MODAL'}

    def modal(self, context: Context, event: Event) -> set[str]:
        """Accept fresh completions, navigate suggestions, and dismiss on Escape."""
        pointer = self.area_pointer
        if not _runtime.enabled or pointer not in _runtime.running_areas:
            _runtime.running_areas.discard(pointer)
            return {'CANCELLED'}
        if context.area is None or context.area.as_pointer() != pointer:
            return {'PASS_THROUGH'}
        space = context.area.spaces.active
        if space.type != 'TEXT_EDITOR' or not bpy.context.window_manager.nodeforge_assist_enabled or space.text is None:
            _runtime.running_areas.discard(pointer)
            _runtime.states.pop(pointer, None)
            return {'CANCELLED'}
        region = getattr(context, 'region', None)
        if region is None or region.type != 'WINDOW':
            return {'PASS_THROUGH'}
        if event.value != 'PRESS' and event.type != 'TEXTINPUT':
            return {'PASS_THROUGH'}
        text = space.text
        state = _runtime.states.setdefault(pointer, _EditorState())
        key = _snapshot(text)
        if state.key is None:
            state.key = key
        visible = bool(state.help.candidates or state.help.signatures or state.error)
        fresh = state.key == key and key[2:4] == key[4:6]
        exact_alt = event.alt and not (event.ctrl or event.oskey or event.shift)
        unmodified = not (event.alt or event.ctrl or event.oskey or event.shift)

        if event.value == 'PRESS':
            if event.type == 'ESC' and unmodified and (visible or state.pending_edit):
                _dismiss(state, key)
                context.area.tag_redraw()
                return {'RUNNING_MODAL'}

            if exact_alt and event.type in {'UP_ARROW', 'DOWN_ARROW'}:
                if fresh and state.help.candidates:
                    count = len(state.help.candidates)
                    state.selection = (state.selection + (1 if event.type == 'DOWN_ARROW' else -1)) % count
                    context.area.tag_redraw()
                    return {'RUNNING_MODAL'}
                if event.type == 'DOWN_ARROW':
                    _refresh_state(context.area, manual=True)
                    return {'RUNNING_MODAL'}
                if not fresh:
                    _dismiss(state, key)
                    context.area.tag_redraw()
                return {'PASS_THROUGH'}

            if event.type == 'TAB' and unmodified and fresh and state.help.candidates:
                hint = state.help
                lines = key[1].split('\n')
                if (0 <= state.selection < len(hint.candidates)
                        and hint.line == key[2] and 0 <= hint.line < len(lines)
                        and 0 <= hint.replace_start <= key[3] <= hint.replace_end <= len(lines[hint.line])):
                    suggestion = hint.candidates[state.selection]
                    # Replace the complete token in one native edit, not just its left prefix.
                    text.select_set(hint.line, hint.replace_start, hint.line, hint.replace_end)
                    bpy.ops.text.insert(text=suggestion.insert)
                    _dismiss(state, _snapshot(text))
                    context.area.tag_redraw()
                    return {'RUNNING_MODAL'}

            if event.type in _NAVIGATION_KEYS or ((event.ctrl or event.oskey) and event.type == 'A'):
                _dismiss(state, key)
                context.area.tag_redraw()
                return {'PASS_THROUGH'}

        if _editing_event(event):
            # Capture the live baseline on the first edit, including edits before an idle tick.
            if not state.pending_edit:
                _dismiss(state, key)
                context.area.tag_redraw()
            state.pending_edit = True
        return {'PASS_THROUGH'}



class NF_OT_refresh_editor_symbols(bpy.types.Operator):
    """Refresh installed package/Local catalogs for text completion."""

    bl_idname = 'nf.refresh_editor_symbols'
    bl_label = 'Refresh NodeForge Completions'

    def execute(self, context: Context) -> set[str]:
        """Discard captured environment and cursor assistance snapshots."""

        _runtime.symbols = None
        for state in _runtime.states.values():
            _dismiss(state, None)
        return {'FINISHED'}


def _draw_header(self: Header, context: Context) -> None:
    """Expose one window-manager toggle and explicit catalog refresh."""
    layout = self.layout
    layout.prop(context.window_manager, 'nodeforge_assist_enabled', text='NodeForge IntelliSense', toggle=True)
    if context.window_manager.nodeforge_assist_enabled:
        layout.operator('nf.refresh_editor_symbols', text='', icon='FILE_REFRESH')


def _draw_text_menu(self: Menu, context: Context) -> None:
    """Expose dedicated .nf file filters alongside native Text operations."""
    self.layout.operator('nf.open_nf_file', text='Open NodeForge Script...')
    self.layout.operator('nf.save_nf_file', text='Save NodeForge Script As...')



def register() -> None:
    """Register only NodeForge-owned editor UI, rolling back partial setups."""

    if _runtime.enabled:
        return
    try:
        if not _runtime.property_registered:
            bpy.types.WindowManager.nodeforge_assist_enabled = bpy.props.BoolProperty(
                name='NodeForge Completion',
                description='Show NodeForge call and argument suggestions', default=False,
            )
            _runtime.property_registered = True
        for cls in (NF_OT_editor_session, NF_OT_refresh_editor_symbols):
            if cls not in _runtime.registered_classes:
                bpy.utils.register_class(cls)
                _runtime.registered_classes.append(cls)
        if not _runtime.header_registered:
            bpy.types.TEXT_HT_header.append(_draw_header)
            _runtime.header_registered = True
        if not _runtime.text_menu_registered:
            bpy.types.TEXT_MT_text.append(_draw_text_menu)
            _runtime.text_menu_registered = True
        keyconfig = bpy.context.window_manager.keyconfigs.addon
        if keyconfig is not None and not _runtime.compile_keymap_items:
            keymap = keyconfig.keymaps.new(name='Text', space_type='TEXT_EDITOR', region_type='WINDOW')
            item = keymap.keymap_items.new('nf.compile_expression', 'RET', 'PRESS', ctrl=True, shift=True)
            _runtime.compile_keymap_items.append((keymap, item))
        if _runtime.draw_handle is None:
            _runtime.draw_handle = bpy.types.SpaceTextEditor.draw_handler_add(
                _draw_overlay, (), 'WINDOW', 'POST_PIXEL',
            )
        _runtime.enabled = True
        if not bpy.app.background and not bpy.app.timers.is_registered(_editor_tick):
            bpy.app.timers.register(_editor_tick, first_interval=0.2)
    except BaseException:
        unregister()
        raise


def unregister() -> None:
    """Undo only the editor registrations this module successfully owns."""

    _runtime.enabled = False
    if bpy.app.timers.is_registered(_editor_tick):
        bpy.app.timers.unregister(_editor_tick)
    if _runtime.draw_handle is not None:
        bpy.types.SpaceTextEditor.draw_handler_remove(_runtime.draw_handle, 'WINDOW')
        _runtime.draw_handle = None
    while _runtime.compile_keymap_items:
        keymap, item = _runtime.compile_keymap_items.pop()
        keymap.keymap_items.remove(item)
    if _runtime.text_menu_registered:
        bpy.types.TEXT_MT_text.remove(_draw_text_menu)
        _runtime.text_menu_registered = False
    if _runtime.header_registered:
        bpy.types.TEXT_HT_header.remove(_draw_header)
        _runtime.header_registered = False
    while _runtime.registered_classes:
        cls = _runtime.registered_classes[-1]
        bpy.utils.unregister_class(cls)
        _runtime.registered_classes.pop()
    if _runtime.property_registered:
        del bpy.types.WindowManager.nodeforge_assist_enabled
        _runtime.property_registered = False
    _runtime.states.clear()
    _runtime.running_areas.clear()
    _runtime.symbols = None
