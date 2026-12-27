"""Evaluate orthogonal projection, planar topology and downstream solids."""
import argparse
import math
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit


def count_components(vertices, neighbors):
    remaining = set(vertices)
    count = 0
    while remaining:
        count += 1
        pending = [remaining.pop()]
        while pending:
            for other in neighbors(pending.pop()):
                if other in remaining:
                    remaining.remove(other)
                    pending.append(other)
    return count


def evaluate(group, parameters=None, *, area=None, components=1, holes=0,
             solid=False, samples=(), bounds=None):
    obj = bpy.data.objects.new('projection test', bpy.data.meshes.new('input'))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new('GN', 'NODES')
    modifier.node_group = group
    for socket in group.interface.items_tree:
        if socket.item_type == 'SOCKET' and socket.in_out == 'INPUT':
            if socket.name in (parameters or {}):
                getattr(modifier.properties.inputs, socket.identifier).value = parameters[socket.name]
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        assert not modifier.node_warnings, [w.message for w in modifier.node_warnings]
        bm.from_mesh(mesh)
        if components == 0:
            assert not bm.verts and not bm.edges and not bm.faces
            return
        assert bm.faces and all(v.link_faces for v in bm.verts)
        assert all(e.link_faces and len(e.link_faces) <= 2 for e in bm.edges)
        assert all(not e.is_manifold or e.is_contiguous for e in bm.edges)
        assert count_components(bm.verts, lambda v: (e.other_vert(v) for e in v.link_edges)) == components
        euler = len(bm.verts) - len(bm.edges) + len(bm.faces)
        if solid:
            assert all(e.is_manifold for e in bm.edges)
            assert euler == 2 * (components - holes), euler
            measured = bm.calc_volume(signed=True)
        else:
            assert all(f.normal.z > .999 for f in bm.faces)
            assert all(abs(v.co.z) < 1e-6 for v in bm.verts)
            boundary = {v for e in bm.edges if e.is_boundary for v in e.verts}
            assert all(sum(e.is_boundary for e in v.link_edges) == 2 for v in boundary)
            assert count_components(boundary, lambda v: (
                e.other_vert(v) for e in v.link_edges if e.is_boundary)) == components + holes
            assert euler == components - holes, euler
            measured = sum(f.calc_area() for f in bm.faces)
        audit = surface_audit(mesh)
        assert not any(audit[k] for k in ('nonfinite_vertices', 'degenerate_triangles',
                                          'zero_edges', 'coplanar_overlaps', 'crossings')), audit
        assert measured > 0
        if area is not None:
            assert math.isclose(measured, area, rel_tol=2e-5, abs_tol=1e-9), (measured, area)
        if bounds is not None:
            for axis, (low, high) in enumerate(zip(*bounds)):
                assert abs(min(v.co[axis] for v in bm.verts) - low) < 1e-5
                assert abs(max(v.co[axis] for v in bm.verts) - high) < 1e-5
        if samples:
            tree = BVHTree.FromBMesh(bm)
            for x, y, covered in samples:
                assert (tree.ray_cast((x, y, 10), (0, 0, -1))[0] is not None) == covered, (x, y)
        return measured
    finally:
        bm.free()
        evaluated.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(original)


def main():
    parser = argparse.ArgumentParser()
    for name in ('nodeforge', 'package'):
        parser.add_argument('--' + name, type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    sys.path.insert(0, str(args.nodeforge.resolve().parent))
    from NodeForge.workflow import compiler
    from NodeForge.environment import packages

    circle_area = 16 * math.sin(math.tau / 32)
    cube = 'm.cube(size=2)'
    sphere = 'm.sphere(radius=2, segments=32, rings=16)'
    tube = 'm.tube(outer_radius=2, inner_radius=1, height=3, segments=32)'
    grid = 'nodes.grid(size_x=2, size_y=3, vertices_x=4, vertices_y=5).mesh'
    # The oblique sphere/tube and overlapping sphere areas are independent
    # convex-hull / convex-polygon clipping references for the 32-sided input.
    cases = [
        ('cube', cube, {}, dict(area=4, bounds=((-1,-1,0),(1,1,0)))),
        ('tube', tube, {}, dict(area=3*circle_area, holes=1, samples=[(0,0,False),(1.5,0,True)])),
        ('islands', f'join([{cube}, m.translate(geometry={cube}, offset=(3,0,2))])',
         {}, dict(area=8, components=2)),
        ('overlap', f'join([{cube}, m.translate(geometry={cube}, offset=(1,0,4))])', {}, dict(area=6)),
        ('coincident', f'join([{cube}, m.translate(geometry={cube}, offset=(0,0,3))])', {}, dict(area=4)),
        ('crossing', 'join([m.box(width=6,depth=2,height=1), m.translate(geometry=m.box(width=2,depth=6,height=1),offset=(0,0,2))])',
         {}, dict(area=20, samples=[(0,2,True),(2,0,True),(1.5,1.5,False)])),
        ('side', 'm.box(width=2,depth=3,height=4)', {'plane_normal':(1,0,0)}, dict(area=12)),
        ('diagonal', cube, {'plane_normal':(1,1,1)}, dict(area=4*math.sqrt(3))),
        ('back', cube, {'plane_normal':(0,0,-1)}, dict(area=4)),
        ('open_grid', grid, {}, dict(area=6)),
        ('edge_on', grid, {'plane_normal':(1,0,0)}, dict(components=0)),
        ('tilted_sheet', f'm.rotate(geometry={grid},angle=pi/3,axis=(1,0,0))', {}, dict(area=3)),
        ('sphere', sphere, {}, dict(area=4*circle_area)),
        ('sphere_oblique', sphere, {'plane_normal':(1,2,3)}, dict(area=12.4634735295)),
        ('overlapping_spheres', f'join([{sphere},m.translate(geometry={sphere},offset=(1.5,0,3))])',
         {}, dict(area=18.3219325667)),
        ('oblique_tube', 'm.tube(outer_radius=2,inner_radius=1,height=1,segments=32)',
         {'plane_normal':(1,0,2)}, dict(area=11.0468812652, holes=1)),
        ('covered_hole', f'join([{tube},m.translate(geometry=m.cylinder(radius=1.1,height=1,segments=32),offset=(0,0,3))])',
         {}, dict(area=4*circle_area, samples=[(0,0,True)])),
        ('nested_island', f'join([{tube},m.cylinder(radius=.4,height=1,segments=32)])',
         {}, dict(area=3.16*circle_area, components=2, holes=1, samples=[(0,0,True),(.7,0,False)])),
        ('curve_only', 'm.circle(radius=2)', {}, dict(components=0)),
        ('zero_normal', cube, {'plane_normal':(0,0,0)}, dict(components=0)),
        ('parallel_up', 'm.box(width=2,depth=3,height=4)', {'plane_normal':(0,1,0)}, dict(area=8)),
        ('rotated_up', 'm.box(width=2,depth=4,height=3)', {'up':(1,0,0)},
         dict(area=8, bounds=((-2,-1,0),(2,1,0)))),
        ('offset', f'm.translate(geometry={cube},offset=(4,5,6))', {'origin':(4,5,6)},
         dict(area=4, bounds=((-1,-1,0),(1,1,0)))),
        ('instances', 'm.linear_pattern(geometry=m.cube(size=1),count=3,offset=(2,0,0),realize=False)',
         {}, dict(area=3, components=3)),
        ('small', 'm.cube(size=.001)', {}, dict(area=1e-6)),
        ('far_origin', f'm.translate(geometry={cube},offset=(10000,10000,10000))',
         {'origin':(10000,10000,10000)}, dict(area=4)),
        ('touch_edge', f'join([{cube},m.translate(geometry={cube},offset=(2,0,3))])',
         {}, dict(area=8)),
    ]
    header = ('from packages import modeling as m\nfrom packages import nodes\n'
              'def main(origin: Vector=(0,0,0), plane_normal: Vector=(0,0,1), up: Vector=(0,1,0)) -> Geometry:\n')
    with tempfile.TemporaryDirectory() as directory:
        packages.set_packages_dir_for_tests(Path(directory))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for grouped in (False, True):
            inline = ', __inline__=False' if grouped else ''
            for name, geometry, parameters, expected in cases:
                source = header + f'    return m.project_profile(geometry={geometry}, origin=origin, normal=plane_normal, up=up{inline})\n'
                group = compiler.create_expression_group(source, name)
                value = evaluate(group, parameters, **expected)
                print('PASS', name, 'grouped' if grouped else 'inline', value, flush=True)
            source = header + f'    profile = m.project_profile(geometry={tube}, origin=origin, normal=plane_normal, up=up{inline})\n'
            source += '    return m.extrude(profile=profile,height=.5,profile_mode="REGION")\n'
            group = compiler.create_expression_group(source, 'extruded projection')
            evaluate(group, area=1.5*circle_area, holes=1, solid=True)
            print('PASS extruded projection', grouped, flush=True)

        source = (Path(__file__).resolve().parents[1] / 'examples' / 'wrench_shadow_tray.nf').read_text()
        group = compiler.create_expression_group(source, 'wrench shadow tray')
        for parameters in ({}, {'Wrench Head Spacing':12.0}, {'Clearance':.25}, {'Tray Margin':1.5}):
            volume = evaluate(group, parameters, solid=True)
            print('PASS wrench shadow tray', parameters, volume, flush=True)
        evaluate(group, {'Show Wrench': True}, solid=True, components=2, holes=1)
        print('PASS wrench and tray assembly', flush=True)


if __name__ == '__main__':
    main()
