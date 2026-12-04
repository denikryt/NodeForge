"""Instance patterns and surface placement."""
import math
from .graph import Graph


def _instance_on_points(g, geometry, points, realize, rotation=None):
    """Instance geometry on generated points, optionally materializing the instances."""
    instances = g.create_node_output(
        'GeometryNodeInstanceOnPoints',
        {'Points': points, 'Instance': geometry, 'Rotation': rotation},
    )
    return g.switch('GEOMETRY', realize, false=instances, true=g.realize_instances(instances))


def linear_pattern(context, geometry, count=2, offset=(1., 0., 0.), realize=False):
    """Line pattern, allowing zero copies via a native geometry switch."""
    g = Graph(context)
    result = _instance_on_points(
        g,
        geometry,
        g.mesh_line(g.integer_math('MAXIMUM', count, 1), offset),
        realize,
    )
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', count, 0.), true=result)
    return g.finalize_result(result)


def rectangular_pattern(context, geometry, columns=2, rows=2, spacing_x=1., spacing_y=1., realize=False):
    """Centered rectangular pattern; supports one row or column without grid clamping."""
    g = Graph(context)
    cols = g.integer_math('MAXIMUM', columns, 1)
    rs = g.integer_math('MAXIMUM', rows, 1)
    points = g.mesh_line(g.integer_math('MULTIPLY', cols, rs))
    i = g.index_field()
    x = g.math(
        'MULTIPLY',
        g.math(
            'SUBTRACT',
            g.integer_math('MODULO', i, cols),
            g.math('MULTIPLY', g.integer_math('SUBTRACT', cols, 1), .5),
        ),
        spacing_x,
    )
    y = g.math(
        'MULTIPLY',
        g.math(
            'SUBTRACT',
            g.integer_math('DIVIDE', i, cols),
            g.math('MULTIPLY', g.integer_math('SUBTRACT', rs, 1), .5),
        ),
        spacing_y,
    )
    result = _instance_on_points(g, geometry, g.set_position(points, g.combine_xyz(x, y)), realize)
    valid = g.math('MULTIPLY', g.math('GREATER_THAN', columns, 0.), g.math('GREATER_THAN', rows, 0.))
    result = g.switch('GEOMETRY', valid, true=result)
    return g.finalize_result(result)


def circular_pattern(context, geometry, count=8, radius=1., angle=math.tau, start_angle=0., rotate_instances=True, realize=False):
    """Circular distribution with a half-open angular interval."""
    g = Graph(context)
    c = g.integer_math('MAXIMUM', count, 1)
    a = g.math('ADD', start_angle, g.math('MULTIPLY', angle, g.math('DIVIDE', g.index_field(), c)))
    p = g.combine_xyz(
        g.math('MULTIPLY', radius, g.math('COSINE', a)),
        g.math('MULTIPLY', radius, g.math('SINE', a)),
    )
    points = g.set_position(g.mesh_line(c), p)
    rotation = None if isinstance(
        rotate_instances,
        (bool, int, float),
    ) and not rotate_instances else g.axis_angle_rotation(
        (0., 0., 1.),
        g.switch('FLOAT', rotate_instances, false=0., true=a),
    )
    result = _instance_on_points(g, geometry, points, realize, rotation)
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', count, 0.), true=result)
    return g.finalize_result(result)


def snap_to_surface(context, points, target, direction=(0., 0., -1.), max_distance=100., offset=0., instance=None, align_normal=True):
    g = Graph(context)
    points = g.realize_instances(points)
    hit = g.create_node(
        'GeometryNodeRaycast',
        {'Target Geometry': g.realize_instances(target), 'Source Position': g.position_field(), 'Ray Direction': direction, 'Ray Length': max_distance},
        data_type='FLOAT',
    )
    # Capture the ray result before moving points: otherwise fields may be re-evaluated at new positions.
    saved = g.create_node('GeometryNodeCaptureAttribute', {'Geometry': points}, domain='POINT')
    saved.capture_items.new('VECTOR', 'Normal')
    saved.capture_items.new('BOOLEAN', 'Hit')
    saved.capture_items.new('VECTOR', 'Hit Position')
    for name, source in [('Normal', 'Hit Normal'), ('Hit', 'Is Hit'), ('Hit Position', 'Hit Position')]:
        g.set_input(saved.inputs[name], hit.outputs[source])
    p = g.vector_math(
        'ADD',
        saved.outputs['Hit Position'],
        g.vector_math('SCALE', saved.outputs['Normal'], offset),
    )
    projected = g.create_node_output(
        'GeometryNodeSetPosition',
        {'Geometry': saved.outputs['Geometry'], 'Selection': saved.outputs['Hit'], 'Position': p},
    )
    if instance is None:
        return g.finalize_result(projected)
    rotation = None
    if align_normal is not False:
        normal = g.switch('VECTOR', align_normal, false=(0., 0., 1.), true=saved.outputs['Normal'])
        rotation = g.create_node_output('FunctionNodeAlignRotationToVector', {'Vector': normal}, axis='Z')
    result = g.create_node_output(
        'GeometryNodeInstanceOnPoints',
        {'Points': projected, 'Selection': saved.outputs['Hit'], 'Instance': instance, 'Rotation': rotation},
    )
    return g.finalize_result(result)
