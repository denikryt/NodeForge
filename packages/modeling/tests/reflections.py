"""Check reflected meshes and curves, including Blender's evaluation warnings."""
import argparse
from pathlib import Path
import sys
import tempfile

import bpy
import bmesh

parser = argparse.ArgumentParser()
parser.add_argument('--nodeforge', type=Path, required=True)
parser.add_argument('--package', type=Path, required=True)
args = parser.parse_args(sys.argv[sys.argv.index('--')+1:])
sys.path.insert(0, str(args.nodeforge.resolve().parent))
from NodeForge.workflow import compiler
from NodeForge.environment import packages

with tempfile.TemporaryDirectory() as directory:
    packages.set_packages_dir_for_tests(Path(directory))
    packages.install_package_zip(args.package)
    packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
    bpy.ops.wm.read_factory_settings(use_empty=True)

    mesh = 'm.cube(size=2.0)'
    curve = 'm.polyline(points=[(3, 0, 0), (4, 1, 0), (5, 1, 1)])'
    count = 0
    for grouped in (False, True):
        option = ', __inline__=False' if grouped else ''
        for operation in ('mirror', 'scale', 'transform'):
            for kind, geometry in (
                ('mesh', mesh),
                ('curve', curve),
                ('mixed', f'join([{mesh}, {curve}])'),
            ):
                kwargs = {'mirror': 'normal=(1, 0, 0)',
                          'scale': 'factor=vector(s, 1, 1)',
                          'transform': 'scale=vector(s, 1, 1)'}[operation]
                name = f'{operation}_{kind}_{grouped}'
                source = (
                    'from packages import modeling as m\n'
                    'from packages import nodes\n'
                    'def main(s: Float=-1.0) -> Geometry:\n'
                    f'    reflected = m.{operation}(geometry={geometry}, {kwargs}{option})\n'
                    '    components = nodes.separate_components(geometry=reflected)\n'
                    '    return join([components.mesh, nodes.curve_to_mesh(curve=components.curve)])\n'
                )
                group = compiler.create_expression_group(source, name)
                obj = bpy.data.objects.new(name, bpy.data.meshes.new('input'))
                bpy.context.collection.objects.link(obj)
                mod = obj.modifiers.new('GN', 'NODES')
                mod.node_group = group
                socket = next(s for s in group.interface.items_tree
                              if s.item_type == 'SOCKET' and s.in_out == 'INPUT')
                for factor in (-1.0, 1.0) if operation != 'mirror' else (-1.0,):
                    getattr(mod.properties.inputs, socket.identifier).value = factor
                    obj.update_tag()
                    bpy.context.view_layer.update()
                    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
                    result = evaluated.to_mesh()
                    bm = bmesh.new()
                    try:
                        assert not list(mod.node_warnings), (
                            name, factor, [warning.message for warning in mod.node_warnings])
                        bm.from_mesh(result)
                        expected_curve = {(factor*x, y, z) for x, y, z in ((3, 0, 0), (4, 1, 0), (5, 1, 1))}
                        actual_curve = {tuple(v.co) for v in bm.verts if not v.link_faces}
                        assert actual_curve == (expected_curve if kind != 'mesh' else set()), (name, actual_curve)
                        assert len(bm.faces) == (6 if kind != 'curve' else 0)
                        assert all(e.is_manifold and e.is_contiguous for e in bm.edges if e.link_faces)
                        if kind != 'curve':
                            assert abs(bm.calc_volume(signed=True) - 8.0) < 1e-5
                        count += 1
                    finally:
                        bm.free()
                        evaluated.to_mesh_clear()
                bpy.data.objects.remove(obj, do_unlink=True)
                print('PASS', name, flush=True)
    print(f'SUMMARY {count} reflection evaluations passed', flush=True)
