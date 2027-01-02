"""Shared builders and explicitly imported inventory isolation for package tests."""

from __future__ import annotations
import json
import types
from pathlib import Path
import pytest
from NodeForge.environment import packages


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
