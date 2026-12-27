"""Verify native planar stroke geometry, joins, caps and subsequent extrusion."""
import argparse
import math
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit


HEADER = """from packages import modeling as m
from packages import nodes

def main(w: Float=1.0, n: Int=32, limit: Float=4.0) -> Geometry:
"""


def polyline(points, closed=False):
    return f'm.polyline(points={points!r}, closed={closed})'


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


def distance_to_segment(p, a, b):
    d = b-a
    t = max(0., min(1., (p-a).dot(d)/d.length_squared)) if d.length_squared else 0.
    return (p-a-d*t).length


def assert_round_coverage(mesh, paths, width, resolution):
    """Independent sampled distance-to-segments oracle for ROUND/ROUND."""
    segments = [(Vector(a[:2]), Vector(b[:2])) for path in paths for a,b in zip(path,path[1:])]
    bounds = [min(p[i] for path in paths for p in path)-width for i in (0,1)]
    upper = [max(p[i] for path in paths for p in path)+width for i in (0,1)]
    mesh.calc_loop_triangles()
    tree = BVHTree.FromPolygons([v.co for v in mesh.vertices],
               [tuple(t.vertices) for t in mesh.loop_triangles], all_triangles=True)
    r = width*.5
    # Polygonal round arcs are inscribed; ignore only the maximum sagitta band.
    tolerance = r*(1-math.cos(math.pi/max(8,resolution)))+2e-5
    for i in range(43):
        for j in range(43):
            p = Vector((bounds[0]+(i+.5)*(upper[0]-bounds[0])/43,
                        bounds[1]+(j+.5)*(upper[1]-bounds[1])/43))
            distance = min(distance_to_segment(p,a,b) for a,b in segments)
            if abs(distance-r) <= tolerance:
                continue
            hit = tree.ray_cast((p.x,p.y,1),(0,0,-1))[0] is not None
            assert hit == (distance < r), (p, distance, r, hit)


def evaluate(group, *, w=1., n=32, limit=4., area=None, components=1, holes=0,
             coverage=None, extruded=False, tolerance=2e-4, parameters=None):
    obj = bpy.data.objects.new('stroke test', bpy.data.meshes.new('input'))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new('GN','NODES')
    modifier.node_group = group
    settings = {'w':w,'n':n,'limit':limit} if parameters is None else parameters
    for socket in group.interface.items_tree:
        if socket.item_type == 'SOCKET' and socket.in_out == 'INPUT' and socket.name in settings:
            getattr(modifier.properties.inputs, socket.identifier).value = settings[socket.name]
    obj.update_tag()
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ev.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if components == 0:
            assert not bm.verts and not bm.edges and not bm.faces
            return 0.
        assert bm.faces and all(v.link_faces for v in bm.verts)
        assert all(e.link_faces and len(e.link_faces)<=2 for e in bm.edges)
        assert all(not e.is_manifold or e.is_contiguous for e in bm.edges)
        actual_components = count_components(bm.verts,lambda v:(e.other_vert(v) for e in v.link_edges))
        euler = len(bm.verts)-len(bm.edges)+len(bm.faces)
        assert actual_components == components, (actual_components,components)
        if extruded:
            assert all(e.is_manifold for e in bm.edges)
            assert euler == 2*(components-holes), euler
            measured = bm.calc_volume(signed=True)
        else:
            assert all(f.normal.z>.999 for f in bm.faces)
            assert all(abs(v.co.z)<1e-6 for v in bm.verts)
            boundary = {v for e in bm.edges if e.is_boundary for v in e.verts}
            assert all(sum(e.is_boundary for e in v.link_edges)==2 for v in boundary)
            assert count_components(boundary,lambda v:(e.other_vert(v) for e in v.link_edges if e.is_boundary))==components+holes
            assert euler == components-holes, (euler,components,holes)
            measured = sum(f.calc_area() for f in bm.faces)
        audit = surface_audit(mesh)
        assert not any(audit[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges',
                                          'coplanar_overlaps','crossings')), audit
        assert measured>0
        if area is not None:
            assert abs(measured-area)<=tolerance, (measured,area,tolerance)
        if coverage is not None:
            assert_round_coverage(mesh,coverage,w,n)
        return measured
    finally:
        bm.free()
        ev.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.meshes.remove(original)


def main():
    parser = argparse.ArgumentParser()
    for name in ('nodeforge','package'):
        parser.add_argument('--'+name,type=Path,required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    sys.path.insert(0,str(args.nodeforge.resolve().parent))
    from NodeForge.environment import packages
    from NodeForge.workflow import compiler
    with tempfile.TemporaryDirectory() as d:
        packages.set_packages_dir_for_tests(Path(d))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge/'packages'/'nodes')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        count = 0

        for grouped in (False,True):
            opt = ', __inline__=False' if grouped else ''

            def compile_path(name,path,join='ROUND',cap='ROUND',extruded=False):
                call = f'm.stroke(path={path}, width=w, join="{join}", cap="{cap}", segments=n, miter_limit=limit{opt})'
                if extruded:
                    call = f'm.extrude(profile={call}, height=2.0, profile_mode="REGION"{opt})'
                return compiler.create_expression_group(HEADER+'    return '+call+'\n',name+str(grouped))

            line = [(0,0,0),(2,0,0)]
            elbow = [(0,0,0),(2,0,0),(2,2,0)]
            other_elbow = [(0,0,0),(2,0,0),(2,-2,0)]
            for join in ('ROUND','BEVEL','MITER'):
                for cap in ('ROUND','BUTT','SQUARE'):
                    for name,path in [('line',polyline(line)),('elbow',polyline(elbow)),
                                      ('loop','m.rectangle(width=4,height=4)')]:
                        group = compile_path(name+join+cap,path,join,cap)
                        for w,n in ((1.,32),(.4,16)):
                            r = w*.5
                            disk = n*math.sin(math.tau/n)*r*r*.5
                            ends = {'ROUND':disk,'BUTT':0.,'SQUARE':w*w}[cap]
                            corner = {'ROUND':disk*.25,'BEVEL':r*r*.5,'MITER':r*r}[join]
                            expected = {'line':2*w+ends,'elbow':4*w-r*r+corner+ends,
                                        'loop':16*w-4*r*r+4*corner}[name]
                            evaluate(group,w=w,n=n,area=expected,holes=int(name=='loop'))
                            count += 1
            print('PASS all join/cap combinations',grouped,flush=True)
            group = compile_path('miter_limit',polyline(elbow),'MITER','BUTT')
            evaluate(group,limit=1.2,area=3.875)
            evaluate(group,limit=4.,area=4.)
            count += 2

            crossing = [[(-2,0,0),(2,0,0)],[(0,-2,0),(0,2,0)]]
            bow = [(-2,-1,0),(2,1,0),(-2,1,0),(2,-1,0)]
            disconnected = [[(-2,-2,0),(2,-2,0)],[(-2,2,0),(2,2,0)]]
            repeated = [(0,0,0),(0,0,0),(2,0,0),(2,0,0),(2,2,0),(2,2,0)]
            turn = [(0,0,0),(2,0,0),(0,0,0)]
            angle = [(0,0,0),(2,1,0),(1,3,0),(3,2,0),(4,4,0)]
            cases = [
                ('right_turn',polyline(other_elbow),[other_elbow],1,0),
                ('crossing','join(['+','.join(map(polyline,crossing))+'])',crossing,1,0),
                ('bowtie',polyline(bow),[bow],1,1),
                ('disconnected','join(['+','.join(map(polyline,disconnected))+'])',disconnected,2,0),
                ('duplicates',polyline(repeated),[repeated],1,0),
                ('reversal',polyline(turn),[turn],1,0),
                ('overlapping','join(['+polyline(line)+','+polyline(line[::-1])+'])',[line,line[::-1]],1,0),
                ('irregular',polyline(angle),[angle],1,0),
                ('projected',polyline([(0,0,1),(2,0,4),(2,2,-1)]),[elbow],1,0),
            ]
            for name,path,reference,parts,holes in cases:
                group=compile_path(name,path)
                evaluate(group,w=.5,n=32,coverage=reference,components=parts,holes=holes)
                count += 1
                print('PASS',name,grouped,flush=True)
            group=compile_path('closed_duplicate',polyline([(0,0,0),(2,0,0),(2,2,0),(0,2,0),(0,0,0)],True),'MITER')
            evaluate(group,w=.5,area=4.,holes=1)
            count += 1
            for name,path in [('empty','m.cube()'),('zero_length',polyline([(0,0,0),(0,0,0)]))]:
                evaluate(compile_path(name,path),components=0)
                count+=1
            group=compile_path('runtime_empty',polyline(line))
            for w in (0.,-1.):
                evaluate(group,w=w,components=0)
                count+=1
            bezier='nodes.b_zier_segment(start=(0,0,0),start_handle=(1.5,0,0),end_handle=(1.5,3,0),end=(3,3,0),resolution=24)'
            evaluate(compile_path('bezier',bezier),w=.4)
            evaluate(compile_path('circle','m.circle(radius=2,segments=32)'),w=.5,holes=1)
            evaluate(compile_path('extruded',polyline(elbow),extruded=True),area=2*(3.75+1.25*32*math.sin(math.tau/32)*.125),extruded=True)
            count+=3
            print('PASS evaluated curves and extrusion',grouped,flush=True)
        for keyword, invalid in [('join','INVALID'),('cap','INVALID')]:
            try:
                compiler.create_expression_group(HEADER +
                    '    return m.stroke(path=m.rectangle(), '+keyword+'="'+invalid+'")\n',
                    'invalid_'+keyword)
            except Exception as exc:
                assert keyword+' must be' in str(exc), str(exc)
            else:
                raise AssertionError('Invalid '+keyword+' was accepted')
        example = Path(__file__).resolve().parents[1]/'examples'/'rotary_adjustment_plate.nf'
        group = compiler.create_expression_group(example.read_text(),example.stem)
        for parameters in ({}, {'Slot Width':1.,'Slot Sweep (rad)':1.8,'Slot Path Samples':48},
                           {'Slot Width':.4,'Slot Sweep (rad)':.85,'Slot Path Samples':12}):
            evaluate(group,extruded=True,holes=3,parameters=parameters)
            count += 1
        print('PASS rotary_adjustment_plate',flush=True)
        print('PASS',count,'evaluated configurations',flush=True)


if __name__ == '__main__':
    main()
