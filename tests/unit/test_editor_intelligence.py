"""Editor intelligence must agree with selected package and Local namespaces."""

from pathlib import Path

import pytest

from NodeForge.environment import catalog, packages
from NodeForge.core.errors import CompileError, InternalCompilerError
from NodeForge.environment.environment_resolution import resolve_environment
from NodeForge.editor.intelligence import (
    Assistance, Output, Parameter, Signature, Suggestion, SymbolIndex, cursor_assistance,
)

pytestmark = pytest.mark.unit


@pytest.fixture
def editor_index(tmp_path, monkeypatch):
    """Build real frozen Local/package catalogs without touching user storage."""
    local = tmp_path / "local"
    (local / "terrain").mkdir(parents=True)
    (local / "terrain" / "move.nf").write_text(
        'def move(geometry: Geometry, scale_xy: Float["Scale XY"] = 2.0) -> Geometry:\n'
        '    return transform(geometry, scale=scale_xy)\n', encoding="utf-8"
    )
    (local / "simple.nf").write_text(
        'def radius(radius: Float = 1.0) -> Float:\n'
        '    return radius\n', encoding="utf-8"
    )
    monkeypatch.setattr("NodeForge.environment.local_sources._catalog_input_paths", lambda: ((local,), ()))
    packages.set_packages_dir_for_tests(tmp_path / "packages")
    yield SymbolIndex(resolve_environment()), tmp_path
    packages.set_packages_dir_for_tests(None)


def help_at_caret(source, index):
    """Analyze a caret denoted by a vertical bar in a source snippet."""
    offset = source.index("|")
    before = source[:offset]
    text = source[:offset] + source[offset + 1:]
    return cursor_assistance(text, before.count("\n"), len(before.split("\n")[-1]), index)


def test_directory_members_and_import_alias(editor_index):
    """Local directory aliases expose selected members, not arbitrary flat names."""
    index, _ = editor_index
    hint = help_at_caret('from local import terrain as t\nx = t.move.mo|', index)
    assert [c.label for c in hint.candidates] == ["move"]
    hint = help_at_caret('from local.terrain.move import move as go\nx = go(|', index)
    assert hint.signatures[0].name == "go"
    assert [p.keyword for p in hint.signatures[0].parameters] == ["geometry", "scale_xy"]
    assert "scale_xy=" in [c.insert for c in hint.candidates]


@pytest.mark.parametrize("fault_type", [RuntimeError, InternalCompilerError])
def test_directory_member_failure_reports_diagnostic_and_keeps_other_suggestions(
    editor_index, monkeypatch, caplog, fault_type,
):
    """Unexpected selection failures are visible without losing valid sibling members."""
    _, tmp_path = editor_index
    (tmp_path / "local" / "terrain" / "other.nf").write_text(
        "def other(x: Float):\n    return x\n", encoding="utf-8",
    )
    index = SymbolIndex(resolve_environment())
    local_index = index.environment.catalog("local").local_index
    source = "from local import terrain as t\nx = t.|"
    assert [item.label for item in help_at_caret(source, index).candidates] == ["move", "other"]
    fault = fault_type("injected directory member resolution failure")
    real_resolve = type(local_index).resolve_member

    def fail_member(self, parent, name, **kwargs):
        """Fail one actual catalog member, preserving normal selection for siblings."""
        if parent.import_path == ("terrain",) and name == "move":
            raise fault
        return real_resolve(self, parent, name, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(local_index), "resolve_member", fail_member)
        hint = help_at_caret(source, index)
    assert [item.label for item in hint.candidates] == ["other"]
    assert any(
        record.name == "NodeForge.editor.intelligence"
        and "local.terrain.move" in record.getMessage()
        and record.exc_info is not None
        and record.exc_info[1] is fault
        for record in caplog.records
    )
    assert [item.label for item in help_at_caret(source, index).candidates] == ["move", "other"]


def test_ambiguous_directory_member_remains_excluded_without_error_diagnostic(editor_index, caplog):
    """An actual file/directory collision stays safely absent from the completion list."""
    _, tmp_path = editor_index
    terrain = tmp_path / "local" / "terrain"
    (terrain / "move").mkdir()
    (terrain / "move" / "child.nf").write_text(
        "def child(x: Float):\n    return x\n", encoding="utf-8",
    )
    (terrain / "other.nf").write_text("def other(x: Float):\n    return x\n", encoding="utf-8")
    index = SymbolIndex(resolve_environment())
    local_index = index.environment.catalog("local").local_index
    with pytest.raises(CompileError, match="file-versus-directory"):
        local_index.resolve_member(local_index.resolve_directory(("terrain",)), "move")
    hint = help_at_caret("from local import terrain as t\nx = t.|", index)
    assert [item.label for item in hint.candidates] == ["other"]
    assert not any(record.name == "NodeForge.editor.intelligence" for record in caplog.records)


def test_local_flat_keywords_and_active_parameter(editor_index):
    """Imported Local source labels supply public keywords and call position."""
    index, _ = editor_index
    hint = help_at_caret('from local.simple import radius\nx = radius(ra|', index)
    assert [c.insert for c in hint.candidates] == ["radius="]
    hint = help_at_caret('from local.simple import radius\nx = radius(radius=|', index)
    assert hint.active_parameter == 0
    assert not hint.candidates


def test_builtins_nested_calls_and_comments(editor_index):
    """Nested commas don't advance the outer call; comment text is ignored."""
    index, _ = editor_index
    hint = help_at_caret('x = vector(1, 2,|', index)
    assert hint.signatures and hint.active_parameter == 2
    hint = help_at_caret('x = vector(1, vector(2, 3, 4),|', index)
    assert hint.active_parameter == 2
    hint = help_at_caret('x = 2 # cube(|', index)
    assert not hint.candidates and not hint.signatures


def test_unsaved_local_def(editor_index):
    """A local def becomes available without saving or compiling source."""
    index, _ = editor_index
    source = 'def spin(angle: Float, offset: Vector):\n    return angle\nx = spin(of|'
    hint = help_at_caret(source, index)
    assert hint.signatures[0].name == 'spin'
    assert [c.insert for c in hint.candidates] == ['offset=']


def test_package_source_and_extensions(editor_index):
    """The installed math package contributes source and Extension API callables."""
    index, tmp_path = editor_index
    import os
    archive = os.environ.get('NODEFORGE_MATH_TEST_ZIP')
    if archive is None:
        pytest.skip('math archive not supplied')
    packages.install_package_zip(Path(archive))
    index = SymbolIndex(resolve_environment())
    names = index.symbols('from packages import math')['math']
    assert 'layout_grid' in names
    assert 'sin' in names
    hint = help_at_caret('from packages import math\nx = math.la|', index)
    assert 'layout_grid' in [c.label for c in hint.candidates]
    hint = help_at_caret('from packages import math\nx = math.layout_grid(geometry, sp|', index)
    assert 'spacing=' in [c.insert for c in hint.candidates]
    hint = help_at_caret('from packages import math\nx = math.sin(|', index)
    assert hint.signatures and hint.signatures[0].parameters


def test_import_statement_completions(editor_index):
    """Complete Local/package import names before an import statement is valid."""
    index, _ = editor_index
    hint = help_at_caret('from local import te|', index)
    assert [item.insert for item in hint.candidates] == ['terrain']
    hint = help_at_caret('from local.terrain import mo|', index)
    assert [item.insert for item in hint.candidates] == ['move']
    hint = help_at_caret('from local import si|', index)
    assert [item.insert for item in hint.candidates] == ['simple']


def test_keyword_accounting_and_string_context(editor_index):
    """Nested keyword arguments cannot mark outer call inputs as already used."""
    index, _ = editor_index
    hint = help_at_caret('from local.simple import radius\nx = radius(radius=vector(x=1), |', index)
    assert hint.signatures and not hint.candidates
    hint = help_at_caret('from local.simple import radius\nx = radius("cu|', index)
    assert not hint.signatures and not hint.candidates


def test_exact_local_path_does_not_confuse_nested_same_name(editor_index):
    """Root Local imports select an exact physical owner, not a flat-name collision."""
    index, tmp_path = editor_index
    (tmp_path / 'local' / 'terrain' / 'simple.nf').write_text('def other() -> Float:\n    return 1.0\n')
    index = SymbolIndex(resolve_environment())
    assert [c.insert for c in help_at_caret('from local import sim|', index).candidates] == ['simple']
    assert [c.insert for c in help_at_caret('from local.simple import |', index).candidates] == ['radius']
    assert not help_at_caret('from local.missing import |', index).candidates


def test_local_module_path_and_definition_completion(editor_index):
    """Qualified paths, definitions and multiple imports use the right namespace."""
    index, _ = editor_index
    for source, expected in (
        ('from ex|', ['examples']),
        ('from local.|', ['simple', 'terrain']),
        ('from local.te|', ['terrain']),
        ('from local.terrain.|', ['move']),
        ('from local.simple import |', ['radius']),
        ('from local import simple, |', ['terrain']),
        ('from local.simple.|', []),
        ('from packages.|', []),
    ):
        assert [c.insert for c in help_at_caret(source, index).candidates] == expected


def test_examples_paths_and_direct_definition_imports(tmp_path):
    """Examples import assistance follows the compiler's directory and file rules."""
    from NodeForge.tests.unit.test_examples_directory_index import selected
    for name in ('airship', 'propeller'):
        (tmp_path / (name + '.nf')).write_text(
            f'def {name}(radius: Float = 1.0) -> Geometry:\n    return cube(radius)\n')
    (tmp_path / 'vehicles').mkdir()
    (tmp_path / 'vehicles' / 'frame.nf').write_text('def build(x: Float) -> Float:\n    return x\n')
    index = SymbolIndex(selected(tmp_path))
    for source, expected in (
        ('from examples.|', ['airship', 'propeller', 'vehicles']),
        ('from examples.ai|', ['airship']),
        ('from examples.vehicles.|', ['frame']),
        ('from examples.airship import |', ['airship']),
        ('from examples import airship, pr|', ['propeller']),
        ('from examples.vehicles.frame import |', ['build']),
        ('from examples.airship.|', []),
        ('from examples.unknown import |', []),
    ):
        assert [c.insert for c in help_at_caret(source, index).candidates] == expected
    for source, name in (
        ('from examples.airship import airship as ship\na = ship(|', 'ship'),
        ('from examples import airship as a\nx = a.airship(|', 'airship'),
        ('from examples.vehicles.frame import build\nx = build(|', 'build'),
    ):
        assert help_at_caret(source, index).signatures[0].name == name


def test_completion_replaces_right_suffix_and_existing_keyword_equals(editor_index):
    """Middle-of-token and partially written keyword completion never duplicates text."""
    index, _ = editor_index
    for source, expected, result in (
        ('x = cu|be(1)', 'cube', 'x = cube(1)'),
        ('x = cube(si|ze =1)', 'size=', 'x = cube(size=1)'),
        ('from local.si|mple import radius', 'simple', 'from local.simple import radius'),
    ):
        hint = help_at_caret(source, index)
        selected = next(c for c in hint.candidates if c.insert == expected)
        text = source.replace('|', '')
        assert text[:hint.replace_start] + selected.insert + text[hint.replace_end:] == result


def test_manual_completion_and_definition_context(editor_index):
    """Manual invocation can show names at an empty caret; declarations are not calls."""
    index, _ = editor_index
    assert not cursor_assistance('', 0, 0, index).candidates
    assert 'cube' in [c.insert for c in cursor_assistance('', 0, 0, index, manual=True).candidates]
    source = 'def build(x: Float, y: Float = 2.0):\n    return x'
    hint = cursor_assistance(source, 0, len('def build(x: Float, '), index)
    assert not hint.signatures


def test_typed_single_and_multiple_local_outputs(editor_index):
    """Use semantic output contracts for the selected call, including output order."""
    index, tmp_path = editor_index
    (tmp_path / 'local' / 'two_outputs.nf').write_text(
        'def both(geo: Geometry, weight: Float = 2.0):\n'
        '    return geo, weight\n', encoding='utf-8'
    )
    index = SymbolIndex(resolve_environment())
    hint = help_at_caret('from local.two_outputs import both\nx = both(|', index)
    assert [(item.name, item.typ) for item in hint.signatures[0].outputs] == [
        ('Geo', 'Geometry'), ('Weight', 'Float')
    ]
    # Cached snapshots key on the source path and selected definition.
    assert len(index._source_cache) == 1
    help_at_caret('from local.two_outputs import both\nx = both(ge|', index)
    assert len(index._source_cache) == 1


def test_source_fallback_keeps_named_outputs_if_analysis_fails(editor_index):
    """Broken source dependencies must not suppress the signature and output labels."""
    index, tmp_path = editor_index
    (tmp_path / 'local' / 'broken.nf').write_text(
        'def broken(x: Float):\n'
        '    return non_existing_function(x), x\n', encoding='utf-8'
    )
    index = SymbolIndex(resolve_environment())
    hint = help_at_caret('from local.broken import broken\nx = broken(|', index)
    assert [(item.name, item.typ) for item in hint.signatures[0].outputs] == [
        ('Value 1', '?'), ('X', 'Float')
    ]


@pytest.mark.parametrize('statement, expected', [
    ('dummy = (result := unrelated())', [('Value 1', '?'), ('Value 2', '?')]),
    ("dummy = {'socket': (result := unrelated())}", [('Value 1', '?'), ('Value 2', '?')]),
    ('(result := unrelated())', [('Value 1', '?'), ('Value 2', '?')]),
    ('dummy = (other := unrelated())', [('Mesh', 'Geometry'), ('Mesh 2', 'Geometry')]),
])
def test_return_projection_discards_only_rebound_named_expr_targets(statement, expected):
    """Unsupported walrus expressions cannot retain obsolete socket metadata."""
    from NodeForge.editor.intelligence import _def_signatures
    source = ("def sample():\n"
              "    result = node('X', outputs={'out': (ID('Mesh'), Geometry)})\n"
              f"    {statement}\n"
              "    return result.out, result.out\n")
    signature = _def_signatures(source)['sample'][0]
    assert [(out.name, out.typ) for out in signature.outputs] == expected


def test_return_projection_drops_rebound_name_within_return_tuple():
    """A walrus rebinding in return invalidates a later socket access."""
    from NodeForge.editor.intelligence import _def_signatures, _return_preview
    source = ("def sample():\n"
              "    result = node('X', outputs={'out': (ID('Mesh'), Geometry)})\n"
              "    return (result := unrelated()), result.out\n")
    signature = _def_signatures(source)['sample'][0]
    assert [(out.name, out.typ) for out in signature.outputs] == [
        ('Value 1', '?'), ('Value 2', '?')]
    assert _return_preview(signature) == ''


def test_later_known_assignment_recovers_socket_metadata_after_walrus():
    """A later explicit declaration can safely establish a new raw-node binding."""
    from NodeForge.editor.intelligence import _def_signatures
    source = ("def sample():\n"
              "    result = node('X', outputs={'out': (ID('Old'), Vector)})\n"
              "    dummy = (result := unrelated())\n"
              "    result = node('X', outputs={'out': (ID('Mesh'), Geometry)})\n"
              "    return result.out\n")
    signature = _def_signatures(source)['sample'][0]
    assert [(out.name, out.typ) for out in signature.outputs] == [('Mesh', 'Geometry')]


def test_tuple_extension_result_is_split_into_ordered_outputs():
    """Extension tuple results must show individual types, not one long type string."""
    from types import SimpleNamespace
    from NodeForge.editor.intelligence import _extension_signatures
    from NodeForge.core.extension_contracts import TypeSpec
    from NodeForge.core.nf_types import NFType

    result = TypeSpec('TUPLE_FIXED', items=(
        TypeSpec('NF_SET', nf_types={NFType.GEOMETRY}),
        TypeSpec('NF_SET', nf_types={NFType.FLOAT}),
    ))
    signatures = _extension_signatures('separate', [SimpleNamespace(parameters=(), result=result)])
    assert [(item.name, item.typ) for item in signatures[0].outputs] == [
        ('Value 1', 'Geometry'), ('Value 2', 'Float')
    ]


def test_selected_math_source_return_type(editor_index):
    """math.circle_points produces a real Geometry contract, not a label guess."""
    import os
    archive = os.environ.get('NODEFORGE_MATH_TEST_ZIP')
    if not archive:
        pytest.skip('math archive not supplied')
    index, _ = editor_index
    packages.install_package_zip(Path(archive))
    index = SymbolIndex(resolve_environment())
    hint = help_at_caret('from packages import math\nx = math.circle_points(|', index)
    assert [(item.name, item.typ) for item in hint.signatures[0].outputs] == [
        ('Geometry', 'Geometry')
    ]


def _install_nested_editor_package(tmp_path):
    """Publish an isolated frozen package with duplicate leaves and a shared prefix."""
    import json

    root = tmp_path / 'nested_editor_pkg'
    files = {
        'mesh/primitives.nf': (
            'def cube(size: Float, bevel: Float = 0.0) -> Float:\n'
            '    return size + bevel\n'
        ),
        'mesh/sockets.nf': (
            "def dual(geo: Geometry):\n"
            "    out = node('X', outputs={'mesh': (ID('Mesh'), Geometry), 'uv': (ID('UV Map'), Vector)})\n"
            "    return out.mesh, out.uv\n"
        ),
        'curve/primitives.nf': (
            'def cube(radius: Float = 1.0) -> Float:\n'
            '    return radius\n'
        ),
        'mesh/operations.nf': (
            'def smooth(geometry: Geometry, iterations: Int = 2) -> Geometry:\n'
            '    return geometry\n'
        ),
        'utilities.nf': (
            'def identity(value: Float) -> Float:\n'
            '    return value\n'
        ),
        'utilities/field.nf': (
            'def accumulate(value: Float, group_id: Int = 0) -> Float:\n'
            '    return value\n'
        ),
    }
    (root / 'examples').mkdir(parents=True, exist_ok=True)
    (root / 'examples' / 'preview.nf').write_text(
        "def example():\n"
        "    out = node('X', outputs={'mesh': (ID('Mesh'), Geometry), 'uv': (ID('UV Map'), Vector)})\n"
        "    return out.uv, out.mesh\n", encoding='utf-8')
    for relative, content in files.items():
        path = root / 'functions' / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
    (root / 'nodeforge_package.json').write_text(json.dumps({
        'schema_version': 1, 'id': 'vendor.editor', 'import_name': 'nodes',
        'name': 'Nested Editor', 'version': '1.0.0', 'author': 'Test',
        'description': 'Nested completion fixture',
        'nodeforge_min_version': '0.65.0',
        'contents': {'functions': 'functions', 'examples': 'examples'},
    }), encoding='utf-8')
    packages.install_package_directory(root)
    return root


def test_nested_package_completion_uses_canonical_owners_and_short_index(editor_index):
    """Every namespace segment completes; ambiguous leaves need exact paths."""
    _, tmp_path = editor_index
    _install_nested_editor_package(tmp_path)
    index = SymbolIndex(resolve_environment())
    prefix = 'from packages import nodes as n\nx = '
    symbols = index.symbols(prefix)
    assert {'mesh', 'curve', 'utilities', 'identity', 'smooth', 'accumulate'} <= set(symbols['n'])
    assert 'cube' not in symbols['n']
    assert {'primitives', 'operations'} <= set(symbols['n.mesh'])
    assert 'cube' in symbols['n.mesh.primitives']
    assert 'cube' in symbols['n.curve.primitives']
    assert 'field' in symbols['n.utilities']
    assert 'accumulate' in symbols['n.utilities.field']
    assert [candidate.label for candidate in help_at_caret(prefix + 'n.me|', index).candidates] == ['mesh']
    assert [candidate.label for candidate in help_at_caret(prefix + 'n.mesh.pr|', index).candidates] == ['primitives']
    assert [candidate.label for candidate in help_at_caret(prefix + 'n.mesh.primitives.cu|', index).candidates] == ['cube']
    assert 'cube' not in [item.label for item in help_at_caret(prefix + 'n.cu|', index).candidates]
    assert [item.label for item in help_at_caret(prefix + 'n.utilities.fi|', index).candidates] == ['field']


def test_nested_package_signatures_are_owner_exact_and_frozen(editor_index):
    """Qualified overloads and unique shortcuts use their distinct saved source."""
    _, tmp_path = editor_index
    root = _install_nested_editor_package(tmp_path)
    index = SymbolIndex(resolve_environment())
    prefix = 'from packages import nodes as n\nx = '
    mesh = help_at_caret(prefix + 'n.mesh.primitives.cube(be|', index)
    assert [p.name for p in mesh.signatures[0].parameters] == ['size', 'bevel']
    assert 'bevel=' in [item.insert for item in mesh.candidates]
    curve = help_at_caret(prefix + 'n.curve.primitives.cube(ra|', index)
    assert [p.name for p in curve.signatures[0].parameters] == ['radius']
    assert 'radius=' in [item.insert for item in curve.candidates]
    shortcut = help_at_caret(prefix + 'n.smooth(it|', index)
    qualified = help_at_caret(prefix + 'n.mesh.operations.smooth(it|', index)
    assert shortcut.signatures == qualified.signatures
    assert [p.keyword for p in qualified.signatures[0].parameters] == ['geometry', 'iterations']
    assert help_at_caret(prefix + 'n.cube(|', index).signatures == ()
    # Environment source was frozen on selection: disk edits cannot change hints.
    (root / 'functions/mesh/primitives.nf').write_text('def cube(changed: Float):\n    return changed\n')
    again = help_at_caret(prefix + 'n.mesh.primitives.cube(be|', index)
    assert [p.name for p in again.signatures[0].parameters] == ['size', 'bevel']
    assert 'bevel=' in [item.insert for item in again.candidates]


@pytest.mark.parametrize('source, expected', [
    ("""def dual():
    result = node('GeometryNodeMeshCube', outputs={'r1': (ID('UV Map'), Vector), 'r0': (ID('Mesh'), Geometry)})
    return (result.r0, result.r1)
""", [('Mesh', 'Geometry'), ('UV Map', 'Vector')]),
    ("""def dual():
    result = node('GeometryNodeMeshCube', outputs={'r1': (ID('UV Map'), Vector), 'r0': (ID('Mesh'), Geometry)})
    return result.r0, result.r1
""", [('Mesh', 'Geometry'), ('UV Map', 'Vector')]),
    ("""def dual():
    result = node('X', outputs={'mesh': Geometry, 'uv_map': (3, Vector), 'direct': ('Normal', Vector)})
    return result.uv_map, result.mesh, result.direct
""", [('Uv Map', 'Vector'), ('Mesh', 'Geometry'), ('Normal', 'Vector')]),
    ("""def dual():
    output = node('X', outputs={'mesh': (ID('Mesh'), Geometry), 'bad': (ID(variable), Float)})
    return output.mesh, output.bad
""", [('Mesh', 'Geometry'), ('Value 2', '?')]),
    ("""def dual():
    data = node('X', outputs={'a': (ID('Mesh'), Geometry), 'b': (ID('Mesh'), Geometry)})
    return data.a, data.b
""", [('Mesh', 'Geometry'), ('Mesh 2', 'Geometry')]),
    ("""def dual(geo: Geometry, weight: Float):
    alias = geo
    return alias, weight
""", [('Alias', 'Geometry'), ('Weight', 'Float')]),
    ("""def dual():
    original = node('X', outputs={'mesh': (ID('Mesh'), Geometry)})
    alias = original
    copy = alias.mesh
    return copy, alias.mesh
""", [('Mesh', 'Geometry'), ('Mesh 2', 'Geometry')]),
    ("""def dual(geo: Geometry):
    return unknown(geo), geo
""", [('Value 1', '?'), ('Geo', 'Geometry')]),
    ("""def dual():
    result = node('X', outputs={'mesh': (ID('Mesh'), Geometry)})
    result = unknown()
    return result.mesh, result.missing
""", [('Value 1', '?'), ('Value 2', '?')]),
    ("""def dual():
    result = node('X', outputs={'mesh': (ID('Mesh'), Geometry)})
    if flag:
        result = unknown()
    return result.mesh, result.mesh
""", [('Value 1', '?'), ('Value 2', '?')]),
    ("""def dual(geo: Geometry):
    geo = random()
    return geo, geo
""", [('Geo', '?'), ('Geo 2', '?')]),
])
def test_source_return_projection_and_conservative_fallback(source, expected):
    """Literal raw selectors and simple assignments preserve only defensible metadata."""
    from NodeForge.editor.intelligence import _def_signatures
    signature = _def_signatures(source)['dual'][0]
    assert [(o.name, o.typ) for o in signature.outputs] == expected


def test_direct_single_source_output_and_annotation_labels():
    """Direct raw-node sockets use their declared name; explicit Type labels win."""
    from NodeForge.editor.intelligence import _def_signatures, _return_preview
    source = """def circle() -> Geometry:
    return node('GeometryNodeMeshCircle', output=ID('Mesh'), typ=Geometry)
def labeled() -> Geometry['Result']:
    return node('GeometryNodeMeshCircle', output=ID('Mesh'), typ=Geometry)
def unnamed(geo: Geometry) -> Geometry:
    return transform(geo)
def unknown():
    return other_function()
"""
    signatures = _def_signatures(source)
    assert [(o.name, o.typ) for o in signatures['circle'][0].outputs] == [('Mesh', 'Geometry')]
    assert [(o.name, o.typ) for o in signatures['labeled'][0].outputs] == [('Result', 'Geometry')]
    assert [(o.name, o.typ) for o in signatures['unnamed'][0].outputs] == [('Value', 'Geometry')]
    assert signatures['unknown'][0].outputs[0].typ == '?'
    assert _return_preview(signatures['circle'][0]) == '→ Geometry'
    assert _return_preview(signatures['unknown'][0]) == ''


def test_unsaved_function_source_survives_incomplete_call(editor_index):
    """An unfinished expression below a full declaration retains its output metadata."""
    index, _ = editor_index
    source = """def local_mesh():
    value = node('X', outputs={'mesh': (ID('Mesh'), Geometry), 'uv': (ID('UV Map'), Vector)})
    return value.mesh, value.uv
x = local_mesh(|"""
    hint = help_at_caret(source, index)
    assert [(o.name, o.typ) for o in hint.signatures[0].outputs] == [
        ('Mesh', 'Geometry'), ('UV Map', 'Vector')
    ]


def test_real_nodes_package_outputs(editor_index):
    """The supplied nodeforge.nodes package exposes actual raw-node selector labels."""
    import os
    from NodeForge.editor.intelligence import _return_preview
    source_root = os.environ.get('NODEFORGE_NODES_TEST_DIR')
    if source_root is None:
        pytest.skip('nodeforge.nodes fixture directory not supplied')
    index, _ = editor_index
    packages.install_package_directory(Path(source_root))
    index = SymbolIndex(resolve_environment())
    prefix = 'from packages import nodes as n\nx = n.mesh.primitives.'
    expected = {
        'mesh_cube': [('Mesh', 'Geometry'), ('UV Map', 'Vector')],
        'mesh_cone': [('Mesh', 'Geometry'), ('Top', 'Bool'), ('Bottom', 'Bool'),
                      ('Side', 'Bool'), ('UV Map', 'Vector')],
        'mesh_circle': [('Mesh', 'Geometry')],
    }
    for function, outputs in expected.items():
        hint = help_at_caret(prefix + function + '(|', index)
        assert [(o.name, o.typ) for o in hint.signatures[0].outputs] == outputs
    members = help_at_caret(prefix + 'mesh_cu|', index)
    assert [(s.label, s.detail) for s in members.candidates if s.label == 'mesh_cube'] == [
        ('mesh_cube', '→ (Geometry, Vector)')]



def test_package_source_output_metadata_is_frozen_and_example_visible(editor_index):
    """Package, aliases, and Examples show the same source-backed types and order."""
    _, tmp_path = editor_index
    root = _install_nested_editor_package(tmp_path)
    index = SymbolIndex(resolve_environment())
    qualified = help_at_caret('from packages import nodes as n\nx = n.mesh.sockets.dual(|', index)
    assert [(o.name, o.typ) for o in qualified.signatures[0].outputs] == [
        ('Mesh', 'Geometry'), ('UV Map', 'Vector')]
    short = help_at_caret('from packages import nodes as n\nx = n.dual(|', index)
    assert short.signatures[0].outputs == qualified.signatures[0].outputs
    example = help_at_caret('from examples import preview as ex\nx = ex.example(|', index)
    assert [(o.name, o.typ) for o in example.signatures[0].outputs] == [
        ('UV Map', 'Vector'), ('Mesh', 'Geometry')]
    (root / 'functions/mesh/sockets.nf').write_text('def dual(changed: Float):\n    return changed\n')
    frozen = help_at_caret('from packages import nodes as n\nx = n.mesh.sockets.dual(|', index)
    assert frozen.signatures[0].outputs == qualified.signatures[0].outputs


def test_plain_expr_and_docstring_do_not_erase_known_parameter_types():
    """Non-binding expressions preserve types, while assignment expressions do not."""
    from NodeForge.editor.intelligence import _def_signatures
    source = """def stable(geo: Geometry, weight: Float):
    '''A source-docstring does not rebind parameters.'''
    inspect(geo)
    return geo, weight

def mutated(geo: Geometry):
    inspect((geo := other()))
    return geo, geo
"""
    signatures = _def_signatures(source)
    assert [(o.name, o.typ) for o in signatures['stable'][0].outputs] == [
        ('Geo', 'Geometry'), ('Weight', 'Float')]
    assert [(o.name, o.typ) for o in signatures['mutated'][0].outputs] == [
        ('Geo', '?'), ('Geo 2', '?')]


def test_named_source_signature_and_receiver_completion(editor_index):
    """Preserve exact keys and expose only Python-spelling-safe fields."""
    index, _ = editor_index
    prefix = ('def measure(value: Float):\n'
              '    return {"value": value, "class": value, "two words": value, '
              '"K": value, "K": value, "unknown": value * 2}\n')
    signature = help_at_caret(prefix + 'x = measure(|', index).signatures[0]
    assert signature.result_kind == 'named'
    assert [o.key for o in signature.outputs] == ['value', 'class', 'two words', 'K', 'K', 'unknown']
    assert signature.outputs[0].typ == 'Float'
    for tail in ('x = measure(1.0).|', 'r = measure(1.0)\nx = r.|',
                 'r = measure(1.0)\na = r\nx = a.|'):
        assert {c.insert for c in help_at_caret(prefix + tail, index).candidates} == {'value', 'K', 'unknown'}
    assert not help_at_caret(prefix + 'r = measure(1.0)\nr = 3\nx = r.|', index).candidates
    assert not help_at_caret(prefix + 'r = measure(1.0)\nif True:\n    r = 3\nx = r.|', index).candidates
    singleton = help_at_caret('def f(x: Float):\n    return {"value": x}\nx = f(|', index).signatures[0]
    assert singleton.result_kind == 'named' and singleton.outputs[0].key == 'value'


def test_bundled_named_extension_receiver_completion(editor_index):
    """Use declared schemas and the compiler's dynamic result resolver, without bpy."""
    packages.install_package_directory(Path(__file__).resolve().parents[2] / 'packages/nodes')
    index = SymbolIndex(resolve_environment())
    prefix = 'from packages import nodes as n\n'
    assert {c.insert for c in help_at_caret(prefix + 'x = n.cylinder().|', index).candidates} == {'mesh', 'top', 'side', 'bottom', 'uv_map'}
    signature = help_at_caret(prefix + 'x = n.face_group_boundaries(|', index).signatures[0]
    assert signature.result_kind == 'positional' and signature.outputs[0].typ == 'Bool' and signature.outputs[0].key is None
    assert help_at_caret(prefix + 'x = n.domain_size(|', index).signatures[0].result_kind == 'dynamic'
    assert not help_at_caret(prefix + 'x = n.domain_size(component="POINTCLOUD").|', index).candidates
    assert not help_at_caret(prefix + 'r = n.domain_size(component="INSTANCES")\nx = r.|', index).candidates
    assert not help_at_caret(prefix + 'def f(g: Geometry):\n    r = n.domain_size(geometry=g, component="POINTCLOUD")\n    x = r.|', index).candidates
    assert not help_at_caret(prefix + 'x = n.domain_size(component=unknown).|', index).candidates


@pytest.mark.parametrize('tail', ['    y = f(x).|', '    y = f(x).|value\n    return y'])
def test_named_receiver_in_first_incomplete_function_statement(editor_index, tail):
    """A trailing incomplete def header cannot erase preceding complete declarations."""
    index, _ = editor_index
    prefix = 'def f(x: Float):\n    return {"value": x}\n\ndef g(x: Float):\n'
    assert [c.insert for c in help_at_caret(prefix + tail, index).candidates] == ['value']
    hint = help_at_caret(prefix + '    y = f(|', index)
    assert hint.signatures[0].result_kind == 'named'
    assert hint.signatures[0].outputs[0].key == 'value'


def test_unqualified_named_package_receiver_completion(editor_index):
    """Bare package calls use the same names, precedence and ambiguity as compilation."""
    import json
    _, tmp_path = editor_index
    packages.install_package_directory(Path(__file__).resolve().parents[2] / 'packages/nodes')
    index = SymbolIndex(resolve_environment())
    prefix = 'from packages import nodes\n'
    mesh_fields = {'mesh', 'top', 'side', 'bottom', 'uv_map'}
    hint = help_at_caret(prefix + 'x = cylinder(|', index)
    assert hint.signatures[0].result_kind == 'named'
    assert {o.key for o in hint.signatures[0].outputs} == mesh_fields
    assert help_at_caret(prefix + 'x = domain_size(|', index).signatures[0].result_kind == 'dynamic'
    for tail in ('x = cylinder().|', 'r = cylinder()\nx = r.|',
                 'def f():\n    x = cylinder().|', 'def f():\n    r = cylinder()\n    x = r.|'):
        assert {c.insert for c in help_at_caret(prefix + tail, index).candidates} == mesh_fields
    for tail in ('x = domain_size(component="INSTANCES").|',
                 'r = domain_size(component="INSTANCES")\nx = r.|',
                 'def f(g: Geometry):\n    x = domain_size(geometry=g, component="INSTANCES").|',
                 'def f(g: Geometry):\n    r = domain_size(geometry=g, component="INSTANCES")\n    x = r.|'):
        hint = help_at_caret(prefix + tail, index)
        assert not hint.candidates and hint.signatures[0].outputs[0].typ == 'Int'
    unresolved = help_at_caret(prefix + 'x = domain_size(component=unknown).|', index)
    assert not unresolved.candidates and unresolved.signatures[0].result_kind == 'dynamic'
    for tail in ('cylinder = 1\nx = cylinder().|',
                 'def f(cylinder: Float):\n    x = cylinder().|',
                 'def f():\n    cylinder = cylinder().|',
                 'from local.simple import radius as cylinder\nx = cylinder().|',
                 'from local import terrain as cylinder\nx = cylinder().|',
                 'x = cylinder().|mesh\ndef cylinder():\n    return {"local": 1}',
                 'def cylinder():\n    return {"local": 1}\nx = cylinder().|',
                 'x = cube().|'):
        assert not help_at_caret(prefix + tail, index).candidates
    assert not help_at_caret('from packages import nodes as cylinder\nx = cylinder().|', index).candidates
    # A second imported package may introduce ambiguity, even if its result
    # fields happen to be identical. Explicit qualification stays available.
    root = tmp_path / 'other_package'
    (root / 'functions').mkdir(parents=True)
    (root / 'functions' / 'geometry.nf').write_text(
        'def cylinder():\n    return {"other": 1}\n'
        'def domain_size():\n    return {"other": 1}\n', encoding='utf-8')
    (root / 'nodeforge_package.json').write_text(json.dumps({
        'schema_version': 1, 'id': 'vendor.other', 'import_name': 'other',
        'name': 'Other', 'version': '1.0.0', 'author': 'Test',
        'description': 'Ambiguous named exports', 'nodeforge_min_version': '0.101.0',
        'contents': {'functions': 'functions'},
    }), encoding='utf-8')
    packages.install_package_directory(root)
    index = SymbolIndex(resolve_environment())
    assert [c.insert for c in help_at_caret('from packages import other\nx = cylinder().|', index).candidates] == ['other']
    prefix += 'from packages import other\n'
    for tail in ('x = cylinder().|', 'r = cylinder()\nx = r.|', 'x = domain_size().|'):
        hint = help_at_caret(prefix + tail, index)
        assert not hint.candidates and not hint.signatures
    assert {c.insert for c in help_at_caret(prefix + 'x = nodes.cylinder().|', index).candidates} == mesh_fields


def test_dynamic_direct_editor_preview_and_named_singleton(editor_index):
    """A known direct result has a type preview, not a fabricated named field."""
    import json
    _, root = editor_index
    pkg = root / 'shape_package'
    owner = pkg / 'systems' / 'shapes'
    owner.mkdir(parents=True)
    (pkg / 'nodeforge_package.json').write_text(json.dumps({
        'schema_version': 1, 'id': 'vendor.shapes', 'name': 'Shapes', 'version': '1.0.0',
        'author': 'Tests', 'description': 'Explicit dynamic shapes', 'nodeforge_min_version': '0.102.0',
        'nodeforge_max_version': None, 'contents': {'systems': 'systems'}, 'permissions': {'python': True},
    }))
    (owner / 'interface.py').write_text('''from typing import Annotated
from NodeForge import Float, Bool, DynamicResults, EvaluationMode
EXTENSION_API = 2
EXTENSIONS = {'choose': '.backend:choose'}
def choose(value: Annotated[Float, EvaluationMode.RUNTIME_ONLY], named: Annotated[Bool, EvaluationMode.COMPILE_TIME_ONLY] = False) -> DynamicResults: ...
''')
    (owner / 'semantic.py').write_text('''from NodeForge.nf_types import NFType
def _result_types_choose(args):
    return {'value': NFType.FLOAT} if args['named'].value else NFType.FLOAT
''')
    (owner / 'backend.py').write_text('raise AssertionError("editor must not load backend")\ndef choose(*args): pass\n')
    packages.install_package_directory(pkg)
    index = SymbolIndex(resolve_environment())
    for tail in ('x = shapes.choose(1.0).|', 'r = choose(1.0)\na = r\nx = a.|',
                 'def f(x: Float):\n    y = choose(x).|'):
        hint = help_at_caret('from packages import shapes\n' + tail, index)
        assert not hint.candidates
        assert hint.signatures[0].result_kind == 'positional'
        assert [o.typ for o in hint.signatures[0].outputs] == ['Float']
    hint = help_at_caret('from packages import shapes\nx = choose(1.0, named=True).|', index)
    assert [c.insert for c in hint.candidates] == ['value']
    assert hint.signatures[0].result_kind == 'named'
    hint = help_at_caret('from packages import shapes\nx = choose(1.0, named=unknown).|', index)
    assert not hint.candidates and hint.signatures[0].result_kind == 'dynamic'


def test_structured_nodes_signature_and_compiler_resolved_completion(editor_index):
    """Present actual containers and resolve exact result fields through semantic analysis."""
    packages.install_package_directory(Path(__file__).resolve().parents[2] / 'packages/nodes')
    index = SymbolIndex(resolve_environment())
    prefix = 'from packages import nodes as n\n'
    capture = help_at_caret(prefix + 'x = n.capture_attribute(|', index).signatures[0]
    elements = next(p for p in capture.parameters if p.name == 'elements')
    assert elements.typ == 'dict[str, Bool | Color | Float | Int | Rotation | Vector]'
    assert elements.default == '{}'
    menu = help_at_caret(prefix + 'x = n.menu_switch(|', index).signatures[0]
    elements = next(p for p in menu.parameters if p.name == 'elements')
    assert elements.typ == 'list[String]' and elements.default == "['A', 'B']"
    for source in (
        'x = n.capture_attribute(elements={"rest":position(), "a,b":index(), "weight":0.75}).|',
        'r = n.capture_attribute(elements={"rest":position(), "a,b":index(), "weight":0.75})\nx = r.|',
        'def f(a: Vector):\n    r = n.capture_attribute(elements={"rest":a, "a,b":index(), "weight":0.75})\n    x = r.|',
    ):
        hint = help_at_caret(prefix + source, index)
        assert {c.insert for c in hint.candidates} == {'geometry','selection','rest','weight'}
        assert {o.key:o.typ for o in hint.signatures[0].outputs} == {'geometry':'Geometry','selection':'Bool','rest':'Vector','a,b':'Int','weight':'Float'}
    for source in (
        'x = n.capture_attribute(elements={"bad":missing}).|',
        'x = n.capture_attribute(elements={"bad":1.0,"bad":2.0}).|',
    ):
        hint = help_at_caret(prefix + source, index)
        assert not hint.candidates and hint.signatures[0].result_kind == 'dynamic'
    hint = help_at_caret(prefix + 'labels = ["Low", "High, x"]\nx = n.menu_switch(elements=labels, menu="Low").|', index)
    assert {c.insert for c in hint.candidates} == {'output','Low'}
    assert {o.key for o in hint.signatures[0].outputs} == {'output','Low','High, x'}
    hint = help_at_caret(prefix + 'x = n.capture_attribute(elements={"x":vector(1,2,3), "y":|', index)
    assert hint.signatures[0].parameters[hint.active_parameter].name == 'elements'
    hint = help_at_caret(prefix + 'x = n.menu_switch(elements=["A",|', index)
    assert hint.signatures[0].parameters[hint.active_parameter].name == 'elements'
    hint = help_at_caret(prefix + 'x = n.capture_attribute(elements={"x":1.0, "y":2.0}, dom|', index)
    assert [c.insert for c in hint.candidates] == ['domain=']
    assert not help_at_caret(prefix + 'n = 2\nx = n.capture_attribute(elements={"x":1.0}).|', index).candidates


def test_root_output_completion_and_signatures(editor_index):
    """The root directive is suggested only as a top-level statement."""
    from NodeForge.semantic.builtin_registry import BUILTIN_NAMES

    index, _ = editor_index
    assert "output" not in BUILTIN_NAMES
    assert "output" not in index.symbols("")[""]
    hint = help_at_caret("out|", index)
    assert "output" in [candidate.insert for candidate in hint.candidates]
    hint = help_at_caret("output(|", index)
    assert len(hint.signatures) == 3 and not hint.candidates
    assert all(not signature.outputs and signature.result_kind == "root_output"
               for signature in hint.signatures)
    assert all(parameter.keyword is None for signature in hint.signatures
               for parameter in signature.parameters)
    for source in ("def f():\n    out|", "x = out|", "cube(out|",
                   "def f():\n    output(|", "x = output(|", "cube(output(|"):
        hint = help_at_caret(source, index)
        assert "output" not in [candidate.insert for candidate in hint.candidates]
        assert all(signature.name != "output" for signature in hint.signatures)


def test_optional_none_signature(editor_index):
    """Editor distinguishes a literal None default from a required parameter."""
    index, _ = editor_index
    signature = help_at_caret('def f(x: Geometry, y: Object=None):\n    return x\na=f(|', index).signatures[0]
    assert [parameter.default for parameter in signature.parameters] == [None, 'None']


def test_removed_bundle_builtins_are_not_suggested(editor_index):
    """Removed names produce no builtin completions or signature hints."""
    index, _ = editor_index
    for prefix in ("bundle", "bundle_g", "bundle_s", "input_bundle"):
        hint = help_at_caret(f"x = {prefix}|", index)
        assert not {"bundle", "bundle_get", "bundle_set", "input_bundle"} & {c.label for c in hint.candidates}
    for name in ("bundle", "bundle_get", "bundle_set", "input_bundle"):
        assert not help_at_caret(f"x = {name}(|", index).signatures
        hint = help_at_caret(f"def {name}(v: Float) -> Float:\n    return v\nx = {name}(|", index)
        assert hint.signatures[0].name == name


_CLASS_EDITOR_SOURCE = """class Dimensions:
    width: Float
    height: Float = 2.0
    def resized(self, factor: Float = 1.0) -> Dimensions:
        return Dimensions(self.width * factor, self.height * factor)
    def size(self) -> Vector:
        return vector(self.width, self.height, 0)
class Leaf:
    shape: Dimensions
    def changed(self, other: Dimensions) -> Leaf:
        return Leaf(other)
"""


def test_class_constructor_signature_and_incomplete_member_chain(editor_index):
    """Class constructors, nested fields and fluent methods retain their source types."""
    index, _ = editor_index
    source = _CLASS_EDITOR_SOURCE
    hint = help_at_caret(source + "shape = Dim|", index)
    assert "Dimensions" in {candidate.label for candidate in hint.candidates}
    hint = help_at_caret(source + "shape = Dimensions(|", index)
    assert [parameter.label() for parameter in hint.signatures[0].parameters] == ["width: Float", "height: Float = 2.0"]
    assert hint.signatures[0].outputs[0].typ == "Dimensions"
    hint = help_at_caret(source + "leaf = Leaf(Dimensions(1.0))\nalias = leaf\nx = alias.shape.|", index)
    assert {item.label: item.kind for item in hint.candidates} == {
        "width": "field", "height": "field", "resized": "function", "size": "function",
    }
    hint = help_at_caret(source + "x = Dimensions(1.0).resized(|", index)
    assert hint.signatures[0].name == "resized"
    assert [parameter.label() for parameter in hint.signatures[0].parameters] == ["factor: Float = 1.0"]
    assert hint.signatures[0].outputs[0].typ == "Dimensions"
    hint = help_at_caret(source + "x = Leaf(Dimensions(1.0)).changed(Dimensions(4.0)).shape.resized(2.0).wi|", index)
    assert [candidate.label for candidate in hint.candidates] == ["width"]


def test_class_member_completion_inside_typed_functions_and_methods(editor_index):
    """Class annotations and implicit self use compiler nominal type resolution."""
    index, _ = editor_index
    hint = help_at_caret(_CLASS_EDITOR_SOURCE + "def measure(leaf: Leaf) -> Float:\n    return leaf.shape.|", index)
    assert {"width", "height", "resized", "size"} == {candidate.label for candidate in hint.candidates}
    hint = help_at_caret("""class Box:
    width: Float
    def scaled(self, factor: Float) -> Box:
        return Box(self.width*factor)
    def value(self) -> Float:
        return self.scaled(2.0).wi|""", index)
    assert [candidate.label for candidate in hint.candidates] == ["width"]
    hint = help_at_caret("""class Box:
    width: Float
    def scaled(self, factor: Float) -> Box:
        return Box(self.width*factor)
    def value(self) -> Float:
        return self.scaled(|""", index)
    assert [parameter.name for parameter in hint.signatures[0].parameters] == ["factor"]


def test_class_import_aliases_and_class_only_module_completion(editor_index):
    """Use selected module identity, not coincidentally equal class spellings."""
    _, tmp_path = editor_index
    local = tmp_path / "local"
    (local / "a.nf").write_text("class Shape:\n    width: Float\n    def change(self, width: Float) -> Shape:\n        return Shape(width)\n")
    (local / "b.nf").write_text("class Shape:\n    height: Float\n")
    index = SymbolIndex(resolve_environment())
    hint = help_at_caret("from local.a import Sh|", index)
    assert [candidate.label for candidate in hint.candidates] == ["Shape"]
    hint = help_at_caret("from local import a\nx = a.Sh|", index)
    assert [candidate.label for candidate in hint.candidates] == ["Shape"]
    hint = help_at_caret("from local.a import Shape as A\nfrom local.b import Shape as B\nx=A(|", index)
    assert [parameter.name for parameter in hint.signatures[0].parameters] == ["width"]
    hint = help_at_caret("from local.a import Shape as A\nfrom local.b import Shape as B\nx=A(1.0).change(2.0).|", index)
    assert {candidate.label for candidate in hint.candidates} == {"width", "change"}
    hint = help_at_caret("from local.a import Shape as A\nfrom local.b import Shape as B\nx=B(1.0).|", index)
    assert [candidate.label for candidate in hint.candidates] == ["height"]


def test_class_only_package_namespaces_and_examples(editor_index):
    """Class-only package owners remain navigable without exposing methods as functions."""
    import json
    _, tmp_path = editor_index
    package = tmp_path / "flora"
    functions = package / "functions"
    functions.mkdir(parents=True)
    (functions / "leaf.nf").write_text("class Shape:\n    width: Float\n    def resized(self, factor: Float) -> Shape:\n        return Shape(self.width*factor)\n")
    (functions / "other.nf").write_text("class Shape:\n    height: Float\n")
    (package / "nodeforge_package.json").write_text(json.dumps({
        "schema_version": 1, "id": "test.flora", "import_name": "flora", "name": "Flora",
        "version": "1.0.0", "author": "Test", "description": "Editor fixtures",
        "contents": {"functions": "functions"}, "nodeforge_min_version": "0.65.0",
    }))
    packages.install_package_directory(package)
    index = SymbolIndex(resolve_environment())
    hint = help_at_caret("from packages import flora as f\nx = f.|", index)
    assert {candidate.label for candidate in hint.candidates} == {"leaf", "other"}
    hint = help_at_caret("from packages import flora as f\nx = f.leaf.Sh|", index)
    assert [candidate.label for candidate in hint.candidates] == ["Shape"]
    hint = help_at_caret("from packages import flora as f\nx = f.leaf.Shape(|", index)
    assert [parameter.name for parameter in hint.signatures[0].parameters] == ["width"]
    hint = help_at_caret("from packages import flora as f\nx = f.leaf.Shape(1.0).resized(2.0).|", index)
    assert {candidate.label for candidate in hint.candidates} == {"width", "resized"}
    hint = help_at_caret("from packages import flora as f\nx = f.Shape(|", index)
    assert not hint.signatures

    from NodeForge.tests.unit.test_examples_directory_index import selected
    examples = tmp_path / "examples"
    examples.mkdir()
    (examples / "shapes.nf").write_text("class Size:\n    height: Float\n")
    index = SymbolIndex(selected(examples))
    assert [c.label for c in help_at_caret("from examples.shapes import Si|", index).candidates] == ["Size"]
    hint = help_at_caret("from examples.shapes import Size as S\nx = S(1.0).|", index)
    assert [c.label for c in hint.candidates] == ["height"]


def test_class_inferred_return_and_new_field_value_completion(editor_index):
    """The same semantic probe follows inferred method returns and functional field updates."""
    index, _ = editor_index
    source = """class Part:
    width: Float
    def rescale(self, factor: Float):
        return Part(self.width * factor)
def make(x: Float):
    return Part(x)
part = make(1.0)
part.width = 2.0
x = part.rescale(3.0).wi|"""
    hint = help_at_caret(source, index)
    assert [candidate.label for candidate in hint.candidates] == ["width"]
    hint = help_at_caret(_CLASS_EDITOR_SOURCE + "x = Leaf(Dimensions(1.0)).changed(ot|", index)
    assert [candidate.insert for candidate in hint.candidates] == ["other="]
    assert hint.signatures[0].parameters[0].typ == "Dimensions"
    hint = help_at_caret(_CLASS_EDITOR_SOURCE + "leaf=Leaf(Dimensions(1.0))\nleaf=2.0\nx=leaf.|", index)
    assert not hint.candidates


def test_class_preview_keeps_complete_methods_after_caret(editor_index):
    """A complete declaration below the caret is visible without executing later statements."""
    index, _ = editor_index
    hint = help_at_caret("""class Shape:
    width: Float
    def value(self) -> Float:
        return self.resi|zed(2.0).width
    def resized(self, factor: Float) -> Shape:
        return Shape(self.width*factor)
""", index)
    assert [candidate.label for candidate in hint.candidates] == ["resized"]
    assert hint.replace_end - hint.replace_start == len("resized")
    hint = help_at_caret("""shape = Shape(1.0)
value = shape.wi|
class Shape:
    width: Float
""", index)
    assert [candidate.label for candidate in hint.candidates] == ["width"]


def test_instance_signature_uses_class_annotations_and_never_bare_fallback(editor_index):
    """Source display labels survive class method signature projection."""
    index, _ = editor_index
    source = """class Shape:
    width: Float
    def blend(self, other: Shape["Other Shape"]) -> Shape["Blended"]:
        return other
def blend(value: Float) -> Float:
    return value
"""
    hint = help_at_caret(source + "x = Shape(1.0).blend(|", index)
    parameter = hint.signatures[0].parameters[0]
    assert parameter.name == "other" and parameter.typ == "Shape" and parameter.display_label == "Other Shape"
    assert hint.signatures[0].outputs[0].name == "Blended"
    assert hint.signatures[0].outputs[0].typ == "Shape"
    hint = help_at_caret(source + "x = cube().blend(|", index)
    assert not hint.signatures


def test_package_class_alias_completion_matches_frozen_selection(editor_index):
    """Show selected class/function aliases and every canonical constructor path."""
    from NodeForge.tests.unit.test_nested_package_functions import _install_class_alias_package
    _, tmp_path = editor_index
    _install_class_alias_package(tmp_path)
    index = SymbolIndex(resolve_environment())
    prefix = "from packages import nested as n\nx = "
    root = help_at_caret(prefix + "n.|", index)
    labels = {candidate.label for candidate in root.candidates}
    assert {"Direct", "Root", "Only", "root", "inner", "other"} <= labels
    assert not {"Tie", "Nested", "Call"} & labels
    for spelling, parameter in (
        ("Direct", "value"), ("root.Direct", "width"),
        ("Root", "width"), ("root.Root", "width"), ("inner.a.Root", "height"),
        ("Only", "depth"), ("inner.a.Only", "depth"),
        ("root.Tie", "width"), ("other.Tie", "value"),
        ("inner.a.Nested", "width"), ("inner.b.Nested", "height"),
        ("inner.a.Call", "value"),
    ):
        signature = help_at_caret(prefix + f"n.{spelling}(|", index).signatures
        assert len(signature) == 1
        assert [p.name for p in signature[0].parameters] == [parameter]
    for name in ("Tie", "Nested", "Call"):
        assert not help_at_caret(prefix + f"n.{name}(|", index).signatures



@pytest.mark.parametrize(
    ("source", "keywords", "active", "start", "end"),
    [
        ('x = vector(1, vector(2,3,4), z|=1)', ('z',), 2, 29, 31),
        ('x = vector(x=1, x=2, |)', ('y', 'z'), 2, 21, 21),
        ('x = vector(x="a,b", y=[1,2], |)', ('z',), 2, 29, 29),
        ('x = vector(x=1, y={"a": (2,3)}, |)', ('z',), 2, 32, 32),
        ('x = vector([1, 2}, |)', ('x', 'y', 'z'), 1, 19, 19),
    ],
)
def test_incomplete_call_preserves_exact_assistance_payload(editor_index, source, keywords, active, start, end):
    """Nested punctuation and duplicate keywords retain candidate order and exact replacement spans."""
    index, _ = editor_index
    signature = Signature('vector', tuple(Parameter(key, 'Float', keyword=key) for key in ('x', 'y', 'z')),
                          (Output('Value', 'Vector'),))
    candidates = tuple(Suggestion(key + '=', key + '=', 'parameter', key + ': Float') for key in keywords)
    assert help_at_caret(source, index) == Assistance(candidates, (signature,), active, start, end, 0)


@pytest.mark.parametrize(
    ("source", "line", "column", "result_line"),
    [
        ('', -1, 0, 0),
        ('cube(', 1, 5, 0),
        ('pass\n# cube(', 1, 99, 1),
        ('pass\nx = vector("unfinished', 1, 99, 1),
    ],
)
def test_lexical_rejection_precedes_symbol_and_import_queries(editor_index, monkeypatch, source, line, column, result_line):
    """Invalid caret lines, comments and unfinished strings return before index access."""
    index, _ = editor_index

    def unexpected(*args, **kwargs):
        """Fail if an early lexical exit consults any symbol or import table."""
        raise AssertionError('lexically blocked query consulted the symbol index')

    for name in ('symbols', 'import_names', 'import_paths'):
        monkeypatch.setattr(index, name, unexpected)
    assert cursor_assistance(source, line, column, index) == Assistance(line=result_line)


def test_query_reuses_one_signature_lookup_without_refreshing_catalogs(editor_index, monkeypatch):
    """Each query borrows its index and lazily builds one lookup shared by call and receiver help."""
    from NodeForge.editor import intelligence
    from NodeForge.environment import local_sources

    index, _ = editor_index
    symbols = index.symbols
    lookup = intelligence._bare_signature_lookup
    calls = {'symbols': 0, 'lookups': 0, 'names': []}

    def selected_symbols(source):
        """Observe source selection without replacing the caller's captured environment."""
        calls['symbols'] += 1
        return symbols(source)

    def selected_lookup(source, names, selected_index):
        """Count lookup construction independently from repeated name selection."""
        assert selected_index is index
        calls['lookups'] += 1
        selected = lookup(source, names, selected_index)

        def signatures(name):
            """Record each request against this query's one declaration environment."""
            calls['names'].append(name)
            return selected(name)
        return signatures

    def unexpected_discovery(*args, **kwargs):
        """Keep inventory refresh outside a query over an existing symbol index."""
        raise AssertionError('cursor query repeated catalog discovery')

    monkeypatch.setattr(index, 'symbols', selected_symbols)
    monkeypatch.setattr(intelligence, '_bare_signature_lookup', selected_lookup)
    monkeypatch.setattr(packages, 'active_package_manifest_snapshot', unexpected_discovery)
    monkeypatch.setattr(catalog, 'candidate_records_from_inputs', unexpected_discovery)
    monkeypatch.setattr(local_sources, '_catalog_input_paths', unexpected_discovery)
    first = help_at_caret('x = vector(vector(1,2,3).|', index)
    assert first.signatures[0].name == 'vector'
    assert calls == {'symbols': 1, 'lookups': 1, 'names': ['vector', 'vector']}
    second = help_at_caret('x = cube(si|ze=1)', index)
    assert second.signatures[0].name == 'cube'
    assert [item.insert for item in second.candidates] == ['size=']
    assert calls == {'symbols': 2, 'lookups': 2, 'names': ['vector', 'vector', 'cube']}
