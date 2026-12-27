"""Smoke-test an installed Blender Extension and its independently versioned Packages."""

from __future__ import annotations

import importlib
import os
from pathlib import Path

import bpy
import pytest

SMOKE_EXAMPLES = {
    "nodeforge.math": "noise_terrain.nf",
    "nodeforge.lsystem": "koch_curve.nf",
}


def _installed_extension():
    """Find the Blender-managed installation, or skip regular legacy test sessions."""
    module_name = os.environ.get("NODEFORGE_EXTENSION_MODULE", "bl_ext.user_default.nodeforge")
    try:
        module = importlib.import_module(module_name)
    except ModuleNotFoundError:
        pytest.skip(f"NodeForge Blender Extension is not installed under {module_name}")
    return module


def test_real_extension_provides_installed_packages_and_compiles_examples():
    """Verify release ZIP bootstrap, owner imports and live Geometry Nodes lowering."""
    extension = _installed_extension()
    from importlib import import_module

    packages = import_module(extension.__name__ + ".environment.packages")
    bundled = import_module(extension.__name__ + ".environment.bundled_packages")
    compiler = import_module(extension.__name__ + ".workflow.compiler")
    assert extension.__name__.startswith("bl_ext.")
    properties = import_module(extension.__name__ + ".ui.properties")
    assert properties.NF_AddonPreferences.bl_idname == extension.__name__
    examples = SMOKE_EXAMPLES
    assert set(examples) == set(bundled.BUNDLED_PACKAGES)
    active = {item.manifest.package_id: item.manifest for item in packages.active_package_records()}
    assert set(examples).issubset(active)
    for package_id, example_name in examples.items():
        manifest = active[package_id]
        assert manifest.root.is_dir()
        script = (manifest.root / "examples" / example_name).read_text(encoding="utf-8")
        group = compiler.create_expression_group(script, name="NFSuite_" + package_id)
        try:
            assert group.bl_idname == "GeometryNodeTree"
            assert len(group.nodes) > 1
        finally:
            bpy.data.node_groups.remove(group)


def test_extension_packages_do_not_require_user_consent():
    """Existing package ZIPs are active without a separate Python grant."""
    extension = _installed_extension()
    packages = importlib.import_module(extension.__name__ + ".environment.packages")
    bundled = importlib.import_module(extension.__name__ + ".environment.bundled_packages")
    records = packages.active_package_records()
    assert {r.manifest.package_id for r in records} >= set(bundled.BUNDLED_PACKAGES)
    assert all("allow_python" not in r.state_record for r in records)


def test_browser_lists_populate_when_startup_refresh_runs():
    """The startup refresh callback populates the catalogs in background Blender."""
    extension = _installed_extension()
    ui = importlib.import_module(extension.__name__ + ".ui.registration")
    bundled = importlib.import_module(extension.__name__ + ".environment.bundled_packages")
    # Tests may already have consumed the one-shot timer. Blender's headless
    # pytest runner cannot guarantee when a UI event-loop callback is scheduled.
    assert ui._refresh_startup_browser_items() is None
    props = bpy.context.scene.nf_ui
    assert {item.package_id for item in props.package_items} >= set(bundled.BUNDLED_PACKAGES)
    for example_name in SMOKE_EXAMPLES.values():
        assert any(
            item.name == Path(example_name).stem
            for item in props.example_items
        )
    assert not hasattr(props, 'function_items')


def test_startup_catalog_error_does_not_block_other_lists(monkeypatch, caplog):
    """An Examples refresh failure leaves Packages populated."""
    extension = _installed_extension()
    ui = importlib.import_module(extension.__name__ + ".ui.registration")
    bundled = importlib.import_module(extension.__name__ + ".environment.bundled_packages")
    props = bpy.context.scene.nf_ui
    props.package_items.clear()

    def fail_examples(scene_props, namespace):
        """Inject a failure in the remaining source catalog."""
        assert namespace == "examples"
        raise RuntimeError("simulated Examples failure")

    monkeypatch.setattr(ui, "_refresh_catalog_items", fail_examples)
    assert ui._refresh_startup_browser_items() is None
    records = [record for record in caplog.records if record.name == ui.__name__]
    assert records and all(record.exc_info for record in records)
    assert "simulated Examples failure" in caplog.text
    assert len(props.package_items) >= len(bundled.BUNDLED_PACKAGES)


def test_z_reenable_upgrades_an_older_included_package(tmp_path):
    """Re-enabling the built Extension upgrades an older ordinary installed package."""
    import json
    import zipfile

    extension = _installed_extension()
    packages = importlib.import_module(extension.__name__ + ".environment.packages")
    bundled = importlib.import_module(extension.__name__ + ".environment.bundled_packages")
    package_id = next(iter(bundled.BUNDLED_PACKAGES))
    included = sorted((Path(extension.__file__).parent / "package_install").glob(f"{package_id}-*.zip"))
    assert len(included) == 1
    old_zip = tmp_path / "older-package.zip"
    active_before = {r.manifest.package_id: r.manifest.version for r in packages.active_package_records()}
    with zipfile.ZipFile(included[0]) as source, zipfile.ZipFile(old_zip, "w") as old:
        for entry in source.infolist():
            payload = source.read(entry.filename)
            if entry.filename.endswith("nodeforge_package.json"):
                manifest = json.loads(payload)
                assert manifest["id"] == package_id
                included_version = manifest["version"]
                # Version is test input for the upgrade flow, not a pinned release.
                manifest["version"] = "0.0.1"
                payload = json.dumps(manifest).encode("utf-8")
            old.writestr(entry, payload)

    packages.install_package_zip(old_zip, replace=True)
    current = {r.manifest.package_id: r.manifest.version for r in packages.active_package_records()}
    assert current[package_id] == "0.0.1"
    assert all(current[other] == version for other, version in active_before.items() if other != package_id)

    bpy.ops.preferences.addon_disable(module=extension.__name__)
    assert extension.__name__ not in bpy.context.preferences.addons
    bpy.ops.preferences.addon_enable(module=extension.__name__)
    assert extension.__name__ in bpy.context.preferences.addons
    packages = importlib.import_module(extension.__name__ + ".environment.packages")
    updated = {r.manifest.package_id: r.manifest.version for r in packages.active_package_records()}
    assert updated[package_id] == included_version
    assert all(updated[other] == version for other, version in active_before.items() if other != package_id)
    ui = importlib.import_module(extension.__name__ + ".ui.registration")
    assert ui._refresh_startup_browser_items() is None
    props = bpy.context.scene.nf_ui
    assert {row.package_id for row in props.package_items} >= set(updated)


def test_included_nodes_package_exposes_generated_blender_wrappers():
    """Release bootstrap installs the generated Nodes package as a normal library."""
    extension = _installed_extension()
    packages = importlib.import_module(extension.__name__ + '.environment.packages')
    compiler = importlib.import_module(extension.__name__ + '.workflow.compiler')
    records = {record.manifest.package_id: record for record in packages.active_package_records()}
    assert 'nodeforge.nodes' in records
    assert records['nodeforge.nodes'].manifest.import_name == 'nodes'
    assert any(record.system_id == 'blender' and record.package_id == 'nodeforge.nodes'
               for record in packages.system_package_records())
    source = ('from packages import nodes\n\n'
              'def entry():\n'
              '    scalar = nodes.value(value=2.5)\n'
              '    return scalar\n')
    group = compiler.create_expression_group(source, name='NF_BundledNodesSmoke')
    try:
        native = [node for node in group.nodes if node.bl_idname == 'ShaderNodeValue']
        assert len(native) == 1
        assert native[0].outputs['Value'].default_value == pytest.approx(2.5)
    finally:
        bpy.data.node_groups.remove(group)


def test_included_modeling_package_exposes_modeling_operations():
    """Compile a Modeling operation from the source package installed by the extension."""
    extension = _installed_extension()
    packages = importlib.import_module(extension.__name__ + '.environment.packages')
    compiler = importlib.import_module(extension.__name__ + '.workflow.compiler')
    records = {record.manifest.package_id: record for record in packages.active_package_records()}
    manifest = records['nodeforge.modeling'].manifest
    assert manifest.import_name == 'modeling'
    assert any((manifest.root / 'examples').glob('*.nf'))
    assert any(record.system_id == 'modeling' and record.package_id == 'nodeforge.modeling'
               for record in packages.system_package_records())
    source = ('from packages import modeling as m\n\n'
              'def entry() -> Geometry:\n'
              '    return m.cube(size=2.0)\n')
    group = compiler.create_expression_group(source, name='NF_BundledModelingSmoke')
    try:
        assert any(node.bl_idname == 'GeometryNodeMeshCube' for node in group.nodes)
    finally:
        bpy.data.node_groups.remove(group)


def test_included_nodes_package_local_operator_preserves_named_outputs(tmp_path):
    """Compile a linked Local script against the actually installed Nodes library."""
    extension = _installed_extension()
    ui = importlib.import_module(extension.__name__ + '.ui.lists')
    local_sources = importlib.import_module(extension.__name__ + '.environment.local_sources')
    marker = importlib.import_module(extension.__name__ + '.blender.interface').NAMED_RESULTS_PROP
    folder = tmp_path / 'release_named_nodes'
    folder.mkdir()
    script = folder / 'entry.nf'
    script.write_text('''from packages import nodes

def entry(radius: Float):
    r = nodes.cylinder(radius=radius)
    return {"Mesh": r.mesh, "Top": r["top"]}
''', encoding='utf-8')
    area = next(a for a in bpy.context.screen.areas if a.type == 'VIEW_3D')
    previous_type = area.type
    mesh = bpy.data.meshes.new('NFReleaseOwnerMesh')
    obj = bpy.data.objects.new('NFReleaseOwner', mesh)
    bpy.context.collection.objects.link(obj)
    previous_active = bpy.context.view_layer.objects.active
    previous_selected = list(bpy.context.selected_objects)
    for selected in previous_selected:
        selected.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    tree = bpy.data.node_groups.new('NFReleaseBase', 'GeometryNodeTree')
    obj.modifiers.new('NFReleaseNodes', 'NODES').node_group = tree
    area.type = 'NODE_EDITOR'
    area.ui_type = 'GeometryNodeTree'
    area.spaces.active.node_tree = tree
    props = bpy.context.scene.nf_ui
    previous_path = props.local_browser_path
    local_sources.link_local_source_folder(str(folder))
    try:
        props.local_browser_path = str(folder)
        ui._refresh_catalog_items(props, 'local')
        props.local_index = next(i for i, item in enumerate(props.local_items) if item.path == str(script))
        with bpy.context.temp_override(area=area):
            assert bpy.ops.nf.compile_catalog_script(namespace='local') == {'FINISHED'}
        tree = area.spaces.active.node_tree
        assert len(tree.nodes) == 1
        group_node = tree.nodes[0]
        assert group_node.bl_idname == 'GeometryNodeGroup'
        assert list(group_node.outputs.keys()) == ['Mesh', 'Top']
        group = group_node.node_tree
        assert group[marker]
        output = next(n for n in group.nodes if n.bl_idname == 'NodeGroupOutput')
        mesh_socket = output.inputs['Mesh'].links[0].from_socket
        top_socket = output.inputs['Top'].links[0].from_socket
        assert mesh_socket.node == top_socket.node
        assert mesh_socket.node.bl_idname == 'GeometryNodeMeshCylinder'
        assert (mesh_socket.name, top_socket.name) == ('Mesh', 'Top')
    finally:
        local_sources.unlink_local_source_folder(str(folder))
        props.local_browser_path = previous_path
        area.type = previous_type
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.node_groups.remove(tree, do_unlink=True)
        bpy.data.meshes.remove(mesh)
        for selected in previous_selected:
            selected.select_set(True)
        bpy.context.view_layer.objects.active = previous_active


def test_generated_local_interface_uses_installed_addon_namespace():
    """The moved Local adapter imports public annotation types from the installed add-on."""
    extension = _installed_extension()
    root = extension.__name__
    catalog = importlib.import_module(root + ".environment.catalog")
    runtime = importlib.import_module(root + ".environment.local_runtime")
    declaration = runtime.parse_mesh_compute_source(
        f"from {root} import mesh_compute\n"
        '@mesh_compute(reads=("height",), writes=("out_height",))\n'
        "def erosion(mesh, amount: float = 2.0):\n"
        "    return {}\n",
        stem="erosion",
    )
    namespace = {}
    exec(runtime._interface_source(declaration), namespace)
    assert namespace["Geometry"] is extension.Geometry
    assert namespace["Float"] is extension.Float
    assert namespace["EXTENSIONS"] == {"erosion": ".backend:erosion"}
    assert catalog._package_root() == Path(extension.__file__).resolve().parent


def test_installed_mesh_compute_executes_external_owner(tmp_path):
    """Compile and execute a Local Python owner through the installed runtime."""
    extension = _installed_extension()
    root = extension.__name__
    compiler = importlib.import_module(root + ".workflow.compiler")
    local_sources = importlib.import_module(root + ".environment.local_sources")
    runtime = importlib.import_module(root + ".blender.mesh_compute.runtime")
    public_api = importlib.import_module(root + ".extension_api")
    context = importlib.import_module(root + ".blender.extension_context")
    assert public_api.ExtensionBackendContext is context.ExtensionBackendContext
    folder = tmp_path / "installed_mesh_compute"
    folder.mkdir()
    (folder / "shift.py").write_text(
        f"from {root} import mesh_compute\n"
        '@mesh_compute(writes=("height",))\n'
        'def shift(mesh, amount: float = 2.0):\n'
        '    positions = list(mesh.positions)\n'
        '    for index in range(2, len(positions), 3):\n'
        '        positions[index] += amount\n'
        '    return {"positions": positions, "point_attributes": '
        '{"height": [amount] * mesh.vertex_count}}\n', encoding="utf-8",
    )
    collections = (bpy.data.objects, bpy.data.node_groups, bpy.data.meshes, bpy.data.scenes)
    before = [{item.as_pointer() for item in collection} for collection in collections]
    local_sources.link_local_source_folder(str(folder))
    obj = None
    try:
        mesh = bpy.data.meshes.new("Installed Mesh Compute Input")
        mesh.from_pydata([(0, 0, 0), (1, 0, 1), (0, 1, 2)], [], [(0, 1, 2)])
        mesh.update()
        obj = bpy.data.objects.new("Installed Mesh Compute Owner", mesh)
        bpy.context.scene.collection.objects.link(obj)
        source = ('from local import shift\n'
                  'def modifier(geometry: Geometry, amount: Float = 2.0) -> Geometry:\n'
                  '    return shift(geometry, amount=amount)\n')
        group = compiler.create_mesh_compute_modifier(source, obj)
        binding = runtime.get_modifier_binding(obj)
        assert binding.group is group
        output = runtime.evaluate_modifier_binding(obj)
        assert binding.status == "READY"
        assert tuple(vertex.co.z for vertex in output.vertices) == (2.0, 3.0, 4.0)
        assert tuple(vertex.co.z for vertex in mesh.vertices) == (0.0, 1.0, 2.0)
        assert tuple(item.value for item in output.attributes["height"].data) == (2.0,) * 3
    finally:
        local_sources.unlink_local_source_folder(str(folder))
        for key, binding in list(runtime._ACTIVE_BINDINGS.items()):
            if binding.owner is obj:
                runtime._ACTIVE_BINDINGS.pop(key)
                runtime.release_modifier_binding(binding)
        for collection, existing in zip(collections, before):
            for item in list(collection):
                if item.as_pointer() not in existing:
                    collection.remove(item, do_unlink=True)
