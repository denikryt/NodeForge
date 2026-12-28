"""Unit coverage for Package inventory package inventory contracts."""

from __future__ import annotations

import importlib
import json
import sys
import types
import zipfile
from pathlib import Path

import pytest

from NodeForge.environment import packages
from NodeForge.core.errors import CompileError
from NodeForge.core.source_catalog import LibraryEntryRecord


@pytest.fixture(autouse=True)
def package_inventory(tmp_path):
    """Use an isolated inventory with packages installed explicitly by the test setup."""
    packages.set_packages_dir_for_tests(tmp_path)
    yield tmp_path
    packages.set_packages_dir_for_tests(None)



class _FakeGroupBackend:
    """Exercise library adapters through the prepared-only group-backend contract."""

    def __init__(self, callback):
        self._callback = callback
        self._resolved_environment = None
        self.requests = []

    def _environment(self):
        """Return one minimal immutable environment for source-only adapter fixtures."""
        if self._resolved_environment is None:
            from NodeForge.semantic.source_environment import ResolvedCatalog
            from NodeForge.environment.resolved_environment import ResolvedEnvironment
            self._resolved_environment = ResolvedEnvironment(
                {
                    "functions": ResolvedCatalog("functions", {}),
                    "examples": ResolvedCatalog("examples", {}),
                    "local": ResolvedCatalog("local", {}),
                }
            )
        return self._resolved_environment

    def new_source_callable_session(self):
        """Return one root-attempt semantic source-call session."""
        from NodeForge.semantic.source_callable_session import SourceCallableSession
        return SourceCallableSession(resolved_environment=self._environment())

    def prepare_source_compilation(
        self, source, *, compilation_identity, source_callable_session=None, **kwargs
    ):
        """Prepare source semantics before the fake physical callback is invoked."""
        from NodeForge.semantic.group import analyze_group_source
        session = source_callable_session or self.new_source_callable_session()
        return analyze_group_source(
            source,
            compilation_identity=compilation_identity,
            resolved_environment=self._environment(),
            helper_namespace=kwargs.get("helper_namespace") or "NodeForge Group",
            source_callable_session=session,
        )

    def create_or_update(self, request, *, finalize_before_commit=None):
        self.requests.append(request)
        kwargs = {}
        if request.existing_group is not None:
            kwargs["existing_group"] = request.existing_group
        if request.function_group_cache is not None:
            kwargs["function_group_cache"] = request.function_group_cache
        if request.function_group_transaction is not None:
            kwargs["function_group_transaction"] = request.function_group_transaction
        if request.function_compilation_trace is not None:
            kwargs["function_compilation_trace"] = request.function_compilation_trace
        if request.function_compilation_inputs is not None:
            kwargs["function_compilation_inputs"] = request.function_compilation_inputs
        if request.function_instance_key is not None:
            kwargs["function_instance_key"] = request.function_instance_key
        if request.preserve_if_equivalent:
            kwargs["preserve_if_equivalent"] = True
        group = self._callback(request.prepared_compilation.source, request.name, **kwargs)
        if not hasattr(group, "interface"):
            group.interface = types.SimpleNamespace(items_tree=[])
        if finalize_before_commit is not None:
            finalize_before_commit(group)
        return group

    def compile_group_callback(self, source, name="NodeForge Group", **kwargs):
        """Provide the package-facing callback while keeping source out of physical publication."""
        from NodeForge.blender.group_backend import BlenderGroupBuildRequest
        from NodeForge.core.compiler_identities import GroupCompilationIdentity
        existing_group = kwargs.pop("existing_group", None)
        preserve = bool(kwargs.pop("preserve_if_equivalent", False))
        source_callable_session = kwargs.pop("source_callable_session", None)
        owner = f"FAKE/{name}"
        prepared = self.prepare_source_compilation(
            source,
            compilation_identity=GroupCompilationIdentity(None, owner, owner, owner),
            helper_namespace=name,
            source_callable_session=source_callable_session,
        )
        request = BlenderGroupBuildRequest(
            prepared_compilation=prepared,
            name=name,
            existing_group=existing_group,
            helper_namespace=name,
            function_group_cache=kwargs.pop("function_group_cache", None),
            function_group_transaction=(
                kwargs.pop("function_group_transaction", None)
                or kwargs.pop("local_helper_transaction", None)
            ),
            function_compilation_trace=kwargs.pop("function_compilation_trace", None),
            function_compilation_inputs=kwargs.pop("function_compilation_inputs", None),
            function_instance_key=kwargs.pop("function_instance_key", None),
            source_callable_session=source_callable_session,
            preserve_if_equivalent=preserve,
        )
        assert not kwargs
        return self.create_or_update(request)

def _write_manifest(
    root: Path,
    package_id="vendor.demo",
    *,
    contents=None,
    python=False,
    version="1.0.0",
    nodeforge_min_version="0.49.47",
    nodeforge_max_version=None,
    import_name=None,
):
    if contents is None:
        contents = {"functions": "functions"}
    root.mkdir(parents=True, exist_ok=True)
    (root / "nodeforge_package.json").write_text(
        json.dumps(
            {
                **({"import_name": import_name} if import_name is not None else {}),
                "schema_version": 1,
                "id": package_id,
                "name": package_id,
                "version": version,
                "author": "Tester",
                "description": "Test package",
                "nodeforge_min_version": nodeforge_min_version,
                "nodeforge_max_version": nodeforge_max_version,
                "contents": contents,
                "permissions": {"python": python},
            }
        ),
        encoding="utf-8",
    )




def _write_v2_system(system_root: Path, public_name: str) -> None:
    """Write one minimal backend-only Extension API v2 system owner fixture."""
    system_root.mkdir(parents=True, exist_ok=True)
    (system_root / "interface.py").write_text(
        "from NodeForge import Float, EvaluationMode\n"
        "from typing import Annotated\n"
        "EXTENSION_API = 2\n"
        f"EXTENSIONS = {{{public_name!r}: '.backend:{public_name}'}}\n"
        f"def {public_name}(value: Annotated[Float, EvaluationMode.RUNTIME_ONLY]) -> Float: ...\n",
        encoding="utf-8",
    )
    (system_root / "backend.py").write_text(
        f"def {public_name}(context, value):\n    return value\n",
        encoding="utf-8",
    )

@pytest.mark.parametrize("repository_url", [None, "https://github.com/denikryt/nodeforge.math"])
def test_optional_repository_url_is_preserved_on_install_and_reload(package_inventory, tmp_path, repository_url):
    """Repository metadata is optional and does not affect ordinary package activation."""
    source = tmp_path / "vendor.metadata"
    (source / "functions").mkdir(parents=True)
    _write_manifest(source, package_id="vendor.metadata")
    manifest_path = source / "nodeforge_package.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if repository_url is not None:
        raw["repository_url"] = repository_url
        manifest_path.write_text(json.dumps(raw), encoding="utf-8")

    assert packages.validate_package_root(source).repository_url == repository_url
    packages.install_package_directory(source)
    installed = next(m for m in packages.active_package_manifests() if m.package_id == "vendor.metadata")
    assert installed.repository_url == repository_url
    assert "repository_url" not in packages.load_package_state()["packages"]["vendor.metadata"]


@pytest.mark.parametrize("repository_url", ["", "../repo", "file:///tmp/repo", "javascript:alert(1)", "https://", 123, ["https://github.com"]])
def test_invalid_repository_url_is_rejected_before_install(package_inventory, tmp_path, repository_url):
    """An invalid optional link cannot enter a validated package manifest."""
    source = tmp_path / "vendor.invalid_url"
    (source / "functions").mkdir(parents=True)
    _write_manifest(source, package_id="vendor.invalid_url")
    manifest_path = source / "nodeforge_package.json"
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    raw["repository_url"] = repository_url
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")
    with pytest.raises(packages.PackageError, match="repository_url") as caught:
        packages.install_package_directory(source)
    assert type(caught.value) is packages.PackageError
    assert packages.load_package_state()["packages"] == {}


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
@pytest.mark.parametrize("replace", [False, True])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_package_cleanup_preserves_committed_state_and_reports_failures(
    tmp_path, monkeypatch, caplog, replace, cleanup_fails,
):
    """Uninstall/replacement commits independently of removal of old package files."""
    source = tmp_path / "cleanup_source"
    functions = source / "functions"
    functions.mkdir(parents=True)
    (functions / "locked.nf").write_text("def locked(x: Float):\n    return x\n", encoding="utf-8")
    (functions / "clean.nf").write_text("def clean(x: Float):\n    return x\n", encoding="utf-8")
    package_id = "vendor.cleanup"
    _write_manifest(source, package_id=package_id)
    old = packages.install_package_directory(source).root
    locked = old / "functions" / "locked.nf"
    real_unlink = packages.os.unlink

    def fail_unlink(path, *args, **kwargs):
        """Simulate a filesystem refusal to remove one owned package file."""
        if Path(path).name == locked.name:
            raise PermissionError("injected package cleanup failure")
        return real_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        if cleanup_fails:
            patch.setattr(packages.os, "unlink", fail_unlink)
        if replace:
            _write_manifest(source, package_id=package_id, version="2.0.0")
            new = packages.install_package_directory(source, replace=True).root
        else:
            packages.uninstall_package(package_id)

    active = packages.load_package_state()["packages"]
    if replace:
        assert active[package_id]["installed_version"] == "2.0.0"
        assert new != old and (new / "functions" / "locked.nf").is_file()
    else:
        assert package_id not in active
    assert (functions / "locked.nf").is_file()
    if cleanup_fails:
        assert locked.is_file()
        assert not (old / "functions" / "clean.nf").exists()
        assert str(locked) in caplog.text and "injected package cleanup failure" in caplog.text
    else:
        assert not old.exists()


def test_uninstall_validates_state_pointer_before_deleting_files(package_inventory, tmp_path):
    source_a = tmp_path / "source_a"
    (source_a / "functions").mkdir(parents=True)
    (source_a / "functions" / "a.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source_a, package_id="vendor.a")
    packages.install_package_directory(source_a)

    source_b = tmp_path / "source_b"
    (source_b / "functions").mkdir(parents=True)
    (source_b / "functions" / "b.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_manifest(source_b, package_id="vendor.b")
    packages.install_package_directory(source_b)

    state = packages.load_package_state()
    b_path = state["packages"]["vendor.b"]["installed_path"]
    b_dir = packages.packages_dir() / b_path
    state["packages"]["vendor.a"]["installed_path"] = b_path
    packages.save_package_state(state)

    packages.uninstall_package("vendor.a")

    after = packages.load_package_state()
    assert "vendor.a" not in after["packages"]
    assert "vendor.b" in after["packages"]
    assert b_dir.exists()


def test_replace_skips_cleanup_when_old_pointer_is_invalid(package_inventory, tmp_path, caplog):
    source_old = tmp_path / "source_old"
    (source_old / "functions").mkdir(parents=True)
    (source_old / "functions" / "old.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source_old, package_id="vendor.replace")
    packages.install_package_directory(source_old)

    source_b = tmp_path / "source_b"
    (source_b / "functions").mkdir(parents=True)
    (source_b / "functions" / "b.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_manifest(source_b, package_id="vendor.b")
    packages.install_package_directory(source_b)

    state = packages.load_package_state()
    b_path = state["packages"]["vendor.b"]["installed_path"]
    b_dir = packages.packages_dir() / b_path
    state["packages"]["vendor.replace"]["installed_path"] = b_path
    packages.save_package_state(state)

    replacement = tmp_path / "replacement"
    (replacement / "functions").mkdir(parents=True)
    (replacement / "functions" / "new.nf").write_text("output(value=3)\n", encoding="utf-8")
    _write_manifest(replacement, package_id="vendor.replace", version="2.0.0")

    packages.install_package_directory(replacement, replace=True)

    after = packages.load_package_state()
    assert after["packages"]["vendor.replace"]["installed_version"] == "2.0.0"
    assert after["packages"]["vendor.replace"]["installed_path"] != b_path
    assert b_dir.exists()
    assert "vendor.b" in after["packages"]
    assert "vendor.replace" in caplog.text and "installed_path" in caplog.text


def test_install_rechecks_duplicate_package_id_at_final_commit(package_inventory, tmp_path, monkeypatch):
    candidate = tmp_path / "candidate_race"
    (candidate / "functions").mkdir(parents=True)
    (candidate / "functions" / "candidate.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(candidate, package_id="vendor.race")

    concurrent = tmp_path / "concurrent_race"
    (concurrent / "functions").mkdir(parents=True)
    (concurrent / "functions" / "concurrent.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_manifest(concurrent, package_id="vendor.race")

    real_install = packages._install_validated_directory
    concurrent_record = {}

    def install_and_interleave(source_dir, manifest, *, origin):
        record = real_install(source_dir, manifest, origin=origin)
        if manifest.package_id == "vendor.race" and not concurrent_record:
            other_manifest = packages.validate_package_root(concurrent, origin="user")
            other_record = real_install(concurrent, other_manifest, origin="user")
            state = packages.load_package_state()
            state.setdefault("packages", {})["vendor.race"] = other_record
            packages.save_package_state(state)
            concurrent_record.update(other_record)
        return record

    monkeypatch.setattr(packages, "_install_validated_directory", install_and_interleave)

    with pytest.raises(packages.PackageError, match="already installed"):
        packages.install_package_directory(candidate)

    state_record = packages.load_package_state()["packages"]["vendor.race"]
    assert state_record["installed_path"] == concurrent_record["installed_path"]
    installed_roots = sorted((packages.installed_dir() / "vendor.race").iterdir())
    assert installed_roots == [packages.packages_dir() / concurrent_record["installed_path"]]


def test_state_installed_path_is_validated_as_untrusted(package_inventory):
    state = packages.load_package_state()
    state["packages"]["vendor.demo"] = {
        "installed_path": "../outside",
        "installed_version": "1.0.0",
        "allow_python": False,
        "origin": "user",
    }
    packages.save_package_state(state)

    ids = {m.package_id for m in packages.active_package_manifests()}
    diagnostics = packages.active_package_manifests(include_invalid=True)

    assert "vendor.demo" not in ids
    assert any(getattr(item, "package_id", None) == "vendor.demo" for item in diagnostics)


def test_current_python_requirement_is_recomputed_on_load(package_inventory, tmp_path):
    source = tmp_path / "source"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source)
    manifest = packages.install_package_directory(source)
    active_root = next(m.root for m in packages.active_package_manifests() if m.package_id == manifest.package_id)
    (active_root / "functions" / "demo" ).mkdir()
    (active_root / "functions" / "demo" / "function.py").write_text("X = 1\n", encoding="utf-8")

    # A same-stem module and directory are separate valid physical owners.
    assert manifest.package_id in {m.package_id for m in packages.active_package_manifests()}


def test_manifest_version_bounds_are_enforced_before_commit(package_inventory, tmp_path):
    source = tmp_path / "future"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.future", nodeforge_min_version="999.0.0")

    with pytest.raises(packages.PackageError, match="requires NodeForge"):
        packages.install_package_directory(source)

    assert "vendor.future" not in packages.load_package_state()["packages"]


def test_expired_max_version_is_advisory_for_zip_install(package_inventory, tmp_path):
    source = tmp_path / "expired" / "vendor.expired"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.expired", nodeforge_max_version="0.1.0")
    archive = tmp_path / "expired.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in source.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(source.parent).as_posix())

    manifest = packages.install_package_zip(archive)
    assert manifest.package_id == 'vendor.expired'
    assert 'Compatibility is not guaranteed' in packages.package_compatibility_warning(manifest)
    assert 'vendor.expired' in packages.load_package_state()['packages']


def test_malformed_manifest_versions_are_rejected(package_inventory, tmp_path):
    source = tmp_path / "bad_version"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.badversion", version="1.beta.0")

    with pytest.raises(packages.PackageError, match="version"):
        packages.install_package_directory(source)








def test_zip_rejects_multiple_manifest_candidates(package_inventory, tmp_path):
    archive = tmp_path / "multiple_manifests.zip"
    root_manifest = {
        "schema_version": 1,
        "id": "vendor.root",
        "name": "vendor.root",
        "version": "1.0.0",
        "author": "Tester",
        "description": "Root package",
        "nodeforge_min_version": "0.49.47",
        "nodeforge_max_version": None,
        "contents": {"functions": "functions"},
        "permissions": {"python": False},
    }
    nested_manifest = dict(root_manifest, id="vendor.other", name="vendor.other")
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("nodeforge_package.json", json.dumps(root_manifest))
        zf.writestr("functions/root.nf", "output(value=1)\n")
        zf.writestr("vendor.other/nodeforge_package.json", json.dumps(nested_manifest))
        zf.writestr("vendor.other/functions/other.nf", "output(value=2)\n")

    with pytest.raises(packages.PackageError, match="exactly one"):
        packages.install_package_zip(archive)

    assert "vendor.root" not in packages.load_package_state()["packages"]


def test_zip_rejects_deep_manifest_candidate(package_inventory, tmp_path):
    archive = tmp_path / "deep_manifest.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("a/b/nodeforge_package.json", "{}")
        zf.writestr("a/b/functions/demo.nf", "output(value=1)\n")

    with pytest.raises(packages.PackageError, match="root or one top-level directory"):
        packages.install_package_zip(archive)


def test_package_id_regex_matches_manifest_contract(package_inventory, tmp_path):
    valid = tmp_path / "valid_3d"
    (valid / "functions").mkdir(parents=True)
    (valid / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(valid, package_id="vendor.3d", import_name="pkg3d")
    manifest = packages.install_package_directory(valid)
    assert manifest.package_id == "vendor.3d"

    invalid = tmp_path / "invalid_underscore"
    (invalid / "functions").mkdir(parents=True)
    (invalid / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(invalid, package_id="ven_dor.foo")
    with pytest.raises(packages.PackageError, match="Package id"):
        packages.install_package_directory(invalid)


def test_package_id_allows_underscore_after_dot(package_inventory, tmp_path):
    for index, package_id in enumerate(("vendor._tools", "vendor.tools_extra")):
        source = tmp_path / package_id.replace(".", "_")
        (source / "functions").mkdir(parents=True)
        (source / "functions" / f"demo_{index}.nf").write_text("output(value=1)\n", encoding="utf-8")
        _write_manifest(source, package_id=package_id, import_name=f"tools_{index}")
        manifest = packages.install_package_directory(source)
        assert manifest.package_id == package_id


def test_package_import_name_explicit_and_default_are_manifest_owned(package_inventory, tmp_path):
    """Import spelling is validated manifest metadata and defaults to the final package-id segment."""
    explicit = tmp_path / "explicit_import"
    (explicit / "functions").mkdir(parents=True)
    (explicit / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(explicit, package_id="vendor.explicit", import_name="tools")
    assert packages.install_package_directory(explicit).import_name == "tools"

    defaulted = tmp_path / "default_import"
    (defaulted / "functions").mkdir(parents=True)
    (defaulted / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(defaulted, package_id="vendor.defaulted")
    assert packages.install_package_directory(defaulted).import_name == "defaulted"


@pytest.mark.parametrize("import_name", ["class", "_private", "not-valid"])
def test_package_import_name_rejects_non_public_source_identifiers(package_inventory, tmp_path, import_name):
    """Keyword/private/non-identifier spellings never enter the package source namespace."""
    source = tmp_path / import_name.replace("-", "_")
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source, package_id=f"vendor.bad{len(import_name)}", import_name=import_name)
    with pytest.raises(packages.PackageError, match="import_name"):
        packages.install_package_directory(source)


def test_package_import_names_are_unique_across_active_owners(package_inventory, tmp_path):
    """Two canonical owners cannot publish the same source package import spelling."""
    for package_id in ("vendor.first", "vendor.second"):
        source = tmp_path / package_id.replace(".", "_")
        (source / "functions").mkdir(parents=True)
        (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
        _write_manifest(source, package_id=package_id, import_name="shared")
        if package_id.endswith("first"):
            packages.install_package_directory(source)
        else:
            with pytest.raises(packages.PackageError, match=r"Package import name 'shared'.*vendor\.first"):
                packages.install_package_directory(source)


def test_package_replace_rechecks_import_name_collision_before_commit(package_inventory, tmp_path):
    """Replacing one owner cannot steal another active owner's import spelling."""
    first = tmp_path / "first"
    (first / "functions").mkdir(parents=True)
    (first / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(first, package_id="vendor.first", import_name="shared")
    packages.install_package_directory(first)

    second = tmp_path / "second"
    (second / "functions").mkdir(parents=True)
    (second / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(second, package_id="vendor.second", import_name="second", version="1.0.0")
    packages.install_package_directory(second)

    replacement = tmp_path / "second_v2"
    (replacement / "functions").mkdir(parents=True)
    (replacement / "functions" / "demo.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_manifest(replacement, package_id="vendor.second", import_name="shared", version="2.0.0")
    with pytest.raises(packages.PackageError, match=r"Package import name 'shared'.*vendor\.first"):
        packages.install_package_directory(replacement, replace=True)
    assert packages.load_package_state()["packages"]["vendor.second"]["installed_version"] == "1.0.0"

def test_zip_rejects_duplicate_casefold_destinations(package_inventory, tmp_path):
    archive = tmp_path / "demo.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("vendor.demo/nodeforge_package.json", "{}")
        zf.writestr("vendor.demo/functions/Foo.nf", "output(value=1)\n")
        zf.writestr("vendor.demo/functions/foo.nf", "output(value=1)\n")

    with pytest.raises(packages.PackageError, match="Duplicate zip destination"):
        packages.install_package_zip(archive)



def test_zip_rejects_unsafe_directory_entries(package_inventory, tmp_path):
    cases = [
        ("traversal", "../evil/", None),
        ("absolute", "/evil/", None),
        ("drive", "C:/evil/", None),
    ]
    for label, unsafe_name, attrs in cases:
        archive = tmp_path / f"{label}.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(unsafe_name, "")
            zf.writestr("vendor.safe/nodeforge_package.json", "{}")
            zf.writestr("vendor.safe/functions/demo.nf", "output(value=1)\n")

        with pytest.raises(packages.PackageError, match="Unsafe zip member path"):
            packages.install_package_zip(archive)


def test_zip_rejects_symlink_and_special_directory_entries(package_inventory, tmp_path):
    for label, mode in {"symlink_dir": 0o120777, "fifo_dir": 0o010666}.items():
        archive = tmp_path / f"{label}.zip"
        with zipfile.ZipFile(archive, "w") as zf:
            info = zipfile.ZipInfo("vendor.safe/unsafe/")
            info.external_attr = mode << 16
            zf.writestr(info, "")
            zf.writestr("vendor.safe/nodeforge_package.json", "{}")
            zf.writestr("vendor.safe/functions/demo.nf", "output(value=1)\n")

        with pytest.raises(packages.PackageError, match="Unsupported special file"):
            packages.install_package_zip(archive)




def test_zip_rejects_dot_and_empty_segments_in_member_paths(package_inventory, tmp_path):
    cases = [
        ("dot_manifest", "vendor.dotseg/./nodeforge_package.json", "vendor.dotseg/functions/demo.nf"),
        ("empty_manifest", "vendor.emptyseg//nodeforge_package.json", "vendor.emptyseg/functions/demo.nf"),
        ("dot_function", "vendor.dotfunc/nodeforge_package.json", "vendor.dotfunc/functions/./demo.nf"),
        ("empty_function", "vendor.emptyfunc/nodeforge_package.json", "vendor.emptyfunc/functions//demo.nf"),
    ]
    for label, manifest_name, function_name in cases:
        archive = tmp_path / f"{label}.zip"
        package_id = f"vendor.{label}"
        manifest = {
            "schema_version": 1,
            "id": package_id,
            "name": package_id,
            "version": "1.0.0",
            "author": "Tester",
            "description": "Test package",
            "nodeforge_min_version": "0.49.47",
            "nodeforge_max_version": None,
            "contents": {"functions": "functions"},
            "permissions": {"python": False},
        }
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(manifest_name, json.dumps(manifest))
            zf.writestr(function_name, "output(value=1)\n")

        with pytest.raises(packages.PackageError, match="Unsafe zip member path"):
            packages.install_package_zip(archive)

        assert package_id not in packages.load_package_state()["packages"]


def test_manifest_rejects_dot_and_empty_segments_in_content_roots(package_inventory, tmp_path):
    cases = [
        ({"functions": "functions/."}, "contents.functions"),
        ({"functions": "functions//sub"}, "contents.functions"),
        ({"systems": "systems/./x"}, "contents.systems"),
    ]
    for index, (contents, expected_field) in enumerate(cases):
        source = tmp_path / f"bad_manifest_path_{index}"
        for rel in contents.values():
            # Create the normalized directory so failure proves raw manifest validation, not missing path.
            normalized = Path(*[part for part in rel.split("/") if part not in {"", "."}])
            (source / normalized).mkdir(parents=True, exist_ok=True)
        _write_manifest(source, package_id=f"vendor.badpath{index}", contents=contents, python="systems" in contents)

        with pytest.raises(packages.PackageError, match=expected_field):
            packages.install_package_directory(source)

        assert f"vendor.badpath{index}" not in packages.load_package_state()["packages"]


def test_directory_install_accepts_module_and_directory_with_same_stem(package_inventory, tmp_path):
    source = tmp_path / "dupe_functions"
    (source / "functions" / "foo").mkdir(parents=True)
    (source / "functions" / "foo.nf").write_text("output(value=1)\n", encoding="utf-8")
    (source / "functions" / "foo" / "source.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.dupefunc")

    installed = packages.install_package_directory(source)
    assert installed.package_id == "vendor.dupefunc"
    from NodeForge.environment.package_function_index import scan_package_functions
    owners = scan_package_functions(installed.root / "functions")
    assert [(owner.canonical_owner, owner.kind) for owner in owners] == [
        ("foo", "script"), ("foo", "script"),
    ]


def test_zip_install_rejects_internal_duplicate_example_public_names(package_inventory, tmp_path):
    source = tmp_path / "zip_dupe" / "vendor.dupeexamples"
    (source / "examples" / "demo").mkdir(parents=True)
    (source / "examples" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    (source / "examples" / "demo" / "source.nf").write_text("output(value=2)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.dupeexamples", contents={"examples": "examples"})
    archive = tmp_path / "dupe_examples.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in source.rglob("*"):
            if path.is_file():
                zf.write(path, path.relative_to(source.parent).as_posix())

    with pytest.raises(packages.PackageError, match="Duplicate examples library entry"):
        packages.install_package_zip(archive)

    assert "vendor.dupeexamples" not in packages.load_package_state()["packages"]

def test_install_rejects_v1_system_owner_without_executing_module(package_inventory, tmp_path):
    source = tmp_path / "sys_pkg"
    system_root = source / "systems" / "test"
    system_root.mkdir(parents=True)
    _write_manifest(source, contents={"systems": "systems"}, python=True)
    sentinel = tmp_path / "v1_executed"
    (system_root / "system.py").write_text(
        f"from pathlib import Path\nPath({str(sentinel)!r}).write_text('executed')\n"
        "CONSTRUCTORS = ['test_marker']\n"
        "def load_handlers(): return {}\n",
        encoding="utf-8",
    )

    with pytest.raises(packages.PackageError, match="unsupported Extension API v1 system.py"):
        packages.install_package_directory(source)

    assert not sentinel.exists()

def test_install_rejects_v1_system_before_state_commit(package_inventory, tmp_path):
    source = tmp_path / "bad_sys_pkg"
    (source / "systems" / "bad").mkdir(parents=True)
    _write_manifest(source, package_id="vendor.bad", contents={"systems": "systems"}, python=True)
    (source / "systems" / "bad" / "system.py").write_text(
        "CONSTRUCTORS = ['bad_call']\n",
        encoding="utf-8",
    )

    with pytest.raises(packages.PackageError, match="unsupported Extension API v1 system.py"):
        packages.install_package_directory(source)

    assert "vendor.bad" not in packages.load_package_state()["packages"]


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


def test_uninstall_removes_invalid_record_without_deleting_untrusted_target(package_inventory, tmp_path, caplog):
    source = tmp_path / "invalid_source"
    (source / "functions").mkdir(parents=True)
    (source / "functions" / "demo.nf").write_text("output(value=1)\n", encoding="utf-8")
    _write_manifest(source, package_id="vendor.invalid")
    packages.install_package_directory(source)

    other = tmp_path / "must_survive"
    other.mkdir()
    marker = other / "marker.txt"
    marker.write_text("keep", encoding="utf-8")

    state = packages.load_package_state()
    state["packages"]["vendor.invalid"]["installed_path"] = "../must_survive"
    packages.save_package_state(state)

    packages.uninstall_package("vendor.invalid")

    assert "vendor.invalid" not in packages.load_package_state()["packages"]
    assert marker.read_text(encoding="utf-8") == "keep"
    assert "vendor.invalid" in caplog.text and "installed_path" in caplog.text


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
    from NodeForge.environment import catalog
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

    owner_a = record("vendor.a", "foo")
    owner_b = record("vendor.b", "foo")
    environment = types.SimpleNamespace(package_function_record=lambda package_id, name: owner_a if package_id == "vendor.a" else owner_b if package_id == "vendor.b" else None)
    group = {
        "nodeforge_library_namespace": "functions",
        "nodeforge_library_name": "foo",
        "nodeforge_package_id": "vendor.a",
    }
    assert library_groups.resolve_reloadable_library_entry(group, resolved_environment=environment) is owner_a

    environment = types.SimpleNamespace(package_function_record=lambda package_id, name: owner_b if package_id == "vendor.b" else None)
    with pytest.raises(CompileError, match=r"Current source.*'foo'.*vendor\.a.*unavailable"):
        library_groups.resolve_reloadable_library_entry(group, resolved_environment=environment)

    core_spelled = record("nodeforge.lsystem", "points")
    environment = types.SimpleNamespace(package_function_record=lambda package_id, name: core_spelled if package_id == "nodeforge.lsystem" else None)
    points_group = {
        "nodeforge_library_namespace": "functions",
        "nodeforge_library_name": "points",
        "nodeforge_package_id": "nodeforge.lsystem",
    }
    assert library_groups.resolve_reloadable_library_entry(points_group, resolved_environment=environment) is core_spelled
