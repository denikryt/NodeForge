"""Exercise point-domain deformations against independent analytical coordinates."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile
import traceback
import bpy
import bmesh
from mathutils import Vector, Quaternion
sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit

parser=argparse.ArgumentParser()
parser.add_argument('--nodeforge',type=Path,required=True)
parser.add_argument('--package',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(args.nodeforge.resolve().parent))
from NodeForge.workflow import compiler
from NodeForge.environment import packages
isolated=tempfile.TemporaryDirectory(prefix='nodeforge-deformation-')
packages.set_packages_dir_for_tests(Path(isolated.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge/'packages'/'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)

BASE=[Vector((x,y,-1+i*.25)) for i in range(17) for x in (-.3,.3) for y in (-.2,.2)]
HEADER='from packages import modeling as m\nfrom packages import nodes\n'
PARAMS='a: Float = 0.7, d: Vector = (0,0,1), u: Vector = (1,0,0), p: Vector = (0,0,0), lo: Float = 0.0, hi: Float = 2.0, w: Float = 1.0, sel: Bool = True'
DEFAULT={'a':.7,'d':(0,0,1),'u':(1,0,0),'p':(0,0,0),'lo':0.,'hi':2.,'w':1.,'sel':True}
ROD='m.translate(m.extrude(m.rectangle(.6,.4),4,segments=16,profile_mode="CONTOUR"),(0,0,-1))'
records=[]

def match(actual,expected):
    """Compare vertex sets bijectively, independent of Blender vertex ordering."""
    assert len(actual)==len(expected),(len(actual),len(expected))
    remain=list(expected);error=0.
    for v in actual:
        k=min(range(len(remain)),key=lambda i:(v-remain[i]).length)
        error=max(error,(v-remain.pop(k)).length)
    assert error<3e-5,error
    return error

def mapped(v,c,operation,weight=None,selected=None):
    """Mathematical reference for a single input point."""
    if not (c['sel'] if selected is None else selected):return v.copy()
    w=min(max(c['w'] if weight is None else weight,0.),1.)
    a=Vector(c['d']);p=Vector(c['p']);b=c['a'];L=c['hi']-c['lo']
    if operation=='displace':return v+Vector(c['u'])*w
    if a.length<=1e-8 or L<=1e-8:return v.copy()
    a.normalize();q=v-p;h=q.dot(a);r=q-h*a
    v0=h-c['lo'];x=min(max(v0,0.),L);t=x/L
    if operation=='twist':target=p+a*h+Quaternion(a,b*t)@r
    elif operation=='taper':target=p+a*h+r*(1+(b-1)*t) if b>0 else v.copy()
    else:
        d=Vector(c['u'])
        if d.length<=1e-8:return v.copy()
        d.normalize();d=d-a*d.dot(a)
        if d.length<=1e-6:return v.copy()
        d.normalize();theta=b*t
        k=b/L
        if abs(k)<1e-12:target=v.copy()
        else:
            offset=a*(math.sin(theta)/k)+d*(2*math.sin(theta/2)**2/k)
            target=p+a*c['lo']+offset+Quaternion(a.cross(d),theta)@(r+a*(v0-x))
    return v+(target-v)*w

def run(name,body,cases,expected,*,solid=True,counts=None,volume=None,near_singular=False):
    """Compile a real modifier, change input sockets, check evaluated coordinates and topology."""
    record={'case':name,'results':[],'error':None};obj=None
    try:
        group=compiler.create_expression_group(HEADER+'def main('+PARAMS+') -> Geometry:\n'+body,name)
        obj=bpy.data.objects.new(name,bpy.data.meshes.new(name+'_input'));bpy.context.collection.objects.link(obj)
        mod=obj.modifiers.new('Geometry Nodes','NODES');mod.node_group=group
        inputs={s.name:s for s in group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
        for values in cases:
            config=DEFAULT|values
            for key,val in config.items():
                getattr(mod.properties.inputs,inputs[key].identifier).value=val
            obj.update_tag();bpy.context.view_layer.update()
            evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh();bm=bmesh.new()
            try:
                bm.from_mesh(mesh)
                err=match([v.co.copy() for v in mesh.vertices],expected(config))
                audit=surface_audit(mesh)
                assert not any(audit[k] for k in ('nonfinite_vertices','zero_edges','coplanar_overlaps','crossings')),audit
                if near_singular:assert audit['degenerate_triangles']>0, audit
                else:assert audit['degenerate_triangles']==0,audit
                v=bm.calc_volume(signed=True)
                if solid:
                    assert all(e.is_manifold and e.is_contiguous for e in bm.edges),name
                    assert v>0,v
                if counts is not None:assert (len(bm.verts),len(bm.edges),len(bm.faces))==counts,(len(bm.verts),len(bm.edges),len(bm.faces))
                if volume is not None:
                    target,tolerance=volume(config)
                    assert abs(v-target)<tolerance,(v,target,tolerance)
                record['results'].append(dict(inputs=config,near_singular_expected=near_singular,vertices=len(bm.verts),edges=len(bm.edges),faces=len(bm.faces),volume=v,max_error=err,**audit))
            finally:
                bm.free();evaluated.to_mesh_clear()
    except Exception as exc:
        record['error']=str(exc);traceback.print_exc()
    finally:
        if obj:bpy.data.objects.remove(obj,do_unlink=True)
        records.append(record);print('FAIL' if record['error'] else 'PASS',name,record['error'] or '',flush=True)

STANDARD=[{}, {'a':-1.1}, {'a':0.}, {'a':1e-7}, {'a':.7,'w':.35},
          {'a':.6,'lo':.5,'hi':1.5,'p':(.1,.05,.25),'d':(.2,.15,2),'u':(1,.3,.5)},
          {'a':.8,'d':(0,0,0)}, {'a':.8,'lo':1.,'hi':1.},
          {'a':.8,'lo':2.,'hi':1.}, {'a':.8,'sel':False}, {'a':.8,'w':0.},
          {'a':.8,'w':2.}, {'a':.8,'w':-1.}]
for grouped in (False,True):
    opt=', __inline__=False' if grouped else '';suf='_grouped' if grouped else '_inline'
    def emit(name,expr,cases,expected,**kwargs):
        run(name+suf,'    return '+expr+'\n',cases,expected,**kwargs)
    for op in ('twist','bend','taper'):
        args_str='axis=d,pivot=p,start=lo,end=hi,influence=w,selection=sel'+(',direction=u' if op=='bend' else '')
        cases=STANDARD
        if op=='bend':cases=cases+[{'u':(0,0,1)},{'u':(0,0,0)},{'u':(1e-8,0,1)}]
        if op=='taper':cases=[c for c in cases if c.get('a',.7)!=1e-7]+[{'a':1.},{'a':1.8},{'a':.05}]
        emit(op,'m.'+op+'('+ROD+',a,'+args_str+opt+')',cases,
             lambda c,op=op:[mapped(v,c,op) for v in BASE],counts=(68,132,66))
        # Constant parameters, including literal-invalid axes; exact same topology.
        emit(op+'_static','m.'+op+'('+ROD+',.8,start=0,end=2'+opt+')',[{}],
             lambda c,op=op:[mapped(v,c|{'a':.8},op) for v in BASE],counts=(68,132,66))
        emit(op+'_invalid_static','m.'+op+'('+ROD+',.8,axis=(0,0,0)'+opt+')',[{}],lambda c:BASE,counts=(68,132,66))
        # Bounded point-domain weights: influence is evaluated on original geometry.
        emit(op+'_field','m.'+op+'('+ROD+',.8,start=0,end=2,influence=position().z/3,selection=position().z>0'+opt+')',[{}],
             lambda c,op=op:[mapped(v,c|{'a':.8},op,weight=v.z/3,selected=v.z>0) for v in BASE],counts=(68,132,66))
    emit('taper_near_singular_probe','m.taper('+ROD+',a,start=0,end=2'+opt+')',[{'a':1e-7}],
        lambda c:[mapped(v,c,'taper') for v in BASE],counts=(68,132,66),near_singular=True)
    emit('taper_invalid_factor','m.taper('+ROD+',-1'+opt+')',[{}],lambda c:BASE,counts=(68,132,66))
    emit('bend_invalid_direction','m.bend('+ROD+',.8,direction=(0,0,1)'+opt+')',[{}],lambda c:BASE,counts=(68,132,66))
    emit('bend_before_span','m.bend('+ROD+',a,start=4,end=6'+opt+')',[{}],lambda c:BASE)
    emit('deform_composition','m.displace(m.taper(m.twist('+ROD+',.7,start=0,end=2),.65,start=0,end=2),u, .3'+opt+')',[{}],
        lambda c:[mapped(mapped(mapped(v,c|{'a':.7},'twist'),c|{'a':.65},'taper'),c|{'w':.3},'displace') for v in BASE])
    emit('bend_tail','m.bend('+ROD+',a,start=0,end=2'+opt+')',[{'a':math.pi/2},{'a':-math.pi/2}],lambda c:[mapped(v,c,'bend') for v in BASE],volume=lambda c:(.96,.013))
    emit('taper_volume','m.taper('+ROD+',a,start=0,end=2'+opt+')',[{'a':.5},{'a':1.8}],lambda c:[mapped(v,c,'taper') for v in BASE],
         volume=lambda c:(.24*(1+2*(1+c['a']+c['a']**2)/3+c['a']**2),1e-4))
    emit('displace','m.displace('+ROD+',u,w,sel'+opt+')',[{}, {'u':(1,-.2,.5),'w':.3},{'w':-1.},{'w':2.},{'sel':False}],lambda c:[mapped(v,c,'displace') for v in BASE],volume=lambda c:(.96,1e-4))
    emit('displace_field','m.displace('+ROD+',vector(.1*position().z,0,.2*position().x),influence=position().z/3,selection=position().z>0'+opt+')',[{}],
         lambda c:[v+Vector((.1*v.z,0,.2*v.x))*min(max(v.z/3,0),1) for v in BASE],counts=(68,132,66))
    emit('instances','m.twist(m.linear_pattern('+ROD+',3,(2,0,0)),a,start=0,end=2'+opt+')',[{'a':.3}],lambda c:[mapped(v+Vector((2*i,0,0)),c,'twist') for i in range(3) for v in BASE])
    emit('curve','nodes.curve_to_mesh(curve=m.bend(m.polyline([(0,0,-1),(0,0,0),(0,0,1),(0,0,2),(0,0,3)]),a,start=0,end=2'+opt+'))',[{'a':1.2},{'a':0.}],lambda c:[mapped(Vector((0,0,z)),c,'bend') for z in (-1,0,1,2,3)],solid=False,counts=(5,4,0))
    emit('point_cloud','nodes.points_to_vertices(points=m.displace(nodes.points(count=5,position=vector(index(),0,0)),vector(0,0,position().x*.2)'+opt+'))',[{}],lambda c:[Vector((i,0,i*.2)) for i in range(5)],solid=False,counts=(5,0,0))
    emit('normal_field','m.displace(m.cube(1),nodes.normal().normal*.1'+opt+')',[{}],lambda c:[Vector((x,y,z))*(1+.2/math.sqrt(3)) for x in (-.5,.5) for y in (-.5,.5) for z in (-.5,.5)])
    emit('identity','nodes.realize_instances(geometry=m.twist(m.linear_pattern(m.cube(1),2,(2,0,0)),0'+opt+'))',[{}],lambda c:[Vector((i*2+x,y,z)) for i in range(2) for x in (-.5,.5) for y in (-.5,.5) for z in (-.5,.5)])

(args.output/'deformations.json').write_text(json.dumps(records,indent=2))
bad=[r for r in records if r['error']]
print(f'SUMMARY {len(records)-len(bad)}/{len(records)} passed',flush=True)
assert not bad,[r['case'] for r in bad]
