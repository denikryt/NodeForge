# Tests

[Run tests and checks](../dev/TESTING.md).

## Directories

- [unit/](unit/) — tests run by ordinary CPython, without Blender. Includes
  compiler semantics, package discovery, editor intelligence, architecture checks
  and Blender helpers that can be tested with Python doubles.
- [blender/](blender/) — tests run inside Blender for native nodes, sockets,
  datablocks, modifiers, publication, registration and UI integration. This
  directory also contains standalone UI checks, save/reopen scripts and benchmarks.
- [blender/expression_characterization/](blender/expression_characterization/) —
  source-to-Blender comparisons against saved observable results.
- [cases/scripts/](blender/expression_characterization/cases/scripts/) — `.nf`
  source inputs for characterization cases.
- [cases/expected/](blender/expression_characterization/cases/expected/) — expected
  JSON results, matched to source files by case ID.
- [cases/local/](blender/expression_characterization/cases/local/) and
  [cases/packages/](blender/expression_characterization/cases/packages/) — Local
  and package sources used by characterization cases.

## Shared files

- [conftest.py](conftest.py) makes the checkout importable by pytest.
- [blender/conftest.py](blender/conftest.py) requires `bpy`, marks Blender tests
  and isolates their package inventory.
- [run_pytest_in_blender.py](run_pytest_in_blender.py) runs pytest inside Blender
  and forwards arguments after `--`.
- `*_fixture.py` and [blender/helpers.py](blender/helpers.py) contain reusable
  test setup and helpers. Individual test modules also define their own fixtures.
- [cases/manifest.json](blender/expression_characterization/cases/manifest.json)
  registers characterization case IDs, expected outcomes, descriptions and tags.
- [expression_characterization/harness.py](blender/expression_characterization/harness.py)
  validates those cases, records baselines and compares results.

## Add a test

- Choose `unit/` when the behavior can be exercised without Blender; choose
  `blender/` when it requires real Blender objects or operations.
- Add the case to the existing file for that behavior. For a separate topic,
  create `test_<topic>.py` with functions named `test_<behavior>` so pytest collects
  them. Name a regression after the behavior it protects.
- Keep setup beside the test. Extract a shared fixture or helper when several
  tests need the same setup.
- For a characterization case, add its manifest entry, `.nf` input and reviewed
  expected JSON result under the same case ID. Put dependencies in `cases/local/`
  or `cases/packages/` as needed.

## Find tests

From the repository root, search filenames by topic:

```sh
rg --files tests | rg 'reload|publication'
```

Search test code for a function, type or diagnostic:

```sh
rg -n 'analyze_group_source|Unsupported function' tests
```

List collected unit tests without executing them; narrow the path to a file when
needed:

```sh
python -m pytest tests/unit --collect-only -q
```
