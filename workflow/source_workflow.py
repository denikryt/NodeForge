"""Capture the exact source and identity of one editor or catalog invocation."""
from __future__ import annotations

from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from bpy.types import Context, Text, Area, SpaceTextEditor, SpaceNodeEditor

from ..semantic.services import SourceEnvironment
from ..core.source_catalog import LibraryEntryRecord

from dataclasses import dataclass

from .compiler import ensure_source_text_context, resolve_catalog_script
from ..core.compiler_identities import ModuleId, TEXT_MODULE_CONTEXT_PROP
from ..core.errors import CompileError

from ..core.source_catalog import _path_key
from pathlib import Path
from ..environment import catalog, packages
from ..environment.local_sources import local_candidate_records, ensure_local_catalog_dir


@dataclass(frozen=True)
class SourceInput:
    """Source snapshot with either a Text identity or a canonical disk identity."""

    source: str
    module_context: str | None = None
    source_module_id: ModuleId | None = None
    resolved_environment: SourceEnvironment | None = None
    text: Text | None = None
    tentative_identity: bool = False


def resolve_editor_text(context: Context) -> Text:
    """Read the invoking Text or the sole distinct Text on this same screen."""
    space = getattr(context, 'space_data', None)
    if getattr(space, 'type', None) == 'TEXT_EDITOR':
        text = getattr(space, 'text', None)
        if text is not None:
            return text
    elif (getattr(space, 'type', None) == 'NODE_EDITOR'
          and getattr(space, 'tree_type', None) == 'GeometryNodeTree'):
        texts = {}
        for area in getattr(getattr(context, 'screen', None), 'areas', ()):
            if area.type == 'TEXT_EDITOR':
                text = cast("SpaceTextEditor", area.spaces.active).text
                if text is not None:
                    texts[text.as_pointer()] = text
        if len(texts) == 1:
            return next(iter(texts.values()))
        if len(texts) > 1:
            raise CompileError('Compile from the Text Editor or show one Text on this screen (multiple Texts are open)')
    raise CompileError('Compile from the Text Editor or show one Text on this screen')


def current_text_or_none(context: Context) -> Text | None:
    """Resolve a current Text for read-only UI eligibility checks."""
    try:
        return resolve_editor_text(context)
    except CompileError:
        return None


def read_editor_source(context: Context) -> tuple[Text, str]:
    """Read and validate the exact current Text without creating a source identity."""
    text = resolve_editor_text(context)
    source = text.as_string()
    if not source.strip():
        raise CompileError('Compile Script requires a nonblank Text source')
    return text, source


def capture_editor_source(context: Context) -> SourceInput:
    """Snapshot unsaved content and reserve, but do not persist, its Text identity."""
    text, source = read_editor_source(context)
    tentative = not bool(text.get(TEXT_MODULE_CONTEXT_PROP))
    identity = ensure_source_text_context(text, persist=False)
    return SourceInput(source, module_context=identity, text=text, tentative_identity=tentative)


def capture_catalog_source(namespace: str, source_origin: str, package_id: str = "") -> SourceInput:
    """Read the selected disk module once using its admitted compilation environment."""
    record, source, environment = resolve_catalog_script(namespace, source_origin, package_id)
    return SourceInput(source, source_module_id=ModuleId(namespace.upper(), record.source_origin),
                       resolved_environment=environment)


def _text_reveal_area(context: Context) -> Area:
    """Choose the invoking Text area, the sole visible Text area, or the invoking GN area."""
    area = getattr(context, 'area', None)
    screen = getattr(context, 'screen', None)
    if area is None or screen is None or not any(candidate == area for candidate in screen.areas):
        raise CompileError('Open Script requires a live Text or Geometry Nodes editor')
    if area.type == 'TEXT_EDITOR':
        return area
    if area.type == 'NODE_EDITOR' and cast('SpaceNodeEditor', area.spaces.active).tree_type == 'GeometryNodeTree':
        text_areas = [candidate for candidate in screen.areas if candidate.type == 'TEXT_EDITOR']
        return text_areas[0] if len(text_areas) == 1 else area
    raise CompileError('Open Script requires a Text or Geometry Nodes editor')


def reveal_text(context: Context, text: Text, *, reset_view: bool = False) -> Text:
    """Reveal a Text, restoring the old editor and its display if assignment fails."""
    area = _text_reveal_area(context)
    old_type, old_ui_type = area.type, area.ui_type
    old_text_space = next((cast('SpaceTextEditor', space) for space in area.spaces if space.type == 'TEXT_EDITOR'), None)
    old_text = old_text_space.text if old_text_space is not None else None
    old_live_edit = old_text_space.use_live_edit if old_text_space is not None else False
    old_top = old_text_space.top if old_text_space is not None else 0
    try:
        if area.type != 'TEXT_EDITOR':
            area.type = 'TEXT_EDITOR'
        space = cast("SpaceTextEditor", area.spaces.active)
        space.use_live_edit = False
        space.text = text
        if reset_view:
            space.top = 0
        area.tag_redraw()
    except Exception:
        try:
            if area.type == 'TEXT_EDITOR':
                cast("SpaceTextEditor", area.spaces.active).text = old_text
                cast("SpaceTextEditor", area.spaces.active).use_live_edit = old_live_edit
                cast("SpaceTextEditor", area.spaces.active).top = old_top
            if area.type != old_type:
                area.type = old_type
                area.ui_type = old_ui_type
        finally:
            raise
    return text


def _reveal_created_text(context: Context, text: Text, *, name: str | None = None) -> Text:
    """Keep an imported Text on success and remove only that new ID on failure."""
    import bpy
    try:
        text.use_fake_user = True
        if name is not None:
            # Native syntax highlighting uses the Text name, not its filepath.
            text.name = name
        text.cursor_set(0, character=0)
        return reveal_text(context, text, reset_view=True)
    except Exception:
        bpy.data.texts.remove(text)
        raise


def open_internal_script(context: Context, name: str, source: str) -> Text:
    """Create an independent internal working copy without modifying other Texts."""
    import bpy
    _text_reveal_area(context)
    text = bpy.data.texts.new(name.removesuffix(".nf"))
    try:
        text.write(source)
    except Exception:
        bpy.data.texts.remove(text)
        raise
    return _reveal_created_text(context, text)


def _canonical_file_text(path: Path) -> Text | None:
    """Find a unique local editable Text bound to the exact physical file."""
    import bpy
    matches = [text for text in bpy.data.texts
               if text.filepath and _path_key(bpy.path.abspath(text.filepath, library=text.library)) == _path_key(path)]
    if len(matches) > 1:
        raise CompileError(f'Multiple Text datablocks reference {path}')
    if matches:
        text = matches[0]
        if text.library or text.is_library_indirect or not text.is_editable or text.is_in_memory:
            raise CompileError(f'Existing Text for {path} is read-only or internal')
        return text
    return None


def open_file_script(context: Context, path: Path | str) -> Text:
    """Open a validated UTF-8 .nf file, preserving any unique existing dirty buffer."""
    import bpy
    _text_reveal_area(context)
    try:
        requested = Path(bpy.path.abspath(str(path))).expanduser()
        path = requested.resolve(strict=True)
        if requested.suffix != '.nf' or path.suffix != '.nf' or not path.is_file():
            raise CompileError(f'Select an existing .nf script file: {requested}')
        existing = _canonical_file_text(path)
        if existing is not None:
            return reveal_text(context, existing)
        path.read_text(encoding='utf-8')
        text = bpy.data.texts.load(str(path), internal=False)
    except (OSError, UnicodeError) as exc:
        raise CompileError(f'Could not open script {path}: {exc}') from exc
    return _reveal_created_text(context, text, name=path.stem)


def resolve_structural_catalog_script(
    namespace: str, source_origin: str, package_id: str = "",
) -> tuple[LibraryEntryRecord, str]:
    """Coordinate physical source discovery without compiler or extension admission."""
    if namespace == "local":
        records = local_candidate_records()
    elif namespace == "examples":
        manifests = packages.active_package_manifest_snapshot()
        roots = tuple(root for root in packages.library_roots_from_manifests(namespace, manifests)
                      if root.package_id == package_id)
        records = catalog.candidate_records_from_inputs(namespace, package_roots=roots,
                                                        include_builtin_catalog=not package_id)
    else:
        raise CompileError("Expected a selected Local or Examples source")
    record = catalog.exact_catalog_record(records, namespace, source_origin, package_id)
    return record, catalog.read_selected_nf_script(record)


def open_catalog_script(context: Context, namespace: str, source_origin: str, package_id: str = "") -> Text:
    """Open live managed Local as a file-backed Text, or a detached working copy."""
    record, source = resolve_structural_catalog_script(namespace, source_origin, package_id)
    path = Path(record.source_origin)
    if namespace == 'local' and path.is_relative_to(ensure_local_catalog_dir().resolve()):
        return open_file_script(context, path)
    return open_internal_script(context, path.name, source)
