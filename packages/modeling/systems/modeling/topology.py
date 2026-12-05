"""Shared topology builders for contour skins and filled-region boundaries."""


def _orient_xy_counterclockwise(g, profile):
    """Reverse a closed XY poly spline if its signed area is negative."""
    index = g.index_field()
    next_index = g.integer_math(
        'MODULO',
        g.integer_math('ADD', index, 1),
        g.integer_math('MAXIMUM', g.curve_point_count(profile), 1),
    )
    point = g.position_field()
    next_point = g.sample_point_position(profile, next_index)
    _, _, cross_z = g.separate_xyz(g.vector_math('CROSS_PRODUCT', point, next_point))
    signed_area = g.create_node_output(
        'GeometryNodeAttributeStatistic',
        {'Geometry': profile, 'Attribute': cross_z},
        output='Sum', data_type='FLOAT', domain='POINT',
    )
    clockwise = g.math('LESS_THAN', signed_area, 0.)
    return g.create_node_output(
        'GeometryNodeReverseCurve', {'Curve': profile, 'Selection': clockwise}
    )


def _build_contour_skin(g, count, steps, section_position, cap, weld_distance, *, reverse=False, reverse_condition=None, close_ends=True):
    """Build a quad strip from a dynamic ring grid; weld seams and optional ngon caps.

    Grid ordering is column-major (Y fastest). The seam column samples point zero.
    Each cap uses the same point field as the corresponding side boundary.
    """
    count = g.integer_math('MAXIMUM', count, 3)
    steps = g.integer_math('MAXIMUM', steps, 1)
    rows = g.integer_math('ADD', steps, 1)
    grid = g.create_node_output(
        'GeometryNodeMeshGrid',
        {'Vertices X': g.integer_math('ADD', count, 1), 'Vertices Y': rows},
    )
    i = g.index_field()
    u = g.integer_math('MODULO', g.integer_math('DIVIDE', i, rows), count)
    v = g.math('DIVIDE', g.integer_math('MODULO', i, rows), steps)
    sides = g.set_position(grid, section_position(u, v, count))
    if reverse:
        sides = g.flip_faces(sides)
    # Skip cap construction entirely when a compile-time condition excludes it.
    def constant_false(value):
        return isinstance(value, (bool, int, float)) and not value
    construction = sides
    if not constant_false(cap) and not constant_false(close_ends):
        c0 = g.set_position(g.mesh_circle(count, 'NGON'), section_position(g.index_field(), 0., count))
        c1 = g.set_position(g.mesh_circle(count, 'NGON'), section_position(g.index_field(), 1., count))
        if reverse:
            c1 = g.flip_faces(c1)
        else:
            c0 = g.flip_faces(c0)
        caps = g.join_geometry(c0, c1)
        if close_ends is not True:
            caps = g.switch('GEOMETRY', close_ends, true=caps)
        caps = g.switch('GEOMETRY', cap, true=caps)
        construction = g.join_geometry(sides, caps)
    # Blender's spatial weld needs a tolerance at least comparable to float32
    # coordinate precision; even identical large-coordinate vertices may be missed otherwise.
    box = g.create_node('GeometryNodeBoundBox', {'Geometry': construction})
    magnitude = g.math(
        'MAXIMUM',
        g.vector_math('LENGTH', box.outputs['Min']),
        g.vector_math('LENGTH', box.outputs['Max']),
    )
    tolerance = g.math('MAXIMUM', weld_distance, g.math('MULTIPLY', magnitude, 2.4e-7))
    result = g.merge_by_distance(construction, tolerance)
    # Collapsed faces on a revolution axis may leave a construction edge with no faces.
    face_count = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    result = g.create_node_output(
        'GeometryNodeDeleteGeometry',
        {'Geometry': result, 'Selection': g.math('LESS_THAN', face_count, 1.)},
        domain='EDGE',
        mode='EDGE_FACE',
    )
    if reverse_condition is not None:
        result = g.flip_faces(result, reverse_condition)
    return result


def _build_region_skin(g, region, steps, mapping, cap=True, *, periodic=False, reverse=False):
    """Build side quads on an exact vertex-index/section-index lattice.

    Each directed boundary edge produces one strip. Cap topology uses the
    original filled faces. Join and weld in the integer lattice before
    mapping to 3D, so holes and close but distinct features stay separate.
    """
    steps = g.integer_math('MAXIMUM', steps, 1)
    rows = g.integer_math('ADD', steps, 1)
    points, start, end = _directed_boundary_points(g, region)
    grid = g.create_node_output('GeometryNodeMeshGrid', {'Vertices X': 2, 'Vertices Y': rows})
    grid_attr = g.capture_attributes(grid, 'POINT', [('Strip Index', 'INT', g.index_field())])
    strips = g.realize_instances(g.create_node_output('GeometryNodeInstanceOnPoints', {'Points': points,
                      'Instance': grid_attr.outputs['Geometry']}))
    i = grid_attr.outputs['Strip Index']
    row = g.integer_math('MODULO', i, rows)
    column = g.integer_math('DIVIDE', i, rows)
    vertex = g.switch('INT', g.compare_integers(column, 0), false=end, true=start)
    # A periodic sweep connects the last row to the first in parameter space.
    seam = g.switch('INT', g.boolean_math('AND', periodic, g.compare_integers(row, steps)), false=row, true=0)
    sides = g.set_position(strips, g.combine_xyz(vertex, seam))
    if reverse:
        sides = g.flip_faces(sides)
    construction = sides
    if cap is not False and periodic is not True:
        a = g.set_position(region, g.combine_xyz(g.index_field(), 0))
        b = g.set_position(region, g.combine_xyz(g.index_field(), steps))
        caps = g.join_geometry(a, g.flip_faces(b)) if reverse else g.join_geometry(g.flip_faces(a), b)
        caps = g.switch('GEOMETRY', g.boolean_math('AND', cap, g.boolean_math('NOT', periodic)), true=caps)
        construction = g.join_geometry(sides, caps)
    lattice = g.merge_by_distance(construction, .001)
    x, y, _ = g.separate_xyz(g.position_field())
    vi = g.create_node_output('FunctionNodeFloatToInt', {'Float': x}, rounding_mode='ROUND')
    si = g.create_node_output('FunctionNodeFloatToInt', {'Float': y}, rounding_mode='ROUND')
    t = g.math('DIVIDE', si, steps)
    return g.set_position(lattice, mapping(vi, si, t))


def _directed_boundary_points(g, region):
    """Boundary edge points carrying the two directed mesh vertex indices."""
    fc = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    corner = g.create_node_output(
        'GeometryNodeCornersOfEdge',
        {'Edge Index': g.index_field(), 'Sort Index': 0},
        output='Corner Index',
    )
    nxt = g.create_node_output('GeometryNodeOffsetCornerInFace', {'Corner Index': corner, 'Offset': 1})
    start = g.create_node_output('GeometryNodeVertexOfCorner', {'Corner Index': corner})
    end = g.create_node_output('GeometryNodeVertexOfCorner', {'Corner Index': nxt})
    saved = g.capture_attributes(
        region,
        'EDGE',
        [('Profile Start', 'INT', start), ('Profile End', 'INT', end)],
    )
    points = g.create_node_output(
        'GeometryNodeMeshToPoints',
        {'Mesh': saved.outputs['Geometry'], 'Selection': g.compare_integers(fc, 1)},
        mode='EDGES',
    )
    return points, saved.outputs['Profile Start'], saved.outputs['Profile End']


def _index_coordinates(g, index):
    """Encode original point identity in an integer lattice, not spatial proximity."""
    return g.combine_xyz(g.integer_math('MODULO', index, 4096),
                         g.integer_math('DIVIDE', index, 4096))


def _index_from_coordinates(g):
    x, y, _ = g.separate_xyz(g.position_field())
    x, y = (g.create_node_output('FunctionNodeFloatToInt', {'Float': value},
                                 rounding_mode='ROUND') for value in (x, y))
    return g.integer_math('ADD', x, g.integer_math('MULTIPLY', y, 4096))
