# Testing NodeForge

Run these commands in Bash from the root of a checkout named `NodeForge`.
The supported test environment is Linux x64, CPython 3.13.13 and Blender 5.2.0
(with embedded Python 3.13.13 and NumPy 2.3.4).

## Prepare the test environment

Use CPython from outside Blender. Keep the virtual environment, pytest target
and temporary test files outside the checkout: some unit tests scan the
repository's Python sources.

```sh
python3.13 -c 'import sys; assert sys.version_info[:3] == (3, 13, 13)'
work=$(mktemp -d)
python3.13 -m venv "$work/venv"
python="$work/venv/bin/python"
"$python" -m pip install -r requirements-test.txt
"$python" -m pip check
mkdir -p quality-reports "$work/unit-home" "$work/unit-tmp"
```

## Unit tests and coverage

Run the entire unit suite in ordinary CPython, without an installed `bpy`
module. Coverage of `NodeForge.semantic` and `NodeForge.core` includes branches; it is a report,
not a pass/fail threshold.

```sh
(
    export HOME="$work/unit-home" PYTHONPATH="$(dirname "$PWD")"
    export TMPDIR="$work/unit-tmp" TMP="$work/unit-tmp" TEMP="$work/unit-tmp"
    "$python" -m pytest tests/unit --strict-markers -ra \
        --basetemp="$TMPDIR/pytest" --junitxml=quality-reports/unit.xml \
        --cov=NodeForge.semantic --cov=NodeForge.core --cov-branch --cov-report=term-missing \
        --cov-report=xml:quality-reports/coverage-unit.xml
)
```

## Blender tests

Use the official [Blender 5.2.0 Linux x64 binary](https://download.blender.org/release/Blender5.2/).
Set `BLENDER` to its absolute executable path. Install only pytest and its
pinned dependencies into a separate target; do not replace Blender's NumPy.

```sh
BLENDER=/absolute/path/to/blender
"$python" -m pip install --target "$work/pytest" -c requirements-test.txt pytest
mkdir -p "$work/blender-home" "$work/blender-tmp"
(
    export HOME="$work/blender-home"
    export BLENDER_USER_CONFIG="$HOME/config"
    export BLENDER_USER_SCRIPTS="$HOME/scripts"
    export BLENDER_USER_DATAFILES="$HOME/datafiles"
    export TMPDIR="$work/blender-tmp" TMP="$work/blender-tmp" TEMP="$work/blender-tmp"
    export PYTHONPATH="$(dirname "$PWD"):$work/pytest"
    "$BLENDER" -b --factory-startup --python-use-system-env --python-exit-code 1 \
        --python-expr 'import bpy, sys, numpy, pytest, NodeForge; from pathlib import Path; assert bpy.app.version[:3] == (5, 2, 0); assert sys.version_info[:3] == (3, 13, 13); assert numpy.__version__ == "2.3.4"; assert pytest.__version__ == "9.2.0"; assert Path(NodeForge.__file__).resolve() == Path.cwd() / "__init__.py"; print(numpy.__file__, pytest.__file__)' &&
    "$BLENDER" -b --factory-startup --python-use-system-env --python-exit-code 1 \
        --python tests/run_pytest_in_blender.py -- tests/blender --strict-markers -ra \
        --basetemp="$TMPDIR/pytest" --junitxml=quality-reports/blender.xml
)
```

Both suites use the checkout and isolated user directories. Some integration
tests skip when optional reference packages or an installed extension are
absent. Review the skip reasons in pytest's summary. Retain the JUnit and
coverage reports for inspection. Remove the temporary `work` directory when
finished.

## Runtime quality checks

Compilation orchestration lives in `workflow/`: it captures source selections,
prepares semantic compilations and publishes through physical helpers in `blender/`.
Mesh Compute declarations and buffer validation live in `mesh_compute/`;
physical runtime bindings and transports live in `blender/mesh_compute/`.
The public `extension_api.py` re-exports the context and runtime value classes
owned by `blender/extension_context.py`.
Reserved-name validation is shared through `semantic/source_bindings.py`, and
AST path helpers through `semantic/parsing.py`. Native scalar producers live in
`blender/constant_nodes.py`; `blender/input_delivery.py` owns input realization
and vector construction.

Run Import-linter, Ruff, Basedpyright and the metrics script from the checkout root.
Ruff and the metrics script check runtime Python sources: root modules,
`core/`, `environment/`, `mesh_compute/`, `semantic/`, `workflow/`, `blender/`, `extensions/`, `editor/` and `ui/`.

```sh
runtime_dirs=(core/ environment/ mesh_compute/ semantic/ workflow/ blender/ extensions/ editor/ ui/)
"$work/venv/bin/ruff" check ./*.py "${runtime_dirs[@]}"
"$python" tools/quality/metrics.py report
"$python" tools/quality/metrics.py check
"$work/venv/bin/basedpyright"
export PYTHONPATH="$(dirname "$PWD")"
"$work/venv/bin/lint-imports" --no-cache
```

Import-linter checks the ordered owners in `pyproject.toml`: UI, editor,
workflow, Blender, environment, extension registry, extension interface,
semantic analysis, Mesh Compute declarations and core. Imports point toward
lower owners. Forbidden contracts also check indirect paths, function-local
imports and `TYPE_CHECKING` imports, including dependencies on `bpy` and public
API facades. Run the command with the checkout parent on `PYTHONPATH` so that
`NodeForge` resolves to this checkout. Its `.import_linter_cache/` directory is
excluded from Git and extension builds; CI uses `--no-cache`.

The boundary tests retain module-initialization cycle detection, relative
import validation and checks against importing root public aliases from
internal modules. Their production inventory matches Ruff and metrics;
authoring examples, bundled packages, tests and tools have separate checks.

Ruff checks the selected clean rules in `pyproject.toml`. Rules with
pre-existing findings are excluded until addressed separately.

Basedpyright checks `semantic/` and the selected shared contracts in `core/`
configured in `pyproject.toml` in basic mode. Existing diagnostics are tracked in
`.basedpyright/baseline.json`. Run the checker locally and commit removed
baseline entries with their fixes. CI rejects new type errors and stale
baseline entries. Do not add new errors to the baseline.

The metrics check rejects growth in maximum function length, the sum of each
function's length in excess of 100 lines, `except Exception` handlers and
`global` statements.
The report also lists the count of functions longer than 50 and 100 lines,
including nested functions and separately excluding them.

After a verified reduction in debt, lower the applicable constants in
`tools/quality/metrics.py` in a separate commit. Do not automatically update
limits or raise them to make a failing check pass.
