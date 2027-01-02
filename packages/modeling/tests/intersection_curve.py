"""Real Blender regression tests for mesh-mesh intersection curves."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit

HEADER = """from packages import modeling as m
from packages import nodes

def main(shift: Vector = (0.7, 0.3, 0.4), tol: Float = 0.000001) -> Geometry:
"""


def evaluate(group, shift):
    obj = bpy.data.objects.new('intersection curve test', bpy.data.meshes.new('input'))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new('GN', 'NODES')
    modifier.node_group = group
    socket = next(s for s in group.interface.items_tree if s.item_type == 'SOCKET' and s.in_out == 'INPUT')
    getattr(modifier.properties.inputs, socket.identifier).value = shift
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        assert not list(modifier.node_warnings), [w.message for w in modifier.node_warnings]
        assert not mesh.polygons, 'Intersection must return curves, not faces'
        points = [v.co.copy() for v in mesh.vertices]
        assert all(math.isfinite(c) for p in points for c in p)
        neighbors = [set() for p in points]
        length = 0.0
        for edge in mesh.edges:
            i, j = edge.vertices
            assert j not in neighbors[i], 'Duplicate edge'
            size = (points[i] - points[j]).length
            assert size > 1e-8, 'Collapsed edge'
            length += size
            neighbors[i].add(j)
            neighbors[j].add(i)
        assert all(len(n) in (1, 2) for n in neighbors), 'Unexpected branch or loose point'
        remaining = set(range(len(points)))
        components = []
        while remaining:
            seed = remaining.pop()
            stack = [seed]
            part = {seed}
            while stack:
                for other in neighbors[stack.pop()] & remaining:
                    remaining.remove(other)
                    part.add(other)
                    stack.append(other)
            components.append(part)
        return points, dict(vertices=len(points), edges=len(mesh.edges),
                            components=len(components),
                            closed=sum(all(len(neighbors[i]) == 2 for i in part) for part in components),
                            length=length)
    finally:
        evaluated.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(original)


def point_set(points, expected):
    assert len(points) == len(expected), (points, expected)
    assert all(min((p-Vector(q)).length for q in expected) < 2e-5 for p in points)



def check_pipe_saddle(compiler):
    """Verify that the displayed welded tee remains one watertight solid."""
    source = (Path(__file__).resolve().parents[1] / 'examples' / 'pipe_saddle_joint.nf').read_text()
    group = compiler.create_expression_group(source, 'pipe_saddle_joint')
    obj = bpy.data.objects.new('pipe saddle check', bpy.data.meshes.new('input'))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new('GN', 'NODES')
    modifier.node_group = group
    inputs = {s.name: s.identifier for s in group.interface.items_tree
              if s.item_type == 'SOCKET' and s.in_out == 'INPUT'}
    defaults = {'Main Pipe Radius': 2.0, 'Main Pipe Length': 10.0,
                'Branch Pipe Radius': 1.2, 'Branch Pipe Length': 4.0,
                'Wall Thickness': .25, 'Branch Tilt (rad)': .2,
                'Weld Bead Radius': .14, 'Show Weld': True}
    cases = [{}, {'Branch Tilt (rad)': 0.0},
             {'Branch Tilt (rad)': .45, 'Branch Pipe Radius': .9},
             {'Main Pipe Radius': 2.5, 'Branch Pipe Length': 5.0, 'Wall Thickness': .3},
             {'Show Weld': False}]
    volumes = []
    records = []
    try:
        for params in cases:
            for key, value in (defaults | params).items():
                getattr(modifier.properties.inputs, inputs[key]).value = value
            obj.update_tag()
            bpy.context.view_layer.update()
            evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
            mesh = evaluated.to_mesh()
            bm = bmesh.new()
            try:
                assert not list(modifier.node_warnings), [w.message for w in modifier.node_warnings]
                bm.from_mesh(mesh)
                assert bm.faces and all(e.is_manifold and e.is_contiguous for e in bm.edges)
                # A single hollow tee has three openings (genus two).
                assert len(bm.verts)-len(bm.edges)+len(bm.faces) == -2
                visited = {next(iter(bm.verts))}
                stack = list(visited)
                while stack:
                    v = stack.pop()
                    for e in v.link_edges:
                        w = e.other_vert(v)
                        if w not in visited:
                            visited.add(w)
                            stack.append(w)
                assert len(visited) == len(bm.verts)
                audit = surface_audit(mesh)
                assert not any(audit[k] for k in ('nonfinite_vertices','zero_edges','degenerate_triangles','coplanar_overlaps','crossings')), audit
                volume = bm.calc_volume(signed=True)
                assert volume > 0
                volumes.append(volume)
                records.append(dict(case='pipe_saddle_joint', params=params, volume=volume, **audit))
            finally:
                bm.free()
                evaluated.to_mesh_clear()
        assert volumes[0] > volumes[-1], 'The weld toggle must change the solid'
    finally:
        original = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(original)
    print(f'PASS pipe_saddle_joint {len(cases)} configurations', flush=True)
    return records


def main():
    parser = argparse.ArgumentParser()
    for name in ('nodeforge', 'package', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.nodeforge.resolve().parent))
    from NodeForge.workflow import compiler
    from NodeForge.environment import packages
    records = []
    with tempfile.TemporaryDirectory() as directory:
        packages.set_packages_dir_for_tests(Path(directory))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge/'packages'/'nodes')
        bpy.ops.wm.read_factory_settings(use_empty=True)

        cube = 'm.cube(size=2)'
        translated = f'm.translate(geometry={cube}, offset=shift)'
        grid = 'nodes.grid(size_x=4, size_y=4, vertices_x=2, vertices_y=2).mesh'
        vertical = f'm.rotate(geometry={grid}, angle=1.5707963267948966, axis=(0,1,0))'
        partial = f'm.translate(geometry={grid}, offset=(2,0,0))'
        # (shift, components, closed, length, tolerance)
        default = (.7,.3,.4)
        offset_vertices = [(-.3,-.7,1),(-.3,1,1),(-.3,1,-.6),
                           (1,1,-.6),(1,-.7,-.6),(1,-.7,1)]
        main_pipe = 'm.rotate(geometry=m.cylinder(radius=2,height=10,segments=64),angle=1.5707963267948966,axis=(0,1,0))'
        branch = 'm.translate(geometry=m.cylinder(radius=1.2,height=4,segments=48),offset=(0,0,2))'
        saddle_samples = [Vector((1.2*math.cos(t),1.2*math.sin(t),
                                  math.sqrt(4-1.44*math.sin(t)**2)))
                          for t in (i*math.tau/2048 for i in range(2048))]
        saddle_length = sum((p-q).length for p,q in zip(saddle_samples,saddle_samples[1:]+saddle_samples[:1]))
        curved_sheet = 'm.parametric_surface(count_u=5,count_v=11,position=vector((position().x-0.5)*4,(position().y-0.5)*4,(position().y-0.5)*(position().y-0.5)*4))'
        sheet_cutter = f'm.translate(geometry={vertical}, offset=(0.25,0,0))'
        sheet_samples = [Vector((.25, y, y*y/4)) for y in (i*.4-2 for i in range(11))]
        sheet_length = sum((p-q).length for p,q in zip(sheet_samples,sheet_samples[1:]))
        cases = [
            ('offset_boxes', cube, translated, [(default,1,1,9.2,1e-5),
                 ((.2,.4,.6),1,1,9.6,1e-5), ((3,0,0),0,0,0,1e-5),
                 ((2,0,0),0,0,0,1e-5), ((2,2,0),0,0,0,1e-5),
                 ((2,2,2),0,0,0,1e-5), ((0,0,0),0,0,0,1e-5),
                 ((.7,0,0),0,0,0,1e-5)]),
            ('reversed_boxes', translated, cube, [(default,1,1,9.2,1e-5)]),
            ('contained', cube, 'm.cube(size=1)', [(default,0,0,0,1e-5)]),
            ('plane_cut', cube, grid, [(default,1,1,8,1e-5)]),
            ('finite_plane_cut', cube, partial, [(default,1,0,4,1e-5)]),
            ('open_sheets', grid, vertical, [(default,1,0,4,1e-5)]),
            ('open_sheets_flipped', grid, f'nodes.flip_faces(mesh={vertical})', [(default,1,0,4,1e-5)]),
            ('sphere_cylinder', 'm.sphere(radius=2,segments=64,rings=32)',
                 'm.cylinder(radius=1,height=6,segments=64)', [(default,2,2,4*math.pi,.04)]),
            ('cylinder_saddle', main_pipe, branch, [(default,1,1,saddle_length,.04)]),
            ('curved_open_sheet', curved_sheet, sheet_cutter, [(default,1,0,sheet_length,1e-4)]),
            ('tube_plane', 'm.tube(outer_radius=2,inner_radius=1,height=3,segments=32)',
                 'nodes.grid(size_x=6,size_y=6,vertices_x=2,vertices_y=2).mesh', [(default,2,2,192*math.sin(math.pi/32),1e-4)]),
            ('multiple_islands', f'm.linear_pattern(geometry={cube},count=2,offset=(4,0,0))',
                 'nodes.grid(size_x=12,size_y=4,vertices_x=2,vertices_y=2).mesh', [(default,2,2,16,1e-5)]),
            ('mixed_components', f'join([{cube},m.circle(radius=3)])', translated, [(default,1,1,9.2,1e-5)]),
            ('curve_only', 'm.circle(radius=3)', cube, [(default,0,0,0,1e-5)]),
        ]
        for grouped in (False, True):
            option = ', __inline__=False' if grouped else ''
            for name, a, b, variations in cases:
                source = HEADER+f'    result = m.intersection_curve(a={a}, b={b}, tolerance=tol{option})\n    return nodes.curve_to_mesh(curve=result)\n'
                group = compiler.create_expression_group(source, name+str(grouped))
                for shift, count, closed, length, tolerance in variations:
                    points, result = evaluate(group, shift)
                    assert result['components'] == count and result['closed'] == closed, (name,result)
                    assert abs(result['length']-length) < tolerance, (name,result,length)
                    if not count:
                        assert not points and not result['edges']
                    if name in ('offset_boxes','reversed_boxes','mixed_components') and shift == default:
                        point_set(points, offset_vertices)
                    if name == 'sphere_cylinder':
                        assert all(abs(math.hypot(p.x,p.y)-1)<.002 and abs(abs(p.z)-math.sqrt(3))<.02 for p in points)
                    if name == 'cylinder_saddle':
                        assert all(abs(math.hypot(p.x,p.y)-1.2)<.004 and abs(math.hypot(p.y,p.z)-2)<.004 and p.z>0 for p in points)
                    if name == 'curved_open_sheet':
                        assert all(abs(p.x-.25)<1e-5 and abs(p.z-p.y*p.y/4)<.011 for p in points)
                    if name.startswith('open_sheets'):
                        assert all(abs(p.x)<1e-5 and abs(p.z)<1e-5 for p in points)
                        assert abs(min(p.y for p in points)+2)<1e-5 and abs(max(p.y for p in points)-2)<1e-5
                    records.append(dict(case=name, grouped=grouped, shift=shift, **result))
                print('PASS', name, grouped, flush=True)
        records.extend(check_pipe_saddle(compiler))
    (args.output/'intersection_curve.json').write_text(json.dumps(records,indent=2))
    print(f'SUMMARY {len(records)} evaluations passed', flush=True)


if __name__ == '__main__':
    main()
