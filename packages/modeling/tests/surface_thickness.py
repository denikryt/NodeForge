"""Evaluate solidify and shell on actual Blender geometry, with runtime sockets."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile
import traceback
import bpy
import bmesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit

parser = argparse.ArgumentParser()
parser.add_argument('--nodeforge', type=Path, required=True)
parser.add_argument('--package', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--legacy-examples', type=Path, help='Optional external legacy example fixtures')
args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
args.output.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(args.nodeforge.resolve().parent))
from NodeForge.workflow import compiler
from NodeForge.environment import packages
isolated = tempfile.TemporaryDirectory()
packages.set_packages_dir_for_tests(Path(isolated.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)

HEADER = 'from packages import modeling as m\nfrom packages import nodes\n'
CASES = {
    'plane': ('m.solidify(m.fill_profile(m.rectangle(2,3)), t, off, even)', 2),
    'annulus': ('m.solidify(m.profile_difference(m.circle(1,32),m.circle(.4,32)),t,off,even)', 0),
    'curved': ('m.solidify(m.parametric_surface(12,17,vector(position().x*2-1,position().y*2-1,.3*(1-(position().y*2-1)*(position().y*2-1)))),t,off,even)', 2),
    'closed_box': ('m.shell(m.box(2,3,4),t,even_thickness=even)', 4),
    'open_box': ('m.shell(m.box(2,3,4),t,open_faces=position().z > 1.9,even_thickness=even)', 2),
    'two_openings': ('m.shell(m.box(2,3,4),t,open_faces=(position().z > 1.9 or position().z < -1.9),even_thickness=even)', 0),
    'cylinder': ('m.shell(m.cylinder(1,2,32),t,open_faces=position().z > .9,even_thickness=even)', 2),
    'sphere': ('m.shell(m.sphere(1,24,12),t,even_thickness=even)', 4),
    'closed_center': ('m.solidify(m.box(2,3,4),t,off,even)', 4),
    'toggle_open': ('m.shell(m.box(2,3,4),t,open_faces=opened,even_thickness=even)', None),
    'reject_open': ('m.shell(m.fill_profile(m.rectangle(2,3)),t)', None),
    'reject_nonmanifold': ('m.solidify(nodes.merge_by_distance(geometry=join([m.fill_profile(m.rectangle(2,2)),m.translate(m.fill_profile(m.rectangle(2,2)),(2,0,0)),m.rotate(m.translate(m.fill_profile(m.rectangle(2,2)),(2,0,0)),3.141592653589793/2,axis=(0,1,0),pivot=(1,0,0))]),distance=.00001),t)', None),
    'reject_winding': ('m.solidify(nodes.merge_by_distance(geometry=join([m.fill_profile(m.rectangle(2,2)),nodes.flip_faces(mesh=m.translate(m.fill_profile(m.rectangle(2,2)),(2,0,0)))]),distance=.00001),t)', None),
    'reject_wire': ('m.solidify(m.rectangle(2,3),t)', None),
    'separate': ('m.solidify(join([m.fill_profile(m.rectangle(1,1)),m.translate(m.fill_profile(m.rectangle(1,1)),(1.00001,0,0))]),t,off,even)', 4),
    'concave_shell': ('m.shell(m.translate(m.extrude(m.polygon([(0,0,0),(2,0,0),(2,1,0),(1,1,0),(1,2,0),(0,2,0)]),2,profile_mode="CONTOUR"),(0,0,-1)),t,open_faces=position().z > .9,even_thickness=even)', 2),
    'concave': ('m.solidify(m.fill_profile(m.polygon([(0,0,0),(2,0,0),(2,1,0),(1,1,0),(1,2,0),(0,2,0)])),t,off,even)', 2),
}
records=[]

def evaluate(obj, mod, values):
    inputs = {s.name:s for s in mod.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
    for key,value in values.items():
        getattr(mod.properties.inputs, inputs[key].identifier).value=value
    obj.update_tag()
    bpy.context.view_layer.update()
    ev=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh=ev.to_mesh()
    bm=bmesh.new()
    try:
        bm.from_mesh(mesh)
        coords=[tuple(v.co) for v in mesh.vertices]
        return dict(vertices=len(bm.verts),edges=len(bm.edges),faces=len(bm.faces),volume=bm.calc_volume(signed=True),
                    nonmanifold=sum(not e.is_manifold for e in bm.edges),
                    winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                    nonmanifold_vertices=sum(not v.is_manifold for v in bm.verts),
                    euler=len(bm.verts)-len(bm.edges)+len(bm.faces),
                    bounds=[list(map(min,zip(*coords))),list(map(max,zip(*coords)))] if coords else None,
                    **surface_audit(mesh))
    finally:
        bm.free();ev.to_mesh_clear()

def near(a,b,tol=2e-5):
    assert abs(a-b)<tol, (a,b)

def validate(name,r,values,euler):
    t,off,even,opened=(values[k] for k in ('t','off','even','opened'))
    if t<=0 and name in ('reject_nonmanifold','reject_winding'):
        assert r['vertices']>0,r
        return
    assert not any(r[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','crossings','coplanar_overlaps')),r
    if name.startswith('reject_') and t>0 or name=='toggle_open' and opened and t>0:
        assert r['vertices']==0,r
        return
    if t<=0:
        if name == "reject_wire":
            # Original curve is preserved, but has no mesh faces to audit.
            assert r["vertices"] == 0,r
            return
        assert r['vertices']>0,r
        if name=='plane':
            near(r['volume'],0)
            near(r['bounds'][0][2],0);near(r['bounds'][1][2],0)
        if name in ('closed_box','open_box','two_openings','closed_center','toggle_open'):
            near(r['volume'],24)
        return
    assert r['volume']>0 and not any(r[k] for k in ('nonmanifold','winding','nonmanifold_vertices')),r
    assert r['euler']==(4 if name=='toggle_open' else euler),r
    a,b=r['bounds']
    if name=='plane':
        near(r['volume'],6*t)
        near(a[2],t*(max(-1,min(1,off))-1)/2)
        near(b[2],t*(max(-1,min(1,off))+1)/2)
    if name=='annulus':
        near(r['volume'],16*math.sin(2*math.pi/32)*(1-.4**2)*t)
    if name=='concave':
        near(r['volume'],3*t)
    if name=='separate':
        near(r['volume'],2*t)
        assert r['vertices']==16,r
    if name in ('closed_box','open_box','two_openings','toggle_open'):
        for x,y in zip(a,(-1,-1.5,-2)):near(x,y)
        for x,y in zip(b,(1,1.5,2)):near(x,y)
        if even:
            inside_h=4-(0 if name=='two_openings' else t if name=='open_box' else 2*t)
            near(r['volume'],24-(2-2*t)*(3-2*t)*inside_h)
    if name=='closed_center' and even:
        off=max(-1,min(1,off));out=t*(off+1)/2;inside=t*(1-off)/2
        near(r['volume'],(2+2*out)*(3+2*out)*(4+2*out)-(2-2*inside)*(3-2*inside)*(4-2*inside))

for name,(body,euler) in CASES.items():
    for grouped in (False,True):
        record={'case':name,'grouped':grouped,'results':[]}
        obj=None
        try:
            expr=body if not grouped else body[:-1]+', __inline__=False)'
            source=HEADER+'def main(t: Float = .2, off: Float = 0., even: Bool = True, opened: Bool = False) -> Geometry:\n    return '+expr
            group=compiler.create_expression_group(source,name+str(grouped))
            obj=bpy.data.objects.new(name,bpy.data.meshes.new(name+'_input'));bpy.context.collection.objects.link(obj)
            mod=obj.modifiers.new('GN','NODES');mod.node_group=group
            configurations=[(.2,0.,True,False),(.1,-1.,True,False),(.3,1.,True,False),(.2,0.,False,False),(.1,2.,True,True),(0.,0.,True,False),(-.1,0.,True,False)]
            for t,off,even,opened in configurations:
                values=dict(t=t,off=off,even=even,opened=opened)
                r=evaluate(obj,mod,values)
                validate(name,r,values,euler)
                record['results'].append(dict(inputs=values,**r))
        except Exception as exc:
            traceback.print_exc();record['error']=str(exc)
        finally:
            if obj:bpy.data.objects.remove(obj,do_unlink=True)
        records.append(record)
        print('FAIL' if 'error' in record else 'PASS',name,grouped,len(record['results']),flush=True)
        (args.output/'surface_thickness.json').write_text(json.dumps(records,indent=2))

# Examples are standalone parameterized definitions; compile and evaluate defaults.
for path in sorted(args.legacy_examples.glob('*.nf')) if args.legacy_examples else []:
    if not path.stem.startswith(('shell_', 'solidify_')):continue
    record={'case':path.stem,'results':[]}
    try:
        group=compiler.create_expression_group(path.read_text(),path.stem)
        obj=bpy.data.objects.new(path.stem,bpy.data.meshes.new(path.stem+'_input'));bpy.context.collection.objects.link(obj)
        mod=obj.modifiers.new('Geometry Nodes','NODES');mod.node_group=group
        for values in ({}, {'Thickness':.05} if path.stem=='solidify_canopy' else {'Wall Thickness':.004}):
            r=evaluate(obj,mod,values)
            assert r['volume']>0 and r['euler']==2 and not any(r[k] for k in ('nonmanifold','winding','nonmanifold_vertices','degenerate_triangles','zero_edges','crossings','coplanar_overlaps')),r
            record['results'].append(dict(inputs=values,**r))
    except Exception as exc:
        traceback.print_exc();record['error']=str(exc)
    finally:
        if obj:bpy.data.objects.remove(obj,do_unlink=True)
    records.append(record)
    print('FAIL' if 'error' in record else 'PASS',path.stem,flush=True)
    (args.output/'surface_thickness.json').write_text(json.dumps(records,indent=2))
if any('error' in r for r in records):
    raise SystemExit(1)
