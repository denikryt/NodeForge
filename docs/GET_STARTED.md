# Get Started with NodeForge

NodeForge turns `.nf` scripts into Blender Geometry Nodes. Executable statements build nodes in a base tree; typed functions create reusable groups or, with [inline compilation](SYNTAX.md#inline-compilation), native caller-tree nodes. See [Core Concepts](CORE_CONCEPTS.md) and [`.nf` Modules](MODULES.md) for the language model.

## Install NodeForge

NodeForge requires Blender 5.2 or newer. Install it through its Blender Extensions repository to receive updates in Blender:

1. Open **Edit → Preferences → Get Extensions**.
2. Under **Repositories**, choose **Add Remote Repository** and enter `https://denikryt.github.io/NodeForge/index.json`.
3. Find **NodeForge**, click **Install**, and enable it.

To install from a file, download the latest Extension ZIP from [GitHub Releases](https://github.com/denikryt/NodeForge/releases/latest). In **Get Extensions**, choose **Install from Disk...**, select the ZIP, and enable **NodeForge**. This also works offline after downloading the ZIP.

When switching from the earlier ZIP add-on, disable the old NodeForge add-on before enabling the Extension. Your Local files and installed packages remain in Blender's user-data directories.

The add-on adds a **NodeForge** tab to the Text Editor and Geometry Nodes editor sidebars. See [Bundled Libraries](LIBRARIES.md) for the libraries available after installation.

## Update NodeForge

For a repository installation, open **Get Extensions**, use **Refresh Remote**, then update **NodeForge** when available. You can enable **Check for Updates on Startup** for the repository.

For a ZIP installation, download a newer Extension ZIP and install it from disk again.

## Compile your first script

1. Select a mesh object in Object Mode.
2. Open a **Text Editor** and create a Text datablock with this script:

```python
def make_cube(size: Float["Size"] = 2.0) -> Geometry:
    return cube(size)
```

3. Click **Compile Script** in the Text Editor’s NodeForge sidebar or press `Ctrl+Shift+Enter` with the cursor in the Text Editor.

**Compile Script** creates a Geometry Nodes modifier and base tree if needed, then adds a Group Node for `make_cube`. Open the Geometry Nodes editor and connect its output to the base tree's **Group Output** Geometry input to display the cube. Change **Size** on the Group Node to see Blender reevaluate it.

A script can also build ordinary nodes directly:

```python
geometry = cube(2.0)
output(geometry)
```

**Compile Script** replaces all ordinary nodes in the target base tree with this script's nodes, including the Group Node from the previous example. The `output(geometry)` declaration connects Cube to the active **Group Output** and makes the object visible. Each compile with `output()` replaces the entire OUTPUT direction with the new declarations. To expose the cube size in the modifier, write `size = input(2.0)` and use `cube(size)`. See [Base-tree Group Input](BUILTINS.md#base-tree-group-input).

## Update a script

1. Edit the same Text in Blender's **Text Editor**.
2. Select the intended object and, if it has several modifiers, activate the intended Geometry Nodes modifier.
3. Click **Compile Script** again.

NodeForge uses the active Geometry Nodes modifier's tree. If it has no tree, NodeForge creates one. If the object has no Geometry Nodes modifier, NodeForge creates one. If it has Geometry Nodes modifiers but a different modifier is active, activate a Geometry Nodes modifier first. Compiling a shared tree updates that tree for all its users.

To compile directly from the Geometry Nodes editor, open its base tree and show one distinct Text in the same screen. The open base tree, including a pinned tree, is the target. Return from nested group editing before compiling.

If you changed the main graph, check its [connections after recompiling](MODULES.md#recompile-the-base-tree).

## Main actions

| Button | What it does |
| --- | --- |
| **Compile Script** | Compiles the current Text into the active modifier or the explicit Geometry Nodes editor base tree. |
| **Reload Function from Source** | Rebuilds a selected source-backed Function Group from its current source. |
| **Load Script From Selected NodeGroup** | Opens the selected function's stored module source as a new internal Text. |
| **Install Mesh Compute** / **Reload Compute** | Install or reload an experimental [Mesh Compute](MESH_COMPUTE.md) modifier on a Mesh object. |

For function source selection, shared groups, and Reload requirements, see [Refresh a compiled function](WRITING_FUNCTIONS.md#refresh-a-compiled-function).

## Use the Library panel

The **Library** panel contains reusable scripts and package tools. Install other packages through **Library → Packages**.

| Catalog | Purpose |
| --- | --- |
| **Local** | NodeForge-managed `.nf` files and read-only external source folders. |
| **Examples** | Bundled and package-provided example scripts. |
| **Packages** | Install and remove NodeForge packages. |

Select a Local or Examples `.nf` file and choose an action:

- **Compile** reads the complete module from disk and compiles it into the same target as **Compile Script**.
- **Open Script** displays the source in the Text Editor. Managed Local files open as file-backed Texts; if that file is already open, its current buffer is preserved. Linked Local files and Examples open as independent internal copies.
- **Install Mesh Compute** installs a trusted [Mesh Compute](MESH_COMPUTE.md) entry as a modifier on the selected Mesh.

Use the Text menu’s **Open NodeForge Script...** and **Save NodeForge Script As...** to open or save files with the `.nf` filter. Blender’s native **Save** writes an edited file-backed Text. Native Open and Save As also accept `.nf`; disable File Browser filtering to display these files. Newly opened NodeForge Texts start at the first line and omit `.nf` from the datablock name for native syntax highlighting. File-backed Texts retain their full file path. Compiling a Text uses its current buffer, including unsaved edits; compiling a catalog script reads the disk file.

Open Script in the Geometry Nodes editor uses the sole Text Editor on the same screen, or changes the invoking area to a Text Editor if there is no unique destination.

### Save a module to Local

1. Write or load a `.nf` module in a Text datablock.
2. Open **Library → Local** and browse to a NodeForge-managed folder.
3. Click **Save**, enter a file name, and confirm. Enable **Overwrite** to replace an existing file.

Use **Add Folder...** to register an existing directory of `.nf` files without copying it. Linked Local catalog files open as internal working copies; use **Save NodeForge Script As...** to save a copy to a destination you choose. The catalog does not write back to linked folders. **Remove from Local** removes the registration but keeps the external files. In managed Local storage, **Delete File** removes a selected file and **Delete Folder** removes an empty folder.

To call functions saved in Local from another script, see [Import functions](MODULES.md#import-functions).

## Text Editor completion (prototype)

Enable **NodeForge IntelliSense** in the Text Editor header. Completion suggests Core DSL functions, Local, Examples and package imports, imported members, and functions declared in the current Text. For example, typing `from examples.` lists source modules and directories, and `from examples.airship import ` lists definitions in that module. Call hints show parameter names, types, and defaults, plus available output names and types in return order.

Suggestions open during text editing and close when moving the caret or selecting text.

| Shortcut | Action |
| --- | --- |
| Alt + Down | Open suggestions or select the next suggestion. |
| Alt + Up | Select the previous suggestion. |
| Tab | Accept the selected suggestion when the list is active. |
| Escape | Close suggestions and call hints. |

Arrow keys move the caret, Enter starts a new line, and Shift + Tab keeps Blender's unindent action.

## What to read next

Start with [`.nf` Modules](MODULES.md), then use [DSL Syntax and Semantics](SYNTAX.md) and [Core DSL Built-ins](BUILTINS.md) as references. [Writing Functions](WRITING_FUNCTIONS.md) covers reusable declarations; [Package Guide](PACKAGES.md) covers distribution.
