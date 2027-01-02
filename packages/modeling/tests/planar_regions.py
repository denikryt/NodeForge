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
            area=sum(f.calc_area() for f in bm.faces),euler=len(bm.verts)-len(bm.edges)+len(bm.faces),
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

for grouped in (False,True):
    opt=', __inline__=False' if grouped else ''
    suffix='_grouped' if grouped else '_inline'
    fill=lambda s,rule='EVEN_ODD':'m.fill_profile('+s+',fill_rule="'+rule+'"'+opt+')'
    regionop=lambda op,a,b:'m.profile_'+op+'('+a+','+b+opt+')'
    rec=lambda a,b:'m.rectangle('+str(a)+','+str(b)+')'
    shift=lambda geom,x,y='0':'m.translate('+geom+',vector('+str(x)+','+str(y)+',0))'
    outer=rec(4,4)
    inner=rec(2,2)
    run('fill_nested'+suffix,'    return '+fill('join(['+outer+','+inner+','+rec(1,1)+'])')+'\n',
        [(0,32)],lambda r,q,n:validate(r,13,2,1))
    run('fill_disconnected'+suffix,'    return '+fill('join(['+rec(2,2)+','+shift(rec(1,1),'q')+'])')+'\n',
        [(3,32),(5,32)],lambda r,q,n:validate(r,5,2,0))
    run('fill_open_ignored'+suffix,'    return '+fill('join(['+rec(2,2)+',m.polyline([(3,0,0),(4,0,0),(4,1,0)])])')+'\n',
        [(0,32)],lambda r,q,n:validate(r,4,1,0))
    run('fill_nonzero'+suffix,'    return '+fill('join(['+outer+','+inner+'])','NON_ZERO')+'\n',
        [(0,32)],lambda r,q,n:validate(r,16,1,0))
    run('fill_overlap_xor'+suffix,'    return '+fill('join(['+rec(2,2)+','+shift(rec(2,2),'q')+'])')+'\n',
        [(.5,32),(1,32),(3,32)],lambda r,q,n:validate(r,8-4*max(0,2-abs(q)),2,0))
    run('parametric_region'+suffix,'''    t = position().x * 6.283185307179586
    x = q * nodes.math(operation="COSINE", value=t)
    y = q * nodes.math(operation="SINE", value=t)
    c = m.parametric_curve(n, vector(x, y, 0), closed=True)
    return m.profile_difference(c,m.circle(q/2,n)'''+opt+')\n',
        [(1,24),(2,64)],lambda r,q,n:validate(r,n*math.sin(math.tau/n)*q*q*0.375,1,1,tol=1e-4))
    # Overlap, exact identity, adjacent common edge, disjoint, empty.
    for op in ['union','difference','intersection']:
        a,b=rec(2,2),shift(rec(2,2),'q')
        def verify(r,q,n,op=op):
            overlap=2*max(0,2-abs(q))
            area={'union':8-overlap,'difference':4-overlap,'intersection':overlap}[op]
            c= (2 if abs(q)>2 else 1) if op=='union' else (1 if area>0 else 0)
            validate(r,area,c,0)
        run(op+'_rectangles'+suffix,'    return '+regionop(op,a,b)+'\n',[(.5,32),(1.25,32),(0,32),(2,32),(3,32)],verify)
    a=fill('join(['+outer+','+inner+'])')
    run('boundary_roundtrip'+suffix,'    r = '+a+'\n    return '+fill('m.profile_boundary(r'+opt+')')+'\n',
        [(0,32)],lambda r,q,n:validate(r,12,1,1))
    run('difference_hole'+suffix,'    return '+regionop('difference',outer,'m.circle(q,n)')+'\n',
        [(.5,24),(1,64)],lambda r,q,n:validate(r,16-n*math.sin(math.tau/n)*q*q/2,1,1))
    run('intersection_with_hole'+suffix,'    return '+regionop('intersection',a,rec(3,3))+'\n',
        [(0,32)],lambda r,q,n:validate(r,5,1,1))
    run('union_fill_hole'+suffix,'    return '+regionop('union',a,inner)+'\n',
        [(0,32)],lambda r,q,n:validate(r,16,1,0))
    run('difference_split'+suffix,'    return '+regionop('difference',outer,rec(1,6))+'\n',
        [(0,32)],lambda r,q,n:validate(r,12,2,0))
    # Empty operand and output can participate in the next boolean.
    empty=regionop('difference',inner,inner)
    run('empty_union'+suffix,'    return '+regionop('union',empty,inner)+'\n',
        [(0,32)],lambda r,q,n:validate(r,4,1,0))
    run('empty_intersection'+suffix,'    return '+regionop('intersection',empty,inner)+'\n',
        [(0,32)],lambda r,q,n:validate(r,0,0,0))
    # Rotated overlap with an analytical intersection area; includes different tessellations.
    for op in ['union','difference','intersection']:
        b='m.rotate('+rec(2,2)+',q)'
        def rotated(r,q,n,op=op):
            overlap=4-2*(2-math.sqrt(2))**2 if abs(q-math.pi/4)<.1 else 4
            area={'union':8-overlap,'difference':4-overlap,'intersection':overlap}[op]
            validate(r,area,4 if op=='difference' and area>1e-5 else (1 if area>1e-5 else 0),0,tol=1e-4)
        run(op+'_rotated'+suffix,'    return '+regionop(op,rec(2,2),b)+'\n',[(math.pi/4,32),(0,32),(math.pi/2,32)],rotated)
    run('reversed_mesh_union'+suffix,'    a = nodes.flip_faces(mesh='+fill(rec(2,2))+')\n    return '+regionop('union','a',shift(rec(2,2),'q'))+'\n',
        [(.5,32)],lambda r,q,n:validate(r,5,1,0))
    run('nested_island_difference'+suffix,'    a = '+fill('join(['+outer+','+inner+','+rec(1,1)+'])')+'\n    return '+regionop('difference','a',rec(.5,.5))+'\n',
        [(0,32)],lambda r,q,n:validate(r,12.75,2,2))
    run('circle_intersection'+suffix,'    return '+regionop('intersection','m.circle(1,n)',shift('m.circle(1,n)','q'))+'\n',
        [(0,32),(0,64),(3,32)],lambda r,q,n:validate(r,n*math.sin(math.tau/n)/2 if q==0 else 0,1 if q==0 else 0,0))
    # An L-shaped area with one concave vertex.
    l_shape='m.polygon([(-1,-1,0),(1,-1,0),(1,0,0),(0,0,0),(0,1,0),(-1,1,0)])'
    run('concave_union'+suffix,'    return '+regionop('union',l_shape,shift(rec(1,1),.5,.5))+'\n',
        [(0,32)],lambda r,q,n:validate(r,4,1,0))
    run('concave_difference'+suffix,'    return '+regionop('difference',l_shape,rec(1,1))+'\n',
        [(0,32)],lambda r,q,n:validate(r,2.25,1,0))
    # Difference with a translated circle partially crossing an outer boundary.
    def partial_disk(r,q,n):
        # q=1 places the circle center on the right side of the square.
        validate(r,4-n*math.sin(math.tau/n)*.25/4,1,0,tol=1e-4)
    run('partial_disk_difference'+suffix,'    return '+regionop('difference',rec(2,2),shift('m.circle(.5,n)','q'))+'\n',
        [(1,32),(1,64)],partial_disk)
    offset='m.offset_profile('+rec(2,2)+',q,n'+opt+')'
    def offset_rect(r,q,n):
        area=(4+8*q+n*math.sin(math.tau/n)*q*q/2) if q>=0 else max(0,2+2*q)**2
        validate(r,area,1 if area>0 else 0,0,tol=3e-4)
    run('offset_rectangle'+suffix,'    return '+offset+'\n',[(.2,32),(.5,64),(-.2,32),(-.6,32),(0,32),(-1.2,32)],offset_rect)

    def offset_ring(r,q,n):
        d=abs(q)
        disk=n*math.sin(math.tau/n)*d*d/2
        expected=16+16*d+disk-max(0,2-2*d)**2 if q>=0 else (4-2*d)**2-(4+8*d+disk)
        validate(r,expected,1,0 if q>=1 else 1,tol=3e-4)
    run('offset_ring'+suffix,'    a = '+fill('join(['+outer+','+inner+'])')+'\n    return m.offset_profile(a,q,n'+opt+')\n',
        [(.2,32),(.6,64),(-.2,32),(-.4,64),(1.2,32)],offset_ring)
    def offset_islands(r,q,n):
        # Two separated squares become one region when dilation bridges their gap.
        expected=2*(1+4*q+n*math.sin(math.tau/n)*q*q/2) if q<=.2 else r['area']
        validate(r,expected,2 if q<=.2 else 1,0,tol=3e-4)
        assert r['area']>2
    run('offset_islands'+suffix,'    a = '+fill('join(['+shift(rec(1,1),-.8)+','+shift(rec(1,1),.8)+'])')+'\n    return m.offset_profile(a,q,n'+opt+')\n',
        [(.2,32),(.4,32)],offset_islands)
    run('offset_concave'+suffix,'    return m.offset_profile('+l_shape+',q,n'+opt+')\n',
        [(.2,32),(-.2,32)],lambda r,q,n:(validate(r,r['area'],1,0),assert_offset_area(r,q)))

(args.output/'planar_regions.json').write_text(json.dumps(records,indent=2))
failed=[r for r in records if r['error']]
print(f'SUMMARY {len(records)-len(failed)}/{len(records)} passed',flush=True)
assert not failed,[r['case'] for r in failed]
