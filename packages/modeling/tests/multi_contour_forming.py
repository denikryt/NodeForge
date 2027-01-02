"""Characterize planar region modeling against actual evaluated Geometry Nodes meshes."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile
import traceback

import bpy
import bmesh

sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit
parser=argparse.ArgumentParser()
parser.add_argument('--nodeforge',type=Path,required=True)
parser.add_argument('--package',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(args.nodeforge.resolve().parent))
from NodeForge.environment import packages
from NodeForge.workflow import compiler
temp=tempfile.TemporaryDirectory(prefix='nodeforge-planar-regions-')
packages.set_packages_dir_for_tests(Path(temp.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge/'packages'/'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)

def compile_case(name,body):
    """Compile and attach a function to a modifier."""
    source='from packages import modeling as m\nfrom packages import nodes\ndef main(q: Float = 0.5, n: Int = 32) -> Geometry:\n'+body
    group=compiler.create_expression_group(source,name)
    obj=bpy.data.objects.new(name,bpy.data.meshes.new(name+'_input'))
    bpy.context.collection.objects.link(obj)
    mod=obj.modifiers.new('Geometry Nodes','NODES')
    mod.node_group=group
    return obj,mod

def components(items,neighbors):
    """Count connected components of an adjacency graph."""
    remaining=set(items)
    count=0
    while remaining:
        count+=1
        todo=[remaining.pop()]
        while todo:
            for item in neighbors(todo.pop()):
                if item in remaining:
                    remaining.remove(item)
                    todo.append(item)
    return count

def evaluate(obj,mod,values):
    """Measure topology, area, normals and numerical geometry quality."""
    inputs={s.name:s for s in mod.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
    for name,value in values.items():
        getattr(mod.properties.inputs,inputs[name].identifier).value=value
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh=evaluated.to_mesh()
    bm=bmesh.new()
    try:
        bm.from_mesh(mesh)
        boundary=[e for e in bm.edges if e.is_boundary]
        edgeverts={v for e in boundary for v in e.verts}
        result=dict(v=len(bm.verts),e=len(bm.edges),f=len(bm.faces),
            volume=bm.calc_volume(signed=True), boundary_edges=len(boundary), area=sum(f.calc_area() for f in bm.faces),euler=len(bm.verts)-len(bm.edges)+len(bm.faces),
            components=components(bm.verts,lambda v:(e.other_vert(v) for e in v.link_edges)),
            boundaries=components(edgeverts,lambda v:(e.other_vert(v) for e in v.link_edges if e.is_boundary)),
            bad_boundary_vertices=sum(sum(e.is_boundary for e in v.link_edges)!=2 for v in edgeverts),
            inverted_faces=sum(f.normal.z<.999 for f in bm.faces),
            nonplanar_vertices=sum(abs(v.co.z)>1e-6 for v in bm.verts),
            loose_vertices=sum(not v.link_edges for v in bm.verts),
            loose_edges=sum(not e.link_faces for e in bm.edges),
            nonmanifold_edges=sum(len(e.link_faces)>2 for e in bm.edges),
            bad_winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
            **surface_audit(mesh))
        return result
    finally:
        bm.free()
        evaluated.to_mesh_clear()

def validate(r,area,components=None,holes=None,tol=1e-5):
    """Require a clean filled XY region and the specified topology."""
    assert abs(r['area']-area)<=tol,(r,area,tol)
    assert not any(r[k] for k in ('inverted_faces','nonplanar_vertices','loose_vertices','loose_edges','nonmanifold_edges',
        'bad_boundary_vertices','bad_winding','nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),r
    if components is not None:
        assert r['components']==components,(r,components)
    if holes is not None:
        assert r['euler']==r['components']-holes and r['boundaries']==r['components']+holes,(r,holes)

def assert_offset_area(r,q):
    assert (r['area']>3 if q>0 else 0<r['area']<3),r

records=[]
def run(name,body,configs,verify):
    """Evaluate a test group at multiple runtime input values."""
    obj=None
    record=dict(case=name,results=[],error=None)
    try:
        obj,mod=compile_case(name,body)
        for q,n in configs:
            r=evaluate(obj,mod,{'q':q,'n':n})
            record['results'].append(dict(q=q,n=n,geometry=r))
            verify(r,q,n)
    except Exception as exc:
        traceback.print_exc()
        record['error']=str(exc)
    finally:
        if obj is not None:
            bpy.data.objects.remove(obj,do_unlink=True)
    records.append(record)
    print('PASS' if record['error'] is None else 'FAIL',name,record['error'] or '',flush=True)


def solid(r,volume,euler=0,components=1,tol=1e-4):
    assert not any(r[k] for k in ('boundary_edges','loose_vertices','loose_edges','nonmanifold_edges','bad_winding','nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),r
    assert abs(r['volume']-volume)<tol*max(1,volume),(r,volume)
    assert r['euler']==euler and r['components']==components,r

def opened(r,boundaries,components=1):
    assert r['boundaries']==boundaries and r['components']==components,r
    assert not any(r[k] for k in ('loose_vertices','loose_edges','nonmanifold_edges','bad_winding','nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),r

ring='join([m.rectangle(4,4),m.rectangle(2,2)])'
filled='m.fill_profile('+ring+')'
radial='m.translate(m.fill_profile(join([m.rectangle(2,3),m.rectangle(1,1)])),vector(3,0,0))'
for grouped in (False,True):
    opt=', __inline__=False' if grouped else ''
    suf='_grouped' if grouped else '_inline'
    def emit(name,expr,configs,verify):
        run(name+suf,'    return '+expr+'\n',configs,verify)
    emit('extrude_ring','m.extrude('+filled+',q,segments=n'+opt+')',[(2,1),(-3,3)],lambda r,q,n:solid(r,12*abs(q)))
    emit('extrude_contours','m.extrude('+ring+',q,segments=n'+opt+')',[(2,3)],lambda r,q,n:solid(r,24))
    emit('extrude_open','m.extrude('+filled+',q,segments=n,cap=False'+opt+')',[(2,2)],lambda r,q,n:opened(r,4,2))
    emit('extrude_taper','m.extrude('+filled+',q,end_scale=.5,segments=n'+opt+')',[(3,5)],lambda r,q,n:solid(r,21))
    emit('extrude_islands','m.extrude(m.fill_profile(join([m.rectangle(2,2),m.translate(m.rectangle(1,1),vector(3,0,0))])),q'+opt+')',[(2,8)],lambda r,q,n:solid(r,10,4,2))
    emit('revolve_ring','m.revolve('+radial+',q,n'+opt+')',[(math.pi,16),(-math.pi,16),(math.tau,32)],lambda r,q,n:solid(r,15*n*abs(math.sin(q/n)),0,2 if abs(q)>6 else 1))
    emit('revolve_axis','m.revolve(m.translate(m.fill_profile(m.rectangle(2,3)),vector(1,0,0)),q,n'+opt+')',[(math.tau,32),(math.pi,16)],lambda r,q,n:solid(r,6*n*abs(math.sin(q/n)),2))
    emit('sweep_ring','m.sweep('+filled+',nodes.curve_line(end=vector(0,0,q))'+opt+')',[(3,16)],lambda r,q,n:solid(r,36))
    emit('sweep_open','m.sweep('+filled+',nodes.curve_line(end=vector(0,0,q)),cap=False'+opt+')',[(3,16)],lambda r,q,n:opened(r,4,2))
    emit('sweep_taper','m.sweep('+filled+',nodes.curve_line(end=vector(0,0,q)),end_scale=.5'+opt+')',[(3,16)],lambda r,q,n:solid(r,21))
    emit('loft_mesh','m.loft(['+filled+',m.translate(m.scale('+filled+',vector(.5,.5,1)),vector(0,0,q))],segments=n'+opt+')',[(3,2)],lambda r,q,n:solid(r,21))
    emit('loft_curves','m.loft(['+ring+',m.translate(m.scale('+ring+',vector(.5,.5,1)),vector(0,0,q))],segments=n'+opt+')',[(3,2)],lambda r,q,n:solid(r,21))
    emit('extrude_explicit_region','m.extrude('+filled+',q,segments=n,profile_mode="REGION"'+opt+')',[(2,4)],lambda r,q,n:solid(r,24))
    emit('extrude_legacy','m.extrude(m.rectangle(2,3),q,profile_mode="CONTOUR"'+opt+')',[(2,1)],lambda r,q,n:solid(r,12,2))
    emit('extrude_nested','m.extrude(m.fill_profile(join([m.rectangle(4,4),m.rectangle(2,2),m.rectangle(1,1)])),q'+opt+')',[(2,2)],lambda r,q,n:solid(r,26,2,2))
    emit('extrude_twist','m.extrude('+filled+',q,twist=.5,segments=n'+opt+')',[(3,64)],lambda r,q,n:solid(r,36,tol=.005))
    emit('revolve_open','m.revolve('+radial+',q,n,cap=False'+opt+')',[(math.pi,12)],lambda r,q,n:opened(r,4,2))
    emit('sweep_two_paths','m.sweep('+filled+',join([nodes.curve_line(end=vector(0,0,q)),nodes.curve_line(start=vector(6,0,0),end=vector(6,0,q))])'+opt+')',[(3,16)],lambda r,q,n:solid(r,72,0,2))
    emit('sweep_closed','m.sweep('+filled+',m.rotate(m.circle(8,n),1.5707963267948966,axis=vector(1,0,0))'+opt+')',[(3,32)],lambda r,q,n:solid(r,12*8*n*math.sin(math.tau/n),0,2,tol=.001))
    emit('loft_open','m.loft(['+filled+',m.translate('+filled+',vector(0,0,q))],segments=n,cap=False'+opt+')',[(3,2)],lambda r,q,n:opened(r,4,2))
    emit('loft_three','m.loft(['+filled+',m.translate('+filled+',vector(0,0,q)),m.translate('+filled+',vector(0,0,2*q))],segments=n'+opt+')',[(3,2)],lambda r,q,n:solid(r,72))
    emit('loft_mismatch','m.loft(['+filled+',m.translate(m.fill_profile(m.rectangle(2,2)),vector(0,0,q))]'+opt+')',[(3,1)],lambda r,q,n:solid(r,0,0,0))
    emit('loft_mixed','m.loft([join(['+filled+',m.rectangle(2,2)]),m.translate(join(['+filled+',m.rectangle(2,2)]),vector(0,0,q))]'+opt+')',[(3,1)],lambda r,q,n:solid(r,0,0,0))
    emit('loft_resampled','m.loft([join([m.circle(2,12),m.circle(1,12)]),m.translate(join([m.circle(2,24),m.circle(1,24)]),vector(0,0,q))],samples=n'+opt+')',[(2,48)],lambda r,q,n:solid(r,math.pi*3*q,tol=.07))


(args.output/'multi_contour_forming.json').write_text(json.dumps(records,indent=2))
failed=[r for r in records if r['error']]
print(f'SUMMARY {len(records)-len(failed)}/{len(records)} passed',flush=True)
assert not failed,[r['case'] for r in failed]
