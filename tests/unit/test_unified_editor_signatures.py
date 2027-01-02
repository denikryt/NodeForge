"""Editor projections for unified .nf module and definition imports."""

from pathlib import Path

import pytest

from NodeForge.environment import packages
from NodeForge.editor.intelligence import SymbolIndex, cursor_assistance
from NodeForge.environment.environment_resolution import resolve_environment

pytestmark = pytest.mark.unit


def _at(source, index):
    """Ask for editor assistance at a marked cursor position."""
    offset = source.index('|')
    before = source[:offset]
    text = before + source[offset + 1:]
    return cursor_assistance(text, before.count('\n'), len(before.split('\n')[-1]), index)


@pytest.fixture
def index(tmp_path, monkeypatch):
    """Provide one real Local directory and source module without global installs."""
    local = tmp_path / 'local'
    (local / 'terrain').mkdir(parents=True)
    (local / 'terrain' / 'geometry.nf').write_text('''def move(geo: Geometry, offset: Vector["Offset"] = vector(1, 2, 3)) -> Geometry:
    return transform(geo, translation=offset)
def _resize(geo: Geometry, scale: Float = 1.5) -> Geometry:
    return transform(geo, scale=scale)
''', encoding='utf-8')
    monkeypatch.setattr('NodeForge.environment.local_sources._catalog_input_paths', lambda: ((local,), ()))
    packages.set_packages_dir_for_tests(tmp_path / 'packages')
    try:
        yield SymbolIndex(resolve_environment())
    finally:
        packages.set_packages_dir_for_tests(None)


def test_module_only_exposes_its_declarations(index):
    """Module selection never makes the file itself callable."""
    symbols = index.symbols('from local.terrain import geometry as geo')
    assert 'geo' not in symbols['']
    assert set(symbols['geo']) == {'move', '_resize'}
    signature = symbols['geo']['move'][0]
    assert [p.keyword for p in signature.parameters] == ['geo', 'offset']
    assert [p.default for p in signature.parameters] == [None, 'vector(1, 2, 3)']
    assert signature.parameters[1].display_label == 'Offset'
    assert [(o.name, o.typ) for o in signature.outputs] == [('Value', 'Geometry')]


def test_direct_member_alias_and_exact_parameter_keyword(index):
    """A directly imported member retains its definition's keyword names."""
    hint = _at('from local.terrain.geometry import move as go\nx = go(of|', index)
    assert [c.insert for c in hint.candidates] == ['offset=']
    assert hint.signatures[0].name == 'go'
    assert all(p.keyword != 'Offset' for p in hint.signatures[0].parameters)


def test_directory_member_completes_as_module_not_callable(index):
    """The editor can traverse directories without inventing file functions."""
    module = _at('from local import terrain as t\nx = t.ge|', index)
    assert [c.label for c in module.candidates] == ['geometry']
    member = _at('from local import terrain as t\nx = t.geometry.mo|', index)
    assert [c.label for c in member.candidates] == ['move']


def test_no_legacy_root_input_completion(index):
    """Old root-interface operations no longer appear as DSL callable completions."""
    names = index.symbols('') ['']
    assert 'input_float' not in names
    assert 'output' not in names

def test_extension_signature_displays_none_as_optional_without_changing_required_defaults():
    """Editor signatures distinguish omission from required and concrete defaults."""
    import inspect
    from NodeForge.editor.intelligence import _extension_signatures
    from NodeForge.core.extension_contracts import (
        ExtensionCallableId,
        ExtensionCallableSpec,
        ExtensionParameterSpec,
        TypeSpec,
    )
    from NodeForge.core.evaluation_modes import EvaluationMode
    from NodeForge.core.nf_types import NFType

    typ = TypeSpec("NF_SET", frozenset({NFType.FLOAT}))
    spec = ExtensionCallableSpec(
        ExtensionCallableId(("system", "test", "editor"), "sample"),
        (
            ExtensionParameterSpec("required", inspect.Parameter.POSITIONAL_OR_KEYWORD,
                                   typ, EvaluationMode.RUNTIME_ONLY),
            ExtensionParameterSpec("optional", inspect.Parameter.KEYWORD_ONLY,
                                   typ, EvaluationMode.RUNTIME_ONLY, None),
            ExtensionParameterSpec("amount", inspect.Parameter.KEYWORD_ONLY,
                                   typ, EvaluationMode.COMPILE_TIME_OR_RUNTIME, 1.5, NFType.FLOAT),
        ),
        typ,
    )
    editor_signature, = _extension_signatures("sample", (spec,))
    assert [parameter.default for parameter in editor_signature.parameters] == [None, "None", "1.5"]
    assert [parameter.keyword for parameter in editor_signature.parameters] == ["required", "optional", "amount"]

def test_local_source_return_types_follow_mtime_and_import_alias(index, tmp_path):
    """Local source refresh changes the cached projection without rebuilding the index."""
    path = tmp_path / 'local' / 'terrain' / 'geometry.nf'
    initial = _at('from local.terrain.geometry import move as go\nx = go(|', index)
    assert initial.signatures[0].outputs[0].typ == 'Geometry'
    import os
    prior_stamp = path.stat().st_mtime_ns
    path.write_text('''def move(geo: Geometry):
    out = node('X', outputs={'mesh': (ID('Mesh'), Geometry), 'uv': (ID('UV Map'), Vector)})
    return out.mesh, out.uv
''', encoding='utf-8')
    os.utime(path, ns=(prior_stamp + 10_000_000, prior_stamp + 10_000_000))
    updated = _at('from local.terrain.geometry import move as go\nx = go(|', index)
    assert updated.signatures[0].name == 'go'
    assert [(o.name, o.typ) for o in updated.signatures[0].outputs] == [
        ('Mesh', 'Geometry'), ('UV Map', 'Vector')]


def test_unresolved_source_does_not_change_core_or_parameter_contract(index):
    """Source inference cannot alter core signature keywords or unknown-call honesty."""
    core = _at('x = set_position(|', index)
    assert core.signatures and core.signatures[0].outputs[0].typ == 'Geometry'
    local = _at('from local.terrain.geometry import move as go\nx = go(of|', index)
    assert [item.insert for item in local.candidates] == ['offset=']
    assert local.signatures[0].parameters[1].keyword == 'offset'

def test_root_input_completion_and_help(index):
    """Input is available as a new directive, without restoring input_* spellings."""
    hint = _at("size = inpu|", index)
    assert any(candidate.insert == "input" for candidate in hint.candidates)
    hint = _at("size = input(|", index)
    assert hint.signatures and hint.signatures[0].result_kind == "root_input"
    assert any(candidate.insert == "name=" for candidate in hint.candidates)
