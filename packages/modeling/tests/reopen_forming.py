"""Reopen a compiled .blend without importing NodeForge; exercise native inputs."""
import json
from pathlib import Path
import bpy
import bmesh

records=[]
for name,param,values,expected in [
    ('Perforated solid','Columns',[4,5],[-22,-28]),
    ('Hollow revolved sector','Angle',[3.141592653589793,6.283185307179586],[0,0]),
    ('Hollow elbow','Resolution',[20,40],[0,0]),
    ('Tapered duct','Height',[1.5,2.5],[0,0]),
]:
    obj=bpy.data.objects[name]
    mod=obj.modifiers[0]
    s=next(x for x in mod.node_group.interface.items_tree if x.item_type=='SOCKET' and x.in_out=='INPUT' and x.name==param)
    for value,euler in zip(values,expected):
        getattr(mod.properties.inputs,s.identifier).value=value
        obj.update_tag()
        bpy.context.view_layer.update()
        evaluated=obj.evaluated_get(bpy.context.evaluated_depsgraph_get()); mesh=evaluated.to_mesh(); bm=bmesh.new()
        try:
            bm.from_mesh(mesh)
            rec=dict(model=name,parameter=param,value=value,vertices=len(bm.verts),faces=len(bm.faces),
                     euler=len(bm.verts)-len(bm.edges)+len(bm.faces),volume=bm.calc_volume(signed=True))
            assert rec['volume']>0 and rec['euler']==euler and all(e.is_manifold and e.is_contiguous for e in bm.edges),rec
            records.append(rec)
        finally:
            bm.free();evaluated.to_mesh_clear()
Path(bpy.data.filepath).with_name('reopen_forming.json').write_text(json.dumps(records,indent=2))
