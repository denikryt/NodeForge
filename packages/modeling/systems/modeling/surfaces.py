"""Surface construction from evaluated spatial curves."""
from .graph import Graph
from .solids import _is_regular_surface
from .topology import _index_coordinates, _index_from_coordinates
from .transforms import _orientation_rotation, _rotate_vector_by_rotation


def _mix(g, start, end, factor):
    """Interpolate vectors with a uniform scalar parameter."""
    return g.create_node_output(
        'ShaderNodeMix',
        {'Factor': factor, 'A': start, 'B': end},
        output='Result',
        data_type='VECTOR',
        factor_mode='UNIFORM',
    )


def surface_from_boundaries(context, bottom, top, left, right,
                            count_u=32, count_v=32, tolerance=0.00001):
    """Build an open Coons patch using four consistently directed boundaries."""
    g = Graph(context)
    bottom, top, left, right = (
        g.realize_instances(curve) for curve in (bottom, top, left, right)
    )
    curves = (bottom, top, left, right)

    # Require a single noncyclic, nonzero-length spline on each input.
    valid = True
    cyclic = g.create_node_output('GeometryNodeInputSplineCyclic')
    for curve in curves:
        single = g.compare_integers(g.domain_size(curve, 'CURVE', 'Spline Count'), 1)
        opened = g.boolean_math(
            'NOT', g.sample_index(curve, cyclic, 0, data_type='BOOLEAN', domain='CURVE'),
        )
        length = g.create_node_output('GeometryNodeCurveLength', {'Curve': curve})
        nonzero = g.math('GREATER_THAN', length, 0.0)
        valid = g.boolean_math('AND', valid, g.boolean_math('AND', single, opened))
        valid = g.boolean_math('AND', valid, nonzero)

    # Corner names refer to their (u, v) coordinates in the parameter domain.
    p00, p10 = (g.sample_curve_position(bottom, t) for t in (0.0, 1.0))
    p01, p11 = (g.sample_curve_position(top, t) for t in (0.0, 1.0))
    tolerance = g.math('MAXIMUM', tolerance, 0.0)
    for curve, start, end in ((left, p00, p01), (right, p10, p11)):
        for factor, corner in ((0.0, start), (1.0, end)):
            endpoint = g.sample_curve_position(curve, factor)
            distance = g.vector_math('DISTANCE', endpoint, corner)
            compatible = g.boolean_math('NOT', g.math('GREATER_THAN', distance, tolerance))
            valid = g.boolean_math('AND', valid, compatible)

    # The grid's initial XY coordinates are centered on zero; offset into [0, 1].
    grid = g.create_node_output(
        'GeometryNodeMeshGrid',
        {'Size X': 1.0, 'Size Y': 1.0,
         'Vertices X': g.integer_math('MAXIMUM', count_u, 2),
         'Vertices Y': g.integer_math('MAXIMUM', count_v, 2)},
    )
    x, y, _ = g.separate_xyz(g.position_field())
    u, v = g.math('ADD', x, 0.5), g.math('ADD', y, 0.5)

    # Blend the two pairs of opposing curves, then subtract the bilinear
    # corner patch counted by both blends. Use residuals for the side curves.
    across = _mix(g, g.sample_curve_position(bottom, u),
                 g.sample_curve_position(top, u), v)
    left_residual = g.vector_math(
        'SUBTRACT', g.sample_curve_position(left, v), _mix(g, p00, p01, v),
    )
    right_residual = g.vector_math(
        'SUBTRACT', g.sample_curve_position(right, v), _mix(g, p10, p11, v),
    )
    position = g.vector_math('ADD', across, _mix(g, left_residual, right_residual, u))
    surface = g.set_position(grid, position)
    return g.finalize_result(g.switch('GEOMETRY', valid, true=surface))


def _edge_direction(g):
    """Return the directed endpoints of a boundary edge from its incident face."""
    corner = g.create_node_output(
        'GeometryNodeCornersOfEdge', {'Edge Index': g.index_field(), 'Sort Index': 0},
        output='Corner Index',
    )
    following = g.create_node_output(
        'GeometryNodeOffsetCornerInFace', {'Corner Index': corner, 'Offset': 1},
    )
    return tuple(g.create_node_output('GeometryNodeVertexOfCorner', {'Corner Index': c})
                 for c in (corner, following))


def _statistic(g, geometry, field, domain, output='Max'):
    """Reduce a topology field to a uniform validation value."""
    return g.create_node_output(
        'GeometryNodeAttributeStatistic', {'Geometry': geometry, 'Attribute': field},
        domain=domain, data_type='FLOAT', output=output,
    )


def _nearest(g, geometry):
    """Find the nearest input point at the current evaluation position."""
    return g.create_node_output(
        'GeometryNodeSampleNearest', {'Geometry': geometry, 'Sample Position': g.position_field()},
        domain='POINT',
    )


def cap(context, geometry, origin=(0., 0., 0.), normal=(0., 0., 1.),
        selection=True, tolerance=0.00001):
    """Fill a planar set of boundary loops and stitch by source vertex identity."""
    g = Graph(context)
    if selection is False:
        return g.finalize_result(geometry)

    components = g.create_node('GeometryNodeSeparateComponents',
                               {'Geometry': g.realize_instances(geometry)})
    source = components.outputs['Mesh']
    normal_length = g.vector_math('LENGTH', normal)
    unit_normal = g.vector_math('NORMALIZE', normal)
    tolerance = g.math('MAXIMUM', tolerance, 0.)
    edge = g.create_node('GeometryNodeInputMeshEdgeVertices')
    face_count = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    selected = g.boolean_math('AND', selection, g.compare_integers(face_count, 1))
    for name in ('Position 1', 'Position 2'):
        delta = g.vector_math('SUBTRACT', edge.outputs[name], origin)
        distance = g.math('ABSOLUTE', g.vector_math('DOT_PRODUCT', delta, unit_normal))
        selected = g.boolean_math('AND', selected,
            g.boolean_math('NOT', g.math('GREATER_THAN', distance, tolerance)))

    # Preserve source identities and directed boundary edges before projection.
    saved = g.capture_attributes(source, 'POINT', [('Source Vertex', 'INT', g.index_field())])
    indexed = saved.outputs['Geometry']
    source_id = saved.outputs['Source Vertex']
    start, end = _edge_direction(g)
    directed = g.capture_attributes(indexed, 'EDGE',
                                    [('Start', 'INT', start), ('End', 'INT', end)])
    edge_points = g.create_node_output(
        'GeometryNodeMeshToPoints',
        {'Mesh': directed.outputs['Geometry'], 'Selection': selected}, mode='EDGES',
    )
    curves = g.create_node_output('GeometryNodeMeshToCurve',
                                  {'Mesh': indexed, 'Selection': selected}, mode='EDGES')

    rotation = _orientation_rotation(g, normal, (0., 1., 0.), 0., 'Z', 'Y')
    inverse = g.create_node_output('FunctionNodeInvertRotation', {'Rotation': rotation})
    relative = g.vector_math('SUBTRACT', g.position_field(), origin)
    x, y, _ = g.separate_xyz(_rotate_vector_by_rotation(g, relative, inverse))
    plane_position = g.combine_xyz(x, y)
    curves = g.set_position(curves, plane_position)
    edge_points = g.set_position(edge_points, plane_position)

    # Closed, simple nonintersecting loops are the supported input. Reject
    # partial selections rather than silently capping an arbitrary subset.
    cyclic = g.create_node_output('GeometryNodeInputSplineCyclic')
    open_curve = _statistic(g, curves, g.boolean_math('NOT', cyclic), 'CURVE')
    wire = g.create_node_output('GeometryNodeCurveToMesh', {'Curve': curves})
    degree = g.create_node_output('GeometryNodeInputMeshVertexNeighbors', output='Vertex Count')
    good_degree = g.math('LESS_THAN', _statistic(
        g, wire, g.compare_integers(degree, 2, 'NOT_EQUAL'), 'POINT'), 0.5)
    valid = g.boolean_math('AND', g.math('GREATER_THAN', normal_length, 1e-8),
                           g.math('LESS_THAN', open_curve, 0.5))
    valid = g.boolean_math('AND', valid, good_degree)
    valid = g.boolean_math('AND', valid, _is_regular_surface(g, source))
    edge_total = g.domain_size(edge_points, 'POINTCLOUD', 'Point Count')
    valid = g.boolean_math('AND', valid, g.compare_integers(edge_total, 0, 'GREATER_THAN'))

    patch = g.create_node_output('GeometryNodeFillCurve',
        {'Curve': curves, 'Mode': 'Triangles', 'Fill Rule': 'Even-Odd'})
    patch = g.create_node_output('GeometryNodeDeleteGeometry',
        {'Geometry': patch, 'Selection': g.compare_integers(face_count, 0)},
        domain='EDGE', mode='ALL')

    # Fill must retain exactly the input points and boundary constraints.
    # Do not accept intersection-created vertices or silently collapsed loops.
    near = _nearest(g, wire)
    mapped = g.sample_index(wire, source_id, near, data_type='INT')
    nearest_position = g.sample_point_position(wire, near)
    distance = g.vector_math('DISTANCE', nearest_position, g.position_field())
    box = g.create_node('GeometryNodeBoundBox', {'Geometry': wire})
    magnitude = g.math('MAXIMUM', g.vector_math('LENGTH', box.outputs['Min']),
                       g.vector_math('LENGTH', box.outputs['Max']))
    match_tolerance = g.math('MAXIMUM', 1e-8, g.math('MULTIPLY', magnitude, 2.4e-7))
    valid = g.boolean_math('AND', valid, g.boolean_math('NOT', g.math('GREATER_THAN',
        _statistic(g, patch, distance, 'POINT'), match_tolerance)))
    valid = g.boolean_math('AND', valid, g.compare_integers(
        g.domain_size(patch, 'MESH', 'Point Count'), g.domain_size(wire, 'MESH', 'Point Count')))

    patch_ids = g.capture_attributes(patch, 'POINT', [('Source Vertex', 'INT', mapped)])
    patch = patch_ids.outputs['Geometry']
    mapped_id = patch_ids.outputs['Source Vertex']
    boundary = g.compare_integers(face_count, 1)
    patch_start, patch_end = _edge_direction(g)
    a = g.sample_index(patch, mapped_id, patch_start, data_type='INT')
    b = g.sample_index(patch, mapped_id, patch_end, data_type='INT')
    nearest_edge = _nearest(g, edge_points)
    c = g.sample_index(edge_points, directed.outputs['Start'], nearest_edge, data_type='INT')
    d = g.sample_index(edge_points, directed.outputs['End'], nearest_edge, data_type='INT')
    same = g.boolean_math('AND', g.compare_integers(a, c), g.compare_integers(b, d))
    opposite = g.boolean_math('AND', g.compare_integers(a, d), g.compare_integers(b, c))
    unmatched = g.boolean_math('AND', boundary, g.boolean_math('NOT', g.boolean_math('OR', same, opposite)))
    valid = g.boolean_math('AND', valid, g.math('LESS_THAN', _statistic(g, patch, unmatched, 'EDGE'), .5))
    cap_edge_total = _statistic(g, patch, boundary, 'EDGE', 'Sum')
    valid = g.boolean_math('AND', valid, g.compare_integers(cap_edge_total, edge_total))

    # Orient each filled island independently, including disconnected openings.
    island = g.create_node_output('GeometryNodeInputMeshIsland', output='Island Index')
    flip_count = g.create_node_output('GeometryNodeAccumulateField',
        {'Value': g.boolean_math('AND', boundary, same), 'Group ID': island},
        output='Total', domain='EDGE', data_type='INT')
    patch = g.flip_faces(patch, g.math('GREATER_THAN', flip_count, 0))

    # Join in index space: nearby unrelated vertices cannot be welded, and
    # source positions are restored exactly even for tolerated off-plane points.
    lattice = g.join_geometry(g.set_position(source, _index_coordinates(g, g.index_field())),
                              g.set_position(patch, _index_coordinates(g, mapped_id)))
    lattice = g.merge_by_distance(lattice, .001)
    valid = g.boolean_math('AND', valid, g.compare_integers(
        g.domain_size(lattice, 'MESH', 'Point Count'), g.domain_size(source, 'MESH', 'Point Count')))
    valid = g.boolean_math('AND', valid, _is_regular_surface(g, lattice))
    # Reject ambiguous duplicate/collapsed edges or a partially stitched cap.
    before = _statistic(g, source, g.compare_integers(face_count, 1), 'EDGE', 'Sum')
    after = _statistic(g, lattice, g.compare_integers(face_count, 1), 'EDGE', 'Sum')
    valid = g.boolean_math('AND', valid, g.compare_integers(
        after, g.math('SUBTRACT', before, edge_total)))
    result = g.set_position(lattice, g.sample_point_position(source, _index_from_coordinates(g)))
    result = g.join_geometry(result, *(s for s in components.outputs if s.enabled and s.name != 'Mesh'))
    return g.finalize_result(g.switch('GEOMETRY', valid, false=geometry, true=result))
