# Bundled Libraries

NodeForge ships with the following libraries. Enabling the Blender extension installs them automatically and updates older installed versions when a newer bundled version is available.

| Library | Import name | Description | Documentation |
| --- | --- | --- | --- |
| Nodes | `nodes` | Generated functions for native Blender Geometry Nodes, with typed inputs, outputs, and node configurations. | [Guide](NODES_GUIDE.md), [Coverage Reference](NODES.md) |
| Modeling | `modeling` | Parametric modeling operations for profiles, surfaces, solids, transformations, and patterns. | [Reference](MODELING_METHODS.md), [Examples](MODELING_EXAMPLES.md) |
| Math | `math` | Scalar math operations and reusable mathematical and procedural functions. | [Methods](MATH_METHODS.md), [Functions](FUNCTIONS.md), [Examples](MATH_EXAMPLES.md) |
| L-System | `lsystem` | Procedural geometry generation through Lindenmayer systems and turtle interpretation. | [Guide](LSYSTEMS_SCRIPTING.md), [Reference](LSYSTEMS.md) |

## Use a library

Import a library by its import name from the `packages` namespace. Call its functions using that name or an alias:

```python
from packages import modeling as m

geometry = m.cube(size=2.0)
```

For additional packages, installation instructions, and package import rules, see the [Package Guide](PACKAGES.md).
