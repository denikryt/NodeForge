"""Parsed source-module snapshots shared by compilation and declaration resolution.

A snapshot represents one exact text revision. It retains original AST nodes
(including source offsets) and separates declaration collection from subsequent
compile-time residualization and physical Blender publication.
"""

from __future__ import annotations

import ast
from graphlib import CycleError, TopologicalSorter
from dataclasses import dataclass, replace
from types import MappingProxyType
from typing import Mapping, TYPE_CHECKING, cast

from .ir import (IRAssign, IRBindLeaves, IRCall, IRCallableKind, IRDiscardExpression,
                     IRFinalExpression, IRIf, IROutput, IRRepeat)
from .call_resolution import CallableEnvironment, CallableKind, UNRESOLVED, resolve_simple_callable
from .builtin_registry import IR_CAPABLE_BUILTIN_NAMES
from .consteval import ConstEvalUnavailable, _const_eval
from .function_signatures import validate_function_parameters
from .root_inputs import validate_root_inputs, _ROOT_KINDS
from .root_outputs import validate_root_outputs
from .source_bindings import _validate_registered_name_bindings, collect_function_lexical_inventory

if TYPE_CHECKING:
    from .ir import IRBody

from ..core.compiler_identities import ModuleId, SourceDefinitionRef
from ..core.errors import CompileError, InternalCompilerError
from .parsing import _parse_source_tree
from .compile_time import (
    CompileTimeSnapshot, CompileTimeState, detached_compile_time_mapping,
    merge_runtime_if_compile_time,
)
from .residualization import PreprocessedBody, _preprocess_compile_time, _repeat_range_state_names
from .class_declarations import parse_class_declaration
from .source_snapshots import SourceModuleSnapshot


@dataclass(frozen=True)
class ResolvedSourceModule:
    """Declarations and effective runtime statements from one source revision.

    A module becomes executable only when residualization retains statements.
    Function declarations and imports never count as executable statements.
    """

    snapshot: SourceModuleSnapshot
    definition_refs: Mapping[str, SourceDefinitionRef]
    preprocessed: PreprocessedBody
    definition_aliases: Mapping[str, SourceDefinitionRef] = None

    def __post_init__(self) -> None:
        """Freeze resolved identities and reject mixed-source bindings."""
        for name, ref in self.definition_refs.items():
            if not isinstance(ref, SourceDefinitionRef) or ref.module != self.snapshot.module_id or (ref.name != name and name not in (self.definition_aliases or {})):
                raise ValueError("Definition references must use their source module identity")
        object.__setattr__(self, "definition_refs", MappingProxyType(dict(self.definition_refs)))
        object.__setattr__(self, "definition_aliases", MappingProxyType(dict(self.definition_aliases or {})))
        if not isinstance(self.preprocessed, PreprocessedBody):
            raise TypeError("Resolved module requires a preprocessed source body")

    @property
    def has_executable_statements(self) -> bool:
        """Return whether any runtime statements remain after preprocessing."""
        return bool(self.preprocessed.statements)


def collect_source_definition_aliases(
    statements: tuple[ast.stmt, ...] | list[ast.stmt],
    definitions: Mapping[str, ast.FunctionDef],
    *, require_local_assignment_order: bool = False,
    verified_local_aliases: Mapping[str, SourceDefinitionRef] | None = None,
) -> tuple[tuple[ast.stmt, ...], Mapping[str, str]]:
    """Collect lexical ``alias = definition`` declarations without runtime effects.

    The definitions are already collected, so aliases can refer to declarations
    later in the source. Only single-name assignments are treated as aliases.
    An ordinary runtime assignment remains in the executable statement stream.
    """
    canonical = {name: fn.name for name, fn in definitions.items()}
    aliases = {}
    alias_declarations = {}
    runtime = []
    for statement in statements:
        if (isinstance(statement, ast.Assign) and len(statement.targets) == 1
                and isinstance(statement.targets[0], ast.Name) and isinstance(statement.value, ast.Name)
                and statement.value.id in canonical
                and (verified_local_aliases is None
                     or (statement.targets[0].id in verified_local_aliases
                         and verified_local_aliases[statement.targets[0].id].name
                         == canonical[statement.value.id]))):
            alias = statement.targets[0].id
            if alias in canonical or alias in aliases:
                raise CompileError(f"Duplicate function alias {alias!r} at line {statement.lineno}")
            aliases[alias] = canonical[statement.value.id]
            alias_declarations[alias] = (statement.lineno, statement.col_offset)
            canonical[alias] = canonical[statement.value.id]
        else:
            runtime.append(statement)
    if require_local_assignment_order:
        # Source-definition aliases are static declarations, but they remain
        # local *bindings*.  Removing their CT-only assignments must not make
        # a read/call that occurs before the declaration look initialized.
        for statement in runtime:
            for node in ast.walk(statement):
                if not (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)):
                    continue
                assigned_at = alias_declarations.get(node.id)
                if assigned_at is not None and (node.lineno, node.col_offset) < assigned_at:
                    raise CompileError(
                        f"Local alias {node.id!r} used before assignment "
                        f"at line {node.lineno}, column {node.col_offset + 1}"
                    )
    return tuple(runtime), MappingProxyType(aliases)


@dataclass(frozen=True)
class SourceCallGraph:
    """Resolved intra-module call edges with deterministic entry selection."""

    vertices: tuple[SourceDefinitionRef, ...]
    edges: tuple[tuple[SourceDefinitionRef, SourceDefinitionRef], ...]

    @property
    def entries(self) -> tuple[SourceDefinitionRef, ...]:
        """Return only definitions without incoming intra-module references."""
        incoming = {target for _, target in self.edges}
        return tuple(vertex for vertex in self.vertices if vertex not in incoming and "." not in vertex.name)


def uninvoked_entries(graph: SourceCallGraph, body: IRBody) -> tuple[SourceDefinitionRef, ...]:
    """Select independent definitions not invoked by executable root IR."""

    called = set()

    def visit_program(program):
        """Collect canonical module-definition calls from one expression."""
        for op in program.operations:
            if isinstance(op, IRCall) and op.target.kind is IRCallableKind.SOURCE_FUNCTION:
                fid = op.target.function_id
                if fid.kind == 'MODULE_DEF':
                    called.add(SourceDefinitionRef(fid.module, fid.name))

    def visit_body(current):
        """Traverse retained control flow, without entering function definitions."""
        for stmt in current.statements:
            if isinstance(stmt, (IRAssign, IRBindLeaves, IRDiscardExpression, IRFinalExpression, IROutput)):
                visit_program(stmt.value)
            elif isinstance(stmt, IRIf):
                visit_program(stmt.condition)
                visit_body(stmt.true_body)
                visit_body(stmt.false_body)
            elif isinstance(stmt, IRRepeat):
                visit_program(stmt.iterations)
                visit_body(stmt.body)

    visit_body(body)
    return tuple(ref for ref in graph.entries if ref not in called)


def _container_ids(value, seen=None):
    """Collect inherited mutable object origins, including nested aliases."""
    seen = set() if seen is None else seen
    if type(value) not in (list, tuple) or id(value) in seen:
        return seen
    seen.add(id(value))
    for child in value:
        _container_ids(child, seen)
    return seen


@dataclass(frozen=True)
class _CallGraphPath:
    """Group one traversal path's existing lexical, CT and mutation-provenance state."""

    owner: SourceDefinitionRef
    environment: CallableEnvironment
    values: Mapping[str, object]
    runtime_range_names: tuple[str, ...]
    provenance: dict[int, int]
    changes: set[int]
    lexical_owned: frozenset[str]
    callable_aliases: frozenset[str]


class _SourceCallGraphBuilder:
    """Own one resolved snapshot and its intra-module graph traversal."""

    def __init__(self, resolved: ResolvedSourceModule):
        """Own one captured module's declarations, base environment and accumulated edges."""
        self.resolved = resolved
        self.snapshot = resolved.snapshot
        self.definitions = dict(self.snapshot.definitions)
        self.definitions.update({alias: self.snapshot.definitions[target.name]
                                 for alias, target in resolved.definition_aliases.items()})
        self.base = CallableEnvironment(
            callable_builtins=frozenset(IR_CAPABLE_BUILTIN_NAMES),
            local_functions=self.definitions, imported_functions={},
            local_definition_refs=resolved.definition_refs,
        )
        self.edges: set[tuple[SourceDefinitionRef, SourceDefinitionRef]] = set()

    def _clone_path(self, values, provenance):
        """Fork captured CT values with the original alias-preserving clone memo."""
        memo = {}
        copy_values = detached_compile_time_mapping(values, copy_memo=memo)
        child_provenance = {}
        for parent_id, cloned in memo.items():
            if type(cloned) is list:
                child_provenance[id(cloned)] = provenance.get(parent_id, parent_id)
        for value in copy_values.values():
            for candidate in _container_ids(value):
                child_provenance.setdefault(candidate, candidate)
        return copy_values, child_provenance, memo

    def _join_paths(self, before, left, right, left_memo, right_memo, changed):
        """Keep only proved facts after alternative execution paths.

        Mutable facts survive only if both exits retain the exact cloned
        binding from entry and no observed CT append affected any descendant.
        Comparing cloned values is insufficient: equality loses mutation
        provenance and could make an impossible edge appear safe.
        """
        merged = dict(merge_runtime_if_compile_time(
            CompileTimeSnapshot(before), CompileTimeState(left), CompileTimeState(right),
        ).values)
        for name, original in before.items():
            if type(original) not in (list, tuple):
                continue
            origin = id(original)
            if name not in left or name not in right:
                continue
            if left.get(name) is not left_memo.get(origin):
                continue
            if right.get(name) is not right_memo.get(origin):
                continue
            if not _container_ids(original).isdisjoint(changed):
                continue
            merged[name] = original
        return CompileTimeSnapshot(merged)

    def _visit_branch(self, node, path: _CallGraphPath) -> CompileTimeSnapshot:
        """Prune only proven CT branches; fork unknown arms independently before joining."""
        self._visit(node.test, path)
        try:
            branch = _const_eval(node.test, path.values)
        except (ConstEvalUnavailable, CompileError):
            branch = None
        if type(branch) is bool:
            # A proven branch publishes its sequential CT writes to later statements.
            return self._visit_block(node.body if branch else node.orelse, path)
        left, left_prov, left_memo = self._clone_path(path.values, path.provenance)
        right, right_prov, right_memo = self._clone_path(path.values, path.provenance)
        left_changed, right_changed = set(), set()
        left_exit = self._visit_block(
            node.body, replace(path, values=left, provenance=left_prov, changes=left_changed),
        )
        right_exit = self._visit_block(
            node.orelse, replace(path, values=right, provenance=right_prov, changes=right_changed),
        )
        changed = left_changed | right_changed
        path.changes.update(changed)
        return self._join_paths(path.values, left_exit.values, right_exit.values, left_memo, right_memo, changed)

    def _visit_static_loop(self, node, path: _CallGraphPath, scoped: _CallGraphPath, items) -> CompileTimeSnapshot:
        """Visit each concrete loop item through one evolving CT state."""
        iteration_values = dict(path.values)
        loop_name = node.target.id
        original_binding = iteration_values.get(loop_name)
        had_original_binding = loop_name in iteration_values
        for item in items:
            iteration_values[loop_name] = item
            iteration_values = dict(self._visit_block(node.body, replace(scoped, values=iteration_values)).values)
        # Restore only the lexical loop index; keep writes from successive iterations.
        if had_original_binding:
            iteration_values[loop_name] = original_binding
        else:
            iteration_values.pop(loop_name, None)
        if node.orelse:
            iteration_values = dict(self._visit_block(node.orelse, replace(path, values=iteration_values)).values)
        return CompileTimeSnapshot(iteration_values)

    def _runtime_loop_step(self, node, path: _CallGraphPath, scoped: _CallGraphPath, abstract_values, target_names):
        """Intersect zero iterations with one speculative execution, preserving target scope."""
        zero, _, zero_memo = self._clone_path(abstract_values, path.provenance)
        once, once_prov, once_memo = self._clone_path(abstract_values, path.provenance)
        for target_name in target_names:
            once.pop(target_name, None)
        changed = set()
        once_exit = dict(self._visit_block(
            node.body, replace(scoped, values=once, provenance=once_prov, changes=changed),
        ).values)
        for target_name in target_names:
            if target_name in abstract_values:
                once_exit[target_name] = once_memo.get(id(abstract_values[target_name]), abstract_values[target_name])
            else:
                once_exit.pop(target_name, None)
        path.changes.update(changed)
        joined = self._join_paths(abstract_values, zero, once_exit, zero_memo, once_memo, changed)
        return dict(joined.values)

    def _runtime_loop_else(self, node, path: _CallGraphPath, abstract_values):
        """Join the optional loop else against the stabilized entry facts."""
        zero, _, zero_memo = self._clone_path(abstract_values, path.provenance)
        one, one_prov, one_memo = self._clone_path(abstract_values, path.provenance)
        else_changed = set()
        else_exit = self._visit_block(
            node.orelse, replace(path, values=one, provenance=one_prov, changes=else_changed),
        )
        path.changes.update(else_changed)
        return dict(self._join_paths(abstract_values, zero, else_exit.values, zero_memo, one_memo, else_changed).values)

    def _visit_runtime_loop(self, node, path: _CallGraphPath, scoped: _CallGraphPath, target_names) -> CompileTimeSnapshot:
        """Widen runtime loops to the existing fixed point before optional else handling."""
        # Facts only disappear; widening assumes no finite iteration bound.
        abstract_values = dict(path.values)
        while True:
            next_values = self._runtime_loop_step(node, path, scoped, abstract_values, target_names)
            if len(next_values) == len(abstract_values) and all(
                (next_values[name] is value)
                or (type(value) in (int, bool, str)
                    and type(next_values[name]) is type(value)
                    and next_values[name] == value)
                for name, value in abstract_values.items()
            ):
                abstract_values = next_values
                break
            abstract_values = next_values
        if node.orelse:
            abstract_values = self._runtime_loop_else(node, path, abstract_values)
        return CompileTimeSnapshot(abstract_values)

    def _visit_loop(self, node, path: _CallGraphPath) -> CompileTimeSnapshot:
        """Select concrete iteration or runtime widening with the same target shadowing."""
        self._visit(node.iter, path)
        # Loop targets are lexical bindings, never reads of same-named outer constants.
        runtime_repeat = (
            isinstance(node.iter, ast.Call)
            and isinstance(node.iter.func, ast.Name)
            and node.iter.func.id == "repeat_range"
        )
        items = None
        if not runtime_repeat:
            try:
                items = _const_eval(node.iter, path.values)
            except ConstEvalUnavailable:
                pass
        target_names = {target.id for target in ast.walk(node.target) if isinstance(target, ast.Name)}
        scoped = replace(
            path, lexical_owned=frozenset(path.lexical_owned) | target_names,
            callable_aliases=frozenset(path.callable_aliases) - target_names,
        )
        if isinstance(node.target, ast.Name) and isinstance(items, (tuple, list)):
            return self._visit_static_loop(node, path, scoped, items)
        return self._visit_runtime_loop(node, path, scoped, target_names)

    def _visit_call(self, node, path: _CallGraphPath):
        """Record canonical local calls while honoring early lexical-shadowing cutoffs."""
        if (node.func.id in path.lexical_owned
                and node.func.id not in path.callable_aliases):
            return None
        target = resolve_simple_callable(node.func.id, path.environment)
        if target is not UNRESOLVED and target.kind is CallableKind.LOCAL_FUNCTION:
            if not isinstance(target.target, SourceDefinitionRef):
                raise InternalCompilerError("Internal error: graph callable lost its canonical source identity")
            self.edges.add((path.owner, target.target))
        return self._visit_children(node, path)

    def _visit_children(self, node, path: _CallGraphPath):
        """Traverse expression children in the original AST order."""
        for child in ast.iter_child_nodes(node):
            self._visit(child, path)
        return None

    def _visit(self, node, path: _CallGraphPath) -> CompileTimeSnapshot | None:
        """Dispatch reachable expression and statement forms without entering nested definitions."""
        if isinstance(node, ast.FunctionDef):
            return None
        if isinstance(node, ast.If):
            return self._visit_branch(node, path)
        if isinstance(node, ast.For):
            return self._visit_loop(node, path)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            return self._visit_call(node, path)
        return self._visit_children(node, path)

    def _advance_statement(self, statement, values: CompileTimeSnapshot, path: _CallGraphPath, preserve_names) -> CompileTimeSnapshot:
        """Advance assignment facts and append provenance through the existing statement residualizer."""
        append_journal = []
        residual = _preprocess_compile_time(
            (statement,), initial_compile_time=values,
            runtime_range_names=path.runtime_range_names,
            preserve_names=preserve_names,
            append_journal=append_journal,
        )
        for target, _old_length in append_journal:
            path.changes.add(path.provenance.get(id(target), id(target)))
        branch_exit = None
        for retained, before in zip(residual.statements, residual.compile_time_before):
            branch_exit = self._visit(retained, replace(path, values=before.values))
        return branch_exit if branch_exit is not None else cast(CompileTimeSnapshot, residual.final_compile_time)

    def _visit_block(self, statements, path: _CallGraphPath) -> CompileTimeSnapshot:
        """Visit statements in order using the established CT residualizer.

        A selected compile-time branch publishes its writes to subsequent
        siblings, while whole-block residualization conservatively invalidates
        retained branch writes. Each statement therefore starts from its
        preceding state; expression semantics still belongs to CT evaluation.
        """
        values = (path.values if isinstance(path.values, CompileTimeSnapshot)
                  else CompileTimeSnapshot(path.values))
        # Compute repeat-zone preservation for the whole block, not each statement.
        preserve_names = _repeat_range_state_names(statements, runtime_range_names=path.runtime_range_names)
        for statement in statements:
            values = self._advance_statement(statement, values, path, preserve_names)
        return values

    def _definition_path(self, name, fn):
        """Prepare one definition from captured declarations with independent CT origins."""
        inventory = collect_function_lexical_inventory(fn, self.resolved.definition_refs)
        body, aliases = collect_source_definition_aliases(
            fn.body, self.definitions, require_local_assignment_order=True,
            verified_local_aliases=inventory.source_aliases,
        )
        local_functions = dict(self.definitions)
        local_refs = dict(self.resolved.definition_refs)
        for alias, canonical in aliases.items():
            local_functions[alias] = self.snapshot.definitions[canonical]
            local_refs[alias] = self.snapshot.definition_ref(canonical)
        env = CallableEnvironment(self.base.callable_builtins, local_functions, {},
                                  local_definition_refs=local_refs)
        initial = detached_compile_time_mapping(self.resolved.preprocessed.final_compile_time.values)
        runtime_range_names = tuple(arg.arg for arg in fn.args.args if arg.arg != "__inline__")
        for local in inventory.owned_names:
            initial.pop(local, None)
        provenance = {}
        for value in initial.values():
            for origin in _container_ids(value):
                provenance[origin] = origin
        return body, _CallGraphPath(
            owner=self.snapshot.definition_ref(name), environment=env, values=initial,
            runtime_range_names=runtime_range_names, provenance=provenance, changes=set(),
            lexical_owned=inventory.owned_names, callable_aliases=frozenset(inventory.source_aliases),
        )

    def _finish(self, all_definitions) -> SourceCallGraph:
        """Freeze ordered vertices and edges, then preserve caller-to-callee cycle diagnostics."""
        ordered_edges = tuple(sorted(self.edges, key=lambda pair: (pair[0].name, pair[1].name)))
        vertices = tuple(self.snapshot.definition_ref(name) for name, _ in all_definitions)
        graph = SourceCallGraph(vertices, ordered_edges)
        # This sorter only validates cycles; graph entry selection uses the original edges.
        sorter = TopologicalSorter()
        for vertex in vertices:
            sorter.add(vertex)
        for caller, callee in ordered_edges:
            sorter.add(caller, callee)
        try:
            sorter.prepare()
        except CycleError as exc:
            # graphlib tracks predecessor edges; reverse to display caller -> callee.
            cycle = reversed(exc.args[1])
            raise CompileError(
                "Recursive module definitions: " + " -> ".join(item.name for item in cycle)
            ) from exc
        return graph

    def run(self) -> SourceCallGraph:
        """Traverse the captured revision and select graph entries without source I/O."""
        all_definitions = list(self.snapshot.definitions.items()) + [
            (f"{decl.typ.name}.{name}", fn) for decl in self.snapshot.classes.values() for name, fn in decl.methods.items()
        ]
        for name, fn in all_definitions:
            body, path = self._definition_path(name, fn)
            self._visit_block(body, path)
        return self._finish(all_definitions)


def resolve_source_call_graph(resolved: ResolvedSourceModule) -> SourceCallGraph:
    """Resolve function edges through the same CallableEnvironment name resolver.

    Imports and top-level calls are not edges. Locally declared aliases share
    the canonical SourceDefinitionRef and known compile-time branches are pruned.
    """
    return _SourceCallGraphBuilder(resolved).run()


def resolve_source_module(
    snapshot: SourceModuleSnapshot,
    *,
    inherited_definitions: Mapping[str, ast.FunctionDef] | None = None,
) -> ResolvedSourceModule:
    """Collect all declarations, then preprocess only the module's statements.

    Collision checks against imported and reserved names remain with the
    frontend's existing authoritative binding validation before this call.
    """
    definitions = dict(inherited_definitions or {})
    for name, fn in snapshot.definitions.items():
        if name in definitions and definitions[name] is not fn:
            raise CompileError(
                f"Duplicate function {name!r} at line {fn.lineno}, "
                f"column {fn.col_offset + 1}"
            )
        definitions[name] = fn
    runtime, aliases = collect_source_definition_aliases(snapshot.statements, definitions)
    refs = {name: SourceDefinitionRef(snapshot.module_id, name) for name in definitions}
    for alias, canonical in aliases.items():
        if alias in refs:
            raise CompileError(f"Source alias {alias!r} conflicts with a declared function")
        refs[alias] = SourceDefinitionRef(snapshot.module_id, canonical)
    preprocessed = _preprocess_compile_time(runtime)
    return ResolvedSourceModule(snapshot, refs, preprocessed, {alias: refs[alias] for alias in aliases})


def _validate_source_module_tree(source: str, module_id: ModuleId):
    """Parse and validate root directives before collecting declaration records."""
    if not isinstance(module_id, ModuleId):
        raise TypeError("module_id must be ModuleId")
    tree = _parse_source_tree(source)
    validate_root_inputs(tree.body, allowed=module_id.kind in _ROOT_KINDS,
                         source=source, module_kind=module_id.kind)
    validate_root_outputs(tree.body, allowed=module_id.kind in {'ROOT_TEXT', 'LOCAL', 'EXAMPLES'},
                          source=source)
    return tree


def _capture_source_declarations(tree, module_id: ModuleId):
    """Capture original declaration nodes in order and validate namespace collisions."""
    imports = []
    functions = {}
    classes = {}
    assignments = []
    statements = []
    for statement in tree.body:
        if isinstance(statement, ast.ImportFrom):
            imports.append(statement)
        elif isinstance(statement, ast.FunctionDef):
            validate_function_parameters(statement, allow_class_annotations=True)
            if statement.name in functions or statement.name in classes:
                raise CompileError(
                    f"Duplicate function {statement.name!r} at "
                    f"line {statement.lineno}, column {statement.col_offset + 1}"
                )
            functions[statement.name] = statement
        elif isinstance(statement, ast.ClassDef):
            if statement.name in functions or statement.name in classes:
                raise CompileError(f"Duplicate declaration {statement.name!r} at line {statement.lineno}")
            classes[statement.name] = parse_class_declaration(statement, module_id)
        else:
            statements.append(statement)
            if isinstance(statement, ast.Assign):
                assignments.append(statement)
    for statement in imports:
        for alias in statement.names:
            if (alias.asname or alias.name) in classes:
                raise CompileError(f"Class name conflicts with import: {alias.asname or alias.name}")
    if classes:
        _validate_registered_name_bindings(
            tree.body, {name: "class type" for name in classes},
            top_level_function_names=functions,
        )
    return imports, functions, classes, assignments, statements


def parse_source_module(source: str, module_id: ModuleId) -> SourceModuleSnapshot:
    """Parse one exact source revision and collect all declarations before lowering.

    Imports and definitions are separated from statements without relocating
    them or creating synthetic source. Duplicate declarations fail with the
    second declaration's original source position.
    """
    tree = _validate_source_module_tree(source, module_id)
    imports, functions, classes, assignments, statements = _capture_source_declarations(tree, module_id)
    return SourceModuleSnapshot(
        module_id=module_id, source=source, tree=tree,
        imports=tuple(imports), definitions=functions,
        compile_time_candidates=tuple(assignments), statements=tuple(statements), classes=classes,
    )


__all__ = [
    "ResolvedSourceModule", "SourceModuleSnapshot", "SourceCallGraph",
    "collect_source_definition_aliases", "resolve_source_call_graph",
    "parse_source_module", "resolve_source_module",
]
