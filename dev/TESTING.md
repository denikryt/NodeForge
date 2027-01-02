# Testing

Run commands in Bash from a checkout named `NodeForge`.
CI uses CPython 3.13.13 and Blender 5.2.0.

Find tests by feature in the [test index](../tests/README.md).

## Preparation

Activate your test environment and install the pinned dependencies if needed:

```sh
source /path/to/venv/bin/activate
python -m pip install -r requirements-test.txt
python -m pip check
```

Make this checkout available to Python imports:

```sh
export PYTHONPATH="$(dirname "$PWD")"
```

## Full test suites

Run all unit tests in ordinary Python:

```sh
python -m pytest tests/unit -q
```

Prepare Blender's test dependencies and temporary user directories. Set `BLENDER`
to your existing executable. The temporary directory keeps test settings separate
from your normal Blender configuration:

```sh
BLENDER=/absolute/path/to/blender
work=$(mktemp -d)
mkdir -p "$work/tmp"
python -m pip install --target "$work/pytest" -c requirements-test.txt pytest
export PYTHONPATH="$(dirname "$PWD"):$work/pytest"
export BLENDER_USER_CONFIG="$work/blender/config"
export BLENDER_USER_SCRIPTS="$work/blender/scripts"
export BLENDER_USER_DATAFILES="$work/blender/datafiles"
export TMPDIR="$work/tmp"
```

Run all Blender tests:

```sh
"$BLENDER" -b --factory-startup --python-use-system-env --python-exit-code 1 \
    --python tests/run_pytest_in_blender.py -- tests/blender -q
```

## Static analysis

These commands inspect source code without running the test suites.

Check runtime lint rules, including function complexity and silent exception handlers:

```sh
ruff check ./*.py core environment mesh_compute semantic workflow blender extensions editor ui
```

Check types in semantic, Blender, workflow and selected core modules against the
committed diagnostic baseline:

```sh
basedpyright
```

Check import-layer contracts, including local and `TYPE_CHECKING` imports:

```sh
lint-imports --no-cache
```

Check function sizes, exception handlers, globals and annotation coverage against
the configured limits:

```sh
python tools/quality/metrics.py check
```

Print the same metrics without enforcing the limits:

```sh
python tools/quality/metrics.py report
```

## Test coverage

Run the unit suite and record which lines and branches it executes in semantic,
core and Blender modules. `COVERAGE_FILE` specifies the raw coverage database;
`coverage.xml` is the report. Both are saved in a temporary directory:

```sh
coverage_dir=$(mktemp -d)
COVERAGE_FILE="$coverage_dir/.coverage" python -m pytest tests/unit \
    --cov=NodeForge.semantic --cov=NodeForge.core --cov=NodeForge.blender \
    --cov-branch --cov-report=term-missing --cov-report=xml:"$coverage_dir/coverage.xml"
```

## Selected tests

Run unit tests whose names match an expression:

```sh
python -m pytest tests/unit -k 'reload' -q
```

Repeat unit tests that failed in the previous run:

```sh
python -m pytest tests/unit --lf -q
```

Run one unit test file; replace the path to select another area:

```sh
python -m pytest tests/unit/test_editor_intelligence.py -q
```

Run one named unit test:

```sh
python -m pytest tests/unit/test_quality_metrics.py::test_complete_scope_passes_both_modes -q
```

Run one Blender test file using the Blender environment prepared above.
Arguments after `--` go to pytest; `-k` and `::test_name` select tests here too:

```sh
"$BLENDER" -b --factory-startup --python-use-system-env --python-exit-code 1 \
    --python tests/run_pytest_in_blender.py -- tests/blender/test_editor_history.py -q
```

## Specialized checks

Check editor Undo/Redo and recovery after a publication error in a real Blender
window. Read the JSON report's `pass` field to determine the result:

```sh
NODEFORGE_ROOT_UPDATE_HISTORY_REPORT="$work/undo.json" \
    "$BLENDER" --factory-startup --python-exit-code 1 \
    --python tests/blender/root_update_undo_redo_ui.py
cat "$work/undo.json"
```

Install a built extension ZIP into an isolated Blender repository and run its
release regressions:

```sh
"$BLENDER" -b --factory-startup --python-use-system-env --python-exit-code 1 \
    --python tests/blender/verify_extension_release.py -- /absolute/path/nodeforge.zip
```

Check generated Nodes sources against the saved Blender specification:

```sh
python tools/nodegen/cli.py generate --check
```

Check that the Nodes coverage reference matches the generated contracts:

```sh
python tools/nodegen/cli.py coverage --check
```
