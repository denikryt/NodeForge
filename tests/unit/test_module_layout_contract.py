"""Small filesystem contract for stable NodeForge ownership surfaces."""

from pathlib import Path

import pytest


PACKAGE_ROOT = Path(__file__).resolve().parents[2]

# Keep this list intentionally small. These are public/cross-phase anchors and package
# boundaries; internal implementation filenames are free to evolve inside each owner.
CANONICAL_OWNER_ANCHORS = (
    "mesh_compute/__init__.py",
    "blender/mesh_compute/__init__.py",
    "blender/mesh_compute/contracts.py",
    "blender/mesh_compute/runtime.py",
    "workflow/__init__.py",
    "workflow/compiler.py",
    "workflow/compile_workflow.py",
    "workflow/source_workflow.py",
    "workflow/root_update.py",
    "environment/__init__.py",
    "environment/catalog.py",
    "environment/local_sources.py",
    "core/__init__.py",
    "core/evaluation_modes.py",
    "core/source_catalog.py",
    "core/local_index.py",
    "core/version.py",
    "semantic/source_environment.py",
    "semantic/source_snapshots.py",
    "semantic/function_instances.py",
    "semantic/class_socket_contracts.py",
    "nf_types.py",
    "result_keys.py",
    "extensions/registry.py",
    "extensions/interface.py",
    "extension_api.py",
    "blender/extension_context.py",
    "extension_annotations.py",
    "extension_result_api.py",
    "extension_semantic_api.py",
    "semantic/__init__.py",
    "extensions/__init__.py",
    "core/extension_contracts.py",
    "core/extension_values.py",
    "semantic/extension_semantics.py",
    "blender/__init__.py",
)

# These namespaces were retired as ownership surfaces. Their return would reintroduce the
# ambiguous routing/layout removed by the ownership split, rather than merely rename an internal file.
RETIRED_OWNER_PATHS = (
    "mesh_compute.py",
    "blender/mesh_compute_runtime.py",
    "blender/mesh_compute_transports",
    "compiler.py",
    "blender/compile_workflow.py",
    "blender/source_workflow.py",
    "blender/root_update.py",
    "builtins",
    "systems",
    "extensions/contracts.py",
    "extensions/values.py",
    "extensions/semantics.py",
    "local_index.py",
    "packages.py",
    "local_sources.py",
    "local_runtime.py",
    "catalog.py",
    "package_function_index.py",
    "bundled_packages.py",
    "environment_resolution.py",
    "resolved_environment.py",
    "function_instances.py",
    "class_socket_contracts.py",
)


@pytest.mark.parametrize("relative_path", CANONICAL_OWNER_ANCHORS)
def test_canonical_owner_anchor_exists(relative_path: str):
    """Public/cross-phase anchors and the three internal owner packages remain available."""
    assert (PACKAGE_ROOT / relative_path).exists(), relative_path


@pytest.mark.parametrize("relative_path", RETIRED_OWNER_PATHS)
def test_retired_owner_namespace_is_absent(relative_path: str):
    """Historical mixed owner namespaces are not reintroduced as compatibility surfaces."""
    assert not (PACKAGE_ROOT / relative_path).exists(), relative_path
