"""Shared authority eligibility for NodeForge GeometryNodeTree artifacts.

Working trees carry a persistent Blender custom property so they remain
non-authoritative even if cleanup fails. A separate session registry tracks
exact published extension groups for automatic retirement.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable, Iterable, cast

if TYPE_CHECKING:
    from bpy.types import NodeTree
    from .group_backend import BlenderGroupBuildTransaction

import bpy

from ..core.compiler_identities import FunctionId, ModuleId, parse_module_definition_function_id
from ..core.errors import CompileError
from ..semantic.function_instances import (
    COMPOSITION_ROOT_ID_PROP, FUNCTION_ROOT_OWNER_ID_PROP, validate_root_owner_id,
    FUNCTION_DEFINITION_OWNER_PROP, FUNCTION_INSTANCE_KEY_PROP,
)


TRANSACTION_PRIVATE_PROP = "nodeforge_transaction_private_v1"
SESSION_PUBLISHED_GROUPS_KEY = "nodeforge.blender_group_backend.session_published_groups.v1"


def _pointer(group: NodeTree) -> int:
    """Return one process-local lookup key for a Blender datablock."""
    try:
        return int(group.as_pointer())
    except Exception:
        return id(group)


def _is_live_exact(group: NodeTree) -> bool:
    """Return whether the exact RNA object still exists in node_groups."""
    if group is None:
        return False
    try:
        return any(candidate is group for candidate in bpy.data.node_groups)
    except Exception:
        return False


def mark_transaction_private(group: NodeTree) -> None:
    """Persistently mark a replacement/rollback group as authority-ineligible."""
    group[TRANSACTION_PRIVATE_PROP] = True


def is_transaction_private(group: NodeTree) -> bool:
    """Return the private-artifact marker; a failed read cannot establish authority."""
    return bool(group.get(TRANSACTION_PRIVATE_PROP))


def validate_base_target(target: object) -> NodeTree:
    """Reject ineligible roots at the earliest boundary shared by UI/API."""
    if getattr(target, 'bl_idname', None) != 'GeometryNodeTree':
        raise CompileError('Open a base Geometry Nodes tree in the Node Editor')
    target = cast("NodeTree", target)
    if (getattr(target, 'library', None) is not None
            or getattr(target, 'is_library_indirect', False)
            or not getattr(target, 'is_editable', True)):
        raise CompileError('The base Geometry Nodes tree is linked or read-only')
    if is_authority_ineligible_group(target):
        raise CompileError('Transaction-private node groups cannot be used as a base tree')
    if target.get(FUNCTION_ROOT_OWNER_ID_PROP) or target.get('nodeforge_function_definition_owner'):
        raise CompileError('An authoritative NodeForge function group cannot be used as a base tree')
    if target.get('nodeforge_mesh_compute_stage_v1'):
        raise CompileError('Mesh Compute-managed private roots cannot be used as a base tree')
    return target


def _validate_composition_root_owner_id(target: NodeTree, root_id: str) -> None:
    """Reject a copied live composition ID before any root-producing publication."""
    root_id = validate_root_owner_id(root_id)
    for candidate in bpy.data.node_groups:
        if candidate.as_pointer() == target.as_pointer() or is_authority_ineligible_group(candidate):
            continue
        stored = candidate.get(COMPOSITION_ROOT_ID_PROP)
        if stored and validate_root_owner_id(stored) == root_id:
            raise CompileError(f"Multiple root node groups share NodeForge composition ID {root_id}")


def _session_published_registry() -> dict[int, NodeTree]:
    """Track exact groups created and committed during the current Blender session."""
    namespace = bpy.app.driver_namespace
    registry = namespace.get(SESSION_PUBLISHED_GROUPS_KEY)
    if not isinstance(registry, dict):
        registry = {}
        namespace[SESSION_PUBLISHED_GROUPS_KEY] = registry
    return registry


def session_published_groups() -> tuple[NodeTree, ...]:
    """Return only still-live, exact groups published from fresh candidates."""
    registry = _session_published_registry()
    for key, group in tuple(registry.items()):
        if not _is_live_exact(group) or _pointer(group) != key:
            registry.pop(key, None)
    return tuple(registry.values())


def record_session_published_groups(groups: Iterable[NodeTree]) -> None:
    """Record exact committed extension groups eligible for session-local retirement."""
    for group in groups:
        # Ordinary source groups have a separate lifecycle.
        if group.get('nodeforge_extension_call_authority_v1'):
            _session_published_registry()[_pointer(group)] = group


def forget(group: NodeTree) -> None:
    """Forget one exact session-published group after physical removal."""
    published = _session_published_registry()
    key = _pointer(group)
    if published.get(key) is group:
        published.pop(key, None)


def is_authority_ineligible_group(group: NodeTree) -> bool:
    """Return whether group metadata must not be accepted as ownership authority."""
    return is_transaction_private(group)


def find_unique_authoritative_group(
    matches_identity: Callable[[NodeTree], bool],
    *,
    description: str,
    selected: NodeTree | None = None,
    transaction: BlenderGroupBuildTransaction | None = None,
) -> NodeTree | None:
    """Find exactly one eligible Blender owner for a complete canonical identity.

    This boundary is shared by automatic lookup and user-selected Reload. A
    copied ID duplicates custom properties, so neither Blender naming nor the
    selected pointer may decide which duplicate is authoritative.
    """

    matches = []
    for group in bpy.data.node_groups:
        if getattr(group, "bl_idname", None) != "GeometryNodeTree":
            continue
        if transaction is not None and hasattr(transaction, "owns_group") and transaction.owns_group(group):
            continue
        if is_authority_ineligible_group(group):
            continue
        if matches_identity(group):
            matches.append(group)
    if len(matches) > 1:
        owners = ", ".join(f"{item.name} [{item.as_pointer()}]" for item in matches)
        raise CompileError(
            f"Duplicate authoritative source owners for {description}: {owners}. "
            "Select the independent single-user copy and detach its NodeForge source ownership."
        )
    canonical = matches[0] if matches else None
    if selected is not None and canonical is not selected:
        raise CompileError(
            f"Selected node group is not the sole canonical source owner for {description}; "
            "it may be detached or belong to a different definition/specialization/instance."
        )
    return canonical


def detach_selected_source_owner(group: NodeTree) -> None:
    """Detach an explicitly selected copied group from canonical source lookup.

    This operation never chooses which duplicate is the user-owned copy. It
    requires the caller to supply the actual selected GeometryNodeTree and
    checks that another group still carries its same canonical source stamps.
    Only authoritative lookup attributes are removed; graph contents and
    generated-resource provenance remain untouched.
    """

    if not _is_live_exact(group) or getattr(group, "bl_idname", None) != "GeometryNodeTree":
        raise CompileError("Select a live Geometry Node function-group copy to detach")
    if is_authority_ineligible_group(group):
        raise CompileError("Transaction-private groups cannot be source-detached")
    module_owner = str(group.get(FUNCTION_DEFINITION_OWNER_PROP) or "")
    module_identity = str(group.get("nodeforge_module_definition") or "")
    lib_namespace = str(group.get("nodeforge_library_namespace") or "")
    local_namespace = str(group.get("nodeforge_local_function_namespace") or "")
    local_kind = str(group.get("nodeforge_generated_kind") or "")
    if not module_owner and not lib_namespace and not (local_namespace and local_kind == "local_function_helper"):
        raise CompileError("Selected group has no canonical NodeForge source ownership to detach")
    if not (module_identity or lib_namespace or (local_namespace and local_kind == "local_function_helper")):
        raise CompileError("Selected group does not identify a NodeForge-managed source function")

    # Compare only source-authority identity. Fingerprints and physical Blender
    # names are deliberately excluded: even a changed user copy remains a
    # collision until the chosen copy is detached.
    keys = [FUNCTION_DEFINITION_OWNER_PROP, FUNCTION_INSTANCE_KEY_PROP]
    if module_identity:
        keys += ["nodeforge_module_definition"]
    elif lib_namespace:
        keys += ["nodeforge_library_namespace", "nodeforge_library_name",
                 "nodeforge_library_source_origin", "nodeforge_library_physical_origin",
                 "nodeforge_library_import_path", "nodeforge_package_id"]
    else:
        keys += ["nodeforge_generated_kind", "nodeforge_local_function_name",
                 "nodeforge_local_function_signature", "nodeforge_local_function_namespace"]
    identity = tuple(group.get(key) for key in keys)
    siblings = [candidate for candidate in bpy.data.node_groups
                if candidate is not group and getattr(candidate, "bl_idname", None) == "GeometryNodeTree"
                and not is_authority_ineligible_group(candidate)
                and tuple(candidate.get(key) for key in keys) == identity]
    if not siblings:
        raise CompileError(
            "Source ownership detachment requires a selected single-user copy "
            "with another eligible group retaining its canonical owner"
        )
    strip = [FUNCTION_DEFINITION_OWNER_PROP]
    if lib_namespace:
        strip.append("nodeforge_library_namespace")
    if local_namespace and local_kind == "local_function_helper":
        strip.append("nodeforge_local_function_namespace")
    stored = {key: group[key] for key in strip if key in group}
    try:
        for key in stored:
            del group[key]
    except Exception as exc:
        for key, value in stored.items():
            group[key] = value
        raise CompileError("Cannot detach source ownership from selected group") from exc


__all__ = [
    "TRANSACTION_PRIVATE_PROP",
    "validate_base_target",
    "forget",
    "find_unique_authoritative_group",
    "resolve_selected_module_authority",
    "detach_selected_source_owner",
    "is_authority_ineligible_group",
    "session_published_groups",
    "is_transaction_private",
    "mark_transaction_private",
    "record_session_published_groups",
]


def resolve_selected_module_authority(group: NodeTree) -> tuple[FunctionId, str]:
    """Validate selected metadata and unique physical authority before source capture."""
    if getattr(group, 'bl_idname', None) != 'GeometryNodeTree':
        raise CompileError('Select an existing GeometryNodeTree function')
    stored_definition = str(group.get('nodeforge_module_definition') or '')
    function_id = parse_module_definition_function_id(stored_definition)
    instance_key = str(group.get(FUNCTION_INSTANCE_KEY_PROP) or '')
    if (str(group.get(FUNCTION_DEFINITION_OWNER_PROP) or '') != stored_definition
            or group.get('nodeforge_module_origin') != cast(ModuleId, function_id.module).stable_key()
            or group.get('nodeforge_module_name') != function_id.name
            or (instance_key and (len(instance_key) != 32
                                  or any(ch not in '0123456789abcdef' for ch in instance_key)))):
        raise CompileError('Selected MODULE_DEF metadata is incomplete, detached or inconsistent')
    # This lookup is the authoritative pre-source boundary, including user ID copies.
    find_unique_authoritative_group(
        lambda candidate: (
            candidate.get(FUNCTION_DEFINITION_OWNER_PROP) == stored_definition
            and str(candidate.get(FUNCTION_INSTANCE_KEY_PROP) or '') == instance_key
        ),
        description=f'MODULE_DEF {function_id.name} / {instance_key or "SHARED"}',
        selected=group,
    )

    return function_id, instance_key
