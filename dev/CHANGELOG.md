# Development changelog

## 0.49.51

- Added the `Material` DSL type, `input_material()`, runtime material support in `set_material()`, Material sockets for local/library functions and raw nodes, plus regression tests.

## 0.49.52

- Added the `Object` DSL type, `input_object()`, lazy `obj.info()` configuration, and `.geometry`, `.location`, `.rotation`, and `.scale` Object Info properties across raw, local, and library sockets.

## 0.49.53

- Expanded Object DSL coverage across compile-time validation, lazy state, local/library/raw boundaries, runtime Object Info evaluation, and shared regression suites.

## 0.49.54

- Added multi-value returns for local functions, flat tuple/list unpacking, compile-time tuple indexing, explicit positional parameter type annotations, and Blender regression coverage for the new compiler paths.

## 0.49.55

- Added the modular Minecraft biome example and fixed tuple unpacking inside `repeat_range`, unpack-target implicit input discovery, and type-token capture analysis for local raw-node calls.

## 0.49.56

- Prevented false local-function helper collisions caused by Blender name truncation and added readable function-name labels to local-function call nodes.


## 0.49.57

- Made local-function helper node groups use short readable function titles while keeping helper reuse and updates keyed by ownership metadata rather than datablock names.

## 0.49.58

- Added experimental `capture_attribute()` support for Float, Int, Bool, and Vector fields; Blender also supports Color capture, but NodeForge does not yet implement a Color DSL type.
- Fixed local-function call result binding to use declared output names, preventing stale input sockets from being treated as outputs during Repeat Zone compilation.

## 0.49.59

- Fixed raw-node and local-function socket resolution to reject stale sockets with the wrong direction or declared type during helper updates.
- Tightened `capture_attribute()` implementation around Blender's Capture Attribute API: NodeForge now validates domains before node creation, names the internal mapping as Blender socket types, keeps `Vector` capture on the required `VECTOR` socket type, and covers the new builtin in the public callable-surface contract.
- `capture_attribute()` intentionally supports only the current NodeForge runtime field types: Float, Int, Bool, and Vector. Blender Capture Attribute also has socket/data families such as Color/RGBA, Rotation, Matrix, String, object-like sockets, bundles, closures, and newer domains such as Grease Pencil Layer, but these are not implemented until NodeForge has matching DSL value types and authoring rules.

## 0.49.60

- Added multi-output unpacking for imported local `.nf` groups, allowing assignments such as `a, b = local_group(...)`.
- Added `.nf` file import to the Local section UI, including multi-file import, folder targeting, replacement of existing scripts, and immediate refresh.

## 0.49.61

- Added deletion of saved Local scripts from the Local section UI, with confirmation, catalog-path validation, and immediate refresh.

## 0.49.62

Fixed transactional node-group updates for capture_attribute() by preserving Blender Capture Attribute dynamic capture_items and their sockets during compiler cutover.

## 0.49.64

- Added the `panel()` DSL declaration for grouping node-group inputs into native Blender interface panels, including collapsed panels, root-only validation, identity-safe membership checks, and hierarchy-preserving transactional updates.

## 0.49.65

- Made Local `.nf` dependencies content-addressed snapshots so compiling newer Local sources no longer mutates backing groups used by existing generated nodes; transitive Local source changes produce new snapshots while explicit selected-group updates remain intentional.

## 0.49.66

- Added persistent external Local source folders that are read directly from disk without copying, plus visible Local folder rows and an explicit managed destination for copy/save operations.

## 0.49.67

- Replaced hash-named Local dependency snapshots with fresh Blender-managed datablocks using native `.001`, `.002`, and later suffixes for each new compile, while preserving the existing explicit node-group update behavior.

## 0.49.68

- Reworked the Local UI into a minimal folder browser with navigable directories, current-folder Save/New Folder behavior, and file-or-folder imports that reference external `.nf` sources directly instead of copying them.

## 0.49.69

- Added nested `repeat_range()` support with nested Repeat Zone state propagation, runtime-frame scoping, GeometryBuilder state inheritance, and nested implicit Int count inference.

## 0.49.70

- Fixed nested `repeat_range()` lexical index restoration when an inner Repeat assigns the enclosing loop index, including runtime-`if` branch scopes.

## 0.49.71

- Added nested Repeat Zone transactional-update and save/reopen persistence regression coverage.

## 0.49.72

- Added **Reload from Source** for selected library-backed node groups, preserving root identity and selected-node state while rebuilding from the current catalog source.

## 0.49.73

- Simplified Local external sources to read-only imported folders with explicit **Remove from Local**, added managed file and empty-folder deletion, path-based managed mutations, imported-root overlap checks, and folder-only **Add Folder...** selection.

## 0.49.74

- Restored Local folder row selection by moving folder navigation to a separate arrow action, so managed folders and imported roots can be selected before Delete/Remove.
## 0.49.75

- Removed catalog/filesystem resolution from the NodeForge N-panel redraw path so selected-node UI state changes no longer rescan Local roots or package manifests.

## 0.49.76

- Preserved generated Blender resources when NodeForge is disabled or uninstalled so compiled Geometry Nodes setups continue evaluating without the add-on enabled.

## 0.49.77

- Added runtime `String` values with `input_string()`, String sockets across raw/local/library calls, and runtime String attribute names for `store_named_attribute()` and `store()`.

## 0.49.78

- Added first-class runtime `Bundle` values with `input_bundle()`, `bundle()`, `bundle_get()`, `bundle_set()`, Bundle sockets across raw/local/library calls, native Switch/Repeat state, and transactional dynamic-item preservation.

## 0.49.79

- Preserved compatible input overrides and external links for every shared `GeometryNodeGroup` instance during in-place updates, including cross-instance links and strict rollback restoration.

## 0.50.0

- Added compiler-reserved `__unique__=True` for supported reusable function-group calls, with shallow per-occurrence local/imported group instances, persistent root owner IDs, metadata-based imported ownership, trace-derived editable-graph fingerprints, and generalized function-group transaction rollback.

## 0.50.1

- Fixed `__unique__` validation before compile-time folding, exact function-group savepoint/cache rollback across repeated mutations, Curve Mapping manual-state restoration, and readable legacy local-helper naming during transactional updates.

## 0.50.2

- Added the first typed Semantic IR expression path, separating pure AST semantic lowering from Blender node materialization while preserving existing runtime behavior and fallback coverage.

## 0.50.3

- Made the NodeForge core test suite self-contained by removing package-owned math/L-System/example/layout coverage, replacing package-manager dependencies with synthetic fixtures, and isolating Blender tests from user-installed package inventories.

## 0.50.4

- Converted the initial Semantic IR expression path to program-local typed values and ordered operations, with Blender lowering owning explicit IR-value materialization while preserving existing graph topology and placement.

## 0.50.5

- Split the migrated expression frontend into explicit semantic resolution/type checking followed by Semantic IR emission, with immutable compiler-state snapshots and exhaustive NodeForge/Blender backend realization contracts while preserving existing DSL behavior and generated graph topology.
- Fixed Bool comparisons on Blender 5.2 by realizing the existing Bool comparison semantics through `FunctionNodeCompare` Int inputs instead of the removed `BOOLEAN` compare data type.

## 0.50.6

- Made Semantic IR Blender lowering use an explicit immutable backend context instead of the general compiler object, preserving existing expression behavior and Geometry Nodes realization.

## 0.50.7

- Added canonical compiler-owned `BindingId`, `FunctionId`, and `CallSiteId` identities across Semantic IR runtime bindings and reusable-function materialization while preserving existing graph topology, metadata strings, fingerprints, and unique instance keys.

## 0.50.8

- Moved reusable-function shared/unique materialization policy into immutable Semantic IR while preserving existing `CallSiteId` instance keys, ownership/freshness metadata, direct catalog-definition materialization, and Geometry Nodes behavior.

## 0.50.9

- Separated editable reusable-function physical materialization into a dedicated `FunctionMaterializer`, preserving existing local/imported cache, freshness, reload, metadata, and Blender transaction behavior while making the materializer result the single source of physical instance identity for caller-node metadata.
## 0.50.10

- Extracted physical GeometryNodeTree create/update publication into `BlenderGroupBackend`, with one nested rollback/commit transaction, atomic editable catalog metadata finalization, and authority-safe handling of leaked temporary/provisional groups and generated-resource manifests.

## 0.50.11

- Fixed rollback-backup construction so failed snapshot copies clean up their private datablock, restored logical local-helper namespaces during parent updates, and kept dedicated failure injection on destructive authoritative cutover.

## 0.50.12

- Moved reusable freshness dependency observation to canonical `IRFunctionMaterialization` identity, unified physical and fingerprint owner serialization, and fixed imported cache hits so every successful parent access records the child fingerprint.

## 0.50.13

- Resolved active package catalogs and system constructors once per root compilation into an immutable environment shared by all nested builds, with record-bound imports, deferred Local discovery errors, and preserved live UI inventory behavior.

## 0.50.14

- Added Blender expression behavior characterization baselines with `.nf` source fixtures, canonical JSON node-tree snapshots, explicit graph/error outcome contracts, semantic literal and Object Info payload capture, isolated per-case cleanup, explicit baseline recording, manifest navigation, readable mismatch diffs, and targeted expression-boundary coverage.

## 0.50.15

- Completed Semantic IR ownership of the non-call expression surface with structural arrays, cycle/alias-preserving detached compile-time const-eval snapshots with distinct opaque placeholders, Vector indexing, Object properties, production-routing coverage, and backend-preserving materialization while retaining explicit call and legacy-binding fallbacks.

## 0.50.16

- Replaced internal runtime semantic type strings with canonical `NFType` identities while preserving public DSL syntax, Blender topology, durable metadata tokens, and reusable-function identity.

## 0.50.17

- Added compiler-owned semantic callable resolution and typed Call IR for stateless core expression calls, with canonical imported identity validated before native module execution and explicit whole-expression/stateful/dynamic compatibility fallbacks preserving existing public DSL behavior.

## 0.50.18

- Moved ordinary runtime source bindings to compiler-owned `BindingId`/`NFType` metadata with separate Blender `Value` materializations, preserving existing DSL behavior while removing the heterogeneous `Compiler.vars` binding store.
- Preserved package-system compile-time state assignment by accepting the generic `CompileTimeObject` extension protocol in the temporary structural binding store, with resolved-system regression coverage.
- Fixed `repeat_range()` local multi-return assignment so temporary `TupleValue` bindings remain structural compiler state instead of being routed through ordinary runtime `Value` bindings.

## 0.51.0

- Added compiler-owned straight-line function/group body IR for ordinary assignments, direct explicit inputs, augmented assignments, outputs, and final expressions, with body-local `BindingId -> Value` Blender materialization and whole-body fallback for remaining structural/control-flow/stateful categories.
- Corrected explicit `input_*` identity so the string argument is display text only: every call creates its own interface socket, duplicate labels retain independent defaults, and reusable calls reject ambiguous duplicate-label keywords while preserving positional binding.
- Added durable `InputDeclarationId` metadata for direct explicit inputs so transactional updates preserve links and overrides by compiler-owned declaration identity rather than duplicate-label occurrence, with fail-closed migration for ambiguous legacy live state.
- Made explicit-input declaration metadata mandatory for publication and restricted `input_*` to a complete simple-assignment RHS, rejecting nested/general expression use before Blender effects.
- Preserved user overrides for groups that mix implicit runtime inputs with explicit `input_*` declarations by merging both persisted script-default metadata stores during update capture.
## 0.51.1

- Moved fixed tuple/raw named-output body bindings and migrated Object Info configuration/alias locking into compiler-owned semantic state, while preserving legacy whole-body fallback behavior and keeping Bundle as the existing opaque runtime type.

## 0.51.2

- Moved ordinary runtime `if` and `repeat_range()` into structured Semantic IR with compiler-owned branch/repeat state, lexical iteration identities, deterministic carried-state ordering, and recursive Blender lowering while preserving legacy topology, Int/Float Repeat behavior, durable input-declaration identity, and whole-body fallback for builder/array/stateful/dynamic categories.

## 0.51.3

- Separated const-evaluable compile-time bindings from runtime semantic and backend state with explicit snapshot/fork ownership, preserving whole-body fallback atomicity, control-flow constant threading, legacy structural fallback, and generated Geometry Nodes behavior.

## 0.51.4

- Moved mutable structural arrays and ordinary compile-time/array `for` unrolling into Blender-independent semantic body state with explicit array identity, alias-preserving immutable snapshots, recursive persistent leaves, and atomic speculative compile-time loop rollback while preserving legacy compatibility boundaries and Geometry Nodes behavior.

## 0.51.5

- Moved accepted core `GeometryBuilder` construction, accumulation, snapshots, compile-time iteration, runtime-if branch-local state, and Repeat carried state into Blender-independent semantic body ownership using existing typed Geometry Call/control-flow IR, while preserving historical behavior/topology (including legacy-accepted branch-local runtime-if cases with identity assignments such as `value = value`) and isolating the legacy backend builder path to separately selected compatibility bodies.

## 0.51.6

- Moved core contextual group semantics for statement `store()` / `set_position()`, `grid()` / `grid_uv()`, and `panel()` into compiler-owned Semantic Body/IR state, preserving existing Geometry Nodes topology, interface behavior, traversal-order context semantics, and the isolated whole-body compatibility route for dynamic Python extensions, including a scoped legacy `grid/grid_uv` expression bridge for mixed fallback bodies.
- Fixed contextual Semantic Body compatibility by preserving legacy statement-form `store()` / `set_position()` diagnostics and per-argument `grid()` type diagnostics, and by restoring p
nel input provenance when compile-time loop targets temporarily shadow runtime structural-array leaves.
- Restored contextual-group diagnostic compatibility for expression keyword/arity precedence and fixed tuple operands in statement-form `store()` / `set_position()`, with exact regressio
 coverage against the retained legacy path.
- Restored legacy `NodeResult` diagnostics when raw named-output results are passed directly to statement-form `store()` or `set_position()`, with byte-for-byte migrated-vs-legacy regres
ion coverage.

## 0.52.0

- Moved named scalar-math callable-to-Blender-operation ownership into `nodeforge.math`, removed the legacy core math-call CTFE allowlist and historical `count_zero()` evaluator, and kept source-language arithmetic plus structural/core compile-time helpers owned by NodeForge.

## 0.53.0

- Disabled whole-body legacy compiler fallback for production root compilation. Semantic Body is now the sole root-body route; known unsupported source forms fail with controlled diagnostics and unexpected residual `BODY_UNSUPPORTED` reaches a fail-closed internal tripwire.
- Temporarily blocked local/imported source calls and v1 Python extension callables at the semantic boundary until their typed callable and declarative extension contracts are migrated, without adding a replacement compatibility compiler.
- Made compile-time `if` diagnostics authoritative to the selected branch so errors are not swallowed and reinterpreted as runtime control flow.

## 0.54.0

- Separated compile-time evaluation unavailability from hard compiler-owned errors and introduced an explicit closed-world runtime-fold permission boundary, so known runtime-capable expressions are conservatively retained unless graph removal is proven safe.
- Made runtime-`if` compile-time facts sound by forking both branches from the same incoming snapshot, conservatively joining their exits, invalidating preprocessing facts for names that retained runtime branches may write, and preserving residual source seeds needed to reconstruct incoming runtime branch state.
- Added late Semantic Body consumption for narrowly compile-time-owned assignment roots when sound control-flow joining recovers the required facts after preprocessing; ordinary `if` branch-selection semantics remain intentionally unchanged pending the dedicated runtime-only migration.

## 0.54.1

- Fixed source-order correctness across compile-time preprocessing and Semantic Body by replaying erased compile-time effects at their original residual positions instead of seeding body analysis from the final preprocessing state; removed the whole-body runtime-if seed prescan and made ordinary assignment RHS analysis observe the pre-assignment compile-time state.
- Simplified runtime-if semantic results to expose only the authoritative merged compile-time exit and consolidated static-only builtin CTFE diagnostics through the shared `_const()` boundary.
- Preserved alias identity when replaying erased compile-time `for` loops by replacing copied iteration bindings/discards with one scoped `CompileTimeForEffect` that re-evaluates the iterable in replay state, binds exact yielded objects, restores the exact pre-loop target, and rejects iteration-count drift.

## 0.55.0

- Made ordinary statement `if` always use runtime Geometry Nodes control flow. Literal and compile-time-known conditions no longer prune source branches; both branches are semantically validated and follow the normal runtime-if merge rules.
- Kept ordinary `if` residual through compile-time preprocessing while preserving the conservative branch-write barrier that prevents later preprocessing from observing stale compile-time facts.

## 0.55.1

- Added frontend-only declarative evaluation modes for compile-time-only, runtime-only, and compile-time-or-runtime consumer requirements while keeping runtime folding, semantic typing, and IR representation separate.
- Migrated input compile-time acquisition plus `instance_on_points()` and `transform()` mixed options to the shared representation selector, moving invalid static option rejection into semantic analysis before Blender realization while preserving existing diagnostics and runtime operand order.
- Centralized the existing compile-time Number/Vector-like shape predicates for shared frontend/backend validation and retained `set_material()` as an explicit richer consumer-specific fallback boundary.

## 0.56.0

- Added type-directed numeric semantics: integer literals and integer-preserving arithmetic now remain signed-32 `Int`, mixed/Float arithmetic uses canonical Blender-compatible binary32 values, `//` and floored `%` have explicit Integer Math/Math lowering, and scalar comparisons choose typed Compare nodes.
- Unified core numeric CTFE with the runtime language contract for characterized arithmetic, `len()` and left-to-right `sum()`, while keeping runtime numeric folding fail-closed and leaving named `nodeforge.math` callables package-owned.
- Extended existing Vector scalar arithmetic to accept Int scalars without a cast IR, preserved reciprocal-plus-SCALE vector division semantics, and left the historical Repeat Int-to-Float publication boundary explicitly staged for the next migration.

## 0.57.0

- Made `repeat_range()` carried state exact-typed across entry, loop body, runtime branch merges, Repeat sockets, and post-Repeat publication. `Int` state now remains `Int` after Repeat, while type-changing assignments, runtime-to-structural rebinding, and branch merges fail with controlled compiler diagnostics instead of changing carried binding semantics or being logically retagged.

## 0.58.0

- Restored script-local and pure source-backed imported function calls on frontend-owned semantic callable contracts, with typed source Call IR and owner-specific prepared semantic groups materialized only after analysis.
- Made source function interfaces, output types, panelized callable order, defaults, source snapshots, and durable compilation identity semantic facts; Blender interfaces are now downstream realizations checked for parity instead of signature probes.
- Kept native/hybrid Python extension callables migration-disabled pending the declarative extension API, while preserving Local build-scoped reuse, reusable shared/unique ownership, catalog reload, and function freshness tracking through the prepared-only backend boundary.

## 0.58.1

- Made imported source-call keyword aliases Unicode-aware and optional, so arbitrary Blender input labels remain positionally callable while normalized Unicode labels support keyword addressing and only non-empty aliases participate in ambiguity checks.

## 0.58.2

- Simplified prepared group publication to carry one typed physical build request directly through materialization and Blender lowering, removing the legacy dict round-trip, duplicated identity options, and preparation-only backend state.
- Removed unused source-call/group semantic record fields whose information was either derivable from canonical identities or had no production consumer, keeping one authority for interface origin, cache keys, and body compile-time state.

## 0.58.3

- Simplified prepared group materialization so `GroupInterfaceContract.inputs` is the single authority for implicit entry `BindingId` provenance and physical input creation, removing the duplicate `SemanticGroupCompilation.entry_binding_ids` state and reverse lookup.

## 0.58.4

- Simplified physical compilation tracing to use the standard context-manager lifecycle with `nullcontext()` when no trace frame is active, removing manual `__enter__()` / `__exit__()` exception plumbing while preserving trace cleanup and cycle behavior.
- Removed the redundant `GroupInputContract.index`; final input position now comes exclusively from `GroupInterfaceContract.inputs` tuple order, while `GroupOutputContract.index` remains explicit for contextual-output offsets.

## 0.59.0

- Added declarative Python extension API v2 for backend-only systems and native libraries, including typed interface contracts, finite overloads, snapshot-backed lazy implementation disp
tch, extension Call IR, physical backend context/value validation, transaction-owned generated resources, and the `nodeforge.math` system migration.
- Simplified extension lifecycle ownership so retained package enumeration validates only v1 system declarations, while install/root v2 normalization uses the canonical library owner ide
tity throughout bootstrap state.
- Hardened snapshot-only extension dispatch so only modules executed by the captured-source loader persist in an owner session, and removed the unused registry-level duplicate implementa
ion-reference map.
- Centralized canonical extension invocation semantics so normalized callable specs derive their Python signature once and semantic/IR boundaries share one transport-position validator.
- Fixed nested owner-local relative imports by mounting/restoring the synthetic extension root package, simplified snapshot namespace-package derivation to one post-capture pass, unified
generated-resource ownership/publication through one transaction operation, and removed dead private package compatibility wrappers that could execute v2 interfaces outside the supported
lifecycle.
## 0.60.0

- Added package-defined semantic values to extension API v2: owner-scoped frozen record schemas, `RuntimeRef`, expression-local semantic composition, semantic-only and semantic-then-backend execution, phase-isolated `semantic.py`/implementation lifecycles, detached semantic state in ordinary Call IR, and typed backend reconstruction while deliberately deferring body persistence to persistent semantic-value integration.
- Made `interface.py` the declaration-only canonical cross-phase module, rejected every owner-local child-module import while it executes, kept ordinary helpers phase-local to semantic/implementation generations, and required semantic and physical package function bodies to execute inside their active owner-session mounts so lazy relative imports cannot escape the captured snapshot boundary.
- Hardened semantic record identity and state publication by rejecting ambiguous owner-local dataclass aliases, validating detached semantic state against exact dependency NFTypes before canonical `AnalyzedCall` creation, and allowing package-side dataclass construction hooks while compiler reconstruction remains field-only and side-effect-free.
- Extended the paired `nodeforge.math` package compatibility metadata for NodeForge 0.60.0 without changing its backend-only math implementation semantics.

## 0.61.0

- Added persistent package-defined semantic values to Extension API v2: semantic records and semantic lists can survive source assignment with hidden runtime-dependency snapshots, canonical dependency compaction, body/control-flow ownership, and later semantic/backend reconstruction without exposing compiler bindings to packages.
- Made retained packed semantic dependencies the runtime-demand authority, so semantic callbacks that discard a `RuntimeRef` do not lower the discarded runtime expression or create backend/generated-resource side effects solely for it.
- Added generic caller-side `*` expansion for semantic lists with element-local dependency compaction, while keeping semantic lists distinct from mutable structural arrays and keeping package semantic values outside source-callable public/capture contracts and Repeat carried state.

## 0.61.1

- Fixed runtime-if extension-state joining so an incoming persistent package semantic binding cannot be silently replaced by another body ownership category on both branch exits.
- Relaxed two Blender extension rollback regressions from an obsolete exact error wording while retaining physical type-mismatch, backend-invocation, and generated-resource rollback assertions.

## 0.61.2

- Simplified persistent extension semantic plumbing without changing behavior: semantic LIST star expansion now passes canonical payloads directly through signature binding, nested payload reconstruction reuses one dependency-import path, and semantic-only calls reuse their already-canonical callback payload.
- Made extension dependency lowering return its exact ordered carrier leaves to body persistence, removing body-layer decoding of single-value versus tuple carrier representation.
- Made `_BodySemanticState` keyword-only and converted its construction sites to named fields, reducing positional state-coupling risk while preserving runtime/body semantics.

## 0.61.3

- Simplified persistent extension semantic body state by storing canonical `ExtensionSemanticPayload` values directly in `extension_bindings`; the BindingId-only persistence invariant is now enforced at the semantic-environment/body ownership boundary instead of through a one-field lifecycle wrapper.
- Simplified `ExtensionDependencySource` identity to standard frozen-dataclass field semantics, relying on `ast.AST` object identity and `BindingId` value identity with focused regressions covering both cases.

## 0.62.0

- Completed the Python Extension API v2 cutover: package-defined semantic values persist through the permanent compiler, `nodeforge.lsystem` can migrate entirely through interface/semantic/backend v2 contracts, and legacy SYSTEM/BACKEND_HELPER/native `compile_call` execution routes are no longer part of supported production compilation.

## 0.62.1

- Fixed source list literals composed entirely of package semantic records: sibling record types now infer one unique most-specific same-owner nominal base, preserve existing semantic runtime dependencies, and fail with controlled diagnostics for mixed, unrelated, or ambiguous element types instead of reaching runtime lowering.

## 0.62.2

- Removed the physically retained legacy AST/`Compiler` execution implementation after the Extension API v2 cutover. Supported core, source-backed, and v2 extension compilation now uses the permanent semantic analysis -> typed Semantic IR -> Blender lowering pipeline exclusively.
- Moved the remaining Repeat-zone and Store Named Attribute physical helpers to their permanent backend owners, reduced builtin registration to declarative namespace inventory, and removed obsolete legacy structural/backend compatibility containers and retry sentinels.
- Removed the unsupported `nodeforge.math` Mandelbrot v1 hybrid artifact and coordinated Math/L-System package compatibility with the legacy-free core. Persisted Blender-data compatibility and fail-closed v1 package-layout recognition remain intact.
- Fixed final Stage-36 backend-ownership regressions in relocated Repeat/raw-node helpers and updated Blender 5.2 regression infrastructure to exercise typed modifier inputs and Extension v2 wrapped backend failures directly.

## 0.63.0

- Added the first-class typed `sample_index()` core builtin for Float, Int, Bool, and Vector fields, with compile-time-or-runtime signed-32 Int indices and compile-time `domain` / `clamp` options lowered through ordinary typed Call IR to Blender Sample Index.
- Moved the six-domain attribute vocabulary to one Blender-independent semantic authority shared by Sample Index and Store/Capture, and made audited source-language defaults frontend-owned so normalized IR is consumed strictly by lowering/helpers instead of reconstructed in the backend.
## 0.63.1

- Fixed runtime `if` convergence so incoming ordinary runtime bindings cannot survive when either branch changes source ownership, and nested `repeat_range()` conditionals can merge changed iteration-local runtime temporaries without promoting them to Repeat state.
- Kept Stage-30 exact branch/Repeat typing intact while avoiding redundant Switches for untouched carried state and preserving deterministic merge identity/order.
- Added focused ownership, nested-control-flow, terrain/erosion, GeometryBuilder, and persistent-extension regressions for the stabilized structured-control-flow boundary.

## 0.64.0

- Added stable raw-node socket addressing: exact `socket.name`, addressable ordinals after `props=` configuration, and contextual `ID("...")` selectors for exact Blender `socket.identifier`, all converging on one backend resolver.
- Added fail-closed raw metadata schema v2 using non-empty Blender socket identifiers plus socket-type assertions; fresh identifier-less declared raw sockets are rejected instead of persisted through structural index/name guesses, while existing unversioned v1 name metadata remains version-scoped compatible data.
- Refactored raw-node construction to resolve and preflight every declared input/output before defaults, links, results, or v2 metadata are applied, and made cutover/validation resolve v2 contracts by exact physical identifier while preserving generic handling for undeclared links.
- Corrected implicit-input discovery so a direct `ast.Name` call callee is treated as a callable reference rather than a numeric input, while call arguments/keyword values and attribute-call receivers keep their existing traversal semantics.

## 0.65.0

- Added owner-qualified package callable namespaces with `from packages import ...`, optional source aliases, exact `package.member(...)` resolution, owner-aware Functions discovery/reload, and package exports that may legally share names with other packages or core callables.
- Removed the package-source `from functions import ...` namespace; source-backed package functions and Extension API v2 callables now share one package-owned public namespace, while Local and Examples retain their existing explicit catalogs.
- Made bare package-call resolution fail deterministically on ambiguity or same-name source-value bindings, including local/transitive/cached source-callable preparation, without turning package qualifiers or diagnostic-only callee facts into runtime captures or callable identity.
- Coordinated `nodeforge.math` 2.7 and `nodeforge.lsystem` 3.0 for the new package namespace contract; L-System public `ls_*` names are now `axiom`, `rule`, `iterations`, `angle`, `step`, `param`, `marker`, `system`, and qualified `lsystem.points`.

## 0.65.1

- Fixed owner-qualified source-function Blender lowering so prepared package callables carry and materialize their exact canonical package record instead of being re-resolved through the removed flat Functions catalog.
- Restored deferred Local-catalog failure semantics during package namespace analysis and updated the Blender regression harness to use the owner-aware package inventory after removal of the legacy system registry.
- Added Blender integration regressions for duplicate package members, core/package callable-name overlap, qualified local-helper calls and source-value collisions, and completed Stage-40 L-System update-source import migration.
- Reserve package import names from structurally active manifests even when an installed package's callable inventory is invalid; replacing that same canonical package owner remains allowed.
- Restore native/Python Examples owner snapshots and normalized sessions in the compilation registry, with deferred catalog failures and atomic publication of selected sessions. Examples remain outside package callable namespaces.
- Resolve Functions, Examples and Local reload records from the same environment snapshot supplied to the backend. The library reload adapter reuses its backend's source-callable session rather than discovering another environment.
- Add paired admission, Examples and reload snapshot regressions, plus Blender integration coverage for Python Example materialization and Functions reload. Blender integration tests require a separate Blender run.

## 0.65.2

- Finalized release-facing compiler/package cleanup by replacing remaining temporary migration and refactor-chronology labels with permanent semantic contracts and adding repository hygiene regressions.
- Kept mixed `source.nf` + `interface.py` owners explicitly unsupported, preserved conservative residualization/runtime-control-flow invariants, and refreshed current architecture/coverage wording without changing DSL semantics.
- Advanced release-coupled synthetic extension compatibility fixtures to the current core version and prepared the legacy-free compiler for final core/Blender/downstream artifact validation.
## 0.65.3

- Reorganized compiler internals around explicit `semantic/`, `extensions/`, and `blender/` owners, split environment/catalog/Local discovery and physical group assembly responsibilities, and removed retired flat/builtins/systems implementation paths without changing DSL behavior.
- Added executable module-boundary and layout regressions for canonical ownership, transitive semantic/extension isolation from Blender realization, Local-to-catalog dependency direction, resolvable relative imports, and an acyclic production module-scope graph.
- Preserved public extension entry points, Local persistent user-data paths, resolved-environment identity/freshness contracts, and Blender transaction/resource ownership while updating architecture and coverage references to the final module layout.

## 0.65.4

- Removed verified dead internal helpers, obsolete Extension-v1 compatibility state, and unused generated-resource/test-only wrappers left after the module reorganization.
- Consolidated duplicate semantic reserved-name and keyword-normalization authorities, keeping existing diagnostics and behavior while reducing parallel implementations.
- Removed redundant package snapshot/reload regression modules and refreshed release-coupled extension compatibility fixtures for the cleanup release.

## 0.66.0

- Added Local directory imports and explicit directory aliases using physical directory names, with localized ambiguity errors and verified qualified-import suggestions.
- Keyed Local callable identity, source preparation, materialization, freshness and Reload from Source by canonical physical origin; Local browser insertion selects the exact source path.
- Added strict new-name validation, preserved flat discovery under existing non-importable directories, and included empty directory conflicts in immutable discovery snapshots.
- Added Local index/frontend/provenance regressions and native Blender integration tests, preserving package/Examples contracts and registry v1.

## 0.66.1

- Fixed Local source calls during Blender lowering by using the canonical source owner already selected during semantic preparation.
- Updated qualified Local import and reload metadata regressions; verified native Blender compilation and geometry evaluation.

## 0.66.2

- Clarified the runtime-folding comment to describe Geometry Nodes computation directly.


## 0.66.3

- Removed unused compiler/materializer assignments and the snapshot loader override that duplicated the standard loader implementation.

## 0.66.4

- Reduced Local discovery work by filtering filenames before file checks and sorting only source candidates.
- Capture Local sources on the first semantic Local import in each compilation, including selected package dependencies; keep explicit catalog operations eager.
## 0.67.0

- Added `__unique__=True` for imported Local scripts, creating a private group for each marked call while retaining shared default calls.
- Preserve unique Local group identity and editable state across unchanged updates, root rename, save/reopen, and Reload from Source; added Blender characterization coverage.

## 0.67.1

- Removed release-number assertions and exact current-version ceilings from synthetic package fixtures while retaining focused minimum/maximum compatibility enforcement coverage.
- Repaired unresolved merge markers in Extension API v2 Blender fixtures and made routine release bumps independent from those fixtures.

## 0.68.0

- Added bare calls for immediate public `.nf` functions from Local directory imports without an alias, with call-time ambiguity diagnostics and lazy source preparation.
- Preserve namespace-only alias imports, qualified `.nodeforge` access, canonical source identity, and existing shared/private group behavior.

## 0.68.1

- Avoid full Mesh Compute prefix evaluation and mesh fingerprinting on Blender dependency-graph events proven unrelated to any active stage.
- Preserve full evaluation for relevant or ambiguous edits, animated frames, render preparation, external GN dependencies, and revoked Local Python permissions.
- Add native Blender regression coverage and repeatable live-scheduler benchmarks for foreign events, source changes, multi-owner independence, and fail-closed permission handling.
- Fixed Geometry Nodes sidebar redraw after refreshing Examples by using a Blender 5.2-compatible icon for Compile to Modifier.
- Added a Blender regression test to validate UI icon identifiers against the running Blender version.
- Speed up Local library browsing by inspecting only direct children of the open folder instead of rebuilding the full Local source index.
- Refresh Examples without scanning unrelated Local roots; preserve full Local discovery for compilation and source resolution.
- Add Blender and Python regressions for catalog isolation, source identity, static Python discovery, and symlink containment.
- Explain that scripts importing Local Python Mesh Compute must use Compile to Modifier instead of Add Node Group.
- Add a Blender regression for the rejected library path and supported modifier path.
- Added Compile to Modifier directly from the selected Local `.nf` script. It uses the existing Mesh Compute root compilation and permission checks without requiring a separate Blender Text datablock.
- Preserved Add Node Group for regular Local DSL node groups and added Blender tests for both compilation paths.

## 0.69.0

- Added qualified imports for nested bundled and package Examples `.nf` and `.nodeforge` sources, including directory aliases, unqualified `.nf` calls from unaliased directory imports and exact source selection in the Examples UI.
- Preserved top-level Examples callable and wildcard ownership while isolating nested source identities, duplicate-name diagnostics and Reload provenance.

## 0.70.0

- Added explicit `@mesh_compute` Python imports from bundled and installed package Examples and a root-only Compile to Modifier action for selected Examples `.nf` scripts.
- Added an independent, default-disabled bundled Examples Python permission; package examples retain their existing installed-package Python authorization.
- Extended the existing Mesh Compute runtime to enforce Examples owner permissions on compilation, evaluation and Reload, while preserving Local and native library behavior.
- Updated the bundled erosion NumPy example to import its companion callback from Examples instead of requiring a Local copy.
- Combined nested Examples source imports with Python Mesh Compute discovery while preserving exact source selection and the legacy top-level catalog.

## 0.70.1

- Route **Compile Script** and Local/Examples **Add Node Group** to the existing Mesh Compute modifier when the root script uses a Python callback; keep ordinary group insertion unchanged.
- Remove the separate **Compile to Modifier** UI actions; keep explicit **Reload Compute** and existing private root-modifier requirements.

## 0.70.2

- Allow Local and Examples **Add Node Group** for `.nf` scripts without a pre-existing Geometry Nodes editor tree; ordinary scripts still require an editor.
- Reuse a single unmodified, default passthrough Geometry Nodes modifier for Mesh Compute; preserve its original group on failure and reject nonempty or additional modifiers.
- Show source filenames in Local and Examples lists; qualify duplicate Examples names by their directories.

## 0.71.0

- Distribute NodeForge as a self-hosted Blender Extension with a versioned repository index and packaged Math/L-System ZIPs.
- Install or upgrade included libraries through the existing Packages inventory on activation, without downgrading independently updated versions.
- Remove `Allow executable Python` grants from Packages, Local, Examples and Mesh Compute; retain source ownership checks.
- Treat an exceeded package `nodeforge_max_version` as a visible warning, while keeping `nodeforge_min_version` strict.
- Reject damaged top-level package inventories without overwriting state, and fix install publication/copy-failure cleanup.
- Support captured Extension API imports under Blender's `bl_ext.*` add-on module namespace without global aliases.

## 0.72.0

- Accept optional `repository_url` metadata in package manifests; retain the URL without adding UI or automatic package downloads.
- Keep the existing NodeForge Extension `website` link in `blender_manifest.toml`.

## 0.72.1

- Populate Packages, Functions and Examples browser lists after the extension's bundled-package bootstrap, including activation without an active scene context.
- Require Blender 5.2 installation, compiled-library examples and package upgrade checks against the built Extension ZIP before publishing a release.

## 0.72.2

- Publish GitHub Release and GitHub Pages artifacts only on tag-triggered runs; never overwrite an existing release ZIP.
- Make manual release workflow dispatch verification-only: rebuild and test the Extension without changing published artifacts.

## 0.72.3

- Separate Blender Extension release build, immutable GitHub Release publication and GitHub Pages deployment into recoverable GitHub Actions jobs.
- Preserve the verified release and Pages artifacts during build so a failed Pages deployment can be retried independently without recreating or overwriting the GitHub Release.

## 0.72.4

- Set the GitHub CLI target repository explicitly in the standalone release-publishing job, allowing immutable release publication on a runner without a Git checkout.

## 0.72.5

- Simplified Local registry reading to return validated source roots directly while continuing to ignore obsolete permission metadata.
- Reject duplicate bundled Package IDs directly during prevalidation, preserving inventory and temporary directory cleanup without exception-message matching.

## 0.72.6

- Simplified package-state directory synchronization to handle post-publication fsync errors only in `save_package_state()`, while keeping descriptor cleanup unconditional.

## 0.72.7

- Separate Extension build and Blender integration tests into independently retryable jobs, with Blender 5.2 cached for both jobs.
- Require integration tests to pass before publishing the saved release ZIP and deploying the saved Pages artifact.
- Bundle the latest published Math and L-System package ZIPs at release build time, using each package's minimum NodeForge version for compatibility checks.
- Centralize bundled-library IDs and Release repositories in one registry shared by the Extension workflow and tests.
- Added opt-in Text Editor completion for Core names, installed package namespaces, Local imports/directories, and local `def` functions.
- Added cursor-positioned signature and keyword-argument hints, keyboard selection, and explicit catalog refresh; reuses compiler-selected catalog identities without building nodes.
- Added focused pure-Python and Blender 5.2 UI/insertion regression checks.
- Refined Text Editor popup: one vertical row per parameter, bounded layout, active argument, and typed results including multiple outputs; source output types reuse semantic callable preparation on demand.
- Include Text Editor modules in the Extension release ZIP and adapt package-backed completion tests to the current package installer.

## 0.73.1

- Introduced single-revision `.nf` module snapshots with canonical module/definition identities, declaration collection, and preserved source offsets for semantic preparation.

## 0.73.2

- Resolve source-module declarations and forward function identities before runtime lowering; preserve compile-time residualization as the authority for effective executable statements.

## 0.74.0

- Added direct AST compilation of typed function parameters with labels, compile-time defaults, requiredness, stable socket identities and prefix panel projection. Typed Semantic IR now distinguishes absent defaults from native socket fallback values.

## 0.75.0

- Compiled local FunctionDef bodies directly from AST into typed IR and nested group interface declarations, with mandatory terminal return, deterministic multi-output names, checked return annotations and no implicit function geometry interface.
- Reused the existing semantic lowering engine with typed initial parameter bindings rather than generating and reparsing input/output DSL.

## 0.76.0

- Added one logical source parameter binder for local and imported module calls, with exact parameter-keywords, declared requiredness, optional omitted inputs and physical-panel index independence.
- Source-local calls now use declared optional defaults and typed signature specialization with AST-based function interfaces.

## 0.77.0

- Added canonical source-definition alias bindings and a resolved intra-module call graph for entry selection, forward calls, compile-time-pruned branches and direct/mutual recursion diagnostics.
- Reused canonical lexical identities for aliased source calls in the semantic frontend, including function-local aliases.

## 0.78.0

- Added file-module and exact definition-member imports for Local .nf sources, including qualified directories, aliases, one per-attempt source snapshot and early member diagnostics.
- Removed file-as-callable and Local star-import semantics while retaining explicitly selected Local Mesh Compute Python runtime imports.

## 0.79.0

- Freeze package `.nf` file-module snapshots before function export discovery and expose every top-level function, including underscore-prefixed declarations, as a separate member of the package Functions namespace.
- Resolve exported module definitions through immutable source identities, reject collisions with other modules or Extension API v2 owners, and surface failed package discovery on explicit member access.

## 0.80.0

- Added canonical `MODULE_DEF` function identity and physical shared/unique owner scope for individual `.nf` definitions.
- Connected local and imported package function calls to direct AST semantic preparation and the existing transaction-backed Blender `FunctionMaterializer`; nested groups update in-place.
- Added module-local lexical compilation for imported functions, reusing captured `.nf` source snapshots without executing imported top-level statements.

## 0.81.0

- Centralized canonical function-group candidate lookup for module definitions, local helpers and library entries with strict duplicate-owner rejection.
- Validate explicitly selected source-reload targets against all live eligible groups of the same full source/instance identity before compilation or mutation.
- Preserve legal distinct `__unique__` instance owner keys; copied Blender ID metadata is ambiguous until explicitly detached.

## 0.82.0

- Added an explicit backend action to detach a user-selected Blender single-user function-group copy from NodeForge canonical source ownership.
- Detachment strips only lookup identity properties for module, library and local-helper owners; graph content, other provenance and resource-safety metadata are preserved across `.blend` reopen.
- Require a second eligible group retaining the same complete owner identity so detachment cannot inadvertently act on a lone canonical group.

## 0.82.1

- Preserve the full source owner and unique instance key through selected library Reload of Local, Examples, and package Functions groups, including in-place publication and unchanged-source updates.
- Validate prepared owner scope, definition identity, instance key and physical datablock pointer before transaction commit, preventing unique instances from being inadvertently reclassified as shared.

## 0.83.0

- Added an internal unified initial-composition route that lowers a single source-module snapshot directly into an existing base GeometryNodeTree, without creating an intermediary root or changing user-owned interfaces.
- Executable top-level statements can call forward-declared typed functions and create ordinary level-zero nodes beside nested reusable function group nodes.
- Rejected legacy root input/output declarations and implicit parameter creation during direct composition; deferred public exposure until attempt-local rollback and runtime safety checks.

## 0.84.0

- Place every zero-incoming source definition as an ordinary Group Node in the existing base tree when effective module composition is empty.
- Materialize transitive nested definitions through shared backend ownership; unconnected required entry inputs are retained, while executable sources suppress automatic entries.
- Reuse the final compile-time constant snapshot for independently prepared definition-only functions.

## 0.85.0

- Made one initial direct-composition attempt failure-atomic: newly inserted base-tree nodes are removed before rolling back nested group updates and generated resources through the existing transaction.
- Preserved exact preexisting level-zero nodes, links and interface during late failures in mixed source and definition-only entry placement.
- Kept cleanup ephemeral to one attempt without introducing managed level-zero node ownership, reconciliation or repeated-compilation semantics.

## 0.86.0

- Introduced explicit ROOT and NESTED semantic runtime roles: all source function bodies are NESTED regardless of call-stack depth; used root-only Mesh Compute callbacks are rejected there while unused imports remain lazy.
- Added preflight of effective level-zero IR that rejects all physical Extension API v2 calls before their potentially destructive backend runs against an existing user graph.
- Retained nested physical extensions inside transaction-owned Function Node Groups; direct Mesh Compute installation without a root modifier contract is rejected.

## 0.87.0

- Routed Compile Script into the existing base Geometry Nodes tree through the unified direct-composition operation; removed the legacy root-group UI compilation/update action.
- Added explicit Detach Selected Copy for eligible NodeForge-managed Function Node Group copies and retained source Reload for catalog-backed functions.
- Updated the editor index for module-qualified definitions, exact signature keywords, annotation labels/defaults, and per-definition package exports.

## 0.87.1

- Completed unified `.nf` catalog Add routing and final source/definition regression coverage for Issue #48.
- Migrated active package lifecycle and frontend tests away from obsolete file-as-function assumptions; retained Blender interface and transaction tests with new typed function coverage.
- Documented unified compilation, source-owner detachment, in-place function updates, and the root-only Mesh Compute follow-up boundary.

## 0.88.0

- Made explicit `NFType` annotations mandatory for all `.nf` function parameters, including unused definitions and parameters with compile-time defaults; removed parameter inference from bodies, defaults and arguments.
- Preserved typed `range(count)` Repeat Zone lowering and declaration-stable shared function identity, with captured defining-module defaults and source-located annotation errors.
- Unified module compile-time state for reachability, repaired selected `MODULE_DEF` Reload identity and rollback, and retired public legacy generated-root compilation.
- Migrated source/catalog and Blender regression fixtures to the unified DSL; Local/Examples Add now resolves exact function definitions and reuses the selected environment.
- Retained the separate unresolved root-only Mesh Compute migration and existing Blender addon lifecycle baseline failure.

## 0.88.1

- Include effective typed function IR in reusable-group freshness fingerprints so changes to used module constants update existing groups in place without rebuilding for unrelated source edits.
- Track source-ordered compile-time state through nested conditionals in function call-graph analysis, aligning entry placement and recursion detection with reachable function bodies.
- Add focused Python and Blender regressions for constant-only reload, shared-group reuse, nested reachability and runtime loop-state preservation.

## 0.88.2

- Respect lexical loop-index bindings over same-named module compile-time constants during call-graph analysis and Repeat Zone lowering.
- Analyze retained compile-time loops with their actual iteration values, matching physical unrolling and restoring the enclosing binding after the loop.
- Add semantic and Blender execution regressions for runtime and compile-time loop shadowing, including nested loops and source-owner independent entry selection.

## 0.88.3

- Carry compile-time assignments from one statically unrolled loop iteration to the next when resolving intra-module function call edges and definition-only entries.
- Preserve the loop index's lexical binding and pass the final compile-time state to following statements, matching function-body lowering.
- Add positive and negative semantic/Blender regressions for cross-iteration calls, nested static loops, recursion, unreachable callees, and numerical evaluation.

## 0.89.0

- Isolated supported mutable compile-time state per function and speculative runtime control-flow path; analysis of unknown loops accounts for zero and multiple iterations while static loops continue sequentially.
- Made parameter defaults use the defining module's final captured compile-time revision and validated every selected source definition before initial composition or source Reload, without eagerly materializing unused groups.
- Unified lexical function scope across call-graph analysis and runtime lowering: local parameters/targets shadow outer functions/imports/constants; read-before-assignment and non-callable local calls fail with source locations; loop indices retain temporary scope.
- Added physical Blender regressions for source isolation, declaration preflight, group identity and final defaults, including local/shared/unique Reload.
- Made NodeForge add-on/editor registration and unregistration idempotent with partial-registration rollback, while preserving generated user resources.
- Kept root-only Mesh Compute migration and level-zero selective reconciliation outside this change.

## 0.89.1

- Resolve function-local source aliases using lexical ownership: copying a numeric parameter or ordinary local cannot silently become a reference to an identically named module function.
- Keep validated source-function aliases and forward definitions working; reject calls to copied non-callable locals before Blender publication. Add physical value/rollback and call-graph regression coverage.


## 0.89.2

- Replace the source-module call-graph's bespoke recursion DFS with standard-library `graphlib.TopologicalSorter` cycle detection while preserving source-level caller-to-callee diagnostics and definition-only entry selection.
- Add a directed three-function recursion regression to guard the displayed call-chain orientation.

## 0.89.3

- Removed unreachable generated-local callable preparation mode, retaining the active library and source-definition preparation paths and cache/recursion checks.
- Removed unused name-only catalog materialization wrappers; public compiler selection continues to resolve exact owner records before group construction.
- Removed unreferenced Blender generated-ID kind guessing; explicit kind validation, rollback and resource ownership remain unchanged, with additional positive/negative Blender regression tests.

## 0.90.0

- Added Update Script for the currently opened eligible base Geometry Nodes tree, replacing all ordinary root nodes in place while retaining the physical root, interface and structural I/O. Compile remains append-only.
- Reused typed direct-composition preparation/lowering with caller-owned nested group transactions; staged new root nodes once before destructive cutover, with conservative boundary-link and layout transfer and invocation-local best-effort recovery.
- Added Blender UI/Undo-safe error reporting, nested editor and private/authoritative root guards, and ordinary root-node animation rejection. Kept both Reload actions and the registered Detach recovery operator, removing its panel button.
- Added real Blender 5.2 root replacement, error-injection, API and editor regression coverage.

## 0.90.1

- Reject root ordinary-node animation referenced by NLA strip Actions, including when no active Action is assigned.
- Restore structural Group I/O Frame parents and positions on root Update failure where possible; classify incomplete restoration as Undo-requiring.
- Add Blender 5.2 regressions for NLA guards, pre-cutover I/O detachment failures, late Frame recovery and UI Undo signalling.

## 0.90.2

- Use Blender-generated node RNA paths to detect root ordinary-node animation without custom name parsing.
- Record and reconnect root boundary links in their original output-to-input direction, retaining compatibility and occupied-input checks.
- Cover escaped node names, structural-node path isolation, and directed boundary-link conflicts with Blender regressions.

## 0.90.3

- Moved the versioned documentation into the NodeForge repository and combined its GitHub Pages deployment with the Blender Extension repository.

## 0.91.0

- Preserve Local Library file labels when refreshing catalogs, while retaining qualified Functions labels.
- Report every canonical callable path for ambiguous package shortcuts, including both root and nested definitions.
- Added `Color` as a typed RGBA runtime value across `.nf` group interfaces/defaults, raw `node()` sockets, Switch/Repeat/Bundle, Capture and attributes, and Python Extension API v2 runtime/static/mixed arguments.
- Consolidated operation capability mappings and repaired Capture item reconstruction during transactional updates, preserving existing explicit `type=` conversions.

## 0.91.1

- Added nested `functions/` namespaces for packages, with exact canonical calls, unique short-name aliases, and ambiguity diagnostics.
- Added qualified identity for nested Extension API v2 Functions owners and source-backed Library Add/Reload, plus nested completion and signature help in the editor.
- Preserved existing flat package function calls and generated source-group ownership.


## 0.92.0

- Added `__inline__` declaration defaults and call-site overrides for source-backed `.nf` functions, materializing native operations in the immediate caller tree while retaining typed inputs, outputs and independent nested-call materialization.
- Preserved explicit group creation and selected Reload, including compiler-only signature identity; tracked inlined bodies in grouped-parent refresh fingerprints and retained transactional root Update.

## 0.92.1

- Simplified inline function argument lowering to reuse the existing typed runtime binding map across nested bodies, without changing generated Geometry Nodes or grouped interface behavior.

## 0.92.2

- Simplified compiler-only call modifier extraction by using one tri-state `__inline__` value and one reserved-keyword collection, preserving explicit `False` diagnostics and removing unused semantic imports.

## 0.93.0

- Exposed `Rotation` as a public `.nf` runtime type for typed function interfaces and raw Blender nodes, with finite binary32 XYZ Euler-angle defaults.
- Added type-directed Rotation defaults and static value/overload selection to Extension API v2, preserving strict Vector/Rotation runtime identity.
- Preserved representable Rotation group-node overrides across compatible updates while maintaining the existing comparison policy for other socket types.

## 0.93.1

- Preserve representable user-edited Rotation values on required group inputs during compatible Update Script, including edits smaller than the existing general-purpose float tolerance.
- Added required-input Rotation regression coverage and the in-repository Rotation implementation plan.

## 0.93.2

- Defer backend Extension API overload ambiguity for declared `Rotation | Vector` static tuples until other candidate parameters have been checked, allowing valid alternative overloads to be selected.
- Use an explicit internal ambiguity exception instead of branching on diagnostic text, with mixed-overload regression tests.
- Removed tracked implementation plans from the repository; `plans/` remains ignored for local planning files.

## 0.93.3

- Materialize omitted or explicit static Rotation arguments in inline source calls using Blender's native Input Rotation node, preserving canonical XYZ angles and typed socket connections.
- Added inline Rotation regression coverage for argument binding, nested calls, grouped callers, and native geometry evaluation.
- Keep the inline Rotation implementation plan local under the ignored `plans/` directory.

## 0.94.0

- Unified root compilation under one `Compile Script`: a physical top-level body replaces ordinary root nodes, while a definition-only or compile-time-only source updates eligible function group datablocks without modifying root topology.
- Made stable `module_context` mandatory for local source definitions and kept their authoritative Node Group identities across root renames and selected Text Reload.
- Reused one canonical root `NodeGroupInput` for raw reads in nested inline calls, preserving physical socket identifiers and existing user properties; rejected new Group Outputs during root replacement.
- Preserved Undo signaling for incomplete function-group rollback and removed the separate Update operator and append-only root API.
- Added Blender 5.2 regression coverage for both Compile outcomes, Group Input reuse, error recovery, and updated characterization baselines.

## 0.94.1

- Preserve the Undo-required error signal when GROUPS_ONLY postcommit cleanup raises after authoritative function groups have been published.
- Reject definition-only IR in the internal root-lowering helper instead of placing obsolete group-instance nodes in the root tree.
- Add Blender regressions for postcommit warning escalation, non-escalated cleanup warnings, and direct internal-helper rejection.

## 0.94.2

- Simplified root-producing compilation so the root updater alone owns its group transaction, staged-node cleanup, rollback, and Undo uncertainty. The internal lowering helper now requires its caller-provided transaction and canonical Group Input endpoint.
- Removed unused source-module forwarding through root lowering and added Blender regression coverage for delegated error cleanup and one transaction owner.
- Updated the user documentation for unified Compile Script modes, manual placement and refresh of function groups, mode transitions, and base-tree Group Input reuse.

## 0.95.0

- Added per-invocation typed result tuples to Extension API v2 through the `DynamicResults` annotation and same-owner `semantic.py::_result_types_<function>` resolver convention.
- Resolve exact ordered runtime result types during semantic analysis and transport them through existing typed Call IR to the Python backend.
- Validate dynamic extension results against call-specific IR arity, NF types, socket direction, physical type and current-group ownership before publishing generated candidates.
- Preserved fixed result declarations, semantic extension modes, owner snapshots, and existing root-tree physical extension restrictions.
- Documented invocation-dependent extension result declarations, resolver arguments and validation, backend result types, and package requirements.

## 0.96.0

- Supported Rotation Capture Attribute items in core semantic typing, Blender materialization and transactional group/root copying, including persisted QUATERNION item reconstruction and dynamic socket defaults.
- Added Rotation Capture regression coverage for item sockets, group copying, updates and mixed fields.

## 0.97.0

- Added `__inline__` selection to physical Python Extension API v2 calls: inline materialization by default and per-call Node Groups with `__inline__=False`, including typed and dynamic results.
- Publish grouped extension calls through transactional group updates with stable physical-owner identity, preserving manually referenced groups across recompilation.
- Execute root-producing Python backends against private Geometry Node trees, strictly transfer validated nodes and links, and retain existing root I/O and rollback/Undo behavior.
- Preserve Capture Attribute dynamic items, Color/Rotation sockets, bundle/repeat structures, CurveMapping, and generated resource ownership across root compilation.
- Expanded Blender 5.2 and unit regressions for both materialization modes, failure recovery, group identity, and save/reopen behavior.
- Fixed private-root `NodeGroupInput` authorization so extension backends only see structural inputs requested by raw DSL calls; retire unreferenced, same-session extension groups and their provenance-verified generated resources after commit.

## 0.97.1

- Updated Blender root-compile regressions for the unified Compile API: Capture Attribute Rotation rollback and successful invocation-dependent extension results in root trees.

## 0.97.2

- Simplified root link-stability checks for updated function groups, preserving Blender-driven socket changes and link removals.
- Reused Blender ID user mapping for safe postcommit extension-group retirement, retaining session ownership, reference and resource checks.
- Simplified validation of authorized root Group Input nodes without changing backend isolation.

## 0.97.3

- Removed obsolete root physical-extension preflight now superseded by private root candidate compilation, while retaining Mesh Compute runtime-role checks.
- Removed unused extension instance-key computation, private root candidate interface-signature field, and unused transfer/materializer imports.

## 0.97.4

- Added Blender characterization sources, deterministic graph baselines and focused assertions for Python Extension API v2 inline/grouped placement, nested calls, DynamicResults, compacted semantic dependencies, and Capture Attribute Rotation.
- Extended characterization snapshots to retain Capture Attribute item types, domain and unlinked Float item defaults without changing existing recorded cases.

## 0.97.5

- Made Blender Text Editor completion accept Enter/Numpad Enter as well as Tab, reopen after Escape on the next editor action, and reject stale selections.
- Displayed static raw-node output selector names and types, including multi-return functions, in completion signatures and member previews.
- Kept Text Editor suggestions dismissed after Escape when edits precede the next refresh; ignored unrelated header/sidebar mouse clicks.
- Invalidated stale socket names and types after nested assignment expressions in source-signature previews.
- Limited Text Editor completion keyboard handling to the text WINDOW region, preserving Escape dismissal and native header/sidebar key behavior.

## 0.98.0

- Added consumer-aware typed constant delivery across raw Blender nodes, Math/Compare/Vector operators, geometry builtins, dynamic Bundle inputs, and inline/grouped functions, storing eligible literals in native input defaults instead of creating redundant constant nodes.
- Preserved connected constants for implicit/contextual inputs (Set Position, Mesh to Points, Noise and contextual group interfaces), native behavior of omitted inputs, runtime value identity and named Vector sharing.
- Preserved Float32/Int32 types, Bool comparisons, Color/Rotation input semantics, typed Bundle item ordering, and physical ownership across grouped calls, extensions and control flow.
- Preserved raw-node schema-v2 input realization modes and dynamic Bundle defaults across Compile, Update, Reload and transactional rollback.
- Enabled known inline String constants to populate literal-only Menu inputs through aliases, nested calls and multiple consumers, while rejecting runtime String connections and invalid Menu values.
- Retained one shared physical producer for multi-consumer non-String inline operands (including Bool Compare, points() count and cube() scale) and shared String producers for runtime-capable consumers.
- Consolidated duplicated scale/Euler conversion logic in geometry builtins and removed the unused legacy inline constant materializer.
- Added Blender 5.2 characterization, regression and package integration tests covering constant topology, native evaluation, type validation, inline sharing and graph updates.

## 0.99.0

- Added optional direct typed Extension API v2 parameters declared with `= None`, including compile-time, runtime, and mixed evaluation modes.
- Preserve omitted parameters as indexed static `None` operands through overload selection, semantic processing, dynamic result resolution, and inline/grouped Blender materialization.
- Added declaration, semantic, dynamic-result, Blender socket-default, and downstream `nodeforge.nodes` regression coverage.
## 0.100.0

- Expose plain Blender RNA property names in `nodeforge.nodes` 1.5.0 (for example, `data_type`, `domain`, and `rotation_type`) and disambiguate same-named vector input sockets.
- Bundle `nodeforge.nodes` as a regular installable package containing generated Blender 5.2 native-node wrappers; replace the legacy wrapper implementations.
- Add an in-repository Blender Inspector, deterministic wrapper generator, and one-command package generation/validation tool that preserves the manually managed package manifest.
- Add a pinned Blender 5.2 inspection catalogue and regression checks for package discovery, generated bindings, and real Blender compilation.
- Install bundled `nodeforge.nodes` from `packages/nodes/` directly into the versioned user package inventory; stop tracking and shipping a nested Nodes ZIP.
- Add `tools/nodegen/cli.py` with `inspect`, `generate`, `test`, and `build` commands; merge seven Inspector stages into a versioned specification before generation.

## 0.102.0

- Add explicit named source-function returns and static and dynamic named Extension API results, with exact keys, dot and string-key projection, and independent semantic and backend phases.
- Preserve named output links across group replacement only when the output key and physical socket type match; preserve positional output behavior and transactional rollback.
- Upgrade bundled Nodes to 1.7.0 (requires NodeForge 0.102.0), with explicit direct single-output and named multi-output wrappers, independent physical socket validation, exact dynamic collection labels and deterministic three-file generation. Migrate Nodes consumers to the revised result forms.
- Add named result signature previews and field completion, and verify source, extension, editor, group replacement, package installation and Blender 5.2 native socket provenance.
- Reject malformed required native output labels before generator publication; retain named signature and field completion across incomplete declarations and resolve bare imported package calls with the compiler's ambiguity rules. Document the named dynamic result protocol's minimum version.
- Reject missing, malformed, or duplicate required physical output identifiers and malformed output type metadata before generated Nodes publication, including Capture Attribute probes.
- Reject malformed required constant-output baseline identities and output record containers before generation; distinguish explicit unsupported nodes from unexpected generation errors.
- Reject empty or unrepresentable baseline output sets for supported fixed constant sources before publication.
- Extend `DynamicResults` to explicitly resolve either one direct runtime type or a named schema, retaining named singleton declarations, exact backend validation and the existing transactional group update policy.
- Add direct/named editor previews, independent grouped/native provenance checks and 12 characterization fixtures covering source, extension and bundled Nodes result forms.
- Restore interdependent group links and input overrides using live node and socket identities during equivalent updates and transaction rollback.

## 0.102.1

- Document the bundled Nodes library and add a reproducible Blender 5.2 node coverage reference, including socket and dynamic item limitations. Add `nodegen coverage` to generate or check the Markdown reference without modifying the package.

## 0.103.0

- Support one-level typed dictionary and list parameters in declarative BACKEND_ONLY extensions, including DynamicResults, per-leaf evaluation modes, detached defaults, scoped grouped inputs and exact declaration identity. Preserve typed Vector constants and required runtime input state during group updates.
- Upgrade bundled Nodes to 1.8.0 (requires NodeForge 0.103.0): Capture Attribute uses a dictionary of named values; Menu Switch uses a compile-time list of labels. Remove the old collection string syntax; keep Index Switch and the core Capture builtin unchanged.
- Reconstruct native Capture, Menu and Index collections before copying defaults and links in group/root publication and rollback. Validate physical collection slots and independent input/output provenance.
- Add structured argument IntelliSense, characterization, generator and physical regression coverage.
- Preserve native binary32 conversion of static Int operands delivered to Float Menu Switch sockets, with exact default readback.

## 0.103.1

- Place compiled entry function groups in the active Geometry Nodes tree while preserving existing nodes and links.

## 0.103.2

- Place uncalled independent function groups alongside top-level nodes in Compile Script, without duplicate instances on recompilation.
- Add the bundled Nodes guide and document named results and structured extension parameters.
- Check the generated Nodes coverage reference in CI.

## 0.103.3

- Import the Modeling library into `packages/modeling/` with its complete 16-commit history.

## 0.103.4

- Document all Modeling operations and add executable example scripts with Blender geometry images.

## 0.103.5

- Document the declared return types and concrete geometry forms of all Modeling operations.
- Centralize bundled library documentation and include the Modeling source package and examples in release builds.
- List bundled libraries in the README and describe installing third-party and custom packages through the NodeForge UI.
- Improve Modeling example scripts and illustrations with input geometry, consistent-scale comparisons and visible construction geometry.

## 0.104.0

- Version bump

## 0.104.1

- Separate source preparation and native Geometry Nodes publication; build in attempt-owned working copies and remap original datablocks only after successful validation.
- Preserve compatible local manually edited values and structural I/O links using the unchanged original graph; remove custom graph transfer, external-user reconstruction and animation recovery.
- Return published datablocks to callers, retain logical root identity, and make partial publication errors Undo-aware.
- Finalize the remapped groups and their canonical names before retiring superseded IDs, so a retirement error leaves the newly used graphs authoritative.

## 0.104.2

- Simplify Compiler Core by placing independent root entries once, sharing rollback cleanup, reusing typed interface contracts and sorting projected native dependencies with Python graphlib.

## 0.104.3

- Remove obsolete lowering-time interface creation, redundant provisional group tracking, raw-source backend orchestration, and production-only remnants of legacy graph cutover. Keep native interface reconciliation, session extension retirement proof and raw metadata regression assertions.

## 0.105.0

- Compile the current Text directly from the Text Editor into the active Geometry Nodes modifier, provisioning a pass-through tree when needed. Preserve explicit base-tree targeting, shared users and Undo-aware publication.
- Compile complete Local and Examples modules from disk; separate ordinary Compile, Open Script and trusted Mesh Compute installation. Open and save .nf files with Blender Text, without overwriting existing buffers.
- Share NodeForge panels across the Text and Geometry Nodes editors, add Ctrl+Shift+Enter, remove the Scene source picker and Functions browser, and shorten package display labels.
- Add top-level Geometry `output()` declarations with ordered variable or custom labels, complete OUTPUT replacement on compile, compatible native socket identity preservation, and Text Editor help.

## 0.105.1

- Reuse the existing Local candidate lookup for Open Script instead of reconstructing a partial Local index.
- Add source-to-Blender characterization baselines for top-level Geometry `output()` syntax, ordered socket names, binding capture, and rejected forms.

## 0.105.2

- Remove unused Scratch Text helpers; source recovery continues to open a new Text without changing existing Text datablocks.
- Preserve authored Unicode spelling for positional root `output()` labels independently of Python identifier normalization, with exact-label and allocation-failure regression coverage.

## 0.105.3

- Share physical source matching for root output binding and verification, compare exact link multiplicities, and unify working-root reconciliation without changing publication behavior.

## 0.105.4

- Remove unused root statement helper filtering, unreachable direct-composition branching, and redundant editor builtin filtering without changing output behavior.

## 0.105.5

- Integrate the Text Editor and catalog workflow with authored root geometry outputs, preserving both branches and their regression coverage.

## 0.106.0

- Add root `input()` declarations, shared incoming Geometry, and typed source-call parameter promotion via `input()` and `**input()`. Reconcile authored INPUT and OUTPUT independently through Core, retaining compatible socket identifiers, modifier overrides, and ordinary graph state for structural-only scripts.

## 0.106.1

- Fix root compilation mode for inline calls with unused static arguments, realized defaults and nested argument delivery. Preserve existing ordinary nodes for structural-only calls; classify actual constant producers and runtime widening as graph-building operations. Add native resource-union and ownership regressions.

## 0.106.2

- Share Vector constructor and single-Geometry join materialization decisions between root ownership analysis and Blender lowering. Preserve manual root nodes when unused constant vectors or identity joins create no ordinary nodes; retain replacement for physical Vector producers and zero- or multi-operand joins. Add semantic and native ownership regressions.

## 0.106.3

- Add 15 source-to-Blender root input characterization cases with recorded graph and diagnostic baselines for configurable types, shared incoming Geometry, parameter promotion, inline materialization and preservation of existing ordinary nodes. Pin interface and ownership invariants against accidental baseline re-recording.

## 0.106.4

- Verify the explicit unlinked Group Node argument and evaluated mesh width across recompiles with empty root input promotion, without changing characterization snapshots or compiler behavior.

## 0.106.5

- Share typed source argument binding, type validation and physical call construction between module and local definitions, preserving their separate preparation and identity rules. Cover logical promotion order and physical panel positions in both paths.

## 0.106.6

- Remove unused root input imports, unreachable Repeat validation, redundant retained-ID plan metadata and the bulk input marker wrapper. Verify retained socket IDs and defaults directly through the native interface.

## 0.106.7

- Open .nf Texts at the first line with native syntax highlighting, add a filtered Save NodeForge Script As action, simplify compile and package controls, and clarify module import diagnostics without changing import syntax.

## 0.106.8

- Right-align the package column in Examples and the version column in Packages, retaining adaptive row widths.

## 0.106.9

- Complete Local and Examples module paths and imported definitions, retain exact source binding for signatures, and replace whole identifiers. Trigger IntelliSense on edits or Alt + Down; keep native caret movement, Enter and modified Tab, dismiss both completion and signature hints on Escape, and fit popup width to its rendered content.

## 0.107.0

- Support typed source-function parameters declared with `= None`, native unlinked inputs in grouped and inline calls, absence forwarding, root reconciliation intent and explicit grouped extension transport. Preserve output schemas, interface identities, concrete defaults and publication rollback.

## 0.107.1

- Consolidated absence-preserving output materialization and Repeat input delivery, reused integer-like Count delivery for points, and removed redundant grouped extension caller validation.

## 0.107.2

- Removed unused socket-delivery layout parameters and stale Blender helper imports without changing graph construction.

## 0.108.0

- Add explicit and bulk root input promotion for runtime-capable typed Python extensions, including overload resolution, semantic dependency transport and empty INPUT ownership. Preserve native socket identifiers, manual overrides and publication rollback; add semantic and Blender regression coverage.

## 0.108.1

- Store parsed extension input promotion requests directly in prepared argument slots, retaining marker identities and candidate-local normalization through semantic starred expansion.

## 0.108.2

- Remove redundant variadic parameter checks from extension input promotion normalization, retaining rejection and bulk exclusion in argument binding.

## 0.109.0

- Integrate optional typed source parameters and typed extension input promotion, preserving both features and their cleanup commits.

## 0.109.1

- Streamline the documentation for compilation, root inputs and outputs, and optional parameters.

## 0.110.0

- Version bump

## 0.111.0

- Add nominal classes with typed Bundle-backed instances, nested fields, functional field updates, instance methods, chained calls, group and control-flow transport, and editor support. Remove the legacy Bundle built-ins; native Bundle sockets and raw node calls remain available.

## 0.111.1

- Fix publication of class-typed entries, persisted class socket validation and Reload compatibility, native Bundle fields, qualified recursive-field diagnostics, and detached Typed Bundle markers. Add class regression cases.

## 0.111.2

- Preserve both detached class pass-through and constructor regression cases.

## 0.111.3

- Share one module-definition call preparation path for functions and methods, and freeze package class and callable short-alias selection together for compiler and editor lookup.

## 0.111.4

- Consolidate assignment-target name traversal, remove redundant signature validation and derive package aliases exclusively from canonical exports. Remove obsolete class-related imports and unused compiler artifacts.

## 0.111.5

- Document classes and add a linked index of core built-ins.

## 0.111.6

- Add reproducible CPython and Blender test workflows, informational semantic branch coverage, Ruff checks, and four runtime AST debt limits. Pin release smoke-test dependencies and keep development artifacts out of extension builds.

## 0.112.0

- Split UI into focused modules and replace the legacy GN Script MVP classes, operator IDs, Scene property, and generated node-group source/input metadata keys with shorter NF identifiers. This is a breaking change without migration for existing scripts, keymaps, saved UI state, or group metadata.

## 0.112.1

- Track completed UI registration steps in one rollback list, cancel the UI startup refresh on teardown, and retain failed cleanup actions for retry without hiding the registration error.

## 0.112.2

- Distinguish internal compiler failures from ordinary script diagnostics, preserve caught exceptions through compilation outcomes, and log unexpected failures with their traceback at existing UI reporting boundaries without changing Undo eligibility.

## 0.112.3

- Abort Mesh Compute prefix creation when inherited generated-resource metadata cannot be removed, allowing the existing build transaction to discard the incomplete copy.

## 0.112.4

- Propagate input-default and declaration metadata access failures so incomplete interface records cannot be published or silently replace existing records during a group update.

## 0.112.5

- Abort point-source construction when required Mesh Line origin or offset assignment fails, preserving the existing vector assignment fallback and native compilation rollback.

## 0.112.6

- Propagate failures to read user-edited socket defaults during root reconciliation instead of silently replacing them with empty values; preserve the original root on failure.

## 0.112.7

- Stop ownership resolution when reading a private-group marker or persistent root owner ID fails, preventing unverified groups from being treated as authoritative or duplicate owners from being ignored.

## 0.112.8

- Stop raw-node socket resolution when Blender cannot report socket availability, preventing positional selectors from silently targeting a different physical socket.

## 0.112.9

- Report package file and staging cleanup failures without undoing a committed inventory change, suppressing the primary installation error, or deleting an unvalidated install path.

## 0.112.10

- Report unexpected editor catalog member resolution failures while retaining available sibling completions and the normal rejection of ambiguous imports.

## 0.112.11

- Report failures to set cosmetic node and group names, labels, and color tags without interrupting successful materialization.

## 0.113.0

- Standardize Blender UI and editor class names on the `NF_` prefix and operator IDs on `nf.*`. Existing keymaps and scripts using the former `nodeforge.*` operator IDs require updates. Package IDs, storage keys, and add-on identity are unchanged.
- Simplify extension overload error handling, clarify the geometry-mode user diagnostic, and lower the broad-exception debt ceiling to 146.

## 0.113.1

- Decompose semantic expression analysis, callable resolution, and body lowering into focused handlers with explicit compilation state, preserving DSL behavior and generated IR.
- Add baseline-based semantic type checking and lower the function-length debt limits.

## 0.113.2

- Separate shared contracts, source environments, compilation workflows and Blender runtime ownership while preserving public authoring APIs and generated data.
- Enforce dependency layers and public import boundaries in CI.

## 0.113.3

- Consolidate compiler stages, semantic preparation, Blender lifecycle ownership and editor state while preserving supported source behavior and public authoring APIs.
- Expand checked type contracts and enforce complexity, function-size, annotation and exception-handling limits in CI.
- Remove special recognition of obsolete typed `input_*()` declarations. These calls now use the ordinary `Unsupported function: <name>` diagnostic; `input()` and `output()` remain supported.

## 0.113.4

- Group semantic analysis inputs into private phase records, remove unused imports and redundant casts, and enforce unused-import checks in runtime modules.
- Add test navigation and document dependency direction between runtime layers.
