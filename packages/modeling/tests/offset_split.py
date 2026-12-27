"""Real NodeForge/Blender tests of signed-distance offsets and capped planar splits."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile
import traceback
import bpy
import bmesh
from mathutils import Vector
sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit

parser=argparse.ArgumentParser()
parser.add_argument('--nodeforge',type=Path,required=True)
parser.add_argument('--package',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--legacy-examples',type=Path,help='Optional external legacy example fixtures')
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(args.nodeforge.resolve().parent))
from NodeForge.workflow import compiler
from NodeForge.environment import packages
isolated=tempfile.TemporaryDirectory()
packages.set_packages_dir_for_tests(Path(isolated.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge/'packages'/'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)
HEADER='from packages import modeling as m\nfrom packages import nodes\n'
records=[]
def save():
    (args.output/'offset_split.json').write_text(json.dumps(records,indent=2))
def fixture(source,name):
    g=compiler.create_expression_group(source,name)
    obj=bpy.data.objects.new(name,bpy.data.meshes.new(name+'_input'));bpy.context.collection.objects.link(obj)
    mod=obj.modifiers.new('GN','NODES');mod.node_group=g
    return obj,mod

def evaluate(obj,mod,values,plane=None):
    sockets={s.name:s for s in mod.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
    for key,val in values.items():
        getattr(mod.properties.inputs,sockets[key].identifier).value=val
    obj.update_tag();bpy.context.view_layer.update()
    ev=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=ev.to_mesh();bm=bmesh.new()
    try:
        bm.from_mesh(mesh)
        coords=[tuple(v.co) for v in mesh.vertices]
        parents=list(range(len(coords)))
        def find(a):
            while parents[a]!=a:
                parents[a]=parents[parents[a]];a=parents[a]
            return a
        for e in mesh.edges:
            a,b=map(find,e.vertices);parents[a]=b
        result=dict(vertices=len(bm.verts),edges=len(bm.edges),faces=len(bm.faces),volume=bm.calc_volume(signed=True),
                    nonmanifold=sum(not e.is_manifold for e in bm.edges),
                    winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                    nonmanifold_vertices=sum(not v.is_manifold for v in bm.verts),
                    components=len({find(i) for i in range(len(coords))}),
                    euler=len(bm.verts)-len(bm.edges)+len(bm.faces),
                    bounds=[list(map(min,zip(*coords))),list(map(max,zip(*coords)))] if coords else None,
                    **surface_audit(mesh))
        if plane and coords and Vector(plane[1]).length>1e-8:
            n=Vector(plane[1]).normalized();o=Vector(plane[0]);ds=[n.dot(Vector(v)-o) for v in coords]
            result['plane_range']=[min(ds),max(ds)]
        return result
    finally:
        bm.free();ev.to_mesh_clear()

def solid(r,empty=False):
    assert not any(r[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','crossings','coplanar_overlaps','nonmanifold','winding','nonmanifold_vertices')),r
    if empty:assert r['vertices']==0,r
    else:assert r['vertices']>0 and r['volume']>0,r

def near(a,b,tol):
    assert abs(a-b)<=tol,(a,b,tol)

# A polygonal cylinder's exact analytic area.
area=32/2*math.sin(math.tau/32)
box='m.box(2,3,4)'
tube='m.tube(1,.4,2,32)'
concave='m.translate(m.extrude(m.polygon([(0,0,0),(2,0,0),(2,1,0),(1,1,0),(1,2,0),(0,2,0)]),2,profile_mode="CONTOUR"),(0,0,-1))'
disjoint='join([m.translate(m.cube(1),(-1.5,0,0)),m.translate(m.cube(1),(1.5,0,0))])'
cases={
 'box':(box,24.,[
     ((0,0,0),(0,0,1),12.),((0,0,.5),(0,0,1),15.),
     ((0,0,2),(0,0,1),24.),((0,0,-2),(0,0,1),0.),
     ((0,0,3),(0,0,1),24.),((0,0,-3),(0,0,1),0.),
     ((0,0,0),(1,1,1),12.),((0,0,0),(-2,0,0),12.),
     ((1,0,0),(1,0,0),24.),((1,1.5,2),(1,1,1),24.),
     ((0,0,0),(0,0,0),None)]),
 'tube':(tube,area*(1-.4**2)*2,[
     ((0,0,0),(0,0,1),area*(1-.4**2)),((0,0,0),(1,0,0),area*(1-.4**2)),
     ((0,0,0),(1,2,3),area*(1-.4**2))]),
 'concave':(concave,6.,[((0,0,0),(0,0,1),3.),((1.5,0,0),(1,0,0),5.)]),
 'disjoint':(disjoint,2.,[((0,0,0),(1,0,0),1.),((1.5,0,0),(1,0,0),1.5)]),
 'shell':('m.shell(m.box(2,3,4),.2)',24-(1.6*2.6*3.6),[((0,0,0),(0,0,1),(24-1.6*2.6*3.6)/2)]),
 'small_tube':('m.tube(.039,.03,.045,64)',64/2*math.sin(math.tau/64)*(.039**2-.03**2)*.045,[
    ((0,0,0),(1,0,0),64/4*math.sin(math.tau/64)*(.039**2-.03**2)*.045)]),
 'small':('m.box(.002,.003,.004)',24e-9,[((0,0,0),(1,1,1),12e-9)]),
 'invalid':('m.fill_profile(m.rectangle(2,3))',None,[((0,0,0),(0,0,1),None)]),
}
for name,(body,total,configs) in cases.items():
 for grouped in (False,True):
    rec={'case':'split_'+name,'grouped':grouped,'results':[]};objects=[]
    try:
        for side in ('negative','positive'):
            source=HEADER+'def main(o: Vector = (0,0,0), n: Vector = (0,0,1)) -> Geometry:\n    parts = m.split('+body+',o,n'+(',__inline__=False' if grouped else '')+')\n    return parts.'+side
            objects.append(fixture(source,name+side+str(grouped)))
        for origin,normal,neg_vol in configs:
            r=[evaluate(*pair,{'o':origin,'n':normal},(origin,normal)) for pair in objects]
            if neg_vol is None:
                for item in r:solid(item,True)
            else:
                tol=max(total*3e-5,1e-15)
                for i,(item,expected) in enumerate(zip(r,(neg_vol,total-neg_vol))):
                    solid(item,abs(expected)<tol*.01)
                    near(item['volume'],expected,tol)
                    if 'plane_range' in item:
                        rng=item['plane_range'];assert (rng[1]<=2e-5 if i==0 else rng[0]>=-2e-5),item
                near(sum(item['volume'] for item in r),total,tol)
            rec['results'].append(dict(origin=origin,normal=normal,negative=r[0],positive=r[1]))
    except Exception as exc:traceback.print_exc();rec['error']=str(exc)
    finally:
        for obj,_ in objects:bpy.data.objects.remove(obj,do_unlink=True)
    records.append(rec);save();print('FAIL' if 'error' in rec else 'PASS',rec['case'],grouped,len(rec['results']),flush=True)

offset_cases={
 'cube':('m.cube(2)',[(.2,.1,0.),(-.2,.1,0.),(.35,.1,0.),(-.4,.08,.1),(0.,.1,0.),(-1.2,.1,0.),(.2,0.,0.)]),
 'sphere':('m.sphere(1,48,24)',[(.2,.1,0.),(-.2,.08,0.),(.2,.08,.05),(.2,.08,.2)]),
 'merge':('join([m.translate(m.cube(1),(-.58,0,0)),m.translate(m.cube(1),(.58,0,0))])',[(.04,.04,0.),(.18,.06,0.)]),
 'ring':('m.tube(1,.22,1,48)',[(.1,.06,0.),(.35,.08,0.)]),
 'thin':('m.box(1,.08,1)',[(-.08,.025,0.)]),
 'invalid':('m.fill_profile(m.rectangle(2,3))',[(.2,.1,0.)]),
}
for name,(body,configs) in offset_cases.items():
 for grouped in (False,True):
    rec={'case':'offset_'+name,'grouped':grouped,'results':[]};obj=None
    try:
        source=HEADER+'def main(d: Float = .2, v: Float = .1, a: Float = 0.) -> Geometry:\n    return m.offset_solid('+body+',d,v,a'+(',__inline__=False' if grouped else '')+')'
        obj,mod=fixture(source,name+str(grouped))
        for d,v,a in configs:
            r=evaluate(obj,mod,{'d':d,'v':v,'a':a})
            empty=(name in ('thin','invalid') or v<=0 or name=='cube' and d<=-1)
            solid(r,empty)
            if not empty and name=='cube':
                if d==0:assert r['vertices']==8 and r['faces']==6,r
                else:
                    for lo,hi in zip(*r['bounds']):
                        near(lo,-1-d,v*.6);near(hi,1+d,v*.6)
                vol=(2+2*d)**3 if d<=0 else 8+24*d+6*math.pi*d*d+4*math.pi/3*d**3
                near(r['volume'],vol,max(.045*vol,0.025))
            if name=='sphere':
                target=4*math.pi/3*(1+d)**3
                # Native aggressive adaptive remeshing sacrifices accuracy.
                # Require the default/low-adaptivity mode to meet 8%; characterize
                # coarse simplification separately (15% bound).
                near(r['volume'],target,(.15 if a>.1 else .08)*target)
                assert r['euler']==2
            if name=='merge':assert r['components']==(2 if d==.04 else 1),r
            if name=='ring':assert r['euler']==(0 if d==.1 else 2),r
            rec['results'].append(dict(distance=d,voxel_size=v,adaptivity=a,**r))
    except Exception as exc:traceback.print_exc();rec['error']=str(exc)
    finally:
        if obj:bpy.data.objects.remove(obj,do_unlink=True)
    records.append(rec);save();print('FAIL' if 'error' in rec else 'PASS',rec['case'],grouped,len(rec['results']),flush=True)

legacy_cases = [('offset_fixture_clearance',{'Clearance':.004}),('split_pipe_clamp',{'Assembly Gap':.02})] if args.legacy_examples else []
for name,change in legacy_cases:
 rec={'case':name,'results':[]};obj=None
 try:
    path=args.legacy_examples/(name+'.nf')
    obj,mod=fixture(path.read_text(),name)
    prior=None
    for cfg in ({},change):
        r=evaluate(obj,mod,cfg);solid(r)
        assert r!=prior
        prior=r;rec['results'].append(dict(inputs=cfg,**r))
 except Exception as exc:traceback.print_exc();rec['error']=str(exc)
 finally:
    if obj:bpy.data.objects.remove(obj,do_unlink=True)
 records.append(rec);save();print('FAIL' if 'error' in rec else 'PASS',name,flush=True)
if any('error' in r for r in records):raise SystemExit(1)
