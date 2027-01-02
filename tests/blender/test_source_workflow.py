"""Exact editor and disk source capture without graph or Text identity mutation."""

from types import SimpleNamespace

import bpy
import pytest

from NodeForge.environment import catalog, local_sources
from NodeForge.workflow import compiler
from NodeForge.workflow.source_workflow import (
    capture_catalog_source,
    capture_editor_source,
    resolve_editor_text,
    resolve_structural_catalog_script,
)
from NodeForge.core.compiler_identities import TEXT_MODULE_CONTEXT_PROP
from NodeForge.core.errors import CompileError
from NodeForge.core.source_catalog import LibraryEntryRecord, _path_key


@pytest.fixture
def texts():
    """Provide two independent unsaved Text buffers."""
    a = bpy.data.texts.new('Workflow A')
    b = bpy.data.texts.new('Workflow B')
    a.write('x = cube(1)')
    b.write('x = cube(2)')
    try:
        yield a, b
    finally:
        bpy.data.texts.remove(a)
        bpy.data.texts.remove(b)


def text_space(text):
    """Describe the live Text editor space for source resolution."""
    return SimpleNamespace(type='TEXT_EDITOR', text=text)


def gn_context(*texts):
    """Describe a GN editor with Text areas on the same screen."""
    areas = [SimpleNamespace(type='TEXT_EDITOR', spaces=SimpleNamespace(active=text_space(t))) for t in texts]
    return SimpleNamespace(space_data=SimpleNamespace(type='NODE_EDITOR', tree_type='GeometryNodeTree'),
                           screen=SimpleNamespace(areas=areas))


def test_invoking_text_over_other_visible_text(texts):
    """The invoking buffer wins regardless of other open Texts."""
    a, b = texts
    context = gn_context(a, b)
    context.space_data = text_space(b)
    source = capture_editor_source(context)
    assert source.source == b.as_string()
    assert source.text == b
    assert source.tentative_identity
    assert source.module_context.startswith('text:')
    assert TEXT_MODULE_CONTEXT_PROP not in b
    b.write('\n y = cube(3)')
    assert source.source != b.as_string()


def test_gn_deduplicates_live_text_and_rejects_missing_ambiguous_blank(texts):
    """One distinct visible source is required in GN, and it cannot be blank."""
    a, b = texts
    assert resolve_editor_text(gn_context(a, a, None)) == a
    for context in (gn_context(), gn_context(a, b)):
        with pytest.raises(CompileError):
            capture_editor_source(context)
    a.clear()
    with pytest.raises(CompileError, match='nonblank'):
        capture_editor_source(gn_context(a))


def test_existing_text_identity_is_reused_and_duplicate_rejected(texts):
    """Capture does not regenerate a stable identity or accept duplicated metadata."""
    a, b = texts
    identity = compiler.ensure_source_text_context(a)
    captured = capture_editor_source(gn_context(a))
    assert captured.module_context == identity and not captured.tentative_identity
    b[TEXT_MODULE_CONTEXT_PROP] = identity
    with pytest.raises(CompileError, match='duplicated'):
        capture_editor_source(gn_context(a))


def test_exact_catalog_capture_and_structural_lookup(tmp_path, monkeypatch):
    """Duplicate names remain distinct and structural Open never admits an environment."""
    a, b = tmp_path / 'one', tmp_path / 'two'
    a.mkdir()
    b.mkdir()
    first, second = a / 'script.nf', b / 'script.nf'
    first.write_text('x = cube(1)', encoding='utf-8')
    second.write_text('invalid DSL !!!', encoding='utf-8')
    calls = []
    def inputs():
        """Count physical inventory captures."""
        calls.append('local')
        return (a, b), ()
    monkeypatch.setattr(local_sources, '_catalog_input_paths', inputs)
    source = capture_catalog_source('local', _path_key(first))
    assert source.source == 'x = cube(1)'
    assert source.source_module_id.kind == 'LOCAL'
    assert source.source_module_id.origin == _path_key(first)
    assert source.module_context is None and source.text is None
    assert calls == ['local']
    def fail_environment():
        """Structural opening must not use declaration admission."""
        pytest.fail('Open resolved compilation environment')
    monkeypatch.setattr(compiler, '_make_compilation_environment', fail_environment)
    record, raw = resolve_structural_catalog_script('local', _path_key(second))
    assert raw == 'invalid DSL !!!' and record.source_path == second
    second.unlink()
    with pytest.raises(CompileError, match='unavailable'):
        resolve_structural_catalog_script('local', str(second))


def test_structural_local_lookup_nested_and_individually_linked_sources(tmp_path, monkeypatch):
    """Open resolves each physical origin despite duplicate public names."""
    managed = tmp_path / 'managed'
    linked = tmp_path / 'linked'
    paths = (managed / 'nested' / 'script.nf',
             linked / 'nested' / 'script.nf',
             tmp_path / 'external' / 'script.nf')
    for i, path in enumerate(paths):
        path.parent.mkdir(parents=True)
        path.write_text(f'invalid DSL {i} !!!', encoding='utf-8')
    monkeypatch.setattr(local_sources, '_catalog_input_paths',
                        lambda: ((managed, linked), (paths[2],)))
    candidates = {record.source_origin: record for record in local_sources.local_candidate_records()}
    assert set(candidates) == {_path_key(path) for path in paths}
    for i, path in enumerate(paths):
        origin = _path_key(path)
        record, source = resolve_structural_catalog_script('local', origin)
        assert record == candidates[origin]
        assert source == f'invalid DSL {i} !!!'


def test_selected_script_rejects_bad_path_and_owner(tmp_path):
    """A frozen record cannot admit a different path, non-script, owner or invalid UTF-8."""
    path = tmp_path / 'script.nf'
    path.write_bytes(b'\xff')
    record = LibraryEntryRecord('examples', 'script', 'script', path,
                                        source_path=path, source_origin=str(path), package_id='vendor.example')
    with pytest.raises(CompileError, match='unavailable'):
        catalog.exact_catalog_record([record], 'examples', str(path), 'wrong')
    assert catalog.exact_catalog_record([record], 'examples', str(path), 'vendor.example') == record
    with pytest.raises(CompileError, match='Could not read'):
        catalog.read_selected_nf_script(record)
    path.unlink()
    path.mkdir()
    with pytest.raises(CompileError, match='unavailable'):
        catalog.read_selected_nf_script(record)
    path.rmdir()
    replacement = tmp_path / 'replacement.nf'
    replacement.write_text('x = cube(2)', encoding='utf-8')
    path.symlink_to(replacement)
    with pytest.raises(CompileError, match='identity'):
        catalog.exact_catalog_record([record], 'examples', str(path), 'vendor.example')
    with pytest.raises(CompileError, match='unavailable'):
        catalog.read_selected_nf_script(record)


def test_bundled_and_package_examples_open_structurally(tmp_path, monkeypatch):
    """Open uses only structural owner registration and admits invalid DSL unchanged."""
    from NodeForge.environment import packages
    bundled = tmp_path / 'bundled'
    installed = tmp_path / 'packaged'
    for root in (bundled, installed):
        root.mkdir()
        (root / 'demo.nf').write_text(str(root), encoding='utf-8')
    monkeypatch.setattr(catalog, 'catalog_dir', lambda _namespace: bundled)
    manifest = object()
    monkeypatch.setattr(packages, 'active_package_manifest_snapshot', lambda: (manifest,))
    root = SimpleNamespace(path=installed, package_id='vendor.example',
                           package_name='Example', package_version='1.0.0')
    monkeypatch.setattr(packages, 'library_roots_from_manifests', lambda namespace, manifests: (root,))
    for path, owner in ((bundled / 'demo.nf', ''), (installed / 'demo.nf', root.package_id)):
        record, raw = resolve_structural_catalog_script('examples', str(path), owner)
        assert record.package_id == owner and raw == str(path.parent)
        with pytest.raises(CompileError, match='unavailable'):
            resolve_structural_catalog_script('examples', str(path), 'wrong')
    monkeypatch.setattr(packages, 'library_roots_from_manifests', lambda *_args: ())
    with pytest.raises(CompileError, match='unavailable'):
        resolve_structural_catalog_script('examples', str(installed / 'demo.nf'), root.package_id)


@pytest.mark.parametrize('kind,suffix', [('runtime', '.py'), ('script', '.nodeforge'), ('native', '.nf')])
def test_non_nf_script_records_are_rejected(tmp_path, kind, suffix):
    """Other catalog record types do not enter the ordinary script workflow."""
    path = tmp_path / ('script' + suffix)
    path.write_text('x = cube(1)', encoding='utf-8')
    record = LibraryEntryRecord('local', 'script', kind, path, source_path=path,
                                        source_origin=str(path))
    with pytest.raises(CompileError, match='unavailable'):
        catalog.read_selected_nf_script(record)
