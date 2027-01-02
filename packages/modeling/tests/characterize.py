"""Install the distribution ZIP and characterize native Geometry Nodes in Blender 5.2."""
import argparse
import ast
import json
import math
from pathlib import Path
import sys
import traceback
import tempfile

import bpy
import bmesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit

parser = argparse.ArgumentParser()
parser.add_argument('--nodeforge', type=Path, required=True, help='Extracted NodeForge source directory')
parser.add_argument('--package', type=Path, required=True, help='Installable Modeling ZIP')
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--legacy-examples', type=Path, help='Optional external legacy example fixtures')
args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(args.nodeforge.resolve().parent))
from NodeForge.environment import packages
from NodeForge.workflow import compiler
isolated = tempfile.TemporaryDirectory(prefix='nodeforge-modeling-')
packages.set_packages_dir_for_tests(Path(isolated.name))
manifest = packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)
records = []


def compile_source(source, name):
    """Compile one function group against the installed package."""
    return compiler.create_expression_group('from packages import modeling as m\nfrom packages import nodes\n\n'+source, name)


def fixture(group, name):
    """Create an object with the actual compiled Geometry Nodes modifier."""
    mesh = bpy.data.meshes.new(name+'_input')
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('Geometry Nodes','NODES')
    mod.node_group = group
    return obj, mod


def evaluate(obj, mod, values=None, *, strict=True):
    """Change native sockets and measure the evaluated mesh, not generated graph metadata."""
    values = values or {}
    inputs = {s.name:s for s in mod.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
    for name, value in values.items():
        getattr(mod.properties.inputs, inputs[name].identifier).value = value
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        coords = [tuple(v.co) for v in mesh.vertices]
        result = dict(v=len(mesh.vertices), e=len(mesh.edges), f=len(mesh.polygons),
                    volume=bm.calc_volume(signed=True),
                    nonmanifold=sum(not e.is_manifold for e in bm.edges),
                    bad_winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                    loose_vertices=sum(not v.link_edges for v in bm.verts),
                    min=[min(c[i] for c in coords) for i in range(3)] if coords else None,
                    max=[max(c[i] for c in coords) for i in range(3)] if coords else None)
        result.update(surface_audit(mesh))
        if strict:
            assert not any(result[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),result
        return result
    finally:
        bm.free()
        evaluated.to_mesh_clear()


def remove_fixture(obj):
    """Remove temporary evaluated objects to keep the test scene small."""
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def record(name, results, error=None):
    """Record assertions and preserve machine-readable geometry measurements."""
    records.append(dict(case=name, results=results, error=error))
    print('PASS' if error is None else 'FAIL', name, error or '', flush=True)


class GroupCalls(ast.NodeTransformer):
    """Exercise the same API with grouped extension materialization."""
    def visit_Call(self, node):
        self.generic_visit(node)
        if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == 'm':
            node.keywords.append(ast.keyword(arg='__inline__', value=ast.Constant(False)))
        return node

cases={
'rectangle': ('m.sweep(m.rectangle(2.,1.), nodes.curve_line(end=vector(0,0,2)))',4.),
'circle': ('m.sweep(m.circle(1.,32), nodes.curve_line(end=vector(0,0,2)))',2*math.pi),
'polygon': ('m.extrude(m.polygon([vector(0,0,0),vector(2,0,0),vector(2,1,0),vector(0,1,0)]), 3.)',6.),
'cube': ('m.cube(2.)',8.),
'polygon_clockwise': ('m.extrude(m.polygon([vector(0,0,0),vector(0,1,0),vector(2,1,0),vector(2,0,0)]),3.)',6.),
'polygon_concave': ('m.extrude(m.polygon([vector(0,0,0),vector(3,0,0),vector(3,1,0),vector(1,1,0),vector(1,2,0),vector(0,2,0)]),2.)',8.),
'revolve_large': ('m.revolve(m.polygon([vector(0,0,0),vector(1000,0,0),vector(1000,2,0),vector(0,2,0)]))',2*math.pi*1000**2),
'cube_int': ('m.cube(2)',8.),
'scale_negative': ('m.scale(m.cube(2.),vector(-1,2,3))',48.),
'polygon_tuples': ('m.extrude(m.polygon([(0.,0.,0.),(2.,0.,0.),(2.,1.,0.),(0.,1.,0.)]),3.)',6.),
'cylinder': ('m.cylinder(1.,2.,64)',2*math.pi),
'cone': ('m.cone(1.,3.,0.,64)',math.pi),
'sphere': ('m.sphere(1.,64,32)',4/3*math.pi),
'extrude': ('m.extrude(m.rectangle(2.,1.),3.)',6.),
'extrude_twist': ('m.extrude(m.rectangle(2.,1.),3.,twist=0.5,end_scale=0.5,segments=16)',None),
'extrude_negative': ('m.extrude(m.rectangle(2.,1.),-3.)',6.),
'revolve': ('m.revolve(m.polygon([vector(0,0,0),vector(1,0,0),vector(1,2,0),vector(0,2,0)]))',2*math.pi),
'revolve_partial': ('m.revolve(m.polygon([vector(0,0,0),vector(1,0,0),vector(1,2,0),vector(0,2,0)]),angle=3.14159265)',math.pi),
'revolve_negative': ('m.revolve(m.polygon([vector(.5,0,0),vector(1,0,0),vector(1,2,0),vector(.5,2,0)]),angle=-3.14159265)',.75*math.pi),
'sweep': ('m.sweep(m.circle(.5), nodes.curve_line(end=vector(0,0,2)))',.5*math.pi),
'loft': ('m.loft([m.circle(1.,64),m.translate(m.circle(.5,64),vector(0,0,2))])',math.pi*2*(1+.5+.25)/3),
'loft_three': ('m.loft([m.circle(1.,64),m.translate(m.circle(.5,64),vector(0,0,1)),m.translate(m.circle(1.,64),vector(0,0,2))],segments=2)',math.pi*2*(1+.5+.25)/3),
'union': ('m.union(m.cube(2.),m.translate(m.cube(2.),vector(1,0,0)))',12.),
'difference': ('m.difference(m.cube(2.),m.translate(m.cube(2.),vector(1,0,0)))',4.),
'intersection': ('m.intersection(m.cube(2.),m.translate(m.cube(2.),vector(1,0,0)))',4.),
'fillet': ('m.fillet(m.cube(2.),.1)',None),
'chamfer': ('m.chamfer(m.cube(2.),.1)',None),
'fillet_select': ('m.fillet(m.cube(2.),.1,selection=position().z > .5)',None),
 'translate': ('m.translate(m.cube(2.),vector(1,2,3))',8.),
 'rotate': ('m.rotate(m.translate(m.cube(2.),vector(2,0,0)),1.57079632679)',8.),
 'scale': ('m.scale(m.cube(2.),vector(1,2,3))',48.),
 'mirror': ('m.mirror(m.translate(m.cube(2.),vector(2,0,0)))',8.),
 'linear_pattern': ('m.linear_pattern(m.cube(.5),3,vector(1,0,0),realize=True)',.375),
 'rectangular_pattern': ('m.rectangular_pattern(m.cube(.5),3,2,realize=True)',.75),
 'rectangular_one': ('m.rectangular_pattern(m.cube(.5),1,3,realize=True)',.375),
 'circular_pattern': ('m.circular_pattern(m.cube(.5),4,2.,realize=True)',.5),
 'bounds': ('m.translate(m.cube(1.),m.bounds(m.translate(m.cube(2.),vector(2,3,4))).max)',1.),
 'flange': ('m.difference(m.cylinder(1.,.2),m.circular_pattern(m.cylinder(.05,1.),8,.75))',None),
}

for grouped in (False, True):
    for name, (expr, expected) in cases.items():
        case = name + ('_grouped' if grouped else '_inline')
        obj = None
        try:
            if grouped:
                expr = ast.unparse(GroupCalls().visit(ast.parse(expr, mode='eval')))
            group = compile_source('def main() -> Geometry:\n    return '+expr+'\n', case)
            obj, mod = fixture(group, case)
            r = evaluate(obj, mod)
            assert r['f'] and r['volume'] > 0, r
            assert not (r['nonmanifold'] or r['bad_winding'] or r['loose_vertices']), r
            if expected is not None:
                assert abs(r['volume']-expected) < max(.005, expected*.015), (r,expected)
            if name in ('fillet', 'chamfer', 'fillet_select'):
                assert r['v']>8 and r['volume']<8., r
            if name == 'bounds':
                assert all(abs(v-e)<1e-5 for v,e in zip(r['max'],[3.5,4.5,5.5])),r
            if name == 'cylinder':
                assert abs(r['min'][2]+1.)<1e-5 and abs(r['max'][2]-1.)<1e-5,r
            if name == 'cone':
                assert abs(r['min'][2]+1.5)<1e-5 and abs(r['max'][2]-1.5)<1e-5,r
            record(case,[r])
        except Exception as exc:
            traceback.print_exc()
            record(case,[],str(exc))
        finally:
            if obj is not None: remove_fixture(obj)


def run(name, src, values, verify):
    """Reevaluate multiple socket configurations on the same object and group."""
    obj = None
    results = []
    try:
        group = compile_source(src, name)
        obj, mod = fixture(group, name)
        for v in values:
            results.append(evaluate(obj, mod, v))
        verify(results)
        record(name,results)
        if name == 'dyn_flange':
            return group,obj,mod
    except Exception as exc:
        traceback.print_exc()
        record(name,results,str(exc))
    if obj is not None: remove_fixture(obj)
    return None

def close(a,b,t=.015): assert abs(a-b)<max(.0001,abs(b)*t),(a,b)
def valid(r): assert r['f'] and r['volume']>0 and not r['nonmanifold'] and not r['bad_winding'],r

def volume(expected):
 def check(results):
  for r,v in zip(results,expected):valid(r);close(r['volume'],v)
 return check

def counts(expected):
 def check(results):
  for r,v in zip(results,expected):
   assert r['v']==v,(r,v)
   if v:valid(r)
 return check

run('dyn_cube','''def main(size: Float=1.0) -> Geometry:
    return m.cube(size, __inline__=False)
''',[{'size':1.},{'size':2.},{'size':.5}],volume([1.,8.,.125]))
run('dyn_polygon_extrude','''def main(w: Float=2., h: Float=1., height_val: Float=3., steps: Int=1) -> Geometry:
    profile=m.polygon([vector(0,0,0),vector(w,0,0),vector(w,h,0),vector(0,h,0)], __inline__=False)
    return m.extrude(profile, height_val, segments=steps, __inline__=False)
''',[{'w':2.,'h':1.,'height_val':3.,'steps':1},{'w':4.,'h':2.,'height_val':2.,'steps':4}],volume([6.,16.]))
run('dyn_revolve','''def main(radius: Float=1., h: Float=2., angle: Float=6.283185307, segments: Int=64) -> Geometry:
    p=m.polygon([vector(0,0,0),vector(radius,0,0),vector(radius,h,0),vector(0,h,0)])
    return m.revolve(p, angle, segments, __inline__=False)
''',[{'radius':1.,'h':2.,'angle':math.tau,'segments':64},{'radius':1.,'h':2.,'angle':math.pi,'segments':32},{'radius':2.,'h':2.,'angle':math.tau,'segments':96}],volume([2*math.pi,math.pi,8*math.pi]))
run('dyn_sweep','''def main(height_val: Float=2., taper: Float=1., twist: Float=0.) -> Geometry:
    return m.sweep(m.rectangle(1.,1.),nodes.curve_line(end=vector(0,0,height_val)),twist=twist,end_scale=taper,__inline__=False)
''',[{'height_val':2.,'taper':1.,'twist':0.},{'height_val':3.,'taper':.5,'twist':0.}],volume([2.,1.75]))
run('dyn_loft','''def main(w: Float=2., h: Float=2., seg: Int=1) -> Geometry:
    bottom=m.rectangle(w,1.)
    top=m.translate(m.rectangle(w,1.),vector(0,0,h))
    return m.loft([bottom,top],segments=seg,__inline__=False)
''',[{'w':2.,'h':2.,'seg':1},{'w':4.,'h':3.,'seg':4}],volume([4.,12.]))
run('dyn_loft_different','''def main(n: Int=4) -> Geometry:
    return m.loft([m.circle(1.,4),m.translate(m.circle(1.,n),vector(0,0,2))],__inline__=False)
''',[{'n':4},{'n':32},{'n':4}],counts([8,128,8]))
run('dyn_linear','''def main(count: Int=3, offset: Vector=(1.,0.,0.)) -> Geometry:
    return m.linear_pattern(m.cube(.5),count,offset,realize=True,__inline__=False)
''',[{'count':3,'offset':(1.,0.,0.)},{'count':5,'offset':(0.,2.,0.)},{'count':0}],counts([24,40,0]))
run('dyn_rectangular','''def main(columns: Int=3, rows: Int=2) -> Geometry:
    return m.rectangular_pattern(m.cube(.5),columns,rows,realize=True,__inline__=False)
''',[{'columns':3,'rows':2},{'columns':1,'rows':3},{'columns':0,'rows':3}],counts([48,24,0]))
run('dyn_circular','''def main(count: Int=4, radius: Float=2.) -> Geometry:
    return m.circular_pattern(m.cube(.5),count,radius,realize=True,__inline__=False)
''',[{'count':4,'radius':2.},{'count':6,'radius':3.},{'count':0}],counts([32,48,0]))
run('dyn_rotate','''def main(a: Float=0., axis: Vector=(0.,0.,1.), pivot: Vector=(0.,0.,0.)) -> Geometry:
    return m.rotate(m.translate(m.cube(1.),vector(2,0,0)),a,axis,pivot,__inline__=False)
''',[{'a':0.,'axis':(0.,0.,1.),'pivot':(0.,0.,0.)},{'a':math.pi/2,'axis':(0.,0.,1.),'pivot':(1.,0.,0.)}],lambda r: (close(r[0]['max'][0],2.5),close(r[1]['max'][0],1.5),close(r[1]['max'][1],1.5)))
# Explicit check avoids assertion expressions in lambdas.
def bevel_check(r):
 for x in r:valid(x)
 assert r[1]['v']>r[0]['v']>r[2]['v']==8,r
 close(r[2]['volume'],8.)
run('dyn_bevel','''def main(radius: Float=.05, segments: Int=4, limit: Float=.5) -> Geometry:
    return m.fillet(m.cube(2.),radius,segments,selection=position().z>limit,__inline__=False)
''',[{'radius':.05,'segments':4,'limit':.5},{'radius':.1,'segments':8,'limit':.5},{'radius':.1,'segments':4,'limit':2.}],bevel_check)
def flange_check(rs):
 for r in rs:valid(r)
 assert rs[1]['v']>rs[0]['v'] and rs[1]['volume']<rs[0]['volume'],rs
saved=run('dyn_flange','''def main(count: Int=4, r: Float=.07) -> Geometry:
    body=m.cylinder(1.,.2)
    bore=m.cylinder(.4,1.)
    holes=m.circular_pattern(m.cylinder(r,1.),count,.75,__inline__=False)
    body=m.difference(m.difference(body,bore,solver="FLOAT"),holes,solver="FLOAT",__inline__=False)
    return m.fillet(body, .01, selection=position().z>.05, __inline__=False)
''',[{'count':4,'r':.07},{'count':8,'r':.07}],flange_check)

# Exact user-reported dimensions, with changed geometry after compilation.
flange_src='''def main(r: Float=1.1, bore: Float=.41, h: Float=.17, hr: Float=.07, count: Int=8, bc: Float=.75, edge: Float=.01) -> Geometry:
    body=m.cylinder(r,h)
    bore_geo=m.cylinder(bore,h*3)
    holes=m.circular_pattern(m.cylinder(hr,h*3),count,bc)
    body=m.difference(m.difference(body,bore_geo,solver="FLOAT"),holes,solver="FLOAT")
    return m.fillet(body,edge,selection=position().z>h*.25)
'''
base={'r':1.1,'bore':.41,'h':.17,'hr':.07,'count':8,'bc':.75,'edge':.01}
flange_vals=[dict(base,**v) for v in ({},{'r':1.,'bore':.4,'h':.2},{'r':1.2,'bore':.35,'h':.25,'count':6},{'r':.9,'bore':.3,'h':.12,'count':12,'bc':.65,'hr':.055},{'count':4},{'count':10},{'edge':.005},{'edge':.02},{'edge':.03},{'edge':.001},{'edge':0.})]
def verify_flange(rs):
 for r,v in zip(rs,flange_vals):
    valid(r)
    assert not r['loose_vertices'],r
    close(r['max_radius_xy'],v['r'],.00001)
    close(r['min'][2],-v['h']/2,.00001);close(r['max'][2],v['h']/2,.00001)
    assert r['v']-r['e']+r['f']==-2*v['count'],(r,v)
    exact_area=32*math.sin(math.tau/64)*(v['r']**2-v['bore']**2-v['count']*v['hr']**2)
    unrounded=exact_area*v['h']
    assert abs(r['volume']-unrounded)<unrounded*.02,(r,v,unrounded)
    if v['edge']>0:assert r['volume']<unrounded,(r,v,unrounded)
 assert rs[6]['volume']>rs[0]['volume']>rs[7]['volume']>rs[8]['volume'],rs
for grouped in (False,True):
 src=ast.unparse(GroupCalls().visit(ast.parse(flange_src))) if grouped else flange_src
 run('regression_flange_'+('grouped' if grouped else 'inline'),src,flange_vals,verify_flange)

# Both operators must consume the caller's offset, including a zero offset.
for op,arg in [('fillet','radius'),('chamfer','distance')]:
 def verify_bevel(rs):
    for r in rs:valid(r)
    assert rs[0]['v']==8 and abs(rs[0]['volume']-8.)<1e-10,rs
    assert rs[1]['v']>8 and rs[2]['v']==rs[1]['v'],rs
    assert 8.>rs[1]['volume']>rs[2]['volume'],rs
    for r in rs:
      assert all(abs(x+1.)<1e-5 for x in r['min']) and all(abs(x-1.)<1e-5 for x in r['max']),r
 run('regression_offset_'+op,f'''def main(value: Float=.01) -> Geometry:
    return m.{op}(m.cube(2.),{arg}=value, __inline__=False)
''',[{'value':0.},{'value':.02},{'value':.1}],verify_bevel)

def assert_cap(r):
    valid(r[0]); valid(r[2])
    assert r[0]['f']==r[2]['f']==6 and r[1]['f']==4 and r[1]['nonmanifold']==8,r

# Check runtime cap switching, animation via Scene Time, and all shipped examples.
run('dyn_cap','''def main(capped: Bool=True) -> Geometry:
    return m.extrude(m.rectangle(2.,1.),3.,cap=capped,__inline__=False)
''',[{'capped':True},{'capped':False},{'capped':True}],
    lambda r: assert_cap(r))

for path in sorted(args.legacy_examples.glob('*.nf')) if args.legacy_examples else []:
    obj = None
    results=[]
    try:
        group = compiler.create_expression_group(path.read_text(), 'example_'+path.stem)
        obj,mod=fixture(group,path.stem)
        if path.stem=='animated_revolution':
            for frame in (1,61,121):
                bpy.context.scene.frame_set(frame)
                results.append(evaluate(obj,mod))
            assert results[0]['v']==0,results
            valid(results[1]); valid(results[2])
            close(results[2]['volume'],results[1]['volume']*2,.03)
        else:
            results.append(evaluate(obj,mod))
            if path.stem in {'parametric_saddle', 'profile_perforated_plate',
                             'profile_nested_contours', 'profile_boolean_lens', 'profile_offset'}:
                # These examples intentionally produce open surfaces, not solids.
                # The focused example tests verify their exact boundary topology.
                r = results[0]
                assert r['f'] and r['nonmanifold'] and not r['bad_winding'] and not r['loose_vertices'],r
            else:
                valid(results[0])
        record('example_'+path.stem,results)
    except Exception as exc:
        traceback.print_exc();record('example_'+path.stem,results,str(exc))
    finally:
        if obj is not None:remove_fixture(obj)
# Validate the surface detector independently of the modeling implementation.
for name, verts, faces, expected in [
    ('audit_coplanar_overlap', [(0,0,0),(2,0,0),(0,2,0),(.2,.2,0),(1,.2,0),(.2,1,0)], [(0,1,2),(3,4,5)], 'coplanar_overlaps'),
    ('audit_transverse_crossing', [(0,0,0),(2,0,0),(0,2,0),(.5,.3,-1),(.5,.3,1),(.5,1.3,0)], [(0,1,2),(3,4,5)], 'crossings'),
    ('audit_degenerate', [(0,0,0),(1,0,0),(2,0,0)], [(0,1,2)], 'degenerate_triangles'),
    ('audit_shared_edge', [(0,0,0),(1,0,0),(1,1,0),(0,1,0)], [(0,1,2),(0,2,3)], None),
]:
    mesh=bpy.data.meshes.new(name)
    try:
        mesh.from_pydata(verts,[],faces)
        mesh.update()
        result=surface_audit(mesh)
        if expected is not None: assert result[expected]>0,result
        else: assert not any(result[k] for k in ('degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),result
        record(name,[result])
    except Exception as exc:
        traceback.print_exc(); record(name,[],str(exc))
    finally: bpy.data.meshes.remove(mesh)

if saved:
    bpy.ops.wm.save_as_mainfile(filepath=str(args.output/'persistence.blend'))
(args.output/'results.json').write_text(json.dumps(records,indent=2))
failures=[r for r in records if r['error'] is not None]
print(f'SUMMARY {len(records)-len(failures)}/{len(records)} passed',flush=True)
assert not failures,[r['case'] for r in failures]
