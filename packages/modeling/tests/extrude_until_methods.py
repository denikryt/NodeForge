"""Characterize compile-time extrusion dispatch and evaluated target geometry."""
import argparse
from collections import Counter
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh
from mathutils import Vector
from mathutils.bvhtree import BVHTree


HEADER = """from packages import modeling as m

def main(profile: Geometry, target: Geometry, travel: Vector=(0,0,1),
         capped: Bool=True, level: Int=3) -> Geometry:
"""


def nodes_in(group):
    for node in group.nodes:
        yield node
        child = getattr(node, 'node_tree', None)
        if child:
            yield from nodes_in(child)


def check_graph(group, method):
    nodes = list(nodes_in(group))
    kinds = Counter(node.bl_idname for node in nodes)
    assert bool(kinds['GeometryNodeRaycast']) == (method == 'RAYCAST'), (method, kinds)
    assert bool(kinds['GeometryNodeSubdivideMesh']) == (method == 'RAYCAST'), (method, kinds)
    assert bool(kinds['GeometryNodeMeshBoolean']) == (method == 'BOOLEAN'), (method, kinds)
    assert all(s.name.lower() != 'method' for node in nodes for s in node.inputs)
    if method == 'BOOLEAN':
        assert all(n.operation == 'INTERSECT' and n.solver == 'EXACT'
                   for n in nodes if n.bl_idname == 'GeometryNodeMeshBoolean')
    return sum(kinds.values())


def mesh_object(name, vertices, faces):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def surface(height, extent=2.0, count=17):
    # Symmetric XY grid with exactly specified piecewise-linear heights.
    v = [(x, y, height(x, y))
         for j in range(count) for i in range(count)
         for x, y in [((2*i/(count-1)-1)*extent, (2*j/(count-1)-1)*extent)]]
    f = []
    for j in range(count-1):
        for i in range(count-1):
            a = j*count+i
            b, c, d = a+1, a+count+1, a+count
            f.extend([(a,b,c), (a,c,d)])
    return mesh_object('target', v, f)


def bvh(mesh):
    mesh.calc_loop_triangles()
    return BVHTree.FromPolygons([p.co for p in mesh.vertices],
                               [tuple(t.vertices) for t in mesh.loop_triangles],
                               all_triangles=True)


def evaluate(group, profile, target, *, travel=(0,0,1), capped=True, level=3,
             expect_empty=False, error_limit=None, volume=None, open_euler=0):
    wrapper = bpy.data.node_groups.new('test wrapper', 'GeometryNodeTree')
    wrapper.interface.new_socket(name='Geometry', in_out='OUTPUT', socket_type='NodeSocketGeometry')
    out = wrapper.nodes.new('NodeGroupOutput')
    operation = wrapper.nodes.new('GeometryNodeGroup')
    operation.node_tree = group
    for name, source in [('profile', profile), ('target', target)]:
        info = wrapper.nodes.new('GeometryNodeObjectInfo')
        info.inputs['Object'].default_value = source
        wrapper.links.new(info.outputs['Geometry'], operation.inputs[name])
    operation.inputs['travel'].default_value = travel
    operation.inputs['capped'].default_value = capped
    operation.inputs['level'].default_value = level
    wrapper.links.new(operation.outputs[0], out.inputs[0])
    obj = mesh_object('evaluated', [], [])
    modifier = obj.modifiers.new('GN', 'NODES')
    modifier.node_group = wrapper
    bpy.context.view_layer.update()
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = ev.to_mesh()
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        if expect_empty:
            assert not bm.verts and not bm.faces, (len(bm.verts), len(bm.faces))
            return 0
        assert bm.faces and all(v.link_faces for v in bm.verts)
        assert all(e.is_boundary or (e.is_manifold and e.is_contiguous) for e in bm.edges)
        unit = Vector(travel).normalized()
        if capped:
            assert all(e.is_manifold for e in bm.edges)
            assert bm.calc_volume(signed=True) > 0
            if volume is not None:
                assert abs(bm.calc_volume(signed=True) - volume) < 1e-4
        else:
            assert any(e.is_boundary for e in bm.edges)
            assert len(bm.verts)-len(bm.edges)+len(bm.faces) == open_euler
            assert all(abs(p.normal.dot(unit)) < 5e-5 for p in mesh.polygons), 'Unexpected end faces'
        if error_limit is not None:
            target_tree, mesh_tree = bvh(target.data), bvh(mesh)
            errors = []
            for i in range(19):
                for j in range(19):
                    origin = Vector((-.9+i*.1, -.9+j*.1, 0)) + unit * 1e-5
                    target_hit = target_tree.ray_cast(origin, unit)[0]
                    result_hit = mesh_tree.ray_cast(origin, unit)[0]
                    assert target_hit is not None and result_hit is not None
                    errors.append((target_hit-result_hit).length)
            assert max(errors) < error_limit, (max(errors), error_limit)
        return len(mesh.polygons)
    finally:
        bm.free()
        ev.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(original)
        bpy.data.node_groups.remove(wrapper)


def main():
    parser = argparse.ArgumentParser()
    for name in ('nodeforge', 'package'):
        parser.add_argument('--'+name, type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
    sys.path.insert(0, str(args.nodeforge.resolve().parent))
    from NodeForge.workflow import compiler
    from NodeForge.environment import packages
    with tempfile.TemporaryDirectory() as d:
        packages.set_packages_dir_for_tests(Path(d))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge/'packages'/'nodes')
        bpy.ops.wm.read_factory_settings(use_empty=True)
        profile = mesh_object('profile', [(-1,-1,0),(1,-1,0),(1,1,0),(-1,1,0)], [(0,1,2,3)])
        flat = surface(lambda x,y: 2.)
        curved = surface(lambda x,y: 1.7+.3*x*x+.2*y*y, extent=3., count=21)
        patch = surface(lambda x,y: 2., extent=.5)
        lower = surface(lambda x,y: -2.)
        count = 0
        for grouped in (False, True):
            groups = {}
            opt = ', __inline__=False' if grouped else ''
            for method in ('PLANAR','RAYCAST','BOOLEAN'):
                source = HEADER + ('    return m.extrude_until(profile=profile, target=target,'
                    'direction=travel, cap=capped, subdivisions=level, method="'+method+'"'+opt+')\n')
                groups[method] = compiler.create_expression_group(source, method+str(grouped))
                n = check_graph(groups[method], method)
                print('GRAPH', grouped, method, n, flush=True)
                group = groups[method]
                for target, direction in ((flat,(0,0,1)),(flat,(.25,.15,1)),(lower,(0,0,-1))):
                    evaluate(group, profile, target, travel=direction, volume=8., error_limit=2e-5)
                    evaluate(group, profile, target, travel=direction, capped=False)
                    count += 2
                evaluate(group, profile, flat, travel=(0,0,0), expect_empty=True)
                count += 1
            default = compiler.create_expression_group(HEADER +
                '    return m.extrude_until(profile=profile, target=target, direction=travel, cap=capped'+opt+')\n',
                'default'+str(grouped))
            assert check_graph(default,'PLANAR') == check_graph(groups['PLANAR'],'PLANAR')
            evaluate(default, profile, flat, volume=8., error_limit=2e-5)
            count += 1
            evaluate(groups['PLANAR'], profile, curved, expect_empty=True)
            evaluate(groups['RAYCAST'], profile, patch, expect_empty=True)
            evaluate(groups['BOOLEAN'], profile, patch, volume=2.)
            evaluate(groups['RAYCAST'], profile, curved, error_limit=.035, level=3)
            evaluate(groups['BOOLEAN'], profile, curved, error_limit=2e-5)
            for method in ('RAYCAST','BOOLEAN'):
                evaluate(groups[method], profile, curved, capped=False)
                evaluate(groups[method], profile, curved, capped=False, travel=(.2,.1,1))
            count += 9
            a = evaluate(groups['RAYCAST'], profile, flat, level=0)
            b = evaluate(groups['RAYCAST'], profile, flat, level=4)
            assert b > a, (a,b)
            a = evaluate(groups['BOOLEAN'], profile, flat, level=0)
            b = evaluate(groups['BOOLEAN'], profile, flat, level=4)
            assert a == b
            count += 4
            try:
                compiler.create_expression_group(HEADER +
                    '    return m.extrude_until(profile=profile, target=target, method="INVALID"'+opt+')\n',
                    'invalid'+str(grouped))
            except Exception as exc:
                assert 'method must be PLANAR, RAYCAST or BOOLEAN' in str(exc), str(exc)
            else:
                raise AssertionError('Invalid method accepted')
            if grouped:
                # A single compilation must specialize the same extension
                # into three independent child groups, not reuse the first one.
                calls = ', '.join('m.extrude_until(profile=profile, target=target, method="'
                                  + method + '", __inline__=False)'
                                  for method in ('PLANAR','RAYCAST','BOOLEAN'))
                mixed = compiler.create_expression_group(HEADER +
                    '    return join(['+calls+'])\n', 'mixed_methods')
                children = [n.node_tree for n in mixed.nodes if n.bl_idname == 'GeometryNodeGroup']
                actual = {}
                for child in children:
                    kinds = {n.bl_idname for n in nodes_in(child)}
                    if 'GeometryNodeRaycast' in kinds:
                        method = 'RAYCAST'
                    elif 'GeometryNodeMeshBoolean' in kinds:
                        method = 'BOOLEAN'
                    else:
                        method = 'PLANAR'
                    assert method not in actual
                    actual[method] = child
                    check_graph(child, method)
                assert set(actual) == {'PLANAR','RAYCAST','BOOLEAN'}, list(actual)
                print('PASS grouped specialization in one graph', flush=True)
            print('PASS methods', grouped, flush=True)
        print('PASS', count, 'evaluated configurations', flush=True)


if __name__ == '__main__':
    main()
