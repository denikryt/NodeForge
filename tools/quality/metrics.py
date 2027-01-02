"""Report and enforce runtime size, exception, state and annotation limits."""

import argparse
import ast
from collections.abc import Iterator
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
OWNERS = ('core', 'environment', 'mesh_compute', 'semantic', 'workflow', 'blender', 'extensions', 'editor', 'ui')
MAX_FUNCTION_LENGTH = 147
TOTAL_LENGTH_EXCESS = 117
EXCEPT_EXCEPTION_COUNT = 143
GLOBAL_COUNT = 3
OUTER_OVER_100 = 4
OUTER_OVER_50 = 60
MIN_RETURN_COVERAGE = 80
PUBLIC_FILES = (
    'extension_annotations.py', 'core/nf_types.py', 'core/extension_result_api.py',
    'core/extension_semantic_api.py', 'mesh_compute/__init__.py', 'blender/extension_context.py',
)


def raise_error(error: OSError) -> None:
    """Propagate directory traversal errors."""
    raise error


def runtime_files(root: Path) -> Iterator[Path]:
    """Yield runtime Python sources once, excluding tools, tests, stubs and caches."""
    yield from sorted(p for p in root.iterdir() if p.suffix == '.py' and not p.is_dir())
    for name in OWNERS:
        directory = root / name
        if directory.exists():
            for folder, dirs, files in directory.walk(on_error=raise_error):
                dirs[:] = sorted(d for d in dirs if d != '__pycache__')
                yield from (folder / f for f in sorted(files) if f.endswith('.py'))


def nodes_with_ancestry(node: ast.AST, nested: bool = False) -> Iterator[tuple[ast.AST, bool]]:
    """Yield AST nodes with their function-ancestor flag."""
    yield node, nested
    for child in ast.iter_child_nodes(node):
        yield from nodes_with_ancestry(child, nested or isinstance(node, FUNCTIONS))


def complete_signature(node: ast.FunctionDef | ast.AsyncFunctionDef, *, method: bool = False) -> bool:
    """Require explicit argument and return types, exempting an implicit self/cls receiver."""
    positional = [*node.args.posonlyargs, *node.args.args]
    static = any(isinstance(d, ast.Name) and d.id == 'staticmethod' for d in node.decorator_list)
    if method and not static and positional and positional[0].arg in {'self', 'cls'}:
        positional = positional[1:]
    arguments = [*positional, *node.args.kwonlyargs]
    arguments += [arg for arg in (node.args.vararg, node.args.kwarg) if arg is not None]
    return node.returns is not None and all(arg.annotation is not None for arg in arguments)


def public_signatures(tree: ast.Module, path: str) -> list[tuple[str, bool]]:
    """Inspect explicit public declarations in canonical API owners without importing them."""
    signatures = []
    for node in tree.body:
        if isinstance(node, FUNCTIONS) and not node.name.startswith('_'):
            signatures.append((node.name, complete_signature(node)))
        elif isinstance(node, ast.ClassDef):
            if path == 'blender/extension_context.py':
                selected = node.name in {'ExtensionBackendContext', 'ExtensionBackendValue'}
            else:
                selected = not node.name.startswith('_') or path == 'extension_annotations.py'
            if selected:
                for method in node.body:
                    if isinstance(method, FUNCTIONS):
                        signatures.append((f'{node.name}.{method.name}', complete_signature(method, method=True)))
    return signatures


def measure(root: Path) -> dict:
    """Compute all gates from one parsed runtime inventory."""
    files = list(runtime_files(root))
    if not files:
        raise ValueError('empty runtime scope')
    functions = []
    coverage = {owner: [0, 0] for owner in ('root', *OWNERS)}
    exceptions = globals_ = empty_handlers = 0
    public = {}
    for path in files:
        relative = path.relative_to(root)
        owner = relative.parts[0] if len(relative.parts) > 1 else 'root'
        tree = ast.parse(path.read_bytes(), filename=str(path))
        if relative.as_posix() in PUBLIC_FILES:
            public[relative.as_posix()] = public_signatures(tree, relative.as_posix())
        for node, nested in nodes_with_ancestry(tree):
            if isinstance(node, FUNCTIONS):
                length = node.end_lineno - node.lineno + 1
                functions.append((length, nested, f'{relative}:{node.lineno} {node.name}'))
                coverage[owner][0] += node.returns is not None
                coverage[owner][1] += 1
            elif isinstance(node, ast.ExceptHandler):
                types = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
                exceptions += any(isinstance(t, ast.Name) and t.id == 'Exception' for t in types)
                broad = node.type is None or any(isinstance(t, ast.Name) and t.id in {'Exception', 'BaseException'} for t in types)
                empty = all(isinstance(stmt, ast.Pass) or (isinstance(stmt, ast.Expr)
                            and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, (str, type(Ellipsis))))
                            for stmt in node.body)
                empty_handlers += broad and empty
            elif isinstance(node, ast.Global):
                globals_ += 1
    longest = max(functions, key=lambda f: f[0], default=(0, False, 'none'))
    values = {
        'MAX_FUNCTION_LENGTH': longest[0],
        'TOTAL_LENGTH_EXCESS': sum(max(0, f[0] - 100) for f in functions),
        'EXCEPT_EXCEPTION_COUNT': exceptions, 'GLOBAL_COUNT': globals_,
        'OUTER_OVER_100': sum(f[0] > 100 and not f[1] for f in functions),
        'OUTER_OVER_50': sum(f[0] > 50 and not f[1] for f in functions),
        'EMPTY_BROAD_HANDLERS': empty_handlers,
    }
    return dict(values=values, longest=longest[2], functions=functions, coverage=coverage, public=public)


def report(measurements: dict, *, check: bool) -> bool:
    """Print the shared measurements and return whether enforcement failed."""
    failed = False
    limits = dict(MAX_FUNCTION_LENGTH=MAX_FUNCTION_LENGTH, TOTAL_LENGTH_EXCESS=TOTAL_LENGTH_EXCESS,
                  EXCEPT_EXCEPTION_COUNT=EXCEPT_EXCEPTION_COUNT, GLOBAL_COUNT=GLOBAL_COUNT,
                  OUTER_OVER_100=OUTER_OVER_100, OUTER_OVER_50=OUTER_OVER_50, EMPTY_BROAD_HANDLERS=0)
    for name, value in measurements['values'].items():
        print(f'{name}: {value} (limit {limits[name]})')
        if value > limits[name]:
            failed = True
            if check:
                print(f'Exceeded {name}: {value} > {limits[name]}', file=sys.stderr)
    print(f"Longest function: {measurements['longest']}")
    for threshold in (50, 100):
        total = sum(length > threshold for length, _nested, _location in measurements['functions'])
        outer = sum(length > threshold and not nested for length, nested, _location in measurements['functions'])
        print(f'Functions >{threshold} lines: {total} (without function ancestor: {outer})')
    for owner, (annotated, total) in measurements['coverage'].items():
        percent = 100 * annotated / total if total else 0
        print(f'Return coverage {owner}: {annotated}/{total} ({percent:.1f}%, minimum {MIN_RETURN_COVERAGE}%)')
        if not total or annotated * 100 < MIN_RETURN_COVERAGE * total:
            failed = True
    for path in PUBLIC_FILES:
        signatures = measurements['public'].get(path, [])
        missing = [name for name, complete in signatures if not complete]
        print(f'Public signatures {path}: {len(signatures) - len(missing)}/{len(signatures)}')
        if not signatures or missing:
            failed = True
            if check:
                print(f'Incomplete public scope {path}: {missing or "missing or empty scope"}', file=sys.stderr)
    return check and failed


def main() -> int:
    """Run report or check mode, rejecting unreadable or empty inventories."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', choices=('check', 'report'))
    mode = parser.parse_args().mode
    try:
        measurements = measure(ROOT)
    except (OSError, SyntaxError, ValueError) as error:
        print(f'metrics: {error}', file=sys.stderr)
        return 1
    return int(report(measurements, check=mode == 'check'))


if __name__ == '__main__':
    sys.exit(main())
