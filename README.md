# NodeForge

![NodeForge demo](media/demo-1.avif)

> **Disclaimer:** NodeForge is a vibe-coded project.

NodeForge is a Blender add-on for describing Geometry Nodes logic in a Python-like language. Executable statements create ordinary nodes directly in the current base Geometry Nodhttps://denikryt.github.io/NodeForge/es tree. User-defined functions compile to reusable nested Geometry Nodes groups with typed inputs and outputs.

## Installation

NodeForge requires Blender 5.2 or newer.

1. In Blender, open **Edit → Preferences → Get Extensions**.
2. Under **Repositories**, choose **Add Remote Repository** and enter `https://denikryt.github.io/NodeForge/index.json`.
3. Find **NodeForge**, click **Install**, and enable the add-on.

Installing through this repository lets you receive NodeForge updates in Blender.

To install directly from a ZIP instead, download the latest archive from [GitHub Releases](https://github.com/denikryt/NodeForge/releases/latest), then use **Get Extensions → Install from Disk...** and enable **NodeForge**. Installations from disk are updated by installing a newer ZIP manually.

If you used the earlier ZIP add-on, disable it before enabling the Extension. Your Packages and Local files remain in Blender's user-data directories.

## Quick start

1. Select a mesh object and open the **Geometry Node Editor**.
2. Click **New** to create a Geometry Nodes modifier and node tree for the object.
3. Press `N` and open the **NodeForge** tab in the sidebar.
4. Open a **Text Editor**, click **New**, and enter this `.nf` script:

```python
def make_cube(size: Float["Size"] = 2.0) -> Geometry:
    return cube(size)
```

5. Return to the NodeForge sidebar and select the new text in **Text Script**.
6. Click **Compile Script**. NodeForge adds a Group Node for `make_cube` to the open tree.
7. Connect the Group Node's **Value** output to the existing **Group Output** geometry input.

See the [Get Started guide](https://denikryt.github.io/NodeForge/docs/latest/GET_STARTED/) for the complete beginner workflow.

## The language at a glance

A module can mix function definitions, imports and ordinary executable statements:

```python
def move_x(
    geometry: Geometry,
    x_shift: Float["X Shift"] = 0.0
) -> Geometry["Geometry"]:
    
    return transform(
            geometry, 
            translation=vector(x_shift, 0, 0)
            )

def cube_pair(
    left: Float["Left"] = -1.0,
    right: Float["Right"] = 1.0
) -> Geometry['Cube Pair']:
    
    left_cube = move_x(cube(1.0), left)
    right_cube = move_x(cube(1.0), right)

    pair = join([left_cube, right_cube])
    
    return pair

pair = cube_pair()

sub_pair = node(
    "GeometryNodeSubdivisionSurface",
    inputs={"Mesh": pair, "Level": 2},
    output="Mesh",
    typ=Geometry,
)

center = cube(0.5)
combined = join([sub_pair, center])
```


`node(...)` is the universal low-level form for Blender nodes without a dedicated NodeForge wrapper. It creates an ordinary Blender node, which can be combined with typed function calls and other expressions.

NodeForge scripts can call reusable functions and can be extended through installable third-party packages. This allows project-specific operations and larger procedural components to become part of the language used by other scripts.

## Libraries

NodeForge ships with the following libraries, which are installed automatically when you enable the add-on:

- **Nodes** — functions for native Blender Geometry Nodes.
- **Modeling** — parametric modeling operations.
- **Math** — mathematical and procedural functions.
- **L-System** — procedural geometry generation using Lindenmayer systems.

See [Bundled Libraries](https://denikryt.github.io/NodeForge/latest/docs/LIBRARIES) for links to each library's documentation and how to use libraries in scripts.

You can also install third-party libraries or create your own NodeForge packages. See the [Package Guide](https://denikryt.github.io/NodeForge/docs/latest/PACKAGES) for instructions on creating and installing packages.

Reusable `.nf` files from the Local library, including folders added from disk with **Add Folder...**, can be imported and called from other scripts:

```python
from local import erosion
# erosion.nf exposes declarations, for example:
result = erosion.apply(geometry)
```

## Coverage

The generated Nodes library aims to cover as many native Blender Geometry Nodes and their configurations as NodeForge currently supports. See the [Nodes coverage reference](https://denikryt.github.io/NodeForge/docs/latest/NODES) for the full coverage table.

Blender nodes can also be created directly with [`node(...)`](https://denikryt.github.io/NodeForge/docs/latest/BUILTINS#raw-blender-node-construction).

### How the compiler works

Internally, NodeForge parses the source, resolves its types and operations, builds a semantic intermediate representation, and lowers that representation into Blender nodes. The compiler owns the translation from source-level logic to the final `GeometryNodeTree`, keeping the language-facing part of the system separate from Blender graph construction.

```text
NodeForge source
    ↓
Python AST
    ↓
semantic analysis and NFType checking
    ↓
typed Semantic IR
    ↓
Blender lowering and materialization
    ↓
existing base GeometryNodeTree + nested function GeometryNodeTrees
```

### Learn more in the documentation:
https://denikryt.github.io/NodeForge/docs/

### Support the developer:
https://www.patreon.com/c/nachitima
