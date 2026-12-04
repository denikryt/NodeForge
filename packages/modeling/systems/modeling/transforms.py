"""Geometry transforms, bounds, anchors and rigid coordinate frames."""
import math
from NodeForge.extension_api import ExtensionBackendValue, NFType
from .graph import Graph


def translate(context, geometry, offset=(0., 0., 0.)):
    """Native translation."""
    g = Graph(context)
    result = g.transform_geometry(geometry, translation=offset)
    return g.finalize_result(result)


def rotate(context, geometry, angle=0., axis=(0., 0., 1.), pivot=(0., 0., 0.)):
    """Compose translation, rotation and inverse translation around pivot."""
    g = Graph(context)
    if isinstance(angle, (int, float)) and angle == 0:
        return g.finalize_result(geometry)
    geo = g.transform_geometry(geometry, translation=g.vector_math('SCALE', pivot, -1.))
    result = g.transform_geometry(geo, translation=pivot, rotation=g.axis_angle_rotation(axis, angle))
    return g.finalize_result(result)


def _reverse_reflected_mesh_faces(g, geometry):
    """Correct mesh winding without passing non-mesh components to Flip Faces."""
    components = g.create_node('GeometryNodeSeparateComponents', {'Geometry': geometry})
    mesh = g.flip_faces(components.outputs['Mesh'])
    return g.join_geometry(mesh, *(socket for socket in components.outputs if socket.name != 'Mesh'))


def scale(context, geometry, factor=(1., 1., 1.), pivot=(0., 0., 0.)):
    """Scale around a dynamic pivot."""
    g = Graph(context)
    if isinstance(factor, (tuple, list)) and all(x == 1 for x in factor):
        return g.finalize_result(geometry)
    geo = g.transform_geometry(geometry, translation=g.vector_math('SCALE', pivot, -1.))
    geo = g.transform_geometry(geo, translation=pivot, scale=factor)
    x, y, z = g.separate_xyz(factor)
    reflected = g.math('LESS_THAN', g.math('MULTIPLY', g.math('MULTIPLY', x, y), z), 0.)
    result = g.switch('GEOMETRY', reflected, false=geo, true=_reverse_reflected_mesh_faces(g, g.realize_instances(geo)))
    return g.finalize_result(result)


def mirror(context, geometry, normal=(1., 0., 0.), pivot=(0., 0., 0.)):
    """Reflect positions across a plane and reverse mesh face winding."""
    g = Graph(context)
    n = g.vector_math('NORMALIZE', normal)
    p = g.position_field()
    d = g.vector_math('DOT_PRODUCT', g.vector_math('SUBTRACT', p, pivot), n)
    new = g.vector_math('SUBTRACT', p, g.vector_math('SCALE', n, g.math('MULTIPLY', d, 2.)))
    reflected = g.set_position(g.realize_instances(geometry), new)
    result = _reverse_reflected_mesh_faces(g, reflected)
    return g.finalize_result(result)


def bounds(context, geometry):
    """Measure realized geometry and publish four named vector results."""
    g = Graph(context)
    n = g.create_node('GeometryNodeBoundBox', {'Geometry': g.realize_instances(geometry)})
    lo, hi = n.outputs['Min'], n.outputs['Max']
    outputs = {'min': lo, 'max': hi, 'size': g.vector_math('SUBTRACT', hi, lo), 'center': g.vector_math(
        'SCALE',
        g.vector_math('ADD', lo, hi),
        .5,
    )}
    return g.finalize_results({name: (socket, NFType.VECTOR) for name, socket in outputs.items()})


_ANCHOR_AXES = {'left': (0, 0.), 'right': (0, 1.), 'front': (1, 0.), 'back': (1, 1.), 'bottom': (2, 0.), 'top': (2, 1.)}


def _anchor_position(g, geometry, name):
    f = [.5, .5, .5]
    used = set()
    if name != 'center':
        for part in name.split('_'):
            if part not in _ANCHOR_AXES:
                raise ValueError('invalid anchor name: ' + name)
            axis, value = _ANCHOR_AXES[part]
            if axis in used:
                raise ValueError('conflicting anchor directions: ' + name)
            used.add(axis)
            f[axis] = value
    n = g.create_node('GeometryNodeBoundBox', {'Geometry': g.realize_instances(geometry)})
    lo, hi = g.separate_xyz(n.outputs['Min']), g.separate_xyz(n.outputs['Max'])
    return g.combine_xyz(
        *(a if t == 0. else b if t == 1. else g.math(
            'MULTIPLY',
            g.math('ADD', a, b),
            .5,
        ) for a, b, t in zip(lo, hi, f)),
    )


def anchor(context, geometry, name='center'):
    g = Graph(context)
    result = _anchor_position(g, geometry, name)
    return g.finalize_result(result, NFType.VECTOR)


def _align_to_anchors(g, geometry, target, source_anchor, target_anchor, axes, offset):
    if not axes or any(a not in 'XYZ' for a in axes) or len(set(axes)) != len(axes):
        raise ValueError('axes must contain unique letters from XYZ')
    delta = g.vector_math(
        'SUBTRACT',
        _anchor_position(g, target, target_anchor),
        _anchor_position(g, geometry, source_anchor),
    )
    delta = g.vector_math('ADD', delta, offset)
    if set(axes) != set('XYZ'):
        delta = g.vector_math('MULTIPLY', delta, tuple(float(a in axes) for a in 'XYZ'))
    return g.transform_geometry(geometry, translation=delta)


def align(context, geometry, target, source_anchor='center', target_anchor='center', axes='XYZ', offset=(0., 0., 0.)):
    g = Graph(context)
    result = _align_to_anchors(g, geometry, target, source_anchor, target_anchor, axes, offset)
    return g.finalize_result(result)


def attach(context, geometry, target, source_anchor='bottom', target_anchor='top', offset=(0., 0., 0.)):
    g = Graph(context)
    result = _align_to_anchors(g, geometry, target, source_anchor, target_anchor, 'XYZ', offset)
    return g.finalize_result(result)


_AXES = {'X': (1., 0., 0.), 'Y': (0., 1., 0.), 'Z': (0., 0., 1.)}


def _rotate_vector_by_rotation(g, vector, rotation):
    """Apply a rotation socket to a vector; omission means identity."""
    if rotation is None or isinstance(vector, (tuple, list)) and not any(vector):
        return vector
    return g.create_node_output('FunctionNodeRotateVector', {'Vector': vector, 'Rotation': rotation})


def _orientation_rotation(g, direction, up, twist, axis, up_axis):
    """Build a right-handed rotation with deterministic degenerate-axis fallback."""
    if axis not in _AXES or up_axis not in _AXES or axis == up_axis:
        raise ValueError('axis and up_axis must be distinct X, Y or Z axes')
    # A zero direction uses the corresponding global axis. Normalize the
    # reference before testing collinearity, so magnitude does not set the threshold.
    if isinstance(direction, (tuple, list)):
        length = math.hypot(*direction)
        d = tuple(v / length for v in direction) if length > 1e-8 else _AXES[axis]
    else:
        d = g.vector_math(
            'NORMALIZE',
            g.switch(
                'VECTOR',
                g.math('GREATER_THAN', g.vector_math('LENGTH', direction), 1e-8),
                false=_AXES[axis],
                true=direction,
            ),
        )
    if isinstance(up, (tuple, list)) and isinstance(d, (tuple, list)):
        length = math.hypot(*up)
        u = tuple(v / length for v in up) if length > 1e-8 else (0., 0., 0.)
        if abs(sum(a * b for a, b in zip(d, u))) > 1 - 1e-6 or length <= 1e-8:
            u = min(_AXES.values(), key=lambda v: abs(sum(a * b for a, b in zip(d, v))))
    else:
        u = g.vector_math('NORMALIZE', up)
        # Pick the global axis least parallel to the primary direction.
        x, y, z = (g.math('ABSOLUTE', v) for v in g.separate_xyz(d))
        fallback = g.switch('VECTOR', g.math('GREATER_THAN', x, y), false=(1., 0., 0.), true=(0., 1., 0.))
        fallback = g.switch(
            'VECTOR',
            g.math('LESS_THAN', z, g.math('MINIMUM', x, y)),
            false=fallback,
            true=(0., 0., 1.),
        )
        cross = g.vector_math('CROSS_PRODUCT', d, u)
        valid = g.boolean_math('AND', g.math('GREATER_THAN', g.vector_math('LENGTH', up), 1e-8),
                    g.math('GREATER_THAN', g.vector_math('LENGTH', cross), .0014142132))
        u = g.switch('VECTOR', valid, false=fallback, true=u)
    r = g.create_node_output(
        'FunctionNodeAxesToRotation',
        {'Primary Axis': d, 'Secondary Axis': u},
        primary_axis=axis,
        secondary_axis=up_axis,
    )
    if isinstance(twist, (float, int)) and twist == 0:
        return r
    return g.create_node_output(
        'FunctionNodeRotateRotation',
        {'Rotation': r, 'Rotate By': g.axis_angle_rotation(d, twist)},
        rotation_space='GLOBAL',
    )


def orient(context, direction=(0., 0., 1.), up=(0., 1., 0.), twist=0., axis='Z', up_axis='Y'):
    """Expose orientation as an ordinary native Rotation output."""
    g = Graph(context)
    result = _orientation_rotation(g, direction, up, twist, axis, up_axis)
    return g.finalize_result(result, NFType.ROTATION)


def _finalize_frame(g, origin, rotation):
    """Publish two named output sockets, materializing constant origin vectors."""
    if isinstance(origin, ExtensionBackendValue):
        origin = origin.socket
    if isinstance(rotation, ExtensionBackendValue):
        rotation = rotation.socket
    if isinstance(origin, (tuple, list)):
        origin = g.create_node_output('ShaderNodeCombineXYZ', dict(zip(('X', 'Y', 'Z'), origin)))
    return g.finalize_results({'origin': (origin, NFType.VECTOR), 'rotation': (rotation, NFType.ROTATION)})


def frame(context, origin=(0., 0., 0.), direction=(0., 0., 1.), up=(0., 1., 0.), twist=0., axis='Z', up_axis='Y'):
    """Construct a rigid frame from a position and oriented axes."""
    g = Graph(context)
    return _finalize_frame(g, origin, _orientation_rotation(g, direction, up, twist, axis, up_axis))


def compose_frames(context, parent_origin, parent_rotation, local_origin, local_rotation):
    """Compose rigid frames in parent-then-local order."""
    g = Graph(context)
    origin = g.vector_math('ADD', parent_origin, _rotate_vector_by_rotation(g, local_origin, parent_rotation))
    rotation = g.create_node_output(
        'FunctionNodeRotateRotation',
        {'Rotation': local_rotation, 'Rotate By': parent_rotation},
        rotation_space='GLOBAL',
    )
    return _finalize_frame(g, origin, rotation)


def inverse_frame(context, origin, rotation):
    """Invert a rotation and negate the origin in its inverse basis."""
    g = Graph(context)
    inv = g.create_node_output('FunctionNodeInvertRotation', {'Rotation': rotation})
    return _finalize_frame(g, _rotate_vector_by_rotation(g, g.vector_math('SCALE', origin, -1.), inv), inv)


def _apply_point_transform(g, point, translation, rotation, scale, pivot):
    """Map p to translation + pivot + R(S * (p - pivot))."""
    p = g.vector_math('SUBTRACT', point, pivot)
    if not (isinstance(scale, (tuple, list)) and tuple(scale) == (1., 1., 1.)):
        p = g.vector_math('MULTIPLY', p, scale)
    p = _rotate_vector_by_rotation(g, p, rotation)
    return g.vector_math('ADD', g.vector_math('ADD', p, pivot), translation)


def transform(context, geometry, translation=(0., 0., 0.), rotation=None, scale=(1., 1., 1.), pivot=(0., 0., 0.)):
    """Apply native TRS with a pivot and correct winding for reflected meshes."""
    g = Graph(context)
    # A single native component transform is sufficient: t = T(pivot=0).
    # Avoid calculating -pivot or rotating constants for an origin-centered call.
    offset = translation if isinstance(pivot, (tuple, list)) and not any(pivot) else _apply_point_transform(
        g,
        (0., 0., 0.),
        translation,
        rotation,
        scale,
        pivot,
    )
    geo = g.transform_geometry(geometry, translation=offset, rotation=rotation, scale=scale)
    x, y, z = g.separate_xyz(scale)
    reflected = g.math('LESS_THAN', g.math('MULTIPLY', g.math('MULTIPLY', x, y), z), 0.)
    if isinstance(reflected, (int, float, bool)) and not reflected:
        return g.finalize_result(geo)
    result = g.switch('GEOMETRY', reflected, false=geo, true=_reverse_reflected_mesh_faces(g, g.realize_instances(geo)))
    return g.finalize_result(result)


def transform_point(context, point, translation=(0., 0., 0.), rotation=None, scale=(1., 1., 1.), pivot=(0., 0., 0.)):
    """Evaluate a TRS point mapping on a uniform vector or a vector field."""
    g = Graph(context)
    out = _apply_point_transform(g, point, translation, rotation, scale, pivot)
    if isinstance(out, (tuple, list)):
        out = g.create_node_output('ShaderNodeCombineXYZ', dict(zip(('X', 'Y', 'Z'), out)))
    return g.finalize_result(out, NFType.VECTOR)
