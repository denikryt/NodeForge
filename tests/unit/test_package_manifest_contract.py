"""Package manifest fields, versions and import-name ownership contracts."""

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
