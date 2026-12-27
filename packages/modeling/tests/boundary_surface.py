"""Characterize boundary-constrained surfaces in evaluated native Blender meshes."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit


def sample(points, factor):
    """Independent arc-length interpolation of a piecewise linear boundary."""
    points = [Vector(p) for p in points]
    lengths = [(b - a).length for a, b in zip(points, points[1:])]
    distance = factor * sum(lengths)
    for a, b, length in zip(points, points[1:], lengths):
        if distance <= length:
            return a.lerp(b, distance / length)
        distance -= length
    return points[-1]


def boundaries(amplitude, gap=0.0):
    return (
        [(0, 0, 0), (1, 0, amplitude), (4, 0, 0)],
        [(0, 3, 1), (2, 3, 1 + amplitude * 0.5), (4, 3, 1)],
        [(0, 0, gap), (0, 1, 0.2 + amplitude * 0.3), (0, 3, 1)],
        [(4, 0, 0), (4, 3, 1)],
    )


def expected_point(curves, u, v):
    bottom, top, left, right = curves
    horizontal = sample(bottom, u).lerp(sample(top, u), v)
    vertical = sample(left, v).lerp(sample(right, v), u)
    bilinear = Vector(bottom[0]).lerp(Vector(bottom[-1]), u).lerp(
        Vector(top[0]).lerp(Vector(top[-1]), u), v)
    return horizontal + vertical - bilinear


HEADER = """from packages import modeling as m
from packages import nodes

def main(nu: Int = 9, nv: Int = 7, amp: Float = 0.7,
         gap: Float = 0.0, tol: Float = 0.00001) -> Geometry:
    bottom = m.polyline([(0, 0, 0), vector(1, 0, amp), (4, 0, 0)])
    top = m.polyline([(0, 3, 1), vector(2, 3, 1 + amp * 0.5), (4, 3, 1)])
    left = m.polyline([vector(0, 0, gap), vector(0, 1, 0.2 + amp * 0.3), (0, 3, 1)])
    right = nodes.curve_line(start=(4, 0, 0), end=(4, 3, 1))
"""


def fixture(compiler, source, name):
    group = compiler.create_expression_group(source, name)
    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name + '_input'))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('Geometry Nodes', 'NODES')
    mod.node_group = group
    return obj, mod


def evaluate(obj, mod, parameters, *, valid=True, verify_positions=True, input_values=None):
    inputs = {s.name: s for s in mod.node_group.interface.items_tree
              if s.item_type == 'SOCKET' and s.in_out == 'INPUT'}
    for name, value in (parameters if input_values is None else input_values).items():
        getattr(mod.properties.inputs, inputs[name].identifier).value = value
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        result = dict(vertices=len(mesh.vertices), edges=len(mesh.edges), faces=len(mesh.polygons),
                      boundary_edges=sum(e.is_boundary for e in bm.edges),
                      bad_winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                      **surface_audit(mesh))
        if not valid:
            assert not any(result[k] for k in ('vertices', 'edges', 'faces')), result
            return result
        assert not any(result[k] for k in ('bad_winding', 'nonfinite_vertices', 'degenerate_triangles',
                                          'zero_edges', 'coplanar_overlaps', 'crossings')), result
        nu, nv = max(2, parameters['nu']), max(2, parameters['nv'])
        assert result['vertices'] == nu * nv, result
        assert result['faces'] == (nu - 1) * (nv - 1), result
        assert result['edges'] == (nu - 1) * nv + (nv - 1) * nu, result
        assert result['boundary_edges'] == 2 * (nu + nv - 2), result
        assert all(len(face.vertices) == 4 and face.normal.z > 0 for face in mesh.polygons), result
        if verify_positions:
            curves = boundaries(parameters['amp'], parameters['gap'])
            errors = []
            boundary_errors = []
            for i in range(nu):
                for j in range(nv):
                    u, v = i / (nu - 1), j / (nv - 1)
                    actual = mesh.vertices[i * nv + j].co
                    expected = expected_point(curves, u, v)
                    errors.append((actual - expected).length)
                    if i in (0, nu - 1) or j in (0, nv - 1):
                        if parameters['gap'] == 0:
                            bottom, top, left, right = curves
                            if i == 0:
                                boundary_errors.append((actual - sample(left, v)).length)
                            if i == nu - 1:
                                boundary_errors.append((actual - sample(right, v)).length)
                            if j == 0:
                                boundary_errors.append((actual - sample(bottom, u)).length)
                            if j == nv - 1:
                                boundary_errors.append((actual - sample(top, u)).length)
            result['max_position_error'] = max(errors)
            result['max_boundary_error'] = max(boundary_errors, default=0.0)
            assert max(errors) < 3e-5 and result['max_boundary_error'] < 3e-5, result
        return result
    finally:
        bm.free()
        evaluated.to_mesh_clear()


def main():
    parser = argparse.ArgumentParser()
    for arg in ('nodeforge', 'package', 'output'):
        parser.add_argument('--' + arg, type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.nodeforge.resolve().parent))
    from NodeForge.workflow import compiler
    from NodeForge.environment import packages
    records = []
    with tempfile.TemporaryDirectory() as directory:
        packages.set_packages_dir_for_tests(Path(directory))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for grouped in (False, True):
            suffix = '_grouped' if grouped else '_inline'
            options = ', __inline__=False' if grouped else ''
            call = '    return m.surface_from_boundaries(bottom, top, left, right, nu, nv, tol' + options + ')\n'
            cases = {
                'valid': ('', [
                    (9, 7, .7, 0., 1e-5, True),
                    (15, 11, 1.2, 0., 1e-5, True),
                    (1, 0, 0., 0., 1e-5, True),
                    (6, 8, .2, .0001, .001, True),
                    (6, 8, .2, .0001, .00001, False),
                    (9, 7, .7, 0., 1e-5, True),
                ]),
                'reversed': ('    left = nodes.reverse_curve(curve=left)\n', [(9, 7, .7, 0., 1e-5, False)]),
                'cyclic': ('    left = nodes.set_spline_cyclic(geometry=left, cyclic=True)\n', [(9, 7, .7, 0., 1e-5, False)]),
                'multiple': ('    left = join([left, right])\n', [(9, 7, .7, 0., 1e-5, False)]),
                'mesh': ('    left = m.box()\n', [(9, 7, .7, 0., 1e-5, False)]),
                'zero_length': ('    left = nodes.curve_line(start=(0, 0, 0), end=(0, 0, 0))\n', [(9, 7, .7, 0., 1e-5, False)]),
            }
            for name, (body, variations) in cases.items():
                obj, mod = fixture(compiler, HEADER + body + call, name + suffix)
                for nu, nv, amp, gap, tol, valid in variations:
                    params = dict(nu=nu, nv=nv, amp=amp, gap=gap, tol=tol)
                    result = evaluate(obj, mod, params, valid=valid)
                    records.append(dict(case=name + suffix, inputs=params, valid=valid, geometry=result))
                bpy.data.objects.remove(obj, do_unlink=True)
                print('PASS', name + suffix, flush=True)
        # Exercise evaluated native Bezier boundaries independently of the example catalog.
        source = '''from packages import modeling as m
from packages import nodes

def bezier_patch(nu: Int = 33, nv: Int = 25, rise: Float = 1.8) -> Geometry:
    bottom = nodes.quadratic_b_zier(start=(0, 0, 0), middle=vector(2, 0, rise), end=(4, 0, 0), resolution=64)
    top = nodes.quadratic_b_zier(start=(0, 3, 0), middle=(2, 3, 0.5), end=(4, 3, 0), resolution=64)
    left = nodes.curve_line(start=(0, 0, 0), end=(0, 3, 0))
    right = nodes.curve_line(start=(4, 0, 0), end=(4, 3, 0))
    return m.surface_from_boundaries(bottom=bottom, top=top, left=left, right=right, count_u=nu, count_v=nv, __inline__=False)
'''
        obj, mod = fixture(compiler, source, 'bezier_patch')
        for nu, nv, rise in [(33, 25, 1.8), (19, 13, .6)]:
            result = evaluate(
                obj, mod, dict(nu=nu, nv=nv), verify_positions=False,
                input_values={'nu': nu, 'nv': nv, 'rise': rise},
            )
            records.append(dict(case='bezier_patch', geometry=result))
        bpy.data.objects.remove(obj, do_unlink=True)
    (args.output / 'boundary_surface.json').write_text(json.dumps(records, indent=2))
    print(f'PASS: {len(records)} evaluated parameter sets', flush=True)


if __name__ == '__main__':
    main()
