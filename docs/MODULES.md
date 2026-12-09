# `.nf` Modules

A `.nf` file is a module. It can declare reusable functions, build nodes in the open Geometry Nodes tree, or do both. Modules can also contain imports and compile-time constants.

```python
def make_cube(size: Float = 2.0) -> Geometry:
    return cube(size)

def lift(geometry: Geometry, height: Float = 1.0) -> Geometry:
    return transform(geometry, translation=vector(0, 0, height))

def raised_cube(size: Float = 2.0) -> Geometry:
    return lift(make_cube(size), height=3.0)

plain = cube(0.5)
raised = raised_cube(2.0)
```

Compiling this module places the following nodes:

```text
Base tree
├─ Cube                     plain
└─ Raised Cube (Group Node) raised
   └─ Inside: Make Cube → Lift
```

## Define functions

Declare any number of top-level functions in one file. Their typed parameters and returns define Group Node sockets.

This module contains only declarations:

```python
def small_cube() -> Geometry:
    return cube(0.5)

def large_cube() -> Geometry:
    return cube(2.0)
```

See [Writing Functions](WRITING_FUNCTIONS.md) for parameter types, defaults, socket labels, panels, and return values.

Every function declaration in the selected module must have a valid signature, defaults, panels, and return shape, including functions that are not called. An invalid unused declaration rejects compilation before nodes are added. Runtime operations in a function body are checked when that function is compiled.

Functions can be called before their declarations appear in the file. Function bodies can call other functions in the same module. Recursive call cycles are not supported. See [Reusable Functions](SYNTAX.md#reusable-functions) for group sharing and `__unique__`.

## Compose the base tree

1. Select an object and open the script in a **Text Editor**.
2. Click **Compile Script** or press `Ctrl+Shift+Enter`. The active Geometry Nodes modifier supplies the target tree; NodeForge creates a modifier/tree if needed.
3. Declare `output(geometry)` in the top-level script, or open the Geometry Nodes editor and connect geometry manually when there is no output declaration.

For a Local or Examples file, **Compile** reads the entire module directly from disk. Both actions follow the same compilation rules. See [Get Started](GET_STARTED.md#update-a-script) for choosing a target and using a pinned Geometry Nodes editor.

To add groups to a tree you built by hand, keep the node-building code inside functions. **Compile Script** adds missing groups and keeps the nodes already in the tree.

To build the main tree from your script, write node-building code at the top level. **Compile Script** replaces the ordinary nodes in that tree, including any you added by hand. It keeps **Group Input** and **Group Output**. The script can author the INPUT direction with [`input()`](BUILTINS.md#base-tree-group-input) and the OUTPUT direction with `output()`; each unauthored direction is kept. A script that only declares inputs and forwards geometry keeps ordinary nodes in place.

In either case, each function the module never calls appears as a separate Group Node. For example, the declarations above add two groups, `small_cube` and `large_cube`.

### Recompile the base tree

Edit the same Text and click **Compile Script** again. When the top-level code builds no nodes, existing groups with the same function name and parameter signature are updated for all their users. Missing groups appear in a row starting at (0, 0), regardless of where previous nodes are placed. New groups are selected; if no new nodes are needed, the current selection stays unchanged. Compatible interface sockets keep their native identifiers. Check connections if you remove sockets or change their types.

After rebuilding the main tree, NodeForge restores eligible links to **Group Input** and, without an authored `output()`, **Group Output** when it can match the sockets. With `output()`, only the newly declared sources are connected to the active Group Output. For declaring or reading inputs in your script, see [Base-tree Group Input](BUILTINS.md#base-tree-group-input).

In the current base tree, compatible manually edited and unlinked Group Node inputs keep their values unless the script supplies a new argument. Untouched inputs follow the new function defaults. Other trees retain their compatible socket values and connections through Blender.

Use an editable base tree. Compilation validates the module before creating a modifier or building a graph. A newly created modifier starts with a Geometry input connected to a Geometry output. When graph construction fails, a successfully created pass-through tree remains attached. Undo can remove it. Animation and drivers are not supported by compilation.

A compiled Text has its own stable source identity. Compiling the same file directly from Local or Examples uses the file's registered path instead. Even a file-backed Text and its corresponding disk file have separate identities, so compiling both can add distinct function groups. Reload continues to use each group's original source.

## Import functions

Save the first example as `geometry.nf` in **Library → Local**, or register its folder with **Add Folder...**. Import its namespace and select functions by name:

```python
from local import geometry

shape = geometry.make_cube(2.0)
raised = geometry.lift(shape, height=1.5)
```

To import one function directly, use its file path and declared name:

```python
from local.geometry import lift as raise_geometry

raised = raise_geometry(cube(1.0), height=1.5)
```

Nested `Local` files use imports such as `from local.terrain.geometry import lift`;
selected `Examples` files work similarly. Package modules are addressed at the
call site after importing the package:

```python
from packages import shapes

geo = shapes.mesh.primitives.make_cube(2.0)  # functions/mesh/primitives.nf
```

For short-name resolution and naming conflicts, see
[Importing package callables](PACKAGES.md#importing-package-callables).

Importing `geometry.nf` makes its functions available; its top-level `plain` and `raised` statements do not run in the importing script. The module namespace itself is not callable. An imported function is materialized when called. See [Imports](SYNTAX.md#imports) for the supported import forms.
