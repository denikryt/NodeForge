# Core DSL Built-ins Reference

Core built-ins are primitive operations registered by the NodeForge add-on and available without imports.

## Type Names

| Type | Meaning |
| --- | --- |
| `Geometry` | Blender geometry socket. |
| `Float` | Blender-compatible binary32 floating-point value or field. |
| `Int` | Signed 32-bit integer value or field. |
| `Bool` | Boolean value or field. |
| `Vector` | 3-component vector value or field. |
| `Material` | Blender material socket. |
| `Object` | Blender object socket with Object Info access. |
| `String` | Blender string socket. String literals can also be used as compile-time names and options. |
| `Bundle` | Blender bundle socket containing named runtime values. |

The type names above also serve as tokens for APIs such as `node(..., typ=...)`, `node(..., outputs=...)`, local parameter annotations, and `bundle_get(..., typ=...)`. NodeForge values are typed socket wrappers: a value may be a lowered constant, a linked runtime field, or geometry. Most built-ins accept literals or runtime values of the declared type.

## Compile-Time Constants

NodeForge exposes three numeric constants in every source file.

| Constant | Value |
| --- | --- |
| `pi` | π, approximately `3.141592653589793` |
| `tau` | 2π, approximately `6.283185307179586` |
| `e` | Euler’s number, approximately `2.718281828459045` |

```python
def example():
    turn = tau
    half_turn = pi
    base = e
    return turn, half_turn, base
```

## `range` Loops

### `range(stop)`
### `range(start, stop)`
### `range(start, stop, step)`

In a `for` loop, compile-time integer arguments unroll the loop during compilation. Inside a typed function, `range(count)` with a runtime `Int` count creates a Repeat Zone.

| Parameter | Type | Description |
| --- | --- | --- |
| `start` | compile-time `Int` | First integer. Defaults to `0`. |
| `stop` | compile-time `Int`, or runtime `Int` in `range(stop)` | Exclusive upper bound. |
| `step` | compile-time `Int` | Step size. Defaults to `1`. |

With compile-time arguments, returns `List[Int]`. The runtime form is used as the iterable of a `for` loop and requires one argument. See [For Statements](SYNTAX.md#for-statements).

```python
def example():
    BASE_COUNT = 4
    EXTRA_COUNT = 2
    COUNT = BASE_COUNT + EXTRA_COUNT

    items = []
    for i in range(COUNT):
        offset = vector(i * 1.25, 0, 0)
        geo = cube(size=1.0)
        moved = transform(geo, translation=offset)
        items.append(moved)
    result = join(items)
    return result
```

## Compile-Time Helper Calls

These helpers are evaluated during compilation. They do not create Geometry Nodes sockets and cannot operate on runtime values.

### `len(value)`

Returns the length of a compile-time list, tuple, or string.

| Parameter | Type | Description |
| --- | --- | --- |
| `value` | compile-time `List`, `Tuple`, or `String` | Sequence whose length is known during compilation. |

Returns: compile-time `Int`.

```python
sizes = [0.5, 1.0, 1.5]
count = len(sizes)
step = 1.0 / count

def example(value: Float = step):
    return value
```

### `sum(value)`

Returns the numeric sum of a compile-time list or tuple.

| Parameter | Type | Description |
| --- | --- | --- |
| `value` | compile-time numeric `List` or `Tuple` | Sequence whose elements can be added during compilation. |

Returns: compile-time `Int` when every element is `Int` (and for an empty sequence); otherwise compile-time `Float`. Reduction is left-to-right, using the same signed-32 `Int` and binary32 `Float` arithmetic as source expressions. `Bool` elements are rejected.

```python
def example():
    sizes = [0.5, 1.0, 1.5]
    total = sum(sizes)
    count = len(sizes)
    average = total / count
    geo = cube(size=average)
    return geo
```

## Function interfaces

Typed `def` parameters and `return` define group sockets. See [Writing Functions](WRITING_FUNCTIONS.md).

## Interface Panels

### `panel([input_a, input_b, ...], name="Name", collapsed=False)`

Places function input sockets in a native Blender interface panel. Write `panel(...)` in the initial declarative part of the function body.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `inputs` | literal list or tuple of input variable names | required | One or more group inputs in their panel order. |
| `name` | compile-time `String` | required | Non-empty panel name. Panel names must be unique. |
| `collapsed` | compile-time `Bool` | `False` | Whether the panel is closed by default. |

Returns: statement only.

Each group input can belong to one panel. Inputs omitted from `panel(...)` remain at the root of the group interface. Inputs inside each panel follow its member order. If a parameter appears in several panel declarations, the last declaration determines its panel. Positional call arguments always follow the function parameter order. Computed values and function results are not interface inputs and cannot be panel members.

```python
def example(radius: Float = 1.0, segments: Int = 32):
    panel([radius, segments], name='Shape', collapsed=True)

    geo = cube(size=radius)
    return geo
```

## Object Values

An `Object` value exposes the outputs of Blender's Object Info node as properties.

| Property | Returns | Description |
| --- | --- | --- |
| `.geometry` | `Geometry` | Geometry from the selected object. |
| `.location` | `Vector` | Object location in the configured transform space. |
| `.rotation` | `Vector` | Object rotation. |
| `.scale` | `Vector` | Object scale. |

### `object.info(transform_space="ORIGINAL", as_instance=True)`

Configures the Object Info node used by subsequent property access and returns the same `Object` value.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `transform_space` | compile-time `String` | `"ORIGINAL"` | `"ORIGINAL"` or `"RELATIVE"`. |
| `as_instance` | compile-time `Bool` | `True` | Return geometry as an instance when enabled. |

You may call `.info()` more than once to set the options separately. Configure it before reading any Object property; the configuration is fixed when the first property creates the Object Info node.

```python
def example(source: Object):
    source.info(transform_space='RELATIVE')
    source.info(as_instance=False)

    offset = source.location
    geo = transform(source.geometry, translation=-offset)
    return geo
```

## Bundles

Bundles carry named runtime values through one Blender socket. Bundle items support `Float`, `Int`, `Bool`, `Vector`, `Color`, `Geometry`, `Material`, `Object`, `String`, and nested `Bundle` values. Bundles can cross group and reusable-function sockets and can be carried through runtime `if` and `repeat_range(...)` state.

### `bundle(**items)`

Creates a Bundle from named keyword items. The keyword names become item names.

Returns: `Bundle`.

```python
def example(weight: Float = 0.5):
    data = bundle(
        geometry=cube(size=1.0),
        weight=weight,
    )
    return data
```

### `bundle_get(bundle, path, typ=Type)`

Reads an item from a Bundle.

| Parameter | Type | Description |
| --- | --- | --- |
| `bundle` | `Bundle` | Bundle to read. |
| `path` | `String` | Runtime bundle item path. |
| `typ` | type token | Expected item type and output socket type. |

Returns: the runtime type selected by `typ`.

`typ=` is required because an incoming Bundle does not declare the type of each item to the script. The path can be a string literal or a runtime `String`.

```python
def example(data: Bundle, path: String = 'weight'):
    weight = bundle_get(data, path, typ=Float)
    return weight
```

### `bundle_set(bundle, path, value)`

Stores or replaces one item and returns the resulting Bundle.

| Parameter | Type | Description |
| --- | --- | --- |
| `bundle` | `Bundle` | Input Bundle. |
| `path` | `String` | Runtime bundle item path. |
| `value` | supported runtime value | Item value to store. |

Returns: `Bundle`.

The stored item type is inferred from `value`.

```python
def example(data: Bundle, path: String = 'weight', weight: Float = 1.0):
    updated = bundle_set(data, path, weight)
    return updated
```

## Field inputs

Field built-ins read Blender Geometry Nodes context fields. They take no arguments and do not accept keywords.

| Function | Returns | Description |
| --- | --- | --- |
| `position()` | `Vector` | Current element position field. |
| `normal()` | `Vector` | Current element normal field. |
| `index()` | `Int` | Current element index field. |
| `id()` | `Int` | Current element ID field. |

### `position()`

Returns the current element position field. Use it when a formula should be relative to the existing point or vertex position.

```python
def example():
    pts = points(32)
    base_position = position()
    offset = vector(0, 0, 1)
    new_position = base_position + offset
    pts = set_position(pts, new_position)
    return pts
```

### `normal()`

Returns the current element normal field. Use it for displacement or orientation formulas that depend on surface direction.

```python
def example():
    geo = cube(size=2.0)
    surface_normal = normal()
    displacement = surface_normal * 0.25
    base_position = position()
    new_position = base_position + displacement
    geo = set_position(geo, new_position)
    return geo
```

### `index()`

Returns the current element index field. Use it for per-element spacing, alternating patterns, and procedural ordering.

```python
def example():
    pts = points(32)
    i = index()
    x = i * 0.1
    z = i * 0.25
    pos = vector(x, 0, z)
    pts = set_position(pts, pos)
    return pts
```

### `id()`

Returns the current element ID field. Use it as a stable per-element random seed when available.

```python
def example():
    pts = points(64)
    element_id = id()
    offset = (element_id % 10) * 0.1
    base_position = position()
    delta = vector(0, 0, offset)
    new_position = base_position + delta
    pts = set_position(pts, new_position)
    return pts
```

## Vector construction and vector math

### `vector(x, y, z)`

Creates a `Vector` from three numeric components. Positional arguments and `x=`, `y=`, `z=` keywords are supported.

| Parameter | Type | Description |
| --- | --- | --- |
| `x` | `Float` | X component. |
| `y` | `Float` | Y component. |
| `z` | `Float` | Z component. |

Returns: `Vector`.

```python
def example(height: Float = 2.0):
    offset = vector(x=0.0, y=0.0, z=height)
    geo_1 = cube()
    geo_2 = transform(geo_1, translation=offset)
    return geo_2
```

Vector components can be read with `.x`, `.y`, and `.z`.

```python
vec_1 = vector(1, 2, 3)

def example(v: Vector = vec_1):
    vec_2 = vector(v.x, v.y, 0)
    value_3 = length(vec_2)
    return value_3
```

### Vector functions

| Function | Signature | Returns | Description |
| --- | --- | --- | --- |
| `length` | `length(v)` | `Float` | Vector length. |
| `distance` | `distance(a, b)` | `Float` | Distance between two vectors. |
| `dot` | `dot(a, b)` | `Float` | Dot product. |
| `normalize` | `normalize(v)` | `Vector` | Normalized vector. |
| `cross` | `cross(a, b)` | `Vector` | Cross product. |
| `reflect` | `reflect(a, b)` | `Vector` | Reflection vector. |
| `project` | `project(a, b)` | `Vector` | Projection vector. |

```python
def example():
    vec_1 = vector(1, 1, 0)
    n = normalize(vec_1)
    vec_2 = vector(0, 0, 1)
    side = cross(n, vec_2)
    pos = n + side * 0.5
    return pos
```

## Geometry

Pass a `Geometry` value explicitly when changing its positions or attributes. Use `set_position(geometry, ...)` and `store_named_attribute(geometry, ...)`; each returns the resulting Geometry.

### `points(count)`

Creates point geometry with `count` points.

| Parameter | Type | Description |
| --- | --- | --- |
| `count` | `Int` | Number of points. Compile-time constants and runtime Int values are supported. |

Returns: `Geometry`.

```python
def example(count: Int = 32):
    pts = points(count)
    value_1 = index()
    vec_2 = vector(value_1 * 0.1, 0, 0)
    pts = set_position(pts, vec_2)
    return pts
```

### `grid(width, height)`

Creates a planar mesh grid on the XY plane and stores the generated UV field for `grid_uv()` in the current script scope.

| Parameter | Type | Description |
| --- | --- | --- |
| `width` | `Int` | Number of vertices in X. |
| `height` | `Int` | Number of vertices in Y. |

Returns: `Geometry`.

```python
def example():
    geo = grid(16, 16)
    uv = grid_uv()
    height = (uv.x + uv.y) * 0.5
    new_position = vector(uv.x * 2.0, uv.y * 2.0, height)
    geo = set_position(geo, new_position)
    return geo
```

### `grid_uv()`

Returns the UV coordinates produced by the most recent `grid(width, height)` call in the current script scope. `grid_uv()` requires a preceding `grid(...)` call.

Returns: `Vector` with `.x` and `.y` in the `0..1` range.

```python
def example():
    geo = grid(8, 8)
    uv = grid_uv()
    height = (uv.x - 0.5) * (uv.y - 0.5)
    base_position = position()
    offset = vector(0, 0, height)
    geo = set_position(geo, base_position + offset)
    return geo
```

### `set_position(geometry, position, selection=True)`

Sets point positions on geometry.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `geometry` | `Geometry` | required | Input geometry. |
| `position` | `Vector` | required | New position field. |
| `selection` | `Bool` | `True` | Optional field mask. |

Returns: `Geometry`.

```python
def example():
    pts = points(32)
    i = index()
    mask = (i % 2) == 0
    pos = vector(i * 0.1, 0, i * 0.02)
    pts = set_position(pts, pos, selection=mask)
    return pts
```

### `store_named_attribute(geometry, name, value, selection=True, domain="POINT", type=None)`

Stores a named attribute on geometry.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `geometry` | `Geometry` | required | Input geometry. |
| `name` | compile-time or runtime `String` | required | Attribute name. |
| `value` | `Float`, `Int`, `Bool`, `Vector`, or `Color` | required | Attribute value field. Arrays are rejected. |
| `selection` | `Bool` | `True` | Optional field mask. |
| `domain` | compile-time `String` | `"POINT"` | `"POINT"`, `"EDGE"`, `"FACE"`, `"CORNER"`, `"CURVE"`, or `"INSTANCE"`. |
| `type` | compile-time `String` or `None` | `None` | Optional Blender data type override, for example `"FLOAT"`, `"INT"`, `"BOOLEAN"`, `"VECTOR"`, or `"COLOR"`. |

Returns: `Geometry`.

```python
def example():
    pts = points(64)
    i = index()
    height = i * 0.02
    pos = vector(i * 0.05, 0, height)
    pts = set_position(pts, pos)
    pts = store_named_attribute(pts, 'height', height, domain='POINT', type='FLOAT')
    return pts
```

The attribute `name` can also be a runtime `String` parameter.

### `capture_attribute(geometry, value, selection=True, domain="POINT", type=None)`

Captures a field on geometry as an anonymous attribute. The function returns both the updated Geometry and the captured field value.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `geometry` | `Geometry` | required | Geometry on which to capture the field. |
| `value` | `Float`, `Int`, `Bool`, `Vector`, or `Color` | required | Field to capture. |
| `selection` | `Bool` | `True` | Optional field mask. |
| `domain` | compile-time `String` | `"POINT"` | `"POINT"`, `"EDGE"`, `"FACE"`, `"CORNER"`, `"CURVE"`, or `"INSTANCE"`. |
| `type` | compile-time `String` or `None` | `None` | Optional captured-result type override: `"FLOAT"`, `"INT"`, `"BOOLEAN"`, `"VECTOR"`, or `"RGBA"`. The value type is used when omitted. |

Returns: `(Geometry, captured value)`.

```python
def example():
    geo = grid(16, 16)
    height = position().z
    geo, captured_height = capture_attribute(
        geo,
        height,
        domain='POINT',
    )
    return geo, captured_height
```

The two results can also be stored as one result and selected with a compile-time index.

```python
captured = capture_attribute(cube(), normal())
geo = captured[0]
captured_normal = captured[1]
```

### `sample_index(geometry, value, index, domain="POINT", clamp=False)`

Samples a field from a specific element index of another geometry. The result has the same runtime type as `value`.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `geometry` | `Geometry` | required | Geometry whose selected domain is sampled. |
| `value` | `Float`, `Int`, `Bool`, `Vector`, or `Color` | required | Field to evaluate on the sampled geometry. |
| `index` | compile-time `Int` or runtime `Int` | required | Element index. Compile-time indices use the same signed 32-bit `Int` domain as runtime integer values. |
| `domain` | compile-time `String` | `"POINT"` | `"POINT"`, `"EDGE"`, `"FACE"`, `"CORNER"`, `"CURVE"`, or `"INSTANCE"`. Matching is case-insensitive and normalized to the canonical token. |
| `clamp` | compile-time `Bool` | `False` | Sets the Sample Index node's Clamp option. |

Returns: the same type as `value`.

```python
def example(sampled_index: Int = 0):
    geo = grid(8, 8)
    source_height = position().z
    sampled_height = sample_index(
        geo,
        source_height,
        sampled_index,
        domain='POINT',
        clamp=True,
    )
    return sampled_height
```

`domain` and `clamp` configure the generated node and must therefore be known at compile time. `index` may remain a runtime `Int`.

For Color attributes, `store_named_attribute()` and `sample_index()` use Blender `FLOAT_COLOR`; `capture_attribute()` uses the `RGBA` item-constructor token and returns a `Color` field. The optional `type=` on Capture selects the captured result type, while Store selects the Blender attribute data type. Explicit overrides retain Blender-supported conversions: for example, capturing a `Float` with `type="VECTOR"` returns a `Vector`, and storing a `Float` with `type="COLOR"` writes a Color attribute.

### `set_material(geometry, material)`

Assigns a material to geometry. Pass a runtime `Material` value or a compile-time material name. A named material is created when it does not exist.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Input geometry. |
| `material` | `Material` or compile-time `String` | Material socket value or Blender material name. |

Returns: `Geometry`.

```python
def example():
    geo = cube(size=2.0)
    geo = set_material(geo, 'NodeForge Material')
    return geo
```

```python
def example(material: Material):
    geo = set_material(cube(size=2.0), material)
    return geo
```


### `empty_geometry()`

Creates a valid Geometry value with zero elements. Use it as the neutral starting value for generated geometry collections, optional branches, and repeat-loop accumulators.

Returns: `Geometry`.

```python
def example(count: Int = 3):
    geo = empty_geometry()
    for i in repeat_range(count):
        part = transform(cube(0.25), translation=vector(i, 0, 0))
        geo = join(geo, part)
    return geo
```


### `geometry_builder()`

Creates a script-local Geometry accumulator for procedural construction. The builder is a compiler object, not a Geometry value. Add Geometry values with `add(...)` or `extend(...)`, then read `builder.geometry` when a Geometry snapshot is needed.

Supported operations:

| Operation | Description |
| --- | --- |
| `builder.add(geometry)` | Append one Geometry value. |
| `builder.extend([geometry_a, geometry_b])` | Append an array of Geometry values in order. |
| `builder.geometry` | Return the accumulated Geometry at that source position. |

A new builder with no additions returns the same empty Geometry value as `empty_geometry()`. Builder objects cannot be output, aliased, captured by local functions, or passed to built-ins; use `builder.geometry` whenever a normal Geometry value is required.

```python
def example():
    builder = geometry_builder()
    for size in [0.5, 1.0, 1.5]:
        builder.add(cube(size))
    return builder.geometry
```

Inside `repeat_range(...)`, builder mutations become Repeat Zone Geometry state updates. The same builder can combine compile-time additions, runtime-loop additions, and post-loop additions.

```python
def example(steps: Int = 4):
    builder = geometry_builder()
    pos = vector(0, 0, 0)
    for i in repeat_range(steps):
        next_pos = pos + vector(1, 0, 0)
        builder.add(line(pos, next_pos))
        pos = next_pos
    return builder.geometry
```

### `point(position)`

Creates one point and sets its position. `position` can be a literal vector expression or a runtime `Vector` value.

| Parameter | Type | Description |
| --- | --- | --- |
| `position` | `Vector` | Point position. |

Returns: `Geometry`.

```python
def example(pos: Vector = (0, 0, 1)):
    geo = point(pos)
    return geo
```

### `line(start, end)`

Creates a curve line segment between two endpoints. `start` and `end` can be literal vector expressions or runtime `Vector` values.

| Parameter | Type | Description |
| --- | --- | --- |
| `start` | `Vector` | Start endpoint. |
| `end` | `Vector` | End endpoint. |

Returns: `Geometry`.

```python
def example(start: Vector = (0, 0, 0), end: Vector = (1, 0, 0)):
    geo = line(start, end)
    return geo
```

### `cube(size=1.0)`

Creates a cube mesh.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `size` | `Float`, `Int`, or `Vector` | `1.0` | Cube side length or per-axis size. Positional and `size=` forms are supported. |

Returns: `Geometry`.

```python
def example(size: Float = 1.0):
    geo_1 = cube(size=size)
    return geo_1
```

### `join(geometry, ...)`
### `join([geometry_a, geometry_b, ...])`

Joins multiple geometry values. Arguments can be separate geometry values, arrays of geometry values, or one literal list/tuple of geometry values. A supplied empty array such as `join([])` returns `empty_geometry()`. A call with no arguments is still invalid.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` values or an array of `Geometry` values | Geometry values to join. A supplied array may be empty. |

Returns: `Geometry`.

```python
def example():
    geo_1 = cube(size=0.4)
    vec_2 = vector(-1, 0, 0)
    geo_3 = transform(geo_1, translation=vec_2)
    geo_4 = cube(size=0.4)
    vec_5 = vector(1, 0, 0)
    geo_6 = transform(geo_4, translation=vec_5)
    geo_7 = points(8)
    parts = [geo_3, geo_6, geo_7]
    geo_8 = join(parts)

    empty_parts = []
    empty = join(empty_parts)
    return geo_8
```

### `transform(geometry, translation=None, scale=None, rotation=None)`

Transforms geometry. `translation`, `scale`, and `rotation` can be supplied by keyword. The first two transform options can also be supplied as positional arguments after `geometry`.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `geometry` | `Geometry` | required | Input geometry. |
| `translation` | `Vector` | no transform | Translation vector. |
| `scale` | `Float`, `Int`, or `Vector` | no transform | Scale value. Use `vector(x, y, z)` for non-uniform scale. |
| `rotation` | `Vector` | no transform | Euler rotation in radians. |

Returns: `Geometry`.

```python
def example():
    geo = cube(size=1.0)
    vec_1 = vector(0, 0, 1)
    vec_2 = vector(2, 1, 0.5)
    geo = transform(geo, translation=vec_1, scale=vec_2)
    return geo
```

### `polyline(points)`

Creates curve geometry from a compile-time list of vector points.

| Parameter | Type | Description |
| --- | --- | --- |
| `points` | compile-time list of vectors | Ordered points for the polyline. |

Returns: `Geometry`.

```python
def example():
    vec_1 = vector(-1, 0, 0)
    vec_2 = vector(0, 1, 0)
    vec_3 = vector(1, 0, 0)
    shape = polyline([vec_1, vec_2, vec_3])
    return shape
```

## Instancing

### `instance_on_points(instance, points, selection=True, scale=None, rotation=None, realize=True)`

Instances one geometry value on point geometry.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `instance` | `Geometry` | required | Geometry to instance. |
| `points` | `Geometry` | required | Point geometry receiving the instances. |
| `selection` | `Bool` | `True` | Points on which to create instances. |
| `scale` | value accepted by the underlying instance helper | Blender default | Optional instance scale. |
| `rotation` | value accepted by the underlying instance helper | Blender default | Optional instance rotation. |
| `realize` | compile-time `Bool` | `True` | When true, realizes instances before returning. |

Returns: `Geometry`.

```python
def example():
    pts = points(12)
    value_1 = index()
    vec_2 = vector(value_1 * 0.3, 0, 0)
    pts = set_position(pts, vec_2)
    geo_3 = cube(size=0.15)
    vec_4 = vector(1, 1, 1)
    selection = index() % 2 == 0
    geo = instance_on_points(geo_3, pts, selection=selection, scale=vec_4, realize=True)
    return geo
```

### `realize_instances(geometry)`

Realizes instances on geometry.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry containing instances. |

Returns: `Geometry`.

```python
def example():
    pts = points(6)
    geo_1 = cube(size=0.2)
    instanced = instance_on_points(geo_1, pts, realize=False)
    geo_2 = realize_instances(instanced)
    return geo_2
```

## Raw Blender node construction

### `node(bl_idname, props={...}, inputs={...}, output=..., typ=...)`
### `node(bl_idname, props={...}, inputs={...}, outputs={...})`

Creates a Blender node directly. Use this for Blender node types that are not exposed through a dedicated NodeForge built-in. The dictionary expressions shown here are special compile-time syntax accepted only in arguments to `node(...)`; general DSL dictionaries remain unsupported.

`bl_idname`, node properties, socket selectors, output aliases, and type tokens are compile-time declarations. Runtime values are allowed inside `inputs={...}` and are linked to the selected Blender input sockets. `props=` is applied before socket selectors are resolved, so selectors see the node configuration produced by those properties. Reusing a [base-tree Group Input](#base-tree-group-input) checks its existing properties instead.

Supported type tokens are `Float`, `Int`, `Bool`, `Vector`, `Color`, `Rotation`, `Geometry`, `Material`, `Object`, `String`, and `Bundle`. A `Color`-typed result maps exactly to Blender `NodeSocketColor`; `typ=Color` is a strict output type assertion. Color input sockets accept four-component RGBA tuple literals as defaults.

```python
def split_color(factor: Float) -> Float:
    color = node("ShaderNodeValToRGB", inputs={"Factor": factor}, output="Color", typ=Color)
    return node("FunctionNodeSeparateColor", inputs={"Color": color}, output="Red", typ=Float)
```

These strict `typ=` declarations are distinct from the explicit Capture/Store `type=` conversions described above.

| Parameter | Type | Default | Description |
| --- | --- | --- | --- |
| `bl_idname` | compile-time `String` | required | Blender node type identifier, for example `"ShaderNodeMath"`. |
| `props` | literal dict | `{}` | Blender node properties assigned before socket resolution. Custom properties are not supported. |
| `inputs` | literal dict | `{}` | Maps input socket selectors to literal values, runtime values, or a literal list for multi-input fanout. See [Input values](#input-values). |
| `output` | socket selector | required in single-output mode | Output socket returned by the call. |
| `typ` | type token | required in single-output mode | NodeForge type of `output`. |
| `outputs` | literal dict | required in multi-output mode | Maps NodeForge result aliases to type tokens or explicit `(selector, TypeToken)` pairs. |

Returns: one runtime value in single-output mode; a named multi-output result in `outputs=` mode.

### Input values

Constants can be stored directly on input sockets, as with **Size** below:

```python
shape = node("GeometryNodeMeshCube", inputs={"Size": (2.0, 1.0, 1.5)},
             output="Mesh", typ=Geometry)
```

NodeForge creates a constant node when a link is needed, for example on Set Position's **Position** input. Omit an `inputs` entry to keep Blender's native unconnected behavior. Named `vector(...)` results keep their shared output.

### Menu inputs

Menu inputs accept valid, nonempty String enum names, including constants passed through inline `.nf` calls. Runtime String sockets are unsupported.

```python
def resample(geometry: Geometry, mode: String = "Count", __inline__=True) -> Geometry:
    return node("GeometryNodeResampleCurve",
                inputs={"Curve": geometry, ID("Mode"): mode},
                output="Curve", typ=Geometry)

result = resample(line((0, 0, 0), (1, 0, 0)), mode="Length")
```

### Socket selectors

A raw-node socket selector has one of three forms:

| Selector | Meaning |
| --- | --- |
| `"Name"` | Exact Blender `socket.name`. The name must identify exactly one addressable socket. |
| `0`, `1`, ... | Zero-based ordinal among addressable sockets after `props=` is applied. Use this when Blender exposes duplicate display names. |
| `ID("identifier")` | Exact Blender `socket.identifier`. Use this when stable identifier-level addressing is required. |

Addressable sockets are sockets in the requested direction excluding virtual and unavailable sockets. Positional selectors count only this filtered list; they are not raw indices into `node.inputs` or `node.outputs`.

`ID(...)` has special meaning only in a socket-selector position inside `node(...)`. It does not reserve the name `ID` elsewhere in the DSL. A plain string never means `socket.identifier`.

```python
def example():
    value = node(
        'ShaderNodeMath',
        props={'operation': 'ADD'},
        inputs={0: 1.0, 1: 2.0},
        output='Value',
        typ=Float,
    )
    return value
```

For nodes with known Blender identifiers, the same sockets can be selected explicitly:

```python
def example():
    value = node(
        'ShaderNodeMath',
        props={'operation': 'ADD'},
        inputs={ID('Value'): 1.0, ID('Value_001'): 2.0},
        output=ID('Value'),
        typ=Float,
    )
    return value
```

### Multiple outputs

The shorthand `outputs={'X': Float}` uses the alias `X` as both the NodeForge result name and the Blender socket-name selector. Access the result as `.X` or `['X']`.

```python
def example():
    separate = node(
        'ShaderNodeSeparateXYZ',
        inputs={'Vector': position()},
        outputs={'X': Float, 'Y': Float, 'Z': Float},
    )
    return separate.Z
```

When the public result alias should differ from the Blender socket selector, use `(selector, TypeToken)`:

```python
def example():
    parts = node(
        'ShaderNodeSeparateXYZ',
        inputs={'Vector': position()},
        outputs={
            'left': (0, Float),
            'middle': (ID('Y'), Float),
        },
    )
    return parts.left, parts.middle
```

Raw-node declarations are validated before defaults, links, or result bindings are applied. Newly generated raw-node metadata stores Blender socket identifiers so later updates can fail closed if the physical node schema no longer matches the declaration.

### Base-tree Group Input

Use `input()` at the top level to declare the base tree's input sockets. The returned value is a runtime graph value.

```python
size = input(2.0, name="Size")
enabled = input(True)
offset = input(vector(0, 0, 1))
object = input(Object)
material = input(Material)
output(cube(size))
```

A direct single-variable assignment sets the socket label from the variable name, unless `name="Label"` is supplied. Compile-time values infer the exact type: Float, Int, Bool, String, or Vector. The type-token forms `input(Float)`, `input(Int)`, `input(Bool)`, `input(String)`, `input(Vector)`, `input(Color)`, `input(Rotation)`, `input(Object)`, and `input(Material)` declare sockets without a source default: new sockets use Blender's native defaults and retained sockets keep their existing defaults. Object and Material are selected in the modifier. Color and Rotation value constructors are not provided by this directive.

#### Incoming geometry

```python
geometry = input(Geometry)
output(geometry)
```

`input(Geometry)` reads the primary incoming Geometry socket of the modifier's base tree. It can appear directly in an unconditional expression, and all requests share the same socket. It accepts no label or default. The incoming geometry does not appear as a configurable modifier parameter.

#### Promote function parameters

```python
def make_cube(size: Float["Size"] = 2.0) -> Geometry:
    return cube(size)

output(make_cube(size=input()))
# Alternatively: output(make_cube(**input()))
```

In a typed source-function call, `input()` inherits the parameter type, declared label (or parameter name), and default. A required parameter or an optional parameter declared with `= None` uses the same no-default rule: new sockets use native defaults, and retained sockets keep their existing defaults. `input(3.0)` overrides the default using the parameter's type, and `input(name="Width")` overrides the label. Both overrides can be combined. Object and Material parameters accept no literal default override.

`**input()` is a NodeForge call-site expansion, not general Python keyword unpacking. In a typed source-function call, it promotes all parameters not explicitly supplied, in signature order, including optional parameters declared with `= None`. An explicit `x=None` occupies the argument slot and is not promoted. Supply Geometry with `input(Geometry)`; Geometry and unsupported runtime types cannot be promoted. If every parameter is supplied, the empty promotion still authors the INPUT interface. Markers work with typed local and imported source functions, including inline calls. They also work with runtime-capable parameters of typed Python extensions, as described below. They are not general expressions or arguments to raw nodes or built-ins.

#### Promote extension parameters

Use the same call-site markers with fixed typed Python Extension API v2 parameters:

```python
from packages import modeling as m

result = m.hole(
    geometry=input(Geometry),
    radius=input(),
    depth=input(2.0),
    segments=input(name="Resolution"),
)
output(result)

# Alternatively, expose all remaining runtime-capable parameters:
# output(m.hole(geometry=cube(), **input()))
```

A promoted parameter becomes a runtime input socket, even when its declaration has a concrete or `None` default. The socket uses the parameter name as its label and the declared type and default. Required parameters and parameters with default `None` use the no-default rule. Object and Material accept no literal default override. Use `input(Geometry)` for incoming geometry; Geometry and Bundle are not configurable promoted types.

| Parameter contract | Promotion |
| --- | --- |
| Fixed runtime-only or compile-time-or-runtime parameter | Explicit `input()` or missing slot in `**input()`, when its type is configurable |
| Compile-time-only parameter | Supply an argument or use the declared default |
| Structured collection or semantic record/list | Supply an argument or use the existing default, if available |
| Variadic parameter | Supply the ordinary variadic arguments |

A single empty `**input()` fills missing fixed runtime parameters in signature order. Explicit arguments take precedence, including explicit `input()` markers. Supply missing nonconfigurable runtime parameters explicitly, even when optional. Optional compile-time parameters keep their defaults; required compile-time parameters need an explicit argument. In the Modeling example, bulk promotion exposes radius, depth, origin, axis and segments while keeping solver at its compile-time default.

For a union parameter, an explicit default override selects its uniquely compatible type, preferring exact matches over Int-to-Float widening. Without an override, a concrete declared default can determine the type. For overloaded extension calls, ordinary arguments and explicit overrides select the signature; bare and label-only markers do not independently distinguish overloads. Supply additional type evidence if multiple alternatives remain or a union type is ambiguous.

Promoted declarations follow parameter order. A semantic extension that discards a promoted runtime dependency leaves no socket for that dependency. Accepted bulk calls author the INPUT direction even if they promote no parameters. For a semantic-only extension, this remains true when a later semantic call discards its result and no physical nodes are generated; for physical extensions, the bulk call must survive into the lowered graph. See [Extension API Reference](EXTENSION_API.md#caller-side-input-promotion).

#### Recompilation and scope

Every compile that authors inputs replaces the complete INPUT direction with the declarations in source order (the incoming Geometry, if requested, comes first). Compatible, uniquely matched sockets keep their native identifiers and existing modifier or Group Node overrides. Removed or incompatible sockets lose their previous links. Labels must be unique, nonempty, and at most 63 UTF-8 bytes, without NUL. Without an authored input directive, the existing INPUT interface remains unchanged.

Input declarations and promotions must execute unconditionally at the top level of the selected Text, Local, or Examples module. Function bodies and parameter defaults use ordinary typed function parameters. Import and selected-function Reload do not execute the defining module's top-level input directives. The INPUT and OUTPUT directions are authored independently.

#### Read existing sockets

Add an input socket to the main tree in Blender, then read it by name and type. For a Float input called **Radius**:

```python
radius = node("NodeGroupInput", output="Radius", typ=Float)
shape = cube(radius)
```

Calls in the main tree use its first **Group Input** node and create one if needed. This includes calls inside functions inlined into the main tree. A grouped function uses its own tree.

On an existing **Group Input**, `props=` checks property values. Edit those properties on the node in Blender. Creating a **Group Output** in the main tree with `node()` is unsupported.

### Base-tree Group Output

Use `output(geometry)`, `output(a, b, ...)` or `output({"Label": geometry, ...})` as a standalone top-level statement of the script being compiled. Each argument must be one Geometry value. The first form uses **Geometry**, the second uses exact variable names, and the third uses the literal dictionary keys in insertion order. Multiple declarations accumulate in source order with unique labels; they do not return a value or terminate the script.

The declared list replaces every old OUTPUT socket and incoming Group Output link not specified by this compile. Uniquely compatible Geometry sockets retain their native identifiers, and INPUT sockets and panels remain intact unless authored separately with `input()`. NodeForge wires only the active Group Output; it creates one if absent. A directly returned absent inline Geometry leaves its declared Group Output socket unlinked. Other real outputs remain connected. No geometry is joined automatically. Blender's modifier uses the first physical output as its primary result; additional sockets can be consumed through a Group Node.

Without `output()`, the existing interface and compatible boundary connections remain subject to ordinary recompilation rules. A script that only reads existing Group Input sockets and publishes them preserves ordinary nodes. Function bodies use `return`, not `output()`; imported functions never execute their module's top-level output declarations.

## Runtime loops

`repeat_range(...)` creates a Blender Repeat Zone. For the compile-time and runtime forms of `range(...)`, see [`range` Loops](#range-loops).

### `for i in repeat_range(steps): ...`

Updates existing Geometry, Vector, Color, Float, Int, Bool, and Bundle variables inside one Repeat Zone. A carried value must keep exactly the same type on every assignment throughout the loop. The body supports assignments, `geometry_builder` method statements, nested `if` blocks, and nested `repeat_range(...)` loops. It must update at least one existing variable or builder state. Assigned names that did not exist before the loop are iteration-local temporaries rather than Repeat Zone state items.

State item order follows first assignment in the loop body, including nested branches. Conditional branches preserve omitted state values and merge changed state through Switch nodes. The loop index name cannot also be state, and state names cannot collide with Repeat Zone system socket names such as `Iterations` or `Iteration`.

| Part | Type | Description |
| --- | --- | --- |
| `steps` | `Int` | Repeat count. May be an integer literal, compile-time integer, or runtime `Int` value. |
| state variables | `Geometry`, `Vector`, `Color`, `Float`, `Int`, `Bool`, or `Bundle` | Existing variables assigned inside the loop. |

```python
def example(n: Int = 8, angle: Float = 45):
    geo = cube(0.1)
    pos = vector(0, 0, 0)
    for i in repeat_range(n):
        next_pos = pos + vector(1, 0, 0)
        part = transform(cube(0.05), translation=next_pos)
        geo = join(geo, part)
        pos = next_pos
        angle = -angle
    return geo, pos, angle
```

## Lists, tuples, and unrolled loops

Script lists and tuples are compile-time collections of compiled values. They are useful for building a fixed list of geometry parts and then passing the list to `join(...)`.

```python
def example():
    parts = []
    vec_1 = vector(-1, 0, 0)
    vec_2 = vector(0, 0, 0)
    vec_3 = vector(1, 0, 0)
    for offset in [vec_1, vec_2, vec_3]:
        geo_4 = cube(size=0.25)
        geo_5 = transform(geo_4, translation=offset)
        parts.append(geo_5)
    geo_6 = join(parts)
    return geo_6
```

Lists and tuples cannot be output directly and cannot be used as runtime socket values.
