# Modeling Library Reference

The Modeling library is provided by the `nodeforge.modeling` package. See [Bundled Libraries](LIBRARIES.md) for availability. Import Modeling in a `.nf` script with `from packages import modeling as m`. Calls accept positional or named arguments. The [Modeling Examples](MODELING_EXAMPLES.md) page contains scripts and images for each operation.

## Conventions

- Distances and coordinates use Blender units in the local geometry coordinate system. Angles are in radians. Use the built-in `pi` constant for angles.
- A profile is a curve contour in XY; a region is a filled planar mesh, possibly with holes and islands.
- Geometry and Rotation arguments require runtime values, except where a default of `None` is provided. Numeric, Bool and Vector arguments accept literals or compatible runtime values. Use `vector(x, y, z)` for vectors containing runtime expressions and tuples for constant vectors. String configurations are compile-time choices.
- Parameters controlling whole-geometry dimensions or topology need uniform values; fields are meaningful on operations that specify a field domain.
- The return type in each signature is a NodeForge type. A `Geometry` result can contain mesh, curve, point cloud or instance components; the return description specifies the expected component and form. Named results list their output names and types.
- Use named outputs such as `m.bounds(geometry=body).size`. Lists of points and sections have a fixed length at compilation.
- Extension calls accept `__inline__=False` to request a separate node group instead of inlining an operation. See the [Extension API Reference](EXTENSION_API.md).

### Profile modes

| Value | Input |
| --- | --- |
| `"AUTO"` | Select the contour or region path based on geometry components. |
| `"CONTOUR"` | A single closed curve contour. |
| `"REGION"` | Filled planar mesh or multiple closed contours, including holes and islands. For loft, use corresponding sections. |

Use simple, consistently ordered contours and avoid self-intersecting geometry.

### Boolean solvers

| Value | Description |
| --- | --- |
| `"EXACT"` | Exact mesh Boolean solver; handles overlapping faces more robustly. |
| `"FLOAT"` | Floating-point mesh Boolean solver. |
| `"MANIFOLD"` | Solver for manifold mesh inputs. |

Use closed, consistently oriented solids for volume Boolean operations.

### Anchor names

Anchors refer to the axis-aligned bounding box. `"center"` selects its midpoint. Combine one name per axis with underscores, for example `"top_right"`. Unspecified axes use the midpoint.

| Axis | Minimum | Maximum |
| --- | --- | --- |
| X | `left` | `right` |
| Y | `front` | `back` |
| Z | `bottom` | `top` |


## Profiles and curves

### `rectangle`

`rectangle(width=1.0, height=1.0) -> Geometry`

Closed rectangular XY profile centered at the origin.

| Parameter | Type | Description |
| --- | --- | --- |
| `width` | `Float` | Full X dimension. |
| `height` | `Float` | Full Y dimension. |

**Returns:** `Geometry` — Curve component containing a closed rectangular poly spline in XY.

[Example](MODELING_EXAMPLES.md#rectangle).

### `circle`

`circle(radius=0.5, segments=64) -> Geometry`

Closed polygonal circular XY profile centered at the origin.

| Parameter | Type | Description |
| --- | --- | --- |
| `radius` | `Float` | Radius. |
| `segments` | `Int` | Number of points around the circle. |

**Returns:** `Geometry` — Curve component containing a closed polygonal circle in XY.

[Example](MODELING_EXAMPLES.md#circle).

### `polygon`

`polygon(points) -> Geometry`

Closed XY polyline through an ordered list of at least three points.

| Parameter | Type | Description |
| --- | --- | --- |
| `points` | `list[Vector]` | Ordered list of at least three vectors; Z is projected to zero. List length is fixed at compile time. |

**Returns:** `Geometry` — Curve component containing one closed poly spline in XY.

[Example](MODELING_EXAMPLES.md#polygon).

### `rounded_rectangle`

`rounded_rectangle(width=1.0, height=1.0, radius=0.1, segments=8) -> Geometry`

Centered XY polygonal profile with rounded corners.

| Parameter | Type | Description |
| --- | --- | --- |
| `width` | `Float` | Full X dimension. |
| `height` | `Float` | Full Y dimension. |
| `radius` | `Float` | Corner radius, limited to half the shorter dimension; zero gives sharp corners. |
| `segments` | `Int` | Segments per corner, at least 1. |

**Returns:** `Geometry` — Curve component containing a closed poly spline with rounded corners in XY.

[Example](MODELING_EXAMPLES.md#rounded_rectangle).

### `ellipse`

`ellipse(width=1.0, height=0.5, segments=64) -> Geometry`

Centered XY ellipse; width and height are full diameters.

| Parameter | Type | Description |
| --- | --- | --- |
| `width` | `Float` | Full X diameter. |
| `height` | `Float` | Full Y diameter. |
| `segments` | `Int` | Number of points, at least 3. |

**Returns:** `Geometry` — Curve component containing a closed polygonal ellipse in XY.

[Example](MODELING_EXAMPLES.md#ellipse).

### `superellipse`

`superellipse(width=1.0, height=1.0, exponent=4.0, segments=64) -> Geometry`

Centered XY Lame curve; exponent 2 is an ellipse.

| Parameter | Type | Description |
| --- | --- | --- |
| `width` | `Float` | Full X diameter. |
| `height` | `Float` | Full Y diameter. |
| `exponent` | `Float` | Shape exponent, clamped to at least 0.01. Larger values give squarer sides. |
| `segments` | `Int` | Number of points, at least 4. |

**Returns:** `Geometry` — Curve component containing a closed polygonal superellipse in XY.

[Example](MODELING_EXAMPLES.md#superellipse).

### `polyline`

`polyline(points, closed=False) -> Geometry`

Ordered 3D poly spline with dynamic coordinates and fixed list length.

| Parameter | Type | Description |
| --- | --- | --- |
| `points` | `list[Vector]` | At least two vectors (three for a closed path). Coordinates may be runtime values; list length is fixed. |
| `closed` | `Bool` | Connect the final point to the first. |

**Returns:** `Geometry` — Curve component containing one 3D poly spline, cyclic when `closed=True`.

[Example](MODELING_EXAMPLES.md#polyline).

## Parametric geometry

### `parametric_curve`

`parametric_curve(count, position, closed=False) -> Geometry`

Create a poly spline from a position field; seed Position.x is normalized parameter t.

| Parameter | Type | Description |
| --- | --- | --- |
| `count` | `Int` | Number of samples, at least 2 (3 when closed). |
| `position` | `Vector` | Position field evaluated with `position().x` as t; Y and Z are zero. |
| `closed` | `Bool` | Connect the last sample to the first. |

**Returns:** `Geometry` — Curve component containing one sampled poly spline, cyclic when `closed=True`.

Open curves include t=0 and t=1. Closed curves sample [0, 1), so the periodic seam is not sampled twice. Supply final coordinates with `vector(...)`.

[Example](MODELING_EXAMPLES.md#parametric_curve).

### `parametric_surface`

`parametric_surface(count_u, count_v, position, closed_u=False, closed_v=False) -> Geometry`

Create a quad surface from a position field; seed Position.xy contains normalized u and v.

| Parameter | Type | Description |
| --- | --- | --- |
| `count_u` | `Int` | Number of distinct U samples, at least 2 (3 when closed_u). |
| `count_v` | `Int` | Number of distinct V samples, at least 2 (3 when closed_v). |
| `position` | `Vector` | Position field evaluated at normalized `position().x` = u and `position().y` = v; Z is zero. |
| `closed_u` | `Bool` | Connect the U seam. |
| `closed_v` | `Bool` | Connect the V seam. |

**Returns:** `Geometry` — Mesh component containing a sampled quad surface. Axes with `closed_u=True` or `closed_v=True` are periodic.

Open axes include both endpoints; closed axes sample [0, 1). Define a periodic position field for each closed axis. Distinct samples that happen to coincide spatially remain distinct.

[Example](MODELING_EXAMPLES.md#parametric_surface).

### `surface_from_boundaries`

`surface_from_boundaries(bottom, top, left, right, count_u=32, count_v=32, tolerance=1e-05) -> Geometry`

Creates an open quad patch interpolating four boundary curves.

| Parameter | Type | Description |
| --- | --- | --- |
| `bottom` | `Geometry` | Curve at V=0, oriented in increasing U. |
| `top` | `Geometry` | Curve at V=1, oriented in increasing U. |
| `left` | `Geometry` | Curve at U=0, oriented in increasing V. |
| `right` | `Geometry` | Curve at U=1, oriented in increasing V. |
| `count_u` | `Int` | Vertices along U, at least 2. |
| `count_v` | `Int` | Vertices along V, at least 2. |
| `tolerance` | `Float` | Maximum separation of matching corners. |

**Returns:** `Geometry` — Mesh component containing an open quad patch bounded by the four input curves.

Use four single, open splines with positive length. Corresponding corners must meet within tolerance. Samples use evaluated arc length. Small corner mismatches are blended; invalid boundaries give empty geometry. The patch approximates curved boundaries between samples and can self-intersect.

[Example](MODELING_EXAMPLES.md#surface_from_boundaries).

## Planar regions

### `fill_profile`

`fill_profile(profile, fill_rule="EVEN_ODD") -> Geometry`

Fill closed planar contours in XY as a mesh region, using the chosen winding rule.

| Parameter | Type | Description |
| --- | --- | --- |
| `profile` | `Geometry` | Closed XY curves (open splines are excluded). |
| `fill_rule` | `String` | EVEN_ODD fills alternating nested regions; NON_ZERO fills where the signed winding sum is nonzero. |

**Returns:** `Geometry` — Mesh component containing a triangulated, filled XY region.

For NON_ZERO, use opposite winding for inner contours to form holes.

[Example](MODELING_EXAMPLES.md#fill_profile).

### `profile_boundary`

`profile_boundary(profile) -> Geometry`

Extract the boundary curves of a planar region, including holes and islands.

| Parameter | Type | Description |
| --- | --- | --- |
| `profile` | `Geometry` | Filled XY mesh or closed XY contours. |

**Returns:** `Geometry` — Curve component containing closed boundary splines, including hole boundaries and disconnected islands.

[Example](MODELING_EXAMPLES.md#profile_boundary).

### `profile_union`

`profile_union(a, b) -> Geometry`

Union of planar regions or closed XY contours; returns a filled mesh region.

| Parameter | Type | Description |
| --- | --- | --- |
| `a` | `Geometry` | First planar region or closed XY contours. |
| `b` | `Geometry` | Second planar region or closed XY contours. |

**Returns:** `Geometry` — Mesh component containing the filled XY union of both profiles.

[Example](MODELING_EXAMPLES.md#profile_union).

### `profile_difference`

`profile_difference(a, b) -> Geometry`

Subtract planar region b from a; returns a filled mesh region.

| Parameter | Type | Description |
| --- | --- | --- |
| `a` | `Geometry` | First planar region or closed XY contours. |
| `b` | `Geometry` | Second planar region or closed XY contours. |

**Returns:** `Geometry` — Mesh component containing the filled XY region remaining after subtraction.

[Example](MODELING_EXAMPLES.md#profile_difference).

### `profile_intersection`

`profile_intersection(a, b) -> Geometry`

Intersection of planar regions or closed XY contours; returns a filled mesh region.

| Parameter | Type | Description |
| --- | --- | --- |
| `a` | `Geometry` | First planar region or closed XY contours. |
| `b` | `Geometry` | Second planar region or closed XY contours. |

**Returns:** `Geometry` — Mesh component containing the filled XY overlap of both profiles.

[Example](MODELING_EXAMPLES.md#profile_intersection).

### `offset_profile`

`offset_profile(profile, distance=0.1, segments=32) -> Geometry`

Offset a planar region by a signed distance with polygonal round joins.

| Parameter | Type | Description |
| --- | --- | --- |
| `profile` | `Geometry` | Filled XY mesh or closed XY contours. |
| `distance` | `Float` | Positive expands filled area; negative erodes it. Zero returns the filled region. |
| `segments` | `Int` | Full-circle resolution of rounded joins, at least 8. |

**Returns:** `Geometry` — Mesh component containing the expanded or contracted, filled XY region.

Holes and islands can change or disappear as boundaries meet.

[Example](MODELING_EXAMPLES.md#offset_profile).

### `stroke`

`stroke(path, width=0.5, join="ROUND", cap="ROUND", segments=32, miter_limit=4.0) -> Geometry`

Creates a filled region of constant width around curve paths projected into XY.

| Parameter | Type | Description |
| --- | --- | --- |
| `path` | `Geometry` | Open or cyclic curves. |
| `width` | `Float` | Full width of the stroke. |
| `join` | `String` | ROUND, BEVEL or MITER. |
| `cap` | `String` | ROUND, BUTT or SQUARE; ignored on cyclic splines. |
| `segments` | `Int` | Full-circle resolution for round joins and ends, at least 8. |
| `miter_limit` | `Float` | Maximum miter extension relative to half-width; longer miters fall back to bevel. |

**Returns:** `Geometry` — Mesh component containing the filled XY region covered by the stroke.

Round joins follow a circular arc, bevel joins connect the outer corners with a straight edge, and miter joins extend the outer edges to meet. Round caps extend by half the width, butt caps end at the endpoint, and square caps extend by half the width with a flat end. Intersecting stroke areas are unioned. Nonpositive width and paths with no nonzero-length segments return empty geometry. Point contacts and features below mesh precision may be degenerate.

[Example](MODELING_EXAMPLES.md#stroke).

## Solid primitives

### `cube`

`cube(size=1.0) -> Geometry`

Centered cube with equal edge lengths; use box for unequal dimensions.

| Parameter | Type | Description |
| --- | --- | --- |
| `size` | `Float` | Equal length of all three sides. |

**Returns:** `Geometry` — Mesh component containing a closed cube.

[Example](MODELING_EXAMPLES.md#cube).

### `box`

`box(width=1.0, depth=1.0, height=1.0) -> Geometry`

Centered rectangular solid with independent XYZ dimensions.

| Parameter | Type | Description |
| --- | --- | --- |
| `width` | `Float` | Full X dimension. |
| `depth` | `Float` | Full Y dimension. |
| `height` | `Float` | Full Z dimension. |

**Returns:** `Geometry` — Mesh component containing a closed rectangular solid.

[Example](MODELING_EXAMPLES.md#box).

### `cylinder`

`cylinder(radius=0.5, height=1.0, segments=64) -> Geometry`

Centered capped cylinder on the Z axis.

| Parameter | Type | Description |
| --- | --- | --- |
| `radius` | `Float` | Radius of circular section. |
| `height` | `Float` | Full axial height. |
| `segments` | `Int` | Number of vertices around circumference. |

**Returns:** `Geometry` — Mesh component containing a cylindrical side wall and end caps.

[Example](MODELING_EXAMPLES.md#cylinder).

### `cone`

`cone(radius=0.5, height=1.0, top_radius=0.0, segments=64) -> Geometry`

Centered capped cone or frustum on the Z axis.

| Parameter | Type | Description |
| --- | --- | --- |
| `radius` | `Float` | Bottom radius. |
| `height` | `Float` | Full axial height. |
| `top_radius` | `Float` | Top radius; zero creates an apex. |
| `segments` | `Int` | Number of vertices around circumference. |

**Returns:** `Geometry` — Mesh component containing a conical or frustum side wall and end caps where the radius is nonzero.

[Example](MODELING_EXAMPLES.md#cone).

### `sphere`

`sphere(radius=0.5, segments=64, rings=32) -> Geometry`

Centered UV sphere.

| Parameter | Type | Description |
| --- | --- | --- |
| `radius` | `Float` | Sphere radius. |
| `segments` | `Int` | Number of longitudinal segments. |
| `rings` | `Int` | Number of latitude rings. |

**Returns:** `Geometry` — Mesh component containing a closed UV sphere.

[Example](MODELING_EXAMPLES.md#sphere).

### `tube`

`tube(outer_radius=0.5, inner_radius=0.4, height=1.0, segments=64) -> Geometry`

Centered Z-axis hollow cylinder with closed annular end faces.

| Parameter | Type | Description |
| --- | --- | --- |
| `outer_radius` | `Float` | Outer radius. |
| `inner_radius` | `Float` | Inner radius, smaller than outer radius. |
| `height` | `Float` | Full axial height. |
| `segments` | `Int` | Number of segments around Z. |

**Returns:** `Geometry` — Mesh component containing inner and outer cylindrical walls joined by annular end faces.

[Example](MODELING_EXAMPLES.md#tube).

## Forming

### `extrude`

`extrude(profile, height=1.0, twist=0.0, end_scale=1.0, segments=1, cap=True, weld_distance=1e-06, profile_mode="AUTO") -> Geometry`

Extrude a closed XY contour or filled XY region, including holes, along Z.

| Parameter | Type | Description |
| --- | --- | --- |
| `profile` | `Geometry` | Closed contour or filled XY region. |
| `height` | `Float` | Signed extrusion distance along Z. |
| `twist` | `Float` | Total rotation around Z in radians. |
| `end_scale` | `Float` | Final section scale relative to the initial section. |
| `segments` | `Int` | Longitudinal intervals, at least 1. |
| `cap` | `Bool` | Close the two ends. |
| `weld_distance` | `Float` | Merge distance for coincident construction vertices. |
| `profile_mode` | `String` | AUTO, CONTOUR or REGION. See [Profile modes](#profile-modes). |

**Returns:** `Geometry` — Mesh component containing the extruded side walls and end faces when `cap=True`.

Extrusion starts at Z=0. Increase segments for a twisted or tapered extrusion. Zero height returns empty geometry.

[Example](MODELING_EXAMPLES.md#extrude).

### `extrude_until`

`extrude_until(profile, target, direction=(0.0, 0.0, 1.0), cap=True, tolerance=1e-05, method="PLANAR", subdivisions=3) -> Geometry`

Extends an XY profile along a direction until it reaches a target mesh.

| Parameter | Type | Description |
| --- | --- | --- |
| `profile` | `Geometry` | Closed XY contour or filled region. |
| `target` | `Geometry` | Target mesh surface. |
| `direction` | `Vector` | Travel direction with nonzero Z component. |
| `cap` | `Bool` | Include end faces. |
| `tolerance` | `Float` | Distance tolerance for PLANAR and RAYCAST. |
| `method` | `String` | PLANAR, RAYCAST or BOOLEAN. |
| `subdivisions` | `Int` | Subdivision levels for RAYCAST (0–6). |

**Returns:** `Geometry` — Mesh component containing the extruded geometry up to the target, with end faces when `cap=True`.

**PLANAR** uses the infinite supporting plane. Nonplanar targets or nonpositive travel return empty geometry. **RAYCAST** approximates a bounded mesh by casting rays from the subdivided profile; any missing or too-close ray rejects the result. **BOOLEAN** intersects a prism with the volume under a regular open surface, single-valued along the extrusion direction. It clips the profile to the covered positive region. Overlapping target projections are unsupported. The Exact solver may produce numerical imperfections. With cap disabled, Boolean classifies end faces by orientation.

[Example](MODELING_EXAMPLES.md#extrude_until).

### `revolve`

`revolve(profile, angle=2 * pi, segments=64, cap=True, weld_distance=1e-06, profile_mode="AUTO") -> Geometry`

Revolve closed radial/axial contours or a filled region; X is radius, Y is height.

| Parameter | Type | Description |
| --- | --- | --- |
| `profile` | `Geometry` | Closed contour or region in XY; X is radius and Y is axial height. |
| `angle` | `Float` | Signed rotation in radians, limited to one full turn. |
| `segments` | `Int` | Angular intervals, at least 3. |
| `cap` | `Bool` | Close ends of a partial revolution. |
| `weld_distance` | `Float` | Merge distance for coincident construction vertices. |
| `profile_mode` | `String` | AUTO, CONTOUR or REGION. See [Profile modes](#profile-modes). |

**Returns:** `Geometry` — Mesh component containing the revolved surface. Partial turns have end faces when `cap=True`; a full turn joins the rotational seam.

A full revolution closes its seam. Use nonnegative radial coordinates and avoid profiles crossing the axis.

[Example](MODELING_EXAMPLES.md#revolve).

### `sweep`

`sweep(profile, path, scale=1.0, cap=True, twist=0.0, end_scale=1.0, profile_mode="AUTO") -> Geometry`

Sweep a closed contour or filled XY region along curve frames.

| Parameter | Type | Description |
| --- | --- | --- |
| `profile` | `Geometry` | Closed XY contour or filled region. |
| `path` | `Geometry` | Curve path. |
| `scale` | `Float` | Base cross-section scale. |
| `cap` | `Bool` | Close open path ends. |
| `twist` | `Float` | Additional total twist in radians along each spline. |
| `end_scale` | `Float` | Final multiplier relative to scale. |
| `profile_mode` | `String` | AUTO, CONTOUR or REGION. See [Profile modes](#profile-modes). |

**Returns:** `Geometry` — Mesh component containing the swept surface, with caps at open path ends when `cap=True`.

Path sampling and curve orientation control the mesh. Use sufficient path resolution and a cross-section small enough to avoid self-intersections.

[Example](MODELING_EXAMPLES.md#sweep).

### `loft`

`loft(sections, segments=1, samples=None, cap=True, weld_distance=1e-06, profile_mode="AUTO") -> Geometry`

Connect corresponding closed contours or indexed mesh regions by linear interpolation.

| Parameter | Type | Description |
| --- | --- | --- |
| `sections` | `list[Geometry]` | List of at least two ordered sections in their desired positions. |
| `segments` | `Int` | Longitudinal intervals between consecutive sections. |
| `samples` | `Int or None` | Contour sample count; None uses corresponding control points when counts match or resampling when needed. |
| `cap` | `Bool` | Close first and last sections. |
| `weld_distance` | `Float` | Merge distance for contour construction. |
| `profile_mode` | `String` | AUTO, CONTOUR or REGION. See [Profile modes](#profile-modes). |

**Returns:** `Geometry` — Mesh component containing the interpolated surfaces between sections, with end faces when `cap=True`.

Region lofts need mesh sections with matching indexed topology or curve sections with corresponding splines, ordering and winding. Use the same representation for all sections. Match starting points to control correspondence.

[Example](MODELING_EXAMPLES.md#loft).

## Boolean operations and cuts

### `union`

`union(a, b, solver="EXACT") -> Geometry`

Mesh Boolean union of two geometries.

| Parameter | Type | Description |
| --- | --- | --- |
| `a` | `Geometry` | First mesh. |
| `b` | `Geometry` | Second mesh. |
| `solver` | `String` | EXACT, FLOAT or MANIFOLD. See [Boolean solvers](#boolean-solvers). |

**Returns:** `Geometry` — Mesh component containing the Boolean union of the two meshes.

[Example](MODELING_EXAMPLES.md#union).

### `difference`

`difference(a, b, solver="EXACT") -> Geometry`

Mesh Boolean subtraction of b from a.

| Parameter | Type | Description |
| --- | --- | --- |
| `a` | `Geometry` | First mesh. |
| `b` | `Geometry` | Second mesh. |
| `solver` | `String` | EXACT, FLOAT or MANIFOLD. See [Boolean solvers](#boolean-solvers). |

**Returns:** `Geometry` — Mesh component containing the Boolean difference of the two meshes.

[Example](MODELING_EXAMPLES.md#difference).

### `intersection`

`intersection(a, b, solver="EXACT") -> Geometry`

Mesh Boolean intersection of two geometries.

| Parameter | Type | Description |
| --- | --- | --- |
| `a` | `Geometry` | First mesh. |
| `b` | `Geometry` | Second mesh. |
| `solver` | `String` | EXACT, FLOAT or MANIFOLD. See [Boolean solvers](#boolean-solvers). |

**Returns:** `Geometry` — Mesh component containing the Boolean intersection of the two meshes.

[Example](MODELING_EXAMPLES.md#intersection).

### `hole`

`hole(geometry, radius=0.1, depth=1.0, origin=(0.0, 0.0, 0.0), axis=(0.0, 0.0, 1.0), segments=64, solver="EXACT") -> Geometry`

Subtract a finite cylindrical cutter from origin along axis.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Mesh to cut. |
| `radius` | `Float` | Positive cutter radius. |
| `depth` | `Float` | Positive cutter length. |
| `origin` | `Vector` | Start point of cutter. |
| `axis` | `Vector` | Cutter direction from origin. |
| `segments` | `Int` | Cutter sides, at least 3. |
| `solver` | `String` | EXACT, FLOAT or MANIFOLD. See [Boolean solvers](#boolean-solvers). |

**Returns:** `Geometry` — Mesh component containing the source solid after subtracting the cylindrical cutter.

For a through hole, place origin before the entry surface and extend depth beyond the exit surface.

[Example](MODELING_EXAMPLES.md#hole).

### `pocket`

`pocket(geometry, profile, depth=1.0, origin=(0.0, 0.0, 0.0), axis=(0.0, 0.0, 1.0), solver="EXACT") -> Geometry`

Subtract a finite extrusion of a simple XY profile along axis.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Mesh to cut. |
| `profile` | `Geometry` | Single closed XY curve defining the section. |
| `depth` | `Float` | Positive cutter length. |
| `origin` | `Vector` | Start point of cutter. |
| `axis` | `Vector` | Cutter direction from origin. |
| `solver` | `String` | EXACT, FLOAT or MANIFOLD. See [Boolean solvers](#boolean-solvers). |

**Returns:** `Geometry` — Mesh component containing the source solid after subtracting the extruded profile.

[Example](MODELING_EXAMPLES.md#pocket).

### `split`

`split(geometry, origin=(0.0, 0.0, 0.0), normal=(0.0, 0.0, 1.0), solver="EXACT") -> {"negative": Geometry, "positive": Geometry}`

Cut a closed mesh by a plane and return both capped half-space intersections.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Closed oriented mesh. |
| `origin` | `Vector` | Point on plane. |
| `normal` | `Vector` | Normal defining positive half-space. |
| `solver` | `String` | EXACT, FLOAT or MANIFOLD. See [Boolean solvers](#boolean-solvers). |

**Returns:** `{"negative": Geometry, "positive": Geometry}` — Named outputs: `.negative` (`Geometry`), the capped mesh on the negative side of the plane; and `.positive` (`Geometry`), the capped mesh on the positive side.

A plane outside the solid leaves the solid on one side and the other side empty. Invalid closed mesh inputs or a zero normal return empty outputs.

[Example](MODELING_EXAMPLES.md#split).

## Thickness and offsets

### `solidify`

`solidify(geometry, thickness=0.1, offset=0.0, even_thickness=True, miter_limit=4.0) -> Geometry`

Thicken an oriented mesh surface; offset -1 is inward, 0 centered, +1 outward. Uniform thickness.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Oriented regular mesh surface. |
| `thickness` | `Float` | Uniform positive wall thickness. |
| `offset` | `Float` | Placement along the surface normal, clamped to -1 (inward) through +1 (outward). 0 centers thickness. |
| `even_thickness` | `Bool` | Correct offsets using neighboring face normals. |
| `miter_limit` | `Float` | Maximum corner correction multiplier, at least 1. |

**Returns:** `Geometry` — Mesh component containing the thickened surface, including faces joining its exposed boundary edges. Nonpositive thickness returns the input geometry.

Nonpositive thickness returns the input. Unequal-angle corners use approximate thickness correction; large offsets may self-intersect.

[Example](MODELING_EXAMPLES.md#solidify).

### `shell`

`shell(geometry, thickness=0.1, open_faces=False, even_thickness=True, miter_limit=4.0) -> Geometry`

Hollow a closed outward-oriented mesh inward; open_faces is evaluated on the source face domain.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Closed outward-oriented mesh. |
| `thickness` | `Float` | Uniform positive wall thickness. |
| `open_faces` | `Bool` | Face-domain selection of faces to remove before thickening. |
| `even_thickness` | `Bool` | Correct offsets using neighboring face normals. |
| `miter_limit` | `Float` | Maximum corner correction multiplier, at least 1. |

**Returns:** `Geometry` — Mesh component containing the outer and inner walls of the hollow solid and rims around openings. Nonpositive thickness returns the input geometry.

Use a face field such as `position().z > 1` to create an opening. Nonpositive thickness returns the input. Large thickness can self-intersect or collapse narrow features.

[Example](MODELING_EXAMPLES.md#shell).

### `offset_solid`

`offset_solid(geometry, distance=0.1, voxel_size=0.02, adaptivity=0.0) -> Geometry`

Approximate signed-distance solid offset: positive expands, negative shrinks. Zero is identity.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Closed oriented mesh. |
| `distance` | `Float` | Positive expands, negative shrinks; zero returns input. |
| `voxel_size` | `Float` | Positive voxel size; smaller values resolve finer detail at increased cost. |
| `adaptivity` | `Float` | Surface simplification from 0 to 1. |

**Returns:** `Geometry` — Mesh component reconstructed from the offset signed-distance volume. Zero distance returns the input geometry.

Offsets are approximate. Thin features and narrow gaps may disappear at the chosen voxel size.

[Example](MODELING_EXAMPLES.md#offset_solid).

## Edge modification

### `fillet`

`fillet(geometry, radius=0.05, segments=4, selection=True) -> Geometry`

Round selected non-coplanar mesh edges with a circular bevel profile.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Mesh to modify. |
| `radius` | `Float` | Radius of circular bevel profile. |
| `segments` | `Int` | Number of bevel segments, at least 2. |
| `selection` | `Bool` | Edge-domain selection field. |

**Returns:** `Geometry` — Mesh component containing rounded bevels along selected edges.

Use radii compatible with adjacent edges. Nonpositive radius leaves geometry unchanged.

[Example](MODELING_EXAMPLES.md#fillet).

### `chamfer`

`chamfer(geometry, distance=0.05, selection=True) -> Geometry`

Bevel selected non-coplanar mesh edges with a single flat segment.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Mesh to modify. |
| `distance` | `Float` | Bevel setback along adjacent faces. |
| `selection` | `Bool` | Edge-domain selection field. |

**Returns:** `Geometry` — Mesh component containing flat, single-segment bevels along selected edges.

Nonpositive distance leaves geometry unchanged.

[Example](MODELING_EXAMPLES.md#chamfer).

## Deformations

Deformations move existing points without subdividing geometry. Add sufficient subdivisions before bending, twisting or tapering. The axial ramp is clamped before start and after end. An invalid axis or interval leaves geometry unchanged.

### `twist`

`twist(geometry, angle=0.0, axis=(0.0, 0.0, 1.0), pivot=(0.0, 0.0, 0.0), start=0.0, end=1.0, influence=1.0, selection=True) -> Geometry`

Twist existing geometry about an axis with a clamped axial angle ramp.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to deform. |
| `angle` | `Float` | Total angle in radians. |
| `axis` | `Vector` | Axis direction. |
| `pivot` | `Vector` | Point through which the axis passes. |
| `start` | `Float` | Start distance along axis from pivot. |
| `end` | `Float` | End distance along axis from pivot, greater than start. |
| `influence` | `Float` | Blend between original and deformed positions, clamped to 0–1. |
| `selection` | `Bool` | Point-domain selection field. |

**Returns:** `Geometry` — Input geometry with selected point positions twisted around the axis. Instances are realized when the deformation is applied.

[Example](MODELING_EXAMPLES.md#twist).

### `bend`

`bend(geometry, angle=0.0, axis=(0.0, 0.0, 1.0), direction=(1.0, 0.0, 0.0), pivot=(0.0, 0.0, 0.0), start=0.0, end=1.0, influence=1.0, selection=True) -> Geometry`

Bend existing geometry around a circular neutral axis, with straight tails.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to deform. |
| `angle` | `Float` | Total bend angle in radians. |
| `axis` | `Vector` | Axis direction. |
| `direction` | `Vector` | Bend direction, projected perpendicular to axis. |
| `pivot` | `Vector` | Point through which the axis passes. |
| `start` | `Float` | Start distance along axis from pivot. |
| `end` | `Float` | End distance along axis from pivot, greater than start. |
| `influence` | `Float` | Blend between original and deformed positions, clamped to 0–1. |
| `selection` | `Bool` | Point-domain selection field. |

**Returns:** `Geometry` — Input geometry with selected point positions bent around the specified axis. Instances are realized when the deformation is applied.

[Example](MODELING_EXAMPLES.md#bend).

### `taper`

`taper(geometry, factor=1.0, axis=(0.0, 0.0, 1.0), pivot=(0.0, 0.0, 0.0), start=0.0, end=1.0, influence=1.0, selection=True) -> Geometry`

Scale cross-sections radially about an axis using a clamped linear ramp.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to deform. |
| `factor` | `Float` | Positive final radial scale; 1 leaves shape unchanged. |
| `axis` | `Vector` | Axis direction. |
| `pivot` | `Vector` | Point through which the axis passes. |
| `start` | `Float` | Start distance along axis from pivot. |
| `end` | `Float` | End distance along axis from pivot, greater than start. |
| `influence` | `Float` | Blend between original and deformed positions, clamped to 0–1. |
| `selection` | `Bool` | Point-domain selection field. |

**Returns:** `Geometry` — Input geometry with selected point positions scaled radially along the axis. Instances are realized when the deformation is applied.

[Example](MODELING_EXAMPLES.md#taper).

### `displace`

`displace(geometry, offset=(0.0, 0.0, 0.0), influence=1.0, selection=True) -> Geometry`

Displace realized geometry by a vector field with selection and influence.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to modify. |
| `offset` | `Vector` | Per-point displacement vector. |
| `influence` | `Float` | Blend between original and deformed positions, clamped to 0–1. |
| `selection` | `Bool` | Point-domain selection field. |

**Returns:** `Geometry` — Input geometry with selected point positions displaced. Instances are realized when the deformation is applied.

[Example](MODELING_EXAMPLES.md#displace).

## Transformations

### `translate`

`translate(geometry, offset=(0.0, 0.0, 0.0)) -> Geometry`

Translate geometry by a vector.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to move. |
| `offset` | `Vector` | Translation in local XYZ coordinates. |

**Returns:** `Geometry` — Input geometry translated by the offset; retains its geometry components.

[Example](MODELING_EXAMPLES.md#translate).

### `rotate`

`rotate(geometry, angle=0.0, axis=(0.0, 0.0, 1.0), pivot=(0.0, 0.0, 0.0)) -> Geometry`

Rotate geometry about an axis through a pivot; angle in radians.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to rotate. |
| `angle` | `Float` | Rotation angle in radians. |
| `axis` | `Vector` | Axis direction. |
| `pivot` | `Vector` | Point through which the axis passes. |

**Returns:** `Geometry` — Input geometry rotated around the specified pivot and axis; retains its geometry components.

[Example](MODELING_EXAMPLES.md#rotate).

### `scale`

`scale(geometry, factor=(1.0, 1.0, 1.0), pivot=(0.0, 0.0, 0.0)) -> Geometry`

Scale geometry along world-local XYZ axes about a pivot.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to scale. |
| `factor` | `Vector` | XYZ scale factors. |
| `pivot` | `Vector` | Fixed point of scaling. |

**Returns:** `Geometry` — Input geometry scaled relative to the pivot. Reflections realize instances and correct mesh face winding.

[Example](MODELING_EXAMPLES.md#scale).

### `mirror`

`mirror(geometry, normal=(1.0, 0.0, 0.0), pivot=(0.0, 0.0, 0.0)) -> Geometry`

Reflect geometry across a plane through pivot with the given normal.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to reflect. |
| `normal` | `Vector` | Plane normal. |
| `pivot` | `Vector` | Point on plane. |

**Returns:** `Geometry` — Reflected geometry with corrected mesh face winding; instances are realized.

Use `join` to retain the original as well.

[Example](MODELING_EXAMPLES.md#mirror).

### `transform`

`transform(geometry, translation=(0.0, 0.0, 0.0), rotation=None, scale=(1.0, 1.0, 1.0), pivot=(0.0, 0.0, 0.0)) -> Geometry`

Apply scale, rotation around pivot, then translation in parent coordinates.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to transform. |
| `translation` | `Vector` | Final translation in parent coordinates. |
| `rotation` | `Rotation or None` | Rotation value; None is identity. |
| `scale` | `Vector` | XYZ scale factors. |
| `pivot` | `Vector` | Pivot for scale and rotation. |

**Returns:** `Geometry` — Input geometry transformed by scale, rotation and translation. Reflections realize instances and correct mesh face winding.

[Example](MODELING_EXAMPLES.md#transform).

### `transform_point`

`transform_point(point, translation=(0.0, 0.0, 0.0), rotation=None, scale=(1.0, 1.0, 1.0), pivot=(0.0, 0.0, 0.0)) -> Vector`

Apply the same spatial mapping as transform to a vector interpreted as a point.

| Parameter | Type | Description |
| --- | --- | --- |
| `point` | `Vector` | Point coordinates. |
| `translation` | `Vector` | Final translation in parent coordinates. |
| `rotation` | `Rotation or None` | Rotation value; None is identity. |
| `scale` | `Vector` | XYZ scale factors. |
| `pivot` | `Vector` | Pivot for scale and rotation. |

**Returns:** `Vector` — Three-dimensional point position after applying the transform.

[Example](MODELING_EXAMPLES.md#transform_point).

## Spatial frames and placement

### `orient`

`orient(direction=(0.0, 0.0, 1.0), up=(0.0, 1.0, 0.0), twist=0.0, axis="Z", up_axis="Y") -> Rotation`

Align a local axis to direction and a second axis to the projected up vector.

| Parameter | Type | Description |
| --- | --- | --- |
| `direction` | `Vector` | Direction of primary local axis. |
| `up` | `Vector` | Reference up direction projected perpendicular to direction. |
| `twist` | `Float` | Additional rotation around direction in radians. |
| `axis` | `String` | Primary local axis: X, Y or Z. |
| `up_axis` | `String` | Secondary local axis: X, Y or Z, distinct from axis. |

**Returns:** `Rotation` — Rotation value aligning the selected local axes to the supplied directions.

Zero direction falls back to the chosen local axis; a parallel or zero up vector uses a perpendicular fallback. The resulting frame is right-handed.

[Example](MODELING_EXAMPLES.md#orient).

### `frame`

`frame(origin=(0.0, 0.0, 0.0), direction=(0.0, 0.0, 1.0), up=(0.0, 1.0, 0.0), twist=0.0, axis="Z", up_axis="Y") -> {"origin": Vector, "rotation": Rotation}`

Construct a right-handed rigid coordinate frame from an origin and two directions.

| Parameter | Type | Description |
| --- | --- | --- |
| `origin` | `Vector` | Frame origin in parent coordinates. |
| `direction` | `Vector` | Direction of primary local axis. |
| `up` | `Vector` | Reference up direction projected perpendicular to direction. |
| `twist` | `Float` | Additional rotation around direction in radians. |
| `axis` | `String` | Primary local axis: X, Y or Z. |
| `up_axis` | `String` | Secondary local axis: X, Y or Z, distinct from axis. |

**Returns:** `{"origin": Vector, "rotation": Rotation}` — Named outputs: `.origin` (`Vector`), the frame position; and `.rotation` (`Rotation`), its orientation in parent coordinates.

See [orient](#orient) for direction and up fallback behavior.

[Example](MODELING_EXAMPLES.md#frame).

### `compose_frames`

`compose_frames(parent_origin, parent_rotation, local_origin, local_rotation) -> {"origin": Vector, "rotation": Rotation}`

Express a local rigid frame in the parent frame's coordinate system.

| Parameter | Type | Description |
| --- | --- | --- |
| `parent_origin` | `Vector` | Parent frame origin. |
| `parent_rotation` | `Rotation` | Parent frame rotation. |
| `local_origin` | `Vector` | Local origin relative to parent. |
| `local_rotation` | `Rotation` | Local rotation relative to parent. |

**Returns:** `{"origin": Vector, "rotation": Rotation}` — Named outputs: `.origin` (`Vector`), the composed frame position; and `.rotation` (`Rotation`), the composed orientation.

[Example](MODELING_EXAMPLES.md#compose_frames).

### `inverse_frame`

`inverse_frame(origin, rotation) -> {"origin": Vector, "rotation": Rotation}`

Invert a rigid frame, mapping parent coordinates back to local coordinates.

| Parameter | Type | Description |
| --- | --- | --- |
| `origin` | `Vector` | Frame origin. |
| `rotation` | `Rotation` | Frame rotation. |

**Returns:** `{"origin": Vector, "rotation": Rotation}` — Named outputs: `.origin` (`Vector`), the inverse frame position; and `.rotation` (`Rotation`), the inverse orientation.

[Example](MODELING_EXAMPLES.md#inverse_frame).

### `anchor`

`anchor(geometry, name="center") -> Vector`

Named axis-aligned bounding-box anchor, not a surface query.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to measure. |
| `name` | `String` | Bounding-box anchor name. See [Anchor names](#anchor-names). |

**Returns:** `Vector` — Three-dimensional position of the selected bounding-box anchor.

[Example](MODELING_EXAMPLES.md#anchor).

### `align`

`align(geometry, target, source_anchor="center", target_anchor="center", axes="XYZ", offset=(0.0, 0.0, 0.0)) -> Geometry`

Translate selected coordinate axes to match bounding-box anchors.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to move. |
| `target` | `Geometry` | Target geometry. |
| `source_anchor` | `String` | Source bounding-box anchor name. see [anchor names](#anchor-names). |
| `target_anchor` | `String` | Target bounding-box anchor name. see [anchor names](#anchor-names). |
| `axes` | `String` | Unique letters from XYZ to align. |
| `offset` | `Vector` | Additional translation after alignment. |

**Returns:** `Geometry` — Input geometry translated along the selected axes to match the target anchor plus the offset.

[Example](MODELING_EXAMPLES.md#align).

### `attach`

`attach(geometry, target, source_anchor="bottom", target_anchor="top", offset=(0.0, 0.0, 0.0)) -> Geometry`

Translate all axes to match bounding-box anchors, without rotation.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to move. |
| `target` | `Geometry` | Target geometry. |
| `source_anchor` | `String` | Source bounding-box anchor name. see [anchor names](#anchor-names). |
| `target_anchor` | `String` | Target bounding-box anchor name. see [anchor names](#anchor-names). |
| `offset` | `Vector` | Additional translation. |

**Returns:** `Geometry` — Input geometry translated so its source anchor matches the target anchor plus the offset.

[Example](MODELING_EXAMPLES.md#attach).

### `snap_to_surface`

`snap_to_surface(points, target, direction=(0.0, 0.0, -1.0), max_distance=100.0, offset=0.0, instance=None, align_normal=True) -> Geometry`

Project source points by raycast; optionally place instances with local Z along hit normal.

| Parameter | Type | Description |
| --- | --- | --- |
| `points` | `Geometry` | Geometry providing source points. |
| `target` | `Geometry` | Target mesh. |
| `direction` | `Vector` | Ray direction. |
| `max_distance` | `Float` | Maximum ray length. |
| `offset` | `Float` | Offset along hit normal. |
| `instance` | `Geometry or None` | Optional instance geometry; None returns projected source geometry. |
| `align_normal` | `Bool` | Orient instance local Z along hit normal. |

**Returns:** `Geometry` — With `instance=None`, realized input geometry with hit points repositioned. With an instance supplied, an Instances component containing one instance per successful ray hit.

Without instance geometry, missed points keep their positions. With instance geometry, only successful hits receive instances.

[Example](MODELING_EXAMPLES.md#snap_to_surface).

## Patterns

### `linear_pattern`

`linear_pattern(geometry, count=2, offset=(1.0, 0.0, 0.0), realize=False) -> Geometry`

Create count instances starting at the origin with a constant step vector.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to copy. |
| `count` | `Int` | Number of copies; nonpositive gives empty geometry. |
| `offset` | `Vector` | Step vector between copies. |
| `realize` | `Bool` | Convert instances to geometry. |

**Returns:** `Geometry` — Instances component containing the linearly arranged copies when `realize=False`; realized copies of the input geometry when `realize=True`.

[Example](MODELING_EXAMPLES.md#linear_pattern).

### `rectangular_pattern`

`rectangular_pattern(geometry, columns=2, rows=2, spacing_x=1.0, spacing_y=1.0, realize=False) -> Geometry`

Create a centered rectangular XY pattern.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to copy. |
| `columns` | `Int` | Number of columns along X. |
| `rows` | `Int` | Number of rows along Y. |
| `spacing_x` | `Float` | X spacing. |
| `spacing_y` | `Float` | Y spacing. |
| `realize` | `Bool` | Convert instances to geometry. |

**Returns:** `Geometry` — Instances component containing the grid of copies when `realize=False`; realized copies of the input geometry when `realize=True`.

Nonpositive rows or columns give empty geometry.

[Example](MODELING_EXAMPLES.md#rectangular_pattern).

### `circular_pattern`

`circular_pattern(geometry, count=8, radius=1.0, angle=2 * pi, start_angle=0.0, rotate_instances=True, realize=False) -> Geometry`

Distribute instances around Z with angular step angle/count.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to copy. |
| `count` | `Int` | Number of copies; nonpositive gives empty geometry. |
| `radius` | `Float` | Radius of placement circle. |
| `angle` | `Float` | Angular span in radians; step is angle/count, excluding final endpoint. |
| `start_angle` | `Float` | Initial angle in radians. |
| `rotate_instances` | `Bool` | Rotate each instance around Z by its placement angle. |
| `realize` | `Bool` | Convert instances to geometry. |

**Returns:** `Geometry` — Instances component containing the circularly arranged copies when `realize=False`; realized copies of the input geometry when `realize=True`.

[Example](MODELING_EXAMPLES.md#circular_pattern).

## Geometry queries and derived curves

### `bounds`

`bounds(geometry) -> {"min": Vector, "max": Vector, "size": Vector, "center": Vector}`

Axis-aligned bounds of realized geometry in local coordinates.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Geometry to measure. |

**Returns:** `{"min": Vector, "max": Vector, "size": Vector, "center": Vector}` — Named outputs: `.min` (`Vector`), lower corner; `.max` (`Vector`), upper corner; `.size` (`Vector`), dimensions; and `.center` (`Vector`), midpoint.

[Example](MODELING_EXAMPLES.md#bounds).

### `cap`

`cap(geometry, origin=(0.0, 0.0, 0.0), normal=(0.0, 0.0, 1.0), selection=True, tolerance=1e-05) -> Geometry`

Closes selected mesh boundary loops on a specified plane.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Oriented mesh with boundary openings. |
| `origin` | `Vector` | Point on plane. |
| `normal` | `Vector` | Plane normal. |
| `selection` | `Bool` | Selection field evaluated on realized mesh edges. |
| `tolerance` | `Float` | Maximum distance from plane. |

**Returns:** `Geometry` — Geometry containing the source mesh with selected planar openings filled by faces. Other realized geometry components are retained. An invalid selection leaves the input unchanged.

Select complete simple, nonintersecting boundary loops. Nested loops use even-odd fill; cap winding follows adjacent faces. Detected invalid or incomplete boundaries leave geometry unchanged. Source vertex positions are preserved. Intersections with other faces are not checked.

[Example](MODELING_EXAMPLES.md#cap).

### `section`

`section(geometry, origin=(0.0, 0.0, 0.0), normal=(0.0, 0.0, 1.0), tolerance=1e-05) -> Geometry`

Extracts poly curves where mesh faces meet a plane.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Open or closed mesh. |
| `origin` | `Vector` | Point on plane. |
| `normal` | `Vector` | Plane normal. |
| `tolerance` | `Float` | Vertices within this distance are projected to plane. |

**Returns:** `Geometry` — Curve component containing open or closed poly splines along the intersection with the plane.

Coplanar patches contribute their perimeter. Tangent edges are included; isolated tangent points are omitted. A zero normal gives empty geometry. Output remains in source coordinates; winding is not guaranteed.

[Example](MODELING_EXAMPLES.md#section).

### `intersection_curve`

`intersection_curve(a, b, tolerance=1e-06) -> Geometry`

Extracts transverse intersections between two mesh surfaces.

| Parameter | Type | Description |
| --- | --- | --- |
| `a` | `Geometry` | First mesh surface. |
| `b` | `Geometry` | Second mesh surface. |
| `tolerance` | `Float` | Merge distance for short connected seam edges. |

**Returns:** `Geometry` — Curve component containing open or closed poly splines along the mesh surface intersection.

Use consistently wound, non-self-intersecting meshes. Disjoint or strictly nested closed solids give empty geometry. Regular open sheets can produce open curves. Coplanar overlaps, shared edges, tangencies and complex nonmanifold inputs are not guaranteed.

[Example](MODELING_EXAMPLES.md#intersection_curve).

### `project_profile`

`project_profile(geometry, origin=(0.0, 0.0, 0.0), normal=(0.0, 0.0, 1.0), up=(0.0, 1.0, 0.0)) -> Geometry`

Projects mesh faces orthogonally to a plane and returns their combined area in the plane’s local XY coordinates.

| Parameter | Type | Description |
| --- | --- | --- |
| `geometry` | `Geometry` | Open or closed mesh surfaces. |
| `origin` | `Vector` | Origin of projection plane. |
| `normal` | `Vector` | Plane normal (local +Z). |
| `up` | `Vector` | Reference for plane local +Y. |

**Returns:** `Geometry` — Mesh component containing the filled projected XY region at Z=0.

Holes survive where no projected face covers them. Curves, loose edges and points are ignored. A zero normal or projection with no area gives empty geometry. Origin, normal and up must be uniform. Projection follows mesh tessellation.

[Example](MODELING_EXAMPLES.md#project_profile).
