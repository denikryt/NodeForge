"""Source binding records, lexical inventories, and reserved-name validation."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import Iterable, Mapping

from ..core.compiler_identities import SourceDefinitionRef
from ..core.source_catalog import LibraryEntryRecord
from ..core.errors import CompileError

from ..core.extension_contracts import ExtensionCallableId
from .source_snapshots import SourceModuleSnapshot
from .source_environment import ResolvedPackageNamespace
from .parsing import _target_binding_names, class_store_target
from .runtime_bindings import allows_existing_top_level_shadow, format_reserved_binding_label

from ..core.local_index import DirectorySourceIndex, LocalDirectoryCandidate
from types import MappingProxyType


@dataclass(frozen=True)
class LibraryBinding:
    """Resolve one source-local imported name to an exact catalog record."""

    namespace: str
    canonical_name: str
    record: LibraryEntryRecord
    extension_callable_id: ExtensionCallableId | None = None

    def __post_init__(self) -> None:
        """Require the binding namespace/name to match its selected record."""
        if getattr(self.record, "namespace", None) != self.namespace or getattr(self.record, "name", None) != self.canonical_name:
            raise ValueError("Library binding does not match its resolved record")
        if self.extension_callable_id is not None and not isinstance(self.extension_callable_id, ExtensionCallableId):
            raise TypeError("LibraryBinding.extension_callable_id must be ExtensionCallableId or None")


@dataclass(frozen=True)
class SourceModuleNamespaceBinding:
    """Bind one selected physical .nf file as an importable definition namespace."""

    source_name: str
    record: LibraryEntryRecord
    snapshot: SourceModuleSnapshot
    namespace: str = "local"

    def __post_init__(self) -> None:
        """Require a module snapshot of the exact selected canonical source owner."""
        if not self.source_name or not isinstance(self.snapshot, SourceModuleSnapshot):
            raise TypeError("Module namespace requires one captured .nf source snapshot")
        if self.record.source_origin != self.snapshot.module_id.origin:
            raise ValueError("Module binding snapshot does not match the selected source origin")

    def member(self, name: str) -> "SourceDefinitionBinding":
        """Resolve only definitions physically declared within this source file."""
        return SourceDefinitionBinding(self.namespace, name, self.record, self.snapshot.definition_ref(name), self.snapshot)


@dataclass(frozen=True)
class SourceDefinitionBinding:
    """Bind one exact source definition, independently of import alias spelling."""

    namespace: str
    canonical_name: str
    record: LibraryEntryRecord | None
    definition: SourceDefinitionRef
    snapshot: SourceModuleSnapshot

    def __post_init__(self) -> None:
        """Ensure the source member and physical module snapshot agree."""
        if (not isinstance(self.snapshot, SourceModuleSnapshot)
                or not isinstance(self.definition, SourceDefinitionRef)
                or self.definition.module != self.snapshot.module_id
                or self.definition.name != self.canonical_name):
            raise ValueError("Source definition binding needs a matching declared member")
        try:
            self.snapshot.definition(self.definition)
        except CompileError as exc:
            raise ValueError("Source definition binding needs a matching declared member") from exc


@dataclass(frozen=True)
class PackageNamespaceBinding:
    """Bind one source-local alias to an exact resolved package namespace."""

    source_name: str
    namespace: ResolvedPackageNamespace

    def __post_init__(self) -> None:
        """Require a source alias and canonical resolved package namespace."""
        if not isinstance(self.source_name, str) or not self.source_name:
            raise ValueError("Package namespace binding requires a non-empty source name")
        if not isinstance(self.namespace, ResolvedPackageNamespace):
            raise TypeError("Package namespace binding requires ResolvedPackageNamespace")

    @property
    def package_id(self) -> str:
        """Return canonical package identity independently from source alias spelling."""
        return self.namespace.package_id


@dataclass(frozen=True)
class LocalDirectoryNamespaceBinding:
    """Bind a source alias to a directory selected from one frozen Local index."""

    source_name: str
    index_snapshot: DirectorySourceIndex
    directory: LocalDirectoryCandidate
    expose_unqualified: bool = False
    namespace: str = "local"

    def __post_init__(self) -> None:
        """Reject descriptors from a different or ambiguous snapshot at binding time."""
        if type(self.expose_unqualified) is not bool:
            raise TypeError("Directory namespace bare-call capability must be Bool")
        if (not self.source_name or not isinstance(self.index_snapshot, DirectorySourceIndex)
                or self.namespace not in {"local", "examples"}
                or self.index_snapshot.namespace != self.namespace
                or not isinstance(self.directory, LocalDirectoryCandidate)):
            raise ValueError("Invalid directory namespace binding")
        if self.index_snapshot.resolve_directory(self.directory.import_path) != self.directory:
            raise ValueError("Local namespace directory does not belong to its snapshot")


__all__ = ["LibraryBinding", "PackageNamespaceBinding", "LocalDirectoryNamespaceBinding",
           "SourceModuleNamespaceBinding", "SourceDefinitionBinding"]


@dataclass(frozen=True)
class FunctionLexicalInventory:
    """AST-only ownership inventory, independent of execution-path assignment.

    Parameters and ordinary assignment targets are function-local from entry;
    loop-target names are temporary to their own `for` statement. Whether a
    local currently has a value is a separate definite-assignment question.
    """

    parameters: frozenset[str]
    locals: frozenset[str]
    loop_targets: Mapping[int, frozenset[str]]
    source_aliases: Mapping[str, SourceDefinitionRef]

    def __post_init__(self) -> None:
        object.__setattr__(self, "loop_targets", MappingProxyType(dict(self.loop_targets)))
        object.__setattr__(self, "source_aliases", MappingProxyType(dict(self.source_aliases)))

    @property
    def owned_names(self) -> frozenset[str]:
        return self.parameters | self.locals


class _FunctionLexicalCollector:
    """Collect function-owned locals, loop targets and direct alias candidates."""

    def __init__(self) -> None:
        """Start one traversal without resolving any source definitions."""
        self.ordinary_locals: set[str] = set()
        self.loops: dict[int, frozenset[str]] = {}
        # Only direct, simple assignments can declare source aliases; conditional
        # and loop-body assignments remain ordinary function-owned locals.
        self.candidate_aliases: list[tuple[str, str]] = []

    def visit(self, stmt: ast.stmt, *, direct: bool = False) -> None:
        """Collect binding sites while leaving nested function bodies to their owner."""
        if isinstance(stmt, ast.FunctionDef):
            return
        if isinstance(stmt, ast.Assign):
            if (direct and len(stmt.targets) == 1
                    and isinstance(stmt.targets[0], ast.Name)
                    and isinstance(stmt.value, ast.Name)):
                self.candidate_aliases.append((stmt.targets[0].id, stmt.value.id))
            else:
                for target in stmt.targets:
                    self.ordinary_locals.update(_target_binding_names(target))
            return
        if isinstance(stmt, (ast.AugAssign, ast.AnnAssign)):
            self.ordinary_locals.update(_target_binding_names(stmt.target))
            return
        if isinstance(stmt, ast.If):
            for sub in (*stmt.body, *stmt.orelse):
                self.visit(sub)
            return
        if isinstance(stmt, ast.For):
            self.loops[id(stmt)] = frozenset(_target_binding_names(stmt.target))
            for sub in (*stmt.body, *stmt.orelse):
                self.visit(sub)
            return


def _resolve_lexical_aliases(
    candidate_aliases: list[tuple[str, str]], parameters: frozenset[str],
    ordinary_locals: set[str], refs: Mapping[str, SourceDefinitionRef],
) -> dict[str, SourceDefinitionRef]:
    """Resolve preceding aliases after whole-function shadowing reaches a fixed point."""
    # Ownership must be decided before treating a textual RHS as a function.
    # A parameter or *any* ordinary assignment (even a later one) shadows an
    # outer source definition for the whole function. Alias chains, however,
    # may refer to earlier, verified aliases. Iterate when a candidate itself
    # proves to be an ordinary local, so aliases depending on it are invalidated
    # independent of the order in which statements were inspected.
    candidate_targets = {target for target, _ in candidate_aliases}
    non_alias_locals = set(parameters) | ordinary_locals
    while True:
        aliases: dict[str, SourceDefinitionRef] = {}
        previous = set(non_alias_locals)
        for target, source in candidate_aliases:
            if target in non_alias_locals:
                continue
            if source == target or source in non_alias_locals:
                non_alias_locals.add(target)
                continue
            if source in candidate_targets:
                ref = aliases.get(source)  # Only preceding valid aliases bind.
            else:
                ref = refs.get(source)
            if ref is None:
                non_alias_locals.add(target)
            else:
                aliases[target] = ref
        if non_alias_locals == previous:
            break

    return aliases


def collect_function_lexical_inventory(
    fn: ast.FunctionDef, definition_refs: Mapping[str, SourceDefinitionRef] | None = None,
) -> FunctionLexicalInventory:
    """Collect lexical source bindings without executing code or resolving calls.

    Nested FunctionDefs own their bodies and are not traversed. A for-target
    receives a temporary nested scope; ordinary assignments in its body remain
    ordinary function-owned locals, subject to definite-assignment checks.
    """

    if not isinstance(fn, ast.FunctionDef):
        raise TypeError("Lexical inventory requires one FunctionDef")
    refs = definition_refs or {}
    parameters = frozenset(arg.arg for arg in fn.args.args if arg.arg != "__inline__")
    collector = _FunctionLexicalCollector()
    for statement in fn.body:
        collector.visit(statement, direct=True)
    aliases = _resolve_lexical_aliases(
        collector.candidate_aliases, parameters, collector.ordinary_locals, refs,
    )
    return FunctionLexicalInventory(
        parameters,
        frozenset(collector.ordinary_locals | {target for target, _ in collector.candidate_aliases}),
        collector.loops, aliases,
    )


__all__ += ["FunctionLexicalInventory", "collect_function_lexical_inventory"]


def _check_registered_binding(name, labels, *, context="assign", allow_existing_shadow=False, in_local_function=False):
    """Reject source bindings that collide with non-shadowable registered names."""
    label = labels.get(name)
    if label is None:
        return
    if allow_existing_shadow and allows_existing_top_level_shadow(label):
        return
    if in_local_function and label in {"local function", "imported function", "imported package"}:
        # A function body owns its parameters and ordinary local targets;
        # module function/import bindings remain available to other scopes.
        return
    if context == "parameter":
        raise CompileError(f"Local function parameter {name} is {format_reserved_binding_label(label)}")
    raise CompileError(f"Cannot assign to {name}: name is {format_reserved_binding_label(label)}")


class _RegisteredBindingValidator:
    """Validate binding sites with the owning module's reservation policy."""

    def __init__(
        self, labels: Mapping[str, str], top_level_function_names: set[str],
        qualified_package_definitions: bool,
    ) -> None:
        """Capture the existing labels and top-level declaration exceptions."""
        self.labels = labels
        self.top_level_function_names = top_level_function_names
        self.qualified_package_definitions = qualified_package_definitions

    def check_target(self, target: ast.expr, *, allow_existing_shadow: bool = False, in_local_function: bool = False) -> None:
        """Validate one assignment target against reserved compiler-owned names."""
        if isinstance(target, ast.Name):
            _check_registered_binding(target.id, self.labels, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
        elif isinstance(target, ast.Attribute):
            _check_registered_binding(class_store_target(target)[0], self.labels, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
        elif isinstance(target, (ast.Tuple, ast.List)):
            for item in target.elts:
                self.check_target(item, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)

    def visit(self, stmt: ast.stmt, *, top_level: bool = False, in_local_function: bool = False, method: bool = False) -> None:
        """Traverse one statement while preserving top-level/local shadowing rules."""
        allow_existing_shadow = not in_local_function
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                self.check_target(target, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.AugAssign):
            self.check_target(stmt.target, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.For):
            self.check_target(stmt.target, allow_existing_shadow=allow_existing_shadow, in_local_function=in_local_function)
            for sub in stmt.body:
                self.visit(sub, in_local_function=in_local_function)
            for sub in stmt.orelse:
                self.visit(sub, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.If):
            for sub in stmt.body:
                self.visit(sub, in_local_function=in_local_function)
            for sub in stmt.orelse:
                self.visit(sub, in_local_function=in_local_function)
            return
        if isinstance(stmt, ast.FunctionDef):
            self.check_function(stmt, top_level=top_level, method=method)

    def check_function(self, stmt: ast.FunctionDef, *, top_level: bool, method: bool) -> None:
        """Validate the declaration and parameters before entering its local body."""
        package_builtin_definition = (
            self.qualified_package_definitions and top_level
            and stmt.name in self.top_level_function_names
            and self.labels.get(stmt.name) == "DSL builtin"
        )
        if not method and not package_builtin_definition and not (
            top_level and stmt.name in self.top_level_function_names
            and self.labels.get(stmt.name) == "local function"
        ):
            _check_registered_binding(stmt.name, self.labels)
        for arg in list(stmt.args.posonlyargs) + list(stmt.args.args) + list(stmt.args.kwonlyargs):
            if arg.arg == "__inline__":
                continue  # Validated by the canonical signature frontend.
            if arg.arg == "__unique__":
                raise CompileError("Local function parameter __unique__ is reserved by the compiler")
            _check_registered_binding(arg.arg, self.labels, context="parameter", in_local_function=True)
        if stmt.args.vararg is not None:
            _check_registered_binding(stmt.args.vararg.arg, self.labels, context="parameter", in_local_function=True)
        if stmt.args.kwarg is not None:
            _check_registered_binding(stmt.args.kwarg.arg, self.labels, context="parameter", in_local_function=True)
        for sub in stmt.body:
            self.visit(sub, in_local_function=True)


def _validate_registered_name_bindings(
    stmts: Iterable[ast.stmt], labels: Mapping[str, str], *,
    top_level_function_names: Iterable[str] | None = None,
    qualified_package_definitions: bool = False,
) -> None:
    """Validate raw AST binding sites before preprocessing can erase them.

    Frozen package definitions are addressed by qualified identity, so their
    declared name may coincide with a core builtin without changing core
    lookup precedence at the caller. Root/local declarations keep the usual
    reservation rule.
    """
    validator = _RegisteredBindingValidator(
        labels, set(top_level_function_names or ()), qualified_package_definitions,
    )
    for stmt in stmts:
        if isinstance(stmt, ast.ClassDef):
            for member in stmt.body:
                if isinstance(member, ast.FunctionDef):
                    validator.visit(member, method=True)
        else:
            validator.visit(stmt, top_level=True)
