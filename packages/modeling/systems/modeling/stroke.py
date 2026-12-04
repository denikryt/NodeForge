"""Buffered planar paths with explicit corner and endpoint policies."""
import math

from .graph import Graph
from .profiles import _fill_contours, _region_boundary


def _neighbor(g, offset):
    return g.create_node('GeometryNodeOffsetPointInCurve',
                         {'Point Index': g.index_field(), 'Offset': offset})


def _path_points(g, path):
    """Use evaluated points, flatten to XY and discard consecutive duplicates."""
    curve = g.create_node_output('GeometryNodeResampleCurve',
                                 {'Curve': g.realize_instances(path), 'Mode': 'Evaluated'})
    x, y, _ = g.separate_xyz(g.position_field())
    curve = g.set_position(curve, g.combine_xyz(x, y))
    previous = _neighbor(g, -1)
    previous_position = g.sample_point_position(curve, previous.outputs['Point Index'])
    repeated = g.math('LESS_THAN',
                      g.vector_math('DISTANCE', g.position_field(), previous_position), 1e-12)
    curve = g.create_node_output('GeometryNodeDeleteGeometry',
        {'Geometry': curve, 'Selection': g.boolean_math('AND', previous.outputs['Is Valid Offset'], repeated)},
        domain='POINT')
    previous, following = _neighbor(g, -1), _neighbor(g, 1)
    p = g.position_field()
    incoming = g.vector_math('SUBTRACT', p, g.sample_point_position(curve, previous.outputs['Point Index']))
    next_position = g.sample_point_position(curve, following.outputs['Point Index'])
    outgoing = g.vector_math('SUBTRACT', next_position, p)
    after_next = _neighbor(g, 2)
    data = g.capture_attributes(curve, 'POINT', [
        ('Incoming', 'VECTOR', incoming), ('Outgoing', 'VECTOR', outgoing),
        ('Next Position', 'VECTOR', next_position),
        ('Has Previous', 'BOOLEAN', previous.outputs['Is Valid Offset']),
        ('Has Next', 'BOOLEAN', following.outputs['Is Valid Offset']),
        ('Has After Next', 'BOOLEAN', after_next.outputs['Is Valid Offset']),
    ])
    points = g.create_node_output('GeometryNodeCurveToPoints',
                                  {'Curve': data.outputs['Geometry']}, mode='EVALUATED')
    return points, data.outputs


def _piece_contours(g, points, selection, count, position):
    """One variable-size closed polygon per selected point, sorted by local index."""
    source = g.capture_attributes(points, 'POINT', [('Piece ID', 'INT', g.index_field())])
    copies = g.create_node('GeometryNodeDuplicateElements',
        {'Geometry': source.outputs['Geometry'], 'Selection': selection, 'Amount': count},
        domain='POINT')
    index = copies.outputs['Duplicate Index']
    placed = g.set_position(copies.outputs['Geometry'], position(index))
    curves = g.create_node_output('GeometryNodePointsToCurves',
        {'Points': placed, 'Curve Group ID': source.outputs['Piece ID'], 'Weight': index})
    return g.create_node_output('GeometryNodeSetSplineCyclic', {'Curve': curves, 'Cyclic': True})


def _round_pieces(g, points, selection, start, end, angle, segments, interior_offset):
    """Counterclockwise sectors with exact radial endpoints and angular resolution."""
    steps_float = g.math('CEIL', g.math('MULTIPLY', g.math('DIVIDE', angle, math.tau), segments))
    steps = g.integer_math('MAXIMUM', 1, g.create_node_output('FunctionNodeFloatToInt',
                                  {'Float': steps_float}, rounding_mode='ROUND'))
    # A sector consists of the center followed by steps+1 arc points.
    count = g.integer_math('ADD', steps, 2)

    def position(index):
        arc_index = g.integer_math('SUBTRACT', index, 1)
        fraction = g.math('DIVIDE', arc_index, steps)
        radial = g.rotate_vector(start, (0., 0., 1.), g.math('MULTIPLY', angle, fraction))
        radial = g.switch('VECTOR', g.compare_integers(arc_index, 0), false=radial, true=start)
        radial = g.switch('VECTOR', g.compare_integers(arc_index, steps), false=radial, true=end)
        radial = g.switch('VECTOR', g.compare_integers(index, 0), false=radial, true=interior_offset)
        return g.vector_math('ADD', g.position_field(), radial)

    return _piece_contours(g, points, selection, count, position)


def stroke(context, path, width=.5, join='ROUND', cap='ROUND', segments=32, miter_limit=4.):
    """Union of segment strips, exterior corner wedges and endpoint caps."""
    if join not in ('ROUND', 'BEVEL', 'MITER'):
        raise ValueError('join must be ROUND, BEVEL or MITER')
    if cap not in ('ROUND', 'BUTT', 'SQUARE'):
        raise ValueError('cap must be ROUND, BUTT or SQUARE')
    g = Graph(context)
    if isinstance(width, (int, float)) and width <= 0:
        return g.finalize_result(g.join_geometry())
    radius = g.math('MULTIPLY', width, .5)
    points, fields = _path_points(g, path)
    previous, following = fields['Has Previous'], fields['Has Next']
    u = g.vector_math('NORMALIZE', fields['Incoming'])
    v = g.vector_math('NORMALIZE', fields['Outgoing'])
    n0 = g.vector_math('CROSS_PRODUCT', (0., 0., 1.), u)
    n1 = g.vector_math('CROSS_PRODUCT', (0., 0., 1.), v)
    p = g.position_field()
    q = fields['Next Position']
    offset = g.vector_math('SCALE', n1, radius)
    if cap == 'SQUARE':
        extension = g.vector_math('SCALE', v, radius)
        p = g.switch('VECTOR', previous, false=g.vector_math('SUBTRACT', p, extension), true=p)
        q = g.switch('VECTOR', fields['Has After Next'], false=g.vector_math('ADD', q, extension), true=q)
    corners = [
        g.vector_math('SUBTRACT', p, offset), g.vector_math('SUBTRACT', q, offset),
        g.vector_math('ADD', q, offset), g.vector_math('ADD', p, offset),
    ]
    strips = _piece_contours(g, points, following, 4,
                            lambda i: g.index_switch('VECTOR', i, corners))

    _, _, cross = g.separate_xyz(g.vector_math('CROSS_PRODUCT', u, v))
    dot = g.vector_math('DOT_PRODUCT', u, v)
    turn = g.math('GREATER_THAN', g.math('ABSOLUTE', cross), 1e-6)
    reversal = g.math('LESS_THAN', dot, -.999999)
    left = g.boolean_math('NOT', g.math('LESS_THAN', cross, 0.))
    # Exterior wedge traversed counterclockwise, for either turn direction.
    start = g.vector_math('SCALE', g.switch('VECTOR', left, false=n1,
                                  true=g.vector_math('SCALE', n0, -1.)), radius)
    end = g.vector_math('SCALE', g.switch('VECTOR', left, false=n0,
                                true=g.vector_math('SCALE', n1, -1.)), radius)
    interior = g.boolean_math('AND', previous, following)
    # Overlap each wedge with its adjacent strips rather than relying on
    # coincident floating-point radial edges. The added area is wholly inside
    # the strips and does not change the exterior stroke outline.
    incoming_length = g.vector_math('LENGTH', fields['Incoming'])
    outgoing_length = g.vector_math('LENGTH', fields['Outgoing'])
    inset = g.math('MULTIPLY', .25, g.math('MINIMUM', radius,
        g.math('MINIMUM', incoming_length, outgoing_length)))
    interior_offset = g.vector_math('SCALE',
        g.vector_math('NORMALIZE', g.vector_math('SUBTRACT', v, u)), inset)
    center = g.vector_math('ADD', g.position_field(), interior_offset)
    pieces = [strips]
    if join == 'ROUND':
        resolution = g.integer_math('MAXIMUM', 8, segments)
        angle = g.math('ARCTAN2', g.math('ABSOLUTE', cross), dot)
        selected = g.boolean_math('AND', interior, g.boolean_math('OR', turn, reversal))
        pieces.append(_round_pieces(g, points, selected, start, end, angle, resolution, interior_offset))
    else:
        selected = g.boolean_math('AND', interior, turn)
        a = g.vector_math('ADD', g.position_field(), start)
        b = g.vector_math('ADD', g.position_field(), end)
        if join == 'MITER':
            combined = g.vector_math('ADD', start, end)
            ratio = g.math('DIVIDE', g.math('MULTIPLY', 2., radius), g.vector_math('LENGTH', combined))
            miter = g.vector_math('ADD', g.position_field(),
                       g.vector_math('SCALE', g.vector_math('NORMALIZE', combined),
                                     g.math('MULTIPLY', radius, ratio)))
            limited = g.boolean_math('OR', reversal,
                g.math('GREATER_THAN', ratio, g.math('MAXIMUM', miter_limit, 1.)))
            # A limited or nearly reversed corner uses the bevel triangle, not
            # a radially clamped miter that would change the requested width.
            count = g.switch('INT', limited, false=4, true=3)
            middle = g.switch('VECTOR', limited, false=miter, true=b)
            vertices = [center, a, middle, b]
        else:
            count = 3
            vertices = [center, a, b]
        pieces.append(_piece_contours(g, points, selected, count,
                                      lambda i: g.index_switch('VECTOR', i, vertices)))

    if cap == 'ROUND':
        start_cap = g.boolean_math('AND', following, g.boolean_math('NOT', previous))
        end_cap = g.boolean_math('AND', previous, g.boolean_math('NOT', following))
        end_normal = g.switch('VECTOR', start_cap, false=g.vector_math('SCALE', n0, -1.), true=n1)
        radial = g.vector_math('SCALE', end_normal, radius)
        cap_inset = g.math('MULTIPLY', .25, g.math('MINIMUM', radius,
            g.switch('FLOAT', start_cap, false=incoming_length, true=outgoing_length)))
        cap_interior = g.vector_math('SCALE',
            g.switch('VECTOR', start_cap, false=g.vector_math('SCALE', u, -1.), true=v), cap_inset)
        pieces.append(_round_pieces(g, points, g.boolean_math('OR', start_cap, end_cap),
            radial, g.vector_math('SCALE', radial, -1.), math.pi,
            g.integer_math('MAXIMUM', 8, segments), cap_interior))

    # Non-zero winding produces the union (not XOR) of every positive piece.
    # Refill only the exterior/interior boundaries to discard internal seams.
    overlay = _fill_contours(g, g.join_geometry(*pieces), 'NON_ZERO', cleanup_slivers=False)
    result = _fill_contours(g, _region_boundary(g, overlay))
    return g.finalize_result(g.switch('GEOMETRY', g.math('GREATER_THAN', width, 0.), true=result))
