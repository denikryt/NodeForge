"""Unit contracts for immutable compilation-session environment resolution."""

from __future__ import annotations

import ast
import sys
import types
from types import MappingProxyType
from dataclasses import dataclass
from pathlib import Path

import pytest

import NodeForge
from NodeForge.environment import packages
from NodeForge.core.errors import CompileError
from NodeForge.core.compiler_identities import library_function_id, local_function_id
from NodeForge.semantic.source_environment import PackageCallableExport, ResolvedCatalog, ResolvedCompileErrorFailure, ResolvedOSErrorFailure, ResolvedPackageNamespace
from NodeForge.environment.resolved_environment import ResolvedEnvironment
from NodeForge.environment.environment_resolution import resolve_environment


@dataclass(frozen=True)
class _Record:
    """Minimal immutable catalog record used by data-model tests."""

    namespace: str
    name: str
    package_id: str = ""
    package_version: str = ""


def _catalogs(functions=None, examples=None, local=None):
    """Return the complete supported catalog mapping."""
    return {
        "functions": ResolvedCatalog("functions", functions or {}),
        "examples": ResolvedCatalog("examples", examples or {}),
        "local": ResolvedCatalog("local", local or {}),
    }


def test_catalog_and_environment_defensively_freeze_nested_mappings():
    record = _Record("functions", "demo", "vendor.demo", "1.0.0")
    entries = {"demo": record}
    catalogs = _catalogs(functions=entries)
    environment = ResolvedEnvironment(catalogs)

    entries.clear()
    catalogs.clear()

    assert environment.catalog("functions").find("demo") is record
    assert environment.catalog("functions").names() == frozenset({"demo"})
    assert environment.catalog("functions").records() == (record,)
    with pytest.raises(TypeError):
        environment.catalogs["extra"] = ResolvedCatalog("local", {})
    with pytest.raises(TypeError):
        environment.catalog("functions").entries["extra"] = record


def test_environment_rejects_incomplete_and_mismatched_maps():
    with pytest.raises(ValueError, match="requires functions, examples, and local"):
        ResolvedEnvironment({})
    with pytest.raises(ValueError, match="catalog key"):
        ResolvedEnvironment(
            {
                "functions": ResolvedCatalog("examples", {}),
                "examples": ResolvedCatalog("functions", {}),
                "local": ResolvedCatalog("local", {}),
            }
        )
    bad_namespace = ResolvedPackageNamespace("vendor.demo", "demo", "Demo", "1.0", {})
    with pytest.raises(ValueError, match="package namespace key"):
        ResolvedEnvironment(_catalogs(), package_namespaces={"wrong.owner": bad_namespace})


def test_catalog_rejects_bad_record_placement_and_partial_failure():
    with pytest.raises(ValueError, match="namespace/name"):
        ResolvedCatalog("functions", {"wrong": _Record("functions", "actual")})
    failure = ResolvedCompileErrorFailure(("broken",))
    with pytest.raises(ValueError, match="partial entries"):
        ResolvedCatalog("functions", {"demo": _Record("functions", "demo")}, failure)
    with pytest.raises(CompileError, match="Unknown library catalog"):
        ResolvedCatalog("unknown", {})


def test_compile_error_failure_replays_fresh_exception_without_discovery():
    catalog = ResolvedCatalog(
        "local",
        {},
        ResolvedCompileErrorFailure(("Unsupported Local source registry format",)),
    )
    caught = []
    for method in (catalog.names, catalog.records, lambda: catalog.find("demo")):
        with pytest.raises(CompileError, match="Unsupported Local source registry format") as exc_info:
            method()
        caught.append(exc_info.value)
    assert len({id(error) for error in caught}) == 3


@pytest.mark.parametrize(
    "original",
    [
        OSError(2, "Not found"),
        PermissionError(13, "Permission denied", "/catalog/private"),
        OSError(18, "Cross-device link", "/catalog/source", None, "/catalog/target"),
    ],
)
def test_oserror_failure_replays_complete_diagnostic(original):
    failure = ResolvedOSErrorFailure(
        exception_type=type(original),
        exception_args=original.args,
        errno=original.errno,
        strerror=original.strerror,
        filename=original.filename,
        filename2=original.filename2,
        winerror=getattr(original, "winerror", None),
    )
    catalog = ResolvedCatalog("local", {}, failure)

    with pytest.raises(type(original)) as first_info:
        catalog.names()
    with pytest.raises(type(original)) as second_info:
        catalog.records()

    for replayed in (first_info.value, second_info.value):
        assert replayed is not original
        assert type(replayed) is type(original)
        assert replayed.args == original.args
        assert replayed.errno == original.errno
        assert replayed.strerror == original.strerror
        assert replayed.filename == original.filename
        assert replayed.filename2 == original.filename2
        assert getattr(replayed, "winerror", None) == getattr(original, "winerror", None)
        assert str(replayed) == str(original)
    assert first_info.value is not second_info.value


def test_oserror_failure_rejects_non_oserror_type():
    with pytest.raises(TypeError, match="OSError subclass"):
        ResolvedOSErrorFailure(RuntimeError, (), None, None, None, None, None)


@pytest.mark.skipif(not hasattr(OSError(), "winerror"), reason="winerror is Windows-only")
def test_oserror_failure_preserves_winerror_when_platform_exposes_it():
    """Windows filesystem diagnostics retain the platform-specific numeric code."""
    original = OSError(2, "Not found", "C:\\missing", 3)
    failure = ResolvedOSErrorFailure(
        type(original),
        original.args,
        original.errno,
        original.strerror,
        original.filename,
        original.filename2,
        original.winerror,
    )
    with pytest.raises(type(original)) as exc_info:
        failure.raise_error()
    assert exc_info.value.winerror == original.winerror
    assert str(exc_info.value) == str(original)


def test_resolve_environment_reads_manifest_snapshot_once_and_builds_owner_namespace(monkeypatch):
    """One compilation snapshot derives owner-qualified namespaces without live name registries."""
    manifest = packages.PackageManifest(
        package_id="vendor.demo",
        import_name="demo",
        name="Demo",
        version="1.0.0",
        author="",
        description="",
        root=Path("/package"),
        contents={},
    )
    calls = {"snapshot": 0}

    def snapshot():
        calls["snapshot"] += 1
        return (manifest,)

    from NodeForge.environment import catalog, local_sources

    monkeypatch.setattr(packages, "active_package_manifest_snapshot", snapshot)
    monkeypatch.setattr(packages, "library_roots_from_manifests", lambda namespace, manifests: ())
    monkeypatch.setattr(packages, "system_package_records_from_manifests", lambda manifests: ())
    monkeypatch.setattr(catalog, "candidate_records_from_inputs", lambda *args, **kwargs: ())
    monkeypatch.setattr(catalog, "unique_records_from_candidates", lambda namespace, candidates: {})
    monkeypatch.setattr(local_sources, "_catalog_input_paths", lambda: ((), ()))

    environment = resolve_environment()

    assert calls == {"snapshot": 1}
    namespace = environment.package_by_id("vendor.demo")
    assert namespace is not None
    assert namespace.import_name == "demo"
    assert environment.package_by_import_name("demo") is namespace


def test_existing_environment_is_stable_and_later_resolution_observes_new_owner_snapshot(monkeypatch):
    """Resolved package ownership is immutable per session and refreshed for later sessions."""
    generations = iter(("first", "second"))

    def snapshot():
        generation = next(generations)
        return (packages.PackageManifest(
            package_id=f"vendor.{generation}",
            import_name=generation,
            name=generation,
            version="1.0.0",
            author="",
            description="",
            root=Path("/package"),
            contents={},
            ),)

    from NodeForge.environment import catalog, local_sources

    monkeypatch.setattr(packages, "active_package_manifest_snapshot", snapshot)
    monkeypatch.setattr(packages, "library_roots_from_manifests", lambda namespace, manifests: ())
    monkeypatch.setattr(packages, "system_package_records_from_manifests", lambda manifests: ())
    monkeypatch.setattr(catalog, "candidate_records_from_inputs", lambda *args, **kwargs: ())
    monkeypatch.setattr(catalog, "unique_records_from_candidates", lambda namespace, candidates: {})
    monkeypatch.setattr(local_sources, "_catalog_input_paths", lambda: ((), ()))

    first = resolve_environment()
    second = resolve_environment()

    assert first.package_by_id("vendor.first") is not None
    assert first.package_by_id("vendor.second") is None
    assert second.package_by_id("vendor.second") is not None
    assert first.package_by_import_name("first").package_id == "vendor.first"


def test_malformed_local_registry_is_captured_once_and_replayed_without_discovery(
    monkeypatch,
    tmp_path,
):
    """Actual Local registry parsing becomes one completed deferred failure result."""
    _import_compiler_with_fake_bpy(monkeypatch)
    from NodeForge.environment import local_sources

    registry_path = tmp_path / "local_sources.json"
    local_root = tmp_path / "local"
    registry_path.write_text('{"version": 999, "roots": []}', encoding="utf-8")
    reads = []
    real_read = local_sources._read_local_source_registry

    def counted_read():
        reads.append(True)
        return real_read()

    monkeypatch.setattr(local_sources, "_local_sources_registry_path", lambda: registry_path)
    monkeypatch.setattr(local_sources, "_default_local_catalog_dir", lambda: local_root)
    monkeypatch.setattr(local_sources, "_read_local_source_registry", counted_read)
    monkeypatch.setattr(packages, "active_package_manifest_snapshot", lambda: ())
    monkeypatch.setattr(packages, "library_roots_from_manifests", lambda namespace, manifests: ())
    monkeypatch.setattr(packages, "system_package_records_from_manifests", lambda manifests: ())
    local_catalog = resolve_environment().catalog("local")
    registry_path.write_text('{"version": 1, "roots": []}', encoding="utf-8")

    for lookup in (local_catalog.names, local_catalog.records, lambda: local_catalog.find("demo")):
        with pytest.raises(CompileError, match="Unsupported Local source registry format"):
            lookup()
    assert reads == [True]



def _import_compiler_with_fake_bpy(monkeypatch):
    """Import compiler-owned binding helpers without requiring Blender runtime."""
    fake_bpy = types.ModuleType("bpy")
    fake_bpy.app = types.SimpleNamespace(driver_namespace={})
    fake_bpy.data = types.SimpleNamespace(node_groups=[])
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    from NodeForge.workflow import compiler

    return compiler


def test_import_validation_binds_exact_snapshot_records_and_preserves_sorting(monkeypatch):
    """Explicit, aliased, and star imports retain selected record object identity."""
    from NodeForge.semantic import group as semantic_group
    from NodeForge.semantic.parsing import FunctionImport

    alpha = _Record("examples", "alpha")
    zeta = _Record("examples", "zeta")
    environment = ResolvedEnvironment(
        _catalogs(examples={"zeta": zeta, "alpha": alpha}),
    )
    imports = (
        FunctionImport("examples", "zeta", "renamed"),
        FunctionImport("examples", None, None, is_star=True),
    )

    bindings = semantic_group._validate_import_bindings(imports, (), {}, environment)

    assert tuple(bindings) == ("renamed", "alpha", "zeta")
    assert bindings["renamed"].record is zeta
    assert bindings["alpha"].record is alpha
    assert bindings["zeta"].record is zeta


def test_inherited_import_requires_same_record_identity(monkeypatch):
    """Nested compilation may not silently rebind an inherited callable."""
    from NodeForge.semantic import group as semantic_group
    selected = _Record("examples", "alpha")
    different = _Record("examples", "alpha")
    environment = ResolvedEnvironment(_catalogs(examples={"alpha": selected}))
    from NodeForge.semantic.source_bindings import LibraryBinding
    inherited = {"alias": LibraryBinding("examples", "alpha", different)}

    with pytest.raises(CompileError, match="inherited library binding does not match"):
        semantic_group._validate_import_bindings((), (), {}, environment, inherited)


def test_package_namespace_alias_is_not_globally_reserved_inside_local_lexical_scope():
    """Package aliases are direct-scope bindings; local lexical names may shadow them."""
    from NodeForge.semantic import group as semantic_group
    labels = semantic_group._registered_name_labels({}, {}, {"math": object()})
    assert "math" not in labels


def test_global_system_name_registry_is_removed_after_package_namespace_cutover():
    """qualified package-callable has no global system-constructor name authority."""
    root = Path(__file__).resolve().parents[2]
    assert not (root / "systems").exists()


def test_source_call_migration_removes_v1_extension_execution_and_keeps_v2_boundary():
    """Permanent source/extension calls have no v1 executable dispatcher after cutover."""
    root = Path(__file__).resolve().parents[2]
    assert not (root / "library_calls.py").exists()
    assert not (root / "expression_compiler.py").exists()
    assert not (root / "statement_compiler.py").exists()
    local_source = (root / "blender/local_functions.py").read_text(encoding="utf-8")
    semantic_source = (root / "semantic/analysis.py").read_text(encoding="utf-8")
    catalog_source = (root / "environment" / "catalog.py").read_text(encoding="utf-8")
    library_group_source = (root / "blender" / "library_groups.py").read_text(encoding="utf-8")
    assert "def compile_local_function_call" not in local_source
    assert "CallableKind.SYSTEM" not in semantic_source
    assert "CallableKind.BACKEND_HELPER" not in semantic_source
    assert "compile_module_library_entry_call" not in catalog_source
    assert "backend_builtins_for_entry" not in library_group_source


def test_source_callable_session_uses_exact_resolved_record_without_live_discovery(tmp_path):
    """Local module preparation reuses the exact indexed source snapshot during one attempt."""
    from NodeForge.core.source_catalog import LibraryEntryRecord
    from NodeForge.core.compiler_identities import ModuleId, GroupCompilationIdentity, module_definition_function_id
    from NodeForge.core.local_index import LocalSourceIndex
    from NodeForge.semantic.source_environment import ResolvedCatalog
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.semantic.call_resolution import CallableEnvironment
    from NodeForge.semantic.builtin_registry import BUILTIN_NAMES

    source_path = tmp_path / 'selected.nf'
    source_path.write_text('def selected(x: Float) -> Float:\n    return x\n', encoding='utf-8')
    from NodeForge.environment.local_sources import _path_key
    record = LibraryEntryRecord('local', 'selected', 'source', source_path,
                                source_path=source_path, source_origin=_path_key(source_path))
    environment = ResolvedEnvironment({
        'functions': ResolvedCatalog('functions', {}),
        'examples': ResolvedCatalog('examples', {}),
        'local': ResolvedCatalog('local', {}, local_index=LocalSourceIndex.from_discovery((record,))),
    })
    session = SourceCallableSession(resolved_environment=environment)
    snapshot = session.capture_local_module(record)
    assert snapshot.module_id == ModuleId('LOCAL', record.source_origin)
    source_path.write_text('def selected(x: Float) -> Float:\n    return x + 2.0\n', encoding='utf-8')
    assert session.capture_local_module(record) is snapshot
    fid = module_definition_function_id(snapshot.definition_ref('selected'), '[]')
    identity = GroupCompilationIdentity(None, 'OWNER/test', fid.stable_key(), fid.stable_key())
    env = CallableEnvironment(frozenset(BUILTIN_NAMES), dict(snapshot.definitions), {},
                              local_definition_refs={'selected': snapshot.definition_ref('selected')})
    compiled = session.prepare_definition(
        function_id=fid, identity=identity, fn=snapshot.definitions['selected'],
        callable_environment=env, compile_time_values={},
        helper_namespace='selected', source_record=record, source_module=snapshot,
    )
    assert compiled.contract.function_id == fid
    assert 'return x + 2.0' not in compiled.group.source
    assert session.module_snapshots[snapshot.module_id] is snapshot



def test_group_backend_public_callback_uses_semantic_preparation_before_publication(monkeypatch):
    """Raw source remains only at the public callback facade, not the permanent backend request."""
    compiler = _import_compiler_with_fake_bpy(monkeypatch)
    from dataclasses import fields
    from NodeForge.blender.group_backend import BlenderGroupBuildRequest

    request_fields = {field.name for field in fields(BlenderGroupBuildRequest)}
    assert request_fields == {
        "prepared_compilation",
        "name",
        "existing_group",
        "helper_namespace",
        "function_group_cache",
        "function_group_transaction",
        "function_compilation_trace",
        "function_compilation_inputs",
        "function_instance_key",
        "source_callable_session",
        "preserve_if_equivalent",
        "mesh_compute_modifier_target",
        "mesh_compute_replaced_group",
    }
    source = Path(compiler.__file__).read_text(encoding="utf-8")
    factory = next(node for node in ast.parse(source).body
                   if isinstance(node, ast.FunctionDef) and node.name == "_new_group_backend")
    prepare = next(node for node in factory.body
                   if isinstance(node, ast.FunctionDef) and node.name == "prepare")
    assert [argument.arg for argument in prepare.args.args] == ["source"]
    assert prepare.args.kwonlyargs[0].arg == "compilation_identity"
    assert prepare.args.kw_defaults[0] is None
    returned = next(node.value for node in factory.body if isinstance(node, ast.Return))
    assert isinstance(returned, ast.Call)
    callback = next(keyword.value for keyword in returned.keywords if keyword.arg == "prepare_compilation")
    assert isinstance(callback, ast.Name) and callback.id == prepare.name
    assert "analyze_group_source(" in source



def test_blender_test_harness_does_not_import_removed_system_registry():
    """Blender regressions use the owner-qualified package inventory, not the removed flat registry."""
    root = Path(__file__).resolve().parents[2]
    for relative in (
        "tests/blender/conftest.py",
        "tests/blender/helpers.py",
        "tests/blender/expression_characterization/harness.py",
    ):
        source = (root / relative).read_text(encoding="utf-8")
        assert "NodeForge.systems import registry" not in source
        assert "systems_registry." not in source


def test_compilation_modules_do_not_call_live_resolution_apis():
    root = Path(__file__).resolve().parents[2]
    sources = {
        name: (root / name).read_text(encoding="utf-8")
        for name in (
            "workflow/compiler.py",
            "semantic/analysis.py",
            "semantic/expression_facts.py",
            "semantic/extension_calls.py",
            "blender/ir_lowering.py",
            "blender/function_materializer.py",
            "blender/local_functions.py",
            "semantic/group.py",
            "semantic/source_callables.py",
            "semantic/source_callable_session.py",
        )
    }
    forbidden = (
        "systems_registry.has_system_constructor(",
        "systems_registry.constructor_names(",
        "systems_registry.get_handler(",
        "systems_registry.compile_call(",
        "find_library_entry_record(",
        "library_entry_names(",
    )
    for name, source in sources.items():
        for call in forbidden:
            assert call not in source, f"{name} still calls live resolver {call}"

    backend_source = (root / "blender/group_backend.py").read_text(encoding="utf-8")
    materializer_source = (root / "blender/function_materializer.py").read_text(encoding="utf-8")
    assert "resolved_environment" not in backend_source
    assert "resolved_environment" not in materializer_source
    assert "ResolvedEnvironment" not in backend_source
    assert "ResolvedEnvironment" not in materializer_source


@pytest.mark.parametrize('same_identity', [True, False])
def test_inherited_package_requires_selected_namespace_identity(same_identity):
    """Equal namespace values cannot substitute for the package object selected by the environment."""
    from dataclasses import replace
    from NodeForge.semantic.group import _validate_package_import_bindings
    from NodeForge.semantic.source_bindings import PackageNamespaceBinding

    selected = ResolvedPackageNamespace('vendor.identity', 'pkg', 'Identity', '1.0', {})
    other = selected if same_identity else replace(selected)
    view = ResolvedEnvironment(_catalogs(), package_namespaces={selected.package_id: selected})
    inherited = {'alias': PackageNamespaceBinding('alias', other)}
    if same_identity:
        bindings = _validate_package_import_bindings([], [], {}, view, inherited)
        assert bindings['alias'].namespace is selected
    else:
        assert other == selected and other is not selected
        with pytest.raises(CompileError, match='inherited package binding does not match resolved environment'):
            _validate_package_import_bindings([], [], {}, view, inherited)
