# Writing Functions

Declare reusable functions with top-level `def` in a `.nf` module. Each parameter has a type annotation, and each function ends with a `return`. A file can declare several functions; [`.nf` Modules](MODULES.md#compose-the-base-tree) explains how to compile them for use in the base tree.

## Parameters and sockets

To expose parameters in the base-tree modifier, call the function from the top level with [input promotion](BUILTINS.md#promote-function-parameters). Function declarations and their defaults stay unchanged.


```python
def move(
    geometry: Geometry,
    offset: Vector["Translation"] = vector(0, 0, 1)
) -> Geometry["Moved Geometry"]:
    return transform(geometry, translation=offset)
```

Positional arguments follow parameter order. Inputs appear in that order until `panel(...)` groups or reorders them. `geometry` is required in an explicit call; `offset` has a default. The parameter identifier `offset` is also its keyword name. `Vector["Translation"]` changes only the Blender socket label. Keywords match parameter identifiers exactly, including case. Every runtime parameter needs an explicit type annotation, including parameters with defaults. The final compiler-only `__inline__` parameter may infer `Bool` from its default; see [Inline Compilation](SYNTAX.md#inline-compilation).

Function parameters support `Geometry`, `Float`, `Int`, `Bool`, `Vector`, `Color`, `Rotation`, `Material`, `Object`, `String`, and `Bundle`. You can declare defaults for `Float`, `Int`, `Bool`, `Vector`, `Color`, `Rotation`, and `String`. Parameters of `Geometry`, `Material`, `Object`, and `Bundle` are required.

A `Color` default is `(R, G, B, A)`, with four finite nonnegative numeric components. Blender stores each component as a 32-bit float. Alpha is retained independently; finite HDR values above `1.0` are valid. For example:

```python
def tint(value: Color = (0.2, 0.3, 0.4, 0.75)) -> Color:
    return value
```

`Color` values travel through group sockets and functions. Use `node()` to obtain or connect physical Color sockets; see [Raw Blender node construction](BUILTINS.md#raw-blender-node-construction).

A `Rotation` default supplies three XYZ Euler angles in radians. Each component must be a finite number representable as a 32-bit float; negative angles and values greater than a full revolution are valid. `.nf` integer literals and module constants retain the language's signed Int32 limits. The parameter and return value use Blender `NodeSocketRotation` sockets:

```python
def keep_rotation(value: Rotation = (0.0, -0.5, 7.0)) -> Rotation:
    return value
```

Runtime `Rotation` and `Vector` are distinct. To convert a runtime Euler `Vector` to a `Rotation`, use Blender's Euler to Rotation node explicitly:

```python
def as_rotation(euler: Vector) -> Rotation:
    return node("FunctionNodeEulerToRotation",
                inputs={ID("Euler"): euler}, output=ID("Rotation"), typ=Rotation)
```


```python
result = move(cube(1.0), offset=vector(0, 0, 2))
```

A `Float` parameter accepts `Float` or `Int` arguments. Other parameter types require matching argument types. A parameter without a declared default must be supplied in a source call, even if Blender gives its unlinked socket a native value.

Concrete defaults must be known at compile time. They use the final compile-time values in the defining module, including assignments after the function declaration:

```python
DEFAULT_SIZE = 1.0

def make_cube(size: Float = DEFAULT_SIZE) -> Geometry:
    return cube(size)

DEFAULT_SIZE = 2.0
shape = make_cube()
```

Grouped calls leave omitted optional inputs unlinked, using the declared default (`size = 2.0` above). Explicit constants can use Group Node input defaults. Inline calls may use [socket defaults or constant nodes](BUILTINS.md#input-values). These rules also apply to `.nf` functions imported from Local, Examples, and packages.

Constants in the calling module do not replace defaults in an imported function. Defaults cannot refer to function parameters.

### Optional inputs without a default value

Declare a typed parameter with `= None` to allow calls that leave its input unconnected. All supported runtime types accept this declaration.

```python
def plant(leaf: Geometry = None, stem: Geometry = None):
    return join(leaf, stem)

empty = plant()
with_stem = plant(stem=cube())
flat = plant(leaf=None, stem=cube(), __inline__=True)
```

A grouped call creates a Group Node with the complete typed interface. Omitted inputs use their native interface defaults; for Geometry and Bundle this means an unlinked socket, and for Object and Material the default is an empty reference. Internal connections and outputs stay intact.

An inline call leaves every consuming input of the omitted parameter unlinked. Each operation still creates its usual nodes and outputs. Aliases, direct returns, and forwarding to another typed function preserve the absence. Different consuming sockets can have different native defaults, so grouped and inline results may differ.

Use either omission or an explicit `None` for parameters declared with `= None`. Required parameters and parameters with concrete defaults reject a literal `None`. Forwarding a typed parameter is valid even when it has no physical source. `None` is an omission marker in these declarations and calls, not a runtime value.

When recompiling, an omitted input stays unlinked; previous incoming links are not restored. Compatible manually adjusted Group Node defaults can be retained. Supplying an actual argument takes precedence over previous manual input values.


Use `panel([geometry, offset], name="Transform", collapsed=True)` at the start of a function body to group its inputs in Blender's interface. Panels change socket layout while positional arguments continue to follow the function declaration. See [Interface Panels](BUILTINS.md#interface-panels).

Parameters use ordinary positional-or-keyword syntax. Positional-only parameters, keyword-only parameters, `*args`, and `**kwargs` are unsupported. Parameter names cannot replace built-ins, type names, constants such as `pi`, or compiler options `__unique__` and `__inline__`.

## Return values

End the function with exactly one `return` at the function body's indentation level. Return one value, a flat nonempty tuple, or a named result. Use branches to assign a result, then return it after the branches; early and branch-local returns are unsupported.

A single return annotation declares the output type; its `Type["Label"]` form also sets the output socket label. For positional multiple outputs, omit the return annotation and return a flat tuple. The compiler determines each output's type from its returned value.

```python
def measure(geometry: Geometry, scale: Float = 2.0):
    resized = transform(geometry, scale=vector(scale, scale, scale))
    doubled = scale * 2.0
    return resized, doubled

result, factor = measure(cube(1.0))
```

The output sockets above are **Resized** and **Doubled**, in return order. A returned variable such as `final_geometry` supplies the label **Final Geometry**. A single returned expression uses **Value**; expressions in a multiple return use **Value 1**, **Value 2**, and so on. Repeated labels receive numeric suffixes. An explicit output label must fit in 63 UTF-8 bytes.

The caller can unpack multiple outputs or select one with a compile-time integer index. A function can call other functions in its module. Recursive call cycles are not supported.

Save the module in Local to reuse its functions in other scripts. See [Import functions](MODULES.md#import-functions).

### Named results

Return a dictionary literal to name the outputs. Omit the return annotation. Each entry supplies a single socket value, and its key becomes the exact output name. Output sockets follow the order of the entries.

```python
def measure(size: Float):
    return {"mesh": cube(size), "Edge Length": size}

result = measure(2.0)
mesh = result.mesh
length = result["Edge Length"]
```

Use unique, nonempty string literals as keys, up to 63 UTF-8 bytes each. NUL characters are unsupported. Read a field with dot syntax when it preserves the exact name, or use a compile-time string key. Select fields before using them as socket values. Named results, including singletons, do not support positional indexing or unpacking.

## Inline wrappers

Set the final `__inline__` default to `True` for functions whose operations should appear in the caller's tree:

```python
def increment(value: Float, __inline__=True) -> Float:
    return value + 1.0

a = increment(index())
b = increment(index(), __inline__=False)
```

The first call builds a Math node in the current tree; the second creates a Group Node. A wrapper around a single `node(...)` operation can emit that native node directly. For call-site precedence, `__unique__` interaction, and nested-call behavior, see [Inline Compilation](SYNTAX.md#inline-compilation).

## Refresh a compiled function

Edit the function in its original source, select its Group Node, and click **Reload Function from Source**. Reload reads:

- the original Blender Text datablock for a function compiled from the Text Editor;
- the current file at its registered path for a Local or Examples function;
- the current installed package source for a package function.

The original Text must still exist and have a unique source binding. Opening another Text does not change the source used by this action. **Load Script From Selected NodeGroup** opens the stored module source as a new internal Text without changing the function's source binding.

Reload publishes the rebuilt function group for all Group Nodes using that shared group. A `__unique__` group retains its separate instance. Compatible sockets retain their native identifiers, so Blender can preserve existing links and input values. Existing instances in other trees keep their compatible input values rather than receiving new defaults.

Reload also updates inline bodies embedded in the selected grouped function. Inline calls in a base tree are refreshed by **Compile Script** on their calling script. Explicit standalone compiler APIs and compilation of uncalled independent declarations produce editable groups from definitions with `__inline__=True`.

The function name, parameter names, order, and types must match the compiled definition. Removing or renaming the definition, changing those parameters, or losing its source prevents Reload. To compile a changed signature, update the calling script and use **Compile Script**. For replacement of the base graph, see [Update a script](GET_STARTED.md#update-a-script).

Blender's **Make Single User** copies the group's source binding along with its nodes. Duplicate bindings prevent NodeForge from choosing an owner when compiling or reloading that function. To keep a manually created copy independent, select that copy in a Geometry Nodes editor. Click **Detach Source Ownership** in the NodeForge sidebar.

This retains the copy's graph and removes its source ownership. The original group can then be reloaded; the detached copy is edited manually and is no longer a source Reload target. For separate groups that retain source Reload, use [`__unique__=True`](SYNTAX.md#shared-and-unique-groups) when writing the calls.
