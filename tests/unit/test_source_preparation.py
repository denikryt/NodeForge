"""Pure entry-selection and definition-identity contracts for compiler orchestration."""

import os
from pathlib import Path
import subprocess
import sys

import pytest

from NodeForge.core.compiler_identities import ModuleId
from NodeForge.core.errors import CompileError
from NodeForge.core.nf_types import NFType
from NodeForge.environment.resolved_environment import ResolvedEnvironment
from NodeForge.semantic.source_callable_session import SourceCallableSession
from NodeForge.semantic.source_environment import ResolvedCatalog
from NodeForge.semantic.source_modules import parse_source_module
from NodeForge.semantic.source_preparation import (
    prepare_selected_module_definition, prepare_standalone_definition, resolve_mesh_compute_entry,
)

pytestmark = pytest.mark.unit


def _session():
    """Build an isolated semantic session with no physical or external package state."""
    return SourceCallableSession(resolved_environment=ResolvedEnvironment({
        namespace: ResolvedCatalog(namespace, {}) for namespace in ('functions', 'examples', 'local')
    }))


@pytest.mark.parametrize('source,diagnostic', [
    ('cube(1)\n', 'executable top-level statements are unsupported'),
    ('x = 1\n', 'exactly one entry function; found 0'),
    ('', 'Script is empty'),
    ('def a(x: Float) -> Float:\n    return x\ndef b(x: Float) -> Float:\n    return x\n',
     'exactly one entry function; found 2'),
])
def test_mesh_compute_entry_rejection_precedes_session_creation(source, diagnostic):
    """Source selection rejects invalid roots without requiring a backend or session."""
    with pytest.raises(CompileError, match=diagnostic):
        resolve_mesh_compute_entry(source, ModuleId('ROOT_TEXT', 'mesh-compute:entry-test'))


def test_mesh_compute_entry_keeps_exact_snapshot_definition():
    """The selected entry points to the original parsed function in its source snapshot."""
    source = 'def main(x: Float) -> Float:\n    return x\n'
    snapshot, definition = resolve_mesh_compute_entry(source, ModuleId('ROOT_TEXT', 'mesh-compute:entry-test'))
    assert snapshot.definition(definition) is snapshot.definitions['main']
    assert definition.module == snapshot.module_id and definition.name == 'main'


def test_standalone_and_selected_preparation_preserve_definition_identity():
    """Add and Reload retain the same specialized function identity and current source body."""
    source = 'def main(x: Float) -> Float:\n    return x + 1.0\n'
    module = ModuleId('ROOT_TEXT', 'text:source-preparation-test')
    snapshot = parse_source_module(source, module)
    definition = snapshot.definition_ref('main')
    prepared, materialization = prepare_standalone_definition(snapshot, definition, snapshot.definition(definition), _session())
    function_id = prepared.contract.function_id
    assert function_id.module == module and function_id.name == 'main'
    assert materialization.callee == function_id
    assert prepared.group.interface.inputs[0].typ is NFType.FLOAT
    reads = []
    updated = source.replace('1.0', '2.0')

    def reader(selected):
        """Provide the current Text revision for the exact saved module identity."""
        reads.append(selected)
        return updated

    reloaded, owner = prepare_selected_module_definition(
        _session(), function_id, '', explicit_source=None, module_context=None, reader=reader,
    )
    assert reads == [module]
    assert reloaded.contract.function_id == function_id
    assert reloaded.group.identity.owner_scope == owner
    assert owner == prepared.group.identity.owner_scope
    assert reloaded.group.source != prepared.group.source
    with pytest.raises(CompileError, match='types are incompatible with saved specialization'):
        prepare_selected_module_definition(
            _session(), function_id, '', explicit_source=updated.replace('x: Float', 'x: Int'),
            module_context=module.origin, reader=reader,
        )
    assert reads == [module]


def test_preparation_module_imports_without_blender():
    """Pure preparation can be imported in an ordinary Python process without bpy."""
    root = Path(__file__).resolve().parents[2]
    subprocess.run(
        [sys.executable, '-c', 'import sys; import NodeForge.semantic.source_preparation; assert "bpy" not in sys.modules'],
        cwd=root, env=dict(os.environ, PYTHONPATH=str(root.parent)), check=True,
    )
