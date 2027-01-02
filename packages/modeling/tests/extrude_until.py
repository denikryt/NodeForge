"""Evaluate planar target extrusion in the actual compiled Blender graph."""
import argparse
import math
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit
from section import evaluate as evaluate_assembly


def measure(group, parameters, *, plane=None, volume=None, euler=None, open_shell=False):
    obj = bpy.data.objects.new('extrude until test', bpy.data.meshes.new('input'))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('GN', 'NODES')
    mod.node_group = group
    inputs = {s.name: s.identifier for s in group.interface.items_tree
              if s.item_type == 'SOCKET' and s.in_out == 'INPUT'}
    for name, value in parameters.items():
        getattr(mod.properties.inputs, inputs[name]).value = value
    obj.update_tag()
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ev.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if volume is None and not open_shell:
            assert not len(bm.verts) and not len(bm.faces), (len(bm.verts), len(bm.faces))
            return
        assert bm.faces and all(v.link_faces for v in bm.verts)
        audit = surface_audit(mesh)
        assert not any(audit[k] for k in ('nonfinite_vertices','zero_edges','degenerate_triangles',
                                          'crossings','coplanar_overlaps')), audit
        if open_shell:
            assert any(e.is_boundary for e in bm.edges)
            assert all(e.is_boundary or (e.is_manifold and e.is_contiguous) for e in bm.edges)
        else:
            assert all(e.is_manifold and e.is_contiguous for e in bm.edges)
            assert abs(bm.calc_volume(signed=True) - volume) < 1e-4, (bm.calc_volume(signed=True), volume)
        assert len(bm.verts)-len(bm.edges)+len(bm.faces)==euler
        if plane is not None:
            origin, normal = map(Vector, plane)
            top = [v.co for v in mesh.vertices if abs(v.co.z)>1e-5]
            assert top and any(abs(v.co.z)<1e-5 for v in mesh.vertices)
            assert all(abs((p-origin).dot(normal))<2e-5 for p in top), plane
    finally:
        bm.free()
        ev.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(original)


def main():
    parser = argparse.ArgumentParser()
    for name in ('nodeforge','package'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    sys.path.insert(0, str(args.nodeforge.resolve().parent))
    from NodeForge.workflow import compiler
    from NodeForge.environment import packages
    header = 'from packages import modeling as m\nfrom packages import nodes\n\ndef main(z: Float = 2.0, angle: Float = 0.0, travel: Vector = (0,0,1), capped: Bool = True) -> Geometry:\n'
    rectangle = 'm.rectangle(width=2.0,height=2.0)'
    plane_mesh = 'm.translate(geometry=m.rotate(geometry=m.fill_profile(profile=m.rectangle(width=4,height=4)), angle=angle, axis=(1,0,0)), offset=vector(0,0,z))'
    # Each tuple contains runtime parameters, analytic solid volume, Euler characteristic.
    cases = [
        ('rectangle', rectangle, plane_mesh, [
            ({},8.,2), ({'angle':.4},8.,2), ({'z':4.,'angle':-.25},16.,2),
            ({'travel':(.4,0,1),'angle':.3},8.,2),
            ({'travel':(0,.3,1),'angle':.4},8./(1-.3*math.tan(.4)),2),
            ({'travel':(0,0,-2),'z':-2.},8.,2),
            ({'z':0.},None,None), ({'z':.2,'angle':.4},None,None),
            ({'z':-2.},None,None), ({'travel':(0,0,0)},None,None),
            ({'travel':(1,0,0)},None,None), ({'angle':math.pi/2},None,None),
            ({'capped':False},None,0),
        ]),
        ('ring', 'join([m.circle(radius=1.0,segments=32),m.circle(radius=.5,segments=32)])', plane_mesh,
         [({'angle':.4},2*16*math.sin(math.tau/32)*.75,0)]),
        ('disconnected', 'join([m.translate(geometry=m.rectangle(width=1,height=1),offset=(-1,0,0)),m.translate(geometry=m.rectangle(width=1,height=1),offset=(1,0,0))])',
         plane_mesh, [({'angle':.4},4.,4)]),
        ('filled', 'm.fill_profile(profile='+rectangle+')', plane_mesh, [({},8.,2)]),
        ('rounded_target', rectangle, plane_mesh.replace('m.rectangle(width=4,height=4)', 'm.rounded_rectangle(width=4,height=3,radius=.2,segments=8)'), [({'angle':.35},8.,2)]),
        ('finite_patch',rectangle,'m.translate(geometry=m.fill_profile(profile=m.rectangle(width=.3,height=.3)),offset=vector(0,0,z))',[({},8.,2)]),
        ('nonplanar',rectangle,'m.translate(geometry=m.cube(size=1),offset=vector(0,0,z))',[({},None,None)]),
        ('two_planes',rectangle,'join(['+plane_mesh+',m.translate(geometry='+plane_mesh+',offset=(0,0,1))])',[({},None,None)]),
        ('empty_target',rectangle,'m.circle()',[({},None,None)]),
        ('open_profile','m.polyline(points=[(0,0,0),(1,0,0)])',plane_mesh,[({},None,None)]),
    ]
    count=0
    with tempfile.TemporaryDirectory() as d:
        packages.set_packages_dir_for_tests(Path(d))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge/'packages'/'nodes')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for grouped in (False,True):
            opt=', __inline__=False' if grouped else ''
            for name,profile,target,variations in cases:
                source=header+'    profile = '+profile+'\n    target = '+target+'\n'
                source+='    return m.extrude_until(profile=profile,target=target,direction=travel,cap=capped'+opt+')\n'
                group=compiler.create_expression_group(source,name+str(grouped))
                for params,volume,euler in variations:
                    angle=params.get('angle',0.)
                    plane=((0,0,params.get('z',2.)),(0,-math.sin(angle),math.cos(angle)))
                    measure(group,params,plane=plane,volume=volume,euler=euler,open_shell=not params.get('capped',True))
                    count+=1
                print('PASS', name, grouped, flush=True)
        example = Path(__file__).resolve().parents[1]/'examples'/'inclined_mounting_stand.nf'
        group = compiler.create_expression_group(example.read_text(), 'inclined_mounting_stand')
        for params in ({}, {'Tilt (rad)':-.45}, {'Height':2.8,'Width':5.,'Depth':3.5,'Post Radius':.28}):
            result = evaluate_assembly(group, params, assembly_count=6)
            assert result['volume'] > 0
            count+=1
            print('PASS inclined_mounting_stand', params, flush=True)
    print('PASS',count,'evaluated configurations',flush=True)


if __name__=='__main__':
    main()
