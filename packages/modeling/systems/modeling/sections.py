"""Intersection curves for mesh surfaces and planes."""
from .graph import Graph
from .solids import _extract_mesh_surface
from .topology import _index_coordinates, _index_from_coordinates


def section(context, geometry, origin=(0., 0., 0.), normal=(0., 0., 1.),
            tolerance=0.00001):
    """Intersect triangulated faces with a uniform plane and return poly curves."""
    g = Graph(context)
    source = g.create_node_output(
        'GeometryNodeTriangulate', {'Mesh': _extract_mesh_surface(g, geometry)},
    )
    unit_normal = g.vector_math('NORMALIZE', normal)
    tolerance = g.math('MAXIMUM', tolerance, 0.)
    point_count = g.domain_size(source, 'MESH', 'Point Count')
    distance = g.vector_math('DOT_PRODUCT',
        g.vector_math('SUBTRACT', g.position_field(), origin), unit_normal)

    def on_plane(d):
        return g.boolean_math('NOT', g.math('GREATER_THAN', g.math('ABSOLUTE', d), tolerance))

    def crossing(a, b):
        positive_a = g.math('GREATER_THAN', a, tolerance)
        positive_b = g.math('GREATER_THAN', b, tolerance)
        negative_a = g.math('LESS_THAN', a, g.math('MULTIPLY', tolerance, -1.))
        negative_b = g.math('LESS_THAN', b, g.math('MULTIPLY', tolerance, -1.))
        return g.boolean_math('OR', g.boolean_math('AND', positive_a, negative_b),
                             g.boolean_math('AND', negative_a, positive_b))

    # A triangle that spans both half-spaces has exactly two intersection
    # endpoints. Each endpoint is identified by a source vertex or edge index.
    corner = g.create_node_output(
        'GeometryNodeCornersOfFace', {'Face Index': g.index_field(), 'Sort Index': 0},
        output='Corner Index')
    corners = [corner] + [g.create_node_output(
        'GeometryNodeOffsetCornerInFace', {'Corner Index': corner, 'Offset': i})
        for i in (1, 2)]
    vertices = [g.create_node_output('GeometryNodeVertexOfCorner', {'Corner Index': c})
                for c in corners]
    edges = [g.create_node_output('GeometryNodeEdgesOfCorner', {'Corner Index': c},
                                   output='Next Edge Index') for c in corners]
    distances = [g.sample_index(source, distance, v, data_type='FLOAT') for v in vertices]
    on = [on_plane(d) for d in distances]
    crossed = [crossing(distances[i], distances[(i+1)%3]) for i in range(3)]
    candidates = [g.boolean_math('OR', on[i], crossed[i]) for i in range(3)]
    ids = [g.switch('INT', on[i], false=g.integer_math('ADD', point_count, edges[i]),
                    true=vertices[i]) for i in range(3)]
    first = g.switch('INT', candidates[0],
                     false=g.switch('INT', candidates[1], false=ids[2], true=ids[1]),
                     true=ids[0])
    last = g.switch('INT', candidates[2], false=ids[1], true=ids[2])
    spans_plane = g.boolean_math('OR', crossed[0], g.boolean_math('OR', crossed[1], crossed[2]))
    face_ids = g.capture_attributes(source, 'FACE',
                                   [('Intersection Start', 'INT', first),
                                    ('Intersection End', 'INT', last)])
    faces = g.create_node_output('GeometryNodeMeshToPoints',
        {'Mesh': face_ids.outputs['Geometry'], 'Selection': spans_plane}, mode='FACES')

    # Each crossing face becomes a two-point segment. Use the same integer
    # lattice for all segments so shared mesh topology welds exactly.
    line = g.capture_attributes(g.mesh_line(2), 'POINT', [('Endpoint', 'INT', g.index_field())])
    segments = g.realize_instances(g.create_node_output('GeometryNodeInstanceOnPoints',
        {'Points': faces, 'Instance': line.outputs['Geometry']}))
    endpoint = g.switch('INT', g.compare_integers(line.outputs['Endpoint'], 0),
                        false=face_ids.outputs['Intersection End'],
                        true=face_ids.outputs['Intersection Start'])
    segments = g.set_position(segments, _index_coordinates(g, endpoint))

    # Include edges lying wholly in the plane, once each. Suppress internal
    # edges of coplanar face patches (including triangulation diagonals).
    edge = g.create_node('GeometryNodeInputMeshEdgeVertices')
    d1, d2 = [g.sample_index(source, distance, edge.outputs[key], data_type='FLOAT')
              for key in ('Vertex Index 1', 'Vertex Index 2')]
    both_on = g.boolean_math('AND', on_plane(d1), on_plane(d2))
    coplanar_face = g.boolean_math('AND', on[0], g.boolean_math('AND', on[1], on[2]))
    adjacent = []
    for order in (0, 1):
        corner = g.create_node_output('GeometryNodeCornersOfEdge',
            {'Edge Index': g.index_field(), 'Sort Index': order}, output='Corner Index')
        face = g.create_node_output('GeometryNodeFaceOfCorner', {'Corner Index': corner},
                                    output='Face Index')
        adjacent.append(g.sample_index(source, coplanar_face, face, data_type='BOOLEAN', domain='FACE'))
    face_count = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    internal = g.boolean_math('AND', g.compare_integers(face_count, 2),
                              g.boolean_math('AND', *adjacent))
    selected = g.boolean_math('AND', both_on, g.boolean_math('NOT', internal))
    source_ids = g.capture_attributes(source, 'POINT', [('Vertex Identity', 'INT', g.index_field())])
    on_plane_curves = g.create_node_output('GeometryNodeMeshToCurve',
        {'Mesh': source_ids.outputs['Geometry'], 'Selection': selected}, mode='EDGES')
    on_plane_edges = g.create_node_output('GeometryNodeCurveToMesh', {'Curve': on_plane_curves})
    on_plane_edges = g.set_position(on_plane_edges,
                                    _index_coordinates(g, source_ids.outputs['Vertex Identity']))

    lattice = g.merge_by_distance(g.join_geometry(segments, on_plane_edges), .001)

    # Restore source positions after topological welding. Crossing points are
    # linearly interpolated on the original triangulated edge. A final plane
    # projection also snaps vertices classified on-plane by the tolerance.
    identity = _index_from_coordinates(g)
    vertex = g.sample_point_position(source, identity)
    factor = g.math('DIVIDE', d1, g.math('SUBTRACT', d1, d2))
    p1, p2 = edge.outputs['Position 1'], edge.outputs['Position 2']
    intersection = g.vector_math('ADD', p1,
        g.vector_math('SCALE', g.vector_math('SUBTRACT', p2, p1), factor))
    edge_point = g.sample_index(source, intersection,
                                g.integer_math('SUBTRACT', identity, point_count), domain='EDGE')
    point = g.switch('VECTOR', g.compare_integers(identity, point_count, 'LESS_THAN'),
                     false=edge_point, true=vertex)
    residual = g.vector_math('DOT_PRODUCT', g.vector_math('SUBTRACT', point, origin), unit_normal)
    point = g.vector_math('SUBTRACT', point, g.vector_math('SCALE', unit_normal, residual))
    wire = g.set_position(lattice, point)
    result = g.create_node_output('GeometryNodeMeshToCurve', {'Mesh': wire}, mode='EDGES')
    valid = g.math('GREATER_THAN', g.vector_math('LENGTH', normal), 1e-8)
    return g.finalize_result(g.switch('GEOMETRY', valid, true=result))



def intersection_curve(context, a, b, tolerance=0.000001):
    """Extract transverse mesh intersection edges as connected poly curves."""
    g = Graph(context)
    a = _extract_mesh_surface(g, a)
    b = _extract_mesh_surface(g, b)
    # Union retains the seam on overlapping solids and can also retain
    # transverse intersections of open sheets, unlike Boolean Intersection.
    boolean = g.create_node('GeometryNodeMeshBoolean', operation='UNION', solver='EXACT')
    socket = next(s for s in boolean.inputs if s.enabled and s.type == 'GEOMETRY')
    g.set_input(socket, a)
    g.set_input(socket, b)
    curves = g.create_node_output('GeometryNodeMeshToCurve',
        {'Mesh': boolean.outputs['Mesh'], 'Selection': boolean.outputs['Intersecting Edges']},
        mode='EDGES')
    # The exact solver still writes float coordinates. Coincident seam
    # vertices can appear when intersections hit existing tessellation
    # vertices. Weld only connected seam edges, not unrelated nearby loops.
    wire = g.create_node_output('GeometryNodeCurveToMesh', {'Curve': curves})
    wire = g.create_node_output('GeometryNodeMergeByDistance',
        {'Geometry': wire, 'Mode': 'Connected', 'Distance': g.math('MAXIMUM', tolerance, 0.)})
    result = g.create_node_output('GeometryNodeMeshToCurve', {'Mesh': wire}, mode='EDGES')
    return g.finalize_result(result)
