"""Package admission, Examples registry and reload snapshot regressions."""

import json
import sys
import types
from pathlib import Path
import os

import pytest

from package_inventory_fixture import _write_v2_system

from NodeForge.environment import packages
from NodeForge.core.compiler_identities import GroupCompilationIdentity
from NodeForge.core.errors import CompileError
from NodeForge.core.extension_contracts import ExtensionCallableId
from NodeForge.core.compiler_identities import library_owner_key
from NodeForge.semantic.source_environment import PackageCallableExport, ResolvedCatalog, ResolvedPackageNamespace
from NodeForge.environment.resolved_environment import ResolvedEnvironment
from NodeForge.environment.environment_resolution import resolve_environment
from NodeForge.semantic.group import analyze_group_source

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    fake = types.ModuleType('bpy')
    fake.app = types.SimpleNamespace(driver_namespace={})
    fake.data = types.SimpleNamespace(node_groups=[])
    fake.utils = types.SimpleNamespace(user_resource=lambda *a, **k: str(tmp_path / 'user'))
    monkeypatch.setitem(sys.modules, 'bpy', fake)
    packages.set_packages_dir_for_tests(tmp_path / 'inventory')
    yield
    packages.set_packages_dir_for_tests(None)


def write_package(root, package_id, *, import_name='shared', examples=False):
    root.mkdir(parents=True)
    catalog = 'examples' if examples else 'functions'
    (root / catalog).mkdir()
    (root / 'nodeforge_package.json').write_text(json.dumps({
        'schema_version': 1, 'id': package_id, 'import_name': import_name,
        'name': package_id, 'version': '1.0.0', 'author': 'Tests',
        'description': 'Package admission and reload regression', 'contents': {catalog: catalog},
        'nodeforge_min_version': '0.65.0', 'nodeforge_max_version': None,
        'permissions': {'python': examples},
    }))
    if not examples:
        (root / catalog / 'foo.nf').write_text('def foo() -> Float:\n    return 1.0\n')
    return root


@pytest.mark.parametrize('replacement', [False, True])
def test_broken_callable_inventory_keeps_manifest_import_reservation(tmp_path, replacement):
    root = write_package(tmp_path / 'old', 'vendor.old')
    manifest_path = root / 'nodeforge_package.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['contents']['systems'] = 'systems'
    manifest['permissions']['python'] = True
    manifest_path.write_text(json.dumps(manifest))
    owner = root / 'systems' / 'demo'
    owner.mkdir(parents=True)
    (owner / 'interface.py').write_text(
        'from typing import Annotated\nfrom NodeForge import Float, EvaluationMode\nEXTENSION_API = 2\n'
        'EXTENSIONS = {"system_value": ".backend:build"}\n'
        'def system_value(value: Annotated[Float, EvaluationMode.RUNTIME_ONLY]) -> Float: ...\n'
    )
    (owner / 'backend.py').write_text('def build(context, value):\n    return value\n')
    installed = packages.install_package_directory(root)
    # Invalid declarations leave the manifest structurally active.
    (installed.root / 'systems' / 'demo' / 'interface.py').write_text(
        'EXTENSION_API = 2\nEXTENSIONS = {}\n'
    )
    assert [m.package_id for m in packages.active_package_manifest_snapshot()] == ['vendor.old']
    environment = resolve_environment()
    failed_namespace = environment.package_by_id('vendor.old')
    assert failed_namespace is not None
    with pytest.raises(CompileError, match='EXTENSIONS'):
        failed_namespace.find('system_value')
    candidate = write_package(tmp_path / 'new', 'vendor.old' if replacement else 'vendor.new')
    if replacement:
        packages.install_package_directory(candidate, replace=True)
        assert resolve_environment().package_by_import_name('shared').package_id == 'vendor.old'
    else:
        before = packages.load_package_state()
        with pytest.raises(packages.PackageError, match='already owned by vendor.old'):
            packages.install_package_directory(candidate)
        assert packages.load_package_state() == before
        assert resolve_environment().package_by_id('vendor.new') is None


def write_example(root, name='review_example'):
    owner = root / 'examples' / name
    owner.mkdir()
    (owner / 'interface.py').write_text(
        'from typing import Annotated\n'
        'from NodeForge import Float, EvaluationMode\n'
        'EXTENSION_API = 2\n'
        f'EXTENSIONS = {{{name!r}: ".backend:build"}}\n'
        f'def {name}(value: Annotated[Float, EvaluationMode.RUNTIME_ONLY]) -> Float: ...\n'
    )
    (owner / 'backend.py').write_text('def build(context, value):\n    return value\n')
    return owner


def compile_example(environment):
    return analyze_group_source(
        'from examples import review_example\nx = index() * 1.0\nresult = review_example(x)\n',
        compilation_identity=GroupCompilationIdentity(None, 'ROOT/review', 'definition', 'decl'),
        resolved_environment=environment,
    )


def test_python_example_import_uses_captured_registry_and_is_not_package_export(tmp_path):
    root = write_package(tmp_path / 'source', 'vendor.examples', examples=True)
    write_example(root)
    installed = packages.install_package_directory(root)
    environment = resolve_environment()
    record = environment.catalog('examples').find('review_example')
    callable_id = ExtensionCallableId(library_owner_key(record), record.name)
    assert environment.extension_registry.contains(callable_id)
    compile_example(environment)
    assert 'review_example' not in environment.package_by_id('vendor.examples').exports
    (installed.root / 'examples' / record.name / 'backend.py').write_text(
        'def build(context, value):\n    raise RuntimeError("live mutation")\n'
    )
    assert environment.extension_registry.invoke_implementation(callable_id, None, 7) == 7


@pytest.mark.parametrize('corruption', ['syntax', 'wrong_name', 'snapshot'])
def test_invalid_python_example_is_deferred_catalog_failure(tmp_path, corruption):
    root = write_package(tmp_path / 'source', 'vendor.examples', examples=True)
    write_example(root)
    installed = packages.install_package_directory(root)
    owner = installed.root / 'examples' / 'review_example'
    if corruption == 'syntax':
        (owner / 'interface.py').write_text('not valid python!\n')
    elif corruption == 'wrong_name':
        path = owner / 'interface.py'
        path.write_text(path.read_text().replace('review_example', 'other_name'))
    else:
        outside = tmp_path / 'outside.py'
        outside.write_text('value = 1\n')
        (owner / 'escape.py').symlink_to(outside)
    environment = resolve_environment()
    assert environment.package_by_id('vendor.examples') is not None
    assert not environment.catalog('examples').entries
    with pytest.raises(CompileError):
        compile_example(environment)
    callable_id = ExtensionCallableId(('library', 'examples', 'vendor.examples', 'review_example'), 'review_example')
    assert not environment.extension_registry.contains(callable_id)


def reload_environment(tmp_path, namespace, *, owner_present=True):
    from NodeForge.core.source_catalog import LibraryEntryRecord
    path = tmp_path / 'foo.nf'
    path.write_text('def foo() -> Float:\n    return 1.0\n')
    record = LibraryEntryRecord(namespace, 'foo', 'source', path, source_path=path,
                                package_id='vendor.old', package_version='1.0.0',
                                source_origin=os.path.normcase(str(path)) if namespace == 'local' else '')
    catalogs = {n: ResolvedCatalog(n, {'foo': record} if n == namespace and n != 'functions' and owner_present else {})
                for n in ('functions', 'examples', 'local')}
    if namespace == 'local':
        from NodeForge.core.local_index import LocalSourceIndex
        catalogs['local'] = ResolvedCatalog('local', {}, local_index=LocalSourceIndex.from_discovery((record,) if owner_present else ()))
    owners = {}
    if namespace == 'functions' and owner_present:
        owners['vendor.old'] = ResolvedPackageNamespace('vendor.old', 'old', 'Old', '1.0.0', {
            'foo': PackageCallableExport('vendor.old', 'foo', record=record),
        })
    return ResolvedEnvironment(catalogs, package_namespaces=owners), record


@pytest.mark.parametrize('namespace', ['functions', 'examples', 'local'])
@pytest.mark.parametrize('owner_present', [True, False])
def test_reload_record_and_backend_share_one_snapshot(tmp_path, monkeypatch, namespace, owner_present):
    from NodeForge.workflow import compiler
    environment, record = reload_environment(tmp_path, namespace, owner_present=owner_present)
    group = {'nodeforge_library_namespace': namespace, 'nodeforge_library_name': 'foo',
             'nodeforge_package_id': 'vendor.old'}
    if namespace == 'local':
        group['nodeforge_library_source_origin'] = record.source_origin
    resolved = []
    def resolve_once():
        resolved.append(environment)
        assert len(resolved) == 1
        return environment
    monkeypatch.setattr(compiler, 'resolve_environment', resolve_once)
    backend = object()
    def new_backend(snapshot):
        assert snapshot is environment
        return backend
    monkeypatch.setattr(compiler, '_new_group_backend', new_backend)
    calls = []
    monkeypatch.setattr(compiler, 'update_materialized_library_entry_group_for_record',
                        lambda r, g, b: calls.append((r, g, b)))
    if owner_present:
        compiler.update_library_catalog_group(group, namespace, 'foo')
        assert calls == [(record, group, backend)]
    else:
        with pytest.raises(CompileError, match='unavailable'):
            compiler.update_library_catalog_group(group, namespace, 'foo')
        assert calls == []
    assert resolved == [environment]


def test_bundled_python_example_is_registered_without_package_namespace(tmp_path, monkeypatch):
    from NodeForge.environment import catalog
    root = write_package(tmp_path / 'bundled', 'fixture.bundled', examples=True)
    write_example(root)
    original = catalog.catalog_dir
    monkeypatch.setattr(catalog, 'catalog_dir', lambda n: root / 'examples' if n == 'examples' else original(n))
    environment = resolve_environment()
    record = environment.catalog('examples').find('review_example')
    assert record.package_id == ''
    compile_example(environment)
    assert not environment.package_namespaces
    callable_id = ExtensionCallableId(library_owner_key(record), record.name)
    assert environment.extension_registry.invoke_implementation(callable_id, None, 5) == 5


def test_example_catalog_failure_does_not_publish_partial_sessions(tmp_path):
    root = write_package(tmp_path / 'source', 'vendor.examples', examples=True)
    write_example(root, 'a_good')
    write_example(root, 'z_bad')
    installed = packages.install_package_directory(root)
    path = installed.root / 'examples' / 'z_bad' / 'interface.py'
    path.write_text(path.read_text().replace('z_bad', 'wrong_name'))
    environment = resolve_environment()
    with pytest.raises(CompileError, match='exactly one EXTENSIONS key'):
        environment.catalog('examples').names()
    assert not environment.catalog('examples').entries
    for name in ('a_good', 'z_bad'):
        callable_id = ExtensionCallableId(('library', 'examples', 'vendor.examples', name), name)
        assert not environment.extension_registry.contains(callable_id)


def test_examples_are_not_exposed_as_package_members(tmp_path):
    root = write_package(tmp_path / 'source', 'vendor.examples', examples=True)
    write_example(root)
    packages.install_package_directory(root)
    environment = resolve_environment()
    with pytest.raises(CompileError, match="has no callable member 'review_example'"):
        analyze_group_source(
            'from packages import shared\nx = index() * 1.0\nresult = shared.review_example(x)\n',
            compilation_identity=GroupCompilationIdentity(None, 'ROOT/review', 'definition', 'decl'),
            resolved_environment=environment,
        )


@pytest.mark.parametrize('namespace', ['functions', 'examples', 'local'])
def test_reload_rejects_wrong_provenance_before_backend_creation(tmp_path, monkeypatch, namespace):
    from NodeForge.workflow import compiler
    environment, _ = reload_environment(tmp_path, namespace)
    group = {'nodeforge_library_namespace': namespace, 'nodeforge_library_name': 'other',
             'nodeforge_package_id': 'vendor.old'}
    monkeypatch.setattr(compiler, 'resolve_environment', lambda: environment)
    def forbidden(*a, **k):
        pytest.fail('Invalid reload provenance reached backend creation')
    monkeypatch.setattr(compiler, '_new_group_backend', forbidden)
    with pytest.raises(CompileError, match='belongs to'):
        compiler.update_library_catalog_group(group, namespace, 'foo')


@pytest.mark.parametrize('owner_present', [True, False])
def test_library_reload_adapter_uses_backend_session_snapshot(tmp_path, monkeypatch, owner_present):
    from NodeForge.blender import library_groups
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.environment import environment_resolution
    environment, record = reload_environment(tmp_path, 'functions', owner_present=owner_present)

    def unexpected_discovery():
        pytest.fail('Reload with a ready snapshot must not discover again')

    monkeypatch.setattr(environment_resolution, 'resolve_environment', unexpected_discovery)
    session = SourceCallableSession(resolved_environment=environment)
    group = {'nodeforge_library_namespace': 'functions', 'nodeforge_library_name': 'foo',
             'nodeforge_package_id': 'vendor.old'}
    with pytest.raises(TypeError, match='resolved_environment'):
        library_groups.resolve_reloadable_library_entry(group)
    sessions = []
    def new_session():
        sessions.append(session)
        return session
    backend = types.SimpleNamespace(new_source_callable_session=new_session)
    updates = []
    monkeypatch.setattr(library_groups, 'update_materialized_library_entry_group_for_record',
                        lambda r, g, b, **k: updates.append((r, g, b, k)))
    if owner_present:
        library_groups.update_materialized_library_entry_group('functions', 'foo', group, backend)
        assert updates == [(record, group, backend, {'source_callable_session': session})]
    else:
        with pytest.raises(CompileError, match='unavailable'):
            library_groups.update_materialized_library_entry_group('functions', 'foo', group, backend)
        assert updates == []
    assert sessions == [session]


def test_native_function_publishes_exact_callable_id(tmp_path):
    root = write_package(tmp_path / 'native', 'vendor.native', examples=True)
    write_example(root, 'native_value')
    (root / 'examples').rename(root / 'functions')
    path = root / 'nodeforge_package.json'
    manifest = json.loads(path.read_text())
    manifest['contents'] = {'functions': 'functions'}
    path.write_text(json.dumps(manifest))
    packages.install_package_directory(root)
    environment = resolve_environment()
    export = environment.package_by_id('vendor.native').find('native_value')
    callable_id = ExtensionCallableId(library_owner_key(export.record), 'native_value')
    assert export.extension_callable_id == callable_id
    assert environment.extension_registry.contains(callable_id)
    analyze_group_source(
        'from packages import shared\nx=index() * 1.0\nresult=shared.native_value(x)\n',
        compilation_identity=GroupCompilationIdentity(None, 'ROOT/native', 'definition', 'decl'),
        resolved_environment=environment,
    )



def test_failed_package_discards_prior_source_exports_and_native_sessions(tmp_path):
    """A late native failure keeps the import reservation and publishes no earlier members."""
    root = write_package(tmp_path / 'pending', 'vendor.pending', import_name='pending')
    _write_v2_system(root / 'functions' / 'aa_native', 'aa_native')
    _write_v2_system(root / 'functions' / 'zz_native', 'zz_native')
    installed = packages.install_package_directory(root)
    healthy = write_package(tmp_path / 'healthy', 'vendor.healthy', import_name='healthy')
    packages.install_package_directory(healthy)
    (installed.root / 'functions' / 'zz_native' / 'interface.py').write_text(
        'EXTENSION_API = 2\nEXTENSIONS = {}\n'
    )

    environment = resolve_environment()
    failed = environment.package_by_import_name('pending')
    assert failed.package_id == 'vendor.pending'
    assert failed.qualified_exports == {}
    assert failed.class_exports == {}
    assert failed.source_modules == {}
    for name in ('aa_native', 'zz_native'):
        callable_id = ExtensionCallableId(('library', 'functions', 'vendor.pending', name), name)
        assert not environment.extension_registry.contains(callable_id)
    for _ in range(2):
        with pytest.raises(CompileError, match='EXTENSIONS'):
            failed.find_path('foo.foo')
    assert environment.package_by_import_name('healthy').find_path('foo.foo').definition.name == 'foo'
    assert environment.catalog('examples').failure is None


def test_namespace_assembly_uses_captured_inventory_and_sources_before_normalization(tmp_path, monkeypatch):
    """Normalization can mutate live files without replacing any captured source revision."""
    from NodeForge.environment import catalog, environment_resolution

    root = write_package(tmp_path / 'captured', 'vendor.captured', import_name='captured')
    _write_v2_system(root / 'functions' / 'native_value', 'native_value')
    installed = packages.install_package_directory(root)
    source_path = installed.root / 'functions' / 'foo.nf'
    original_source = source_path.read_text()
    calls = {'manifests': 0, 'systems': 0, 'roots': [], 'candidates': [], 'owners': [], 'sources': []}

    def spy(name, function):
        """Record actual capture operations without changing their results."""
        def recorded(*args, **kwargs):
            """Count each capture with its original arguments before forwarding it."""
            if name in {'manifests', 'systems'}:
                calls[name] += 1
            else:
                calls[name].append(args[0])
            return function(*args, **kwargs)
        return recorded

    monkeypatch.setattr(packages, 'active_package_manifest_snapshot',
                        spy('manifests', packages.active_package_manifest_snapshot))
    monkeypatch.setattr(packages, 'system_package_records_from_manifests',
                        spy('systems', packages.system_package_records_from_manifests))
    monkeypatch.setattr(packages, 'library_roots_from_manifests',
                        spy('roots', packages.library_roots_from_manifests))
    monkeypatch.setattr(catalog, 'candidate_records_from_inputs',
                        spy('candidates', catalog.candidate_records_from_inputs))
    monkeypatch.setattr(environment_resolution, 'capture_owner_code_snapshot',
                        spy('owners', environment_resolution.capture_owner_code_snapshot))
    monkeypatch.setattr(environment_resolution, 'parse_source_module',
                        spy('sources', environment_resolution.parse_source_module))
    normalize = environment_resolution.ExtensionOwnerSession.normalize_interface
    expected_calls = {'manifests': 1, 'systems': 1, 'roots': ['functions', 'examples'],
                      'candidates': ['functions', 'examples'],
                      'owners': [('library', 'functions', 'vendor.captured', 'native_value')],
                      'sources': [original_source]}

    def normalize_after_capture(session):
        """Change the live source only after all expected capture operations have completed."""
        assert calls == expected_calls
        source_path.write_text('def foo() -> Float:\n    return 9.0\n')
        return normalize(session)

    monkeypatch.setattr(environment_resolution.ExtensionOwnerSession, 'normalize_interface', normalize_after_capture)
    environment = resolve_environment()
    namespace = environment.package_by_import_name('captured')
    export = namespace.find_path('foo.foo')
    assert export.source_snapshot.source == original_source
    assert namespace.source_modules[export.source_snapshot.module_id] is export.source_snapshot
    assert source_path.read_text() != original_source
    assert calls == expected_calls
    assert environment.extension_registry.contains(namespace.find('native_value').extension_callable_id)


@pytest.mark.parametrize('owner_present', [True, False])
def test_reload_package_record_from_demand_environment_without_local_capture(tmp_path, monkeypatch, owner_present):
    """Resolve package ownership through the shared eager/demand selection API."""
    from NodeForge.blender.library_groups import resolve_reloadable_library_entry
    from NodeForge.environment import environment_resolution as resolution

    eager, record = reload_environment(tmp_path, 'functions', owner_present=owner_present)
    parts = resolution._ResolvedNonLocalParts(
        eager.catalog('functions'), eager.catalog('examples'), eager.package_namespaces, eager.extension_registry,
    )
    local = resolution._LocalCatalogSlot()
    demand = resolution._CompilationEnvironment(
        parts, local, resolution._LocalRuntimeRegistrySlot(parts.extension_registry),
    )

    def unexpected_local_capture():
        """Reject discovery of an unrelated catalog during package Reload."""
        pytest.fail('Package Reload must not capture the Local catalog')

    monkeypatch.setattr(resolution, '_capture_local_catalog', unexpected_local_capture)
    group = {'nodeforge_library_namespace': 'functions', 'nodeforge_library_name': 'foo',
             'nodeforge_package_id': 'vendor.old'}
    if owner_present:
        assert resolve_reloadable_library_entry(group, resolved_environment=demand) is record
    else:
        with pytest.raises(CompileError, match='unavailable'):
            resolve_reloadable_library_entry(group, resolved_environment=demand)
    assert local._captured is None


def test_group_backend_borrows_source_session_factory_without_eager_invocation(tmp_path):
    """Use the concrete backend's injected factory once for each requested session."""
    from NodeForge.blender.group_backend import BlenderGroupBackend
    from NodeForge.semantic.source_callable_session import SourceCallableSession

    environment, _record = reload_environment(tmp_path, 'functions')
    sessions = []

    def create_session():
        """Create a fresh session while retaining the captured environment identity."""
        session = SourceCallableSession(resolved_environment=environment)
        sessions.append(session)
        return session

    backend = BlenderGroupBackend(populate_candidate=lambda *args, **kwargs: None,
                                  source_callable_session_factory=create_session)
    assert sessions == []
    first = backend.new_source_callable_session()
    second = backend.new_source_callable_session()
    assert sessions == [first, second]
    assert first is not second
    assert first.resolved_environment is second.resolved_environment is environment


def test_group_backend_reports_missing_source_session_factory():
    """A physical-only backend reports its absent optional source service explicitly."""
    from NodeForge.blender.group_backend import BlenderGroupBackend
    from NodeForge.core.errors import InternalCompilerError

    backend = BlenderGroupBackend(populate_candidate=lambda *args, **kwargs: None)
    with pytest.raises(InternalCompilerError, match='no source-session factory'):
        backend.new_source_callable_session()
