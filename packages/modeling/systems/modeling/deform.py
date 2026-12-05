"""Position-field deformations in an axial coordinate system."""
import math
from .graph import Graph


def _deformation_disabled(influence, selection):
    """Skip a statically inactive deformation without even realizing instances."""
    return ((isinstance(influence, (int, float)) and influence <= 0)
            or (isinstance(selection, (bool, int, float)) and not selection))


def _unit_deform_axis(g, axis):
    """Normalize an axis and provide a validity mask, even for runtime zero axes."""
    if isinstance(axis, (tuple, list)):
        length = math.hypot(*axis)
        return (tuple(v / length for v in axis), True) if length > 1e-8 else ((0., 0., 1.), False)
    length = g.vector_math('LENGTH', axis)
    return g.vector_math('NORMALIZE', axis), g.math('GREATER_THAN', length, 1e-8)


def _axial_domain(g, axis, pivot, start, end):
    """Evaluate relative point, axial coordinate, radial vector and clamped distance."""
    axis, valid_axis = _unit_deform_axis(g, axis)
    p = g.position_field()
    q = g.vector_math('SUBTRACT', p, pivot)
    h = g.vector_math('DOT_PRODUCT', q, axis)
    radial = g.vector_math('SUBTRACT', q, g.vector_math('SCALE', axis, h))
    span = g.math('SUBTRACT', end, start)
    valid = g.boolean_math('AND', valid_axis, g.math('GREATER_THAN', span, 1e-8))
    dist = g.math('SUBTRACT', h, start)
    x = g.math('MINIMUM', g.math('MAXIMUM', dist, 0.), span)
    t = g.math('DIVIDE', x, span)
    return axis, valid, h, radial, span, dist, x, t


def _apply_deformation(g, geometry, target, influence, selection, valid=True):
    """Blend final and original positions in one point field evaluation."""
    if valid is False or _deformation_disabled(influence, selection):
        return geometry
    selected = g.boolean_math('AND', selection, valid)
    if isinstance(influence, (int, float)):
        weight = min(max(influence, 0.), 1.)
    else:
        weight = g.math('MINIMUM', g.math('MAXIMUM', influence, 0.), 1.)
    if weight != 1.:
        target = g.vector_math(
            'ADD',
            g.position_field(),
            g.vector_math('SCALE', g.vector_math('SUBTRACT', target, g.position_field()), weight),
        )
    return g.create_node_output(
        'GeometryNodeSetPosition',
        {'Geometry': g.realize_instances(geometry), 'Selection': selected, 'Position': target},
    )


def _static_invalid_axis_span(axis, start, end):
    """Recognize an invalid detached span or axis without creating field nodes."""
    return (isinstance(axis, (tuple, list)) and math.hypot(*axis) <= 1e-8
            or isinstance(start, (int, float)) and isinstance(end, (int, float)) and end - start <= 1e-8)


def twist(context, geometry, angle=0., axis=(0., 0., 1.), pivot=(0., 0., 0.), start=0., end=1., influence=1., selection=True):
    """Rotate each cross-section between fixed axial limits, preserving axial height."""
    g = Graph(context)
    if (isinstance(angle, (int, float)) and angle == 0 or _deformation_disabled(influence, selection)
            or _static_invalid_axis_span(axis, start, end)):
        return g.finalize_result(geometry)
    a, valid, h, radial, _, _, _, t = _axial_domain(g, axis, pivot, start, end)
    theta = g.math('MULTIPLY', angle, t)
    r = g.rotate_vector(radial, a, theta)
    target = g.vector_math('ADD', g.position_field(), g.vector_math('SUBTRACT', r, radial))
    result = _apply_deformation(g, geometry, target, influence, selection, valid)
    return g.finalize_result(result)


def taper(context, geometry, factor=1., axis=(0., 0., 1.), pivot=(0., 0., 0.), start=0., end=1., influence=1., selection=True):
    """Apply isotropic radial section scaling using a clamped axial ramp."""
    g = Graph(context)
    if (isinstance(factor, (int, float)) and (factor <= 0 or factor == 1) or _deformation_disabled(
        influence,
        selection,
    )
            or _static_invalid_axis_span(axis, start, end)):
        return g.finalize_result(geometry)
    a, valid, h, radial, _, _, _, t = _axial_domain(g, axis, pivot, start, end)
    if not isinstance(factor, (int, float)):
        valid = g.boolean_math('AND', valid, g.math('GREATER_THAN', factor, 0.))
    # Interpolate the scale directly rather than subtracting nearly equal
    # radial vectors when factor is close to zero.
    scale = g.math('ADD', g.math('SUBTRACT', 1., t), g.math('MULTIPLY', factor, t))
    axial = g.vector_math('ADD', pivot, g.vector_math('SCALE', a, h))
    target = g.vector_math('ADD', axial, g.vector_math('SCALE', radial, scale))
    result = _apply_deformation(g, geometry, target, influence, selection, valid)
    return g.finalize_result(result)


def _bend_direction(g, axis, direction):
    """Project direction onto the normal plane; reject collinear directions."""
    if isinstance(axis, (tuple, list)) and isinstance(direction, (tuple, list)):
        length = math.hypot(*direction)
        if length <= 1e-8:
            return (0., 0., 0.), False
        d = tuple(v / length for v in direction)
        dot = sum(a * b for a, b in zip(axis, d))
        normal = tuple(dv - dot * av for dv, av in zip(d, axis))
        n = math.hypot(*normal)
        return (tuple(v / n for v in normal), True) if n > 1e-6 else ((0., 0., 0.), False)
    d, valid = _unit_deform_axis(g, direction)
    normal = g.vector_math('SUBTRACT', d, g.vector_math('SCALE', axis, g.vector_math('DOT_PRODUCT', d, axis)))
    valid = g.boolean_math('AND', valid, g.math('GREATER_THAN', g.vector_math('LENGTH', normal), 1e-6))
    return g.vector_math('NORMALIZE', normal), valid


def _stable_arc(g, theta, x):
    """Compute x*sin(theta)/theta and x*(1-cos(theta))/theta stably near zero."""
    tiny = g.math('LESS_THAN', g.math('ABSOLUTE', theta), 1e-4)
    sinc = g.switch('FLOAT', tiny, false=g.math('DIVIDE', g.math('SINE', theta), theta), true=1.)
    half = g.math('MULTIPLY', theta, .5)
    sine_half = g.math('SINE', half)
    cosc = g.switch(
        'FLOAT',
        tiny,
        false=g.math('DIVIDE', g.math('MULTIPLY', 2., g.math('MULTIPLY', sine_half, sine_half)), theta),
        true=half,
    )
    return g.math('MULTIPLY', x, sinc), g.math('MULTIPLY', x, cosc)


def bend(context, geometry, angle=0., axis=(0., 0., 1.), direction=(1., 0., 0.), pivot=(0., 0., 0.), start=0., end=1., influence=1., selection=True):
    """Map the neutral axis to a circular arc, then rotate and extend cross-sections."""
    g = Graph(context)
    if (isinstance(angle, (int, float)) and angle == 0 or _deformation_disabled(influence, selection)
            or _static_invalid_axis_span(axis, start, end)):
        return g.finalize_result(geometry)
    a, valid, h, radial, span, dist, x, t = _axial_domain(g, axis, pivot, start, end)
    d, valid_dir = _bend_direction(g, a, direction)
    if valid_dir is False:
        return g.finalize_result(geometry)
    valid = g.boolean_math('AND', valid, valid_dir)
    theta = g.math('MULTIPLY', angle, t)
    z, y = _stable_arc(g, theta, x)
    base = g.vector_math('ADD', pivot, g.vector_math('SCALE', a, start))
    arc = g.vector_math('ADD', g.vector_math('SCALE', a, z), g.vector_math('SCALE', d, y))
    tail = g.vector_math('SCALE', a, g.math('SUBTRACT', dist, x))
    cross = g.vector_math('CROSS_PRODUCT', a, d)
    rotated = g.rotate_vector(g.vector_math('ADD', radial, tail), cross, theta)
    target = g.vector_math('ADD', g.vector_math('ADD', base, arc), rotated)
    result = _apply_deformation(g, geometry, target, influence, selection, valid)
    return g.finalize_result(result)


def displace(context, geometry, offset=(0., 0., 0.), influence=1., selection=True):
    """Translate selected realized points by an offset vector field."""
    g = Graph(context)
    if (isinstance(offset, (tuple, list)) and not any(offset) or _deformation_disabled(influence, selection)):
        return g.finalize_result(geometry)
    weight = min(max(influence, 0.), 1.) if isinstance(influence, (int, float)) else g.math(
        'MINIMUM',
        g.math('MAXIMUM', influence, 0.),
        1.,
    )
    delta = g.vector_math('SCALE', offset, weight)
    result = g.create_node_output(
        'GeometryNodeSetPosition',
        {'Geometry': g.realize_instances(geometry), 'Selection': selection, 'Offset': delta},
    )
    return g.finalize_result(result)
