"""Install the distribution ZIP and characterize native Geometry Nodes in Blender 5.2."""
import argparse
import ast
import json
import math
from pathlib import Path
import sys
import traceback
import tempfile

import bpy
import bmesh

sys.path.insert(0, str(Path(__file__).resolve().parent))
from geometry_audit import surface_audit

parser = argparse.ArgumentParser()
parser.add_argument('--nodeforge', type=Path, required=True, help='Extracted NodeForge source directory')
parser.add_argument('--package', type=Path, required=True, help='Installable Modeling ZIP')
parser.add_argument('--output', type=Path, required=True)
parser.add_argument('--source-dir', type=Path, required=True)
args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
args.output.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(args.nodeforge.resolve().parent))
from NodeForge.environment import packages
from NodeForge.workflow import compiler
isolated = tempfile.TemporaryDirectory(prefix='nodeforge-modeling-')
packages.set_packages_dir_for_tests(Path(isolated.name))
manifest = packages.install_package_zip(args.package)
packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
bpy.ops.wm.read_factory_settings(use_empty=True)
records = []


def compile_source(source, name):
    """Compile one function group against the installed package."""
    return compiler.create_expression_group('from packages import modeling as m\nfrom packages import nodes\n\n'+source, name)


def fixture(group, name):
    """Create an object with the actual compiled Geometry Nodes modifier."""
    mesh = bpy.data.meshes.new(name+'_input')
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    mod = obj.modifiers.new('Geometry Nodes','NODES')
    mod.node_group = group
    return obj, mod


def evaluate(obj, mod, values=None, *, strict=True):
    """Change native sockets and measure the evaluated mesh, not generated graph metadata."""
    values = values or {}
    inputs = {s.name:s for s in mod.node_group.interface.items_tree if s.item_type=='SOCKET' and s.in_out=='INPUT'}
    for name, value in values.items():
        getattr(mod.properties.inputs, inputs[name].identifier).value = value
    obj.update_tag()
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        coords = [tuple(v.co) for v in mesh.vertices]
        result = dict(v=len(mesh.vertices), e=len(mesh.edges), f=len(mesh.polygons),
                    volume=bm.calc_volume(signed=True),
                    nonmanifold=sum(not e.is_manifold for e in bm.edges),
                    bad_winding=sum(e.is_manifold and not e.is_contiguous for e in bm.edges),
                    loose_vertices=sum(not v.link_edges for v in bm.verts),
                    min=[min(c[i] for c in coords) for i in range(3)] if coords else None,
                    max=[max(c[i] for c in coords) for i in range(3)] if coords else None)
        result.update(surface_audit(mesh))
        if strict:
            assert not any(result[k] for k in ('nonfinite_vertices','degenerate_triangles','zero_edges','coplanar_overlaps','crossings')),result
        return result
    finally:
        bm.free()
        evaluated.to_mesh_clear()


def remove_fixture(obj):
    """Remove temporary evaluated objects to keep the test scene small."""
    mesh = obj.data
    bpy.data.objects.remove(obj, do_unlink=True)
    bpy.data.meshes.remove(mesh)


def record(name, results, error=None):
    """Record assertions and preserve machine-readable geometry measurements."""
    records.append(dict(case=name, results=results, error=error))
    print('PASS' if error is None else 'FAIL', name, error or '', flush=True)



import mathutils
import time
import os
source_dir=args.source_dir
configs={
"01_bracket":{"Width":0.10,"Hole Spacing":0.065},
"02_rack":{"Peg Count":6},
"03_lamp":{"Stem Height":0.38,"Shade Diameter":0.22},
"04_chair":{"Width":0.50,"Seat Height":0.48},
"05_gate":{"Left Angle (rad)":0.35,"Right Angle (rad)":0.8},
"06_turned_spindle":{"Segments":64,"Sleeve Top":0.065},
"07_mounting_frame":{"Thickness":0.008},
"08_twisted_cover":{"Turn per Step (rad)":0.16},
"09_washing_machine":{"Door Angle (rad)":0.65,"Drawer Slide":0.06,"Drum Rotation (rad)":1.0},
"10_weight_stack":{"Plate Count":15,"Selected Plate":5},

"11_pillow_block":{"Bore Radius":0.022},
"12_flanged_sleeve":{"Radial Scale":0.9,"Segments":64},
"13_notched_ring":{"Notches":16,"Notch Depth":0.008},
"14_cone_dish":{"Knurls":18},
"15_spoon":{"Bowl Depth":0.015,"Handle Rise":0.02},
"16_fork":{"Tine Gap":0.0027,"Bend Radius":0.18},
"17_tufted_chair":{"Width":0.56,"Tuft Depth":0.008},
"18_lettered_plaque":{"Word":"NODE","Ink Width":0.10},
"19_loft_handle":{"Length":0.085,"Ellipse Width":0.034},
"20_towel_rail":{"Bar Span":0.60,"Wall Offset":0.08},
}

def render(obj,r,name):
    scene=bpy.context.scene
    camera_data=bpy.data.cameras.new("Camera")
    camera=bpy.data.objects.new("Camera",camera_data)
    scene.collection.objects.link(camera)
    scene.camera=camera
    lo=mathutils.Vector(r["min"]);hi=mathutils.Vector(r["max"])
    center=(hi+lo)/2; size=(hi-lo).length
    camera.location=center+mathutils.Vector((2.7,-3.2,-1.9) if name=="13_notched_ring" else (2.7,-3.2,2.4)).normalized()*size*3
    camera.rotation_euler=(center-camera.location).to_track_quat("-Z","Y").to_euler()
    camera_data.type="ORTHO"; camera_data.ortho_scale=size*1.03
    camera_data.clip_start=max(.0001,size*.001);camera_data.clip_end=size*20
    scene.render.engine="BLENDER_WORKBENCH"
    scene.render.resolution_x=520;scene.render.resolution_y=520;scene.render.resolution_percentage=100
    scene.display.shading.light="STUDIO";scene.display.shading.studiolight_rotate_z=0.4
    scene.display.shading.color_type="SINGLE";scene.display.shading.single_color=(0.64,0.70,0.75)
    scene.display.shading.show_shadows=True;scene.display.shading.show_cavity=True
    scene.display.shading.cavity_type="BOTH"
    scene.display.shading.background_type="WORLD"
    if scene.world is None: scene.world=bpy.data.worlds.new("World")
    scene.world.color=(.08,.08,.08)
    scene.render.image_settings.file_format="PNG";scene.render.filepath=str(args.output/(name+".png"))
    bpy.ops.render.render(write_still=True)
    bpy.data.objects.remove(camera,do_unlink=True)

def measure(obj,mod,values=None, name=None):
    result=evaluate(obj,mod,values,strict=False)
    ev=obj.evaluated_get(bpy.context.evaluated_depsgraph_get());mesh=ev.to_mesh()
    parents=list(range(len(mesh.vertices)))
    def root(x):
        while parents[x]!=x:
            parents[x]=parents[parents[x]];x=parents[x]
        return x
    for edge in mesh.edges:
        a,b=edge.vertices;parents[root(a)]=root(b)
    groups={}
    for v in mesh.vertices:groups.setdefault(root(v.index),[]).append(v.index)
    faces={k:[] for k in groups}
    for f in mesh.polygons:faces[root(f.vertices[0])].append(list(f.vertices))
    result["components"]=len(groups)
    result["component_defects"]=[]
    if len(groups)>1:
        for k, ids in groups.items():
            mapping={v:i for i,v in enumerate(ids)}
            local=bpy.data.meshes.new("component")
            local.from_pydata([tuple(mesh.vertices[v].co) for v in ids],[],[[mapping[v] for v in f] for f in faces[k]])
            audit=surface_audit(local)
            if any(audit[k] for k in ("crossings","coplanar_overlaps","degenerate_triangles","zero_edges")):
                result["component_defects"].append(dict(vertices=len(ids),**audit))
            bpy.data.meshes.remove(local)
    # Feature-level checks: audit alone did not detect a wrong one-notch ring.
    if name in ("13_notched_ring", "16_fork", "14_cone_dish"):
        from mathutils.bvhtree import BVHTree
        from mathutils import Vector
        tree=BVHTree.FromPolygons([v.co.copy() for v in mesh.vertices],[list(f.vertices) for f in mesh.polygons])
        if name=="13_notched_ring":
            count=(values or {}).get("Notches",20)
            r=.038
            hits=[]; between=[]
            for i in range(count):
                for frac,dest in [(0,hits),(.5,between)]:
                    angle=.031+math.tau*(i+frac)/count
                    h=tree.ray_cast(Vector((r*math.cos(angle),r*math.sin(angle),-.01)),Vector((0,0,1)),.03)[0]
                    dest.append(None if h is None else h.z)
            n=sum(z is not None and abs(z-.005)<.00005 for z in hits)
            intact=sum(z is not None and abs(z)<.00005 for z in between)
            result['feature_check']={'expected_notches':count,'actual_notches':n,'intact_between':intact,'passed':n==count and intact==count}
        elif name=="16_fork":
            flags=[]
            for i in range(401):
                y=-.014+.028*i/400
                h=tree.ray_cast(Vector((-.043,y,-.02)),Vector((0,0,1)),.08)[0]
                flags.append(h is not None)
            n=sum(v and (i==0 or not flags[i-1]) for i,v in enumerate(flags))
            result['feature_check']={'expected_tines':4,'actual_tines':n,'passed':n==4}
        else:
            count=(values or {}).get('Knurls',24)
            hits=[]
            for i in range(count):
                angle=math.tau*i/count;r=.0435
                h=tree.ray_cast(Vector((r*math.cos(angle),r*math.sin(angle),.04)),Vector((0,0,-1)),.04)[0]
                hits.append(None if h is None else h.z)
            n=sum(z is not None and abs(z-.021)<.00005 for z in hits)
            result['feature_check']={'expected_knurls':count,'actual_knurls':n,'passed':n==count}
    ev.to_mesh_clear()
    return result
for path in sorted(source_dir.glob("*.nf")):
    name=path.stem
    if os.environ.get("ONLY") and name not in os.environ["ONLY"].split(","): continue
    obj=None; r0=None;r1=None;error=None;render_error=None
    try:
        group=compiler.create_expression_group(path.read_text(),name)
        obj,mod=fixture(group,name)
        r0=measure(obj,mod,name=name)
        print("DEFAULT",name,r0,flush=True)
        try:
            if not os.environ.get("NO_RENDER"): render(obj,r0,name)
        except Exception as ex:
            render_error=str(ex);traceback.print_exc()
        bpy.context.view_layer.objects.active=obj
        obj.select_set(True)
        textblock=bpy.data.texts.new(path.name)
        textblock.write(path.read_text())
        bpy.ops.wm.save_as_mainfile(filepath=str(args.output/(name+".blend")), compress=True)
        bpy.data.texts.remove(textblock)
        r1=measure(obj,mod,configs[name],name=name)
        print("DYNAMIC",name,r1,flush=True)
    except Exception as ex:
        error=str(ex);traceback.print_exc()
    finally:
        def status(result):
            if result is None:return 'ERROR'
            if result['v']==0 or any(result[k] for k in ('nonfinite_vertices','nonmanifold','bad_winding','loose_vertices','degenerate_triangles','zero_edges')) or result['component_defects'] or not result.get('feature_check',{}).get('passed',True):return 'FAIL'
            if result['crossings'] or result['coplanar_overlaps']:return 'ASSEMBLY_INTERSECTIONS' if result['components']>1 else 'FAIL'
            return 'PASS'
        records.append(dict(name=name,default=r0,dynamic=r1,error=error,render_error=render_error,changes=configs[name],status_default=status(r0),status_dynamic=status(r1)))
        (args.output/"results.json").write_text(json.dumps(records,indent=2))
        if obj:remove_fixture(obj)
