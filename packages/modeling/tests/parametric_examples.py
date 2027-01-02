"""Compile the four published examples and save an editable Blender preview scene."""
import argparse
import json
import math
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh
from mathutils import Vector

sys.path.insert(0,str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit
parser=argparse.ArgumentParser()
parser.add_argument('--nodeforge',type=Path,required=True)
parser.add_argument('--package',type=Path,required=True)
parser.add_argument('--output',type=Path,required=True)
parser.add_argument('--render',action='store_true')
parser.add_argument('--source-dir',type=Path,required=True,help='External legacy example fixtures')
args=parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True,exist_ok=True)
sys.path.insert(0,str(args.nodeforge.resolve().parent))
from NodeForge.environment import packages
from NodeForge.workflow import compiler
isolated=tempfile.TemporaryDirectory(prefix='nodeforge-parametric-examples-')
packages.set_packages_dir_for_tests(Path(isolated.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge/'packages'/'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)

examples=[
    ('parametric_flower','Flower extrusion',(-1.35,1.3,0),(.20,.48,.72,1),{'Lobes':9,'Samples':180},True),
    ('parametric_helix','Helical sweep',(1.35,1.3,0),(.76,.40,.14,1),{'Turns':2.0,'Samples':100},True),
    ('parametric_torus','Wavy torus',(-1.35,-1.3,0),(.25,.64,.41,1),{'Waves':7,'U Samples':84,'V Samples':18},True),
    ('parametric_saddle','Saddle surface',(1.35,-1.3,0),(.56,.30,.66,1),{'Height':.9,'U Samples':25,'V Samples':29},False)
]
source_dir=args.source_dir
records=[]
for stem,label,location,color,changed,closed in examples:
    group=compiler.create_expression_group((source_dir/(stem+'.nf')).read_text(),label)
    obj=bpy.data.objects.new(label,bpy.data.meshes.new(label+' input'))
    bpy.context.collection.objects.link(obj)
    mod=obj.modifiers.new('Parametric geometry','NODES')
    mod.node_group=group
    obj.location=location
    obj.color=color
    inputs={s.name:s for s in group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
    base={name:getattr(mod.properties.inputs,s.identifier).value for name,s in inputs.items()}
    for configuration,values in [('default',{}),('changed',changed)]:
        for name,value in values.items():
            getattr(mod.properties.inputs,inputs[name].identifier).value=value
        obj.update_tag()
        bpy.context.view_layer.update()
        evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh=evaluated.to_mesh()
        bm=bmesh.new()
        try:
            bm.from_mesh(mesh)
            audit=surface_audit(mesh)
            rec=dict(model=stem,configuration=configuration,vertices=len(mesh.vertices),faces=len(mesh.polygons),
                     boundary_edges=sum(e.is_boundary for e in bm.edges),
                     nonmanifold_edges=sum(not e.is_manifold for e in bm.edges),
                     signed_volume=bm.calc_volume(signed=True),**audit)
            assert rec['faces']>0 and not any(rec[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),rec
            if closed:
                assert rec['signed_volume']>0 and not rec['nonmanifold_edges'],rec
            else:
                assert rec['boundary_edges']>0 and rec['boundary_edges']==rec['nonmanifold_edges'],rec
            records.append(rec)
            print('PASS',stem,configuration,flush=True)
        finally:
            bm.free()
            evaluated.to_mesh_clear()
    for name in changed:
        getattr(mod.properties.inputs,inputs[name].identifier).value=base[name]
    obj.update_tag()

(args.output/'examples.json').write_text(json.dumps({'examples':records},indent=2))
scene=bpy.context.scene
scene.render.engine='BLENDER_WORKBENCH'
scene.display.shading.light='STUDIO'
scene.display.shading.color_type='OBJECT'
scene.display.shading.show_shadows=True
scene.display.shading.show_cavity=True
scene.display.shading.cavity_type='BOTH'
scene.display.shading.background_type='WORLD'
scene.world=bpy.data.worlds.new("Preview world")
scene.world.color=(.055,.055,.055)
scene.render.resolution_x=1100
scene.render.resolution_y=950
scene.render.resolution_percentage=100
camera_data=bpy.data.cameras.new('Preview')
camera=bpy.data.objects.new('Preview',camera_data)
scene.collection.objects.link(camera)
camera.location=(5,-7,9)
camera.rotation_euler=(Vector((0,0,.3))-camera.location).to_track_quat('-Z','Y').to_euler()
camera_data.type='ORTHO'
camera_data.ortho_scale=6.8
scene.camera=camera
scene.render.filepath=str(args.output/'parametric_gallery.png')
bpy.ops.wm.save_as_mainfile(filepath=str(args.output/'parametric_geometry.blend'))
if args.render:
    bpy.ops.render.render(write_still=True)
