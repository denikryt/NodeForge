"""Mesh Boolean operations, bevels and subtractive features."""
import math
from .graph import Graph
from .forming import _extrude_single


def _boolean_mesh(g, a, b, operation, solver):
    """Realize inputs and perform a native mesh Boolean."""
    a, b = g.realize_instances(a), g.realize_instances(b)
    if solver not in ('EXACT', 'FLOAT', 'MANIFOLD'):
        raise ValueError('solver must be EXACT, FLOAT or MANIFOLD')
    n = g.create_node('GeometryNodeMeshBoolean', operation=operation, solver=solver)
    if operation == 'DIFFERENCE':
        g.set_input(n.inputs['Mesh 1'], a)
        g.set_input(n.inputs['Mesh 2'], b)
    else:
        socket = next(s for s in n.inputs if s.enabled and s.type == 'GEOMETRY')
        g.set_input(socket, a)
        g.set_input(socket, b)
    return n.outputs['Mesh']


def _boolean(context, a, b, operation, solver):
    g = Graph(context)
    result = _boolean_mesh(g, a, b, operation, solver)
    return g.finalize_result(result)


def union(context, a, b, solver='EXACT'):
    """Boolean union."""
    return _boolean(context, a, b, 'UNION', solver)


def difference(context, a, b, solver='EXACT'):
    """Boolean subtraction."""
    return _boolean(context, a, b, 'DIFFERENCE', solver)


def intersection(context, a, b, solver='EXACT'):
    """Boolean intersection."""
    return _boolean(context, a, b, 'INTERSECT', solver)


def _bevel(context, geometry, offset, segments, selection, *, radius=False):
    """Native Mesh Bevel in edge mode with uniform offset and circular profile."""
    g = Graph(context)
    geometry = g.realize_instances(geometry)
    if isinstance(
        selection,
        (bool, int, float),
    ) and not selection or isinstance(offset, (int, float)) and offset <= 0:
        return g.finalize_result(geometry)
    theta = g.create_node_output('GeometryNodeInputMeshEdgeAngle', output='Unsigned Angle')
    sharp = g.math('GREATER_THAN', theta, .0001)
    if isinstance(selection, (bool, int, float)) and selection:
        selection = sharp
    else:
        selection = g.create_node_output('FunctionNodeBooleanMath', {0: selection, 1: sharp}, operation='AND')
    if not isinstance(offset, (int, float)):
        offset = g.math('MAXIMUM', offset, 0.)
        selection = g.create_node_output(
            'FunctionNodeBooleanMath',
            {0: selection, 1: g.math('GREATER_THAN', offset, 0.)},
            operation='AND',
        )
    if radius:
        theta = g.math('MINIMUM', theta, math.pi - .001)
        offset = g.math('MULTIPLY', offset, g.math('TANGENT', g.math('MULTIPLY', theta, .5)))
        segments = g.integer_math('MAXIMUM', segments, 2)
    # Edge mode uses four offsets, not the vertex-mode Offset socket.
    inputs = {'Mesh': geometry, 'Selection': selection, 'Affect Kind': 'Edges', 'Segments': segments, 'Shape': .5}
    inputs.update(
        {name: offset for name in ('Start Left Offset', 'Start Right Offset', 'End Left Offset', 'End Right Offset')},
    )
    result = g.create_node_output('GeometryNodeMeshBevel', inputs)
    return g.finalize_result(result)


def fillet(context, geometry, radius=.05, segments=4, selection=True):
    """Segmented circular bevel with dihedral-dependent tangent setback."""
    return _bevel(context, geometry, radius, segments, selection, radius=True)


def chamfer(context, geometry, distance=.05, selection=True):
    """Single-segment edge bevel."""
    return _bevel(context, geometry, distance, 1, selection)


def _place_along_axis(g, geometry, axis, origin):
    if isinstance(axis, (tuple, list)) and tuple(axis) == (0., 0., 1.):
        return g.transform_geometry(geometry, translation=origin)
    rotation = g.create_node_output('FunctionNodeAlignRotationToVector', {'Vector': axis}, axis='Z')
    return g.transform_geometry(geometry, translation=origin, rotation=rotation)


def hole(context, geometry, radius=.1, depth=1., origin=(0., 0., 0.), axis=(0., 0., 1.), segments=64, solver='EXACT'):
    g = Graph(context)
    cutter = g.create_node_output(
        'GeometryNodeMeshCylinder',
        {'Radius': radius, 'Depth': depth, 'Vertices': g.integer_math('MAXIMUM', segments, 3)},
        fill_type='NGON',
    )
    cutter = g.transform_geometry(cutter, translation=g.combine_xyz(z=g.math('MULTIPLY', depth, .5)))
    cutter = _place_along_axis(g, cutter, axis, origin)
    result = _boolean_mesh(g, geometry, cutter, 'DIFFERENCE', solver)
    valid = g.math('MULTIPLY', g.math('GREATER_THAN', radius, 0.), g.math('GREATER_THAN', depth, 0.))
    result = g.switch('GEOMETRY', valid, false=geometry, true=result)
    return g.finalize_result(result)


def pocket(context, geometry, profile, depth=1., origin=(0., 0., 0.), axis=(0., 0., 1.), solver='EXACT'):
    g = Graph(context)
    cutter = _place_along_axis(g, _extrude_single(g, profile, height=depth), axis, origin)
    result = _boolean_mesh(g, geometry, cutter, 'DIFFERENCE', solver)
    result = g.switch('GEOMETRY', g.math('GREATER_THAN', depth, 0.), false=geometry, true=result)
    return g.finalize_result(result)
