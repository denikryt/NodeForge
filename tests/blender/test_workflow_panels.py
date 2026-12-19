"""Shared sidebar layout, exact labels and editor-specific tool ownership."""
from types import SimpleNamespace

import bpy
import pytest

from NodeForge.ui import lists as ui_lists
from NodeForge.ui import operators_local as ui_operators_local
from NodeForge.ui import panels as ui_panels
from NodeForge.ui import registration as ui_registration
from NodeForge.tests.blender.test_text_compile_operator import text_editor


class RecordedLayout:
    """Record layout calls without evaluating or changing scene browser state."""

    def __init__(self, calls=None, label_alignments=None):
        """Share call history between layout rows."""
        self.calls = [] if calls is None else calls
        self.enabled = True
        self.alignment = 'EXPAND'
        self.label_alignments = [] if label_alignments is None else label_alignments

    def row(self, **_kwargs):
        """Create a new row with a shared call log."""
        return RecordedLayout(self.calls, self.label_alignments)

    def label(self, *, text, **_kwargs):
        """Record a visible label."""
        self.calls.append(('label', text))
        self.label_alignments.append(self.alignment)

    def operator(self, name, **kwargs):
        """Record a visible operator label and identifier."""
        self.calls.append((name, kwargs.get('text')))
        return SimpleNamespace()

    def template_list(self, *_args, **_kwargs):
        """Record the shared collection use."""
        self.calls.append(('list', None))


def test_shared_text_and_gn_panels_registered_and_poll_context(text_editor, monkeypatch):
    """Text and GN panels use distinct IDs, shared helpers and no Shader support."""
    area, owner, text = text_editor
    gn = SimpleNamespace(space_data=SimpleNamespace(type='NODE_EDITOR', tree_type='GeometryNodeTree'))
    shader = SimpleNamespace(space_data=SimpleNamespace(type='NODE_EDITOR', tree_type='ShaderNodeTree'))
    text_context = SimpleNamespace(space_data=SimpleNamespace(type='TEXT_EDITOR'))
    pairs = (
        (ui_panels.GNSCRIPT_MVP_PT_panel, ui_panels.NODEFORGE_PT_text_compile),
        (ui_panels.NODEFORGE_PT_library, ui_panels.NODEFORGE_PT_text_library),
        (ui_panels.NODEFORGE_PT_library_local, ui_panels.NODEFORGE_PT_text_library_local),
        (ui_panels.NODEFORGE_PT_library_examples, ui_panels.NODEFORGE_PT_text_library_examples),
        (ui_panels.NODEFORGE_PT_library_packages, ui_panels.NODEFORGE_PT_text_library_packages),
    )
    for gn_panel, text_panel in pairs:
        assert gn_panel in ui_registration.classes and text_panel in ui_registration.classes
        assert gn_panel.poll(gn) and not gn_panel.poll(shader)
        assert not gn_panel.poll(text_context)
        assert text_panel.poll(text_context) and not text_panel.poll(gn)
    assert ui_panels.NODEFORGE_PT_text_library_local.bl_parent_id == ui_panels.NODEFORGE_PT_text_library.__name__
    assert ui_panels.NODEFORGE_PT_text_library_examples.bl_order == 1
    assert ui_panels.NODEFORGE_PT_text_library_packages.bl_order == 2
    with bpy.context.temp_override(area=area):
        layout = RecordedLayout()
        ui_panels.NODEFORGE_PT_text_compile.draw(SimpleNamespace(layout=layout), bpy.context)
        assert layout.calls == [
            ('gn_script_mvp.compile_expression', 'Compile Script'),
            ('nodeforge.install_mesh_compute_modifier', 'Install Mesh Compute'),
        ]
        assert not any('selected' in name for name, _ in layout.calls)


def test_both_catalogs_draw_three_distinct_actions(text_editor, monkeypatch):
    """Local and Examples share the same distinct actions without source discovery."""
    area, owner, text = text_editor
    props = bpy.context.scene.gn_script_mvp
    for namespace in ('local', 'examples'):
        items, index = ui_lists._items_for_namespace(props, namespace)
        items.clear()
        item = items.add()
        item.kind = 'script'
        item.path = '/nonexistent.nf'
        setattr(props, index, 0)
    def forbidden(*_args, **_kwargs):
        """Drawing must not refresh or discover catalog files."""
        pytest.fail('unexpected catalog refresh')
    monkeypatch.setattr(ui_lists, '_refresh_catalog_items', forbidden)
    with bpy.context.temp_override(area=area):
        for panel in (ui_panels.NODEFORGE_PT_text_library_local, ui_panels.NODEFORGE_PT_text_library_examples):
            layout = RecordedLayout()
            panel.draw(SimpleNamespace(layout=layout), bpy.context)
            for name, label in [('nodeforge.compile_catalog_script', 'Compile'),
                                ('nodeforge.open_catalog_script', 'Open Script'),
                                ('nodeforge.install_catalog_mesh_compute', 'Install Mesh Compute')]:
                assert layout.calls.count((name, label)) == 1


@pytest.mark.parametrize('identifier,version,display', [
    ('nodeforge.nodes', '1.8.0', 'nodes'),
    ('vendor.nodes', '2.0', 'vendor.nodes'),
    ('nodeforge.nodeforge.extra', '', 'nodeforge.extra'),
])
def test_package_rows_are_compact_without_changing_identity(identifier, version, display):
    """Remove exactly one visual prefix and origin column, retaining canonical identity."""
    item = SimpleNamespace(id=identifier, package_id=identifier, name='Package', version=version,
                           origin='user', invalid_reason='', compatibility_warning='')
    layout = RecordedLayout()
    ui_lists.NODEFORGE_UL_packages.draw_item(None, None, layout, None, item, None, None, None, 0)
    assert layout.calls == [('label', display), ('label', version)]
    assert layout.label_alignments == ['EXPAND', 'RIGHT']
    assert item.package_id == identifier and item.origin == 'user'


def test_local_action_polls_use_only_refreshed_browser_state(text_editor, monkeypatch):
    """Panel eligibility never resolves filesystem paths; execution still validates them."""
    area, owner, text = text_editor
    props = bpy.context.scene.gn_script_mvp
    old_path = props.local_browser_path
    old_managed = props.local_browser_managed
    def forbidden(*_args, **_kwargs):
        """Any disk ownership probe in poll is a regression."""
        pytest.fail('poll touched managed storage')
    monkeypatch.setattr(ui_operators_local, '_managed_local_browser_directory', forbidden)
    try:
        with bpy.context.temp_override(area=area):
            for path, managed, expected in (('', False, True), ('/managed/subfolder', True, True),
                                             ('/linked/subfolder', False, False)):
                props.local_browser_path = path
                props.local_browser_managed = managed
                assert ui_operators_local.NODEFORGE_OT_create_local_folder.poll(bpy.context) == expected
                assert ui_operators_local.NODEFORGE_OT_save_to_local.poll(bpy.context) == expected
    finally:
        props.local_browser_path = old_path
        props.local_browser_managed = old_managed



@pytest.mark.parametrize('identifier,display', [
    ('nodeforge.modeling', 'modeling'), ('vendor.math', 'vendor.math'),
    ('nodeforge.nodeforge.extra', 'nodeforge.extra'),
])
def test_example_package_display_keeps_canonical_id(identifier, display):
    """Examples and Packages use the same display-only prefix removal."""
    item = SimpleNamespace(name='airship', source_label='', kind='script',
                           path='/example.nf', package_id=identifier)
    layout = RecordedLayout()
    ui_lists.NODEFORGE_UL_function_library.draw_item(None, None, layout, None, item, None, None, None, 0)
    assert layout.calls == [('label', 'airship'), ('label', display)]
    assert layout.label_alignments == ['EXPAND', 'RIGHT']
    assert item.package_id == identifier


def test_editor_header_retains_intellisense_and_refresh_only():
    """Compile remains in the sidebar/keymap; the header has only assistance controls."""
    from NodeForge.editor import blender_ui
    layout = RecordedLayout()
    layout.prop = lambda _owner, _name, **kwargs: layout.calls.append(('prop', kwargs['text']))
    context = SimpleNamespace(window_manager=SimpleNamespace(nodeforge_assist_enabled=True))
    blender_ui._draw_header(SimpleNamespace(layout=layout), context)
    assert layout.calls == [('prop', 'NodeForge IntelliSense'), ('nodeforge.refresh_editor_symbols', '')]
