"""Straight extrusion to planar or bounded mesh targets."""
from .graph import Graph
from .topology import _build_region_skin
from .profiles import _as_filled_region
from .solids import _extract_mesh_surface, _is_regular_surface
from .mesh import _boolean_mesh


def extrude_until(context, profile, target, direction=(0., 0., 1.), cap=True,
                  tolerance=.00001, method='PLANAR', subdivisions=3):
    """Construct only the algorithm selected at compile time."""
    if method == 'PLANAR':
        return _extrude_until_planar(context, profile, target, direction, cap, tolerance)
    if method == 'RAYCAST':
        return _extrude_until_raycast(context, profile, target, direction, cap, tolerance, subdivisions)
    if method == 'BOOLEAN':
        return _extrude_until_boolean(context, profile, target, direction, cap)
    raise ValueError('method must be PLANAR, RAYCAST or BOOLEAN')


def _extrude_until_planar(context, profile, target, direction, cap, tolerance):
    """Build the exact straight extrusion between two nonintersecting planes."""
    g = Graph(context)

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


def _statistic(g, geometry, field, output, domain='POINT'):
    return g.create_node_output('GeometryNodeAttributeStatistic',
        {'Geometry': geometry, 'Attribute': field}, output=output,
        domain=domain, data_type='FLOAT')


def _prepare_surface_extrusion(g, profile, target, direction):
    region = _extract_mesh_surface(g, _as_filled_region(g, profile))
    # Use identical piecewise-linear target faces in both algorithms.
    target = g.create_node_output('GeometryNodeTriangulate',
        {'Mesh': _extract_mesh_surface(g, target)})
    unit = g.vector_math('NORMALIZE', direction)
    _, _, vertical = g.separate_xyz(unit)
    _, _, z = g.separate_xyz(g.position_field())
    axial = g.math('DIVIDE', z, vertical)
    low = _statistic(g, target, axial, 'Min')
    high = _statistic(g, target, axial, 'Max')
    margin = g.math('MAXIMUM', 1., g.math('MULTIPLY',
        g.math('MAXIMUM', g.math('ABSOLUTE', low), g.math('ABSOLUTE', high)), .05))
    far = g.math('ADD', g.math('MAXIMUM', 0., high), margin)
    back = g.math('SUBTRACT', g.math('MINIMUM', 0., low), margin)
    valid = g.math('GREATER_THAN', g.math('ABSOLUTE', vertical), 1e-6)
    for geometry in (region, target):
        valid = g.boolean_math('AND', valid,
            g.compare_integers(g.domain_size(geometry, 'MESH', 'Face Count'), 0, 'GREATER_THAN'))
    return region, target, unit, vertical, far, back, valid


def _extrude_until_raycast(context, profile, target, direction, cap, tolerance, subdivisions):
    """First-hit vertex sampling on a subdivided filled XY region."""
    g = Graph(context)
    region, target, unit, vertical, far, _, valid = _prepare_surface_extrusion(g, profile, target, direction)
    region = g.create_node_output('GeometryNodeTriangulate', {'Mesh': region})
    level = g.integer_math('MAXIMUM', 0, g.integer_math('MINIMUM', 6, subdivisions))
    region = g.create_node_output('GeometryNodeSubdivideMesh', {'Mesh': region, 'Level': level})
    region = g.create_node_output('GeometryNodeTriangulate', {'Mesh': region})
    x, y, _ = g.separate_xyz(g.position_field())
    base = g.combine_xyz(x, y)
    hit = g.create_node('GeometryNodeRaycast',
        {'Target Geometry': target, 'Source Position': base, 'Ray Direction': unit,
         'Ray Length': far}, data_type='FLOAT')
    good = g.boolean_math('AND', hit.outputs['Is Hit'],
        g.math('GREATER_THAN', hit.outputs['Hit Distance'], g.math('MAXIMUM', tolerance, 0.)))
    bad_count = _statistic(g, region, g.boolean_math('NOT', good), 'Sum')
    valid = g.boolean_math('AND', valid, g.math('LESS_THAN', bad_count, .5))
    data = g.capture_attributes(region, 'POINT', [('Termination Position', 'VECTOR', hit.outputs['Hit Position'])])
    region = data.outputs['Geometry']

    def mapping(i, row, t):
        x, y, _ = g.separate_xyz(g.sample_point_position(region, i))
        start = g.combine_xyz(x, y)
        end = g.sample_index(region, data.outputs['Termination Position'], i)
        return g.switch('VECTOR', g.compare_integers(row, 0), false=end, true=start)

    out = _build_region_skin(g, region, 1, mapping, cap)
    out = g.flip_faces(out, g.math('LESS_THAN', vertical, 0.))
    return g.finalize_result(g.switch('GEOMETRY', valid, true=out))


def _extrude_until_boolean(context, profile, target, direction, cap):
    """Intersect a long prism with the volume under a direction-monotone open surface."""
    g = Graph(context)
    region, target, unit, vertical, far, back, valid = _prepare_surface_extrusion(g, profile, target, direction)
    # All target faces must face the same axial direction. This is necessary,
    # but not sufficient, to establish a single-valued height field globally.
    dot = g.vector_math('DOT_PRODUCT',
        g.create_node_output('GeometryNodeInputNormal', output='True Normal'), unit)
    low = _statistic(g, target, dot, 'Min', 'FACE')
    high = _statistic(g, target, dot, 'Max', 'FACE')
    positive = g.math('GREATER_THAN', low, 1e-6)
    negative = g.math('LESS_THAN', high, -1e-6)
    valid = g.boolean_math('AND', valid, g.boolean_math('OR', positive, negative))
    valid = g.boolean_math('AND', valid, _is_regular_surface(g, target))
    surface = g.flip_faces(target, negative)

    def prism(i, row, t):
        x, y, _ = g.separate_xyz(g.sample_point_position(region, i))
        return g.vector_math('ADD', g.combine_xyz(x, y),
            g.vector_math('SCALE', unit, g.math('MULTIPLY', far, t)))

    prism = _build_region_skin(g, region, 1, prism, True)
    prism = g.flip_faces(prism, g.math('LESS_THAN', vertical, 0.))

    def cutter(i, row, t):
        point = g.sample_point_position(surface, i)
        _, _, z = g.separate_xyz(point)
        axial = g.math('DIVIDE', z, vertical)
        bottom = g.vector_math('ADD', point, g.vector_math('SCALE', unit, g.math('SUBTRACT', back, axial)))
        return g.switch('VECTOR', g.compare_integers(row, 0), false=point, true=bottom)

    cutter = _build_region_skin(g, surface, 1, cutter, True)
    # Invalid targets never reach the solver.
    result = _boolean_mesh(g, prism, g.switch('GEOMETRY', valid, true=cutter), 'INTERSECT', 'EXACT')
    if cap is not True:
        # All lateral faces run along the extrusion direction. The end
        # faces (including the base) are transverse to it.
        normal = g.create_node_output('GeometryNodeInputNormal', output='True Normal')
        projection = g.vector_math('DOT_PRODUCT', normal, unit)
        transverse = g.math('GREATER_THAN', g.math('ABSOLUTE', projection), 1e-6)
        selection = g.boolean_math('AND', g.boolean_math('NOT', cap), transverse)
        result = g.create_node_output(
            'GeometryNodeDeleteGeometry', {'Geometry': result, 'Selection': selection},
            domain='FACE', mode='ALL',
        )
    return g.finalize_result(g.switch('GEOMETRY', valid, true=result))
