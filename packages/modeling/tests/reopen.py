import bpy,bmesh,math
assert 'NodeForge' not in __import__('sys').modules
obj=next(o for o in bpy.data.objects if any(m.type=='NODES' and m.node_group and m.node_group.name=='dyn_flange' for m in o.modifiers))
md=next(m for m in obj.modifiers if m.type=='NODES')
count=next(s for s in md.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT' and s.name=='count')
rs=[]
for c in [8,12,4]:
 getattr(md.properties.inputs,count.identifier).value=c
 obj.update_tag();bpy.context.view_layer.update();e=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());me=e.to_mesh();bm=bmesh.new();bm.from_mesh(me);v=bm.calc_volume(signed=True);assert all(x.is_manifold and x.is_contiguous for x in bm.edges);rs.append((c,len(me.vertices),v));bm.free();e.to_mesh_clear()
assert rs[1][2]<rs[0][2]<rs[2][2],rs
print('PASS persistence without NodeForge',rs)
