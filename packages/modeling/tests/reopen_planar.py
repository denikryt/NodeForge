"""Open the saved preview in Blender without NodeForge and change a native input."""
import json
from pathlib import Path

import bpy
import bmesh

obj=bpy.data.objects['Perforated plate']
mod=obj.modifiers[0]
inputs={s.name:s.identifier for s in mod.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
records=[]
for columns in (4,5):
    getattr(mod.properties.inputs,inputs['Columns']).value=columns
    getattr(mod.properties.inputs,inputs['Hole Radius']).value=.13
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh=evaluated.to_mesh()
    bm=bmesh.new()
    try:
        bm.from_mesh(mesh)
        euler=len(bm.verts)-len(bm.edges)+len(bm.faces)
        assert euler==1-columns*3 and len(bm.faces)>0,euler
        records.append(dict(columns=columns,holes=1-euler,vertices=len(bm.verts),faces=len(bm.faces)))
    finally:
        bm.free()
        evaluated.to_mesh_clear()
Path(bpy.data.filepath).with_name('reopen_planar.json').write_text(json.dumps(records,indent=2))
