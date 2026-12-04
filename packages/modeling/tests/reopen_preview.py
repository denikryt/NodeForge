import bpy
import json
from pathlib import Path
scene=bpy.context.scene
records=[]
for label in ('Flower extrusion','Helical sweep','Wavy torus','Saddle surface'):
    obj=bpy.data.objects[label]
    mod=obj.modifiers[0]
    bpy.context.view_layer.update()
    mesh=obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    before=(len(mesh.vertices),len(mesh.polygons))
    assert before[0]>0 and before[1]>0
    obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    record={'object':label,'default':before}
    if label=='Wavy torus':
        inputs={s.name:s.identifier for s in mod.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
        getattr(mod.properties.inputs,inputs['U Samples']).value=60
        getattr(mod.properties.inputs,inputs['V Samples']).value=15
        obj.update_tag()
        bpy.context.view_layer.update()
        evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        mesh=evaluated.to_mesh()
        record['changed']=(len(mesh.vertices),len(mesh.polygons))
        assert record['changed']==(900,900),record
        evaluated.to_mesh_clear()
    records.append(record)
Path(bpy.data.filepath).with_name('reopen_preview.json').write_text(json.dumps(records,indent=2))
