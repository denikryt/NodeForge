"""Expression-local semantic body-boundary and semantic-only freshness tests."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest

from NodeForge.core.compiler_identities import GroupCompilationIdentity, ModuleId
from NodeForge.core.errors import CompileError
from NodeForge.extensions.registry import ExtensionOwnerSession, ExtensionRegistry, capture_owner_code_snapshot
from NodeForge.semantic.source_environment import PackageCallableExport, ResolvedCatalog, ResolvedPackageNamespace
from NodeForge.environment.resolved_environment import ResolvedEnvironment
from NodeForge.semantic.group import analyze_group_source
from NodeForge.semantic.source_callable_session import SourceCallableSession
from NodeForge.semantic.source_modules import parse_source_module

pytestmark = pytest.mark.unit


@dataclass(frozen=True)
class _SourceRecord:
    """Minimal pure-source catalog record for extension/source boundary tests."""

    namespace: str
    name: str
    source_path: Path
    package_id: str = "vendor.pkg"
    package_version: str = "1.0.0"
    module_path: Path | None = None


def _definition_export(record):
    """Freeze the exact source definition exported by the test package."""
    snapshot = parse_source_module(
        record.source_path.read_text(encoding='utf-8'),
        ModuleId('PACKAGE', f'functions/{record.source_path.name}', record.package_id),
    )
    return PackageCallableExport(
        record.package_id, record.name, record=record,
        definition=snapshot.definition_ref(record.name), source_snapshot=snapshot,
    )


def _fixture(tmp_path: Path):
    owner = tmp_path / "owner"
    owner.mkdir(parents=True)
    (owner / "interface.py").write_text(
        '''
from dataclasses import dataclass
from typing import Annotated
from NodeForge import EvaluationMode, Float
EXTENSION_API = 2
@dataclass(frozen=True)
class Part:
    value: Float
@dataclass(frozen=True)
class _State:
    part: Part
EXTENSIONS = {"make": None, "make_empty": None, "consume": ".backend:consume"}
def make(value: Annotated[Float, EvaluationMode.RUNTIME_ONLY]) -> Part: ...
def make_empty() -> list[Part]: ...
def consume(part: Part) -> Float: ...
''',
        encoding="utf-8",
    )
    (owner / "semantic.py").write_text(
        '''
from .interface import Part, _State
def make(value) -> Part: return Part(value)
def make_empty() -> list[Part]: return []
def consume(part) -> _State: return _State(part)
''',
        encoding="utf-8",
    )
    (owner / "backend.py").write_text("def consume(context, state): return None\n", encoding="utf-8")
    owner_key = ("system", "vendor.semantic", "body")
    session = ExtensionOwnerSession(capture_owner_code_snapshot(owner_key, owner))
    registry = ExtensionRegistry((session,))
    families, _ = session.normalize_interface()
    by_name = {cid.name: cid for cid in families}
    exports = {
        name: PackageCallableExport("vendor.semantic", name, extension_callable_id=callable_id)
        for name, callable_id in by_name.items()
    }
    namespace = ResolvedPackageNamespace("vendor.semantic", "semantic", "Semantic", "1.0.0", exports)
    environment = ResolvedEnvironment(
        {
            "functions": ResolvedCatalog("functions", {}),
            "examples": ResolvedCatalog("examples", {}),
            "local": ResolvedCatalog("local", {}),
        },
        package_namespaces={"vendor.semantic": namespace},
        extension_registry=registry,
    )
    identity = GroupCompilationIdentity(None, "ROOT/package_semantic_values", "ROOT/package_semantic_values", "ROOT/package_semantic_values")
    return session, environment, identity


def test_nested_semantic_only_child_records_freshness_without_child_ircall(tmp_path):
    """Semantic-only use contributes the owner fingerprint even though only the executable parent reaches IR."""
    session, environment, identity = _fixture(tmp_path)
    compilation = analyze_group_source(
        "from packages import semantic\nresult = consume(make(1.0))\n",
        compilation_identity=identity,
        resolved_environment=environment,
    )
    assert compilation.extension_dependencies == ((session.snapshot.owner_key, session.snapshot.fingerprint),)


def test_semantic_record_assignment_persists_and_keeps_owner_freshness(tmp_path):
    """Semantic-only assignment persists while still recording the owner fingerprint."""
    session, environment, identity = _fixture(tmp_path)
    compilation = analyze_group_source(
        'from packages import semantic\nx = index() * 1.0\npart = make(x)\nresult = consume(part)\n',
        compilation_identity=identity,
        resolved_environment=environment,
    )
    assert compilation.extension_dependencies == ((session.snapshot.owner_key, session.snapshot.fingerprint),)


def test_empty_semantic_list_assignment_is_valid_body_state(tmp_path):
    """Empty semantic LIST assignment survives the body boundary without fabricated runtime IR."""
    _session, environment, identity = _fixture(tmp_path)
    compilation = analyze_group_source(
        'from packages import semantic\nx = index() * 1.0\nparts = make_empty()\nresult = x\n',
        compilation_identity=identity,
        resolved_environment=environment,
    )
    assert compilation.body is not None


def test_local_source_body_may_use_semantic_state_internally_when_runtime_result_escapes(tmp_path):
    """Source callable implementation may keep package semantic state internal and return an ordinary runtime result."""
    _session, environment, identity = _fixture(tmp_path)
    source_session = SourceCallableSession(resolved_environment=environment)
    compilation = analyze_group_source(
        'from packages import semantic\ndef f(v: Float):\n    part = make(v)\n    return consume(part)\nx = index() * 1.0\nresult = f(x)\n',
        compilation_identity=identity,
        resolved_environment=environment,
        source_callable_session=source_session,
    )
    assert compilation.body is not None


def test_transient_semantic_composition_in_group_body_has_no_persistence_statement(tmp_path):
    """A semantic value consumed in the same expression never crosses the persistent extension semantic-value persistence boundary."""
    _session, environment, identity = _fixture(tmp_path)
    compilation = analyze_group_source(
        'from packages import semantic\nx = index() * 1.0\ny = consume(make(x))\nresult = y\n',
        compilation_identity=identity,
        resolved_environment=environment,
    )
    from NodeForge.semantic.ir import IRBindLeaves
    assert not any(isinstance(statement, IRBindLeaves) for statement in compilation.body.statements)


def test_source_group_output_rejects_package_semantic_value(tmp_path):
    """Package semantic state cannot become a source-callable public output."""
    _session, environment, identity = _fixture(tmp_path)
    source_session = SourceCallableSession(resolved_environment=environment)
    with pytest.raises(CompileError, match="Package-defined semantic value|semantic"):
        analyze_group_source(
            'from packages import semantic\ndef escape() -> Float:\n    return make(1.0)\nresult = escape()\n',
            compilation_identity=identity,
            resolved_environment=environment,
            source_callable_session=source_session,
        )


def test_local_source_argument_rejects_package_semantic_value(tmp_path):
    """Package semantic state cannot cross a local source-callable input contract."""
    _session, environment, identity = _fixture(tmp_path)
    source_session = SourceCallableSession(resolved_environment=environment)
    with pytest.raises(CompileError, match="arguments must have supported runtime types"):
        analyze_group_source(
            'from packages import semantic\nx = index() * 1.0\npart = make(x)\ndef f(p: Float):\n    return p\nresult = f(part)\n',
            compilation_identity=identity,
            resolved_environment=environment,
            source_callable_session=source_session,
        )


def test_local_source_capture_rejects_package_semantic_value(tmp_path):
    """Package semantic state cannot cross a local source-callable capture contract."""
    _session, environment, identity = _fixture(tmp_path)
    source_session = SourceCallableSession(resolved_environment=environment)
    with pytest.raises(CompileError, match="Unknown name: part"):
        analyze_group_source(
            'from packages import semantic\nx = index() * 1.0\npart = make(x)\ndef f():\n    return part\nresult = f()\n',
            compilation_identity=identity,
            resolved_environment=environment,
            source_callable_session=source_session,
        )

def test_imported_source_argument_rejects_package_semantic_value(tmp_path):
    """Persistent semantic state cannot cross an imported pure-source callable input contract."""
    _session, base, identity = _fixture(tmp_path / "extension")
    source_path = tmp_path / "demo.nf"
    source_path.write_text('def demo(v: Float) -> Float:\n    return v\n', encoding="utf-8")
    record = _SourceRecord("functions", "demo", source_path)
    package = ResolvedPackageNamespace(
        "vendor.pkg",
        "pkg",
        "Vendor Package",
        "1.0.0",
        {"demo": _definition_export(record)},
    )
    environment = ResolvedEnvironment(
        {
            "functions": ResolvedCatalog("functions", {}),
            "examples": base.catalog("examples"),
            "local": base.catalog("local"),
        },
        package_namespaces={**base.package_namespaces, "vendor.pkg": package},
        extension_registry=base.extension_registry,
    )
    source_session = SourceCallableSession(resolved_environment=environment)
    with pytest.raises(CompileError, match="arguments must have supported runtime types"):
        analyze_group_source(
            'from packages import semantic, pkg\nx = index() * 1.0\npart = make(x)\nresult = pkg.demo(part)\n',
            compilation_identity=identity,
            resolved_environment=environment,
            source_callable_session=source_session,
        )


def test_persistent_read_does_not_reexecute_interface_module(tmp_path, monkeypatch):
    """Later persistent reads use the existing owner session and never remount interface.py discovery."""
    session, environment, identity = _fixture(tmp_path)
    original_mounted = session._mounted
    interface_mounts = []

    def guarded_mounted(phase):
        if phase == "INTERFACE":
            interface_mounts.append(phase)
        return original_mounted(phase)

    monkeypatch.setattr(session, "_mounted", guarded_mounted)
    compilation = analyze_group_source(
        'from packages import semantic\nx = index() * 1.0\npart = make(x)\ny = consume(part)\nresult = y\n',
        compilation_identity=identity,
        resolved_environment=environment,
    )
    assert compilation.body is not None
    assert interface_mounts == []



def test_imported_source_body_may_use_semantic_state_internally(tmp_path):
    """Imported .nf implementation may keep package semantic state local before returning runtime data."""
    _session, base, identity = _fixture(tmp_path / "extension_internal")
    source_path = tmp_path / "demo_internal.nf"
    source_path.write_text(
        """from packages import semantic
def demo_internal(v: Float) -> Float:
    part = make(v)
    return consume(part)
""",
        encoding="utf-8",
    )
    record = _SourceRecord("functions", "demo_internal", source_path)
    package = ResolvedPackageNamespace(
        "vendor.pkg",
        "pkg",
        "Vendor Package",
        "1.0.0",
        {"demo_internal": _definition_export(record)},
    )
    environment = ResolvedEnvironment(
        {
            "functions": ResolvedCatalog("functions", {}),
            "examples": base.catalog("examples"),
            "local": base.catalog("local"),
        },
        package_namespaces={**base.package_namespaces, "vendor.pkg": package},
        extension_registry=base.extension_registry,
    )
    source_session = SourceCallableSession(resolved_environment=environment)
    compilation = analyze_group_source(
        """from packages import pkg
y = demo_internal(2.0)
result = y
""",
        compilation_identity=identity,
        resolved_environment=environment,
        source_callable_session=source_session,
    )
    assert compilation.body is not None
