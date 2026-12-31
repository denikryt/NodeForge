"""Regression checks for shared contract ownership and public type identity."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.core.value_defaults import canonicalize_group_input_default


def test_public_type_and_value_contracts_share_canonical_definitions():
    """Physical and semantic callers use the same public type and validation objects."""
    from NodeForge import EvaluationMode, nf_types, result_keys
    from NodeForge.core import evaluation_modes, nf_types as types, result_keys as keys
    from NodeForge.core import value_defaults
    from NodeForge.semantic import callable_contracts, compile_time, numeric_semantics

    assert nf_types.NFType is types.NFType
    assert nf_types.NUMERIC_NF_TYPES is types.NUMERIC_NF_TYPES
    assert nf_types.serialize_nf_type is types.serialize_nf_type
    assert nf_types.deserialize_nf_type is types.deserialize_nf_type
    assert result_keys.validate_named_result_key is keys.validate_named_result_key
    assert result_keys.is_exact_attribute_key is keys.is_exact_attribute_key
    assert EvaluationMode is evaluation_modes.EvaluationMode
    assert compile_time.ConstVector is value_defaults.ConstVector
    assert numeric_semantics.normalize_float_constant is value_defaults.normalize_float_constant
    assert callable_contracts.canonicalize_group_input_default is canonicalize_group_input_default


def test_core_imports_without_blender_or_numpy():
    """Import the relocated contracts in a fresh ordinary Python process."""
    root = Path(__file__).resolve().parents[2]
    code = """
import sys
from NodeForge.core import class_types, compiler_identities, errors, value_defaults
from NodeForge import nf_types
assert nf_types.NFType is value_defaults.NFType
assert 'bpy' not in sys.modules
assert 'numpy' not in sys.modules
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


def test_shared_default_normalization_preserves_binary32_and_carriers():
    """Detached defaults keep exact scalar and vector normalization."""
    assert canonicalize_group_input_default(NFType.FLOAT, 0.1) == 0.10000000149011612
    assert canonicalize_group_input_default(NFType.VECTOR, [1, 2, 3]) == (1.0, 2.0, 3.0)
    assert canonicalize_group_input_default(NFType.INT, -2147483648) == -2147483648


@pytest.mark.parametrize(
    ("typ", "value", "message"),
    [
        (NFType.INT, True, "signed 32-bit range"),
        (NFType.FLOAT, float("inf"), "finite and binary32-representable"),
        (NFType.COLOR, (1, 0, -1, 1), "component 2 must be finite and nonnegative"),
    ],
)
def test_shared_default_normalization_rejects_invalid_inputs(typ, value, message):
    """Relocated definitions retain the exact failure boundary."""
    with pytest.raises(CompileError, match=message):
        canonicalize_group_input_default(typ, value)


def test_public_extension_carriers_share_canonical_definitions():
    """Package annotations and resolver values use the same objects as the compiler."""
    from NodeForge import DynamicResults, Float, RuntimeRef
    from NodeForge import extension_result_api, extension_semantic_api
    from NodeForge.core import extension_contracts, extension_result_api as core_results
    from NodeForge.core import extension_semantic_api as core_semantic
    from NodeForge.semantic import call_resolution

    assert DynamicResults is extension_result_api.DynamicResults is core_results.DynamicResults
    assert RuntimeRef is extension_semantic_api.RuntimeRef is core_semantic.RuntimeRef
    assert extension_result_api.ResultStaticArg is core_results.ResultStaticArg
    assert extension_result_api.ResultRuntimeArg is core_results.ResultRuntimeArg
    assert Float.__nodeforge_nf_type__ is NFType.FLOAT
    assert call_resolution.ExtensionCallableId is extension_contracts.ExtensionCallableId


def test_public_extension_carriers_preserve_rejections():
    """The public re-exports preserve declaration and detached-value validation."""
    from NodeForge import DynamicResults, Float, RuntimeRef
    from NodeForge.extension_result_api import ResultStaticArg

    with pytest.raises(TypeError, match="annotation-only"):
        DynamicResults()
    with pytest.raises(TypeError, match="annotation markers"):
        Float()
    with pytest.raises(TypeError, match="RuntimeRef typ must be an NFType"):
        RuntimeRef(object(), "FLOAT")
    with pytest.raises(TypeError, match="detached immutable literal"):
        ResultStaticArg(NFType.VECTOR, [1.0, 2.0, 3.0])


def test_shared_extension_contracts_import_without_concrete_registry():
    """The shared contracts and semantic view need no physical or owner-session code."""
    root = Path(__file__).resolve().parents[2]
    code = """
import sys
from NodeForge.core import extension_contracts, extension_values
from NodeForge.semantic import extension_semantics, services
assert 'NodeForge.extensions.registry' not in sys.modules
assert 'bpy' not in sys.modules
assert services.ExtensionRegistryView.__bases__[0] is extension_values.NominalTypeRegistry
assert not hasattr(services.ExtensionRegistryView, 'invoke_implementation')
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


def test_canonical_version_matches_public_export_and_manifest():
    """Package compatibility and release metadata share the canonical version."""
    import tomllib
    from NodeForge import NODEFORGE_VERSION, bl_info
    from NodeForge.core.version import NODEFORGE_VERSION as canonical_version
    from NodeForge.environment.packages import _current_nodeforge_version

    root = Path(__file__).resolve().parents[2]
    manifest = tomllib.loads((root / "blender_manifest.toml").read_text())
    assert NODEFORGE_VERSION is canonical_version
    assert bl_info["version"] is canonical_version
    assert _current_nodeforge_version() == canonical_version
    assert manifest["version"] == ".".join(map(str, canonical_version))


def test_selected_text_snapshot_needs_no_blender_import():
    """The semantic selected-source flow works in a clean CPython process."""
    root = Path(__file__).resolve().parents[2]
    code = """
import sys
from NodeForge.core.compiler_identities import ModuleId, SourceDefinitionRef, module_definition_function_id
from NodeForge.core.errors import CompileError
from NodeForge.semantic.source_callable_session import SourceCallableSession
module = ModuleId('ROOT_TEXT', 'text:example')
selected = module_definition_function_id(SourceDefinitionRef(module, 'move'), '["FLOAT"]')
session = SourceCallableSession(resolved_environment=None)
try:
    session.snapshot_for_selected_definition(selected)
except CompileError as error:
    assert str(error) == ('Selected source has no unique live Text binding; '
                          'supply new source with its original module context')
else:
    raise AssertionError('Missing reader was accepted')
snapshot = session.snapshot_for_selected_definition(selected, reader=lambda module: 'def move():\\n    return 1\\n')
assert snapshot.module_id == module
assert 'bpy' not in sys.modules
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


@pytest.mark.parametrize(
    "module",
    ("root_candidate", "root_inputs", "root_outputs", "editor_history", "group_authority", "interface"),
)
def test_root_physical_helpers_do_not_import_orchestration(module):
    """Root admission and interface helpers stay below the publication workflow."""
    from test_module_boundaries import _build_import_graph

    graph = _build_import_graph(module_scope_only=False)
    dependencies = graph[f"NodeForge.blender.{module}"]
    assert dependencies.isdisjoint({"NodeForge.workflow.compiler", "NodeForge.workflow.root_update"})


def test_root_publication_does_not_import_compiler():
    """Physical publication uses shared authority checks without calling its owner."""
    from test_module_boundaries import _build_import_graph

    graph = _build_import_graph(module_scope_only=False)
    assert "NodeForge.workflow.compiler" not in graph["NodeForge.workflow.root_update"]


def test_workflow_imports_keep_package_initialization_and_minimal_bpy_contract():
    """Workflow loading keeps an inert package and needs only the existing bpy stand-in."""
    root = Path(__file__).resolve().parents[2]
    code = """
import importlib
import sys
from types import ModuleType, SimpleNamespace
import NodeForge.workflow
assert 'bpy' not in sys.modules
assert not any(name.startswith('NodeForge.workflow.') for name in sys.modules)
bpy = ModuleType('bpy')
bpy.app = SimpleNamespace(driver_namespace={})
bpy.data = SimpleNamespace(node_groups=[])
sys.modules['bpy'] = bpy
from NodeForge.workflow import compiler, compile_workflow, source_workflow, root_update
assert compiler.publish_prepared_root is root_update.publish_prepared_root
assert compile_workflow.compiler is compiler
assert source_workflow.ensure_source_text_context is compiler.ensure_source_text_context
assert compile_workflow.RootUpdateError is root_update.RootUpdateError
for name in ('NodeForge.compiler', 'NodeForge.blender.compile_workflow',
             'NodeForge.blender.source_workflow', 'NodeForge.blender.root_update'):
    assert importlib.util.find_spec(name) is None, name
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


@pytest.mark.parametrize("first_module", ("runtime", "transports.direct_mesh_update"))
def test_mesh_compute_imports_preserve_public_callable_and_shared_payload(first_module):
    """Cold imports preserve the decorator and one payload owner in either runtime order."""
    root = Path(__file__).resolve().parents[2]
    code = f"""
import importlib
import sys
from NodeForge import mesh_compute
api = importlib.import_module('NodeForge.mesh_compute')
assert callable(mesh_compute)
assert mesh_compute is api.mesh_compute
assert not any(name.startswith('NodeForge.blender') for name in sys.modules)
importlib.import_module('NodeForge.blender.mesh_compute.' + {first_module!r})
from NodeForge.blender.mesh_compute import contracts, runtime
from NodeForge.blender.mesh_compute.transports import direct_mesh_update
from NodeForge import mesh_compute as public_decorator
assert public_decorator is mesh_compute
assert runtime.EvaluatedMeshCompute is contracts.EvaluatedMeshCompute
assert direct_mesh_update.EvaluatedMeshCompute is contracts.EvaluatedMeshCompute
assert contracts.EvaluatedMeshCompute.__module__ == 'NodeForge.blender.mesh_compute.contracts'
assert runtime.direct_mesh_update is direct_mesh_update
assert runtime is importlib.import_module('NodeForge.blender.mesh_compute.runtime')
assert 'bpy' not in sys.modules
assert 'numpy' not in sys.modules
assert not any(name.startswith('NodeForge.workflow') for name in sys.modules)
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, "-c", code], cwd=root, env=env, check=True)


def test_mesh_compute_transport_depends_on_payload_without_runtime_cycle():
    """Transport validation shares the leaf payload without reaching runtime orchestration."""
    from test_module_boundaries import _build_import_graph, _find_path

    graph = _build_import_graph(module_scope_only=False)
    transport = "NodeForge.blender.mesh_compute.transports.direct_mesh_update"
    runtime = "NodeForge.blender.mesh_compute.runtime"
    assert "NodeForge.blender.mesh_compute.contracts" in graph[transport]
    assert _find_path(graph, transport, runtime) is None
    assert _find_path(graph, "NodeForge.mesh_compute", "NodeForge.blender") is None


@pytest.mark.parametrize("addon_name", ("NodeForge", "bl_ext.boundary_test.nodeforge"))
def test_public_backend_facade_keeps_identity_without_blender_or_numpy(addon_name, tmp_path):
    """Author imports share physical types under checkout and Blender extension namespaces."""
    root = Path(__file__).resolve().parents[2]
    (tmp_path / "interface.py").write_text(
        'from typing import Annotated\n'
        'from NodeForge import EvaluationMode, Float\n'
        'EXTENSION_API = 2\nEXTENSIONS = {"probe": ".backend:probe"}\n'
        'def probe(value: Annotated[Float, EvaluationMode.RUNTIME_ONLY]) -> Float:\n'
        '    """Declare one runtime value for the identity probe."""\n'
        '    ...\n',
        encoding="utf-8",
    )
    (tmp_path / "backend.py").write_text(
        'from NodeForge.extension_api import ExtensionBackendContext, ExtensionBackendValue, NFType\n'
        'def probe(context, value):\n'
        '    """Check the author-facing types and preserve the exact argument."""\n'
        '    assert isinstance(context, ExtensionBackendContext)\n'
        '    assert isinstance(value, ExtensionBackendValue) and value.typ is NFType.FLOAT\n'
        '    return value\n',
        encoding="utf-8",
    )
    code = f"""
import importlib
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
addon = {addon_name!r}
if addon != 'NodeForge':
    for name in ('bl_ext', 'bl_ext.boundary_test'):
        parent = ModuleType(name)
        parent.__path__ = []
        sys.modules[name] = parent
    spec = importlib.util.spec_from_file_location(addon, {str(root / '__init__.py')!r},
                                                 submodule_search_locations=[{str(root)!r}])
    package = importlib.util.module_from_spec(spec)
    sys.modules[addon] = package
    spec.loader.exec_module(package)
else:
    package = importlib.import_module(addon)
public = importlib.import_module(addon + '.extension_api')
physical = importlib.import_module(addon + '.blender.extension_context')
core_types = importlib.import_module(addon + '.core.nf_types')
public_types = importlib.import_module(addon + '.nf_types')
ir = importlib.import_module(addon + '.semantic.ir')
markers = importlib.import_module(addon + '.extension_annotations')
results = importlib.import_module(addon + '.core.extension_result_api')
semantic_api = importlib.import_module(addon + '.core.extension_semantic_api')
assert public.ExtensionBackendContext is physical.ExtensionBackendContext
assert public.ExtensionBackendValue is physical.ExtensionBackendValue
assert public.NFType is core_types.NFType is public_types.NFType is ir.NFType
assert public.__all__ == ['ExtensionBackendContext', 'ExtensionBackendValue', 'NFType']
assert {{n for n in vars(public) if not n.startswith('_')}} == {{
    'ExtensionBackendContext', 'ExtensionBackendValue', 'NFType',
    'TYPE_CHECKING', 'annotations', 'dataclass', 'validate_runtime_value_socket',
}}
for marker, typ in markers.MARKER_TO_NF_TYPE.items():
    assert getattr(package, marker.__name__) is marker
    assert isinstance(typ, core_types.NFType)
assert package.DynamicResults is results.DynamicResults
assert package.RuntimeRef is semantic_api.RuntimeRef
assert callable(package.mesh_compute)
registry = importlib.import_module(addon + '.extensions.registry')
snapshot = registry.capture_owner_code_snapshot(('system', 'vendor.identity', 'probe'), Path({str(tmp_path)!r}))
owner = registry.ExtensionOwnerSession(snapshot)
view = registry.ExtensionRegistry((owner,))
callable_id = next(iter(owner.normalize_interface()[0]))
context = public.ExtensionBackendContext(group=object(), location=(0, 0),
                                        generated_resource_transaction=object())
value = public.ExtensionBackendValue(object(), core_types.NFType.FLOAT)
assert view.invoke_implementation(callable_id, context, value) is value
assert addon + '.blender.mesh_compute.runtime' not in sys.modules
assert 'bpy' not in sys.modules and 'numpy' not in sys.modules
assert importlib.util.find_spec('bpy') is None
assert importlib.util.find_spec('numpy') is None
if addon != 'NodeForge':
    assert 'NodeForge' not in sys.modules
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, "-S", "-c", code], cwd=root, env=env, check=True)


def test_extracted_binding_and_constant_helpers_keep_dependency_direction():
    """Parsing and constant delivery use their leaf owners without reverse consumers."""
    from test_module_boundaries import _build_import_graph, _find_path

    graph = _build_import_graph(module_scope_only=False)
    assert _find_path(graph, "NodeForge.semantic.source_modules", "NodeForge.semantic.group") is None
    assert "NodeForge.semantic.class_declarations" not in graph["NodeForge.semantic.parsing"]
    assert "NodeForge.semantic.source_bindings" in graph["NodeForge.semantic.source_modules"]
    assert _find_path(graph, "NodeForge.blender.input_delivery", "NodeForge.blender.nodes") is None
    assert "NodeForge.blender.constant_nodes" in graph["NodeForge.blender.input_delivery"]


@pytest.mark.parametrize('leaf', ['source_snapshots', 'builtin_registry'])
def test_semantic_data_leaves_import_without_compilation_or_blender(leaf):
    """Data ownership must stay independent of parsing and compiler startup."""
    root = Path(__file__).resolve().parents[2]
    code = f"""
import importlib
import sys
importlib.import_module('NodeForge.semantic.{leaf}')
for name in ('bpy', 'numpy', 'NodeForge.semantic.source_modules',
             'NodeForge.semantic.class_declarations', 'NodeForge.semantic.parsing',
             'NodeForge.semantic.builtin_calls', 'NodeForge.semantic.group'):
    assert name not in sys.modules, name
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, '-c', code], cwd=root, env=env, check=True)


def test_builtin_inventory_is_shared_by_analysis_and_namespace_registration():
    """The analyzer and derived namespace inventories use the canonical sets."""
    from NodeForge.semantic import builtin_calls, builtin_registry

    assert builtin_calls.IR_CAPABLE_BUILTIN_NAMES is builtin_registry.IR_CAPABLE_BUILTIN_NAMES
    assert builtin_registry.CALLABLE_BUILTIN_NAMES is builtin_registry.IR_CAPABLE_BUILTIN_NAMES
    assert builtin_registry.BUILTIN_NAMES == (
        builtin_registry.CALLABLE_BUILTIN_NAMES | builtin_registry.RUNTIME_BUILTIN_NAMES
    )
    assert isinstance(builtin_registry.BUILTIN_NAMES, frozenset)


@pytest.mark.parametrize('module', [
    'values', 'socket_types', 'input_delivery', 'group_build_request', 'mesh_compute.contracts',
    'constant_nodes', 'nodes', 'geometry', 'class_bundles', 'object_info', 'raw_nodes',
    'interface', 'root_inputs', 'root_outputs', 'ir_lowering', 'node_selection',
    'function_materializer', 'extension_backend', 'extension_context', 'direct_composition',
    'root_candidate', 'storage', 'update',
    'mesh_compute.runtime', 'mesh_compute.transports.direct_mesh_update',
])
def test_physical_operand_contracts_import_without_runtime_bpy(module):
    """Typed physical modules import cold without runtime bpy or backend startup."""
    root = Path(__file__).resolve().parents[2]
    code = f"""
import importlib
import importlib.util
import sys
assert importlib.util.find_spec('bpy') is None
importlib.import_module('NodeForge.blender.{module}')
assert 'bpy' not in sys.modules
assert 'bpy.types' not in sys.modules
assert 'NodeForge.blender.group_backend' not in sys.modules
assert importlib.util.find_spec('bpy') is None
"""
    env = dict(os.environ, PYTHONPATH=str(root.parent))
    subprocess.run([sys.executable, '-c', code], cwd=root, env=env, check=True)
