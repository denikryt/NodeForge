"""Report and guard NodeForge's current runtime AST debt."""

import argparse
import ast
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)

# Baseline: 10cf05d39d4af56d0db095204d1e363ae498ea45
# NF_QUALITY_BASELINE_DEBT: Current debt ceilings; lower after verified improvements.
MAX_FUNCTION_LENGTH = 413
TOTAL_LENGTH_EXCESS = 2318
EXCEPT_EXCEPTION_COUNT = 146
GLOBAL_COUNT = 10


def raise_error(error):
    """Propagate directory traversal errors."""
    raise error


def runtime_files(root):
    """Yield only runtime Python sources, not tools, tests or caches."""
    yield from sorted(p for p in root.iterdir() if p.suffix == ".py" and not p.is_dir())
    for name in ("core", "environment", "mesh_compute", "semantic", "workflow", "blender", "extensions", "editor", "ui"):
        directory = root / name
        if directory.exists():
            for folder, dirs, files in directory.walk(on_error=raise_error):
                dirs[:] = sorted(d for d in dirs if d != "__pycache__")
                yield from (folder / f for f in sorted(files) if f.endswith(".py"))


def nodes_with_ancestry(node, nested=False):
    """Yield AST nodes with their function-ancestor flag."""
    yield node, nested
    for child in ast.iter_child_nodes(node):
        yield from nodes_with_ancestry(child, nested or isinstance(node, FUNCTIONS))


def measure(root):
    """Measure the four gates and retain function lengths for reporting."""
    files = list(runtime_files(root))
    if not files:
        raise ValueError("empty runtime scope")
    functions = []
    exceptions = globals_ = 0
    for path in files:
        for node, nested in nodes_with_ancestry(ast.parse(path.read_bytes(), filename=str(path))):
            if isinstance(node, FUNCTIONS):
                length = node.end_lineno - node.lineno + 1
                functions.append((length, nested, f"{path.relative_to(root)}:{node.lineno} {node.name}"))
            elif isinstance(node, ast.ExceptHandler):
                types = node.type.elts if isinstance(node.type, ast.Tuple) else [node.type]
                exceptions += any(isinstance(t, ast.Name) and t.id == "Exception" for t in types)
            elif isinstance(node, ast.Global):
                globals_ += 1
    longest = max(functions, key=lambda f: f[0], default=(0, False, "none"))
    values = longest[0], sum(max(0, f[0] - 100) for f in functions), exceptions, globals_
    return values, longest[2], functions


def main():
    """Print metrics and fail check mode when any ceiling is exceeded."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("check", "report"))
    mode = parser.parse_args().mode
    try:
        values, location, functions = measure(ROOT)
    except (OSError, SyntaxError, ValueError) as error:
        print(f"metrics: {error}", file=sys.stderr)
        return 1

    failed = False
    names = ("MAX_FUNCTION_LENGTH", "TOTAL_LENGTH_EXCESS", "EXCEPT_EXCEPTION_COUNT", "GLOBAL_COUNT")
    limits = (MAX_FUNCTION_LENGTH, TOTAL_LENGTH_EXCESS, EXCEPT_EXCEPTION_COUNT, GLOBAL_COUNT)
    for name, value, limit in zip(names, values, limits, strict=True):
        detail = f" ({location})" if name == "MAX_FUNCTION_LENGTH" else ""
        print(f"{name}: {value}{detail} (limit {limit})")
        if mode == "check" and value > limit:
            print(f"Exceeded {name}: {value} > {limit}", file=sys.stderr)
            failed = True
    if mode == "report":
        for threshold in (50, 100):
            total = sum(f[0] > threshold for f in functions)
            outer = sum(f[0] > threshold and not f[1] for f in functions)
            print(f"Functions >{threshold} lines: {total} (without function ancestor: {outer})")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
