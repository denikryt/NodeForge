from helpers import *
from NodeForge.extension_api import ExtensionBackendContext




def test_addon_register_unregister_paths():
    bpy.ops.preferences.addon_enable(module='NodeForge')
    check('NodeForge' in bpy.context.preferences.addons, 'addon_enable did not register NodeForge')
    bpy.ops.preferences.addon_disable(module='NodeForge')
    check('NodeForge' not in bpy.context.preferences.addons, 'addon_disable did not unregister NodeForge')
    NodeForge.register()
    NodeForge.unregister()
    print('STARTUP_SHUTDOWN_OK')


def test_addon_unregister_is_idempotent_after_manual_lifecycle():
    """Manual lifecycle scripts should not poison Blender shutdown with double unregister."""
    NodeForge.register()
    NodeForge.unregister()
    NodeForge.unregister()
    NodeForge.register()
    NodeForge.unregister()


def test_addon_unregister_preserves_live_generated_resources_and_geometry():
    """Unregister must leave resources referenced by compiled Geometry Nodes intact."""
    NodeForge.register()
    group = bpy.data.node_groups.new("NFTest_unregister_resource_group", "GeometryNodeTree")
    group.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    group_output = group.nodes.new("NodeGroupOutput")
    group_output.is_active_output = True

    transaction = generated_resources.GeneratedResourceTransaction(
        owner_group_uuid=generated_resources.ensure_owner_group_uuid(group)
    )
    resource_context = ExtensionBackendContext(
        group=group,
        location=(0.0, 0.0),
        generated_resource_transaction=transaction,
    )
    curve = resource_context.new_generated_curve(
        role="static_baked_curve", name_hint="UnregisterPersistence"
    )
    curve.dimensions = "3D"
    curve.resolution_u = 1
    spline = curve.splines.new("POLY")
    spline.points.add(1)
    spline.points[0].co = (0.0, 0.0, 0.0, 1.0)
    spline.points[1].co = (1.0, 0.0, 0.0, 1.0)
    generated_obj = resource_context.new_generated_object(
        curve, role="static_baked_object", name_hint="UnregisterPersistence"
    )
    bpy.context.collection.objects.link(generated_obj)
    generated_obj.hide_viewport = True
    generated_obj.hide_render = True
    generated_resources.write_group_manifest(group, transaction.manifest())
    transaction.mark_committed()

    object_info = group.nodes.new("GeometryNodeObjectInfo")
    next(socket for socket in object_info.inputs if socket.name == "Object").default_value = generated_obj
    group.links.new(next(socket for socket in object_info.outputs if socket.name == "Geometry"), group_output.inputs["Geometry"])

    wrapper = bpy.data.node_groups.new("NFTest_unregister_resource_wrapper", "GeometryNodeTree")
    wrapper.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    wrapper_output = wrapper.nodes.new("NodeGroupOutput")
    wrapper_output.is_active_output = True
    group_node = wrapper.nodes.new("GeometryNodeGroup")
    group_node.node_tree = group
    curve_to_mesh = wrapper.nodes.new("GeometryNodeCurveToMesh")
    wrapper.links.new(group_node.outputs["Geometry"], curve_to_mesh.inputs["Curve"])
    wrapper.links.new(curve_to_mesh.outputs["Mesh"], wrapper_output.inputs["Geometry"])

    base_mesh = bpy.data.meshes.new("NFTest_unregister_resource_base")
    host = bpy.data.objects.new("NFTest_unregister_resource_host", base_mesh)
    bpy.context.collection.objects.link(host)
    modifier = host.modifiers.new("NodeForge", "NODES")
    modifier.node_group = wrapper

    def evaluated_counts():
        depsgraph = bpy.context.evaluated_depsgraph_get()
        depsgraph.update()
        evaluated = host.evaluated_get(depsgraph)
        mesh = evaluated.to_mesh()
        try:
            return len(mesh.vertices), len(mesh.edges), len(mesh.polygons)
        finally:
            evaluated.to_mesh_clear()

    before = evaluated_counts()
    check(before[0] > 0, "generated-resource fixture produced no geometry")
    generated_obj_name = generated_obj.name
    curve_name = curve.name
    manifest_before = generated_resources.read_group_manifest(group)

    NodeForge.unregister()
    try:
        check(bpy.data.objects.get(generated_obj_name) is generated_obj, "unregister deleted generated Object")
        check(bpy.data.curves.get(curve_name) is curve, "unregister deleted generated Curve")
        check(_object_info_source(object_info) is generated_obj, "unregister cleared Object Info source")
        check(generated_resources.read_group_manifest(group) == manifest_before, "unregister changed generated-resource manifest")
        check(evaluated_counts() == before, "evaluated geometry changed after unregister")
    finally:
        NodeForge.register()
        if bpy.data.objects.get(host.name) is host:
            bpy.data.objects.remove(host, do_unlink=True)
        if bpy.data.meshes.get(base_mesh.name) is base_mesh:
            bpy.data.meshes.remove(base_mesh, do_unlink=True)
        if bpy.data.node_groups.get(wrapper.name) is wrapper:
            bpy.data.node_groups.remove(wrapper)
        if bpy.data.node_groups.get(group.name) is group:
            bpy.data.node_groups.remove(group)
        generated_resources.cleanup_restart_orphans()


@pytest.mark.parametrize("timer_completed", [False, True])
def test_addon_double_register_is_noop_for_owned_classes_and_handlers(timer_completed):
    """Repeated activation never duplicates UI classes, menu or editor callbacks."""
    from NodeForge.ui import registration as ui_registration
    from NodeForge.editor import blender_ui
    was_active = hasattr(bpy.types.Scene, "nf_ui")
    if was_active:
        NodeForge.unregister()
    try:
        NodeForge.register()
        assert hasattr(bpy.types.Scene, "nf_ui") and blender_ui._runtime.enabled
        assert bpy.types.NF_PT_panel.bl_rna.identifier == 'NF_PT_panel'
        assert bpy.ops.nf.compile_expression.get_rna_type().identifier == 'NF_OT_compile_expression'
        assert bpy.ops.nf.load_selected_group_source.get_rna_type().identifier == 'NF_OT_load_selected_group_source'
        assert bpy.context.scene.nf_ui.bl_rna.identifier == 'NF_Properties'
        original_actions = tuple(ui_registration._ROLLBACK_ACTIONS)
        original_editor = tuple(blender_ui._runtime.registered_classes)
        assert all(cls.is_registered for cls in ui_registration.classes)
        assert bpy.app.timers.is_registered(ui_registration._refresh_startup_browser_items)
        assert len(original_editor) == 2
        for cls in (*ui_registration.classes, *original_editor):
            assert cls.__name__.startswith("NF_")
            if issubclass(cls, bpy.types.Operator):
                assert cls.bl_idname.startswith("nf.")
                name = cls.bl_idname.split(".", 1)[1]
                assert getattr(bpy.ops.nf, name).get_rna_type().identifier == cls.__name__
        NodeForge.register()
        assert tuple(ui_registration._ROLLBACK_ACTIONS) == original_actions
        assert tuple(blender_ui._runtime.registered_classes) == original_editor
        assert blender_ui._runtime.header_registered and blender_ui._runtime.text_menu_registered
        if bpy.context.window_manager.keyconfigs.addon is not None:
            assert len(blender_ui._runtime.compile_keymap_items) == 1
            keymap, item = blender_ui._runtime.compile_keymap_items[0]
            assert keymap.space_type == "TEXT_EDITOR" and item.ctrl and item.shift and item.type == "RET"
            assert item.idname == "nf.compile_expression"
        if timer_completed:
            assert ui_registration._refresh_startup_browser_items() is None
            bpy.app.timers.unregister(ui_registration._refresh_startup_browser_items)
        NodeForge.unregister()
        NodeForge.unregister()
        assert not ui_registration._ROLLBACK_ACTIONS and not blender_ui._runtime.registered_classes
        assert not hasattr(bpy.types.Scene, "nf_ui") and not blender_ui._runtime.header_registered
        assert not any(cls.is_registered for cls in ui_registration.classes)
        assert not bpy.app.timers.is_registered(ui_registration._refresh_startup_browser_items)
        assert not blender_ui._runtime.text_menu_registered and not blender_ui._runtime.compile_keymap_items
    finally:
        NodeForge.unregister()
        if was_active:
            NodeForge.register()


def test_failed_class_registration_rolls_back_only_owned_ui(monkeypatch):
    """A failure midway through Blender class registration leaves a clean restart."""
    from NodeForge.ui import registration as ui_registration
    from NodeForge.editor import blender_ui
    was_active = hasattr(bpy.types.Scene, "nf_ui")
    if was_active:
        NodeForge.unregister()
    try:
        register_class = bpy.utils.register_class
        fail_class = ui_registration.classes[3]
        with monkeypatch.context() as patch:
            def fail_once(cls):
                if cls is fail_class:
                    raise RuntimeError('injected class registration error')
                return register_class(cls)

            patch.setattr(bpy.utils, 'register_class', fail_once)
            with pytest.raises(RuntimeError, match='injected class registration error'):
                NodeForge.register()
        assert not ui_registration._ROLLBACK_ACTIONS
        assert not hasattr(bpy.types.Scene, "nf_ui")
        assert not any(cls.is_registered for cls in ui_registration.classes)
        assert not blender_ui._runtime.registered_classes
        NodeForge.register()
        assert hasattr(bpy.types.Scene, "nf_ui") and blender_ui._runtime.enabled
        NodeForge.unregister()
    finally:
        NodeForge.unregister()
        if was_active:
            NodeForge.register()


def test_failed_editor_registration_cleans_header_and_partial_class_list(monkeypatch):
    """Only the editor-owned classes installed before a failure are unregistered."""
    from NodeForge.ui import registration as ui_registration
    from NodeForge.editor import blender_ui
    was_active = hasattr(bpy.types.Scene, "nf_ui")
    if was_active:
        NodeForge.unregister()
    try:
        register_class = bpy.utils.register_class
        fail_class = blender_ui.NF_OT_refresh_editor_symbols
        with monkeypatch.context() as patch:
            def fail_editor(cls):
                if cls is fail_class:
                    assert bpy.app.timers.is_registered(ui_registration._refresh_startup_browser_items)
                    raise RuntimeError('injected editor class error')
                return register_class(cls)

            patch.setattr(bpy.utils, 'register_class', fail_editor)
            with pytest.raises(RuntimeError, match='injected editor class error'):
                NodeForge.register()
        assert not ui_registration._ROLLBACK_ACTIONS
        assert not hasattr(bpy.types.Scene, "nf_ui")
        assert not bpy.app.timers.is_registered(ui_registration._refresh_startup_browser_items)
        assert not blender_ui._runtime.registered_classes and not blender_ui._runtime.header_registered
        assert not blender_ui._runtime.property_registered and blender_ui._runtime.draw_handle is None
        NodeForge.register()
        NodeForge.unregister()
    finally:
        NodeForge.unregister()
        if was_active:
            NodeForge.register()



def test_failed_ui_timer_cleanup_retains_action_and_original_registration_error(monkeypatch):
    """A failed timer cancel must not prevent other UI cleanup or a later retry."""
    from NodeForge.blender import editor_history
    from NodeForge.blender.mesh_compute import runtime as mesh_compute_runtime
    from NodeForge.editor import blender_ui
    from NodeForge.ui import registration as ui_registration

    was_active = hasattr(bpy.types.Scene, "nf_ui")
    if was_active:
        NodeForge.unregister()
    original_error = RuntimeError("injected editor registration error")
    cleanup_error = RuntimeError("injected UI timer cancellation error")
    timer = ui_registration._refresh_startup_browser_items
    unregister_timer = bpy.app.timers.unregister

    try:
        with monkeypatch.context() as patch:
            def fail_editor():
                assert bpy.app.timers.is_registered(timer)
                raise original_error

            def fail_timer(callback):
                if callback is timer:
                    raise cleanup_error
                unregister_timer(callback)

            patch.setattr(blender_ui, "register", fail_editor)
            patch.setattr(bpy.app.timers, "unregister", fail_timer)
            with pytest.raises(RuntimeError) as caught:
                NodeForge.register()
            assert caught.value is original_error
            assert caught.value.__cause__.exceptions == (cleanup_error,)
            assert ui_registration._ROLLBACK_ACTIONS == [ui_registration._cancel_startup_refresh]
            assert bpy.app.timers.is_registered(timer)
            assert not hasattr(bpy.types.Scene, "nf_ui")
            assert not any(cls.is_registered for cls in ui_registration.classes)
            assert all(callback not in handlers for handlers, callback in editor_history._handlers())
            assert mesh_compute_runtime.on_file_load_post not in bpy.app.handlers.load_post

        NodeForge.register()
        assert hasattr(bpy.types.Scene, "nf_ui") and blender_ui._runtime.enabled
        assert bpy.app.timers.is_registered(timer)
        NodeForge.unregister()
        assert not ui_registration._ROLLBACK_ACTIONS
        assert not bpy.app.timers.is_registered(timer)
    finally:
        NodeForge.unregister()
        if was_active:
            NodeForge.register()


@pytest.mark.parametrize('stage', [
    'property', 'first-class', 'second-class', 'header', 'menu', 'keymap', 'draw', 'timer',
])
def test_editor_registration_failure_releases_only_acquired_state(monkeypatch, stage):
    """Each failed acquisition unwinds completed steps in order and permits retry."""
    from types import SimpleNamespace
    from collections.abc import Callable
    from NodeForge.editor import blender_ui as ui

    acquired, released, live = [], [], set()
    registered_timers = set()
    failure = RuntimeError(f'injected {stage} acquisition failure')
    failing = [stage]

    def acquire(name: str) -> object:
        """Fail before publishing a resource, or retain its successful acquisition."""
        if name == failing[0]:
            raise failure
        acquired.append(name)
        if name != 'property':
            live.add(name)
        return object()

    def release(name: str) -> None:
        """Reject cleanup of an unowned resource and retain its release order."""
        assert name in live
        live.remove(name)
        released.append(name)

    def register_timer(callback: Callable[[], float | None], **kwargs: object) -> None:
        """Publish a timer only after its registration succeeds."""
        acquire('timer')
        registered_timers.add(callback)

    def unregister_timer(callback: Callable[[], float | None]) -> None:
        """Release only a successfully registered timer."""
        release('timer')
        registered_timers.remove(callback)

    class_names = {
        ui.NF_OT_editor_session: 'first-class', ui.NF_OT_refresh_editor_symbols: 'second-class',
    }
    keymap = SimpleNamespace(keymap_items=SimpleNamespace(
        new=lambda *args, **kwargs: acquire('keymap'), remove=lambda item: release('keymap'),
    ))
    manager_type = SimpleNamespace()
    fake_bpy = SimpleNamespace(
        props=SimpleNamespace(BoolProperty=lambda **kwargs: acquire('property')),
        utils=SimpleNamespace(register_class=lambda cls: acquire(class_names[cls]),
                              unregister_class=lambda cls: release(class_names[cls])),
        types=SimpleNamespace(
            WindowManager=manager_type,
            TEXT_HT_header=SimpleNamespace(append=lambda callback: acquire('header'),
                                           remove=lambda callback: release('header')),
            TEXT_MT_text=SimpleNamespace(append=lambda callback: acquire('menu'),
                                         remove=lambda callback: release('menu')),
            SpaceTextEditor=SimpleNamespace(draw_handler_add=lambda *args: acquire('draw'),
                                            draw_handler_remove=lambda *args: release('draw')),
        ),
        context=SimpleNamespace(window_manager=SimpleNamespace(
            keyconfigs=SimpleNamespace(addon=SimpleNamespace(
                keymaps=SimpleNamespace(new=lambda **kwargs: keymap),
            )),
        )),
        app=SimpleNamespace(background=False, timers=SimpleNamespace(
            is_registered=lambda callback: callback in registered_timers,
            register=register_timer, unregister=unregister_timer,
        )),
    )
    monkeypatch.setattr(ui, 'bpy', fake_bpy)
    monkeypatch.setattr(ui, '_runtime', ui._EditorRuntimeState())
    release_order = ['timer', 'draw', 'keymap', 'menu', 'header', 'second-class', 'first-class']
    with pytest.raises(RuntimeError) as caught:
        ui.register()
    assert caught.value is failure
    assert released == [name for name in release_order if name in acquired]
    assert not live and not registered_timers
    assert not hasattr(manager_type, 'nodeforge_assist_enabled')
    assert not ui._runtime.enabled and ui._runtime.draw_handle is None
    assert not ui._runtime.registered_classes and not ui._runtime.compile_keymap_items
    assert not ui._runtime.header_registered and not ui._runtime.text_menu_registered
    assert not ui._runtime.property_registered
    before = list(released)
    ui.unregister()
    assert released == before

    failing[0] = None
    ui.register()
    assert ui._runtime.enabled and len(ui._runtime.registered_classes) == 2
    assert len(ui._runtime.compile_keymap_items) == 1
    count = len(acquired)
    ui.register()
    assert len(acquired) == count
    ui.unregister()
    assert released[len(before):] == release_order
    assert not live and not registered_timers
    assert not hasattr(manager_type, 'nodeforge_assist_enabled')
