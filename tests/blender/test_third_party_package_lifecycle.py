"""Blender integration coverage for third-party package lifecycle operations."""

from helpers import compile_root

from helpers import compile_group, expect_compile_error, has_package_function
from NodeForge.workflow import compiler
import bpy

import json
import tempfile
import zipfile
from pathlib import Path

from NodeForge.environment import packages


def _make_package(root: Path, *, version: str = "1.0.0", value: float = 1.0) -> None:
    functions = root / "functions"
    functions.mkdir(parents=True)
    (functions / "vendor_value.nf").write_text(
        f'def vendor_value(value: Float = {value}) -> Float:\n    return value\n',
        encoding="utf-8",
    )
    (root / "nodeforge_package.json").write_text(
        json.dumps({
            "schema_version": 1,
            "id": "vendor.lifecycle",
            "name": "Vendor Lifecycle",
            "version": version,
            "author": "Tests",
            "description": "Third-party lifecycle fixture",
            "nodeforge_min_version": "0.49.47",
            "nodeforge_max_version": None,
            "contents": {"functions": "functions"},
            "permissions": {"python": False},
        }),
        encoding="utf-8",
    )


def test_directory_zip_replace_uninstall_and_reinstall_lifecycle():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        inventory = tmp / "inventory"
        packages.set_packages_dir_for_tests(inventory)
        try:
            source_v1 = tmp / "source_v1"
            _make_package(source_v1, version="1.0.0", value=1.0)
            installed = packages.install_package_directory(source_v1)
            assert installed.package_id == "vendor.lifecycle"
            assert has_package_function("vendor_value")
            tree = bpy.data.node_groups.new("NFTest_vendor_lifecycle_directory", "GeometryNodeTree")
            tree = compile_root('from packages import lifecycle\nx = lifecycle.vendor_value(2.0)\n', tree).published_tree
            assert any(node.bl_idname == "GeometryNodeGroup" for node in tree.nodes)

            source_v2 = tmp / "source_v2"
            _make_package(source_v2, version="2.0.0", value=2.0)
            archive = tmp / "vendor.lifecycle.zip"
            with zipfile.ZipFile(archive, "w") as zf:
                for path in source_v2.rglob("*"):
                    if path.is_file():
                        zf.write(path, Path("vendor.lifecycle") / path.relative_to(source_v2))
            replaced = packages.install_package_zip(archive, replace=True)
            assert replaced.version == "2.0.0"
            assert packages.load_package_state()["packages"]["vendor.lifecycle"]["installed_version"] == "2.0.0"

            packages.uninstall_package("vendor.lifecycle")
            assert not has_package_function("vendor_value")
            expect_compile_error(
                'from packages import lifecycle\nx = lifecycle.vendor_value(2.0)\n',
                "NFTest_vendor_lifecycle_uninstalled",
            )

            packages.install_package_directory(source_v1)
            assert has_package_function("vendor_value")
        finally:
            packages.set_packages_dir_for_tests(None)
            packages.invalidate_caches()


def test_invalid_package_record_can_be_removed_without_deleting_other_files():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        inventory = tmp / "inventory"
        packages.set_packages_dir_for_tests(inventory)
        try:
            source = tmp / "source"
            _make_package(source)
            packages.install_package_directory(source)

            protected = tmp / "protected"
            protected.mkdir()
            marker = protected / "marker.txt"
            marker.write_text("keep", encoding="utf-8")

            state = packages.load_package_state()
            state["packages"]["vendor.lifecycle"]["installed_path"] = "../protected"
            packages.save_package_state(state)

            packages.uninstall_package("vendor.lifecycle")
            assert "vendor.lifecycle" not in packages.load_package_state()["packages"]
            assert marker.read_text(encoding="utf-8") == "keep"
        finally:
            packages.set_packages_dir_for_tests(None)
            packages.invalidate_caches()
