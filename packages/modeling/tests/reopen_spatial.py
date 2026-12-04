"""Reevaluate native modifier inputs in the saved scene without NodeForge."""
import json
from pathlib import Path
import bpy
import bmesh

records=[]
for name,param,values,eulers in [
    ('Angled mount','Tilt',[.4,1.1],[-6,-6]),
    ('Articulated links','Bend',[.6,-.5],[6,6]),
    ('Oriented fixture','Target X',[.3,-.35],[0,0]),
    ('Radial mounts','Count',[7,10],[0,0]),
]:
    obj=bpy.data.objects[name];mod=obj.modifiers[0]
    s=next(x for x in mod.node_group.interface.items_tree if x.item_type=='SOCKET' and x.in_out=='INPUT' and x.name==param)
    prior=None
    for value,euler in zip(values,eulers):
        getattr(mod.properties.inputs,s.identifier).value=value
        obj.update_tag();bpy.context.view_layer.update()
        ev=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=ev.to_mesh();bm=bmesh.new()
        try:
            bm.from_mesh(mesh)
            coordinates=sorted(tuple(round(a,5) for a in v.co) for v in bm.verts)
            rec=dict(model=name,parameter=param,value=value,vertices=len(bm.verts),faces=len(bm.faces),
                     euler=len(bm.verts)-len(bm.edges)+len(bm.faces),volume=bm.calc_volume(signed=True))
            assert rec['volume']>0 and rec['euler']==euler and all(e.is_manifold and e.is_contiguous for e in bm.edges),rec
            assert coordinates!=prior,'input did not change geometry'
            prior=coordinates;records.append(rec)
        finally:
            bm.free();ev.to_mesh_clear()
Path(bpy.data.filepath).with_name('reopen_spatial.json').write_text(json.dumps(records,indent=2))
