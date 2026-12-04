"""Primitive profiles, solids and parametric geometry."""
import math
from .graph import Graph
from .topology import _orient_xy_counterclockwise, _build_contour_skin


def rectangle(context, width=1., height=1.):
    """Native rectangle profile."""
    g = Graph(context)
    profile = g.create_node_output(
        'GeometryNodeCurvePrimitiveQuadrilateral',
        {'Width': width, 'Height': height},
        mode='RECTANGLE',
    )
    return g.finalize_result(profile)


def circle(context, radius=.5, segments=64):
    """Native polygonal circle profile."""
    g = Graph(context)
    profile = g.create_node_output(
        'GeometryNodeCurvePrimitiveCircle',
        {'Radius': radius, 'Resolution': segments},
    )
    return g.finalize_result(profile)


def polygon(context, points):
    """Use an index switch to retain dynamic coordinates in an ordered spline."""
    if len(points) < 3:
        raise ValueError('polygon requires at least three points')
    g = Graph(context)
    p = g.index_switch('VECTOR', g.index_field(), points)
    x, y, _ = g.separate_xyz(p)
    mesh = g.set_position(g.mesh_line(len(points)), g.combine_xyz(x, y))
    curve = g.create_node_output('GeometryNodeMeshToCurve', {'Mesh': mesh})
    closed_curve = g.create_node_output(
        'GeometryNodeSetSplineCyclic', {'Curve': curve, 'Cyclic': True}
    )
    profile = _orient_xy_counterclockwise(g, closed_curve)
    return g.finalize_result(profile)


def cube(context, size=1.):
    """Native centered equal-edge cube."""
    g = Graph(context)
    mesh = g.create_node_output('GeometryNodeMeshCube', {'Size': g.combine_xyz(size, size, size)})
    return g.finalize_result(mesh)


def cylinder(context, radius=.5, height=1., segments=64):
    """Native capped cylinder (the Blender cylinder is already centered)."""
    g = Graph(context)
    mesh = g.create_node_output(
        'GeometryNodeMeshCylinder',
        {'Vertices': segments, 'Radius': radius, 'Depth': height},
        fill_type='NGON',
    )
    return g.finalize_result(mesh)


def cone(context, radius=.5, height=1., top_radius=0., segments=64):
    """Native capped cone/frustum centered on Z."""
    g = Graph(context)
    mesh = g.create_node_output(
        'GeometryNodeMeshCone',
        {'Vertices': segments, 'Radius Bottom': radius, 'Radius Top': top_radius, 'Depth': height},
        fill_type='NGON',
    )
    offset_z = g.math('MULTIPLY', height, -.5)
    centered_mesh = g.transform_geometry(mesh, translation=g.combine_xyz(z=offset_z))
    return g.finalize_result(centered_mesh)


def sphere(context, radius=.5, segments=64, rings=32):
    """Native UV sphere."""
    g = Graph(context)
    mesh = g.create_node_output(
        'GeometryNodeMeshUVSphere',
        {'Radius': radius, 'Segments': segments, 'Rings': rings},
    )
    return g.finalize_result(mesh)


def box(context, width=1., depth=1., height=1.):
    g = Graph(context)
    mesh = g.create_node_output('GeometryNodeMeshCube', {'Size': g.combine_xyz(width, depth, height)})
    return g.finalize_result(mesh)


def tube(context, outer_radius=.5, inner_radius=.4, height=1., segments=64):
    g = Graph(context)
    # Rectangular radial/axial cross section, closed by the full-turn seam.
    z = g.math('MULTIPLY', height, .5)
    def section(i, t, count):
        r = g.index_switch('FLOAT', i, [inner_radius, outer_radius, outer_radius, inner_radius])
        h = g.index_switch('FLOAT', i, [g.math('MULTIPLY', z, -1.), g.math('MULTIPLY', z, -1.), z, z])
        a = g.switch(
            'FLOAT',
            g.math('GREATER_THAN', t, .9999999),
            false=g.math('MULTIPLY', math.tau, t),
            true=0.,
        )
        return g.combine_xyz(
            g.math('MULTIPLY', r, g.math('COSINE', a)),
            g.math('MULTIPLY', r, g.math('SINE', a)),
            h,
        )
    mesh = _build_contour_skin(
        g,
        4,
        g.integer_math('MAXIMUM', segments, 3),
        section,
        False,
        .000001,
        reverse=True,
    )
    valid = g.math(
        'MULTIPLY',
        g.math('GREATER_THAN', inner_radius, 0.),
        g.math(
            'MULTIPLY',
            g.math('GREATER_THAN', outer_radius, inner_radius),
            g.math('GREATER_THAN', height, 0.),
        ),
    )
    result = g.switch('GEOMETRY', valid, true=mesh)
    return g.finalize_result(result)


def rounded_rectangle(context, width=1., height=1., radius=.1, segments=8):
    g = Graph(context)
    base = g.create_node_output(
        'GeometryNodeCurvePrimitiveQuadrilateral',
        {'Width': width, 'Height': height},
        mode='RECTANGLE',
    )
    if isinstance(radius, (float, int)) and radius <= 0:
        return g.finalize_result(base)
    limit = g.math('MULTIPLY', g.math('MINIMUM', width, height), .499999)
    r = g.math('MAXIMUM', 0., g.math('MINIMUM', radius, limit))
    rounded = g.create_node_output(
        'GeometryNodeFilletCurve',
        {'Curve': base, 'Mode': 'Poly', 'Radius': r, 'Limit Radius': True, 'Count': g.integer_math('MAXIMUM', segments, 1)},
    )
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', r, 0.), false=base, true=rounded)
    return g.finalize_result(result)


def ellipse(context, width=1., height=.5, segments=64):
    g = Graph(context)
    circle = g.create_node_output(
        'GeometryNodeCurvePrimitiveCircle',
        {'Radius': 1., 'Resolution': g.integer_math('MAXIMUM', segments, 3)},
    )
    radius_x = g.math('MULTIPLY', width, .5)
    radius_y = g.math('MULTIPLY', height, .5)
    scale = g.combine_xyz(radius_x, radius_y, 1.)
    profile = g.transform_geometry(circle, scale=scale)
    return g.finalize_result(profile)


def superellipse(context, width=1., height=1., exponent=4., segments=64):
    g = Graph(context)
    n = g.integer_math('MAXIMUM', segments, 4)
    circle = g.create_node_output('GeometryNodeCurvePrimitiveCircle', {'Radius': 1., 'Resolution': n})
    x, y, _ = g.separate_xyz(g.position_field())
    power = g.math('DIVIDE', 2., g.math('MAXIMUM', exponent, .01))
    def coord(v, size):
        a = g.math('ABSOLUTE', v)
        v = g.math('MULTIPLY', g.math('SIGN', v), g.math('POWER', a, power))
        v = g.switch('FLOAT', g.math('LESS_THAN', a, 1e-6), false=v, true=0.)
        return g.math('MULTIPLY', v, g.math('MULTIPLY', size, .5))
    result = g.set_position(circle, g.combine_xyz(coord(x, width), coord(y, height)))
    return g.finalize_result(result)


def polyline(context, points, closed=False):
    if len(points) < 2:
        raise ValueError('polyline requires at least two points')
    if len(points) < 3 and closed is True:
        raise ValueError('closed polyline requires at least three points')
    g = Graph(context)
    mesh = g.set_position(g.mesh_line(len(points)), g.index_switch('VECTOR', g.index_field(), points))
    curve = g.create_node_output('GeometryNodeMeshToCurve', {'Mesh': mesh})
    if len(points) >= 3 and closed is not False:
        curve = g.create_node_output('GeometryNodeSetSplineCyclic', {'Curve': curve, 'Cyclic': closed})
    return g.finalize_result(curve)


def _parameter_axis(g, count, closed):
    """Return unique sample count, grid size and normalization denominator."""
    periodic = g.switch('INT', closed, false=0, true=1)
    count = g.integer_math('MAXIMUM', count, g.integer_math('ADD', 2, periodic))
    grid_count = g.integer_math('ADD', count, periodic)
    denominator = g.integer_math('SUBTRACT', grid_count, 1)
    return count, grid_count, denominator


def parametric_curve(context, count, position, closed=False):
    """Evaluate a vector field on a normalized one-dimensional poly spline."""
    g = Graph(context)
    count, _, denominator = _parameter_axis(g, count, closed)
    seed = g.create_node_output('GeometryNodeMeshToCurve', {'Mesh': g.mesh_line(count)})
    seed = g.set_position(seed, g.combine_xyz(g.math('DIVIDE', g.index_field(), denominator)))
    if not (isinstance(closed, bool) and not closed):
        seed = g.create_node_output('GeometryNodeSetSplineCyclic', {'Curve': seed, 'Cyclic': closed})
    result = g.set_position(seed, position)
    return g.finalize_result(result)


def parametric_surface(context, count_u, count_v, position, closed_u=False, closed_v=False):
    """Evaluate a vector field on a quad grid with optional periodic parameter axes."""
    g = Graph(context)
    nu, gu, du = _parameter_axis(g, count_u, closed_u)
    nv, gv, dv = _parameter_axis(g, count_v, closed_v)
    grid = g.create_node_output('GeometryNodeMeshGrid', {'Vertices X': gu, 'Vertices Y': gv})
    i = g.index_field()
    # Blender mesh grid is column-major (Y varies fastest). Map the extra
    # periodic seam row/column onto sample zero in an integer parameter lattice.
    u = g.integer_math('MODULO', g.integer_math('DIVIDE', i, gv), nu)
    v = g.integer_math('MODULO', g.integer_math('MODULO', i, gv), nv)
    seed = g.set_position(grid, g.combine_xyz(u, v))
    if not (closed_u is False and closed_v is False):
        # Weld in the integer lattice, not in the user's geometry. Distinct
        # samples are one unit apart, so only construction seam copies merge.
        seed = g.merge_by_distance(seed, 0.001)
    x, y, _ = g.separate_xyz(g.position_field())
    seed = g.set_position(seed, g.combine_xyz(g.math('DIVIDE', x, du), g.math('DIVIDE', y, dv)))
    result = g.set_position(seed, position)
    return g.finalize_result(result)
