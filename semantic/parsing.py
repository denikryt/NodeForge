"""AST parsing and lightweight script inspection helpers."""

from __future__ import annotations

from collections.abc import Collection, Iterable, Iterator, Mapping

import ast
from dataclasses import dataclass

from . import builtin_registry
from .constants import _ALLOWED_CONSTS, TYPE_TOKEN_NAMES
from .consteval import ConstEvalUnavailable, _const_eval
from ..core.errors import CompileError


@dataclass(frozen=True)
class FunctionImport:
    """One source-level catalog import binding request."""

    module: str
    canonical_name: str | None
    exposed_name: str | None
    is_star: bool = False
    has_explicit_alias: bool = False


@dataclass(frozen=True)
class PackageImport:
    """One source-level package namespace import binding request."""

    import_name: str
    exposed_name: str


def annotation_path(annotation: ast.AST | None) -> tuple[str, ...] | None:
    """Return the qualified identifier path of a type annotation, or None."""
    if isinstance(annotation, ast.Name):
        return (annotation.id,)
    if isinstance(annotation, ast.Attribute):
        parent = annotation_path(annotation.value)
        if parent is not None:
            return (*parent, annotation.attr)
    return None


def class_store_target(target: ast.expr) -> tuple[str, tuple[str, ...]]:
    """Extract the existing root name and nonempty field path of a store target."""
    path = annotation_path(target)
    if path is None or len(path) < 2:
        raise CompileError("Class field assignment requires a name-rooted attribute path")
    return path[0], path[1:]


def _target_binding_names(target: ast.expr) -> Iterator[str]:
    """Yield simple names bound by a supported assignment/loop target."""
    if isinstance(target, ast.Name):
        yield target.id
        return
    if isinstance(target, ast.Attribute):
        yield class_store_target(target)[0]
        return
    if isinstance(target, (ast.Tuple, ast.List)):
        for item in target.elts:
            yield from _target_binding_names(item)


def _reject_type_token_binding(name: str, context: str) -> None:
    if name in TYPE_TOKEN_NAMES:
        raise CompileError(f"Type token {name} is reserved and may only be used in node(...) type declarations")


def _validate_no_type_token_bindings(stmts: Iterable[ast.stmt]) -> None:
    """Reject bindings that would shadow raw-node type tokens."""
    def visit_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                for name in _target_binding_names(target):
                    _reject_type_token_binding(name, "assignment")
            return
        if isinstance(stmt, ast.AugAssign):
            for name in _target_binding_names(stmt.target):
                _reject_type_token_binding(name, "augmented assignment")
            return
        if isinstance(stmt, ast.For):
            for name in _target_binding_names(stmt.target):
                _reject_type_token_binding(name, "for target")
            for sub in stmt.body:
                visit_stmt(sub)
            for sub in stmt.orelse:
                visit_stmt(sub)
            return
        if isinstance(stmt, ast.If):
            for sub in stmt.body:
                visit_stmt(sub)
            for sub in stmt.orelse:
                visit_stmt(sub)
            return
        if isinstance(stmt, ast.FunctionDef):
            _reject_type_token_binding(stmt.name, "function name")
            args = stmt.args
            for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
                _reject_type_token_binding(arg.arg, "function parameter")
            if args.vararg is not None:
                _reject_type_token_binding(args.vararg.arg, "function parameter")
            if args.kwarg is not None:
                _reject_type_token_binding(args.kwarg.arg, "function parameter")
            # Local function bodies are parsed and compiled later, but accepted binding
            # positions inside them must obey the same global reservation contract.
            for sub in stmt.body:
                visit_stmt(sub)

    for stmt in stmts:
        visit_stmt(stmt)


def _validate_source_statement(stmt: ast.stmt) -> None:
    """Validate nested declarations and the supported top-level statement forms."""
    if not isinstance(stmt, ast.ImportFrom):
        for nested in ast.walk(stmt):
            if nested is stmt:
                continue
            if isinstance(nested, ast.ClassDef):
                raise CompileError("Class declarations are only supported at top level")
            if isinstance(nested, (ast.Import, ast.ImportFrom)):
                raise CompileError("Import statements are only supported at top level")
    if isinstance(stmt, ast.Assign):
        if len(stmt.targets) != 1 or not isinstance(stmt.targets[0], (ast.Name, ast.Tuple, ast.List, ast.Attribute)):
            raise CompileError("Assignment supports one name, class field path or one flat unpacking target")
    elif isinstance(stmt, ast.ImportFrom):
        if stmt.level != 0:
            raise CompileError("Import statements must use absolute NodeForge namespaces")
        if stmt.module == "functions":
            raise CompileError(
                "The 'functions' source namespace was removed; import the owning package with "
                "'from packages import <package>'"
            )
        if stmt.module not in {"packages", "examples", "local"} and not any((stmt.module or "").startswith(ns + ".") for ns in ("local", "examples")):
            raise CompileError("Only 'from packages/examples/local import name' imports are supported")
        if not stmt.names:
            raise CompileError("Import statement must name at least one entry")
        for alias in stmt.names:
            if alias.name == "*":
                if (stmt.module or "").startswith(("local.", "examples.")):
                    raise CompileError("Directory star imports are not supported; import members explicitly")
                if stmt.module == "packages":
                    raise CompileError(
                        "from packages import * is not supported; import package namespaces explicitly"
                    )
                if alias.asname is not None:
                    raise CompileError("Function star imports cannot use aliases")
                continue
            if not isinstance(alias.name, str) or not alias.name:
                raise CompileError("Imports must use simple names")
            if alias.asname is not None and not alias.asname:
                raise CompileError("Import aliases must be non-empty names")


def _parse_source_tree(source: str) -> ast.Module:
    """Parse and validate one source without losing original source offsets."""
    source = source if source is not None else ""
    if not source.strip():
        raise CompileError("Script is empty")
    try:
        tree = ast.parse(source, mode="exec")
    except SyntaxError as exc:
        raise CompileError(str(exc)) from exc
    for statement in tree.body:
        if isinstance(statement, ast.Import):
            raise CompileError(
                "Direct 'import' statements are unsupported; use "
                "'from examples import name' or the corresponding local/package import instead."
            )
    allowed = (ast.Assign, ast.AugAssign, ast.Expr, ast.For, ast.If, ast.FunctionDef, ast.ClassDef, ast.ImportFrom)
    if not tree.body or any(not isinstance(stmt, allowed) for stmt in tree.body):
        raise CompileError("Only function imports, assignments, function/class definitions, for/if blocks, and expression/call statements are supported")
    _validate_no_type_token_bindings(tree.body)
    for stmt in tree.body:
        _validate_source_statement(stmt)
    return tree


def _parse_source(source: str) -> list[ast.stmt]:
    """Return validated top-level statements with original source locations."""
    return _parse_source_tree(source).body


def _extract_function_imports(
    stmts: Iterable[ast.stmt],
) -> tuple[list[ast.stmt], list[FunctionImport], list[PackageImport]]:
    """Return residual statements, catalog imports, and package namespace imports."""
    body = []
    imports = []
    package_imports = []
    for stmt in stmts:
        if isinstance(stmt, ast.ImportFrom):
            if stmt.module == "packages":
                for alias in stmt.names:
                    package_imports.append(PackageImport(alias.name, alias.asname or alias.name))
                continue
            for alias in stmt.names:
                if alias.name == "*":
                    imports.append(FunctionImport(stmt.module, None, None, is_star=True))
                else:
                    imports.append(FunctionImport(
                        stmt.module, alias.name, alias.asname or alias.name,
                        has_explicit_alias=alias.asname is not None,
                    ))
        elif not isinstance(stmt, ast.ClassDef):
            body.append(stmt)
    return body, imports, package_imports


def _assigned_names(stmts: Iterable[ast.stmt]) -> set[str]:
    """Return names assigned by statements, including if/for bodies.

    This is used only to avoid treating local variables as implicit group
    inputs. It deliberately does not descend into nested function definitions;
    those are compiled as separate node groups with their own input scan.
    """
    names = set()

    def visit_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                names.update(_target_binding_names(target))
            return
        if isinstance(stmt, ast.AugAssign):
            if isinstance(stmt.target, ast.Name):
                names.add(stmt.target.id)
            return
        if isinstance(stmt, ast.For):
            if isinstance(stmt.target, ast.Name):
                names.add(stmt.target.id)
            elif isinstance(stmt.target, (ast.Tuple, ast.List)):
                for elt in stmt.target.elts:
                    if isinstance(elt, ast.Name):
                        names.add(elt.id)
            for sub in stmt.body:
                visit_stmt(sub)
            for sub in stmt.orelse:
                visit_stmt(sub)
            return
        if isinstance(stmt, ast.If):
            for sub in stmt.body:
                visit_stmt(sub)
            for sub in stmt.orelse:
                visit_stmt(sub)
            return
        if isinstance(stmt, ast.FunctionDef):
            return

    for stmt in stmts:
        visit_stmt(stmt)
    return names


def _binding_names(stmts: Iterable[ast.stmt]) -> set[str]:
    """Return source-level local bindings that cannot share import names."""
    names = set()

    def visit_stmt(stmt: ast.stmt) -> None:
        if isinstance(stmt, ast.Assign):
            for target in stmt.targets:
                names.update(_target_binding_names(target))
            return
        if isinstance(stmt, ast.AugAssign):
            names.update(_target_binding_names(stmt.target))
            return
        if isinstance(stmt, ast.For):
            names.update(_target_binding_names(stmt.target))
            for sub in stmt.body:
                visit_stmt(sub)
            for sub in stmt.orelse:
                visit_stmt(sub)
            return
        if isinstance(stmt, ast.If):
            for sub in stmt.body:
                visit_stmt(sub)
            for sub in stmt.orelse:
                visit_stmt(sub)
            return
        if isinstance(stmt, ast.FunctionDef):
            names.add(stmt.name)
            for arg in stmt.args.args:
                names.add(arg.arg)
            for arg in stmt.args.posonlyargs:
                names.add(arg.arg)
            for arg in stmt.args.kwonlyargs:
                names.add(arg.arg)
            if stmt.args.vararg is not None:
                names.add(stmt.args.vararg.arg)
            if stmt.args.kwarg is not None:
                names.add(stmt.args.kwarg.arg)
            for sub in stmt.body:
                visit_stmt(sub)
            return

    for stmt in stmts:
        visit_stmt(stmt)
    return names


def _builtin_names() -> set[str]:
    return set(builtin_registry.BUILTIN_NAMES) | {"output", "store", "panel"}



def _collect_external_names(
    node: ast.AST, assigned: Collection[str], names: set[str], extra_builtin_names: Collection[str] | None = None,
    consts: Mapping[str, object] | None = None,
) -> None:
    """Collect names that should become implicit numeric inputs.

    User library import aliases are passed in as extra builtins so calls such as
    my_function(...) are not mistaken for external input variables.
    """
    builtin_names = _builtin_names()
    extra_builtin_names = extra_builtin_names or set()
    consts = consts or {}
    if isinstance(node, ast.JoinedStr):
        try:
            _const_eval(node, consts)
        except ConstEvalUnavailable:
            pass
        else:
            return
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        # Direct-call names denote callables, not implicit runtime numeric
        # inputs. Attribute calls stay on the generic traversal path so their
        # receiver remains discoverable (for example ``obj.info()`` -> obj).
        for arg in node.args:
            _collect_external_names(arg, assigned, names, extra_builtin_names, consts)
        for keyword in node.keywords:
            _collect_external_names(keyword.value, assigned, names, extra_builtin_names, consts)
        return
    if isinstance(node, ast.Name):
        if (
            isinstance(node.ctx, ast.Load)
            and node.id not in assigned
            and node.id not in builtin_names
            and node.id not in _ALLOWED_CONSTS
            and node.id not in TYPE_TOKEN_NAMES
            and node.id not in extra_builtin_names
        ):
            names.add(node.id)
        return
    for child in ast.iter_child_nodes(node):
        _collect_external_names(child, assigned, names, extra_builtin_names, consts)


def _collect_inputs(
    stmts: Iterable[ast.stmt], extra_builtin_names: Collection[str] | None = None,
    consts: Mapping[str, object] | None = None,
) -> list[str]:
    """Return implicit external numeric input names used by the script."""
    assigned = _assigned_names(stmts)
    names = set()
    for stmt in stmts:
        _collect_external_names(stmt, assigned, names, extra_builtin_names or set(), consts or {})
    return sorted(names)


def _literal_string(expr: ast.expr, context: str = "argument", consts: Mapping[str, object] | None = None) -> str:
    """Return a non-empty string from a supported compile-time expression."""
    try:
        value = _const_eval(expr, consts or {})
    except ConstEvalUnavailable as exc:
        raise CompileError(f"Expected a non-empty compile-time string for {context}") from exc
    if isinstance(value, str) and value:
        return value
    raise CompileError(f"Expected a non-empty compile-time string for {context}")


def _is_top_level_call(stmt: ast.stmt, names: Collection[str] | None = None) -> ast.Call | None:
    """Function `_is_top_level_call` used by the NodeForge addon."""
    if not isinstance(stmt, ast.Expr):
        return None
    call = stmt.value
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)):
        return None
    if names is not None and call.func.id not in names:
        return None
    return call


def _top_level_call_name(stmt: ast.stmt) -> str | None:
    """Function `_top_level_call_name` used by the NodeForge addon."""
    call = _is_top_level_call(stmt)
    return call.func.id if call else None


def _needs_geometry_io(stmts: Iterable[ast.stmt]) -> bool:
    """Function `_needs_geometry_io` used by the NodeForge addon."""
    return any(_top_level_call_name(stmt) in {"set_position", "store"} for stmt in stmts)


def normalized_source(source: str) -> str:
    """Return deterministic Python-AST text for NodeForge DSL source."""

    try:
        return ast.dump(ast.parse(source), include_attributes=False)
    except Exception:
        return source


def normalized_statements(stmts) -> str:
    """Return deterministic Python-AST text for a preprocessed statement list."""

    module = ast.Module(body=list(stmts), type_ignores=[])
    return ast.dump(module, include_attributes=False)


__all__ = [
    '_parse_source',
    '_extract_function_imports',
    '_validate_no_type_token_bindings',
    '_assigned_names',
    '_binding_names',
    '_collect_external_names',
    '_collect_inputs',
    '_literal_string',
    '_is_top_level_call',
    '_top_level_call_name',
    '_needs_geometry_io',
    'normalized_source',
    'normalized_statements',
]