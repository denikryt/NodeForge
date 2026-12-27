"""Compile and evaluate every bundled .nf example; emit deterministic regression fingerprints.

Run against each package version with identical --source-dir, then compare catalog.json.
The graph fingerprints cover native node kinds, socket defaults, node settings, links,
layout and nested groups. Mesh fingerprints compare coordinates and topology independent
of vertex/edge/polygon enumeration order.
"""
import argparse
import hashlib
import math
import json
from pathlib import Path
import sys
import tempfile
import traceback

import bpy


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def scalar(value):
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    try:
        return [scalar(v) for v in value]
    except TypeError:
        return None


def socket_value(socket):
    return [socket.identifier, socket.name, socket.bl_idname, socket.enabled,
            scalar(getattr(socket, 'default_value', None))]


def graph(group):
    nodes = list(group.nodes)
    node_indices = {node: i for i, node in enumerate(nodes)}
    settings = []
    for node in nodes:
        properties = {}
        for prop in node.bl_rna.properties:
            if prop.is_readonly or prop.identifier in {'name', 'label', 'select', 'location', 'width', 'height'}:
                continue
            if prop.type in {'BOOLEAN', 'INT', 'FLOAT', 'ENUM', 'STRING'}:
                properties[prop.identifier] = scalar(getattr(node, prop.identifier))
        child = getattr(node, 'node_tree', None)
        settings.append([node.bl_idname, scalar(node.location), properties,
                         [socket_value(s) for s in node.inputs],
                         [socket_value(s) for s in node.outputs],
                         graph(child) if child else None])
    links = sorted([node_indices[l.from_node], list(l.from_node.outputs).index(l.from_socket),
                    node_indices[l.to_node], list(l.to_node.inputs).index(l.to_socket),
                    l.multi_input_sort_id] for l in group.links)
    return [settings, links]


def polygon_cycle(points):
    return min(points[i:] + points[:i] for i in range(len(points)))


def evaluate(group):
    obj = bpy.data.objects.new('catalog', bpy.data.meshes.new('catalog_input'))
    bpy.context.collection.objects.link(obj)
    modifier = obj.modifiers.new('GN', 'NODES')
    modifier.node_group = group
    bpy.context.view_layer.update()
    evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mesh = evaluated.to_mesh()
    try:
        assert mesh.vertices, "Empty evaluated geometry"
        assert all(math.isfinite(c) for v in mesh.vertices for c in v.co), "Nonfinite geometry"
        coords = [tuple(round(float(c), 7) or 0.0 for c in v.co) for v in mesh.vertices]
        return {'vertices': len(coords), 'edges': len(mesh.edges), 'faces': len(mesh.polygons),
                'mesh_sha256': digest([sorted(coords),
                    sorted(tuple(sorted(coords[v] for v in e.vertices)) for e in mesh.edges),
                    sorted(polygon_cycle(tuple(coords[v] for v in p.vertices)) for p in mesh.polygons)])}
    finally:
        evaluated.to_mesh_clear()
        original = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(original)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--nodeforge', type=Path, required=True)
    parser.add_argument('--package', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--source-dir', type=Path, required=True)
    parser.add_argument('--math-package', type=Path, help='Math package ZIP for examples that import math')
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    args.output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(args.nodeforge.resolve().parent))
    from NodeForge.environment import packages
    from NodeForge.workflow import compiler
    with tempfile.TemporaryDirectory() as directory:
        packages.set_packages_dir_for_tests(Path(directory))
        packages.install_package_zip(args.package)
        packages.install_package_directory(args.nodeforge / 'packages' / 'nodes')
        if args.math_package:
            packages.install_package_zip(args.math_package)
        bpy.ops.wm.read_factory_settings(use_empty=True)
        records = []
        for path in sorted(args.source_dir.rglob('*.nf')):
            name = str(path.relative_to(args.source_dir))
            try:
                group = compiler.create_expression_group(path.read_text(), path.stem)
                records.append({'script': name, 'graph_sha256': digest(graph(group)),
                                **evaluate(group)})
                print('PASS', name, flush=True)
            except Exception as exc:
                traceback.print_exc()
                records.append({'script': name, 'error': str(exc)})
                print('FAIL', name, exc, flush=True)
        (args.output / 'catalog.json').write_text(json.dumps(records, indent=2))
        failures = [r for r in records if 'error' in r]
        print(f'SUMMARY {len(records) - len(failures)}/{len(records)} passed', flush=True)
        assert not failures, failures


if __name__ == '__main__':
    main()
