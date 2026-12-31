# Test coverage map

The unified `.nf` frontend is the only supported source language as of Issue #48.
Regression tests verify its public behavior and the reusable Blender datablock
backend independently. Checks which historically assumed implicit root I/O,
generated interface declarations, bare file-as-callable imports, or automatic
root-group creation are **not** evidence of the unified language contract.

## Issue #48 — source language and group composition

| Contract | Positive and negative regression targets |
| --- | --- |
| **S01 — unified module** | `tests/unit/test_source_modules.py` mixed declarations, exact AST snapshot and source-location errors; `tests/blender/test_unified_direct_composition.py` ordinary top-level composition and rejected root I/O. |
| **S02 — definitions/entries** | `tests/unit/test_source_modules.py`, `tests/unit/test_source_call_graph.py` declarations, aliases, duplicate names, source-ordered compile-time pruning, static-loop cross-iteration state, directed-cycle diagnostics and entries; `tests/blender/test_unified_definition_only_entries.py`, `tests/blender/test_runtime_loop_index_shadowing.py` nested branches, automatic placement and evaluated static-loop dependencies. |
| **S03 — signatures/labels** | `tests/unit/test_function_signatures.py`, `tests/unit/test_unified_call_binding.py` explicitly declared types, missing-annotation errors, labels and logical/physical socket mapping; `tests/blender/test_unified_definition_only_entries.py` required sockets and typed runtime loop counts. |
| **S04 — defaults/requiredness** | `tests/unit/test_function_signatures.py`, `tests/unit/test_unified_call_binding.py` absent default versus Blender fallback, compile-time defaults, invalid values and missing required parameters. |
| **S05 — source argument binding** | `tests/unit/test_unified_call_binding.py` exact keywords, positional arguments, label-keyword rejection, invalid/duplicate arguments and panels. |
| **S06 — returns** | `tests/unit/test_function_bodies.py` terminal return, annotations, tuple result names and invalid shapes; `tests/blender/test_unified_module_materialization.py` physical group outputs. |
| **S07 — bodies/panels** | `tests/unit/test_function_bodies.py`, `tests/unit/test_function_signatures.py`, `tests/blender/test_unified_final_regressions.py` typed AST bodies, prefix panels and obsolete interface declarations. |
| **S08 — Local module paths** | `tests/unit/test_unified_local_modules.py` qualified/nested imports, direct member aliases and exact definition origin; `tests/blender/test_unified_module_materialization.py` resolved imported group. |
| **S09 — Local collisions** | `tests/unit/test_unified_local_modules.py` module/function-name collisions, unknown members, missing modules and file/directory ambiguity. |
| **S10 — directory imports** | `tests/unit/test_unified_local_modules.py`, `tests/unit/test_examples_directory_index.py`, `tests/blender/test_examples_directory_imports.py` nested Local/Examples module-member paths, aliases, ambiguity and rejection of legacy file calls. |
| **S11 — package exports** | `tests/unit/test_unified_package_exports.py` each definition as a package member, export collisions and frozen snapshots; `tests/blender/test_unified_catalog_add.py`, `tests/blender/test_library_catalogs.py` selected package/Local member Add and missing-source failures. |
| **S12 — laziness/dependencies** | `tests/unit/test_unified_package_exports.py`, `tests/unit/test_unified_local_modules.py`, `tests/unit/test_source_call_graph.py`, `tests/blender/test_unified_module_materialization.py` import-only resolution without runtime composition. |
| **S13 — initial base composition** | `tests/blender/test_unified_direct_composition.py`, `tests/blender/test_unified_definition_only_entries.py`, `tests/blender/test_unified_ui_integration.py` existing level-0 group, correct nodes, missing targets and retained user links. |
| **S14 — nested groups/shared-unique** | `tests/unit/test_unified_module_materialization.py`, `tests/blender/test_unified_module_materialization.py`, `tests/blender/test_unified_group_authority.py` physical groups, owner identity and unique instances. |
| **S15 — canonical identity** | `tests/unit/test_source_modules.py`, `tests/unit/test_compiler_identities.py`, `tests/blender/test_unified_group_authority.py` module/definition scope and duplicated authoritative owner detection. |
| **S16 — one revision** | `tests/unit/test_source_modules.py`, `tests/unit/test_unified_package_exports.py`, `tests/blender/test_unified_catalog_add.py`, `tests/blender/test_module_compile_time_fingerprints.py` parsed snapshot reuse, used-constant fingerprint changes, package revision freezing and Add without importing top-level statements. |
| **S17 — in-place group updates** | `tests/blender/test_unified_module_selected_reload.py`, `tests/blender/test_unified_selected_unique_reload.py`, `tests/blender/test_unified_source_detachment.py`, `tests/blender/test_unified_group_authority.py`, `tests/blender/test_module_compile_time_fingerprints.py`, `tests/blender/test_update_group.py` authority, stable datablock pointers, unique selected reload, detachment and interface preservation. |
| **S18 — breaking syntax** | `tests/unit/test_unified_local_modules.py`, `tests/blender/test_unified_direct_composition.py`, `tests/blender/test_unified_final_regressions.py` negative tests for removed source forms; new frontend has no legacy-selection branch. |
| **S19 — interface migration** | `tests/unit/test_function_signatures.py`, `tests/blender/test_unified_selected_unique_reload.py`, `tests/blender/test_update_group.py` stable parameter origins, physical sockets and compatible values/links. |
| **S20 — runtime role** | `tests/unit/test_unified_runtime_capabilities.py`, `tests/blender/test_unified_runtime_capability_preflight.py` ROOT/NESTED restrictions, unused imports and nested extensions. |
| **S21 — operators/editor** | `tests/unit/test_unified_editor_signatures.py`, `tests/unit/test_editor_intelligence.py`, `tests/blender/test_unified_ui_integration.py`, `tests/blender/test_unified_catalog_add.py` symbol names, base tree target, Add and detachment. |
| **S22 — diagnostics and atomicity** | `tests/blender/test_unified_initial_composition_rollback.py`, `tests/blender/test_unified_runtime_capability_preflight.py`, `tests/blender/test_unified_final_regressions.py`, `tests/blender/test_unified_group_authority.py` attempted-node cleanup, nested/resource rollback, destructive extension preflight, bad source and duplicate owners. |

## Issue #48 Semantic Fixes Rev2 (F01–F12)

| Contract | Regression targets |
| --- | --- |
| **F01 — isolated mutable CT function state** | `tests/unit/test_rev2_semantic_contracts.py`, `tests/unit/test_compile_time_state.py` independent scan, aliased/nested lists and unsupported resource copying; `tests/blender/test_unified_semantic_scope.py` physical sibling isolation. |
| **F02 — unknown path/loop soundness** | `tests/unit/test_rev2_semantic_contracts.py`, `tests/unit/test_source_call_graph.py` branch ordering, no cross-arm leakage, conservative joins, zero/many loop iterations and static iteration writes; `tests/blender/test_unified_semantic_scope.py` false recursion and `test_runtime_loop_index_shadowing.py` physical execution. |
| **F03 — defining-module final CT defaults** | `tests/unit/test_rev2_semantic_contracts.py`, `tests/unit/test_function_signatures.py` default context and caller isolation; `tests/blender/test_unified_semantic_scope.py`, `tests/blender/test_rev2_module_snapshot_reload.py` unlinked socket defaults and in-place Reload. |
| **F04–F05 — eager pure declarations, lazy physical groups** | `tests/unit/test_rev2_semantic_contracts.py` used/unused invalid contracts; `tests/blender/test_unified_semantic_scope.py`, `tests/blender/test_rev2_module_snapshot_reload.py` negative preflight and no graph changes. |
| **F06–F09 — lexical ownership and definite assignment** | `tests/unit/test_rev2_semantic_contracts.py` AST inventory, `tests/unit/test_rev2_lexical_runtime.py`, `tests/unit/test_source_call_graph.py` parameter/local shadowing, verified alias chains, copied numeric locals, non-callable calls without false graph edges and read-before-assignment; `tests/blender/test_unified_semantic_scope.py` evaluated shadowing and rollback-safe failure; `tests/blender/test_runtime_loop_index_shadowing.py` dynamic/static loop index restoration. |
| **F10 — source attempt and in-place update isolation** | `tests/blender/test_rev2_module_snapshot_reload.py`, `tests/blender/test_unified_selected_unique_reload.py`, `tests/blender/test_module_compile_time_fingerprints.py` current Local/package snapshots, owner pointers and shared/unique preservation. |
| **F11 — process-local UI lifecycle** | `tests/blender/test_addon_lifecycle.py` repeated register/unregister, partial class/editor registration cleanup, generated resource preservation, editor catalog refresh and restart. |
| **F12 — retained scope boundaries** | Existing `test_unified_runtime_capability_preflight.py`, `test_unified_initial_composition_rollback.py` and source-syntax negative tests retain runtime capability, failure-only cleanup and no selective level-0 reconciliation. Mesh Compute migration remains separate. |

## Blender characterization snapshots (Issue #48)

`tests/blender/expression_characterization/cases/manifest.json` now includes
`top-level` fixtures that compile directly into an existing `GeometryNodeTree`.
They pin forward declarations with ordinary nodes, automatic entry selection,
multi-level nesting, shared callees, Local module/member imports, alias identity,
`__unique__` ownership, typed panel defaults, tuple outputs, lexical shadowing,
static root loops, preservation of preexisting user links and controlled failures.
The `top_level_reachable_subgraph` case pins A→B→C nesting and direct C sharing
with root cubes, while unused D and E→B must not create physical groups.
The harness also tests the ordinary expression-group route; it records nested
physical group dependencies and reference sharing in deterministic JSON.
`test_cases.py` independently pins sharing, nesting and interface/link invariants
so baseline regeneration alone cannot silently change these contracts.

Regenerate only selected top-level snapshots with
`blender -b --factory-startup --python tests/blender/expression_characterization/harness.py -- --tag top-level`.
All committed snapshots must be checked against the scenario's intended graph,
not accepted solely because a recorder produced them.

## Reusable infrastructure (not legacy source-language compatibility)

- `tests/unit/test_semantic_ir.py`, `tests/unit/test_semantic_analysis.py`,
  `tests/unit/test_semantic_backend_contract.py`: typed IR, expression semantics,
  stable identity, pure preparation and early diagnostics.
- `tests/unit/test_function_instances.py`, `tests/unit/test_function_materializer.py`,
  `tests/unit/test_compiler_identities.py`: materialization ownership and dependency
  tracking, reusable group scopes, fingerprints and instance keys.
- `tests/unit/test_package_inventory.py`, `tests/unit/test_package_resolution_regressions.py`:
  package inventory consistency, export availability and failure propagation.
- `tests/blender/test_update_group.py`, `tests/blender/test_generated_resources.py`:
  function datablock updates, reversible graph publication, interface default/link
  migration and post-commit resource retirement.
  Explicit generated-ID kind registration and invalid-kind rejection are also
  verified without relying on inferred Blender ID kinds.
- `tests/blender/test_unified_source_detachment.py`,
  `tests/blender/test_unified_selected_unique_reload.py`: explicit copied-owner
  detachment and in-place selected group updates, including `.blend` reopen.
- `tests/blender/test_unified_initial_composition_rollback.py`,
  `tests/blender/test_unified_runtime_capability_preflight.py`: bounded failed-attempt
  recovery and restricted Extension API v2 execution in user-managed trees.

Run Python unit tests with `pytest tests/unit`. Run Blender 5.2+ integration
with `blender -b --factory-startup --python tests/run_pytest_in_blender.py -- tests/blender`.
Record both suites separately. The pre-Issue-#48 baseline is not validation of the
new language. Do not require selective reconciliation of previously inserted
level-0 nodes or repeated direct-composition semantics: both are excluded from #48.

## Root-only Mesh Compute follow-up

The explicit private modifier installation path now prepares exactly one typed
function entry with `ROOT` semantic capability. Other function bodies remain
`NESTED`, and direct level-0 compilation into user-owned base trees continues
to reject Mesh Compute. The removed generated-root interface
source route is not restored. Runtime resource publication, rollback, session
lifecycle, Reload, and modifier input migration use their existing backends.

`tests/blender/test_mesh_compute_modifier_binding.py`,
`test_mesh_compute_reload.py`, `test_mesh_compute_ui.py`,
`test_examples_mesh_compute.py`, and the other Mesh Compute integration tests
exercise the restored typed-entry path. The bundled erosion source now has a
typed root entry; full numerical use requires the separate NodeForge Math
package and installed Python dependencies.

The previously observed Blender add-on double-unregister failure was fixed by
Rev2 F11. The full **non-Mesh Compute** Blender suite now includes this
lifecycle regression as a passing test rather than a baseline exception.


## Plan 50 — explicit direct and named function results

- Source named singleton/multi, exact keys, aliases and reuse: `source_named_singleton`, `source_named_multi`, `failure_named_projection` characterization cases; `test_named_function_results.py` in unit and Blender suites.
- Static direct/tuple/named and dynamic explicit shapes: `extension_static_named`, `extension_dynamic_direct`, `extension_dynamic_explicit_shapes`, `extension_dynamic_semantic_state`, `failure_dynamic_result_shape`, `failure_direct_projection`; existing `extension_dynamic_singleton` and `extension_dynamic_mixed` remain named controls. `test_extension_dynamic_results.py` and `test_named_function_results.py` cover exact result validation, physical ownership, transactions and group updates. Typed direct forwarding covers Float, Vector and Geometry in both workflows and materialization modes, including rollback of a failed second call and successful retry.
- Bundled Nodes static and invocation-dependent output contracts: `nodes_single_output`, `nodes_dynamic_output_shapes`, `nodes_named_multi_collection` use installed bundled sources in isolated inventories. The independent native verifier checks socket identity, ordered schema, marker and grouped interface; the generator suite exercises malformed required output records and failure atomicity.
- Editor result resolution and field projection: `test_editor_intelligence.py`. Independent characterization assertions pin exact output labels, native source identifiers and shared call occurrences.

## Plan 51 — structured extension parameters and dynamic node collections

- SP-01–05 / AR51-01: `tests/unit/test_extension_structured_parameters.py` covers fixed typed dictionary/list admission, independent leaf acquisition, typed Vector detachment, defaults and mutation isolation, exact keys, malformed declarations and flat transport. `tests/blender/test_extension_structured_parameters.py` checks physical delivery, static defaults, both materialization modes and grouped runtime input labels. The existing Extension API and CTFE suites retain ordinary, variadic and semantic-state controls.
- SP-06–07: `tests/blender/test_named_function_results.py` checks the generated Capture dictionary and Menu list against independent native references, including all supported collection types/domains, exact punctuation/Unicode labels, static defaults, evaluated geometry, rejection of obsolete syntax and equal-type input swaps. `test_bundled_nodes_generator.py` checks emitted validators, phase isolation, schema failures and deterministic generation. The three verifier smoke scripts and full catalogue matrix check physical identities and input/output provenance.
- SP-08 / AR51-02: `test_extension_structured_parameters.py` (Blender) checks scoped labels, exact declaration identities, reordering, external defaults/links, physical type/provenance validation and rollback. Existing update and IV-10 tests retain source/ordinary input policies and C16 live-node restoration.
- SP-09: `test_editor_intelligence.py` covers the public container signature/default displays, complete dynamic receiver resolution, exact field keys, invalid/incomplete arguments, nested commas, keyword completion and shadowing. `test_editor_popup.py` retains the Blender UI regression coverage.
- SP-10: generated source checks, coverage generation, package bootstrap and release integration verify the bundled upgrade and compatibility boundary; core built-in Capture remains covered by `test_capture_attribute.py`.
- SP-11 / PS51-01: `test_capture_attribute.py`, `test_root_extension_materialization.py`, the existing root transfer/update and raw-node suites exercise node-local collection copy, root publication, gapped physical IDs, duplicate display labels, linked/default values, late rollback, save/reopen and failure injection.
- Characterization: `extension_structured_parameters`, `nodes_structured_mixed`, `failure_structured_duplicate_key`; the migrated `nodes_named_multi_collection` snapshot reflects the new scoped input label. Independent invariants in `expression_characterization/test_cases.py` check physical slots, child inputs, defaults, and one-call reuse.

## Issue #54 — Text Editor and catalog workflow

| Contract | Regression targets |
| --- | --- |
| **S01, S05 — exact editor source and explicit base** | `test_source_workflow.py`, `test_text_compile_operator.py`, `test_unified_root_update_ui.py`: unsaved Text, same-screen distinct selection, blank/missing/ambiguous sources, explicit nested/pinned base. |
| **S02–S04, S13 — exact target and preparation/publication** | `test_compile_workflow.py`: supported selected objects, active modifier, null binding, shared native users, semantic failure before provisioning, assignment and identity-cleanup faults, retained scaffold, real native discard failure in both modes, and Core dirty status. |
| **S07–S09 — full-module disk source and identity** | `test_source_workflow.py`, `test_catalog_script_workflow.py`, `test_unified_catalog_add.py`, `test_unified_module_selected_reload.py`: canonical owner, stale/invalid path, single environment, dirty buffer versus disk, independent definitions and root statements, standalone/import/Reload compatibility. |
| **S10–S11 — Open and save** | `test_text_editor_file_workflow.py`: exact file-backed reuse, internal copies, native Save and Save As, duplicate/missing/invalid paths, reveal failure and independent editor contents; `workflow_save_reopen.py` checks the persisted Text identity and modifier target across .blend reopen. |
| **S12 — trusted runtime and semantic exports** | `test_mesh_compute_ui.py`, `test_examples_mesh_compute.py`, `test_mesh_compute_reload.py`, `test_nested_package_functions.py`: ordinary Compile rejects root-only runtime, explicit installation, callback evaluation, retained package export identities and removed Functions UI. |
| **S06, S14–S15 — editor panels and lifecycle** | `test_workflow_panels.py`, `test_addon_lifecycle.py`, `test_ui_library_panels_contract.py`, `test_ui_package_contract.py`: shared panel draws, exact action labels, target preview, editor-specific panels/controls, registration ledger, compact package labels and canonical IDs. |
| **S16–S17 — placement and selection** | `test_workflow_placement_selection.py`: Text/GN/Local/Examples fixed anchor and batch spacing, no duplicate placement, retained node positions, new-only selection, active node and no-op selection, manually linked evaluated cube. Native graph publication and rollback remain covered by Compiler Core tests. |

Windowed acceptance: `text_compile_undo_redo_ui.py` exercises the actual shortcut, native .nf file browser and provisioning Undo/Redo; `root_update_undo_redo_ui.py` exercises pinned/shared root history and partial-publication Undo. These scripts require a working display and Blender’s window event loop.

## Plan 53 — classes (CL-01–CL-16)

Unit names below refer to `tests/unit/test_source_classes.py`; Blender names
refer to `tests/blender/test_source_classes.py`. Case IDs refer to
`tests/blender/expression_characterization/cases/manifest.json`.

| Requirement | Unit / Blender tests | Characterization cases |
| --- | --- | --- |
| CL-01 Declarations and fields | Unit: `test_class_declarations_forward_refs_defaults_and_methods`, `test_invalid_class_contracts`, `test_raw_bundle_field_has_exact_logical_type`. Blender: `test_raw_bundle_class_field_round_trip`, `test_raw_bundle_field_rejects_class_coercion`. | `classes_declarations`, `classes_invalid_field`, `classes_raw_bundle_field` |
| CL-02 Constructor binding | Blender: `test_class_constructor_and_nested_projection_evaluated_geometry`, `test_class_invalid_use_preserves_original_graph`. | `classes_construct`, `classes_invalid_constructor` |
| CL-03 Native construction | Blender: `test_native_bundle_signature_accepts_all_planned_field_types`, `test_native_bundle_signature_transport_and_repeated_reads`, `test_class_constructor_and_nested_projection_evaluated_geometry`. | `classes_runtime_constructor`, `classes_nested` |
| CL-04 Nominal identity | Unit: `test_nominal_types_and_physical_transport`, `test_same_name_classes_and_aliases_are_nominal`. Blender: `test_raw_bundle_field_rejects_class_coercion`, `test_class_invalid_use_preserves_original_graph`. | `classes_nominal_mismatch`, `classes_invalid_nominal_argument` |
| CL-05 Projection | Blender: `test_class_constructor_and_nested_projection_evaluated_geometry`, `test_class_object_projection_preserves_independent_info_configuration`, `test_native_bundle_signature_transport_and_repeated_reads`. | `classes_nested`, `classes_invalid_member` |
| CL-06 Assignment | Unit: `test_field_store_target_is_a_write_to_the_root_binding`. Blender: `test_class_store_is_functional_and_preserves_previous_projection`, `test_class_invalid_store_preserves_original_graph`. | `classes_store`, `classes_nested_store`, `classes_invalid_store` |
| CL-07 Function transport | Blender: `test_class_input_independent_entry`, `test_prepared_class_interface_materializes_without_source_session`. | `classes_function_transport`, `classes_inline_transport`, `classes_named_tuple_transport`, `classes_unique_transport`, `classes_definition_only_typed_entry` |
| CL-08 Methods | Unit: `test_canonical_method_owners_and_signature_roundtrips`, `test_method_vertices_are_dependency_only`. Blender: `test_shared_method_receivers_return_types_and_definition_names`, `test_invalid_method_calls_leave_root_unchanged`. | `classes_methods`, `classes_method_recursion`, `classes_methods_invalid_self`, `classes_methods_invalid_argument` |
| CL-09 Method groups and receivers | Blender: `test_shared_method_receivers_return_types_and_definition_names`, `test_class_method_statements_do_not_mutate_receiver_or_create_builder_state`. | `classes_methods_inline_unique`, `classes_methods_nested_receivers`, `classes_method_rebind`, `classes_method_statement_dispatch` |
| CL-10 Chaining | Blender: `test_shared_method_receivers_return_types_and_definition_names`. | `classes_method_chain`, `classes_documented_segment` |
| CL-11 Control flow | Unit: `test_class_control_flow_ir_requires_exact_nominal_type`, `test_repeat_mutation_discovery_deduplicates_nested_field_and_root_writes`. Blender: `test_class_switches_and_unrolled_construction`, `test_class_repeat_nested_field_update`, `test_nested_repeat_carries_one_record_at_each_boundary`, `test_repeat_interpolates_class_parameters_before_mesh_construction`, `test_invalid_class_control_flow_preserves_root`. | `classes_if_and_unrolled`, `classes_repeat_nested_store`, `classes_repeat_interpolation`, `classes_switch_invalid_nominal`, `classes_branch_invalid_nominal`, `classes_repeat_invalid_nominal`, `classes_repeat_invalid_raw_bundle` |
| CL-12 Modules and recursion | Unit: `test_class_only_package_owner_type_lookup`, `test_mutual_imports_with_finite_layout_and_lazy_dependencies`, `test_cross_module_class_field_cycle`, `test_same_name_classes_and_aliases_are_nominal`. Blender: `test_methods_with_same_declaration_path_in_distinct_modules`, `test_private_method_reload_from_class_only_source_owner`. | `classes_field_cycle`, `classes_methods_import_cycle`, `classes_methods_unused_dependency`, `classes_methods_missing_dependency` |
| CL-13 Boundary rejection | Unit: `test_class_values_rejected_at_external_boundaries`, `test_class_parameter_cannot_be_promoted_at_root`, `test_class_leaf_is_runtime_value_but_never_constant_or_structural_array`. Blender: `test_class_invalid_use_preserves_original_graph`, `test_raw_bundle_field_rejects_class_coercion`. | `classes_array_boundary`, `classes_root_output_boundary`, `classes_array_invalid_nested`, `classes_array_invalid_append`, `classes_native_bundle_after_removal` |
| CL-14 Interface reuse and Reload | Unit: `test_schema_digest_transitive_order_and_defaults`, `test_interface_schemas_are_unique_detached_rows`, `test_class_interface_schema_changes_without_changing_pass_through_ir`. Blender: `test_class_group_metadata_corruption_is_controlled`, `test_mixed_class_raw_schema_update_preserves_compatible_links`, `test_class_schema_reload_removes_only_incompatible_native_links`, `test_root_text_private_method_reload_after_save_reopen`, `test_class_input_independent_entry`, `test_prepared_class_interface_materializes_without_source_session`. | `classes_schema_shared_interface`, `classes_schema_passthrough`, `classes_definition_only_typed_entry` |
| CL-15 Typed Bundle markers and labels | Unit: `test_class_marker_is_computed_once_per_prepared_layout`. Blender: `test_native_typed_bundle_store_search_switch_repeat_and_copy`, `test_prepared_class_interface_materializes_without_source_session`, `test_shared_method_receivers_return_types_and_definition_names`. | `classes_construct`, `classes_methods`, `classes_documented_segment` |
| CL-16 Legacy API removal and docs | `tests/blender/test_bundle_runtime.py::test_removed_bundle_builtin_is_unresolved_and_can_be_redeclared`; `tests/unit/test_editor_intelligence.py::test_removed_bundle_builtins_are_not_suggested`. | `classes_removed_builtin_bundle`, `classes_removed_builtin_bundle_get`, `classes_removed_builtin_bundle_set`, `classes_removed_builtin_input_bundle`, `classes_native_bundle_after_removal`, `classes_documented_segment` |

Coverage is scoped to the listed cases. Extension dependency slots have not
been separately fault-injected; class-specific GUI Undo/popup interactions,
UNIQUE save/reopen in isolation and every receiver-label permutation are not
individually covered by this matrix.


## Architecture and consolidation contracts

| Contract | Regression targets |
| --- | --- |
| Runtime owners, canonical public identities and import boundaries | `tests/unit/test_layer_contracts.py`, `tests/unit/test_module_boundaries.py`; the ten Import-linter contracts in `pyproject.toml` |
| Source snapshot identity and binding validation | `tests/unit/test_source_modules.py`, `tests/unit/test_source_call_graph.py` |
| IR values, calls and structural arrays | `tests/unit/test_semantic_ir.py`, `tests/unit/test_semantic_ir_calls.py`, `tests/unit/test_semantic_ir_structures.py` |
| Compile-time evaluation and mutable state | `tests/unit/test_consteval.py`, `tests/unit/test_compile_time_state.py` |
| Physical function materialization | `tests/unit/test_function_materializer.py`, `tests/blender/test_unified_module_materialization.py` |
| Editor state, registration rollback and pinned history | `tests/blender/test_editor_popup.py`, `tests/blender/test_addon_lifecycle.py`, `tests/blender/test_editor_history.py`; `tests/blender/root_update_undo_redo_ui.py` for actual UI-event-loop Undo/Redo |
| Best-effort cleanup and primary errors | `tests/blender/test_generated_resources.py`, `tests/blender/test_mesh_compute_resource_provenance.py` |
| Conversion, reference and title fallbacks | `tests/unit/test_raw_nodes.py`, `tests/unit/test_package_inventory.py`, `tests/blender/test_interface_panels.py`, `tests/blender/test_empty_geometry_point_line.py`, `tests/blender/test_library_functions.py` |
| Quality gate arithmetic and failure handling | `tests/unit/test_quality_metrics.py`: nested/class-method lengths, annotation denominators, public omissions, missing scopes, traversal errors and every ceiling |
| Release scope and generated sources | `tests/unit/test_release_workflow_publication.py`, `tests/unit/test_package_release_bootstrap.py`, `tests/unit/test_nodegen_cli.py`, `tests/unit/test_nodegen_coverage.py`; installed `tests/blender/verify_extension_release.py` |

The unit coverage report includes branches in `semantic`, `core` and `blender`.
It measures ordinary-CPython execution of those modules; native Blender behavior
is exercised separately by the Blender suite and UI acceptance scripts.
Annotation inventory coverage is a signature-presence measure. Static checking
covers `semantic`, `blender`, `workflow` and selected `core` contracts as configured
in `pyproject.toml`; UI/editor/root bodies remain outside that scope.
