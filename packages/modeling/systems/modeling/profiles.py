"""Planar filled regions, contours and profile Boolean operations."""
from .graph import Graph


def _fill_contours(g, curves, fill_rule='EVEN_ODD', *, cleanup_slivers=True):
    """Triangulate closed XY contours using Blender's planar constrained fill."""
    rule = {'EVEN_ODD': 'Even-Odd', 'NON_ZERO': 'Non-Zero'}.get(fill_rule)
    if rule is None:
        raise ValueError('fill_rule must be EVEN_ODD or NON_ZERO')
    mesh = g.create_node_output(
        'GeometryNodeFillCurve',
        {'Curve': curves, 'Mode': 'Triangles', 'Fill Rule': rule},
    )
    # The constrained fill can retain wire constraints in excluded regions and
    # numerically coincident intersection vertices. Remove both before reuse.
    bounds = g.create_node('GeometryNodeBoundBox', {'Geometry': mesh})
    magnitude = g.math(
        'MAXIMUM',
        g.vector_math('LENGTH', bounds.outputs['Min']),
        g.vector_math('LENGTH', bounds.outputs['Max']),
    )
    tolerance = g.math('MULTIPLY', magnitude, 2.4e-7)
    mesh = g.merge_by_distance(mesh, tolerance)
    if cleanup_slivers:
        # Remove only boundary ear slivers (at least two boundary edges). Deleting interior slivers would punch
        # holes into an otherwise valid region, so intermediate overlays
        # instead discard their interior triangulation by refilling boundaries.
        edge = g.create_node('GeometryNodeInputMeshEdgeVertices')
        length = g.vector_math('DISTANCE', edge.outputs['Position 1'], edge.outputs['Position 2'])
        length = g.create_node_output(
            'GeometryNodeFieldOnDomain',
            {'Value': length},
            data_type='FLOAT',
            domain='EDGE',
        )
        area = g.create_node_output('GeometryNodeInputMeshFaceArea')
        sliver = g.math('LESS_THAN', area, g.math('MULTIPLY', tolerance, length))
        fc = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
        on_boundary = g.create_node_output(
            'GeometryNodeFieldOnDomain',
            {'Value': g.math('LESS_THAN', fc, 2.)},
            data_type='FLOAT',
            domain='EDGE',
        )
        selection = g.create_node_output(
            'FunctionNodeBooleanMath',
            {0: sliver, 1: g.math('GREATER_THAN', on_boundary, 0.5)},
            operation='AND',
        )
        mesh = g.create_node_output(
            'GeometryNodeDeleteGeometry',
            {'Geometry': mesh, 'Selection': selection},
            domain='FACE',
            mode='ONLY_FACE',
        )
    face_count = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    mesh = g.create_node_output(
        'GeometryNodeDeleteGeometry',
        {'Geometry': mesh, 'Selection': g.math('LESS_THAN', face_count, 1.)},
        domain='EDGE',
        mode='ALL',
    )
    face_count = g.create_node_output('GeometryNodeInputMeshVertexNeighbors', output='Face Count')
    mesh = g.create_node_output(
        'GeometryNodeDeleteGeometry',
        {'Geometry': mesh, 'Selection': g.math('LESS_THAN', face_count, 1.)},
        domain='POINT',
    )
    return _orient_region_upward(g, mesh)


def _closed_contours(g, geometry):
    """Discard open splines; only cyclic contours bound a region."""
    cyclic = g.create_node_output('GeometryNodeInputSplineCyclic')
    open_spline = g.create_node_output('FunctionNodeBooleanMath', {0: cyclic}, operation='NOT')
    return g.create_node_output(
        'GeometryNodeDeleteGeometry',
        {'Geometry': geometry, 'Selection': open_spline},
        domain='CURVE',
    )


def _orient_region_upward(g, mesh):
    """Orient all nondegenerate planar faces towards +Z."""
    _, _, normal_z = g.separate_xyz(g.create_node_output('GeometryNodeInputNormal', output='True Normal'))
    return g.flip_faces(mesh, g.math('LESS_THAN', normal_z, 0.))


def _as_filled_region(g, profile):
    """Accept a filled planar mesh or closed curve contours; normalize curve inputs."""
    separate = g.create_node('GeometryNodeSeparateComponents', {'Geometry': g.realize_instances(profile)})
    curves = _closed_contours(g, separate.outputs['Curve'])
    mesh = _orient_region_upward(g, separate.outputs['Mesh'])
    return g.join_geometry(mesh, _fill_contours(g, curves))


def _faces_to_curves(g, region):
    """Use directed face boundaries; internal edges cancel in the winding sum."""
    return g.create_node_output('GeometryNodeMeshToCurve', {'Mesh': region}, mode='FACES')


def _region_overlay(g, a, b, rule):
    """Planar overlay using constrained triangulation, never a zero-thickness mesh Boolean."""
    if rule == 'EVEN_ODD':
        return _fill_contours(g, g.join_geometry(_region_boundary(g, a), _region_boundary(g, b)), rule)
    return _fill_contours(
        g,
        g.join_geometry(_faces_to_curves(g, a), _faces_to_curves(g, b)),
        rule,
        cleanup_slivers=False,
    )


def _region_union(g, a, b):
    """Positive winding of consistently oriented region faces gives union."""
    overlay = _region_overlay(g, a, b, 'NON_ZERO')
    return _fill_contours(g, _region_boundary(g, overlay))


def _region_difference(g, a, b):
    """(A union B) XOR B is A minus B."""
    return _region_overlay(g, _region_union(g, a, b), b, 'EVEN_ODD')


def _region_boundary(g, region):
    """Extract all boundary edges; interior tessellation edges are excluded."""
    fc = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    return g.create_node_output(
        'GeometryNodeMeshToCurve',
        {'Mesh': region, 'Selection': g.create_node_output(
            'FunctionNodeCompare',
            {'A': fc, 'B': 1},
            data_type='INT',
            operation='EQUAL',
        )},
        mode='EDGES',
    )


def fill_profile(context, profile, fill_rule='EVEN_ODD'):
    """Build a triangulated planar region from cyclic contours."""
    g = Graph(context)
    result = _fill_contours(g, _closed_contours(g, g.realize_instances(profile)), fill_rule)
    return g.finalize_result(result)


def profile_boundary(context, profile):
    """Extract cyclic boundary curves from a planar region."""
    g = Graph(context)
    result = _region_boundary(g, _as_filled_region(g, profile))
    return g.finalize_result(result)


def profile_union(context, a, b):
    """Union of two planar regions."""
    g = Graph(context)
    result = _region_union(g, _as_filled_region(g, a), _as_filled_region(g, b))
    return g.finalize_result(result)


def profile_difference(context, a, b):
    """Difference of two planar regions."""
    g = Graph(context)
    result = _region_difference(g, _as_filled_region(g, a), _as_filled_region(g, b))
    return g.finalize_result(result)


def profile_intersection(context, a, b):
    """A XOR (A minus B) is the intersection."""
    g = Graph(context)
    a, b = _as_filled_region(g, a), _as_filled_region(g, b)
    result = _region_overlay(g, a, _region_difference(g, a, b), 'EVEN_ODD')
    return g.finalize_result(result)


def offset_profile(context, profile, distance=.1, segments=32):
    """Offset a region by a polygonal round buffer of its boundary."""
    g = Graph(context)
    region = _as_filled_region(g, profile)
    if isinstance(distance, (int, float)) and distance == 0:
        return g.finalize_result(region)
    radius = g.math('ABSOLUTE', distance)
    boundary = _region_boundary(g, region)
    wire = g.create_node_output('GeometryNodeCurveToMesh', {'Curve': boundary})

    # On the edge domain, capture its vector before converting to midpoint points.
    edge = g.create_node('GeometryNodeInputMeshEdgeVertices')
    delta = g.vector_math('SUBTRACT', edge.outputs['Position 2'], edge.outputs['Position 1'])
    saved = g.capture_attributes(wire, 'EDGE', [('Edge Vector', 'VECTOR', delta)])
    midpoints = g.create_node_output(
        'GeometryNodeMeshToPoints',
        {'Mesh': saved.outputs['Geometry']},
        mode='EDGES',
    )
    tangent = saved.outputs['Edge Vector']
    x, y, _ = g.separate_xyz(tangent)
    angle = g.math('ARCTAN2', y, x)
    strip = g.create_node_output(
        'GeometryNodeMeshGrid',
        {'Size X': 1., 'Size Y': 2., 'Vertices X': 2, 'Vertices Y': 2},
    )
    strips = g.create_node_output('GeometryNodeInstanceOnPoints', {'Points': midpoints, 'Instance': strip,
        'Rotation': g.axis_angle_rotation((0., 0., 1.), angle),
        'Scale': g.combine_xyz(g.vector_math('LENGTH', tangent), radius, 1.)})
    # Disks at the vertices close the end gaps between adjacent strips.
    n = g.integer_math('MAXIMUM', segments, 8)
    disk = g.create_node_output('GeometryNodeMeshCircle', {'Vertices': n, 'Radius': radius}, fill_type='NGON')
    disks = g.create_node_output('GeometryNodeInstanceOnPoints', {'Points': wire, 'Instance': disk})
    buffer_overlay = _fill_contours(
        g,
        _faces_to_curves(g, g.realize_instances(g.join_geometry(strips, disks))),
        'NON_ZERO',
        cleanup_slivers=False,
    )
    buffer = _fill_contours(g, _region_boundary(g, buffer_overlay))
    if isinstance(distance, (int, float)):
        return g.finalize_result(
            _region_union(g, region, buffer) if distance > 0 else _region_difference(g, region, buffer),
        )
    outward = _region_union(g, region, buffer)
    inward = _region_difference(g, region, buffer)
    moved = g.switch('GEOMETRY', g.math('GREATER_THAN', distance, 0.), false=inward, true=outward)
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', radius, 0.), false=region, true=moved)
    return g.finalize_result(result)
