"""Package install, replacement, cleanup and unsafe archive regression contracts."""

from __future__ import annotations
import json
import zipfile
from pathlib import Path
import pytest
from NodeForge.environment import packages
from package_inventory_fixture import (
    package_inventory as package_inventory,
    _write_manifest,
)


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
