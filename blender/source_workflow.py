"""Capture the exact source and identity of one editor or catalog invocation."""
from __future__ import annotations

from dataclasses import dataclass

from ..compiler import ensure_source_text_context, resolve_catalog_script
from ..compiler_identities import ModuleId, TEXT_MODULE_CONTEXT_PROP
from ..errors import CompileError


@dataclass(frozen=True)
class SourceInput:
    """Source snapshot with either a Text identity or a canonical disk identity."""

    source: str
    module_context: str | None = None
    source_module_id: ModuleId | None = None
    resolved_environment: object | None = None
    text: object | None = None
    tentative_identity: bool = False


def resolve_editor_text(context):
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
                text = area.spaces.active.text
                if text is not None:
                    texts[text.as_pointer()] = text
        if len(texts) == 1:
            return next(iter(texts.values()))
        if len(texts) > 1:
            raise CompileError('Multiple Text sources are open; compile from the desired Text Editor')
    raise CompileError('Open a Text source in the Text Editor')


def capture_editor_source(context) -> SourceInput:
    """Snapshot unsaved content and reserve, but do not persist, its Text identity."""
    text = resolve_editor_text(context)
    source = text.as_string()
    if not source.strip():
        raise CompileError('Compile Script requires a nonblank Text source')
    tentative = not bool(text.get(TEXT_MODULE_CONTEXT_PROP))
    identity = ensure_source_text_context(text, persist=False)
    return SourceInput(source, module_context=identity, text=text, tentative_identity=tentative)


def capture_catalog_source(namespace, source_origin, package_id='') -> SourceInput:
    """Read the selected disk module once using its admitted compilation environment."""
    record, source, environment = resolve_catalog_script(namespace, source_origin, package_id)
    return SourceInput(source, source_module_id=ModuleId(namespace.upper(), record.source_origin),
                       resolved_environment=environment)
