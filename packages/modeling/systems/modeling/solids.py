"""Surface thickness, hollow solids, volume offsets and plane splitting."""
from NodeForge.extension_api import NFType
from .graph import Graph
from .topology import _build_region_skin
from .mesh import _boolean_mesh
from .transforms import _orientation_rotation, _rotate_vector_by_rotation


def _surface_offset_direction(g, even_thickness, miter_limit):
    """Point normals with optional incident-face projection correction.

    The correction uses the mean incident face normal on the point domain.
    Equal-angle corners have an exact plane offset; unequal angles are an
    approximation. Limit the amplification at nearly cancelling normals.
    """
    normal = g.create_node_output('GeometryNodeInputNormal')
    if even_thickness is False:
        return normal
    face_normal = g.create_node_output('GeometryNodeInputNormal', output='True Normal')
    mean = g.create_node_output('GeometryNodeFieldOnDomain', {'Value': face_normal},
                 data_type='FLOAT_VECTOR', domain='FACE')
    projection = g.vector_math('DOT_PRODUCT', normal, mean)
    limit = g.math('MAXIMUM', miter_limit, 1.)
    denominator = g.math('MAXIMUM', projection, g.math('DIVIDE', 1., limit))
    corrected = g.vector_math('SCALE', normal, g.math('DIVIDE', 1., denominator))
    return g.switch('VECTOR', even_thickness, false=normal, true=corrected)


def _surface_layer(g, surface, thickness, offset, even_thickness, miter_limit):
    """Construct two oriented copies and exact index-linked boundary rims.

    Weld only the vertex/section index lattice before placing the vertices;
    spatially close but topologically distinct vertices never merge.
    """
    offset = g.math('MAXIMUM', -1., g.math('MINIMUM', offset, 1.))
    direction = _surface_offset_direction(g, even_thickness, miter_limit)
    half_offset = g.math('MULTIPLY', g.math('SUBTRACT', offset, 1.), .5)
    def mapping(i, row, t):
        point = g.sample_point_position(surface, i)
        delta = g.sample_index(surface, direction, i)
        weight = g.math('MULTIPLY', thickness, g.math('ADD', half_offset, t))
        return g.vector_math('ADD', point, g.vector_math('SCALE', delta, weight))
    return _build_region_skin(g, surface, 1, mapping, True)


def _extract_mesh_surface(g, geometry):
    """Extract realized mesh faces; remove wire-only edges and isolated points."""
    mesh = g.create_node_output(
        'GeometryNodeSeparateComponents',
        {'Geometry': g.realize_instances(geometry)},
        output='Mesh',
    )
    fc = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    mesh = g.create_node_output(
        'GeometryNodeDeleteGeometry',
        {'Geometry': mesh, 'Selection': g.compare_integers(fc, 0)},
        domain='EDGE',
        mode='ALL',
    )
    count = g.create_node_output('GeometryNodeInputMeshVertexNeighbors', output='Face Count')
    return g.create_node_output(
        'GeometryNodeDeleteGeometry',
        {'Geometry': mesh, 'Selection': g.compare_integers(count, 0)},
        domain='POINT',
        mode='ALL',
    )


def _is_regular_surface(g, surface, closed=False):
    """Reject nonmanifold edges and inconsistent winding across shared edges."""
    fc = g.create_node_output('GeometryNodeInputMeshEdgeNeighbors', output='Face Count')
    invalid = g.compare_integers(fc, 2, 'NOT_EQUAL' if closed else 'GREATER_THAN')
    # Each incident face starts its directed edge at a different endpoint
    # on a consistently wound two-face edge.
    starts = []
    for order in (0, 1):
        corner = g.create_node_output(
            'GeometryNodeCornersOfEdge',
            {'Edge Index': g.index_field(), 'Sort Index': order},
            output='Corner Index',
        )
        starts.append(g.create_node_output('GeometryNodeVertexOfCorner', {'Corner Index': corner}))
    inconsistent = g.boolean_math('AND', g.compare_integers(fc, 2), g.compare_integers(*starts))
    invalid = g.boolean_math('OR', invalid, inconsistent)
    bad = g.create_node_output(
        'GeometryNodeAttributeStatistic',
        {'Geometry': surface, 'Attribute': invalid},
        output='Max',
        data_type='FLOAT',
        domain='EDGE',
    )
    return g.boolean_math('AND', g.math('LESS_THAN', bad, .5),
                 g.compare_integers(g.domain_size(surface, 'MESH', 'Face Count'), 0, 'GREATER_THAN'))


def solidify(context, geometry, thickness=.1, offset=0., even_thickness=True, miter_limit=4.):
    """Thicken a consistently wound mesh surface; boundary rims are index-linked."""
    g = Graph(context)
    if isinstance(thickness, (int, float)) and thickness <= 0:
        return g.finalize_result(geometry)
    surface = _extract_mesh_surface(g, geometry)
    mesh = _surface_layer(g, surface, thickness, offset, even_thickness, miter_limit)
    mesh = g.switch('GEOMETRY', _is_regular_surface(g, surface), true=mesh)
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', thickness, 0.), false=geometry, true=mesh)
    return g.finalize_result(result)


def shell(context, geometry, thickness=.1, open_faces=False, even_thickness=True, miter_limit=4.):
    """Inward hollowing of a closed mesh, with optional face-domain openings."""
    g = Graph(context)
    if isinstance(thickness, (int, float)) and thickness <= 0:
        return g.finalize_result(geometry)
    source = _extract_mesh_surface(g, geometry)
    surface = source
    if open_faces is not False:
        surface = g.create_node_output('GeometryNodeDeleteGeometry', {'Geometry': source, 'Selection': open_faces},
                      domain='FACE', mode='ALL')
    mesh = _surface_layer(g, surface, thickness, -1., even_thickness, miter_limit)
    mesh = g.switch('GEOMETRY', _is_regular_surface(g, source, closed=True), true=mesh)
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', thickness, 0.), false=geometry, true=mesh)
    return g.finalize_result(result)


def offset_solid(context, geometry, distance=.1, voxel_size=.02, adaptivity=0.):
    """Signed-distance offset with explicit voxel resolution and zero-distance identity."""
    g = Graph(context)
    if isinstance(distance, (int, float)) and distance == 0:
        return g.finalize_result(geometry)
    source = _extract_mesh_surface(g, geometry)
    valid = g.boolean_math('AND', _is_regular_surface(g, source, closed=True),
                g.math('GREATER_THAN', voxel_size, 0.))
    # Gate the complete SDF pipeline, including its source, for invalid inputs.
    sdf = g.create_node_output(
        'GeometryNodeMeshToSDFGrid',
        {'Mesh': source, 'Voxel Size': voxel_size, 'Band Width': 3},
    )
    shifted = g.create_node_output('GeometryNodeSDFGridOffset', {'Grid': sdf, 'Distance': distance})
    mesh = g.create_node_output('GeometryNodeGridToMesh', {'Grid': shifted, 'Threshold': 0.,
                'Adaptivity': g.math('MINIMUM', g.math('MAXIMUM', adaptivity, 0.), 1.)})
    mesh = g.switch('GEOMETRY', valid, true=mesh)
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', g.math('ABSOLUTE', distance), 0.),
                             false=geometry, true=mesh)
    return g.finalize_result(result)


def split(context, geometry, origin=(0., 0., 0.), normal=(0., 0., 1.), solver='EXACT'):
    """Split a closed solid with one bounds-derived half-space cutter."""
    if solver not in ('EXACT', 'FLOAT', 'MANIFOLD'):
        raise ValueError('solver must be EXACT, FLOAT or MANIFOLD')
    g = Graph(context)
    source = _extract_mesh_surface(g, geometry)
    # The plane frame's local +Z is the positive side; scale of normal is immaterial.
    valid_normal = g.math('GREATER_THAN', g.vector_math('LENGTH', normal), 1e-8)
    rotation = _orientation_rotation(g, normal, (0., 1., 0.), 0., 'Z', 'Y')
    inverse = g.create_node_output('FunctionNodeInvertRotation', {'Rotation': rotation})
    local = g.transform_geometry(
        source,
        translation=_rotate_vector_by_rotation(g, g.vector_math('SCALE', origin, -1.), inverse),
        rotation=inverse,
    )
    bounds_node = g.create_node('GeometryNodeBoundBox', {'Geometry': local})
    lo, hi = bounds_node.outputs['Min'], bounds_node.outputs['Max']
    _, _, lz = g.separate_xyz(lo)
    _, _, hz = g.separate_xyz(hi)
    span = g.vector_math('SUBTRACT', hi, lo)
    xy_center = g.vector_math('SCALE', g.vector_math('ADD', lo, hi), .5)
    cx, cy, _ = g.separate_xyz(xy_center)
    sx, sy, _ = g.separate_xyz(span)
    diagonal = g.vector_math('LENGTH', span)
    # The four lateral and far end faces of the cutter are outside the source.
    # A relative tolerance avoids tangent cuts producing numerical sliver solids.
    pad = g.math('MAXIMUM', g.math('MULTIPLY', diagonal, .05), 1e-12)
    tol = g.math('MULTIPLY', diagonal, 1e-6)
    h = g.math('ADD', g.math('MAXIMUM', hz, 0.), pad)
    twice_pad = g.math('MULTIPLY', pad, 2.)
    cutter = g.create_node_output('GeometryNodeMeshCube', {'Size': g.combine_xyz(g.math('ADD', sx, twice_pad),
                                                      g.math('ADD', sy, twice_pad), h)})
    cutter = g.transform_geometry(
        cutter,
        translation=g.vector_math(
            'ADD',
            origin,
            _rotate_vector_by_rotation(g, g.combine_xyz(cx, cy, g.math('MULTIPLY', h, .5)), rotation),
        ),
        rotation=rotation,
    )
    positive = _boolean_mesh(g, source, cutter, 'INTERSECT', solver)
    negative = _boolean_mesh(g, source, cutter, 'DIFFERENCE', solver)
    # Exact Boolean can leave float32-length edges when the plane passes through
    # existing vertices. Collapse only connected near-coincident cut vertices.
    projection = g.vector_math(
        'DOT_PRODUCT',
        g.vector_math('SUBTRACT', g.position_field(), origin),
        g.vector_math('NORMALIZE', normal),
    )
    near_plane = g.math('LESS_THAN', g.math('ABSOLUTE', projection), g.math('MULTIPLY', tol, 2.))
    def clean_cut(mesh):
        return g.create_node_output(
            'GeometryNodeMergeByDistance',
            {'Geometry': mesh, 'Selection': near_plane, 'Distance': tol, 'Mode': 'Connected'},
        )
    positive, negative = clean_cut(positive), clean_cut(negative)
    # At or outside the extrema no volume is cut. Skip Boolean remeshing entirely.
    entirely_negative = g.math('LESS_THAN', hz, tol)
    entirely_positive = g.math('GREATER_THAN', lz, g.math('MULTIPLY', tol, -1.))
    positive = g.switch('GEOMETRY', entirely_positive, false=positive, true=source)
    positive = g.switch('GEOMETRY', entirely_negative, false=positive)
    negative = g.switch('GEOMETRY', entirely_positive, false=negative)
    negative = g.switch('GEOMETRY', entirely_negative, false=negative, true=source)
    valid = g.boolean_math('AND', valid_normal, _is_regular_surface(g, source, closed=True))
    outputs = {name: g.switch('GEOMETRY', valid, true=value)
             for name, value in (('negative', negative), ('positive', positive))}
    return g.finalize_results({name: (socket, NFType.GEOMETRY) for name, socket in outputs.items()})
