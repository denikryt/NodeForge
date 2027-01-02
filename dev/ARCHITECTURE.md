# Architecture

## Directories

| Location | Responsibility |
| --- | --- |
| [core/](../core/) | Shared types, identities, errors and detached contracts |
| [semantic/](../semantic/) | Source analysis, compile-time evaluation and IR |
| [environment/](../environment/) | Packages, catalogs and external source selection |
| [extensions/](../extensions/) | Python extension declarations and owner sessions |
| [blender/](../blender/) | Native nodes, sockets, groups and generated resources |
| [workflow/](../workflow/) | Compile, Add and Reload orchestration |
| [mesh_compute/](../mesh_compute/) | Callback declarations and buffer validation |
| [blender/mesh_compute/](../blender/mesh_compute/) | Mesh Compute modifiers, runtime and transports |
| [editor/](../editor/) | Completion, signatures and editor interaction |
| [ui/](../ui/) | Blender operators, panels, properties and registration |
| [packages/](../packages/) | Bundled Nodes and Modeling sources |
| [tests/](../tests/) | Unit, Blender and installed-extension tests |
| [tools/](../tools/) | Node generation and quality checks |

## Import direction

The layer order runs from UI to shared contracts:

`ui → editor → workflow → blender → environment → extensions.registry → extensions.interface → semantic → mesh_compute → core`

Imports point toward lower layers. Additional restrictions, including Blender-independent
semantic analysis and declaration modules, are defined in the
[Import-linter contracts](../pyproject.toml). Runtime module initialization is acyclic;
recursive source compilation stays inside `semantic` through local imports.
See [boundary tests](../tests/unit/test_module_boundaries.py) and
[public contract tests](../tests/unit/test_layer_contracts.py).

## Entry points and contracts

| Find | Location |
| --- | --- |
| Compile operator | [ui/operators_compile.py](../ui/operators_compile.py): `NF_OT_compile_expression` |
| Target selection and compile outcome | [workflow/compile_workflow.py](../workflow/compile_workflow.py): `TargetPlan`, `CompileOutcome`, `compile_to_target` |
| Prepare, publish, Add and Reload | [workflow/compiler.py](../workflow/compiler.py) |
| Text and file source selection | [workflow/source_workflow.py](../workflow/source_workflow.py): `SourceInput` |
| Package inventory and installation | [environment/packages.py](../environment/packages.py) |
| Catalog discovery | [environment/catalog.py](../environment/catalog.py) |
| Resolved external selections | [environment/resolved_environment.py](../environment/resolved_environment.py): `ResolvedEnvironment` |
| Parsed source snapshots | [semantic/source_snapshots.py](../semantic/source_snapshots.py): `SourceModuleSnapshot`, `ClassDeclaration` |
| Source parsing and module resolution | [semantic/source_modules.py](../semantic/source_modules.py) |
| Source definition and Mesh Compute entry preparation | [semantic/source_preparation.py](../semantic/source_preparation.py) |
| Callable preparation and snapshot caches | [semantic/source_callable_session.py](../semantic/source_callable_session.py): `SourceCallableSession` |
| Function signatures and bodies | [semantic/function_signatures.py](../semantic/function_signatures.py), [semantic/function_bodies.py](../semantic/function_bodies.py) |
| Compile-time evaluation | [semantic/consteval.py](../semantic/consteval.py), [semantic/compile_time.py](../semantic/compile_time.py) |
| Typed intermediate representation | [semantic/ir.py](../semantic/ir.py) |
| IR-to-node lowering | [blender/ir_lowering.py](../blender/ir_lowering.py) |
| Physical build request | [blender/group_build_request.py](../blender/group_build_request.py): `BlenderGroupBuildRequest` |
| Native publication transaction | [blender/group_backend.py](../blender/group_backend.py): `BlenderGroupBuildTransaction` |
| Mesh Compute modifier installation, switching and retirement | [blender/mesh_compute/modifier_lifecycle.py](../blender/mesh_compute/modifier_lifecycle.py) |
| Group ownership and eligibility | [blender/group_authority.py](../blender/group_authority.py) |
| Socket interfaces and input delivery | [blender/interface.py](../blender/interface.py), [blender/input_delivery.py](../blender/input_delivery.py) |
| Generated ID ownership and cleanup | [blender/generated_resources.py](../blender/generated_resources.py) |
| Extension declarations and owner loading | [extensions/interface.py](../extensions/interface.py), [extensions/registry.py](../extensions/registry.py) |
| Physical extension context | [blender/extension_context.py](../blender/extension_context.py): `ExtensionBackendContext`, `ExtensionBackendValue` |
| Completion and signature lookup | [editor/intelligence.py](../editor/intelligence.py): `SymbolIndex`, `cursor_assistance` |
| Editor state and popup registration | [editor/blender_ui.py](../editor/blender_ui.py): `_EditorRuntimeState` |
| Pinned editor Undo/Redo recovery | [blender/editor_history.py](../blender/editor_history.py): `_EditorHistoryState` |
| Public authoring exports | [__init__.py](../__init__.py), [extension_api.py](../extension_api.py), [extension_annotations.py](../extension_annotations.py), [extension_semantic_api.py](../extension_semantic_api.py), [extension_result_api.py](../extension_result_api.py) |
| Import rules and static analysis settings | [pyproject.toml](../pyproject.toml) |
| Metric calculations and limits | [tools/quality/metrics.py](../tools/quality/metrics.py) |
| Test commands | [TESTING.md](TESTING.md) |
