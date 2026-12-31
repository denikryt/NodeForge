"""Exercise quality gates against small source trees without importing runtime code."""

import ast
from pathlib import Path

import pytest

from NodeForge.tools.quality import metrics

pytestmark = pytest.mark.unit


@pytest.fixture
def scope(tmp_path):
    """Create every required owner and public scope with complete, short signatures."""
    paths = ['__init__.py', *(f'{owner}/__init__.py' for owner in metrics.OWNERS), *metrics.PUBLIC_FILES]
    for relative in paths:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('def public(value: object) -> object:\n    return value\n')
    (tmp_path / 'blender/extension_context.py').write_text(
        'class ExtensionBackendContext:\n    def method(self, value: object) -> object:\n        return value\n'
        'class ExtensionBackendValue:\n    def method(self) -> None:\n        pass\n')
    return tmp_path


def test_complete_scope_passes_both_modes(scope):
    """Both modes consume the same measurements and only check mode enforces limits."""
    measured = metrics.measure(scope)
    assert not metrics.report(measured, check=True)
    assert not metrics.report(measured, check=False)


def test_lengths_include_docstrings_annotations_and_nested_functions(tmp_path):
    """Class methods are outer functions; nested functions remain in the length budget."""
    (tmp_path / 'module.py').write_text(
        'def outer(\n    value: int,\n) -> int:\n'
        '    """Two-line\n    docstring."""\n'
        '    def nested() -> int:\n        return 1\n'
        '    return nested()\n'
        'class Example:\n    async def method(self) -> None:\n        pass\n')
    measured = metrics.measure(tmp_path)
    assert [(length, nested) for length, nested, _ in measured['functions']] == [(8, False), (2, True), (2, False)]
    assert measured['coverage']['root'] == [3, 3]


def test_outer_thresholds_exclude_only_function_ancestors(tmp_path):
    """A long nested function affects excess but not the outer-function counters."""
    source = 'def outer() -> None:\n    def nested() -> None:\n' + '        pass\n' * 100
    source += 'class Example:\n    def method(self) -> None:\n' + '        pass\n' * 50
    (tmp_path / 'module.py').write_text(source)
    values = metrics.measure(tmp_path)['values']
    assert values['MAX_FUNCTION_LENGTH'] == 102
    assert values['TOTAL_LENGTH_EXCESS'] == 3
    assert values['OUTER_OVER_100'] == 1
    assert values['OUTER_OVER_50'] == 2


def test_return_coverage_uses_each_owner_and_counts_nested_functions(scope):
    """Unannotated functions stay in the denominator and another owner cannot offset them."""
    target = scope / 'editor/__init__.py'
    target.write_text('def outer() -> None:\n    def nested():\n        pass\n    return None\n'
                      'class Example:\n    def method(self) -> None:\n        pass\n')
    measured = metrics.measure(scope)
    assert measured['coverage']['editor'] == [2, 3]
    assert metrics.report(measured, check=True)
    assert not metrics.report(measured, check=False)


def test_return_coverage_accepts_exactly_eighty_percent(scope):
    """Integer arithmetic preserves the inclusive coverage boundary."""
    (scope / 'editor/__init__.py').write_text(
        ''.join(f'def f{i}() -> None:\n    pass\n' for i in range(4)) + 'def missing():\n    pass\n')
    assert not metrics.report(metrics.measure(scope), check=True)


@pytest.mark.parametrize('signature,method,expected', [
    ('def f(a: int, /, b: int, *args: int, c: int, **kwargs: int) -> None: pass', False, True),
    ('def f(a, /) -> None: pass', False, False),
    ('def f(*args) -> None: pass', False, False),
    ('def f(**kwargs) -> None: pass', False, False),
    ('def f(*, a=1) -> None: pass', False, False),
    ('def f(a: int): pass', False, False),
    ('def f(self, a: int) -> None: pass', True, True),
    ('@classmethod\ndef f(cls, a: int) -> None: pass', True, True),
    ('@staticmethod\ndef f(self) -> None: pass', True, False),
    ('def f(self) -> None: pass', False, False),
])
def test_signature_checks_all_argument_kinds(signature, method, expected):
    """Defaults do not replace annotations; only actual implicit receivers are exempt."""
    node = ast.parse(signature).body[0]
    assert metrics.complete_signature(node, method=method) is expected


@pytest.mark.parametrize('path', metrics.PUBLIC_FILES)
def test_public_parameter_omission_fails_even_with_return_coverage(scope, path):
    """Every declared public owner rejects missing parameter types independently of returns."""
    target = scope / path
    target.write_text(target.read_text().replace('value: object', 'value'))
    assert metrics.report(metrics.measure(scope), check=True)


@pytest.mark.parametrize('empty', [False, True])
def test_missing_or_empty_public_file_is_not_vacuous_success(scope, empty):
    """A disappearing public scope cannot become a misleading 100 percent result."""
    path = scope / 'core/extension_result_api.py'
    path.write_text('') if empty else path.unlink()
    assert metrics.report(metrics.measure(scope), check=True)


def test_public_gate_selects_only_context_classes(scope):
    """Physical helpers are outside the explicit extension-context API gate."""
    target = scope / 'blender/extension_context.py'
    target.write_text(target.read_text() + 'def _helper(value):\n    return value\n')
    signatures = metrics.measure(scope)['public']['blender/extension_context.py']
    assert [name for name, _ in signatures] == ['ExtensionBackendContext.method', 'ExtensionBackendValue.method']


def test_empty_owner_is_rejected(scope):
    """Zero functions in a required owner do not satisfy return coverage."""
    (scope / 'editor/__init__.py').write_text('')
    assert metrics.report(metrics.measure(scope), check=True)


def test_inventory_retains_snapshots_and_excludes_nonruntime_sources(tmp_path):
    """Stubs, generated package sources, tests and tools cannot affect runtime metrics."""
    included = ['__init__.py', 'semantic/source_snapshots.py']
    excluded = ['bpy-stubs/types.pyi', 'semantic/types.pyi', 'semantic/__pycache__/cached.py',
                'tests/test_example.py', 'tools/tool.py', 'packages/nodes/generated.py']
    for relative in included + excluded:
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('')
    assert {p.relative_to(tmp_path).as_posix() for p in metrics.runtime_files(tmp_path)} == set(included)


def test_traversal_failure_propagates(tmp_path, monkeypatch):
    """An unreadable owner must fail instead of silently shrinking the inventory."""
    (tmp_path / 'semantic').mkdir()
    error = PermissionError('unreadable runtime owner')

    def fail_walk(self, *, on_error):
        """Simulate pathlib reporting a nested traversal failure."""
        on_error(error)
        return iter(())

    monkeypatch.setattr(Path, 'walk', fail_walk)
    with pytest.raises(PermissionError) as caught:
        metrics.measure(tmp_path)
    assert caught.value is error


@pytest.mark.parametrize('source', ['', 'def broken(', 'def f():\n    pass\n'])
def test_cli_rejects_empty_invalid_or_incomplete_scope(tmp_path, monkeypatch, source):
    """CLI check fails for empty inventories, invalid syntax and incomplete owner coverage."""
    if source:
        (tmp_path / 'module.py').write_text(source)
    monkeypatch.setattr(metrics, 'ROOT', tmp_path)
    monkeypatch.setattr('sys.argv', ['metrics.py', 'check'])
    assert metrics.main() == 1


def test_broad_handler_counts_and_empty_gate(tmp_path):
    """Bare and BaseException handlers are broad; only Exception contributes to its ceiling."""
    (tmp_path / 'module.py').write_text(
        'try: pass\nexcept (Exception, ValueError): pass\n'
        'try: pass\nexcept BaseException: ...\n'
        'try: pass\nexcept: "no operation"\n'
        'try: pass\nexcept ValueError: pass\n'
        'try: pass\nexcept Exception: result = None\n')
    values = metrics.measure(tmp_path)['values']
    assert values['EXCEPT_EXCEPTION_COUNT'] == 2
    assert values['EMPTY_BROAD_HANDLERS'] == 3


@pytest.mark.parametrize('gate', ['MAX_FUNCTION_LENGTH', 'TOTAL_LENGTH_EXCESS', 'EXCEPT_EXCEPTION_COUNT',
                                  'GLOBAL_COUNT', 'OUTER_OVER_100', 'OUTER_OVER_50', 'EMPTY_BROAD_HANDLERS'])
def test_every_ceiling_is_enforced(scope, gate):
    """Check mode rejects each exceeded ceiling using the report's shared measurement object."""
    measured = metrics.measure(scope)
    measured['values'][gate] = (getattr(metrics, gate, 0) + 1)
    assert metrics.report(measured, check=True)
