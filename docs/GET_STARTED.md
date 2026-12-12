# Get Started with NodeForge

NodeForge turns `.nf` scripts into Blender Geometry Nodes. Start with a script in Blender's Text Editor. See [Core Concepts](CORE_CONCEPTS.md) for how the language works.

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

1. Select a mesh object in **Object Mode**.
2. In the **Text Editor**, create a Text and paste this script:

```python
size = input(2.0, name="Size")
output(cube(size))
```

3. Open the **NodeForge** sidebar with `N` and click **Compile Script**. You can also press `Ctrl+Shift+Enter` in the Text Editor.
4. Change **Size** on the Geometry Nodes modifier to resize the cube.

NodeForge uses the active Geometry Nodes modifier and creates one if needed. See [Writing Functions](WRITING_FUNCTIONS.md) to make reusable groups.

## Update a script

1. Edit the same Text.
2. Select the object and activate the Geometry Nodes modifier you want to update.
3. Click **Compile Script** again.

A script that builds nodes at the top level replaces ordinary nodes in the target tree, including nodes you added by hand. A shared tree changes for all its users. See [Recompile the base tree](MODULES.md#recompile-the-base-tree).

## Main actions

| Button | What it does |
| --- | --- |
| **Compile Script** | Compiles the current Text. |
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

In **Local** or **Examples**, select a `.nf` file and choose **Compile** to run the file or **Open Script** to edit it in the Text Editor. **Compile** reads the saved file. **Compile Script** uses the text you see in the editor, including unsaved edits. For Mesh Compute scripts, use [Install Mesh Compute](MESH_COMPUTE.md).

To open or save a `.nf` file from the Text Editor, use **Text → Open NodeForge Script...** or **Text → Save NodeForge Script As...**. Files in a managed Local folder open as file-backed Texts, so Blender's **Save** writes to that file. Examples and linked Local files open as working copies. Use **Save NodeForge Script As...** to save a copy.

### Save a module to Local

1. Write or load a `.nf` module in a Text datablock.
2. Open **Library → Local** and browse to a NodeForge-managed folder.
3. Click **Save**, enter a file name, and confirm. Enable **Overwrite** to replace an existing file.

Use **Add Folder...** to register an existing folder of `.nf` files. **Remove from Local** removes the folder from the catalog and leaves its files on disk. In managed Local storage, use **Delete File** or **Delete Folder** to remove a file or an empty folder.

To call functions saved in Local from another script, see [Import functions](MODULES.md#import-functions).

## Text Editor completion (prototype)

Turn on **NodeForge IntelliSense** in the Text Editor header for suggestions while typing. It completes functions and imports and shows parameter names, defaults, and return types. Use `Alt+Down` and `Alt+Up` to browse suggestions, `Tab` to accept one, and `Escape` to close the popup.

## What to read next

Start with [`.nf` Modules](MODULES.md), then use [DSL Syntax and Semantics](SYNTAX.md) and [Core DSL Built-ins](BUILTINS.md) as references. [Writing Functions](WRITING_FUNCTIONS.md) covers reusable declarations; [Package Guide](PACKAGES.md) covers distribution.
