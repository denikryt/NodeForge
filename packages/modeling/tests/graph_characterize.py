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


def evaluate(obj, mod, values=None):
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
        return dict(v=len(mesh.vertices), e=len(mesh.edges), f=len(mesh.polygons),
                    volume=bm.calc_volume(signed=True),
                    nonmanifold=sum(not e.is_manifold for e in bm.edges),
                    bad_winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                    loose_vertices=sum(not v.link_edges for v in bm.verts),
                    min=[min(c[i] for c in coords) for i in range(3)] if coords else None,
                    max=[max(c[i] for c in coords) for i in range(3)] if coords else None)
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


from collections import Counter

def input_used(n,s):
    if not s.enabled:return False
    if n.bl_idname=='GeometryNodeSwitch' and not n.inputs['Switch'].is_linked:
        return s.name not in ('False','True') or s.name==('True' if n.inputs['Switch'].default_value else 'False')
    if n.bl_idname=='GeometryNodeMeshBevel' and n.inputs['Affect Kind'].default_value=='Edges' and s.name=='Offset':return False
    return True

def graph_info(group):
    groups={group};pending=[group]
    while pending:
        t=pending.pop()
        for n in t.nodes:
            child=getattr(n,'node_tree',None)
            if child and child not in groups:groups.add(child);pending.append(child)
    out=[]
    for t in sorted(groups,key=lambda t:t.name):
        live=set();stack=[n for n in t.nodes if n.bl_idname=='NodeGroupOutput' and n.is_active_output]
        while stack:
            n=stack.pop()
            if n in live:continue
            live.add(n)
            stack.extend(l.from_node for s in n.inputs if input_used(n,s) for l in s.links if l.is_valid)
        nodes=[n for n in t.nodes if n.bl_idname not in ('NodeGroupInput','NodeGroupOutput','NodeFrame')]
        out.append(dict(name=t.name,count=len(nodes),types=dict(Counter(n.bl_idname for n in nodes)),dead=[(n.name,n.bl_idname,getattr(n,'operation','')) for n in nodes if n not in live]))
    return out

cases={
 'sweep_default':'m.sweep(m.rectangle(2.,1.),nodes.curve_line(end=vector(0,0,2)),profile_mode="CONTOUR")',
 'extrude_default':'m.extrude(m.rectangle(2.,1.),3.)',
 'extrude_open':'m.extrude(m.rectangle(2.,1.),3.,cap=False,profile_mode="CONTOUR")',
 'revolve_full':'m.revolve(m.polygon([vector(0,0,0),vector(1,0,0),vector(1,2,0),vector(0,2,0)]),profile_mode="CONTOUR")',
 'extrude_region':'m.extrude(m.fill_profile(join([m.rectangle(4,4),m.rectangle(2,2)])),2.,profile_mode="REGION")',
 'sweep_auto':'m.sweep(m.rectangle(2.,1.),nodes.curve_line(end=vector(0,0,2)))',
 'loft_region':'m.loft([m.fill_profile(m.rectangle(2,2)),m.translate(m.fill_profile(m.rectangle(2,2)),(0.,0.,2.))],profile_mode="REGION")',
 'transform_identity':'m.transform(m.cube(1.))',
 'transform_pivot':'m.transform(m.cube(1.),translation=(1.,2.,3.),rotation=m.orient((1.,0.,1.)),scale=(2.,1.,.5),pivot=(.5,0.,0.))',
 'orient_static':'m.transform(m.cube(1.),rotation=m.orient((1.,0.,1.)))',
 'point_identity':'m.translate(m.cube(1.),m.transform_point((1.,2.,3.)))',
 'twist_identity':'m.twist(m.cube(1.))',
 'bend_identity':'m.bend(m.cube(1.))',
 'taper_identity':'m.taper(m.cube(1.))',
 'displace_identity':'m.displace(m.cube(1.))',
 'taper_bad_factor':'m.taper(m.cube(1.),0.)',
 'bend_bad_direction':'m.bend(m.cube(1.),.8,direction=(0,0,1))',
 'twist_active':'m.twist(m.cube(1.),.7)',
 'bend_active':'m.bend(m.cube(1.),.7)',
 'taper_active':'m.taper(m.cube(1.),.7)',
 'displace_active':'m.displace(m.cube(1.),(1,2,3))',
 'rotate_origin':'m.rotate(m.cube(2.),1.)',
 'scale_positive':'m.scale(m.cube(2.),(1.,2.,3.))',
 'translate_identity':'m.translate(m.cube(2.))',
 'rotate_identity':'m.rotate(m.cube(2.))',
 'scale_identity':'m.scale(m.cube(2.))',
 'linear_instances':'m.linear_pattern(m.cube(.5),3)',
 'circular_instances':'m.circular_pattern(m.cube(.5),8,2.,rotate_instances=False)',
 'fillet':'m.fillet(m.cube(2.),.03)',
 'chamfer':'m.chamfer(m.cube(2.),.03)',
 'bounds_one':'m.translate(m.cube(1.),m.bounds(m.cube(2.)).max)',
 'surface_from_boundaries':'m.surface_from_boundaries(nodes.curve_line(start=(0,0,0),end=(2,0,0)),nodes.curve_line(start=(0,1,1),end=(2,1,1)),nodes.curve_line(start=(0,0,0),end=(0,1,1)),nodes.curve_line(start=(2,0,0),end=(2,1,1)),8,5)',
 'extrude_until':'m.extrude_until(profile=m.rectangle(width=1,height=2),target=m.translate(geometry=m.fill_profile(profile=m.rectangle(width=4,height=4)),offset=(0,0,3)))',
 'section':'m.section(geometry=m.cube(size=2),origin=(0,0,0.3))',
 'intersection_curve':'m.intersection_curve(a=m.cube(size=2),b=m.translate(geometry=m.cube(size=2),offset=(.7,.3,.4)))',
 'cap':'m.cap(geometry=m.extrude(profile=m.rectangle(width=2,height=3),height=2,cap=False,profile_mode="CONTOUR"),origin=(0,0,2))',
 'loft_two':'m.loft([m.rectangle(1.,1.),m.translate(m.rectangle(2.,2.),(0.,0.,2.))])',
 'flange':'m.fillet(m.difference(m.difference(m.cylinder(1.1,.17),m.cylinder(.41,.51)),m.circular_pattern(m.cylinder(.07,.51),8,.75)),.01,selection=position().z>.0425)',
}
for grouped in (False,True):
 for name,expr in cases.items():
    name=name+('_grouped' if grouped else '_inline')
    if grouped:expr=ast.unparse(GroupCalls().visit(ast.parse(expr,mode='eval')))
    try:
        g=compile_source('def main() -> Geometry:\n    return '+expr+'\n',name)
        info=graph_info(g)
        dead=[d for x in info for d in x['dead']]
        if name=='bounds_one_inline':
            # The extension ABI requires all four named results even if the caller
            # reads only .max; NodeForge does not yet prune unused result paths.
            assert sorted(d[2] for d in dead)==['ADD','SCALE','SUBTRACT'],info
        else:
            assert not dead,info
        types=Counter()
        for x in info:types.update(x['types'])
        if name.startswith('sweep_default_'):
            assert types['GeometryNodeCurveToMesh']==1 and types['GeometryNodeSetCurveTilt']==0 and types['GeometryNodeSplineParameter']==0,info
        if name.startswith(('extrude_open_','revolve_full_')):
            assert types['GeometryNodeMeshCircle']==0,info
        if name.startswith(('translate_identity_','rotate_identity_','scale_identity_','transform_identity_')):
            assert types['GeometryNodeTransform']==0,info
        if name.startswith(('twist_identity_','bend_identity_','taper_identity_','displace_identity_','bend_bad_direction_','taper_bad_factor_')):
            assert types['GeometryNodeSetPosition']==0 and types['GeometryNodeRealizeInstances']==0,info
        if name.startswith(('twist_active_','bend_active_','taper_active_','displace_active_')):
            assert types['GeometryNodeSetPosition']==1 and types['GeometryNodeRealizeInstances']==1,info
        if name.startswith(('linear_instances_','circular_instances_')):
            assert types['GeometryNodeRealizeInstances']==0,info
        if name.startswith('scale_positive_'):
            assert types['GeometryNodeTransform']==1 and types['GeometryNodeFlipFaces']==0,info
        if name.startswith(('rotate_origin_','transform_pivot_','orient_static_')):
            assert types['GeometryNodeTransform']==1,info
        record(name,info)
        print('GRAPH',name,'nodes',sum(x['count'] for x in info),'dead',[(x['name'],x['dead']) for x in info if x['dead']],flush=True)
    except Exception as exc:traceback.print_exc();record(name,[],str(exc))
(args.output/'graphs.json').write_text(json.dumps(records,indent=2))
failed=[r['case'] for r in records if r['error']]
print(f'GRAPH SUMMARY {len(records)-len(failed)}/{len(records)} passed',flush=True)
assert not failed,failed
