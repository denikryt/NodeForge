"""Evaluate mesh-plane section curves, including coplanar and tangent cases."""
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

def main(level: Float = 0.0, tol: Float = 0.00001) -> Geometry:
"""


def evaluate(group, parameters, origin=None, normal=None, *, assembly_count=None):
    obj = bpy.data.objects.new('section test', bpy.data.meshes.new('input'))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('GN', 'NODES')
    mod.node_group = group
    inputs = {s.name: s.identifier for s in group.interface.items_tree
              if s.item_type == 'SOCKET' and s.in_out == 'INPUT'}
    for name, value in parameters.items():
        getattr(mod.properties.inputs, inputs[name]).value = value
    obj.update_tag()
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ev.to_mesh()
    try:
        if assembly_count is not None:
            bm = bmesh.new()
            try:
                bm.from_mesh(mesh)
                assert all(e.is_manifold and e.is_contiguous for e in bm.edges)
                pending = set(bm.verts)
                islands = []
                while pending:
                    seed = pending.pop()
                    vertices = {seed}
                    queue = [seed]
                    while queue:
                        v = queue.pop()
                        for e in v.link_edges:
                            other = e.other_vert(v)
                            if other in pending:
                                pending.remove(other)
                                vertices.add(other)
                                queue.append(other)
                    islands.append(vertices)
                assert len(islands) == assembly_count, (len(islands), assembly_count)
                for vertices in islands:
                    edges = {e for v in vertices for e in v.link_edges}
                    faces = {f for v in vertices for f in v.link_faces}
                    assert len(vertices) - len(edges) + len(faces) == 2
                    index = {v: i for i, v in enumerate(vertices)}
                    part = bpy.data.meshes.new('assembly part')
                    part.from_pydata([v.co for v in vertices], [],
                                     [[index[v] for v in f.verts] for f in faces])
                    try:
                        audit = surface_audit(part)
                        assert not any(audit[k] for k in ('nonfinite_vertices','zero_edges','degenerate_triangles','crossings','coplanar_overlaps')), audit
                        member = bmesh.new()
                        try:
                            member.from_mesh(part)
                            assert member.calc_volume(signed=True) > 0
                        finally:
                            member.free()
                    finally:
                        bpy.data.meshes.remove(part)
                return dict(vertices=len(bm.verts), edges=len(bm.edges), faces=len(bm.faces),
                            components=len(islands), volume=bm.calc_volume(signed=True))
            finally:
                bm.free()
        points = [v.co.copy() for v in mesh.vertices]
        adjacency = [set() for _ in points]
        length = 0.0
        for e in mesh.edges:
            a, b = e.vertices
            assert b not in adjacency[a], 'Duplicate segment'
            adjacency[a].add(b)
            adjacency[b].add(a)
            segment_length = (points[a] - points[b]).length
            assert segment_length > 1e-8, 'Collapsed segment'
            length += segment_length
        components = []
        remaining = set(range(len(points)))
        while remaining:
            seed = remaining.pop()
            connected = {seed}
            pending = [seed]
            while pending:
                for neighbor in adjacency[pending.pop()] & remaining:
                    remaining.remove(neighbor)
                    connected.add(neighbor)
                    pending.append(neighbor)
            components.append(connected)
        assert all(len(a) in (1, 2) for a in adjacency), 'Unexpected branches or loose points'
        drift = max((abs((p - Vector(origin)).dot(Vector(normal).normalized()))
                     for p in points), default=0.0)
        assert drift < 2e-5, drift
        assert all(math.isfinite(c) for p in points for c in p)
        return dict(vertices=len(points), edges=len(mesh.edges), faces=len(mesh.polygons),
                    components=len(components),
                    closed=sum(all(len(adjacency[i]) == 2 for i in c) for c in components),
                    length=length, max_plane_error=drift,
                    bounds=[list(map(min,zip(*points))),list(map(max,zip(*points)))] if points else None)
    finally:
        ev.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(original)


def main():
    parser = argparse.ArgumentParser()
    for name in ('nodeforge', 'package', 'output'):
        parser.add_argument('--'+name, type=Path, required=True)
    parser.add_argument('--math-package', type=Path, required=True)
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
        packages.install_package_zip(args.math_package)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        box = '    body = m.cube(size=2)\n'
        grid = '    body = nodes.grid(size_x=2, size_y=2, vertices_x=5, vertices_y=5).mesh\n'
        tube = '    body = m.tube(outer_radius=2, inner_radius=1, height=3, segments=32)\n'
        # Each variation: level, tolerance, number of components, number of
        # closed loops, expected total polyline length.
        cases = [
            ('cube',box,'vector(0,0,level)', '(0,0,1)', (0,0,1),
             [(0,1e-5,1,1,8),(.37,1e-5,1,1,8),(1,1e-5,1,1,8),(-1,1e-5,1,1,8),
              (2,1e-5,0,0,0),(1.000005,1e-5,1,1,8),(1.000005,1e-7,0,0,0)]),
            ('diagonal',box,'(0,0,0)','(1,1,1)',(1,1,1),[(0,1e-5,1,1,6*math.sqrt(2))]),
            ('tangent_point',box,'(1,1,1)','(1,1,1)',(1,1,1),[(0,1e-5,0,0,0)]),
            ('tangent_edge',box,'(1,1,0)','(1,1,0)',(1,1,0),[(0,1e-5,1,0,2)]),
            ('tube',tube,'vector(0,0,level)','(0,0,1)',(0,0,1),
             [(0,1e-5,2,2,192*math.sin(math.pi/32)),(1.5,1e-5,2,2,192*math.sin(math.pi/32))]),
            ('open_surface',grid,'(0,0,0)','(1,0,0)',(1,0,0),[(0,1e-5,1,0,2)]),
            ('open_surface_crossing',grid,'(0.13,0,0)','(1,0,0)',(1,0,0),[(0,1e-5,1,0,2)]),
            ('coplanar_grid',grid,'(0,0,0)','(0,0,1)',(0,0,1),[(0,1e-5,1,1,8)]),
            ('disjoint',box+'    body = join([body, m.translate(geometry=body,offset=(2.0001,0,0))])\n',
             '(0,0,0)','(0,0,1)',(0,0,1),[(0,1e-5,2,2,16)]),
            ('zero_normal',box,'(0,0,0)','(0,0,0)',(0,0,0),[(0,1e-5,0,0,0)]),
            ('curve_only','    body = m.circle()\n','(0,0,0)','(0,0,1)',(0,0,1),[(0,1e-5,0,0,0)]),
        ]
        for grouped in (False,True):
            opt=', __inline__=False' if grouped else ''
            for name, body, origin_code, normal_code, n, variations in cases:
                source=HEADER+body+f'    result = m.section(geometry=body, origin={origin_code}, normal={normal_code}, tolerance=tol{opt})\n    return nodes.curve_to_mesh(curve=result)\n'
                group=compiler.create_expression_group(source,name+str(grouped))
                for level,tol,count,closed,length in variations:
                    origin=(0,0,level) if origin_code.startswith('vector') else tuple(float(x) for x in origin_code.strip('()').split(','))
                    result=evaluate(group,dict(level=level,tol=tol),origin,n)
                    assert result['faces']==0 and result['components']==count and result['closed']==closed, (name,result)
                    assert abs(result['length']-length)<1e-4,(name,result,length)
                    if count==0:
                        assert not result['vertices'] and not result['edges'],result
                    records.append(dict(case=name,grouped=grouped,level=level,tolerance=tol,**result))
                print('PASS',name,grouped,flush=True)
        # Rotate the plane at runtime without recompiling its Geometry Nodes group.
        source=HEADER.replace('tol: Float = 0.00001)', 'tol: Float = 0.00001, plane_normal: Vector = (0,0,1))')
        source+=box+'    result = m.section(geometry=body, normal=plane_normal, tolerance=tol, __inline__=False)\n    return nodes.curve_to_mesh(curve=result)\n'
        group=compiler.create_expression_group(source,'dynamic_plane')
        for normal,length,closed in [((0,0,1),8,1),((1,1,1),6*math.sqrt(2),1),((0,0,0),0,0)]:
            result=evaluate(group,{'plane_normal':normal},(0,0,0),normal)
            assert result['closed']==closed and abs(result['length']-length)<1e-4,result
            records.append(dict(case='dynamic_plane',normal=normal,**result))
        # Each longitudinal member and transverse frame is a closed solid.
        # Joints intentionally overlap in this simplified assembly; audit parts separately.
        example = Path(__file__).resolve().parents[1]/'examples'/'boat_hull_frames.nf'
        group = compiler.create_expression_group(example.read_text(), 'boat_hull_frames')
        variations = ({}, {'Frame Count':5}, {'Frame Count':12,'Beam':2.1,'Hull Length':7.0,
                       'Frame Thickness':0.08,'Transverse Samples':41,'Longitudinal Samples':57},
                      {'Hull Length':7.08,'Beam':2.49,'Hull Depth':1.36,'Frame Depth':0.1,
                       'Frame Thickness':0.07,'Transverse Samples':32,'Longitudinal Samples':32})
        for values in variations:
            bare_volume = None
            for show_skin in (False, True):
                params = dict(values, **{'Show Hull Skin': show_skin})
                result = evaluate(group, params, assembly_count=values.get('Frame Count',9)+3+int(show_skin))
                if show_skin:
                    assert result['volume'] > bare_volume
                else:
                    bare_volume = result['volume']
                records.append(dict(case='boat_hull_frames',inputs=params,**result))
                print('PASS boat hull', params, flush=True)
        # A thicker skin adds material without changing the skeleton count.
        thick = evaluate(group, {'Show Hull Skin':True, 'Skin Thickness':0.04}, assembly_count=13)
        default_skin = next(r for r in records if r['case']=='boat_hull_frames' and r['inputs']=={'Show Hull Skin':True})
        assert thick['volume'] > default_skin['volume']
        records.append(dict(case='boat_hull_frames',inputs={'Show Hull Skin':True,'Skin Thickness':0.04},**thick))
        print('PASS boat_hull_frames',flush=True)
    (args.output/'section.json').write_text(json.dumps(records,indent=2))
    print('PASS',len(records),'evaluated configurations',flush=True)


if __name__=='__main__':
    main()
