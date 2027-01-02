"""Compile example planar region scripts, audit them and save a native Blender scene."""
import argparse
import json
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
temp=tempfile.TemporaryDirectory(prefix='nodeforge-region-examples-')
packages.set_packages_dir_for_tests(Path(temp.name))
packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge/'packages'/'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)

examples=[
 ('region_extrusion','Perforated solid',(-2.5,2,0),(.20,.48,.72,1),{'Width':3.3,'Hole Radius':.13,'Columns':5},[(1,-22),(1,-28)]),
 ('region_revolution','Hollow revolved sector',(2,2,0),(.76,.40,.14,1),{'Angle':3.141592653589793,'Wall':.25,'Resolution':36},[(1,0),(1,0)]),
 ('region_sweep','Hollow elbow',(-2.3,-2.5,0),(.25,.64,.41,1),{'Bend Radius':1.9,'Wall':.14,'Resolution':40},[(1,0),(1,0)]),
 ('region_loft','Tapered duct',(2.4,-2.9,0),(.56,.30,.66,1),{'Height':2.4,'End Scale':.7},[(1,0),(1,0)]),
]
source_dir=args.source_dir
records=[]
def count_components(vertices):
    """Count mesh components by vertex adjacency."""
    remaining=set(vertices)
    count=0
    while remaining:
        count+=1
        todo=[remaining.pop()]
        while todo:
            v=todo.pop()
            for edge in v.link_edges:
                other=edge.other_vert(v)
                if other in remaining:
                    remaining.remove(other)
                    todo.append(other)
    return count

for stem,label,location,color,changed,expected in examples:
    group=compiler.create_expression_group((source_dir/(stem+'.nf')).read_text(),label)
    obj=bpy.data.objects.new(label,bpy.data.meshes.new(label+' input'))
    bpy.context.collection.objects.link(obj)
    mod=obj.modifiers.new('Planar region','NODES')
    mod.node_group=group
    obj.location=location
    obj.color=color
    if stem=='region_sweep': obj.rotation_euler.z=3.141592653589793
    inputs={s.name:s for s in group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
    defaults={name:getattr(mod.properties.inputs,s.identifier).value for name,s in inputs.items()}
    for (configuration,values),(parts,holes) in zip([('default',{}),('changed',changed)],expected):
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
            rec=dict(model=stem,configuration=configuration,vertices=len(bm.verts),edges=len(bm.edges),faces=len(bm.faces),
                     volume=bm.calc_volume(signed=True),area=sum(f.calc_area() for f in bm.faces),components=count_components(bm.verts),
                     euler=len(bm.verts)-len(bm.edges)+len(bm.faces),**audit)
            assert rec['faces'] and rec['area']>0,rec
            assert not any(rec[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),rec
            assert rec['components']==parts and rec['euler']==holes,rec
            assert rec['volume']>0,rec
            assert all(e.is_manifold and e.is_contiguous for e in bm.edges),rec
            assert all(sum(e.is_boundary for e in v.link_edges) in (0,2) for v in bm.verts),rec
            assert all(v.link_edges for v in bm.verts),rec
            records.append(rec)
            print('PASS',stem,configuration,flush=True)
        finally:
            bm.free()
            evaluated.to_mesh_clear()
    for name in changed:
        getattr(mod.properties.inputs,inputs[name].identifier).value=defaults[name]
    obj.update_tag()

(args.output/'examples.json').write_text(json.dumps(records,indent=2))
scene=bpy.context.scene
scene.render.engine='BLENDER_WORKBENCH'
scene.display.shading.light='STUDIO'
scene.display.shading.color_type='OBJECT'
scene.display.shading.show_shadows=False
scene.display.shading.background_type='WORLD'
scene.world=bpy.data.worlds.new('Preview world')
scene.world.color=(.045,.045,.045)
scene.render.resolution_x=1200
scene.render.resolution_y=1000
scene.render.resolution_percentage=100
camera_data=bpy.data.cameras.new('Top view')
camera=bpy.data.objects.new('Top view',camera_data)
scene.collection.objects.link(camera)
camera.location=(8,-11,14)
camera.rotation_euler=(-camera.location).to_track_quat('-Z','Y').to_euler()
camera_data.type='ORTHO'
camera_data.ortho_scale=12
scene.camera=camera
scene.render.filepath=str(args.output/'forming_gallery.png')
bpy.ops.wm.save_as_mainfile(filepath=str(args.output/'multi_contour_forming.blend'))
if args.render:
    bpy.ops.render.render(write_still=True)
