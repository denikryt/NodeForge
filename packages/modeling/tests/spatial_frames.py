"""Evaluate spatial operations with real modifier inputs and analytical vector references."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile
import traceback
import bpy
import bmesh
from mathutils import Vector, Matrix, Quaternion, Euler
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
isolated=tempfile.TemporaryDirectory(prefix='nodeforge-spatial-')
packages.set_packages_dir_for_tests(Path(isolated.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge/'packages'/'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)

AXES={a:Vector(v) for a,v in zip('XYZ',[(1,0,0),(0,1,0),(0,0,1)])}
BASE=[Vector((x,y,z)) for x in (-.5,.5) for y in (-1,1) for z in (-1.5,1.5)]
HEADER='from packages import modeling as m\nfrom packages import nodes\n'
PARAMS='d: Vector = (0,0,1), u: Vector = (0,1,0), t: Float = 0.0, o: Vector = (1,2,3), s: Vector = (1,1,1), p: Vector = (0,0,0), r: Rotation = (0,0,0)'
DEFAULT={'d':(0,0,1),'u':(0,1,0),'t':0.,'o':(1,2,3),'s':(1,1,1),'p':(0,0,0),'r':(0,0,0)}
records=[]

def orientation(d,u,t,axis='Z',up_axis='Y'):
    """Independent orthonormal-basis construction in Python for expected geometry."""
    d,u=Vector(d),Vector(u)
    d=d.normalized() if d.length>1e-8 else AXES[axis].copy()
    u=u.normalized() if u.length>1e-8 else Vector((0,0,0))
    if d.cross(u).length<=.0014142132:
        u=min(AXES.values(),key=lambda v:abs(d.dot(v)))
    u=(u-d*d.dot(u)).normalized()
    cols=[None]*3
    i,j='XYZ'.index(axis),'XYZ'.index(up_axis)
    cols[i],cols[j]=d,u
    k=3-i-j
    cols[k]=d.cross(u) if (i,j,k) in ((0,1,2),(1,2,0),(2,0,1)) else u.cross(d)
    return Quaternion(d,t).to_matrix()@Matrix(cols).transposed()

def match(actual,expected):
    """Compare vertex sets bijectively, independent of Blender vertex ordering."""
    assert len(actual)==len(expected),(len(actual),len(expected))
    remain=list(expected); error=0.
    for v in actual:
        k=min(range(len(remain)),key=lambda i:(v-remain[i]).length)
        e=(v-remain.pop(k)).length
        error=max(error,e)
    assert error<3e-5,error
    return error

def run(name,body,cases,expected,solid=True,invalid=False):
    """Compile, reevaluate native modifier sockets and validate topology and coordinates."""
    record={'case':name,'results':[],'error':None};obj=None
    try:
        try:
            group=compiler.create_expression_group(HEADER+'def main('+PARAMS+') -> Geometry:\n'+body,name)
        except Exception as e:
            if invalid:
                record['results'].append({'expected_compile_error':str(e)})
                return
            raise
        assert not invalid,'invalid axes accepted'
        obj=bpy.data.objects.new(name,bpy.data.meshes.new(name+'_input'))
        bpy.context.collection.objects.link(obj)
        mod=obj.modifiers.new('Geometry Nodes','NODES');mod.node_group=group
        inputs={s.name:s for s in group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
        for values in cases:
            config=DEFAULT|values
            for k,v in config.items():
                getattr(mod.properties.inputs,inputs[k].identifier).value=v
            obj.update_tag();bpy.context.view_layer.update()
            evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=evaluated.to_mesh();bm=bmesh.new()
            try:
                bm.from_mesh(mesh)
                target,vol=expected(config)
                err=match([v.co.copy() for v in mesh.vertices],target)
                audit=surface_audit(mesh)
                assert not any(audit[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),audit
                volume=bm.calc_volume(signed=True)
                if solid:
                    assert all(e.is_manifold and e.is_contiguous for e in bm.edges),name
                    assert abs(volume-vol)<1e-4*max(1,vol),(volume,vol)
                record['results'].append({'inputs':config,'vertices':len(bm.verts),'edges':len(bm.edges),'faces':len(bm.faces),'volume':volume,'max_error':err,**audit})
            finally:
                bm.free();evaluated.to_mesh_clear()
    except Exception as e:
        record['error']=str(e);traceback.print_exc()
    finally:
        if obj:bpy.data.objects.remove(obj,do_unlink=True)
        records.append(record);print('FAIL' if record['error'] else 'PASS',name,record['error'] or '',flush=True)

def trs(v,c,rotation):
    """Reference TRS equation at a point."""
    p=Vector(c['p']);s=Vector(c['s']);q=v-p
    return Vector(c['o'])+p+rotation@Vector(tuple(a*b for a,b in zip(s,q)))

D=[{}, {'d':(1,2,3),'u':(0,0,1),'t':.7}, {'d':(-1,0,0),'u':(1,0,0)}, {'d':(0,0,0),'u':(0,0,0),'t':-.5},{'d':(0,1,0),'u':(0,1,1e-6)}, {'d':(1,1,1),'u':(0,-2,1),'t':-1.1},{'d':(0,0,1),'u':(0,1e-10,0)}]
P=[{}, {'o':(3,-2,1),'s':(2,.5,1.2),'p':(1,-.3,.7),'r':(.3,.6,-.2)}, {'o':(-3,2,.5),'s':(-1,2,1),'p':(.1,.2,.3),'r':(.1,1,.5)}, {'s':(-1,-2,1),'r':(0,0,1.1)}]
for grouped in (False,True):
    opt=', __inline__=False' if grouped else ''
    suffix='_grouped' if grouped else '_inline'
    def expr(name,body,cases,expected,solid=True,invalid=False):
        run(name+suffix,body,cases,expected,solid,invalid)
    box='m.box(1,2,3)'
    for a,b in [('Z','Y'),('X','Z'),('Y','X'),('Z','X'),('X','Y'),('Y','Z')]:
        expr('orient_'+a+b,'    rr = m.orient(d,u,t,axis="'+a+'",up_axis="'+b+'"'+opt+')\n    return m.transform('+box+',rotation=rr'+opt+')\n',D,
             lambda c,a=a,b=b:([orientation(c['d'],c['u'],c['t'],a,b)@v for v in BASE],6))
    expr('frame','    f = m.frame(o,d,u,t'+opt+')\n    return m.transform('+box+',f.origin,f.rotation'+opt+')\n',D,
         lambda c:([Vector(c['o'])+orientation(c['d'],c['u'],c['t'])@v for v in BASE],6))
    expr('frame_static','    f = m.frame((2,3,4), (1,2,3), (0,0,1), .4'+opt+')\n    return m.transform('+box+',f.origin,f.rotation'+opt+')\n',[{}],
         lambda c:([Vector((2,3,4))+orientation((1,2,3),(0,0,1),.4)@v for v in BASE],6))
    expr('compose','    a = m.frame(o,d,u,t'+opt+')\n    b = m.frame(p, (1,0,0), (0,1,0), 0.4'+opt+')\n    f = m.compose_frames(a.origin,a.rotation,b.origin,b.rotation'+opt+')\n    return m.transform('+box+',f.origin,f.rotation'+opt+')\n',D+[{'d':(1,2,3),'u':(0,0,1),'p':(2,1,-1),'t':1.2}],
         lambda c:([Vector(c['o'])+orientation(c['d'],c['u'],c['t'])@(Vector(c['p'])+orientation((1,0,0),(0,1,0),.4)@v) for v in BASE],6))
    expr('inverse','    a = m.frame(o,d,u,t'+opt+')\n    b = m.inverse_frame(a.origin,a.rotation'+opt+')\n    return m.transform('+box+',b.origin,b.rotation'+opt+')\n',D,
         lambda c:([orientation(c['d'],c['u'],c['t']).transposed()@(v-Vector(c['o'])) for v in BASE],6))
    expr('roundtrip','    a = m.frame(o,d,u,t'+opt+')\n    b = m.inverse_frame(a.origin,a.rotation'+opt+')\n    g = m.transform('+box+',a.origin,a.rotation'+opt+')\n    return m.transform(g,b.origin,b.rotation'+opt+')\n',D,lambda c:(BASE,6))
    expr('trs','    return m.transform('+box+',o,r,s,p'+opt+')\n',P,lambda c:([trs(v,c,Euler(c['r'],'XYZ').to_matrix()) for v in BASE],6*abs(math.prod(c['s']))))
    expr('point_field','    pp = m.transform_point(position(),o,r,s,p'+opt+')\n    return nodes.set_position(geometry='+box+',position=pp)\n',P[:2],lambda c:([trs(v,c,Euler(c['r'],'XYZ').to_matrix()) for v in BASE],6*abs(math.prod(c['s']))))
    expr('identity','    return m.transform('+box+opt+')\n',[{}],lambda c:(BASE,6))
    expr('point_constant','    pp = m.transform_point((1,2,3)'+opt+')\n    return m.translate('+box+',pp)\n',[{}],lambda c:([v+Vector((1,2,3)) for v in BASE],6))
    expr('pattern','    g = m.linear_pattern('+box+',3,(3,0,0))\n    return nodes.realize_instances(geometry=m.transform(g,o,r,s,p'+opt+'))\n',P,lambda c:([trs(v+Vector((i*3,0,0)),c,Euler(c['r'],'XYZ').to_matrix()) for i in range(3) for v in BASE],18*abs(math.prod(c['s']))))
    expr('rotated_instances','    g = m.circular_pattern('+box+',4,5)\n    return nodes.realize_instances(geometry=m.transform(g,o,r,s,p'+opt+'))\n',P,
         lambda c:([trs(Quaternion(AXES['Z'],i*math.pi/2)@v+Vector((5*math.cos(i*math.pi/2),5*math.sin(i*math.pi/2),0)),c,Euler(c['r'],'XYZ').to_matrix()) for i in range(4) for v in BASE],24*abs(math.prod(c['s']))))
    expr('rotation_field','    pts = m.polyline([(3,0,0),(0,3,0),(-3,0,0)])\n    f = m.frame(position(),position(),(0,0,1)'+opt+')\n    return nodes.realize_instances(geometry=nodes.instance_on_points(points=nodes.curve_to_mesh(curve=pts),instance='+box+',rotation=f.rotation))\n',[{}],
         lambda c:([p+orientation(p,(0,0,1),0)@v for p in map(Vector,[(3,0,0),(0,3,0),(-3,0,0)]) for v in BASE],18))
    expr('bad_axes','    return m.transform('+box+',rotation=m.orient(d,u,axis="Z",up_axis="Z"'+opt+'))\n',[{}],lambda c:(BASE,6),invalid=True)
(args.output/'spatial_frames.json').write_text(json.dumps(records,indent=2))
bad=[r for r in records if r['error']]
print(f'SUMMARY {len(records)-len(bad)}/{len(records)} passed',flush=True)
assert not bad,[r['case'] for r in bad]
