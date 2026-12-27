"""Evaluate planar boundary capping through the installed Modeling extension."""
import argparse
import json
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit


HEADER = """from packages import modeling as m
from packages import nodes

def main(h: Float = 2.0, tol: Float = 0.00001, enabled: Bool = True) -> Geometry:
"""
RECT = '    sides = m.extrude(profile=m.rectangle(width=4, height=3), height=h, cap=False, profile_mode="CONTOUR")\n'
ANNULUS = '''    region = m.profile_difference(a=m.rectangle(width=4, height=3), b=m.rectangle(width=2, height=1))
    sides = m.extrude(profile=region, height=h, cap=False, profile_mode="REGION")
'''


def evaluate(group, values):
    obj = bpy.data.objects.new('cap test', bpy.data.meshes.new('input'))
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('GN', 'NODES')
    mod.node_group = group
    inputs = {s.name:s.identifier for s in group.interface.items_tree
              if s.item_type == 'SOCKET' and s.in_out == 'INPUT'}
    for k,v in values.items():
        getattr(mod.properties.inputs, inputs[k]).value = v
    obj.update_tag()
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ev.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        return dict(vertices=len(mesh.vertices), edges=len(mesh.edges), faces=len(mesh.polygons),
                    boundary=sum(e.is_boundary for e in bm.edges),
                    nonmanifold=sum(not e.is_boundary and not e.is_manifold for e in bm.edges),
                    winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                    volume=bm.calc_volume(signed=True),
                    coords=sorted(tuple(round(c, 6) for c in v.co) for v in mesh.vertices),
                    **surface_audit(mesh))
    finally:
        bm.free()
        ev.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj,do_unlink=True)
        bpy.data.meshes.remove(original)


def main():
    parser = argparse.ArgumentParser()
    for key in ('nodeforge','package','output'):
        parser.add_argument('--'+key,type=Path,required=True)
    parser.add_argument('--math-package',type=Path,required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    args.output.mkdir(parents=True,exist_ok=True)
    sys.path.insert(0,str(args.nodeforge.resolve().parent))
    from NodeForge.workflow import compiler
    from NodeForge.environment import packages
    records=[]
    with tempfile.TemporaryDirectory() as directory:
        packages.set_packages_dir_for_tests(Path(directory))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge/'packages'/'nodes')
        packages.install_package_zip(args.math_package)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        for grouped in (False,True):
            opt=', __inline__=False' if grouped else ''
            top=f'm.cap(geometry=sides, origin=vector(0,0,h), selection=enabled, tolerance=tol{opt})'
            bottom=f'm.cap(geometry=out, normal=(0,0,1), tolerance=tol{opt})'
            cases=[
                ('rectangle',RECT,top,4,2,12),
                ('annulus',ANNULUS,top,8,8,10),
                ('two_caps',RECT,top,0,4,12),
                ('annulus_two_caps',ANNULUS,top,0,16,10),
                ('missed_plane',RECT,f'm.cap(geometry=sides, origin=(0,0,99){opt})',8,0,None),
                ('incomplete',RECT,f'm.cap(geometry=sides, origin=vector(0,0,h), selection=position().x>0{opt})',8,0,None),
                ('disconnected',RECT+ '    sides = join([sides, m.translate(geometry=sides, offset=(6,0,0))])\n',top,8,4,None),
                ('mixed_winding',RECT+ '    other = nodes.flip_faces(mesh=m.translate(geometry=sides, offset=(6,0,0)))\n    sides = join([sides, other])\n',top,8,4,None),
                ('nearby_disconnected',RECT+ '    sides = join([sides, m.translate(geometry=sides, offset=(4.0001,0,0))])\n',top,8,4,None),
                ('nonplanar',RECT+ '    sides = m.displace(geometry=sides, offset=vector(0,0,position().x * position().y * 0.1), selection=position().z>0)\n',top,8,0,None),
                ('closed_mesh','    sides = m.cube(size=2)\n',f'm.cap(geometry=sides, origin=(0,0,1){opt})',0,0,None),
                ('zero_normal',RECT,f'm.cap(geometry=sides, normal=(0,0,0){opt})',8,0,None),
                ('tilted',RECT+ '    sides = m.rotate(geometry=sides, angle=1.5707963267948966, axis=(0,1,0))\n',
                 f'm.cap(geometry=sides, origin=vector(h,0,0), normal=(1,0,0), tolerance=tol{opt})',4,2,None),
            ]
            for name, body, call, boundary, added, area in cases:
                source=HEADER+body
                ref=compiler.create_expression_group(source+'    return sides\n',name+'_base')
                body='    out = '+call+'\n'
                if name.endswith('two_caps'):
                    body+='    out = '+bottom+'\n'
                group=compiler.create_expression_group(source+body+'    return out\n',name+str(grouped))
                for h in (2.0,3.5):
                    values=dict(h=h,tol=.00001,enabled=True)
                    before=evaluate(ref,values)
                    after=evaluate(group,values)
                    assert after['boundary']==boundary,(name,before,after)
                    assert after['faces']==before['faces']+added,(name,before,after)
                    assert before['coords']==after['coords'],(name,before,after)
                    assert not any(after[k] for k in ('nonmanifold','winding','zero_edges','degenerate_triangles','crossings','coplanar_overlaps')), (name,after)
                    if boundary==0 and area is not None:
                        assert abs(after['volume']-area*h)<1e-4,(name,after)
                    records.append(dict(case=name,grouped=grouped,h=h,geometry={k:v for k,v in after.items() if k!='coords'}))
                if name == 'rectangle':
                    values=dict(h=2.0,tol=.00001,enabled=False)
                    assert evaluate(ref,values)==evaluate(group,values)
                    records.append(dict(case='disabled',grouped=grouped))
                print('PASS',name,grouped,flush=True)
        # Coincident input loops have ambiguous projection-to-source mapping.
        # Verify the invalid input is returned unchanged, not silently welded.
        source=HEADER+RECT+'    sides = join([sides, m.mirror(geometry=sides)])\n'
        before=compiler.create_expression_group(source+'    return sides\n','coincident_base')
        after=compiler.create_expression_group(source+'    return m.cap(geometry=sides, origin=vector(0,0,h))\n','coincident_cap')
        values=dict(h=2.0,tol=.00001,enabled=True)
        original=evaluate(before,values)
        capped=evaluate(after,values)
        assert original['vertices']==16 and original==capped, (original,capped)
        records.append(dict(case='coincident_loops'))
        # Full usable model: sampled fluted shell, two caps and a blind axial bore.
        source=(Path(__file__).resolve().parents[1]/'examples'/'fluted_knob.nf').read_text()
        group=compiler.create_expression_group(source,'fluted_knob')
        for values in ({}, {'Flute Count':9,'Height':3.0,'Bore Depth':1.0,'Radial Samples':108}):
            result=evaluate(group,values)
            assert result['faces']>0 and result['volume']>0, result
            assert not any(result[k] for k in ('boundary','nonmanifold','winding','zero_edges','degenerate_triangles','crossings','coplanar_overlaps')),result
            records.append(dict(case='fluted_knob',inputs=values,geometry={k:v for k,v in result.items() if k!='coords'}))
        print('PASS fluted_knob',flush=True)
    (args.output/'cap.json').write_text(json.dumps(records,indent=2))
    print('PASS',len(records),'evaluated configurations',flush=True)


if __name__=='__main__':
    main()
