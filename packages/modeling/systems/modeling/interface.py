"""Public modeling API. Numeric geometry arguments remain linkable at runtime."""
from typing import Annotated
from NodeForge import EvaluationMode, Geometry, Float, Int, Vector, Bool, String, Rotation

EXTENSION_API = 2
EXTENSIONS = {name: '.backend:' + name for name in (
    'rectangle', 'circle', 'polygon', 'cube', 'cylinder', 'cone', 'sphere',
    'extrude', 'extrude_until', 'revolve', 'sweep', 'loft', 'union', 'difference', 'intersection',
    'fillet', 'chamfer', 'translate', 'rotate', 'scale', 'mirror',
    'linear_pattern', 'rectangular_pattern', 'circular_pattern', 'bounds',
    'box', 'tube', 'rounded_rectangle', 'ellipse', 'superellipse', 'polyline',
    'hole', 'pocket', 'anchor', 'align', 'attach', 'snap_to_surface',
    'parametric_curve', 'parametric_surface', 'surface_from_boundaries',
    'fill_profile', 'profile_boundary', 'profile_union', 'profile_difference',
    'profile_intersection', 'offset_profile', 'stroke', 'project_profile',
    'orient', 'frame', 'compose_frames', 'inverse_frame', 'transform', 'transform_point',
    'twist', 'bend', 'taper', 'displace',
    'solidify', 'shell', 'offset_solid', 'split', 'cap', 'section', 'intersection_curve',
)}

# Explicit annotations: the declaration loader resolves these aliases normally.
F = Annotated[Float, EvaluationMode.COMPILE_TIME_OR_RUNTIME]
I = Annotated[Int, EvaluationMode.COMPILE_TIME_OR_RUNTIME]
V = Annotated[Vector, EvaluationMode.COMPILE_TIME_OR_RUNTIME]
B = Annotated[Bool, EvaluationMode.COMPILE_TIME_OR_RUNTIME]
G = Annotated[Geometry, EvaluationMode.RUNTIME_ONLY]
S = Annotated[String, EvaluationMode.COMPILE_TIME_ONLY]
R = Annotated[Rotation, EvaluationMode.RUNTIME_ONLY]


def rectangle(width: F = 1.0, height: F = 1.0) -> Geometry:
    """Closed rectangular XY profile centered at the origin."""
    ...


def circle(radius: F = 0.5, segments: I = 64) -> Geometry:
    """Closed polygonal circular XY profile centered at the origin."""
    ...


def polygon(points: Annotated[list[Vector], EvaluationMode.COMPILE_TIME_OR_RUNTIME]) -> Geometry:
    """Closed XY polyline through an ordered list of at least three points."""
    ...


def cube(size: F = 1.0) -> Geometry:
    """Centered cube with equal edge lengths; use box for unequal dimensions."""
    ...


def cylinder(radius: F = 0.5, height: F = 1.0, segments: I = 64) -> Geometry:
    """Centered capped cylinder on the Z axis."""
    ...


def cone(radius: F = 0.5, height: F = 1.0, top_radius: F = 0.0, segments: I = 64) -> Geometry:
    """Centered capped cone or frustum on the Z axis."""
    ...


def sphere(radius: F = 0.5, segments: I = 64, rings: I = 32) -> Geometry:
    """Centered UV sphere."""
    ...


def extrude(profile: G, height: F = 1.0, twist: F = 0.0, end_scale: F = 1.0,
            segments: I = 1, cap: B = True, weld_distance: F = 0.000001, profile_mode: S = "AUTO") -> Geometry:
    """Extrude a closed XY contour or filled XY region, including holes, along Z."""
    ...


def extrude_until(profile: G, target: G, direction: V = (0.0, 0.0, 1.0),
                  cap: B = True, tolerance: F = 0.00001,
                  method: S = "PLANAR", subdivisions: I = 3) -> Geometry:
    """Extrude a closed XY contour or filled region along direction.

    PLANAR (default): exact extrusion to the target's infinite supporting
    plane; nonplanar targets and nonpositive travel return empty geometry.
    RAYCAST: approximate first-hit extrusion to a bounded mesh; subdivide
    the filled profile (0–6 levels), reject any missing or too-close ray.
    BOOLEAN: intersect a prism with the volume under a regular open
    surface, single-valued along direction. Clips the profile to the
    covered positive region; overlapping projections are unsupported.
    Boolean uses the Exact solver and may produce numerical imperfections.
    The target must be a mesh, and direction must have nonzero Z.
    cap=False omits end faces (Boolean classifies them by face orientation).
    tolerance in Blender units applies to PLANAR and RAYCAST; subdivisions
    applies only to RAYCAST. method is compile-time only.
    """
    ...


def revolve(profile: G, angle: F = 6.283185307179586, segments: I = 64,
            cap: B = True, weld_distance: F = 0.000001, profile_mode: S = "AUTO") -> Geometry:
    """Revolve closed radial/axial contours or a filled region; X is radius, Y is height."""
    ...


def sweep(profile: G, path: G, scale: F = 1.0, cap: B = True, twist: F = 0.0, end_scale: F = 1.0, profile_mode: S = "AUTO") -> Geometry:
    """Sweep a closed contour or filled XY region along curve frames."""
    ...


def loft(sections: Annotated[list[Geometry], EvaluationMode.RUNTIME_ONLY], segments: I = 1,
         samples: I = None, cap: B = True, weld_distance: F = 0.000001, profile_mode: S = "AUTO") -> Geometry:
    """Connect corresponding closed contours or indexed mesh regions by linear interpolation."""
    ...


def union(a: G, b: G, solver: S = "EXACT") -> Geometry:
    """Mesh Boolean union of two geometries."""
    ...


def difference(a: G, b: G, solver: S = "EXACT") -> Geometry:
    """Mesh Boolean subtraction of b from a."""
    ...


def intersection(a: G, b: G, solver: S = "EXACT") -> Geometry:
    """Mesh Boolean intersection of two geometries."""
    ...


def intersection_curve(a: G, b: G, tolerance: F = 0.000001) -> Geometry:
    """Extract transverse mesh-surface intersections as poly curves.

    Realizes inputs and ignores non-mesh components and loose wires.
    Uses the Exact Boolean Union solver's intersecting-edge field, without
    returning the union. Intended for consistently wound, non-self-
    intersecting mesh surfaces. Closed solids are the primary use case;
    regular open sheets can produce open curves. Coplanar overlaps, shared
    edges, tangencies and complex nonmanifold inputs are not guaranteed.
    Disjoint and strictly nested closed solids return empty geometry.
    tolerance merges short connected seam edges in Blender units; unrelated
    nearby loops are not welded.
    """
    ...


def fillet(geometry: G, radius: F = 0.05, segments: I = 4, selection: B = True) -> Geometry:
    """Round selected non-coplanar mesh edges with a circular bevel profile."""
    ...


def chamfer(geometry: G, distance: F = 0.05, selection: B = True) -> Geometry:
    """Bevel selected non-coplanar mesh edges with a single flat segment."""
    ...


def translate(geometry: G, offset: V = (0.0, 0.0, 0.0)) -> Geometry:
    """Translate geometry by a vector."""
    ...


def rotate(geometry: G, angle: F = 0.0, axis: V = (0.0, 0.0, 1.0), pivot: V = (0.0, 0.0, 0.0)) -> Geometry:
    """Rotate geometry about an axis through a pivot; angle in radians."""
    ...


def scale(geometry: G, factor: V = (1.0, 1.0, 1.0), pivot: V = (0.0, 0.0, 0.0)) -> Geometry:
    """Scale geometry along world-local XYZ axes about a pivot."""
    ...


def mirror(geometry: G, normal: V = (1.0, 0.0, 0.0), pivot: V = (0.0, 0.0, 0.0)) -> Geometry:
    """Reflect geometry across a plane through pivot with the given normal."""
    ...


def linear_pattern(geometry: G, count: I = 2, offset: V = (1.0, 0.0, 0.0), realize: B = False) -> Geometry:
    """Create count instances starting at the origin with a constant step vector."""
    ...


def rectangular_pattern(geometry: G, columns: I = 2, rows: I = 2,
                        spacing_x: F = 1.0, spacing_y: F = 1.0, realize: B = False) -> Geometry:
    """Create a centered rectangular XY pattern."""
    ...


def circular_pattern(geometry: G, count: I = 8, radius: F = 1.0, angle: F = 6.283185307179586,
                     start_angle: F = 0.0, rotate_instances: B = True, realize: B = False) -> Geometry:
    """Distribute instances around Z with angular step angle/count."""
    ...


def bounds(geometry: G) -> {'min': Vector, 'max': Vector, 'size': Vector, 'center': Vector}:
    """Axis-aligned bounds of realized geometry in local coordinates."""
    ...


def box(width: F = 1.0, depth: F = 1.0, height: F = 1.0) -> Geometry:
    """Centered rectangular solid with independent XYZ dimensions."""
    ...


def tube(outer_radius: F = 0.5, inner_radius: F = 0.4, height: F = 1.0, segments: I = 64) -> Geometry:
    """Centered Z-axis hollow cylinder with closed annular end faces."""
    ...


def rounded_rectangle(width: F = 1.0, height: F = 1.0, radius: F = 0.1, segments: I = 8) -> Geometry:
    """Centered XY polygonal profile with rounded corners."""
    ...


def ellipse(width: F = 1.0, height: F = 0.5, segments: I = 64) -> Geometry:
    """Centered XY ellipse; width and height are full diameters."""
    ...


def superellipse(width: F = 1.0, height: F = 1.0, exponent: F = 4.0, segments: I = 64) -> Geometry:
    """Centered XY Lame curve; exponent 2 is an ellipse."""
    ...


def polyline(points: Annotated[list[Vector], EvaluationMode.COMPILE_TIME_OR_RUNTIME], closed: B = False) -> Geometry:
    """Ordered 3D poly spline with dynamic coordinates and fixed list length."""
    ...


def hole(geometry: G, radius: F = 0.1, depth: F = 1.0, origin: V = (0.0, 0.0, 0.0), axis: V = (0.0, 0.0, 1.0), segments: I = 64, solver: S = "EXACT") -> Geometry:
    """Subtract a finite cylindrical cutter from origin along axis."""
    ...


def pocket(geometry: G, profile: G, depth: F = 1.0, origin: V = (0.0, 0.0, 0.0), axis: V = (0.0, 0.0, 1.0), solver: S = "EXACT") -> Geometry:
    """Subtract a finite extrusion of a simple XY profile along axis."""
    ...


def anchor(geometry: G, name: S = "center") -> Vector:
    """Named axis-aligned bounding-box anchor, not a surface query."""
    ...


def align(geometry: G, target: G, source_anchor: S = "center", target_anchor: S = "center", axes: S = "XYZ", offset: V = (0.0, 0.0, 0.0)) -> Geometry:
    """Translate selected coordinate axes to match bounding-box anchors."""
    ...


def attach(geometry: G, target: G, source_anchor: S = "bottom", target_anchor: S = "top", offset: V = (0.0, 0.0, 0.0)) -> Geometry:
    """Translate all axes to match bounding-box anchors, without rotation."""
    ...


def snap_to_surface(points: G, target: G, direction: V = (0.0, 0.0, -1.0), max_distance: F = 100.0, offset: F = 0.0, instance: G = None, align_normal: B = True) -> Geometry:
    """Project source points by raycast; optionally place instances with local Z along hit normal."""
    ...


def parametric_curve(count: I, position: V, closed: B = False) -> Geometry:
    """Create a poly spline from a position field; seed Position.x is normalized parameter t."""
    ...


def parametric_surface(count_u: I, count_v: I, position: V,
                       closed_u: B = False, closed_v: B = False) -> Geometry:
    """Create a quad surface from a position field; seed Position.xy contains normalized u and v."""
    ...


def surface_from_boundaries(bottom: G, top: G, left: G, right: G,
                            count_u: I = 32, count_v: I = 32,
                            tolerance: F = 0.00001) -> Geometry:
    """Sample a Coons patch from four open single splines.

    Each spline must have positive length. Bottom and top run in increasing
    U; left and right run in increasing V.
    Corresponding corners must coincide within tolerance (Blender units).
    Counts specify vertices per axis (minimum 2). Invalid boundaries return
    empty geometry. Curves use normalized evaluated arc length; the result
    is an open quad mesh. Small corner mismatches are blended; the mesh
    approximates curved boundaries between samples. No self-intersection
    or tangent-continuity guarantee is provided.
    """
    ...


def fill_profile(profile: G, fill_rule: S = "EVEN_ODD") -> Geometry:
    """Fill closed planar contours in XY as a mesh region, using the chosen winding rule."""
    ...


def project_profile(geometry: G, origin: V = (0.0, 0.0, 0.0),
                    normal: V = (0.0, 0.0, 1.0), up: V = (0.0, 1.0, 0.0)) -> Geometry:
    """Project realized mesh faces orthogonally and return their union in local XY.

    Origin is the plane's coordinate origin, normal its local +Z axis and
    up the reference for local +Y (with deterministic fallback as in frame).
    The filled mesh lies at local Z=0, so it can be used by profile operations
    and extrusion. Holes survive only where no projected face covers them.
    Closed and open mesh surfaces are supported; curves, loose edges and points
    are ignored. A zero normal or no area-bearing projection returns empty.
    Inputs are uniform, not per-element fields. Projection uses the actual
    mesh tessellation and finite-precision planar constrained filling.
    """
    ...


def profile_boundary(profile: G) -> Geometry:
    """Extract the boundary curves of a planar region, including holes and islands."""
    ...


def profile_union(a: G, b: G) -> Geometry:
    """Union of planar regions or closed XY contours; returns a filled mesh region."""
    ...


def profile_difference(a: G, b: G) -> Geometry:
    """Subtract planar region b from a; returns a filled mesh region."""
    ...


def profile_intersection(a: G, b: G) -> Geometry:
    """Intersection of planar regions or closed XY contours; returns a filled mesh region."""
    ...


def offset_profile(profile: G, distance: F = 0.1, segments: I = 32) -> Geometry:
    """Offset a planar region by a signed distance with polygonal round joins."""
    ...

def stroke(path: G, width: F = 0.5, join: S = "ROUND", cap: S = "ROUND",
           segments: I = 32, miter_limit: F = 4.0) -> Geometry:
    """Buffer evaluated curve paths in XY into a filled region of full width.

    join: ROUND, BEVEL or MITER (bevel fallback beyond miter_limit).
    cap: ROUND, BUTT or SQUARE; ignored for cyclic splines.
    ROUND uses segments as full-circle angular resolution (minimum 8).
    Evaluated points are projected to XY; overlaps are unioned. Nonpositive
    width and paths without nonzero-length segments return empty geometry.
    Exact point contacts and features below mesh precision may be degenerate.
    """
    ...


def orient(direction: V = (0.0, 0.0, 1.0), up: V = (0.0, 1.0, 0.0),
           twist: F = 0.0, axis: S = "Z", up_axis: S = "Y") -> Rotation:
    """Align a local axis to direction and a second axis to the projected up vector."""
    ...


def frame(origin: V = (0.0, 0.0, 0.0), direction: V = (0.0, 0.0, 1.0),
          up: V = (0.0, 1.0, 0.0), twist: F = 0.0, axis: S = "Z", up_axis: S = "Y") -> {'origin': Vector, 'rotation': Rotation}:
    """Construct a right-handed rigid coordinate frame from an origin and two directions."""
    ...


def compose_frames(parent_origin: V, parent_rotation: R, local_origin: V, local_rotation: R) -> {'origin': Vector, 'rotation': Rotation}:
    """Express a local rigid frame in the parent frame's coordinate system."""
    ...


def inverse_frame(origin: V, rotation: R) -> {'origin': Vector, 'rotation': Rotation}:
    """Invert a rigid frame, mapping parent coordinates back to local coordinates."""
    ...


def transform(geometry: G, translation: V = (0.0, 0.0, 0.0), rotation: R = None,
              scale: V = (1.0, 1.0, 1.0), pivot: V = (0.0, 0.0, 0.0)) -> Geometry:
    """Apply scale, rotation around pivot, then translation in parent coordinates."""
    ...


def transform_point(point: V, translation: V = (0.0, 0.0, 0.0), rotation: R = None,
                    scale: V = (1.0, 1.0, 1.0), pivot: V = (0.0, 0.0, 0.0)) -> Vector:
    """Apply the same spatial mapping as transform to a vector interpreted as a point."""
    ...

 
def twist(geometry: G, angle: F = 0.0, axis: V = (0.0, 0.0, 1.0),
          pivot: V = (0.0, 0.0, 0.0), start: F = 0.0, end: F = 1.0,
          influence: F = 1.0, selection: B = True) -> Geometry:
    """Twist existing geometry about an axis with a clamped axial angle ramp."""
    ...


def bend(geometry: G, angle: F = 0.0, axis: V = (0.0, 0.0, 1.0),
         direction: V = (1.0, 0.0, 0.0), pivot: V = (0.0, 0.0, 0.0),
         start: F = 0.0, end: F = 1.0, influence: F = 1.0, selection: B = True) -> Geometry:
    """Bend existing geometry around a circular neutral axis, with straight tails."""
    ...


def taper(geometry: G, factor: F = 1.0, axis: V = (0.0, 0.0, 1.0),
          pivot: V = (0.0, 0.0, 0.0), start: F = 0.0, end: F = 1.0,
          influence: F = 1.0, selection: B = True) -> Geometry:
    """Scale cross-sections radially about an axis using a clamped linear ramp."""
    ...


def displace(geometry: G, offset: V = (0.0, 0.0, 0.0),
             influence: F = 1.0, selection: B = True) -> Geometry:
    """Displace realized geometry by a vector field with selection and influence."""
    ...


def solidify(geometry: G, thickness: F = 0.1, offset: F = 0.0,
             even_thickness: B = True, miter_limit: F = 4.0) -> Geometry:
    """Thicken an oriented mesh surface; offset -1 is inward, 0 centered, +1 outward. Uniform thickness."""
    ...


def shell(geometry: G, thickness: F = 0.1, open_faces: B = False,
          even_thickness: B = True, miter_limit: F = 4.0) -> Geometry:
    """Hollow a closed outward-oriented mesh inward; open_faces is evaluated on the source face domain."""
    ...

def offset_solid(geometry: G, distance: F = 0.1, voxel_size: F = 0.02,
                 adaptivity: F = 0.0) -> Geometry:
    """Approximate signed-distance solid offset: positive expands, negative shrinks. Zero is identity."""
    ...


def split(geometry: G, origin: V = (0.0, 0.0, 0.0),
          normal: V = (0.0, 0.0, 1.0), solver: S = "EXACT") -> {'negative': Geometry, 'positive': Geometry}:
    """Cut a closed mesh by a plane and return both capped half-space intersections."""
    ...


def cap(geometry: G, origin: V = (0.0, 0.0, 0.0),
        normal: V = (0.0, 0.0, 1.0), selection: B = True,
        tolerance: F = 0.00001) -> Geometry:
    """Close selected mesh boundary loops lying on a specified plane.

    Origin, normal and tolerance are uniform plane parameters. Selection is
    evaluated on the realized mesh edge domain. Nested loops use even-odd fill;
    cap winding follows adjacent faces. Detected invalid or incomplete boundaries
    leave geometry unchanged. Assumes simple, nonintersecting openings and
    consistent mesh winding; does not test intersections with other faces.
    Source vertex positions are preserved. Attribute interpolation at a weld
    follows Blender's native merge behavior.
    """
    ...


def section(geometry: G, origin: V = (0.0, 0.0, 0.0),
            normal: V = (0.0, 0.0, 1.0),
            tolerance: F = 0.00001) -> Geometry:
    """Extract poly curves where realized mesh faces meet a specified plane.

    Works with open or closed mesh surfaces. Coplanar patches contribute only
    their perimeter; tangent edges are included, isolated tangent points are
    omitted. Vertices within tolerance are projected onto the plane.
    Origin, normal and tolerance are uniform; a zero normal returns empty.
    Output is in the source coordinate system, with no guaranteed winding.
    """
    ...
