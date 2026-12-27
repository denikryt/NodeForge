"""Evaluate parametric geometry through the installed package and native Blender modifiers."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile
import traceback

import bpy
import bmesh
from mathutils.kdtree import KDTree
sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit

parser = argparse.ArgumentParser()
parser.add_argument('--nodeforge', type=Path, required=True)
parser.add_argument('--package', type=Path, required=True)
parser.add_argument('--output', type=Path, required=True)
args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(args.nodeforge.resolve().parent))
from NodeForge.environment import packages
from NodeForge.workflow import compiler
isolated = tempfile.TemporaryDirectory(prefix='nodeforge-parametric-')
packages.set_packages_dir_for_tests(Path(isolated.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)
records = []

HEADER = 'from packages import modeling as m\nfrom packages import nodes\n'
PARAMETERS = 'nu: Int = 12, nv: Int = 9, cu: Bool = False, cv: Bool = False, amp: Float = 0.25'
TRIG = '''    t = position().x * 6.283185307179586
    s = position().y * 6.283185307179586
    ct = nodes.math(operation="COSINE", value=t)
    st = nodes.math(operation="SINE", value=t)
    cs = nodes.math(operation="COSINE", value=s)
    ss = nodes.math(operation="SINE", value=s)
'''

def compile_case(name, body):
    """Compile a function and attach its group to an actual modifier."""
    source = HEADER + 'def main(' + PARAMETERS + ') -> Geometry:\n' + body
    group = compiler.create_expression_group(source, name)
    obj = bpy.data.objects.new(name, bpy.data.meshes.new(name+'_input'))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('Geometry Nodes', 'NODES')
    mod.node_group = group
    return obj, mod

def evaluate(obj, mod, values, verify):
    """Update sockets, then inspect the evaluated mesh and its topology."""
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
        audit = surface_audit(mesh)
        assert not any(audit[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')), audit
        result = dict(v=len(mesh.vertices), e=len(mesh.edges), f=len(mesh.polygons),
                      boundary_edges=sum(e.is_boundary for e in bm.edges),
                      nonmanifold_edges=sum(not e.is_manifold for e in bm.edges),
                      bad_winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                      volume=bm.calc_volume(signed=True), **audit)
        verify(mesh, result, values)
        return result
    finally:
        bm.free()
        evaluated.to_mesh_clear()

def n_axis(n, closed):
    """Expected unique samples and parameter denominator."""
    n = max(n, 3 if closed else 2)
    return n, n if closed else n-1

def match(mesh, expected):
    """Map actual vertices to analytical samples, requiring a bijection."""
    assert len(mesh.vertices) == len(expected), (len(mesh.vertices),len(expected))
    tree = KDTree(len(expected))
    for i,p in enumerate(expected):
        tree.insert(p,i)
    tree.balance()
    mapping = []
    for v in mesh.vertices:
        _, index, distance = tree.find(v.co)
        assert distance < 2e-5, (tuple(v.co), expected[index], distance)
        mapping.append(index)
    assert len(set(mapping)) == len(expected), mapping
    return mapping

def verify_curve(formula, index_order=False):
    """Check every point and every edge of an open or cyclic spline."""
    def verify(mesh,r,p):
        n,d = n_axis(p['nu'],p['cu'])
        wanted = [formula(i/d,i,p['amp']) for i in range(n)]
        mapping = match(mesh,wanted)
        assert r['f']==0 and r['e']==n-1+int(p['cu']),r
        edges = {frozenset(mapping[i] for i in e.vertices) for e in mesh.edges}
        expected = {frozenset((i,(i+1)%n)) for i in range(n-1+int(p['cu']))}
        assert edges==expected,(edges,expected)
        if index_order:
            assert mapping == list(range(n)), mapping
    return verify

def verify_surface(formula, *, outward=False):
    """Check all analytical sample positions, quad connectivity and boundary counts."""
    def verify(mesh,r,p):
        nu,du = n_axis(p['nu'],p['cu'])
        nv,dv = n_axis(p['nv'],p['cv'])
        expected = [formula(i/du,j/dv,p['amp']) for i in range(nu) for j in range(nv)]
        mapping = match(mesh,expected)
        faces = {frozenset(mapping[i] for i in f.vertices) for f in mesh.polygons}
        wanted = set()
        for i in range(du):
            for j in range(dv):
                wanted.add(frozenset((i*nv+j,((i+1)%nu)*nv+j,((i+1)%nu)*nv+(j+1)%nv,i*nv+(j+1)%nv)))
        assert faces==wanted and r['f']==len(wanted), (r, len(wanted))
        assert all(len(f.vertices)==4 for f in mesh.polygons)
        assert r['e']==du*nv+dv*nu,r
        assert r['boundary_edges']==(0 if p['cu'] else 2*dv)+(0 if p['cv'] else 2*du),r
        assert not r['bad_winding'],r
        if outward and p['cu'] and p['cv']:
            assert r['volume']>0,r
    return verify

def v(nu,nv=9,cu=False,cv=False,amp=.25):
    return dict(nu=nu,nv=nv,cu=cu,cv=cv,amp=amp)

def run(name,body,values,verify):
    """Run one case in a single compiled group with changed modifier inputs."""
    obj=None
    record=dict(case=name,results=[],error=None)
    try:
        obj,mod=compile_case(name,body)
        for parameters in values:
            record['results'].append(dict(inputs=parameters,geometry=evaluate(obj,mod,parameters,verify)))
    except Exception as exc:
        traceback.print_exc()
        record['error']=str(exc)
    finally:
        if obj is not None:
            bpy.data.objects.remove(obj,do_unlink=True)
    records.append(record)
    print(('PASS' if record['error'] is None else 'FAIL'),name,record['error'] or '',flush=True)

for grouped in (False,True):
    opt=', __inline__=False' if grouped else ''
    suffix='_grouped' if grouped else '_inline'
    curve=lambda field,closed='cu': '    c = m.parametric_curve(nu, '+field+', closed='+closed+opt+')\n    return nodes.curve_to_mesh(curve=c)\n'
    surface=lambda field,cu='cu',cv='cv': '    return m.parametric_surface(nu, nv, '+field+', closed_u='+cu+', closed_v='+cv+opt+')\n'
    run('curve_index'+suffix,curve('vector(position().x, (index()*1.0)*amp, position().x**2)'),
        [v(7),v(13,amp=.5),v(1)],
        verify_curve(lambda t,i,a:(t,i*a,t*t),index_order=True))
    run('curve_helix'+suffix,TRIG+curve('vector(ct, st, position().x*amp)'),
        [v(7),v(16,amp=2),v(3)],
        verify_curve(lambda t,i,a:(math.cos(math.tau*t),math.sin(math.tau*t),t*a)))
    run('curve_periodic'+suffix,TRIG+curve('vector(ct*(1+amp*nodes.math(operation="COSINE",value=t*3.0)), st*(1+amp*nodes.math(operation="COSINE",value=t*3.0)), 0)'),
        [v(24,cu=True),v(37,cu=True,amp=.15),v(1,cu=True)],
        verify_curve(lambda t,i,a:((1+a*math.cos(3*math.tau*t))*math.cos(math.tau*t),(1+a*math.cos(3*math.tau*t))*math.sin(math.tau*t),0)))
    run('curve_literal_closure'+suffix,TRIG+curve('vector(ct,st,0)','True'),
        [v(8,cu=True),v(12,cu=True)],
        verify_curve(lambda t,i,a:(math.cos(math.tau*t),math.sin(math.tau*t),0)))
    run('surface_open'+suffix,surface('vector(position().x*2, position().y, amp*position().x*position().y)'),
        [v(7,11),v(14,5,amp=.8),v(1,1)],
        verify_surface(lambda u,w,a:(2*u,w,a*u*w)))
    run('surface_cylinder_u'+suffix,TRIG+surface('vector(ct,st,position().y*amp)'),
        [v(14,5,True),v(23,8,True,amp=2),v(1,2,True)],
        verify_surface(lambda u,w,a:(math.cos(math.tau*u),math.sin(math.tau*u),w*a)))
    run('surface_cylinder_v'+suffix,TRIG+surface('vector(cs,ss,position().x*amp)'),
        [v(6,15,False,True),v(9,23,False,True,amp=2),v(2,1,False,True)],
        verify_surface(lambda u,w,a:(math.cos(math.tau*w),math.sin(math.tau*w),u*a)))
    run('surface_torus'+suffix,TRIG+surface('vector((1+amp*cs)*ct,(1+amp*cs)*st,amp*ss)'),
        [v(24,12,True,True),v(31,19,True,True,amp=.4),v(7,5,True,True)],
        verify_surface(lambda u,w,a:((1+a*math.cos(math.tau*w))*math.cos(math.tau*u),(1+a*math.cos(math.tau*w))*math.sin(math.tau*u),a*math.sin(math.tau*w)),outward=True))
    run('surface_literal_open'+suffix,surface('position()', 'False','False'),
        [v(5,7),v(10,3)],verify_surface(lambda u,w,a:(u,w,0)))

    dynamic_angles = """    if cu:
        span_u = 6.283185307179586
    else:
        span_u = 3.141592653589793
    if cv:
        span_v = 6.283185307179586
    else:
        span_v = 3.141592653589793
""" + TRIG.replace("position().x * 6.283185307179586", "position().x * span_u").replace("position().y * 6.283185307179586", "position().y * span_v")
    def dynamic_formula(mesh,r,p):
        su=math.tau if p['cu'] else math.pi
        sv=math.tau if p['cv'] else math.pi
        verify_surface(lambda u,w,a:((1+a*math.cos(sv*w))*math.cos(su*u),
                        (1+a*math.cos(sv*w))*math.sin(su*u),a*math.sin(sv*w)),outward=True)(mesh,r,p)
    run('surface_dynamic_closure'+suffix,dynamic_angles+surface('vector((1+amp*cs)*ct,(1+amp*cs)*st,amp*ss)'),
        [v(11,9),v(12,8,True),v(13,10,False,True),v(15,11,True,True),v(10,7)],dynamic_formula)
    run('surface_small_periodic'+suffix,TRIG+surface('vector((1+amp*cs)*ct,(1+amp*cs)*st,amp*ss)*0.0001'),
        [v(13,11,True,True)],
        verify_surface(lambda u,w,a:tuple(q*.0001 for q in ((1+a*math.cos(math.tau*w))*math.cos(math.tau*u),(1+a*math.cos(math.tau*w))*math.sin(math.tau*u),a*math.sin(math.tau*w))),outward=True))
    def solid(mesh,r,p):
        assert r['f'] and r['volume']>0 and not r['nonmanifold_edges'] and not r['bad_winding'],r
    def disk(mesh,r,p):
        solid(mesh,r,p)
        n=p['nu']
        points=[((1+p['amp']*math.cos(3*math.tau*i/n))*math.cos(math.tau*i/n),
                 (1+p['amp']*math.cos(3*math.tau*i/n))*math.sin(math.tau*i/n)) for i in range(n)]
        area=sum(a[0]*b[1]-a[1]*b[0] for a,b in zip(points,points[1:]+points[:1]))/2
        assert abs(r['volume']-area*.5)<1e-5,(r,area)
    run('curve_extrude'+suffix,TRIG+
        '    c = m.parametric_curve(nu, vector(ct*(1+amp*nodes.math(operation="COSINE",value=t*3.0)),st*(1+amp*nodes.math(operation="COSINE",value=t*3.0)),0),closed=True'+opt+')\n'
        '    return m.extrude(c,.5'+opt+')\n',[v(24),v(48,amp=.1)],disk)
    run('curve_sweep'+suffix,TRIG+
        '    c = m.parametric_curve(nu,vector(ct,st,position().x*2),closed=False'+opt+')\n'
        '    return m.sweep(m.circle(.04,12),c'+opt+')\n',[v(24),v(64)],solid)

(args.output/'parametric_geometry.json').write_text(json.dumps(records,indent=2))
failures=[r for r in records if r['error']]
print(f'SUMMARY {len(records)-len(failures)}/{len(records)} cases passed',flush=True)
assert not failures,[r['case'] for r in failures]
