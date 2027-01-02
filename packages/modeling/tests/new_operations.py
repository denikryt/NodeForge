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

def near(a,b,tol=1e-4): assert abs(a-b)<=tol,(a,b,tol)
def vecnear(a,b):
    for x,y in zip(a,b): near(x,y)
def solid(r,vol=None,tol=.005):
    assert r['f'] and r['volume']>0 and not any(r[k] for k in ('nonmanifold','bad_winding','loose_vertices')),r
    if vol is not None: near(r['volume'],vol,tol)
def boxcheck(r,lo,hi,vol=None):
    solid(r,vol);vecnear(r['min'],lo);vecnear(r['max'],hi)
def euler(r,v): assert r['v']-r['e']+r['f']==v,r
def eq(a,b): assert a==b,(a,b)
cases=[
('box','m.box(q,2.,3.)',[(1.,32),(2.,32)],lambda r,q,n:boxcheck(r,[-q/2,-1,-1.5],[q/2,1,1.5],q*6)),
('tube','m.tube(1.,q,2.,n)',[(.4,32),(.6,64)],lambda r,q,n:(solid(r,n*math.sin(math.tau/n)*(1-q*q),.0001),near(r['min'][2],-1),near(r['max'][2],1),euler(r,0))),
('rounded_rectangle','m.extrude(m.rounded_rectangle(2.,1.,q,n),1.)',[(0.,8),(.2,8),(.3,12)],lambda r,q,n:(solid(r,2-(4-math.pi)*q*q,.003),vecnear(r['min'],[-1,-.5,0]),vecnear(r['max'],[1,.5,1]))),
('ellipse','m.extrude(m.ellipse(q,1.,n),2.)',[(2.,32),(3.,64)],lambda r,q,n:(solid(r,n*math.sin(math.tau/n)*q/4,.001),vecnear(r['min'],[-q/2,-.5,0]),vecnear(r['max'],[q/2,.5,2]))),
('superellipse','m.extrude(m.superellipse(2.,1.,q,n),1.)',[(2.,64),(4.,96),(.8,96)],lambda r,q,n:(solid(r,2*math.gamma(1+1/q)**2/math.gamma(1+2/q),.025),vecnear(r['min'],[-1,-.5,0]),vecnear(r['max'],[1,.5,1]))),
('polyline','m.sweep(m.circle(.1,32),m.polyline([vector(0,0,0),vector(0,0,q)]))',[(1.,32),(2.,32)],lambda r,q,n:solid(r,math.pi*.01*q,.001)),
('polyline_closed','m.extrude(m.polyline([(0.,0.,0.),(2.,0.,0.),vector(2,q,0),vector(0,q,0)],closed=True),1.)',[(1.,32),(2.,32)],lambda r,q,n:solid(r,2*q)),
('hole_through','m.hole(m.box(2.,2.,2.),q,4.,origin=vector(0,0,-2),segments=n)',[(.2,32),(.4,64)],lambda r,q,n:(solid(r,8-n*math.sin(math.tau/n)*q*q,.001),euler(r,0))),
('hole_blind_axis','m.hole(m.box(2.,2.,2.),.2,q,origin=vector(1.1,0,0),axis=vector(-1,0,0),segments=n)',[(.6,32),(1.,64)],lambda r,q,n:(solid(r,8-n*math.sin(math.tau/n)*.02*(q-.1),.001),euler(r,2))),
('pocket','m.pocket(m.box(2.,2.,2.),m.rectangle(.5,.4),q,origin=vector(0,0,1.1),axis=vector(0,0,-1))',[(.6,32),(1.,32)],lambda r,q,n:(solid(r,8-.2*(q-.1),.001),euler(r,2))),
('anchor','m.translate(m.cube(.2),m.anchor(m.box(q,2.,3.),"top_front_right"))',[(2.,32),(4.,32)],lambda r,q,n:boxcheck(r,[q/2-.1,-1.1,1.4],[q/2+.1,-.9,1.6],.008)),
('align','m.align(m.translate(m.cube(1.),vector(4,5,6)),m.box(q,2.,3.),source_anchor="left",target_anchor="right",axes="X",offset=vector(.2,0,0))',[(2.,32),(4.,32)],lambda r,q,n:boxcheck(r,[q/2+.2,4.5,5.5],[q/2+1.2,5.5,6.5],1.)),
('attach','m.attach(m.cube(1.),m.translate(m.box(2.,2.,q),vector(2,3,4)),offset=vector(0,0,.2))',[(2.,32),(4.,32)],lambda r,q,n:boxcheck(r,[1.5,2.5,4+q/2+.2],[2.5,3.5,5+q/2+.2],1.)),
('snap_instances','nodes.realize_instances(geometry=m.snap_to_surface(nodes.mesh_line(count=3,start_location=vector(-.5,0,3),offset=vector(.5,0,0)),m.box(2.,2.,q),offset=.2,instance=m.cube(.1)))',[(1.,32),(2.,32)],lambda r,q,n:(solid(r,.003),vecnear(r['min'],[-.55,-.05,q/2+.15]),vecnear(r['max'],[.55,.05,q/2+.25]))),
('snap_normal','nodes.realize_instances(geometry=m.snap_to_surface(nodes.mesh_line(count=2,start_location=vector(3,-.5,0),offset=vector(0,1,0)),m.box(q,2.,2.),direction=vector(-1,0,0),offset=.4,instance=m.box(.1,.1,.6)))',[(1.,32),(2.,32)],lambda r,q,n:(solid(r,.012),vecnear(r['min'],[q/2+.1,-.55,-.05]),vecnear(r['max'],[q/2+.7,.55,.05]))),
('snap_miss','nodes.realize_instances(geometry=m.snap_to_surface(nodes.mesh_line(count=3,start_location=vector(-2,0,3),offset=vector(2,0,0)),m.box(q,2.,2.),offset=.2,instance=m.cube(.1)))',[(1.,32),(2.,32)],lambda r,q,n:(solid(r,.001),vecnear(r['min'],[-.05,-.05,1.15]),vecnear(r['max'],[.05,.05,1.25]))),
('snap_points','m.snap_to_surface(nodes.mesh_line(count=3,start_location=vector(-2,0,3),offset=vector(2,0,0)),m.box(q,2.,2.),offset=.2)',[(1.,32),(2.,32)],lambda r,q,n:(eq(r['v'],3),vecnear(r['min'],[-2,0,1.2]),vecnear(r['max'],[2,0,3]))),
('zero_radius','m.circular_pattern(m.translate(m.cube(.1),vector(1,0,0)),n,0.,realize=True)',[(1.,4),(1.,8)],lambda r,q,n:(solid(r,n*.001),vecnear(r['min'],[-1.05,-1.05,-.05]),vecnear(r['max'],[1.05,1.05,.05]))),
]
for grouped in (False,True):
    for name,expr,values,verify in cases:
        case=name+('_grouped' if grouped else '_inline'); obj=None; results=[]
        try:
            if grouped: expr=ast.unparse(GroupCalls().visit(ast.parse(expr,mode='eval')))
            group=compile_source('def main(q: Float = 1.0, n: Int = 32) -> Geometry:\n    return '+expr+'\n',case)
            obj,mod=fixture(group,case)
            for q,n in values:
                r=evaluate(obj,mod,{'q':q,'n':n});results.append(r);verify(r,q,n)
            record(case,results)
        except Exception as exc:
            traceback.print_exc();record(case,results,str(exc))
        finally:
            if obj is not None:remove_fixture(obj)
(args.output/'new_operations.json').write_text(json.dumps(records,indent=2))
failures=[r for r in records if r['error'] is not None]
print(f'SUMMARY {len(records)-len(failures)}/{len(records)} passed',flush=True)
assert not failures,[r['case'] for r in failures]
