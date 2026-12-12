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

Use [**Compile Script** in the Text Editor](GET_STARTED.md#compile-your-first-script) to build into the active Geometry Nodes modifier. To choose a tree directly, open it in the **Geometry Nodes Editor**, keep one script visible in a Text Editor on the same screen, and click **Compile Script** in the Geometry Nodes sidebar. This also works with a pinned tree. Return to its main tree before compiling.

To add groups to a tree you built by hand, keep the node-building code inside functions. A script that only declares inputs or passes existing geometry to `output()` also keeps ordinary nodes. To rebuild the main graph from source, write code that creates nodes at the top level. This replaces the ordinary nodes in the tree.

In either case, each function the module never calls appears as a separate Group Node. The declarations above add groups for `small_cube` and `large_cube`.

### Recompile the base tree

Use the same Text or catalog file to update its groups. Compiling an open Text and compiling its file from the catalog can create separate groups, even when they contain the same code.

After rebuilding a tree, check the links to **Group Input** and **Group Output**. NodeForge restores compatible links when it can match the sockets. The [`output()` statement](BUILTINS.md#base-tree-group-output) sets its own output links.

Compatible values you changed on unlinked Group Node inputs in the main tree are kept unless the script supplies a new argument. Inputs you haven't changed follow the new defaults. Use an editable tree and check its connections after removing sockets or changing their types.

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
