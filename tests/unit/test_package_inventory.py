"""Package inventory, owner resolution and library adapter contracts."""

from __future__ import annotations
import importlib
import json
import sys
import types
import pytest
from NodeForge.environment import packages
from NodeForge.core.errors import CompileError
from NodeForge.core.source_catalog import LibraryEntryRecord
from package_inventory_fixture import (
    package_inventory as package_inventory,
    _FakeGroupBackend,
    _write_manifest,
    _write_v2_system,
)


def test_explicitly_installed_packages_use_unified_inventory(package_inventory, tmp_path):
    source = tmp_path / "vendor.inventory"
    (source / "functions").mkdir(parents=True)
    (source / "examples").mkdir()
    (source / "functions" / "identity.nf").write_text('value = input(Float, name="Value")\noutput("Value", value)\n', encoding="utf-8")
    (source / "examples" / "demo.nf").write_text('output("Value", 1)\n', encoding="utf-8")
    _write_manifest(source, package_id="vendor.inventory", contents={"functions": "functions", "examples": "examples"})
    packages.install_package_directory(source)

    manifests = {m.package_id: m for m in packages.active_package_manifests()}
    assert set(manifests) == {"vendor.inventory"}
    state = packages.load_package_state()
    assert set(state["packages"]) == {"vendor.inventory"}
    assert packages.library_roots("functions")[0].package_id == "vendor.inventory"
    assert {root.package_id for root in packages.library_roots("examples")} == {"vendor.inventory"}


def test_manifest_derived_roots_match_live_wrappers_without_loading_state(
    package_inventory,
    tmp_path,
    monkeypatch,
):
    """Explicit derivation must preserve live ordering without owning inventory reads."""
    source = tmp_path / "derived_roots"
    (source / "functions").mkdir(parents=True)
    (source / "examples").mkdir()
    (source / "systems" / "marker").mkdir(parents=True)
    (source / "functions" / "alpha.nf").write_text("output(value=1)\n", encoding="utf-8")
    (source / "examples" / "beta.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_v2_system(source / "systems" / "marker", "derived_marker")
    _write_manifest(
        source,
        package_id="vendor.derived",
        contents={"functions": "functions", "examples": "examples", "systems": "systems"},
        python=True,
    )
    packages.install_package_directory(source)

    manifests = tuple(packages.active_package_manifests())
    expected_functions = tuple(packages.library_roots("functions"))
    expected_examples = tuple(packages.library_roots("examples"))
    expected_systems = tuple(packages.system_package_records())
    monkeypatch.setattr(
        packages,
        "active_package_manifests",
        lambda *args, **kwargs: pytest.fail("explicit derivation must not load package state"),
    )

    assert packages.library_roots_from_manifests("functions", manifests) == expected_functions
    assert packages.library_roots_from_manifests("examples", manifests) == expected_examples
    assert packages.library_roots_from_manifests("local", manifests) == ()
    assert packages.system_package_records_from_manifests(manifests) == expected_systems


def test_system_resolution_uses_v2_interface_without_v1_handler_dispatch(package_inventory, tmp_path):
    """System discovery exposes the captured v2 owner and no executable v1 handler API."""
    source = tmp_path / "resolved_system"
    system_root = source / "systems" / "marker"
    _write_manifest(
        source,
        package_id="vendor.resolved",
        contents={"systems": "systems"},
        python=True,
    )
    _write_v2_system(system_root, "resolved_marker")
    packages.install_package_directory(source)

    records = tuple(packages.system_package_records())
    assert len(records) == 1
    assert records[0].interface_path.name == "interface.py"
    manifest = packages.active_package_manifests()[0]
    inventory = packages._normalize_package_callable_inventory(manifest, normalize_native_libraries=True)
    assert inventory.systems == {"resolved_marker": "marker"}


def test_install_allows_package_export_colliding_with_core_builtin(package_inventory, tmp_path):
    """Owner-qualified exports may use a core callable spelling such as cube."""
    source = tmp_path / "core_collision"
    (source / "systems" / "test").mkdir(parents=True)
    _write_manifest(source, package_id="vendor.corecollision", contents={"systems": "systems"}, python=True)
    _write_v2_system(source / "systems" / "test", "cube")

    packages.install_package_directory(source)

    manifest = next(item for item in packages.active_package_manifests() if item.package_id == "vendor.corecollision")
    inventory = packages._normalize_package_callable_inventory(manifest, normalize_native_libraries=True)
    assert inventory.systems == {"cube": "test"}


def test_replace_allows_new_export_colliding_with_core_builtin(package_inventory, tmp_path):
    """Replacing a package may add a core-spelled export without retaining the old member."""
    original = tmp_path / "original"
    (original / "systems" / "test").mkdir(parents=True)
    _write_manifest(original, package_id="vendor.replace", contents={"systems": "systems"}, python=True)
    _write_v2_system(original / "systems" / "test", "replace_marker")
    packages.install_package_directory(original)

    replacement = tmp_path / "replacement"
    (replacement / "systems" / "test").mkdir(parents=True)
    _write_manifest(replacement, package_id="vendor.replace", contents={"systems": "systems"}, python=True, version="2.0.0")
    _write_v2_system(replacement / "systems" / "test", "cube")
    packages.install_package_directory(replacement, replace=True)

    state_record = packages.load_package_state()["packages"]["vendor.replace"]
    assert state_record["installed_version"] == "2.0.0"
    manifest = next(item for item in packages.active_package_manifests() if item.package_id == "vendor.replace")
    inventory = packages._normalize_package_callable_inventory(manifest, normalize_native_libraries=True)
    assert inventory.systems == {"cube": "test"}


def test_cross_package_function_and_extension_names_may_overlap(package_inventory, tmp_path):
    """Same member spelling in different package owners is legal admission state."""
    owner = tmp_path / "active_constructor"
    (owner / "systems" / "test").mkdir(parents=True)
    _write_manifest(owner, package_id="vendor.constructorowner", contents={"systems": "systems"}, python=True)
    _write_v2_system(owner / "systems" / "test", "active_marker")
    packages.install_package_directory(owner)

    source = tmp_path / "function_constructor_collision"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "active_marker.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.funcconstructor", contents={"functions": "functions"})
    packages.install_package_directory(source)

    assert {"vendor.constructorowner", "vendor.funcconstructor"} <= set(packages.load_package_state()["packages"])


def test_cross_package_extension_and_function_names_may_overlap_reverse_order(package_inventory, tmp_path):
    """Admission overlap is symmetric with respect to installation order."""
    owner = tmp_path / "active_function"
    (owner / "functions").mkdir(parents=True)
    (owner / "functions" / "active_function.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(owner, package_id="vendor.functionowner", contents={"functions": "functions"})
    packages.install_package_directory(owner)

    source = tmp_path / "constructor_function_collision"
    (source / "systems" / "test").mkdir(parents=True)
    _write_manifest(source, package_id="vendor.constructorfunc", contents={"systems": "systems"}, python=True)
    _write_v2_system(source / "systems" / "test", "active_function")
    packages.install_package_directory(source)

    assert {"vendor.functionowner", "vendor.constructorfunc"} <= set(packages.load_package_state()["packages"])


def test_install_allows_system_name_matching_an_unrelated_module_stem(package_inventory, tmp_path):
    source = tmp_path / "same_package_collision"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "marker.nf").write_text("output(value=1)\n", encoding="utf-8")
    (source / "systems" / "test").mkdir(parents=True)
    _write_manifest(
        source,
        package_id="vendor.samecollision",
        contents={"functions": "functions", "systems": "systems"},
        python=True,
    )
    _write_v2_system(source / "systems" / "test", "marker")

    installed = packages.install_package_directory(source)
    assert installed.package_id == "vendor.samecollision"
    assert installed.package_id in packages.load_package_state()["packages"]


def test_replace_allows_cross_owner_member_overlap(package_inventory, tmp_path):
    """Package replacement is not blocked by another owner's same-named export."""
    original = tmp_path / "original_cross_kind"
    (original / "functions").mkdir(parents=True)
    (original / "functions" / "original.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(original, package_id="vendor.crossreplace", contents={"functions": "functions"})
    packages.install_package_directory(original)

    owner = tmp_path / "active_cross_constructor"
    (owner / "systems" / "test").mkdir(parents=True)
    _write_manifest(owner, package_id="vendor.crossowner", contents={"systems": "systems"}, python=True)
    _write_v2_system(owner / "systems" / "test", "cross_marker")
    packages.install_package_directory(owner)

    replacement = tmp_path / "replacement_cross_kind"
    (replacement / "functions").mkdir(parents=True)
    (replacement / "functions" / "cross_marker.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_manifest(replacement, package_id="vendor.crossreplace", contents={"functions": "functions"}, version="2.0.0")
    packages.install_package_directory(replacement, replace=True)

    state_record = packages.load_package_state()["packages"]["vendor.crossreplace"]
    assert state_record["installed_version"] == "2.0.0"
    assert {"vendor.crossowner", "vendor.crossreplace"} <= set(packages.load_package_state()["packages"])


def test_malformed_active_system_record_is_invalid_diagnostic_not_global_registry_failure(package_inventory, tmp_path):
    source = tmp_path / "bad_sys_pkg"
    (source / "systems" / "bad").mkdir(parents=True)
    _write_manifest(source, package_id="vendor.bad", contents={"systems": "systems"}, python=True)
    (source / "systems" / "bad" / "system.py").write_text(
        "CONSTRUCTORS = ['bad_call']\n",
        encoding="utf-8",
    )

    # Simulate a corrupt or pre-fix state record that points at an invalid installed system package.
    active_root = packages.installed_dir() / "vendor.bad" / "install_bad"
    import shutil

    shutil.copytree(source, active_root)
    state = packages.load_package_state()
    state["packages"]["vendor.bad"] = {
        "installed_path": "installed/vendor.bad/install_bad",
        "installed_version": "1.0.0",
        "allow_python": True,
        "origin": "user",
    }
    packages.save_package_state(state)

    diagnostics = packages.active_package_manifests(include_invalid=True)
    assert any(
        getattr(item, "package_id", None) == "vendor.bad" and "unsupported Extension API v1 system.py" in getattr(item, "message", "")
        for item in diagnostics
    )


def test_state_uses_origin_not_provenance(package_inventory, tmp_path):
    source = tmp_path / "source"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.origin")

    packages.install_package_directory(source, origin="user")
    record = packages.load_package_state()["packages"]["vendor.origin"]

    assert record["origin"] == "user"
    assert "provenance" not in record


def test_python_package_remains_active_with_legacy_false_grant(package_inventory, tmp_path):
    """Ignored permission metadata cannot turn an installed package into a diagnostic."""
    source = tmp_path / "source"
    (source / "functions" / "demo").mkdir(parents=True)
    (source / "functions" / "demo" / "source.nf").write_text("output(value=1)\n")
    (source / "functions" / "demo" / "function.py").write_text("X = 1\n")
    _write_manifest(source, package_id="vendor.pyblocked", contents={"functions": "functions"}, python=True)
    manifest = packages.install_package_directory(source)
    state = packages.load_package_state()
    state["packages"][manifest.package_id]["allow_python"] = False
    packages.state_path().write_text(json.dumps(state))
    assert "vendor.pyblocked" in {m.package_id for m in packages.active_package_manifests()}
    assert all(not isinstance(item, packages.PackageDiagnostic) for item in packages.active_package_records(include_invalid=True))


def test_inventory_does_not_auto_install_packages(tmp_path):
    packages.set_packages_dir_for_tests(tmp_path / "empty")

    assert packages.active_package_manifests() == []
    assert packages.load_package_state()["packages"] == {}


def test_local_catalog_adapter_uses_build_local_transaction_cache(monkeypatch, tmp_path):
    """Unified MODULE_DEF materialization reuses a transaction cache and reports dependencies."""
    from NodeForge.core.compiler_identities import ModuleId, GroupCompilationIdentity, module_definition_function_id
    from NodeForge.semantic.function_instances import function_materialization_owner_scope, FUNCTION_COMPILATION_FINGERPRINT_PROP
    from NodeForge.blender.function_materializer import FunctionMaterializer, FunctionMaterializationContext
    from NodeForge.semantic.source_modules import parse_source_module
    from NodeForge.semantic.source_callable_session import SourceCallableSession
    from NodeForge.semantic.builtin_registry import BUILTIN_NAMES
    from NodeForge.semantic.call_resolution import CallableEnvironment
    from NodeForge.semantic.ir import IRFunctionMaterialization, IRFunctionMaterializationMode

    class Group(dict):
        def __init__(self, name):
            super().__init__()
            self.name, self.bl_idname = name, 'GeometryNodeTree'
            self.interface = types.SimpleNamespace(items_tree=[])

    class Frame:
        def __init__(self):
            self.dependencies = []
        def record_dependency(self, materialization, fingerprint):
            self.dependencies.append((materialization, fingerprint))

    groups = []
    fake_bpy = types.SimpleNamespace(data=types.SimpleNamespace(node_groups=groups),
                                     app=types.SimpleNamespace(driver_namespace={}))
    monkeypatch.setitem(sys.modules, 'bpy', fake_bpy)
    from NodeForge.semantic.source_environment import ResolvedCatalog
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    environment = ResolvedEnvironment({key: ResolvedCatalog(key, {})
                                       for key in ('functions', 'examples', 'local')})
    source = 'def demo(value: Float) -> Float:\n    return value\n'
    module = ModuleId('LOCAL', str(tmp_path / 'demo.nf'))
    snapshot = parse_source_module(source, module)
    fid = module_definition_function_id(snapshot.definition_ref('demo'), '[]')
    materialization = IRFunctionMaterialization(fid, IRFunctionMaterializationMode.SHARED)
    owner = function_materialization_owner_scope(materialization)
    identity = GroupCompilationIdentity(None, owner, fid.stable_key(), fid.stable_key())
    session = SourceCallableSession(resolved_environment=environment)
    semantics = CallableEnvironment(frozenset(BUILTIN_NAMES), dict(snapshot.definitions), {},
        local_definition_refs={'demo': snapshot.definition_ref('demo')})
    prepared = session.prepare_definition(function_id=fid, identity=identity, fn=snapshot.definitions['demo'],
        callable_environment=semantics, compile_time_values={},
        helper_namespace='demo', source_module=snapshot)
    backend = _FakeGroupBackend(lambda source, name, **kwargs: Group(name))
    def publication(request, *, finalize_before_commit=None):
        group = Group(request.name)
        group[FUNCTION_COMPILATION_FINGERPRINT_PROP] = 'fingerprint-module'
        groups.append(group)
        finalize_before_commit(group)
        backend.requests.append(request)
        return group
    monkeypatch.setattr(backend, 'create_or_update', publication)
    frame = Frame()
    context = FunctionMaterializationContext({}, object(), types.SimpleNamespace(current=frame), session)
    materializer = FunctionMaterializer(group_backend=backend)
    first = materializer.materialize_module(prepared, materialization, context)
    second = materializer.materialize_module(prepared, materialization, context)
    assert first.group is second.group
    assert first.instance_key == second.instance_key == ''
    assert len(backend.requests) == 1
    assert context.function_group_cache[('module-def', fid, 'SHARED')] is first.group
    assert backend.requests[0].function_group_transaction is context.function_group_transaction
    assert backend.requests[0].function_compilation_trace is context.function_compilation_trace
    assert backend.requests[0].function_compilation_inputs['kind'] == 'module-def'
    assert frame.dependencies == [(materialization, 'fingerprint-module')] * 2


def test_functions_catalog_keeps_duplicate_member_rows_owner_qualified(monkeypatch, tmp_path):
    """Functions records retain owner identity instead of collapsing duplicate public names."""
    from NodeForge.environment import catalog

    def record(package_id: str, name: str) -> LibraryEntryRecord:
        path = tmp_path / f"{package_id.replace('.', '_')}_{name}.nf"
        path.write_text("output(value=1)\n", encoding="utf-8")
        return LibraryEntryRecord(
            namespace="functions", name=name, kind="source", path=path, source_path=path,
            package_id=package_id, package_name=package_id, package_version="1.0.0",
        )

    records = (record("vendor.a", "foo"), record("vendor.b", "foo"), record("nodeforge.lsystem", "points"))
    assert [(item.name, item.package_id) for item in records] == [
        ("foo", "vendor.a"), ("foo", "vendor.b"), ("points", "nodeforge.lsystem")
    ]
    with pytest.raises(CompileError, match="Duplicate functions library entry 'foo'"):
        catalog.unique_records_from_candidates("functions", records)


def test_package_function_reload_uses_persisted_owner_and_never_substitutes_same_name(monkeypatch, tmp_path):
    """Reload resolves stored package ownership before member text and fails closed when that owner disappears."""
    fake_bpy = types.SimpleNamespace(
        data=types.SimpleNamespace(node_groups=[]),
        app=types.SimpleNamespace(driver_namespace={}),
    )
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    import NodeForge.blender.library_groups as library_groups
    from NodeForge.environment.resolved_environment import ResolvedEnvironment
    from NodeForge.semantic.source_environment import PackageCallableExport, ResolvedCatalog, ResolvedPackageNamespace
    library_groups = importlib.reload(library_groups)

    def record(package_id: str, name: str) -> LibraryEntryRecord:
        """Create one reloadable owner-specific source record."""
        path = tmp_path / f"{package_id.replace('.', '_')}_{name}.nf"
        path.write_text("output(value=1)\n", encoding="utf-8")
        return LibraryEntryRecord(
            namespace="functions",
            name=name,
            kind="source",
            path=path,
            source_path=path,
            package_id=package_id,
            package_name=package_id,
            package_version="1.0.0",
        )

    def environment_for_records(*records: LibraryEntryRecord) -> ResolvedEnvironment:
        """Select concrete package exports through the current resolved-environment contract."""
        namespaces = {
            entry.package_id: ResolvedPackageNamespace(
                entry.package_id, entry.package_id.rsplit(".", 1)[-1], entry.package_name, entry.package_version,
                {entry.name: PackageCallableExport(entry.package_id, entry.name, record=entry)},
            )
            for entry in records
        }
        return ResolvedEnvironment(
            {namespace: ResolvedCatalog(namespace, {}) for namespace in ("functions", "examples", "local")},
            package_namespaces=namespaces,
        )

    owner_a = record("vendor.a", "foo")
    owner_b = record("vendor.b", "foo")
    environment = environment_for_records(owner_a, owner_b)
    group = {
        "nodeforge_library_namespace": "functions",
        "nodeforge_library_name": "foo",
        "nodeforge_package_id": "vendor.a",
    }
    assert library_groups.resolve_reloadable_library_entry(group, resolved_environment=environment) is owner_a

    environment = environment_for_records(owner_b)
    with pytest.raises(CompileError, match=r"Current source.*'foo'.*vendor\.a.*unavailable"):
        library_groups.resolve_reloadable_library_entry(group, resolved_environment=environment)

    core_spelled = record("nodeforge.lsystem", "points")
    environment = environment_for_records(core_spelled)
    points_group = {
        "nodeforge_library_namespace": "functions",
        "nodeforge_library_name": "points",
        "nodeforge_package_id": "nodeforge.lsystem",
    }
    assert library_groups.resolve_reloadable_library_entry(points_group, resolved_environment=environment) is core_spelled


def test_invalid_package_enrichment_failure_preserves_primary_diagnostic(package_inventory, monkeypatch, caplog):
    """Secondary manifest failure keeps the primary activation message and state details."""
    import logging

    error = RuntimeError('secondary manifest sentinel')

    def unreadable_manifest(*args, **kwargs):
        """Fail only while enriching the already invalid package record."""
        raise error

    monkeypatch.setattr(packages, 'validate_package_root', unreadable_manifest)
    record = {'installed_path': 'installed/vendor.broken/install_test',
              'installed_version': '1.2.3', 'origin': 'user'}
    with caplog.at_level(logging.DEBUG, logger=packages.__name__):
        result = packages._package_diagnostic_from_state('vendor.broken', record, 'primary activation failure')
    assert result.package_id == result.name == 'vendor.broken'
    assert result.message == 'primary activation failure'
    assert result.version == '1.2.3' and result.origin == 'user'
    assert result.path == record['installed_path']
    logged, = caplog.records
    assert logged.levelno == logging.DEBUG
    assert 'vendor.broken' in logged.getMessage() and record['installed_path'] in logged.getMessage()
    assert logged.exc_info[1] is error
