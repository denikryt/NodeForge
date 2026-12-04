"""Planar filled regions, contours and profile Boolean operations."""
from .graph import Graph
from .transforms import _orientation_rotation, _rotate_vector_by_rotation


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


def project_profile(context, geometry, origin=(0., 0., 0.), normal=(0., 0., 1.),
                    up=(0., 1., 0.)):
    """Union orthogonal projections of the mesh faces in plane-local XY."""
    g = Graph(context)
    mesh = g.create_node_output(
        'GeometryNodeSeparateComponents', {'Geometry': g.realize_instances(geometry)},
        output='Mesh',
    )
    # Triangulate in 3D, before projection: projected nonplanar n-gons may
    # overlap or become concave, and cannot reliably be triangulated afterward.
    mesh = g.create_node_output('GeometryNodeTriangulate', {'Mesh': mesh})
    rotation = _orientation_rotation(g, normal, up, 0., 'Z', 'Y')
    inverse = g.create_node_output('FunctionNodeInvertRotation', {'Rotation': rotation})
    local = _rotate_vector_by_rotation(
        g, g.vector_math('SUBTRACT', g.position_field(), origin), inverse)

    # Work in the projection plane frame, retaining depth for ray tests.
    local_mesh = g.set_position(mesh, local)
    bounds = g.create_node('GeometryNodeBoundBox', {'Geometry': local_mesh})
    lo, hi = bounds.outputs['Min'], bounds.outputs['Max']
    size = g.vector_math('SUBTRACT', hi, lo)
    sx, sy, sz = g.separate_xyz(size)
    cx, cy, _ = g.separate_xyz(g.vector_math('SCALE', g.vector_math('ADD', lo, hi), .5))
    _, _, low_z = g.separate_xyz(lo)
    # Do not let separation in depth determine the planar welding tolerance.
    planar_size = g.vector_math('LENGTH', g.combine_xyz(sx, sy, 0.))
    planar_margin = g.math('MAXIMUM', planar_size, 1e-6)
    tolerance = g.math('MULTIPLY', planar_margin, 2.4e-7)
    ray_margin = g.math('MAXIMUM', sz, planar_margin)
    outer = g.create_node_output('GeometryNodeMeshGrid', {
        'Vertices X': 2, 'Vertices Y': 2,
        'Size X': g.math('ADD', sx, planar_margin),
        'Size Y': g.math('ADD', sy, planar_margin),
    })
    outer = g.transform_geometry(outer, translation=g.combine_xyz(cx, cy, 0.))
    # Keep only the boundaries between front-facing, back-facing and
    # edge-on faces, plus the boundaries of open surfaces.
    _, _, facing = g.separate_xyz(g.create_node_output('GeometryNodeInputNormal', output='True Normal'))
    outlines = []
    for operation in ('GREATER_THAN', 'LESS_THAN'):
        side = g.create_node_output('GeometryNodeDeleteGeometry', {
            'Geometry': local_mesh,
            'Selection': g.boolean_math('NOT', g.math(operation, facing, 0.)),
        }, domain='FACE', mode='ONLY_FACE')
        outline = _region_boundary(g, side)
        x, y, _ = g.separate_xyz(g.position_field())
        outlines.append(g.set_position(outline, g.combine_xyz(x, y, 0.)))
    outlines = g.join_geometry(*outlines)
    # Fill Curve needs area-bearing contours to retain edge intersections.
    # Extrude every disconnected constraint edge into a planar strip, orient
    # the strips positively, and fill them together with the outer rectangle.
    # The strips add triangulation constraints, not coverage: only the
    # original mesh determines coverage in the subsequent ray tests.
    wire = g.create_node_output('GeometryNodeCurveToMesh', {'Curve': outlines})
    wire = g.merge_by_distance(wire, tolerance)
    edges = g.create_node_output('GeometryNodeDuplicateElements', {
        'Geometry': wire, 'Amount': 1,
    }, domain='EDGE')
    endpoints = g.create_node('GeometryNodeInputMeshEdgeVertices')
    tangent = g.vector_math('SUBTRACT', endpoints.outputs['Position 2'], endpoints.outputs['Position 1'])
    perpendicular = g.vector_math('NORMALIZE', g.vector_math('CROSS_PRODUCT', tangent, (0., 0., 1.)))
    offset = g.vector_math('SCALE', perpendicular, g.math('MULTIPLY', planar_margin, .125))
    strips = g.create_node_output('GeometryNodeExtrudeMesh', {
        'Mesh': edges, 'Offset': offset,
    }, mode='EDGES')
    strips = _orient_region_upward(g, strips)
    arrangement = g.create_node_output('GeometryNodeFillCurve', {
        'Curve': g.join_geometry(_faces_to_curves(g, strips), _faces_to_curves(g, outer)),
        'Mode': 'Triangles', 'Fill Rule': 'Non-Zero',
    })
    # Coincident constraints can yield distinct float-coordinate vertices.
    # Weld before classifying so collapsed slivers cannot create false holes.
    arrangement = g.merge_by_distance(arrangement, tolerance)
    # Classify the arrangement on the face domain using one vertical ray per
    # cell. Its interior cannot cross a projected silhouette constraint.
    centers = g.create_node_output('GeometryNodeFieldOnDomain', {'Value': g.position_field()},
                                   data_type='FLOAT_VECTOR', domain='FACE')
    x, y, _ = g.separate_xyz(centers)
    hit = g.create_node_output('GeometryNodeRaycast', {
        'Target Geometry': local_mesh,
        'Source Position': g.combine_xyz(x, y, g.math('SUBTRACT', low_z, ray_margin)),
        'Ray Direction': (0., 0., 1.),
        'Ray Length': g.math('ADD', sz, g.math('MULTIPLY', ray_margin, 2.)),
    }, output='Is Hit')
    covered = g.create_node_output('GeometryNodeDeleteGeometry', {
        'Geometry': arrangement, 'Selection': g.boolean_math('NOT', hit),
    }, domain='FACE', mode='ALL')
    contour = _region_boundary(g, covered)
    # Strip intersections subdivide straight silhouette edges. Remove these
    # redundant vertices before refilling, so later offsets and extrusions
    # do not inherit the triangulation's auxiliary edge splits.
    previous = g.create_node_output('GeometryNodeOffsetPointInCurve', {
        'Point Index': g.index_field(), 'Offset': -1,
    }, output='Point Index')
    following = g.create_node_output('GeometryNodeOffsetPointInCurve', {
        'Point Index': g.index_field(), 'Offset': 1,
    }, output='Point Index')
    p = g.position_field()
    incoming = g.vector_math('SUBTRACT', p, g.sample_point_position(contour, previous))
    outgoing = g.vector_math('SUBTRACT', g.sample_point_position(contour, following), p)
    deviation = g.math('DIVIDE',
        g.vector_math('LENGTH', g.vector_math('CROSS_PRODUCT', incoming, outgoing)),
        g.vector_math('LENGTH', g.vector_math('ADD', incoming, outgoing)))
    collinear = g.boolean_math('AND', g.math('LESS_THAN', deviation, tolerance),
        g.math('GREATER_THAN', g.vector_math('DOT_PRODUCT', incoming, outgoing), 0.))
    cyclic = g.create_node_output('GeometryNodeInputSplineCyclic')
    contour = g.create_node_output('GeometryNodeDeleteGeometry', {
        'Geometry': contour, 'Selection': g.boolean_math('AND', cyclic, collinear),
    }, domain='POINT')
    result = _fill_contours(g, contour)
    valid = g.math('GREATER_THAN', g.vector_math('LENGTH', normal), 1e-8)
    return g.finalize_result(g.switch('GEOMETRY', valid, true=result))
