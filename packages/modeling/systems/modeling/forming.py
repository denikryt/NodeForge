"""Extrusion, revolution, sweep and loft of contours or filled regions."""
import math
from .graph import Graph
from .topology import _orient_xy_counterclockwise, _directed_boundary_points, _build_region_skin, _build_contour_skin
from .profiles import _fill_contours, _as_filled_region


def _extrude_single(g, profile, height=1., twist=0., end_scale=1., segments=1, cap=True, weld_distance=.000001):
    """Build extrusion inside the caller-owned graph."""
    profile = _orient_xy_counterclockwise(g, profile)
    def section(i, t, count):
        x, y, _ = g.separate_xyz(g.sample_point_position(profile, i))
        scale = g.math('ADD', 1., g.math('MULTIPLY', g.math('SUBTRACT', end_scale, 1.), t))
        p = g.vector_math('SCALE', g.combine_xyz(x, y), scale)
        p = g.rotate_vector(p, (0., 0., 1.), g.math('MULTIPLY', twist, t))
        return g.vector_math('ADD', p, g.combine_xyz(z=g.math('MULTIPLY', height, t)))
    mesh = _build_contour_skin(
        g,
        g.curve_point_count(profile),
        segments,
        section,
        cap,
        weld_distance,
        reverse_condition=g.math('LESS_THAN', height, 0.),
    )
    return g.switch('GEOMETRY', g.math('GREATER_THAN', g.math('ABSOLUTE', height), 0.), true=mesh)


def extrude(context, profile, height=1., twist=0., end_scale=1., segments=1, cap=True, weld_distance=.000001, profile_mode="AUTO"):
    g = Graph(context)
    mesh = _form_by_profile_mode(
        g, profile, profile_mode,
        lambda p: _extrude_single(g, p, height, twist, end_scale, segments, cap, weld_distance),
        lambda p: _extrude_region(g, p, height, twist, end_scale, segments, cap, weld_distance),
    )
    return g.finalize_result(mesh)


def extrude_until(context, profile, target, direction=(0., 0., 1.), cap=True,
                  tolerance=.00001):
    """Build the exact straight extrusion between two nonintersecting planes."""
    g = Graph(context)
    from .solids import _extract_mesh_surface

    region = _extract_mesh_surface(g, _as_filled_region(g, profile))
    target = _extract_mesh_surface(g, target)

    # Use the largest target face, not the first one: thin triangles in an
    # otherwise planar mesh can have numerically unstable normals.
    area = g.create_node_output('GeometryNodeInputMeshFaceArea')
    largest_area = g.create_node_output('GeometryNodeAttributeStatistic',
        {'Geometry': target, 'Attribute': area},
        output='Max', domain='FACE', data_type='FLOAT')
    largest_faces = g.boolean_math('NOT', g.math('LESS_THAN', area, largest_area))
    face_index = g.create_node_output('GeometryNodeAttributeStatistic',
        {'Geometry': target, 'Selection': largest_faces, 'Attribute': g.index_field()},
        output='Min', domain='FACE', data_type='FLOAT')
    face_index = g.create_node_output('FunctionNodeFloatToInt', {'Float': face_index},
                                     rounding_mode='ROUND')
    normal = g.sample_index(
        target, g.create_node_output('GeometryNodeInputNormal', output='True Normal'),
        face_index, domain='FACE',
    )
    normal = g.vector_math('NORMALIZE', normal)
    origin = g.sample_index(target, g.position_field(), face_index, domain='FACE')
    tolerance = g.math('MAXIMUM', tolerance, 0.)
    plane_error = g.math('ABSOLUTE', g.vector_math('DOT_PRODUCT',
        g.vector_math('SUBTRACT', g.position_field(), origin), normal))
    max_error = g.create_node_output('GeometryNodeAttributeStatistic',
        {'Geometry': target, 'Attribute': plane_error},
        output='Max', domain='POINT', data_type='FLOAT')

    unit = g.vector_math('NORMALIZE', direction)
    _, _, vertical = g.separate_xyz(unit)
    denominator = g.vector_math('DOT_PRODUCT', normal, unit)

    def distance(point):
        return g.math('DIVIDE', g.vector_math('DOT_PRODUCT',
            g.vector_math('SUBTRACT', origin, point), normal), denominator)

    # The travel distance is affine in XY. Positive distance at every region
    # vertex implies positive distance throughout every filled polygon.
    x, y, _ = g.separate_xyz(g.position_field())
    base = g.combine_xyz(x, y)
    min_distance = g.create_node_output('GeometryNodeAttributeStatistic',
        {'Geometry': region, 'Attribute': distance(base)},
        output='Min', domain='POINT', data_type='FLOAT')

    valid = g.compare_integers(g.domain_size(target, 'MESH', 'Face Count'), 0, 'GREATER_THAN')
    for test in (
        g.compare_integers(g.domain_size(region, 'MESH', 'Face Count'), 0, 'GREATER_THAN'),
        g.math('GREATER_THAN', g.vector_math('LENGTH', normal), .5),
        g.boolean_math('NOT', g.math('GREATER_THAN', max_error, tolerance)),
        g.math('GREATER_THAN', g.math('ABSOLUTE', vertical), 1.e-6),
        g.math('GREATER_THAN', g.math('ABSOLUTE', denominator), 1.e-6),
        g.math('GREATER_THAN', min_distance, tolerance),
    ):
        valid = g.boolean_math('AND', valid, test)

    def mapping(i, row, t):
        x, y, _ = g.separate_xyz(g.sample_point_position(region, i))
        start = g.combine_xyz(x, y)
        displacement = g.vector_math('SCALE', unit, g.math('MULTIPLY', distance(start), t))
        return g.vector_math('ADD', start, displacement)

    result = _build_region_skin(g, region, 1, mapping, cap)
    result = g.flip_faces(result, g.math('LESS_THAN', vertical, 0.))
    return g.finalize_result(g.switch('GEOMETRY', valid, true=result))


def _revolve_single(g, profile, angle=math.tau, segments=64, cap=True, weld_distance=.000001):
    """Generate radial/axial rings, including a dynamically closed full turn."""
    profile = _orient_xy_counterclockwise(g, profile)
    # A full-turn seam must coincide exactly, even for very large radii.
    angle = g.math('MAXIMUM', -math.tau, g.math('MINIMUM', angle, math.tau))
    partial = g.math('LESS_THAN', g.math('ABSOLUTE', angle), math.tau - .000001)
    def section(i, t, count):
        r, z, _ = g.separate_xyz(g.sample_point_position(profile, i))
        a = g.math('MULTIPLY', angle, t)
        seam = g.math('MULTIPLY', g.math('SUBTRACT', 1., partial), g.math('GREATER_THAN', t, .9999999))
        a = g.switch('FLOAT', seam, false=a, true=0.)
        return g.combine_xyz(
            g.math('MULTIPLY', r, g.math('COSINE', a)),
            g.math('MULTIPLY', r, g.math('SINE', a)),
            z,
        )
    mesh = _build_contour_skin(
        g,
        g.curve_point_count(profile),
        g.integer_math('MAXIMUM', segments, 3),
        section,
        cap,
        weld_distance,
        reverse=True,
        close_ends=partial,
        reverse_condition=g.math('LESS_THAN', angle, 0.),
    )
    return g.switch('GEOMETRY', g.math('GREATER_THAN', g.math('ABSOLUTE', angle), 0.), true=mesh)


def _sweep_single(g, profile, path, scale=1., cap=True, twist=0., end_scale=1.):
    """Use native curve frames; add tilt and scale along each path spline."""
    factor = g.create_node_output('GeometryNodeSplineParameter', output='Factor')
    if not (isinstance(twist, (int, float)) and twist == 0):
        tilt = g.math(
            'ADD',
            g.create_node_output('GeometryNodeInputCurveTilt'),
            g.math('MULTIPLY', twist, factor),
        )
        path = g.create_node_output('GeometryNodeSetCurveTilt', {'Curve': path, 'Tilt': tilt})
    scaling = g.math(
        'MULTIPLY',
        scale,
        g.math('ADD', 1., g.math('MULTIPLY', g.math('SUBTRACT', end_scale, 1.), factor)),
    )
    return g.create_node_output(
        'GeometryNodeCurveToMesh',
        {'Curve': path, 'Profile Curve': profile, 'Scale': scaling, 'Fill Caps': cap},
    )


def _loft_single(g, sections, segments=1, samples=None, cap=True, weld_distance=.000001):
    """Use exact control-point correspondence when possible; otherwise arc-length samples."""
    steps = g.integer_math('MULTIPLY', g.integer_math('MAXIMUM', segments, 1), len(sections) - 1)
    same_count = None
    if samples is None:
        counts = [g.curve_point_count(s) for s in sections]
        low = high = counts[0]
        for count in counts[1:]:
            low = g.integer_math('MINIMUM', low, count)
            high = g.integer_math('MAXIMUM', high, count)
        same_count = g.math('LESS_THAN', g.math('SUBTRACT', high, low), .5)
        samples = g.switch('INT', same_count, false=g.integer_math('MAXIMUM', high, 64), true=high)
    def section(i, t, count):
        f = g.math('DIVIDE', i, count)
        p = [g.sample_curve_position(s, f) for s in sections]
        if same_count is not None:
            p = [g.switch(
                'VECTOR',
                same_count,
                false=arc,
                true=g.sample_point_position(s, i),
            ) for s, arc in zip(sections, p)]
        q = g.math('MULTIPLY', t, len(sections) - 1)
        low = g.math('MINIMUM', g.math('FLOOR', q), len(sections) - 2)
        frac = g.math('SUBTRACT', q, low)
        a = g.index_switch('VECTOR', low, p[:-1]) if len(p) > 2 else p[0]
        b = g.index_switch('VECTOR', low, p[1:]) if len(p) > 2 else p[1]
        return g.vector_math('ADD', a, g.vector_math('SCALE', g.vector_math('SUBTRACT', b, a), frac))
    return _build_contour_skin(g, samples, steps, section, cap, weld_distance)


def _requires_region_form(g, geometry):
    """Use the extended forming branch for mesh regions or multiple splines."""
    faces = g.domain_size(geometry, 'MESH', 'Face Count')
    splines = g.domain_size(geometry, 'CURVE', 'Spline Count')
    return g.boolean_math('OR', g.compare_integers(faces, 0, 'GREATER_THAN'),
                 g.compare_integers(splines, 1, 'GREATER_THAN'))


def _form_by_profile_mode(g, geometry, profile_mode, single, region):
    """Allow static specialization or runtime component-based dispatch."""
    if profile_mode == 'CONTOUR':
        return single(geometry)
    geometry = g.realize_instances(geometry)
    if profile_mode == 'REGION':
        return region(geometry)
    if profile_mode != 'AUTO':
        raise ValueError('profile_mode must be AUTO, CONTOUR or REGION')
    return g.switch('GEOMETRY', _requires_region_form(g, geometry),
                    false=single(geometry), true=region(geometry))


def _extrude_region(g, profile, height, twist, end_scale, segments, cap, weld_distance):
    """Extrude an entire filled region including every boundary and hole."""
    region = _as_filled_region(g, profile)
    def mapping(i, row, t):
        x, y, _ = g.separate_xyz(g.sample_point_position(region, i))
        s = g.math('ADD', 1., g.math('MULTIPLY', g.math('SUBTRACT', end_scale, 1.), t))
        p = g.rotate_vector(
            g.vector_math('SCALE', g.combine_xyz(x, y), s),
            (0., 0., 1.),
            g.math('MULTIPLY', twist, t),
        )
        return g.vector_math('ADD', p, g.combine_xyz(z=g.math('MULTIPLY', height, t)))
    mesh = _build_region_skin(g, region, segments, mapping, cap)
    mesh = g.flip_faces(mesh, g.math('LESS_THAN', height, 0.))
    return g.switch('GEOMETRY', g.math('GREATER_THAN', g.math('ABSOLUTE', height), 0.), true=mesh)


def _revolve_region(g, profile, angle, segments, cap, weld_distance):
    """Revolve a radial/axial region with holes and a topologically closed seam."""
    region = _as_filled_region(g, profile)
    angle = g.math('MAXIMUM', -math.tau, g.math('MINIMUM', angle, math.tau))
    periodic = g.math('GREATER_THAN', g.math('ABSOLUTE', angle), math.tau - .000001)
    def mapping(i, row, t):
        r, z, _ = g.separate_xyz(g.sample_point_position(region, i))
        a = g.math('MULTIPLY', angle, t)
        return g.combine_xyz(
            g.math('MULTIPLY', r, g.math('COSINE', a)),
            g.math('MULTIPLY', r, g.math('SINE', a)),
            z,
        )
    mesh = _build_region_skin(
        g,
        region,
        g.integer_math('MAXIMUM', segments, 3),
        mapping,
        cap,
        periodic=periodic,
        reverse=True,
    )
    # The revolution axis is the only geometric identification beyond the
    # index lattice. Merge axis vertices only; never weld unrelated walls.
    p = g.position_field()
    x, y, _ = g.separate_xyz(p)
    radial = g.vector_math('LENGTH', g.combine_xyz(x, y))
    axis = g.math('LESS_THAN', radial, 1.e-12)
    mesh = g.create_node_output(
        'GeometryNodeMergeByDistance',
        {'Geometry': mesh, 'Selection': axis, 'Distance': weld_distance},
    )
    fc = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    mesh = g.create_node_output(
        'GeometryNodeDeleteGeometry',
        {'Geometry': mesh, 'Selection': g.math('LESS_THAN', fc, 1.)},
        domain='EDGE',
        mode='EDGE_FACE',
    )
    mesh = g.flip_faces(mesh, g.math('LESS_THAN', angle, 0.))
    return g.switch('GEOMETRY', g.math('GREATER_THAN', g.math('ABSOLUTE', angle), 0.), true=mesh)


def revolve(context, profile, angle=math.tau, segments=64, cap=True, weld_distance=.000001, profile_mode='AUTO'):
    """Revolve a simple contour or multi-contour region."""
    g = Graph(context)
    out = _form_by_profile_mode(g, profile, profile_mode,
        lambda p: _revolve_single(g, p, angle, segments, cap, weld_distance),
        lambda p: _revolve_region(g, p, angle, segments, cap, weld_distance))
    return g.finalize_result(out)


def _build_swept_region(g, region, path, mapping, cap):
    """Cartesian product of directed profile boundary edges and path edges."""
    cyclic = g.create_node_output('GeometryNodeInputSplineCyclic')
    opened = g.boolean_math('NOT', cyclic)
    start = g.boolean_math(
        'AND',
        opened,
        g.create_node_output('GeometryNodeCurveEndpointSelection', {'Start Size': 1, 'End Size': 0}),
    )
    end = g.boolean_math(
        'AND',
        opened,
        g.create_node_output('GeometryNodeCurveEndpointSelection', {'Start Size': 0, 'End Size': 1}),
    )
    path_data = g.capture_attributes(
        path,
        'POINT',
        [('Path Index', 'INT', g.index_field()), ('Path Start', 'BOOLEAN', start), ('Path End', 'BOOLEAN', end)],
    )
    wire = g.create_node_output('GeometryNodeCurveToMesh', {'Curve': path_data.outputs['Geometry']})
    edge = g.create_node('GeometryNodeInputMeshEdgeVertices')
    a, b = edge.outputs['Vertex Index 1'], edge.outputs['Vertex Index 2']
    lo = g.integer_math('MINIMUM', a, b)
    hi = g.integer_math('MAXIMUM', a, b)
    # The evaluated wire's point order follows the spline order. A cyclic
    # closing edge connects the last point to the first, reversing its pair.
    closing = g.compare_integers(g.integer_math('SUBTRACT', hi, lo), 1, 'GREATER_THAN')
    source_a = g.switch('INT', closing, false=lo, true=hi)
    source_b = g.switch('INT', closing, false=hi, true=lo)
    pa = g.sample_index(wire, path_data.outputs['Path Index'], source_a, data_type='INT')
    pb = g.sample_index(wire, path_data.outputs['Path Index'], source_b, data_type='INT')
    edge_data = g.capture_attributes(
        wire,
        'EDGE',
        [('Path Edge Start', 'INT', pa), ('Path Edge End', 'INT', pb)],
    )
    edge_points = g.create_node_output(
        'GeometryNodeMeshToPoints',
        {'Mesh': edge_data.outputs['Geometry']},
        mode='EDGES',
    )
    quad = g.create_node_output('GeometryNodeMeshGrid', {'Vertices X': 2, 'Vertices Y': 2})
    quad_data = g.capture_attributes(quad, 'POINT', [('Quad Index', 'INT', g.index_field())])
    path_quads = g.realize_instances(
        g.create_node_output(
            'GeometryNodeInstanceOnPoints',
            {'Points': edge_points, 'Instance': quad_data.outputs['Geometry']},
        ),
    )
    qi = quad_data.outputs['Quad Index']
    column = g.integer_math('DIVIDE', qi, 2)
    row = g.switch('INT', g.compare_integers(g.integer_math('MODULO', qi, 2), 0),
                 false=edge_data.outputs['Path Edge End'], true=edge_data.outputs['Path Edge Start'])
    path_quad_data = g.capture_attributes(
        path_quads,
        'POINT',
        [('Profile Column', 'INT', column), ('Path Row', 'INT', row)],
    )
    profile_points, first, second = _directed_boundary_points(g, region)
    strips = g.realize_instances(
        g.create_node_output(
            'GeometryNodeInstanceOnPoints',
            {'Points': profile_points, 'Instance': path_quad_data.outputs['Geometry']},
        ),
    )
    vi = g.switch(
        'INT',
        g.compare_integers(path_quad_data.outputs['Profile Column'], 0),
        false=second,
        true=first,
    )
    sides = g.set_position(strips, g.combine_xyz(vi, path_quad_data.outputs['Path Row']))
    construction = sides
    if cap is not False:
        cap_data = g.capture_attributes(region, 'POINT', [('Cap Vertex', 'INT', g.index_field())])
        caps = []
        for sel, flip in ((path_data.outputs['Path Start'], True), (path_data.outputs['Path End'], False)):
            endpoints = g.create_node_output(
                'GeometryNodeMeshToPoints',
                {'Mesh': wire, 'Selection': sel},
                mode='VERTICES',
            )
            template = g.flip_faces(cap_data.outputs['Geometry']) if flip else cap_data.outputs['Geometry']
            inst = g.realize_instances(
                g.create_node_output(
                    'GeometryNodeInstanceOnPoints',
                    {'Points': endpoints, 'Instance': template},
                ),
            )
            caps.append(
                g.set_position(
                    inst,
                    g.combine_xyz(cap_data.outputs['Cap Vertex'], path_data.outputs['Path Index']),
                ),
            )
        construction = g.join_geometry(sides, g.switch('GEOMETRY', cap, true=g.join_geometry(*caps)))
    lattice = g.merge_by_distance(construction, .001)
    x, y, _ = g.separate_xyz(g.position_field())
    vi = g.create_node_output('FunctionNodeFloatToInt', {'Float': x}, rounding_mode='ROUND')
    pi = g.create_node_output('FunctionNodeFloatToInt', {'Float': y}, rounding_mode='ROUND')
    return g.set_position(lattice, mapping(vi, pi))


def _sweep_region(g, profile, path, scale, cap, twist, end_scale):
    """Follow the evaluated path frames for a filled profile, preserving holes."""
    region = _as_filled_region(g, profile)
    path = g.realize_instances(path)
    if not (isinstance(twist, (int, float)) and twist == 0):
        factor = g.create_node_output('GeometryNodeSplineParameter', output='Factor')
        tilt = g.math(
            'ADD',
            g.create_node_output('GeometryNodeInputCurveTilt'),
            g.math('MULTIPLY', twist, factor),
        )
        path = g.create_node_output('GeometryNodeSetCurveTilt', {'Curve': path, 'Tilt': tilt})
    path = g.create_node_output('GeometryNodeResampleCurve', {'Curve': path, 'Mode': 'Evaluated'})
    def mapping(i, k):
        x, y, _ = g.separate_xyz(g.sample_point_position(region, i))
        p = g.sample_point_position(path, k)
        normal = g.sample_index(path, g.create_node_output('GeometryNodeInputNormal'), k)
        tangent = g.sample_index(path, g.create_node_output('GeometryNodeInputTangent'), k)
        other = g.vector_math('CROSS_PRODUCT', tangent, normal)
        t = g.sample_index(
            path,
            g.create_node_output('GeometryNodeSplineParameter', output='Factor'),
            k,
            data_type='FLOAT',
        )
        s = g.math(
            'MULTIPLY',
            scale,
            g.math('ADD', 1., g.math('MULTIPLY', g.math('SUBTRACT', end_scale, 1.), t)),
        )
        delta = g.vector_math('ADD', g.vector_math('SCALE', normal, x), g.vector_math('SCALE', other, y))
        return g.vector_math('ADD', p, g.vector_math('SCALE', delta, s))
    return _build_swept_region(g, region, path, mapping, cap)


def sweep(context, profile, path, scale=1., cap=True, twist=0., end_scale=1., profile_mode='AUTO'):
    """Sweep simple contours or filled multi-contour regions along curve paths."""
    g = Graph(context)
    out = _form_by_profile_mode(g, profile, profile_mode,
        lambda p: _sweep_single(g, p, path, scale, cap, twist, end_scale),
        lambda p: _sweep_region(g, p, path, scale, cap, twist, end_scale))
    return g.finalize_result(out)


def _all_match(g, geometry, predicate, domain):
    """Reduce a field of Boolean mismatch flags to a uniform validity value."""
    n = g.create_node(
        'GeometryNodeAttributeStatistic',
        {'Geometry': geometry, 'Attribute': predicate},
        data_type='FLOAT',
        domain=domain,
    )
    return g.math('LESS_THAN', n.outputs['Sum'], .5)


def _mesh_correspondence(g, sections):
    """Check that section meshes share indexed topology, not just vertex count."""
    base = sections[0]
    valid = True
    edge = g.create_node('GeometryNodeInputMeshEdgeVertices')
    a, b = edge.outputs['Vertex Index 1'], edge.outputs['Vertex Index 2']
    for s in sections[1:]:
        for domain in ('Point Count', 'Edge Count', 'Face Count'):
            valid = g.boolean_math(
                'AND',
                valid,
                g.compare_integers(g.domain_size(base, 'MESH', domain), g.domain_size(s, 'MESH', domain)),
            )
        aa = g.sample_index(s, a, g.index_field(), data_type='INT', domain='EDGE')
        bb = g.sample_index(s, b, g.index_field(), data_type='INT', domain='EDGE')
        same = g.boolean_math('OR', g.boolean_math(
            'AND',
            g.compare_integers(a, aa),
            g.compare_integers(b, bb),
        ),
                        g.boolean_math('AND', g.compare_integers(a, bb), g.compare_integers(b, aa)))
        valid = g.boolean_math('AND', valid, _all_match(g, base, g.boolean_math('NOT', same), 'EDGE'))
    return valid


def _interpolated_section(g, sections, index, t):
    """Interpolate positions between successive topology-corresponding sections."""
    p = [g.sample_point_position(s, index) for s in sections]
    q = g.math('MULTIPLY', t, len(sections) - 1)
    low = g.math('MINIMUM', g.math('FLOOR', q), len(sections) - 2)
    frac = g.math('SUBTRACT', q, low)
    a = g.index_switch('VECTOR', low, p[:-1]) if len(p) > 2 else p[0]
    b = g.index_switch('VECTOR', low, p[1:]) if len(p) > 2 else p[1]
    return g.vector_math('ADD', a, g.vector_math('SCALE', g.vector_math('SUBTRACT', b, a), frac))


def _loft_region_mesh(g, sections, segments, cap):
    """Loft mesh regions with explicit shared vertex/edge topology."""
    meshes = [g.create_node_output(
        'GeometryNodeSeparateComponents',
        {'Geometry': s},
        output='Mesh',
    ) for s in sections]
    base = meshes[0]
    valid = _mesh_correspondence(g, meshes)
    steps = g.integer_math('MULTIPLY', g.integer_math('MAXIMUM', segments, 1), len(sections) - 1)
    mesh = _build_region_skin(g, base, steps, lambda i, row, t: _interpolated_section(g, meshes, i, t), cap)
    return g.switch('GEOMETRY', valid, true=mesh)


def _loft_region_curves(g, sections, segments, samples, cap):
    """Loft ordered corresponding closed contours; derive a cap from section zero."""
    curves = [g.create_node_output(
        'GeometryNodeSeparateComponents',
        {'Geometry': s},
        output='Curve',
    ) for s in sections]
    base = curves[0]
    valid = True
    same_counts = True
    count = g.create_node_output('GeometryNodeSplineLength', output='Point Count')
    high = 3
    for c in curves:
        valid = g.boolean_math(
            'AND',
            valid,
            g.compare_integers(
                g.domain_size(base, 'CURVE', 'Spline Count'),
                g.domain_size(c, 'CURVE', 'Spline Count'),
            ),
        )
        cyclic = g.create_node_output('GeometryNodeInputSplineCyclic')
        valid = g.boolean_math('AND', valid, _all_match(g, c, g.boolean_math('NOT', cyclic), 'CURVE'))
        max_count = g.create_node_output(
            'GeometryNodeAttributeStatistic',
            {'Geometry': c, 'Attribute': count},
            output='Max',
            data_type='FLOAT',
            domain='CURVE',
        )
        maximum = g.create_node_output('FunctionNodeFloatToInt', {'Float': max_count}, rounding_mode='ROUND')
        high = g.integer_math('MAXIMUM', high, maximum)
        if c is not base:
            same = g.compare_integers(
                count,
                g.sample_index(c, count, g.index_field(), data_type='INT', domain='CURVE'),
            )
            same_counts = g.boolean_math(
                'AND',
                same_counts,
                _all_match(g, base, g.boolean_math('NOT', same), 'CURVE'),
            )
    # Resample each corresponding spline to the same resolution when necessary.
    prepared = []
    n = g.integer_math('MAXIMUM', samples, 3) if samples is not None else g.integer_math('MAXIMUM', high, 64)
    for c in curves:
        resampled = g.create_node_output(
            'GeometryNodeResampleCurve',
            {'Curve': c, 'Mode': 'Count', 'Count': n},
        )
        prepared.append(
            resampled if samples is not None else g.switch('GEOMETRY', same_counts, false=resampled, true=c),
        )
    wires = [g.create_node_output('GeometryNodeCurveToMesh', {'Curve': c}) for c in prepared]
    x, y, _ = g.separate_xyz(g.position_field())
    flat_curve = g.set_position(prepared[0], g.combine_xyz(x, y))
    flat_wire = g.create_node_output('GeometryNodeCurveToMesh', {'Curve': flat_curve})
    region = _fill_contours(g, flat_curve)
    # Fill may reorder its vertices. Recover their correspondence against the
    # first section's original XY points instead of assuming triangulation order.
    valid = g.boolean_math(
        'AND',
        valid,
        g.compare_integers(
            g.domain_size(region, 'MESH', 'Point Count'),
            g.domain_size(flat_wire, 'MESH', 'Point Count'),
        ),
    )
    def mapping(i, row, t):
        p = g.sample_point_position(region, i)
        source = g.create_node_output(
            'GeometryNodeSampleNearest',
            {'Geometry': flat_wire, 'Sample Position': p},
            domain='POINT',
        )
        return _interpolated_section(g, wires, source, t)
    steps = g.integer_math('MULTIPLY', g.integer_math('MAXIMUM', segments, 1), len(sections) - 1)
    mesh = _build_region_skin(g, region, steps, mapping, cap)
    return g.switch('GEOMETRY', valid, true=mesh)


def loft(context, sections, segments=1, samples=None, cap=True, weld_distance=.000001, profile_mode='AUTO'):
    """Loft simple contours or topology-corresponding multi-contour sections."""
    if len(sections) < 2:
        raise ValueError('loft requires at least two sections')
    g = Graph(context)
    if profile_mode == 'CONTOUR':
        result = _loft_single(g, sections, segments, samples, cap, weld_distance)
        return g.finalize_result(result)
    if profile_mode not in ('AUTO', 'REGION'):
        raise ValueError('profile_mode must be AUTO, CONTOUR or REGION')
    sections = [g.realize_instances(s) for s in sections]
    has_mesh = [g.compare_integers(
        g.domain_size(s, 'MESH', 'Face Count'),
        0,
        'GREATER_THAN',
    ) for s in sections]
    has_curve = [g.compare_integers(
        g.domain_size(s, 'CURVE', 'Spline Count'),
        0,
        'GREATER_THAN',
    ) for s in sections]
    all_mesh = True
    all_curve = True
    multi = False
    for s, hm, hc in zip(sections, has_mesh, has_curve):
        all_mesh = g.boolean_math('AND', all_mesh, g.boolean_math('AND', hm, g.boolean_math('NOT', hc)))
        all_curve = g.boolean_math('AND', all_curve, g.boolean_math('AND', hc, g.boolean_math('NOT', hm)))
        multi = g.boolean_math('OR', multi, _requires_region_form(g, s))
    region = _loft_region_mesh(g, sections, segments, cap)
    curves = _loft_region_curves(g, sections, segments, samples, cap)
    result = g.switch('GEOMETRY', all_mesh, false=g.switch('GEOMETRY', all_curve, true=curves), true=region)
    if profile_mode == 'AUTO':
        result = g.switch(
            'GEOMETRY',
            multi,
            false=_loft_single(g, sections, segments, samples, cap, weld_distance),
            true=result,
        )
    return g.finalize_result(result)
