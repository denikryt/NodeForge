# Architecture

NodeForge compiles `.nf` source into Blender Geometry Nodes. Source analysis
produces typed intermediate representation (IR); the physical backend turns
that representation into native node trees. Public authoring APIs are exported
from the package root and the `extension_*` facades.

## Compilation pipeline

1. UI operators obtain the source and exact target through `workflow/`.
   `compile_to_target` prepares the source before provisioning a missing target.
2. `environment/` resolves package, Local and Examples selections.
   A resolved environment freezes the selected records for an attempt.
   `SourceCallableSession` shares source snapshots and callable preparation
   through recursive compilation.
3. `semantic/` validates declarations, bindings, compile-time values and runtime
   capabilities, then constructs typed IR. `SourceModuleSnapshot` and
   `ClassDeclaration` are defined in `semantic/source_snapshots.py`.
4. `workflow/` coordinates publication. `BlenderGroupBuildRequest` carries the
   prepared compilation into `blender/`, where IR lowering builds native nodes,
   interfaces and function groups.
5. `BlenderGroupBuildTransaction` owns candidate allocations and publication.
   Before publication it can discard owned candidates. Once native remapping
   starts, a failure preserves the durable state and its recovery diagnostic;
   the operator retains an Undo step when the outcome may have mutated Blender.

## Owners and import boundaries

| Owner | Responsibility |
| --- | --- |
| `core/` | Shared identities, types, errors, detached contracts and validation |
| `mesh_compute/` | Blender-independent callback declarations and buffer contracts |
| `semantic/` | Source analysis, compile-time evaluation, callable contracts and IR |
| `extensions/interface.py` | Normalize extension declarations |
| `extensions/registry.py` | Resolve extension owners and capture owner code |
| `environment/` | Package inventory, catalogs and resolved external selections |
| `blender/` | Native nodes, sockets, group authority, resources and Mesh Compute runtime |
| `workflow/` | Source selection, compilation orchestration and target publication |
| `editor/` | Assistance, symbols, signatures and editor interaction |
| `ui/` | Blender properties, operators, panels and registration |

`pyproject.toml` defines the ordered layers and ten Import-linter contracts.
Internal modules import canonical owners. Public root facades serve extension
authors; internal code uses the underlying owner modules. The contracts inspect
indirect dependencies, local imports and `TYPE_CHECKING` imports.

Four local imports in `semantic/source_callable_session.py` support recursive
compilation through `group` and `function_bodies`. They remain within the
semantic owner. Physical helpers also use local imports where needed to preserve
ordinary CPython imports without `bpy`. Run the boundary tests to check module
initialization cycles as well as the Import-linter contracts.

## Extending the compiler

- For a language operation, put validation and IR construction in `semantic/`
  and native realization in `blender/`. Keep general detached contracts in
  `core/`. Add tests for both the accepted form and rejected inputs, plus a
  Blender test when physical output changes.
- For a Python extension, declare the interface and owner-relative implementation
  references described in [Extension API V2](EXTENSION_API_V2.md). Semantic code
  uses `RuntimeRef`; physical implementations receive `ExtensionBackendContext`
  and physical values. Generated IDs belong to the context's resource transaction.
- For Mesh Compute, declare the callback through `mesh_compute/`; native modifier
  state and transports belong to `blender/mesh_compute/`. See
  [Local Mesh Compute](LOCAL_MESH_COMPUTE.md).

Preserve public identities, serialized metadata and native ownership when
changing an implementation. Update the focused regression targets listed in
[the coverage map](../tests/COVERAGE_MAP.md).

## State and diagnostics

`_EditorRuntimeState` owns completion caches and registration flags.
`_EditorHistoryState` stores root names, UUIDs and native identity numbers;
failed-publication recovery is consumed once and invalidated at lifecycle
boundaries. These objects follow Blender's callback lifecycle.

Best-effort fallbacks log context and the original traceback. Failure to register
a deferred resource-cleanup timer logs a warning; conversion, equality and
secondary display failures log at debug level. Primary compilation errors retain
their existing diagnostic and recovery classification.

## Terms

- **Owner:** module or package responsible for a contract and its implementation.
- **Snapshot:** selected source or environment data reused during one attempt.
- **IR:** typed operations connecting semantic analysis to physical realization.
- **Authority:** the eligible native group representing a logical compilation.
- **Publication:** making prepared candidate groups live for native consumers.
- **Point of no return:** the start of native remapping, after which failure can
  leave durable changes that require Blender Undo.

See [Testing NodeForge](TESTING.md) for quality gates and validation commands.
