# Modeling Examples

The examples below are complete NodeForge scripts. Compile each script separately using Compile Script and connect the function’s geometry output to a Group Output or Viewer. See [Modeling Library Reference](MODELING_METHODS.md) for parameter descriptions and configuration choices.

Images show the evaluated geometry in Blender. Curve outputs are displayed as thin amber lines; this display does not add thickness to the script’s result.

Each example imports Modeling as `m`. Examples that use native node functions also import Nodes.

## Profiles and curves

### `rectangle`

A 4 × 2 rectangular contour.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.rectangle(width=4, height=2)
```

![A 4 × 2 rectangular contour](../media/modeling/rectangle.png)

### `circle`

A circle with twelve straight segments.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.circle(radius=2, segments=12)
```

![A circle with twelve straight segments](../media/modeling/circle.png)

### `polygon`

A closed contour from four ordered points.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.polygon(points=[(0, 0, 0), (3, 0, 0), (2, 2, 0), (0, 1, 0)])
```

![A closed contour from four ordered points](../media/modeling/polygon.png)

### `rounded_rectangle`

A rectangular contour with rounded corners.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.rounded_rectangle(width=4, height=2, radius=0.5, segments=8)
```

![A rectangular contour with rounded corners](../media/modeling/rounded_rectangle.png)

### `ellipse`

An ellipse with unequal diameters.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.ellipse(width=4, height=2)
```

![An ellipse with unequal diameters](../media/modeling/ellipse.png)

### `superellipse`

A rounded, nearly rectangular superellipse.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.superellipse(width=4, height=3, exponent=4)
```

![A rounded, nearly rectangular superellipse](../media/modeling/superellipse.png)

### `polyline`

An open path through four points in space.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.polyline(points=[(0, 0, 0), (2, 0, 0), (2, 1, 1), (3, 2, 1)])
```

![An open path through four points in space](../media/modeling/polyline.png)

## Parametric geometry

### `parametric_curve`

A spatial curve sampled at 64 parameter values.

```python
from packages import modeling as m

def example() -> Geometry:
    t = position().x
    return m.parametric_curve(count=64, position=vector(4*t, 2*t*t, 6*t*(1-t)))
```

![A spatial curve sampled at 64 parameter values](../media/modeling/parametric_curve.png)

### `parametric_surface`

A saddle-shaped quad surface.

```python
from packages import modeling as m

def example() -> Geometry:
    p = position()
    u = 4*p.x - 2
    v = 4*p.y - 2
    return m.parametric_surface(count_u=24, count_v=24, position=vector(u, v, u*v/4))
```

![A saddle-shaped quad surface](../media/modeling/parametric_surface.png)

### `surface_from_boundaries`

A patch spanning four joined boundary curves.

```python
from packages import modeling as m

def example() -> Geometry:
    bottom = m.polyline(points=[(0, 0, 0), (2, 0, 1), (4, 0, 0)])
    top = m.polyline(points=[(0, 3, 0), (2, 3, 2), (4, 3, 0)])
    left = m.polyline(points=[(0, 0, 0), (0, 3, 0)])
    right = m.polyline(points=[(4, 0, 0), (4, 3, 0)])
    return m.surface_from_boundaries(bottom=bottom, top=top, left=left, right=right)
```

![A patch spanning four joined boundary curves](../media/modeling/surface_from_boundaries.png)

## Planar regions

### `fill_profile`

Fill nested contours to create a hole.

```python
from packages import modeling as m

def example() -> Geometry:
    outer = m.rectangle(width=4, height=3)
    inner = m.circle(radius=0.8)
    return m.fill_profile(profile=join([outer, inner]), fill_rule="EVEN_ODD")
```

![Fill nested contours to create a hole](../media/modeling/fill_profile.png)

### `profile_boundary`

Extract both boundary loops of a region with a hole.

```python
from packages import modeling as m

def example() -> Geometry:
    region = m.profile_difference(a=m.rectangle(width=4, height=3), b=m.circle(radius=1))
    return m.profile_boundary(profile=region)
```

![Extract both boundary loops of a region with a hole](../media/modeling/profile_boundary.png)

### `profile_union`

Combine two overlapping circular regions.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.circle(radius=2)
    b = m.translate(geometry=a, offset=(1.5, 0, 0))
    return m.profile_union(a=a, b=b)
```

![Combine two overlapping circular regions](../media/modeling/profile_union.png)

### `profile_difference`

Subtract two overlapping circular regions.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.circle(radius=2)
    b = m.translate(geometry=a, offset=(1.5, 0, 0))
    return m.profile_difference(a=a, b=b)
```

![Subtract two overlapping circular regions](../media/modeling/profile_difference.png)

### `profile_intersection`

Keep the overlap of two overlapping circular regions.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.circle(radius=2)
    b = m.translate(geometry=a, offset=(1.5, 0, 0))
    return m.profile_intersection(a=a, b=b)
```

![Keep the overlap of two overlapping circular regions](../media/modeling/profile_intersection.png)

### `offset_profile`

Expand a rectangular region with rounded outer corners.

```python
from packages import modeling as m

def example() -> Geometry:
    profile = m.rectangle(width=3, height=2)
    return m.offset_profile(profile=profile, distance=0.4)
```

![Expand a rectangular region with rounded outer corners](../media/modeling/offset_profile.png)

Shrink a rounded rectangular region.

```python
from packages import modeling as m

def example() -> Geometry:
    profile = m.rounded_rectangle(width=4, height=3, radius=0.7)
    return m.offset_profile(profile=profile, distance=-0.4)
```

![Shrink a rounded rectangular region](../media/modeling/offset_profile_inward.png)

### `stroke`

A constant-width path with round joins and round ends.

```python
from packages import modeling as m

def example() -> Geometry:
    path = m.polyline(points=[(0, 0, 0), (2, 2, 0), (4, 0, 0)])
    return m.stroke(path=path, width=0.7, join="ROUND", cap="ROUND")
```

![A constant-width path with round joins and round ends](../media/modeling/stroke.png)

A constant-width path with bevel joins and butt ends.

```python
from packages import modeling as m

def example() -> Geometry:
    path = m.polyline(points=[(0, 0, 0), (2, 2, 0), (4, 0, 0)])
    return m.stroke(path=path, width=0.7, join="BEVEL", cap="BUTT")
```

![A constant-width path with bevel joins and butt ends](../media/modeling/stroke_bevel.png)

A constant-width path with miter joins and square ends.

```python
from packages import modeling as m

def example() -> Geometry:
    path = m.polyline(points=[(0, 0, 0), (2, 2, 0), (4, 0, 0)])
    return m.stroke(path=path, width=0.7, join="MITER", cap="SQUARE")
```

![A constant-width path with miter joins and square ends](../media/modeling/stroke_miter.png)

## Solid primitives

### `cube`

A cube with equal sides.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.cube(size=2)
```

![A cube with equal sides](../media/modeling/cube.png)

### `box`

A solid with independent XYZ dimensions.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.box(width=4, depth=2, height=1)
```

![A solid with independent XYZ dimensions](../media/modeling/box.png)

### `cylinder`

A capped cylinder centered on Z.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.cylinder(radius=1, height=3)
```

![A capped cylinder centered on Z](../media/modeling/cylinder.png)

### `cone`

A truncated cone with a smaller top radius.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.cone(radius=1.5, top_radius=0.6, height=3)
```

![A truncated cone with a smaller top radius](../media/modeling/cone.png)

### `sphere`

A sphere with a visible coarse sampling.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.sphere(radius=2, segments=24, rings=12)
```

![A sphere with a visible coarse sampling](../media/modeling/sphere.png)

### `tube`

A hollow cylinder with annular ends.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.tube(outer_radius=1.5, inner_radius=0.9, height=3)
```

![A hollow cylinder with annular ends](../media/modeling/tube.png)

## Forming

### `extrude`

Extrude a single contour with a linear twist and taper.

```python
from packages import modeling as m

def example() -> Geometry:
    profile = m.rectangle(width=2, height=1)
    return m.extrude(profile=profile, height=3, twist=pi/2, end_scale=0.6, segments=24, profile_mode="CONTOUR")
```

![Extrude a single contour with a linear twist and taper](../media/modeling/extrude.png)

Extrude a filled profile while preserving its hole.

```python
from packages import modeling as m

def example() -> Geometry:
    region = m.profile_difference(a=m.rectangle(width=4, height=3), b=m.circle(radius=0.9))
    return m.extrude(profile=region, height=1.5, profile_mode="REGION")
```

![Extrude a filled profile while preserving its hole](../media/modeling/extrude_region.png)

### `extrude_until`

Extrude to a tilted plane.

```python
from packages import modeling as m
from packages import nodes

def example() -> Geometry:
    target = nodes.grid(size_x=8, size_y=8).mesh
    target = m.rotate(geometry=target, angle=pi/6, axis=(1, 0, 0))
    target = m.translate(geometry=target, offset=(0, 0, 3))
    return m.extrude_until(profile=m.circle(radius=1.5), target=target, method="PLANAR")
```

![Extrude to a tilted plane](../media/modeling/extrude_until.png)

Extrude to a curved target with raycast termination.

```python
from packages import modeling as m

def example() -> Geometry:
    p = position()
    target = m.parametric_surface(count_u=32, count_v=32, position=vector(6*p.x-3, 6*p.y-3, 2+p.x*p.x*2))
    return m.extrude_until(profile=m.circle(radius=1.5), target=target, method="RAYCAST")
```

![Extrude to a curved target with raycast termination](../media/modeling/extrude_until_raycast.png)

Extrude to a curved target with boolean termination.

```python
from packages import modeling as m

def example() -> Geometry:
    p = position()
    target = m.parametric_surface(count_u=32, count_v=32, position=vector(6*p.x-3, 6*p.y-3, 2+p.x*p.x*2))
    return m.extrude_until(profile=m.circle(radius=1.5), target=target, method="BOOLEAN")
```

![Extrude to a curved target with boolean termination](../media/modeling/extrude_until_boolean.png)

### `revolve`

Revolve a radial rectangle through three quarters of a turn.

```python
from packages import modeling as m

def example() -> Geometry:
    profile = m.translate(geometry=m.rectangle(width=0.8, height=2), offset=(1.7, 0, 0))
    return m.revolve(profile=profile, angle=1.5*pi, profile_mode="CONTOUR")
```

![Revolve a radial rectangle through three quarters of a turn](../media/modeling/revolve.png)

### `sweep`

Sweep a circular section along a spatial curve.

```python
from packages import modeling as m

def example() -> Geometry:
    t = position().x
    path = m.parametric_curve(count=48, position=vector(4*t, 2*t*t, t))
    return m.sweep(profile=m.circle(radius=0.35), path=path, profile_mode="CONTOUR")
```

![Sweep a circular section along a spatial curve](../media/modeling/sweep.png)

### `loft`

Connect three circular sections at different heights.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.circle(radius=1.4)
    b = m.translate(geometry=m.circle(radius=0.7), offset=(0, 0, 1.5))
    c = m.translate(geometry=m.circle(radius=1.1), offset=(0.5, 0, 3))
    return m.loft(sections=[a, b, c], profile_mode="CONTOUR")
```

![Connect three circular sections at different heights](../media/modeling/loft.png)

## Boolean operations and cuts

### `union`

Combine two overlapping cubes.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.cube(size=2)
    b = m.translate(geometry=a, offset=(1, 1, 0.6))
    return m.union(a=a, b=b)
```

![Combine two overlapping cubes](../media/modeling/union.png)

### `difference`

Remove the overlap from the first cube.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.cube(size=2)
    b = m.translate(geometry=a, offset=(1, 1, 0.6))
    return m.difference(a=a, b=b)
```

![Remove the overlap from the first cube](../media/modeling/difference.png)

### `intersection`

Keep only the overlapping volume.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.cube(size=2)
    b = m.translate(geometry=a, offset=(1, 1, 0.6))
    return m.intersection(a=a, b=b)
```

![Keep only the overlapping volume](../media/modeling/intersection.png)

### `hole`

Drill through a plate along +Z.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.hole(geometry=m.box(width=4, depth=3, height=1), radius=0.8, depth=2, origin=(0, 0, -1))
```

![Drill through a plate along +Z](../media/modeling/hole.png)

### `pocket`

Cut a blind rectangular recess from above.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.pocket(geometry=m.box(width=4, depth=3, height=2), profile=m.rounded_rectangle(width=2, height=1.5, radius=0.2), depth=1.2, origin=(0, 0, 0.2))
```

![Cut a blind rectangular recess from above](../media/modeling/pocket.png)

### `split`

Separate the two capped halves of a solid.

```python
from packages import modeling as m

def example() -> Geometry:
    parts = m.split(geometry=m.sphere(radius=2), normal=(1, 0, 0))
    return join([m.translate(geometry=parts.negative, offset=(-0.4, 0, 0)), m.translate(geometry=parts.positive, offset=(0.4, 0, 0))])
```

![Separate the two capped halves of a solid](../media/modeling/split.png)

## Thickness and offsets

### `solidify`

Give a curved open sheet a uniform thickness.

```python
from packages import modeling as m

def example() -> Geometry:
    p = position()
    surface = m.parametric_surface(count_u=32, count_v=16, position=vector(4*p.x-2, 3*p.y-1.5, 2*(p.x-0.5)**2))
    return m.solidify(geometry=surface, thickness=0.3)
```

![Give a curved open sheet a uniform thickness](../media/modeling/solidify.png)

### `shell`

Hollow a cube inward and remove its top face.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.shell(geometry=m.cube(size=3), thickness=0.3, open_faces=position().z > 1)
```

![Hollow a cube inward and remove its top face](../media/modeling/shell.png)

### `offset_solid`

Expand a cube using a voxel-based distance offset.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.offset_solid(geometry=m.cube(size=2), distance=0.5, voxel_size=0.08)
```

![Expand a cube using a voxel-based distance offset](../media/modeling/offset_solid.png)

## Edge modification

### `fillet`

Round all sharp edges of a box.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.fillet(geometry=m.box(width=4, depth=3, height=2), radius=0.3, segments=8)
```

![Round all sharp edges of a box](../media/modeling/fillet.png)

### `chamfer`

Bevel only the upper edges of a box.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.chamfer(geometry=m.box(width=4, depth=3, height=2), distance=0.3, selection=position().z > 0.9)
```

![Bevel only the upper edges of a box](../media/modeling/chamfer.png)

## Deformations

### `twist`

Rotate cross-sections progressively.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.extrude(profile=m.rectangle(width=1, height=1), height=4, segments=40, profile_mode="CONTOUR")
    return m.twist(geometry=body, angle=pi, end=4)
```

![Rotate cross-sections progressively](../media/modeling/twist.png)

### `bend`

Bend a straight extrusion into an arc.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.extrude(profile=m.rectangle(width=1, height=1), height=4, segments=40, profile_mode="CONTOUR")
    return m.bend(geometry=body, angle=pi/2, end=4)
```

![Bend a straight extrusion into an arc](../media/modeling/bend.png)

### `taper`

Shrink cross-sections towards the end.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.extrude(profile=m.rectangle(width=1, height=1), height=4, segments=40, profile_mode="CONTOUR")
    return m.taper(geometry=body, factor=0.3, end=4)
```

![Shrink cross-sections towards the end](../media/modeling/taper.png)

### `displace`

Displace a subdivided plane using a position field.

```python
from packages import modeling as m
from packages import nodes

def example() -> Geometry:
    surface = nodes.grid(size_x=4, size_y=4, vertices_x=24, vertices_y=24).mesh
    p = position()
    return m.displace(geometry=surface, offset=vector(0, 0, p.x*p.y/4))
```

![Displace a subdivided plane using a position field](../media/modeling/displace.png)

## Transformations

### `translate`

Move a copy along X.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.box(width=1, depth=2, height=1)
    return join([body, m.translate(geometry=body, offset=(3, 0, 0))])
```

![Move a copy along X](../media/modeling/translate.png)

### `rotate`

Rotate a box about a pivot near its base; show the original alongside.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.box(width=1, depth=1, height=3)
    rotated = m.rotate(geometry=body, angle=pi/3, axis=(0, 1, 0), pivot=(0, 0, -1))
    return join([m.translate(geometry=body, offset=(-2, 0, 0)), rotated])
```

![Rotate a box about a pivot near its base; show the original alongside](../media/modeling/rotate.png)

### `scale`

Scale a copy independently on each axis.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.box(width=1, depth=1, height=1)
    scaled = m.scale(geometry=body, factor=(1.5, 0.5, 2))
    return join([body, m.translate(geometry=scaled, offset=(2, 0, 0))])
```

![Scale a copy independently on each axis](../media/modeling/scale.png)

### `mirror`

Reflect a tilted cone across an offset plane.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.rotate(geometry=m.cone(radius=0.6, height=2), angle=pi/5, axis=(0, 1, 0))
    return join([body, m.mirror(geometry=body, normal=(1, 0, 0), pivot=(1.5, 0, 0))])
```

![Reflect a tilted cone across an offset plane](../media/modeling/mirror.png)

### `transform`

Scale, rotate, and translate a copy in one call.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.box(width=1, depth=1, height=2)
    r = m.orient(direction=(1, 0, 1))
    return join([body, m.transform(geometry=body, translation=(3, 0, 0), rotation=r, scale=(1, 1, 1.5))])
```

![Scale, rotate, and translate a copy in one call](../media/modeling/transform.png)

### `transform_point`

Transform a point and display its original and mapped positions.

```python
from packages import modeling as m

def example() -> Geometry:
    p = vector(0, 0, 0)
    q = m.transform_point(point=p, translation=(2, 1, 1))
    return m.polyline(points=[p, q])
```

![Transform a point and display its original and mapped positions](../media/modeling/transform_point.png)

## Spatial frames and placement

### `orient`

Point a cylinder along a diagonal direction.

```python
from packages import modeling as m

def example() -> Geometry:
    r = m.orient(direction=(1, 0, 1))
    return m.transform(geometry=m.cylinder(radius=0.5, height=3), rotation=r)
```

![Point a cylinder along a diagonal direction](../media/modeling/orient.png)

### `frame`

Place a cylinder in an offset, tilted coordinate frame.

```python
from packages import modeling as m

def example() -> Geometry:
    f = m.frame(origin=(3, 0, 1), direction=(1, 0, 1))
    body = m.cylinder(radius=0.5, height=2)
    return join([body, m.transform(geometry=body, translation=f.origin, rotation=f.rotation)])
```

![Place a cylinder in an offset, tilted coordinate frame](../media/modeling/frame.png)

### `compose_frames`

Place a local frame two units along its tilted parent axis.

```python
from packages import modeling as m

def example() -> Geometry:
    parent = m.frame(direction=(1, 0, 1))
    local = m.frame(origin=(0, 0, 2))
    f = m.compose_frames(parent_origin=parent.origin, parent_rotation=parent.rotation, local_origin=local.origin, local_rotation=local.rotation)
    body = m.cylinder(radius=0.5, height=1.5)
    return join([m.transform(geometry=body, rotation=parent.rotation), m.transform(geometry=body, translation=f.origin, rotation=f.rotation)])
```

![Place a local frame two units along its tilted parent axis](../media/modeling/compose_frames.png)

### `inverse_frame`

Map a placed box back into its original frame.

```python
from packages import modeling as m

def example() -> Geometry:
    f = m.frame(origin=(3, 0, 1), direction=(1, 0, 1))
    body = m.transform(geometry=m.box(width=1, depth=1, height=2), translation=f.origin, rotation=f.rotation)
    i = m.inverse_frame(origin=f.origin, rotation=f.rotation)
    return join([body, m.transform(geometry=body, translation=i.origin, rotation=i.rotation)])
```

![Map a placed box back into its original frame](../media/modeling/inverse_frame.png)

### `anchor`

Mark the top-right bounding-box anchor with a small sphere.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.box(width=4, depth=2, height=2)
    p = m.anchor(geometry=body, name="top_right")
    return join([body, m.translate(geometry=m.sphere(radius=0.3), offset=p)])
```

![Mark the top-right bounding-box anchor with a small sphere](../media/modeling/anchor.png)

### `align`

Align the X and Z bounding-box anchors of two boxes, leaving Y unchanged.

```python
from packages import modeling as m

def example() -> Geometry:
    target = m.box(width=3, depth=2, height=1)
    body = m.translate(geometry=m.cube(size=1), offset=(0, 2, 0))
    return join([target, m.align(geometry=body, target=target, source_anchor="bottom_left", target_anchor="top_right", axes="XZ")])
```

![Align the X and Z bounding-box anchors of two boxes, leaving Y unchanged](../media/modeling/align.png)

### `attach`

Stack a cylinder on top of a box.

```python
from packages import modeling as m

def example() -> Geometry:
    base = m.box(width=3, depth=2, height=1)
    body = m.cylinder(radius=0.7, height=2)
    return join([base, m.attach(geometry=body, target=base)])
```

![Stack a cylinder on top of a box](../media/modeling/attach.png)

### `snap_to_surface`

Project points onto a sloped surface and align instances to its normal.

```python
from packages import modeling as m
from packages import nodes

def example() -> Geometry:
    target = nodes.grid(size_x=6, size_y=4).mesh
    target = m.rotate(geometry=target, angle=pi/6, axis=(0, 1, 0))
    source_points = m.polyline(points=[(-2, 0, 3), (0, 0, 3), (2, 0, 3)])
    placed = m.snap_to_surface(points=source_points, target=target, instance=m.cone(radius=0.3, height=0.8), offset=0.4)
    return join([target, placed])
```

![Project points onto a sloped surface and align instances to its normal](../media/modeling/snap_to_surface.png)

## Patterns

### `linear_pattern`

Five copies along a diagonal step.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.linear_pattern(geometry=m.cube(size=0.8), count=5, offset=(1.2, 0.5, 0))
```

![Five copies along a diagonal step](../media/modeling/linear_pattern.png)

### `rectangular_pattern`

A centered array with four columns and three rows.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.rectangular_pattern(geometry=m.cube(size=0.7), columns=4, rows=3, spacing_x=1.4, spacing_y=1.1)
```

![A centered array with four columns and three rows](../media/modeling/rectangular_pattern.png)

### `circular_pattern`

Eight radial copies of an elongated box.

```python
from packages import modeling as m

def example() -> Geometry:
    return m.circular_pattern(geometry=m.box(width=1.3, depth=0.4, height=0.4), count=8, radius=2)
```

![Eight radial copies of an elongated box](../media/modeling/circular_pattern.png)

## Geometry queries and derived curves

### `bounds`

Display a rotated box and its axis-aligned bounding box as twelve edges.

```python
from packages import modeling as m
from packages import nodes

def example() -> Geometry:
    body = m.rotate(geometry=m.box(width=3, depth=1, height=2), angle=pi/4)
    b = m.bounds(geometry=body)
    box = m.translate(geometry=m.box(width=b.size.x, depth=b.size.y, height=b.size.z), offset=b.center)
    wire = nodes.mesh_to_curve(mesh=box)
    return join([body, wire])
```

![Display a rotated box and its axis-aligned bounding box as twelve edges](../media/modeling/bounds.png)

### `cap`

Close the bottom opening of an uncapped extrusion.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.extrude(profile=m.circle(radius=1.5), height=2, cap=False, profile_mode="CONTOUR")
    return m.cap(geometry=body, origin=(0, 0, 0))
```

![Close the bottom opening of an uncapped extrusion](../media/modeling/cap.png)

### `section`

Extract an oblique plane section of a tube and display it beside the source.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.tube(outer_radius=2, inner_radius=1, height=4)
    cut = m.section(geometry=body, normal=(1, 0, 2))
    return join([body, m.translate(geometry=cut, offset=(5, 0, 0))])
```

![Extract an oblique plane section of a tube and display it beside the source](../media/modeling/section.png)

### `intersection_curve`

Extract the intersection seam of two crossing cylinders and display it on the sources.

```python
from packages import modeling as m

def example() -> Geometry:
    a = m.cylinder(radius=1.5, height=5)
    b = m.rotate(geometry=m.cylinder(radius=0.7, height=5), angle=pi/2, axis=(0, 1, 0))
    seam = m.intersection_curve(a=a, b=b)
    return join([a, b, seam])
```

![Extract the intersection seam of two crossing cylinders and display it on the sources](../media/modeling/intersection_curve.png)

### `project_profile`

Project a tilted tube onto a plane, retaining the visible opening.

```python
from packages import modeling as m

def example() -> Geometry:
    body = m.rotate(geometry=m.tube(outer_radius=2, inner_radius=1.2, height=1), angle=pi/6, axis=(0, 1, 0))
    return m.project_profile(geometry=body)
```

![Project a tilted tube onto a plane, retaining the visible opening](../media/modeling/project_profile.png)
