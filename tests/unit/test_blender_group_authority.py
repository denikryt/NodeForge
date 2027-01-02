"""Pure tests for shared Blender group authority eligibility state."""

import importlib
import sys
from types import ModuleType, SimpleNamespace


class FakeGroup(dict):
    """Minimal RNA-like node group with stable process-local pointer identity."""

    _next_pointer = 100

    def __init__(self, name):
        super().__init__()
        self.name = name
        self.bl_idname = "GeometryNodeTree"
        self._pointer = FakeGroup._next_pointer
        FakeGroup._next_pointer += 1

    def as_pointer(self):
        """Return the fake stable RNA address."""
        return self._pointer


class FakeNodeGroups(list):
    """List-like node-group collection used by the authority module."""


def _load_authority(monkeypatch, groups, driver_namespace):
    """Import the authority module against a controlled fake bpy process state."""
    fake_bpy = ModuleType("bpy")
    fake_bpy.data = SimpleNamespace(node_groups=groups)
    fake_bpy.app = SimpleNamespace(driver_namespace=driver_namespace)
    monkeypatch.setitem(sys.modules, "bpy", fake_bpy)
    sys.modules.pop("NodeForge.blender.group_authority", None)
    return importlib.import_module("NodeForge.blender.group_authority")


def test_transaction_private_marker_is_persistent_authority_filter(monkeypatch):
    """Persistent private marker rejects a temporary group independently of transaction state."""
    groups = FakeNodeGroups()
    authority = _load_authority(monkeypatch, groups, {})
    group = FakeGroup("rollback")
    groups.append(group)

    authority.mark_transaction_private(group)

    assert authority.is_authority_ineligible_group(group) is True
    assert group[authority.TRANSACTION_PRIVATE_PROP] is True


def test_private_marker_survives_reload_and_publication_records_exact_extension(monkeypatch):
    """Private state persists on the ID; only committed extensions gain deletion proof."""
    groups = FakeNodeGroups()
    driver_namespace = {}
    authority = _load_authority(monkeypatch, groups, driver_namespace)
    ordinary = FakeGroup("ordinary")
    extension = FakeGroup("extension")
    extension["nodeforge_extension_call_authority_v1"] = "occurrence"
    groups.extend([ordinary, extension])
    for group in groups:
        authority.mark_transaction_private(group)
        assert authority.is_authority_ineligible_group(group)
    assert driver_namespace == {}

    sys.modules.pop("NodeForge.blender.group_authority", None)
    authority = importlib.import_module("NodeForge.blender.group_authority")
    assert all(authority.is_authority_ineligible_group(group) for group in groups)

    for group in groups:
        del group[authority.TRANSACTION_PRIVATE_PROP]
    authority.record_session_published_groups(groups)
    assert all(not authority.is_authority_ineligible_group(group) for group in groups)

    sys.modules.pop("NodeForge.blender.group_authority", None)
    authority = importlib.import_module("NodeForge.blender.group_authority")
    published, = authority.session_published_groups()
    assert published is extension


def test_removed_group_lazily_drops_stale_session_publication_entry(monkeypatch):
    """A reused address must not give another physical group deletion proof."""
    groups = FakeNodeGroups()
    authority = _load_authority(monkeypatch, groups, {})
    old = FakeGroup("old")
    old["nodeforge_extension_call_authority_v1"] = "occurrence"
    groups.append(old)
    authority.record_session_published_groups([old])
    groups.remove(old)

    replacement = FakeGroup("replacement")
    replacement.update(old)
    replacement._pointer = old._pointer
    groups.append(replacement)

    assert not authority.session_published_groups()
    assert not authority._session_published_registry()


def test_base_target_validation_returns_the_admitted_group(monkeypatch):
    """A local editable root is admitted without changing its metadata."""
    group = FakeGroup("base")
    group["user_metadata"] = "keep"
    authority = _load_authority(monkeypatch, [group], {})

    assert authority.validate_base_target(group) is group
    assert dict(group) == {"user_metadata": "keep"}


def test_base_target_diagnostic_order(monkeypatch):
    """Overlapping invalid states retain the original admission priority."""
    import pytest
    from NodeForge.core.errors import CompileError

    group = FakeGroup("invalid base")
    group.bl_idname = "ShaderNodeTree"
    group.library = object()
    group["nodeforge_transaction_private_v1"] = True
    group["nodeforge_function_root_owner_id"] = "function root"
    group["nodeforge_function_definition_owner"] = "definition owner"
    group["nodeforge_mesh_compute_stage_v1"] = "compute stage"
    authority = _load_authority(monkeypatch, [group], {})

    with pytest.raises(CompileError, match="Open a base Geometry Nodes tree"):
        authority.validate_base_target(group)
    group.bl_idname = "GeometryNodeTree"
    for attribute in ("library", "is_library_indirect", "is_editable"):
        group.library = object() if attribute == "library" else None
        group.is_library_indirect = attribute == "is_library_indirect"
        group.is_editable = attribute != "is_editable"
        with pytest.raises(CompileError, match="linked or read-only"):
            authority.validate_base_target(group)
    group.is_editable = True
    with pytest.raises(CompileError, match="Transaction-private"):
        authority.validate_base_target(group)
    del group[authority.TRANSACTION_PRIVATE_PROP]
    for key in ("nodeforge_function_root_owner_id", "nodeforge_function_definition_owner"):
        with pytest.raises(CompileError, match="authoritative NodeForge function group"):
            authority.validate_base_target(group)
        del group[key]
    with pytest.raises(CompileError, match="Mesh Compute-managed private roots"):
        authority.validate_base_target(group)


def test_composition_owner_validation_skips_exact_target_and_private_copies(monkeypatch):
    """Only an eligible duplicate makes the persisted composition ID ambiguous."""
    import pytest
    from NodeForge.core.errors import CompileError

    root_id = "0123456789abcdef0123456789abcdef"
    target = FakeGroup("target")
    duplicate = FakeGroup("copy")
    authority = _load_authority(monkeypatch, [target, duplicate], {})
    target[authority.COMPOSITION_ROOT_ID_PROP] = root_id
    duplicate[authority.COMPOSITION_ROOT_ID_PROP] = root_id
    authority.mark_transaction_private(duplicate)

    authority._validate_composition_root_owner_id(target, root_id)
    del duplicate[authority.TRANSACTION_PRIVATE_PROP]
    with pytest.raises(CompileError) as caught:
        authority._validate_composition_root_owner_id(target, root_id)
    assert str(caught.value) == f"Multiple root node groups share NodeForge composition ID {root_id}"
    assert target[authority.COMPOSITION_ROOT_ID_PROP] == root_id
    assert duplicate[authority.COMPOSITION_ROOT_ID_PROP] == root_id


def test_composition_owner_validation_propagates_metadata_read_failure(monkeypatch):
    """Unreadable ownership cannot establish that a candidate is safe to ignore."""
    import pytest

    class UnreadableGroup(FakeGroup):
        """Fail exactly when the composition owner metadata is requested."""

        def get(self, key, default=None):
            """Preserve the real read failure after the private-marker check."""
            if key == authority.COMPOSITION_ROOT_ID_PROP:
                raise RuntimeError("unreadable root owner")
            return super().get(key, default)

    target = FakeGroup("target")
    unreadable = UnreadableGroup("unreadable")
    authority = _load_authority(monkeypatch, [target, unreadable], {})
    with pytest.raises(RuntimeError, match="unreadable root owner"):
        authority._validate_composition_root_owner_id(target, "0123456789abcdef0123456789abcdef")
