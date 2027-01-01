"""Mesh Compute's transport-independent boundary for evaluated Blender mesh buffers.

This module is deliberately not a scheduler: the modifier/scene lifecycle is owned
by the physical root runtime stage, while this layer only reads copied float32
buffers, calls a trusted numerical function, and validates its detached result.
"""

from __future__ import annotations

from array import array
import hashlib
import math
from dataclasses import dataclass
from collections.abc import Callable, Mapping
from typing import TYPE_CHECKING, Iterable, TypeAlias, TypedDict, Literal, cast

if TYPE_CHECKING:
    from bpy.types import (
        ID, Attribute, Depsgraph, DepsgraphUpdate, Mesh, Modifier, NodesModifier,
        Node, NodeSocket, NodeTree, Object, Scene, bpy_prop_collection, FCurve,
        GeometryNodeTree, GeometryNodeObjectInfo, GeometryNodeGroup,
        NodeGroupOutput, NodeSocketFloat, NodeSocketString, NodeSocketObject,
        FunctionNodeInputBool, FunctionNodeInputInt, ShaderNodeValue, GeometryNodeStoreNamedAttribute,
        BoolAttribute, ByteColorAttribute, ByteIntAttribute, Float2Attribute, Float4Attribute,
        Float4x4Attribute, FloatAttribute, FloatColorAttribute, FloatVectorAttribute,
        Int2Attribute, IntAttribute, QuaternionAttribute, Short2Attribute, StringAttribute,
        ActionKeyframeStrip,
    )
    from contextlib import AbstractContextManager
    from ..extension_context import ExtensionBackendValue
    from ..interface import _InputDeclarationRecord
    from ..generated_resources import GeneratedResourceTransaction

from ...mesh_compute import (
    MeshInputs, MeshComputeResult, normalize_mesh_result, fingerprint_mesh_inputs,
)
from .contracts import EvaluatedMeshCompute
from .transports import direct_mesh_update

from ...core.nf_types import NFType
from ...semantic.function_instances import FUNCTION_ROOT_OWNER_ID_PROP
import warnings
from ...environment.local_runtime import runtime_source_active
from ...core.errors import CompileError
from ..interface import _get_group_input_declarations, _tree_interface, _is_socket_item, _new_interface_socket
from ..socket_types import node_inputs, node_outputs
from ..values import Value


# Collection.get() stubs infer the default instead of the RNA element. Lookup
# casts below restore the native element-or-None contract before validation.
_Scalar: TypeAlias = float | int | bool

# Attribute.data lives on these concrete RNA subtypes, not on the base stub.
type _MeshAttribute = (
    BoolAttribute | ByteColorAttribute | ByteIntAttribute | Float2Attribute | Float4Attribute |
    Float4x4Attribute | FloatAttribute | FloatColorAttribute | FloatVectorAttribute |
    Int2Attribute | IntAttribute | QuaternionAttribute | Short2Attribute | StringAttribute
)


class _ModifierInputSnapshot(TypedDict):
    """Retain exact scalar values and optional attribute-mode companions for rollback."""

    identifier: str
    value: _Scalar
    companions: dict[str, bool | str]


@dataclass(frozen=True)
class PreparedMeshComputeStage:
    """Uncommitted physical stage and captured callable awaiting root-modifier binding.

    Owned Blender IDs are tracked separately by the existing build transaction;
    this record is not persisted or registered globally during graph lowering.
    """

    prefix: NodeTree
    result_proxy: Object
    scalar_keys: Mapping[str, tuple[str, NFType]]
    reads: tuple[str, ...]
    writes: tuple[str, ...]
    kernel: Callable[..., object]
    source_origin: str | None = None
    source_namespace: str = "local"
    source_package_id: str = ""


def mesh_inputs_from_evaluated(mesh: Mesh, reads: tuple[str, ...]) -> MeshInputs:
    """Read detached float32 POINT arrays from one evaluated Mesh without mutating it."""
    if not isinstance(reads, tuple) or any(not isinstance(name, str) or not name for name in reads):
        raise TypeError("Mesh Compute reads must be a tuple of nonempty attribute names")
    if len(set(reads)) != len(reads):
        raise ValueError("Mesh Compute reads must not contain duplicate names")
    vertex_count = len(mesh.vertices)
    if vertex_count <= 0:
        raise ValueError("Mesh Compute requires nonempty evaluated Mesh")
    positions = array("f", [0.0]) * (vertex_count * 3)
    # Blender 5.2's built-in position attribute exposes contiguous vector data.
    # Mesh.vertices.foreach_get("co") visits vertices far more slowly on dense grids.
    position = cast("Attribute | None", mesh.attributes.get("position"))
    if position is None or position.domain != "POINT" or position.data_type != "FLOAT_VECTOR":
        raise ValueError("Mesh Compute evaluated Mesh lacks built-in POINT FLOAT_VECTOR position")
    cast("FloatVectorAttribute", position).data.foreach_get("vector", positions)
    attrs = {}
    for name in reads:
        attribute = cast("Attribute | None", mesh.attributes.get(name))
        if attribute is None or attribute.domain != "POINT" or attribute.data_type != "FLOAT":
            raise ValueError(f"Mesh Compute input {name!r} must be a POINT FLOAT attribute")
        values = array("f", [0.0]) * vertex_count
        cast("FloatAttribute", attribute).data.foreach_get("value", values)
        attrs[name] = values
    return MeshInputs(positions, attrs, vertex_count)


def evaluate_mesh_callback(
    mesh: Mesh,
    *,
    kernel: Callable[..., object],
    reads: tuple[str, ...],
    writes: tuple[str, ...],
    parameters: Mapping[str, float | int | bool],
) -> EvaluatedMeshCompute:
    """Execute a trusted deterministic kernel and normalize its result before publication.

    No Blender ID or evaluated mesh is passed to the callback. Exceptions propagate;
    the caller owns the result gate and must leave its prior output invalid on errors.
    """
    if not callable(kernel):
        raise TypeError("Mesh Compute kernel must be callable")
    inputs = mesh_inputs_from_evaluated(mesh, reads)
    if not isinstance(parameters, Mapping) or any(type(value) not in (float, int, bool) for value in parameters.values()):
        raise ValueError("Mesh Compute parameters must be ordinary float, int or bool scalars")
    result: object = kernel(inputs, **dict(parameters))
    normalized = normalize_mesh_result(result, vertex_count=inputs.vertex_count, writes=writes)
    return EvaluatedMeshCompute(inputs, normalized)


def _validate_prefix_parameters(
    group: NodeTree,
    socket: NodeSocket | None,
    parameters: Mapping[str, object],
) -> dict[str, object]:
    """Validate Geometry ownership and every finite scalar/socket before copying the prefix."""
    if socket is None or not getattr(socket, "is_output", False) or socket.type != "GEOMETRY":
        raise ValueError("Mesh Compute prefix requires an output Geometry socket")
    node = cast("Node", socket.node)
    owner = cast("NodeTree", node.id_data)
    if owner.as_pointer() != group.as_pointer():
        raise ValueError("Mesh Compute prefix socket must belong to its source group")
    if not isinstance(parameters, Mapping):
        raise TypeError("Mesh Compute parameters must be a mapping")
    parameter_sockets = {}
    for name, value in parameters.items():
        if not isinstance(name, str) or not name.isidentifier() or name.startswith("__"):
            raise ValueError("Mesh Compute scalar parameter needs a valid name")
        if hasattr(value, "socket"):
            value = cast("ExtensionBackendValue | Value", value)
            if value.typ not in {NFType.FLOAT, NFType.INT, NFType.BOOL}:
                raise ValueError(f"Mesh Compute parameter {name!r} requires scalar input")
            parameter_socket = cast("NodeSocket", value.socket)
            parameter_owner = cast("NodeTree", cast("Node", parameter_socket.node).id_data)
            if parameter_owner.as_pointer() != group.as_pointer() or not parameter_socket.is_output:
                raise ValueError(f"Mesh Compute parameter {name!r} is outside the source group")
        elif type(value) not in {float, int, bool} or type(value) is float and not math.isfinite(value):
            raise ValueError(f"Mesh Compute parameter {name!r} needs a finite typed scalar")
        parameter_sockets[name] = value
    return parameter_sockets


def _copy_private_prefix(group: NodeTree, transaction: GeneratedResourceTransaction) -> NodeTree:
    """Own the exact copied ID before private tagging, owner removal or manifest mutation."""
    prefix = group.copy()
    # A private evaluated-prefix NodeTree is never a second authoritative root.
    # Blender copies custom properties with ID.copy(), including root-owner
    # identity and the old group's generated-resource manifest.
    from ..group_authority import mark_transaction_private
    from ..generated_resources import clear_group_manifest

    # Register the exact ID before any other mutation can fail; transaction
    # rollback deletes this ID, not an object found by copied metadata.
    transaction.add(prefix, "NODE_GROUP", "mesh-compute-prefix")
    mark_transaction_private(prefix)
    if FUNCTION_ROOT_OWNER_ID_PROP in prefix:
        del prefix[FUNCTION_ROOT_OWNER_ID_PROP]
    clear_group_manifest(prefix)
    prefix.name = "NodeForge.MeshComputePrefix"
    return prefix


def _prefix_geometry_output(prefix: NodeTree, socket: NodeSocket) -> NodeSocket:
    """Resolve the copied Geometry endpoint by the existing native node name and socket identifier."""
    source_node = cast("Node | None", prefix.nodes.get(cast("Node", socket.node).name))
    if source_node is None:
        raise ValueError("Mesh Compute source node did not survive prefix copy")
    source_output = next((s for s in node_outputs(source_node) if s.identifier == socket.identifier), None)
    if source_output is None:
        raise ValueError("Mesh Compute source socket did not survive prefix copy")
    return source_output


def _prefix_scalar_output(prefix: NodeTree, name: str, value: object) -> tuple[NodeSocket, NFType]:
    """Resolve copied scalar sockets or build the same native typed scalar constants."""
    if hasattr(value, "socket"):
        value = cast("ExtensionBackendValue | Value", value)
        socket = cast("NodeSocket", value.socket)
        source_node = cast("Node", socket.node)
        node = cast("Node | None", prefix.nodes.get(source_node.name))
        source_param = next((s for s in node_outputs(node) if s.identifier == socket.identifier), None) if node else None
        if source_param is None:
            raise ValueError(f"Mesh Compute scalar socket {name!r} did not survive prefix copy")
        typ = cast(NFType, value.typ)
    else:
        typ = {float: NFType.FLOAT, int: NFType.INT, bool: NFType.BOOL}[type(value)]
        if typ is NFType.FLOAT:
            constant = cast("ShaderNodeValue", prefix.nodes.new("ShaderNodeValue"))
            cast("NodeSocketFloat", node_outputs(constant)["Value"]).default_value = cast(float, value)
            source_param = node_outputs(constant)["Value"]
        elif typ is NFType.INT:
            constant = cast("FunctionNodeInputInt", prefix.nodes.new("FunctionNodeInputInt"))
            constant.integer = cast(int, value)
            source_param = node_outputs(constant)[0]
        else:
            constant = cast("FunctionNodeInputBool", prefix.nodes.new("FunctionNodeInputBool"))
            constant.boolean = cast(bool, value)
            source_param = node_outputs(constant)[0]
    return source_param, typ


def _bake_prefix_parameters(
    prefix: NodeTree,
    source_output: NodeSocket,
    parameter_sockets: Mapping[str, object],
) -> tuple[NodeSocket, dict[str, tuple[str, NFType]]]:
    """Bake private POINT scalar attributes in source parameter order without publishing them to users."""
    current = source_output
    names = {}
    for name, value in parameter_sockets.items():
        internal = ".nf_mesh_compute_param_" + name
        source_param, typ = _prefix_scalar_output(prefix, name, value)
        store = cast("GeometryNodeStoreNamedAttribute", prefix.nodes.new("GeometryNodeStoreNamedAttribute"))
        store.domain = "POINT"
        store.data_type = cast("Literal['FLOAT', 'INT', 'BOOLEAN']", {NFType.FLOAT: "FLOAT", NFType.INT: "INT", NFType.BOOL: "BOOLEAN"}[typ])
        cast("NodeSocketString", node_inputs(store)["Name"]).default_value = internal
        prefix.links.new(current, node_inputs(store)["Geometry"])
        prefix.links.new(source_param, node_inputs(store)["Value"])
        current = node_outputs(store)["Geometry"]
        names[name] = (internal, typ)
    return current, names


def _finish_prefix_output(prefix: NodeTree, current: NodeSocket) -> None:
    """Replace copied outputs with the sole evaluated Geometry endpoint after scalar baking."""
    for output in list(prefix.nodes):
        if output.bl_idname == "NodeGroupOutput":
            prefix.nodes.remove(output)
    for item in list(_tree_interface(prefix).items_tree):
        if _is_socket_item(item) and item.in_out == "OUTPUT":
            _tree_interface(prefix).remove(item)
    _new_interface_socket(prefix, name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    group_output = cast("NodeGroupOutput", prefix.nodes.new("NodeGroupOutput"))
    group_output.is_active_output = True
    prefix.links.new(current, node_inputs(group_output)["Geometry"])


def prefix_from_geometry_socket(
    group: NodeTree,
    socket: NodeSocket | None,
    parameters: Mapping[str, object],
    transaction: GeneratedResourceTransaction,
) -> tuple[NodeTree, dict[str, tuple[str, NFType]]]:
    """Copy a partial GN graph into a transaction-owned private prefix NodeTree.

    `parameters` contains the already-resolved ExtensionBackendValue scalar sockets.
    Their values are baked to private POINT attributes in the *prefix only* and
    must never be published as user attributes.
    """
    parameter_sockets = _validate_prefix_parameters(group, socket, parameters)
    prefix = _copy_private_prefix(group, transaction)
    source_output = _prefix_geometry_output(prefix, cast("NodeSocket", socket))
    current, names = _bake_prefix_parameters(prefix, source_output, parameter_sockets)
    _finish_prefix_output(prefix, current)
    return prefix, names


def runtime_parameters_from_evaluated(mesh: Mesh, declaration: Mapping[str, tuple[str, NFType]]) -> dict[str, _Scalar]:
    """Resolve private POINT-domain uniform scalar fields to typed kernel parameters."""

    out = {}
    count = len(mesh.vertices)
    if count == 0:
        raise ValueError("Mesh Compute requires nonempty evaluated Mesh")
    for name, (attribute_name, typ) in declaration.items():
        attr = cast("Attribute | None", mesh.attributes.get(attribute_name))
        expected = {NFType.FLOAT: ("FLOAT", "f"), NFType.INT: ("INT", "i"), NFType.BOOL: ("BOOLEAN", "i")}.get(typ)
        if expected is None or attr is None or attr.domain != "POINT" or attr.data_type != expected[0]:
            raise ValueError(f"Mesh Compute parameter {name!r} missing declared scalar attribute")
        values = array(expected[1], [0]) * count
        cast("FloatAttribute | IntAttribute | BoolAttribute", attr).data.foreach_get("value", values)
        if values.count(values[0]) != count:
            raise ValueError(f"Mesh Compute parameter {name!r} varies across vertices")
        out[name] = {NFType.FLOAT: float, NFType.INT: int, NFType.BOOL: bool}[typ](values[0])
    return out


__all__ = ["PreparedMeshComputeStage", "EvaluatedMeshCompute", "mesh_inputs_from_evaluated", "evaluate_mesh_callback", "prefix_from_geometry_socket", "runtime_parameters_from_evaluated"]


@dataclass
class RuntimeModifierBinding:
    """One committed root-modifier stage and its private evaluated-prefix source.

    The root group and its result proxy are borrowed from the owning group
    transaction. Only `source_scene` and `source_object` are owned here.
    """

    owner: Object
    modifier: NodesModifier
    group: NodeTree
    prepared: PreparedMeshComputeStage
    source_scene: Scene
    source_object: Object
    source_modifier: NodesModifier
    status: str = "READY_PENDING_EVALUATION"
    last_error: str | None = None
    numerical_key: str | None = None
    numerical_result: MeshComputeResult | None = None
    last_published: Mesh | None = None
    publication_key: str | None = None


_ACTIVE_BINDINGS: dict[int, RuntimeModifierBinding] = {}
_SCHEDULER_RUNNING = False
_GUARDED_MODIFIERS: set[int] = set()
# Saved runtime roots have no executable callback after opening another .blend.
# This is transient session state, not an executable/source trust grant.
_MISSING_SAVED_RUNTIME: dict[int, tuple[Object, NodeTree, str]] = {}


def _saved_private_result_proxy(owner: Object, modifier: NodesModifier) -> tuple[NodeTree, Object]:
    """Verify saved root→Object Info→result proxy without trusting ID labels alone.

    No saved metadata can establish an orphan's provenance. We only authorize
    a new *empty* Mesh assignment to a proxy physically referenced by a unique
    authoritative Mesh Compute root and its exact first GN modifier.
    """
    import bpy
    from ..generated_resources import manifest_resources, read_group_manifest, read_id_metadata
    from ..group_authority import is_authority_ineligible_group

    if owner.type != 'MESH' or len(owner.modifiers) != 1 or owner.modifiers[0].as_pointer() != modifier.as_pointer():
        raise ValueError('Mesh Compute saved root requires a private first and only modifier')
    if modifier.type != 'NODES' or modifier.node_group is None:
        raise ValueError('Mesh Compute saved root needs a Geometry Nodes modifier')
    group = modifier.node_group
    if (group.bl_idname != 'GeometryNodeTree' or not group.get('nodeforge_mesh_compute_stage_v1')
            or is_authority_ineligible_group(group)):
        raise ValueError('Mesh Compute saved root descriptor is absent or private')
    owner_id = group.get(FUNCTION_ROOT_OWNER_ID_PROP)
    if not owner_id or any(g.as_pointer() != group.as_pointer() and g.get(FUNCTION_ROOT_OWNER_ID_PROP) == owner_id
                           for g in bpy.data.node_groups):
        raise ValueError('Mesh Compute saved root owner identity is missing or ambiguous')
    group_owners = [(obj, mod) for obj in bpy.data.objects for mod in obj.modifiers
                    if mod.type == 'NODES' and cast("NodesModifier", mod).node_group is group]
    group_nodes = [node for tree in bpy.data.node_groups for node in tree.nodes
                   if getattr(node, 'node_tree', None) is group]
    if (len(group_owners) != 1 or group_owners[0][0].as_pointer() != owner.as_pointer()
            or group_owners[0][1].as_pointer() != modifier.as_pointer()
            or group_nodes or group.use_fake_user):
        raise ValueError('Mesh Compute saved root is shared or user-held')
    manifest = read_group_manifest(group)
    if manifest is None:
        raise ValueError('Mesh Compute saved root has no valid resource manifest')
    refs = [ref for ref in manifest_resources(manifest)
            if ref.kind == 'OBJECT' and ref.role == 'mesh-compute-result']
    targets = [cast("NodeSocketObject", socket).default_value for node in group.nodes
               if node.bl_idname == 'GeometryNodeObjectInfo'
               for socket in node_inputs(node) if socket.name == 'Object' and cast("NodeSocketObject", socket).default_value is not None]
    if len(refs) != 1 or len(targets) != 1:
        raise ValueError('Mesh Compute saved proxy has ambiguous object references')
    proxy = cast("Object", targets[0])
    ref = refs[0]
    metadata = read_id_metadata(proxy)
    if (proxy.type != 'MESH' or proxy.name != ref.name or metadata != ref
            or manifest['owner_group_uuid'] != ref.owner_group_uuid):
        raise ValueError('Mesh Compute saved proxy ownership cannot be verified')
    if any(tree.as_pointer() != group.as_pointer() and any(node.bl_idname == 'GeometryNodeObjectInfo'
           and any(socket.name == 'Object' and cast("NodeSocketObject", socket).default_value is not None and cast("Object", cast("NodeSocketObject", socket).default_value).as_pointer() == proxy.as_pointer() for socket in node_inputs(node))
           for node in tree.nodes) for tree in bpy.data.node_groups):
        raise ValueError('Mesh Compute saved proxy has an external node-group user')
    return group, proxy


def saved_runtime_status(owner: Object, modifier: NodesModifier | None = None) -> str | None:
    """Report a saved, nonexecutable Mesh Compute root without invoking Python."""
    if modifier is None:
        if not getattr(owner, 'modifiers', None):
            return None
        modifier = cast("NodesModifier", owner.modifiers[0])
    record = _MISSING_SAVED_RUNTIME.get(_modifier_identity(modifier))
    if record is None:
        return None
    return 'MISSING_RUNTIME' if record[0].as_pointer() == owner.as_pointer() and modifier.node_group is not None and modifier.node_group.as_pointer() == record[1].as_pointer() else None


def _invalidate_saved_runtime_roots() -> None:
    """Close verified saved output proxies after a file load or addon registration."""
    import bpy

    _MISSING_SAVED_RUNTIME.clear()
    for owner in tuple(bpy.data.objects):
        if owner.type != 'MESH' or not owner.modifiers:
            continue
        modifier = cast("NodesModifier", owner.modifiers[0])
        if modifier.type != 'NODES' or modifier.node_group is None:
            continue
        live = _ACTIVE_BINDINGS.get(_modifier_identity(modifier))
        if live is not None and live.owner.as_pointer() == owner.as_pointer() and live.group.as_pointer() == cast("NodeTree", modifier.node_group).as_pointer():
            continue
        group = cast("NodeTree", modifier.node_group)
        if not group.get('nodeforge_mesh_compute_stage_v1'):
            continue
        try:
            group, proxy = _saved_private_result_proxy(owner, modifier)
        except (ValueError, ReferenceError, AttributeError) as exc:
            warnings.warn(f'Mesh Compute preserved unverifiable saved proxy: {exc}', RuntimeWarning)
            continue
        # TODO(MESH_COMPUTE_TEMP): On file load, clear persisted output until trusted Local callback restoration by source identity is implemented.
        # Retain the previous physical Mesh: a reopened file cannot prove that
        # its data has no user-owned references. An already-empty proxy needs
        # no additional replacement (repeated load/history handlers are idempotent).
        if proxy.data is None or len(cast("Mesh", proxy.data).vertices) != 0:
            empty = bpy.data.meshes.new('NodeForge.MeshComputeMissingRuntime')
            try:
                proxy.data = empty
            except BaseException:
                if empty.users == 0:
                    bpy.data.meshes.remove(empty)
                raise
            group.update_tag()
        _MISSING_SAVED_RUNTIME[_modifier_identity(modifier)] = (owner, group, 'Reload Compute to restore Python')


def on_file_load_post(_dummy: object = None) -> None:
    """Discard stale in-process code and invalidate verified persisted results."""
    global _SCHEDULER_RUNNING
    _ACTIVE_BINDINGS.clear()  # Old bpy IDs may no longer be valid after file load.
    _GUARDED_MODIFIERS.clear()
    _SCHEDULER_RUNNING = False
    _remove_runtime_handlers_if_unused()
    _invalidate_saved_runtime_roots()


def _on_history_restored(_dummy: object = None) -> None:
    """Discard stale RNA identities after Blender rebuilds IDs on Undo/Redo.

    Blender replaces ID wrappers during a global undo restore; keeping a
    previously bound modifier or proxy would risk returning a stale result.
    The same verified saved-root gate as file load makes the restored graph
    explicitly require Reload Compute rather than executing an old callback.
    """
    on_file_load_post(_dummy)


def register_runtime_load_handler() -> None:
    """Register persistent load invalidation and inspect an already-open file."""
    import bpy
    from bpy.app.handlers import persistent
    persistent(on_file_load_post)
    persistent(_on_history_restored)
    if on_file_load_post not in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.append(on_file_load_post)
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if _on_history_restored not in handlers:
            handlers.append(_on_history_restored)
    # Blender invokes addon.register() with restricted bpy.data in some paths.
    # Install the load hook immediately, but defer saved-root inspection until
    # unrestricted ID collections are available (same rule as resource cleanup).
    from ..generated_resources import _can_access_blender_id_collections
    if _can_access_blender_id_collections():
        _invalidate_saved_runtime_roots()
    else:
        def _inspect_when_unrestricted() -> float | None:
            """Run saved-root invalidation after Blender's registration phase."""
            if not _can_access_blender_id_collections():
                return 0.1
            _invalidate_saved_runtime_roots()
            return None
        bpy.app.timers.register(_inspect_when_unrestricted, first_interval=0.0)


def unregister_runtime_load_handler() -> None:
    """Stop the persistent callback without altering any saved user datablocks."""
    import bpy
    if on_file_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(on_file_load_post)
    for handlers in (bpy.app.handlers.undo_post, bpy.app.handlers.redo_post):
        if _on_history_restored in handlers:
            handlers.remove(_on_history_restored)
    _MISSING_SAVED_RUNTIME.clear()


def shutdown_runtime_bindings() -> None:
    """Invalidate live results and release exact ephemeral Scene/Object IDs."""
    import bpy
    for binding in tuple(_ACTIVE_BINDINGS.values()):
        try:
            _saved_private_result_proxy(binding.owner, binding.modifier)
            empty = bpy.data.meshes.new('NodeForge.MeshComputeDisabled')
            binding.prepared.result_proxy.data = empty
            binding.group.update_tag()
        except (ReferenceError, ValueError, AttributeError):
            # Do not modify an unverified proxy belonging to another user.
            pass
        release_modifier_binding(binding)
    _ACTIVE_BINDINGS.clear()
    _GUARDED_MODIFIERS.clear()
    unregister_runtime_handlers()



def _binding_owner_is_local(binding: RuntimeModifierBinding, owner: Object) -> bool:
    """Reject owner topology, drivers and modifier placement not modeled by the foreign-event shortcut."""
    if (owner.type != 'MESH' or owner.data is None or owner.parent is not None or
            len(owner.constraints) or
            (owner.animation_data is not None and len(owner.animation_data.drivers)) or
            (owner.data.animation_data is not None and
             len(owner.data.animation_data.drivers))):
        return False
    if (not owner.modifiers or owner.modifiers[0].as_pointer() != binding.modifier.as_pointer() or
            binding.modifier.node_group is None or
            binding.modifier.node_group.as_pointer() != binding.group.as_pointer()):
        return False
    return True


def _prefix_is_local(tree: NodeTree, seen: set[int]) -> bool:
    """Reject undeclared external IDs while retaining per-binding recursive prefix visitation."""
    import bpy
    pointer = tree.as_pointer()
    if pointer in seen:
        return True
    seen.add(pointer)
    for node in tree.nodes:
        if node.bl_idname in {'GeometryNodeObjectInfo', 'GeometryNodeCollectionInfo',
                              'GeometryNodeInputSelfObject', 'GeometryNodeInputSceneTime'}:
            return False
        for socket in node_inputs(node):
            value = getattr(socket, 'default_value', None)
            if isinstance(value, bpy.types.ID):
                return False
        sub_tree = getattr(node, 'node_tree', None)
        if sub_tree is not None and not _prefix_is_local(sub_tree, seen):
            return False
    return True


def _relevant_stage_ids(scene: Scene) -> set[int] | None:
    """Capture relevant physical IDs only when every live stage satisfies the conservative locality guards."""
    relevant = set()
    for binding in tuple(_ACTIVE_BINDINGS.values()):
        if (binding.status != 'READY' or
                (binding.prepared.source_origin is not None and
                 not runtime_source_active(binding.prepared.source_namespace,
                                           binding.prepared.source_origin,
                                           binding.prepared.source_package_id))):
            return None
        owner = binding.owner
        if not any(item.as_pointer() == owner.as_pointer() for item in scene.objects):
            continue
        if not _binding_owner_is_local(binding, owner):
            return None
        seen = set()
        if not _prefix_is_local(binding.prepared.prefix, seen):
            return None
        for item in (owner, owner.data, binding.group, binding.prepared.prefix,
                     binding.source_object, binding.source_scene,
                     binding.prepared.result_proxy, binding.prepared.result_proxy.data):
            if item is not None:
                relevant.add(item.as_pointer())
    return relevant


def _updates_are_foreign(updates: tuple[DepsgraphUpdate, ...], relevant: set[int]) -> bool:
    """Classify captured updates without allowing unknown IDs or shared source Meshes to bypass validation."""
    import bpy
    for update in updates:
        raw = update.id
        original = getattr(raw, 'original', None)
        if original is None:
            return False
        if not isinstance(original, (bpy.types.Object, bpy.types.Mesh)):
            return False
        if original.as_pointer() in relevant:
            return False
        # Another Object sharing the source Mesh is not safely unrelated.
        if isinstance(original, bpy.types.Object) and original.data is not None:
            if original.data.as_pointer() in relevant:
                return False
    return True


def _can_skip_foreign_depsgraph_updates(scene: Scene | None) -> bool:
    """Prove a PRE event irrelevant to *all* live stages in the active scene.

    Blender 5.2 does not always supply the depsgraph argument to PRE hooks.
    The active ViewLayer's pending updates can identify unrelated datablocks,
    but absence, ambiguity or a dependency we cannot model must run the old
    full validation. This is an optimization, never a cache authority.
    """
    import bpy

    if scene is None or bpy.context.scene is not scene:
        return False
    layer = bpy.context.view_layer
    if layer is None:
        return False
    updates = tuple(layer.depsgraph.updates)
    if not updates:
        return False
    relevant = _relevant_stage_ids(scene)
    if not relevant:
        return False
    return _updates_are_foreign(updates, relevant)


def _handle_scene_update(scene: Scene | None) -> None:
    """Refresh live modifier stages before GN consumers use their proxy meshes.

    A publication fingerprint prevents feedback from our own proxy mesh's
    update notification. The PRE hook may skip provably foreign updates,
    while frame/render hooks retain this unfiltered validation.
    """
    global _SCHEDULER_RUNNING
    if _SCHEDULER_RUNNING or scene is None:
        return
    _SCHEDULER_RUNNING = True
    try:
        for binding in tuple(_ACTIVE_BINDINGS.values()):
            if _modifier_identity(binding.modifier) in _GUARDED_MODIFIERS:
                continue
            try:
                if not any(obj.as_pointer() == binding.owner.as_pointer() for obj in scene.objects):
                    continue
                evaluate_modifier_binding(binding.owner, binding.modifier, source_scene=scene,
                                          skip_unchanged=True)
            except (ReferenceError, RuntimeError, ValueError) as exc:
                # Individual stage errors are stored by evaluate_modifier_binding;
                # a deleted/stale owner must not crash unrelated Blender edits.
                try:
                    if binding.status != "MISSING_RUNTIME":
                        binding.status = "ERROR"
                    binding.last_error = str(exc)
                except ReferenceError:
                    pass
    finally:
        _SCHEDULER_RUNNING = False


def _on_depsgraph_update_pre(scene: Scene | None, depsgraph: Depsgraph | None = None) -> None:
    """Update stages before evaluated GN consumers, ignoring proven foreign IDs."""
    if _SCHEDULER_RUNNING:
        return
    try:
        if _can_skip_foreign_depsgraph_updates(scene):
            return
    except (AttributeError, ReferenceError, RuntimeError, TypeError, ValueError):
        # Unknown view-layer or stale RNA identity: use the original full path.
        pass
    _handle_scene_update(scene)


def _on_frame_change_pre(scene: Scene | None, depsgraph: Depsgraph | None = None) -> None:
    """Update frame-dependent mesh inputs before GN reevaluation."""
    _handle_scene_update(scene)


def _on_render_pre(scene: Scene, depsgraph: Depsgraph | None = None) -> None:
    """Prepare headless rendering without mutating IDs from a GUI render worker.

    Blender 5.2 calls render_pre from a render thread in interactive renders;
    evaluating a private Scene/depsgraph there can crash Blender. Interactive
    roots are kept current by frame/depsgraph pre-handlers on the main thread;
    UI rendering must lock the interface to prevent concurrent edits.
    """
    import bpy
    if bpy.app.background:
        _handle_scene_update(scene)
    elif not scene.render.use_lock_interface:
        warnings.warn('Mesh Compute interactive render requires Lock Interface; '
                      'runtime refresh is not supported from the render thread', RuntimeWarning)


def _install_runtime_handlers() -> None:
    """Install the fixed event hooks before a new binding can commit."""
    import bpy

    for handlers, callback in (
        (bpy.app.handlers.depsgraph_update_pre, _on_depsgraph_update_pre),
        (bpy.app.handlers.frame_change_pre, _on_frame_change_pre),
        (bpy.app.handlers.render_pre, _on_render_pre),
    ):
        if callback not in handlers:
            handlers.append(callback)


def _remove_runtime_handlers_if_unused() -> None:
    """Unregister runtime hooks when no live stage requires them."""
    if _ACTIVE_BINDINGS:
        return
    import bpy

    for handlers, callback in (
        (bpy.app.handlers.depsgraph_update_pre, _on_depsgraph_update_pre),
        (bpy.app.handlers.frame_change_pre, _on_frame_change_pre),
        (bpy.app.handlers.render_pre, _on_render_pre),
    ):
        if callback in handlers:
            handlers.remove(callback)


def unregister_runtime_handlers() -> None:
    """Stop automatic execution during addon teardown, without deleting user IDs."""
    import bpy

    for handlers, callback in (
        (bpy.app.handlers.depsgraph_update_pre, _on_depsgraph_update_pre),
        (bpy.app.handlers.frame_change_pre, _on_frame_change_pre),
        (bpy.app.handlers.render_pre, _on_render_pre),
    ):
        if callback in handlers:
            handlers.remove(callback)



def suspend_modifier_binding(owner: Object, modifier: NodesModifier | None = None) -> RuntimeModifierBinding:
    """Freeze event-driven publication before a runtime Reload candidate exists."""
    binding = get_modifier_binding(owner, modifier)
    key = _modifier_identity(binding.modifier)
    if key in _GUARDED_MODIFIERS:
        raise ValueError("Mesh Compute Reload already in progress")
    _GUARDED_MODIFIERS.add(key)
    return binding


def resume_modifier_binding(modifier: NodesModifier) -> None:
    """Release a Reload guard only after commit or complete rollback."""
    _GUARDED_MODIFIERS.discard(_modifier_identity(modifier))


def _modifier_identity(modifier: Modifier) -> int:
    """Identify one physical modifier independently of its mutable name."""
    return int(modifier.as_pointer())


def prepare_modifier_binding(
    owner: Object, modifier: NodesModifier, group: NodeTree, prepared: PreparedMeshComputeStage
) -> RuntimeModifierBinding:
    """Create isolated evaluation state without entering the live binding map.

    The compiler calls this before group publication. The owning transaction
    rolls it back on every failed build and flips its reference only at commit.
    """
    import bpy

    if owner.type != "MESH" or owner.data is None:
        raise ValueError("Mesh Compute modifier requires a Mesh Object")
    if modifier.type != "NODES" or modifier.node_group is not group:
        raise ValueError("Mesh Compute requires the exact root Geometry Nodes modifier")
    if tuple(owner.modifiers) != (modifier,):
        raise ValueError("Mesh Compute requires the first and only modifier in v1")
    if group.bl_idname != "GeometryNodeTree" or not isinstance(prepared, PreparedMeshComputeStage):
        raise ValueError("Mesh Compute requires a prepared private GN root")
    if any(other.as_pointer() != owner.as_pointer() and any(
            m.type == "NODES" and cast("NodesModifier", m).node_group is not None and cast("NodeTree", cast("NodesModifier", m).node_group).as_pointer() == group.as_pointer() for m in other.modifiers
    ) for other in bpy.data.objects):
        raise ValueError("Mesh Compute root group cannot be assigned to another Object")

    scene = None
    source = None
    try:
        scene = bpy.data.scenes.new("NodeForge.MeshComputeSource")
        source = bpy.data.objects.new("NodeForge.MeshComputeSource", owner.data)
        scene.collection.objects.link(source)
        source_modifier = cast("NodesModifier", source.modifiers.new("NodeForge.MeshComputePrefix", "NODES"))
        source_modifier.node_group = prepared.prefix
        _install_runtime_handlers()
        return RuntimeModifierBinding(owner, modifier, group, prepared, scene, source, source_modifier)
    except BaseException:
        if source is not None and any(obj is source for obj in bpy.data.objects):
            bpy.data.objects.remove(source, do_unlink=True)
        if scene is not None and any(item is scene for item in bpy.data.scenes):
            bpy.data.scenes.remove(scene, do_unlink=True)
        _remove_runtime_handlers_if_unused()
        raise


def release_modifier_binding(binding: RuntimeModifierBinding) -> None:
    """Remove only exact private session IDs, never the user's source Mesh."""
    import bpy

    if binding.source_object is not None and any(obj is binding.source_object for obj in bpy.data.objects):
        bpy.data.objects.remove(binding.source_object, do_unlink=True)
    if binding.source_scene is not None and any(s is binding.source_scene for s in bpy.data.scenes):
        bpy.data.scenes.remove(binding.source_scene, do_unlink=True)
    _remove_runtime_handlers_if_unused()


def commit_modifier_binding(binding: RuntimeModifierBinding) -> None:
    """Perform the prevalidated, in-memory binding flip at group commit PONR."""
    _ACTIVE_BINDINGS[_modifier_identity(binding.modifier)] = binding
    _MISSING_SAVED_RUNTIME.pop(_modifier_identity(binding.modifier), None)


def get_modifier_binding(owner: Object, modifier: NodesModifier | None = None) -> RuntimeModifierBinding:
    """Resolve only an exact active owner/modifier/root association."""
    if modifier is None:
        if not getattr(owner, "modifiers", None):
            raise ValueError("Mesh Compute object has no modifier")
        modifier = cast("NodesModifier", owner.modifiers[0])
    binding = _ACTIVE_BINDINGS.get(_modifier_identity(modifier))
    if (binding is None or binding.owner.as_pointer() != owner.as_pointer()
            or _modifier_identity(binding.modifier) != _modifier_identity(modifier)
            or modifier.node_group is None or modifier.node_group.as_pointer() != binding.group.as_pointer()):
        raise ValueError("Mesh Compute modifier has no active trusted runtime binding")
    return binding


def suspend_saved_runtime_binding(owner: Object) -> tuple[NodesModifier, NodeTree]:
    """Guard a uniquely verified saved root that has no executable live callback."""
    if saved_runtime_status(owner) != 'MISSING_RUNTIME':
        raise ValueError('Mesh Compute has no saved runtime eligible for Reload')
    modifier = cast("NodesModifier", owner.modifiers[0])
    group, _proxy = _saved_private_result_proxy(owner, modifier)
    key = _modifier_identity(modifier)
    if key in _GUARDED_MODIFIERS:
        raise ValueError('Mesh Compute Reload already in progress')
    _GUARDED_MODIFIERS.add(key)
    return modifier, group


def _mirror_prefix_inputs(binding: RuntimeModifierBinding) -> None:
    """Copy the modifier's effective scalar values to its isolated GN prefix.

    Blender calls frame_change_pre before applying action FCurves to the live
    modifier RNA. Evaluate supported keyed inputs for the requested frame so
    the first GN evaluation uses the correct frame, without a post-eval hook.
    """
    animation = binding.owner.animation_data
    keyed_values = {}
    if animation is not None and animation.action is not None and animation.action_slot is not None:
        frame = binding.source_scene.frame_current_final
        prefix = f'modifiers["{binding.modifier.name}"].properties.inputs.'
        slot_handle = animation.action_slot.handle
        for layer in animation.action.layers:
            for strip in layer.strips:
                for bag in cast("ActionKeyframeStrip", strip).channelbags:
                    if bag.slot_handle != slot_handle:
                        continue
                    for curve in bag.fcurves:
                        if curve.array_index == 0 and curve.data_path.startswith(prefix) and curve.data_path.endswith('.value'):
                            key = curve.data_path[len(prefix):-len('.value')]
                            keyed_values[key] = curve.evaluate(frame)
    for item in _tree_interface(binding.prepared.prefix).items_tree:
        if not _is_socket_item(item) or item.in_out != "INPUT" or item.socket_type == "NodeSocketGeometry":
            continue
        key = item.identifier
        try:
            # Inputs and their identifiers are RNA generated from the assigned node tree.
            original = getattr(getattr(binding.modifier.properties, "inputs"), key)
            private = getattr(getattr(binding.source_modifier.properties, "inputs"), key)
            value = keyed_values.get(key, original.value)
            if key in keyed_values:
                # FCurve.evaluate() returns float even for INT/BOOL sockets.
                value = (bool(round(value)) if type(original.value) is bool else
                         int(round(value)) if type(original.value) is int else float(value))
            private.value = value
        except (AttributeError, TypeError, ValueError) as exc:
            raise ValueError(f"Mesh Compute cannot mirror modifier input {item.name!r}: {exc}") from exc


def _retire_previous_published(binding: RuntimeModifierBinding, previous: Mesh | None) -> None:
    """Retire only the exact ID allocated by this same live runtime generation."""
    import bpy

    if previous is not None and previous.users == 0 and any(mesh is previous for mesh in bpy.data.meshes):
        bpy.data.meshes.remove(previous)


def _tag_published_group(group: NodeTree) -> None:
    """Invalidate Blender's GN evaluation after the proxy pointer is updated."""
    group.update_tag()


class _MeshPublicationFingerprint:
    """Own exact ordered native Mesh reads for one publication fingerprint."""

    def __init__(self, mesh: Mesh) -> None:
        """Retain one source Mesh and the existing 24-byte publication digest."""
        self.mesh = mesh
        self.digest = hashlib.blake2b(digest_size=24)

    def _numeric(
        self,
        collection: bpy_prop_collection,
        property_name: str,
        typecode: str,
        width: int = 1,
    ) -> None:
        """Hash the same contiguous native numeric bytes without extra element traversal."""
        values = array(typecode, [0]) * (len(collection) * width)
        if len(values):
            collection.foreach_get(property_name, values)
        self.digest.update(values.tobytes())

    def _topology(self) -> None:
        """Hash collection sizes and face boundaries before native attribute data."""
        for collection, fields in (
            # Vertex count is included here. Coordinates are hashed through the
            # Blender 5.2 built-in POINT FLOAT_VECTOR "position" attribute below,
            # avoiding a second Mesh.vertices.foreach_get("co") traversal.
            (self.mesh.vertices, ()),
            # Blender 5.2 exposes edge endpoints as .edge_verts, loop endpoints as
            # .corner_vert/.corner_edge, seam flags as uv_seam, sharp flags as
            # sharp_edge/sharp_face. They are all included by the native attribute
            # iteration below (even when a layer is absent and its default applies).
            # Avoid expensive RNA per-element edge/loop/flag traversals that would
            # hash the same native data a second time.
            (self.mesh.edges, ()),
            (self.mesh.loops, ()),
            # Face boundaries have no guaranteed native-attribute equivalent.
            # Material indices are handled below; where Blender exposes a FACE
            # INT layer, reading the RNA polygon values again is redundant.
            (self.mesh.polygons, (("loop_start", "i", 1), ("loop_total", "i", 1))),
        ):
            self.digest.update(str(len(collection)).encode())
            for name, typecode, width in fields:
                self._numeric(collection, name, typecode, width)

    def _attribute(self, attribute: Attribute) -> None:
        """Hash one native attribute and retain the original conservative fallback read sequence."""
        attribute = cast("_MeshAttribute", attribute)
        self.digest.update(repr((attribute.name, attribute.domain, attribute.data_type, len(attribute.data))).encode())
        kind = {
            "FLOAT": ("value", "f", 1), "INT": ("value", "i", 1),
            "BOOLEAN": ("value", "b", 1), "FLOAT_VECTOR": ("vector", "f", 3),
            "INT32_2D": ("value", "i", 2),
            "FLOAT2": ("vector", "f", 2), "FLOAT_COLOR": ("color", "f", 4),
            "BYTE_COLOR": ("color", "f", 4), "QUATERNION": ("value", "f", 4),
        }.get(attribute.data_type)
        if kind is not None:
            try:
                self._numeric(attribute.data, *kind)
                return
            except (TypeError, ValueError, AttributeError):
                pass
        for datum in attribute.data:
            for field in ("value", "vector", "color"):
                if hasattr(datum, field):
                    self.digest.update(repr(getattr(datum, field)[:]
                                       if hasattr(getattr(datum, field), "__iter__")
                                       else getattr(datum, field)).encode())

    def _attributes(self) -> None:
        """Visit native attributes in their existing order."""
        for attribute in self.mesh.attributes:
            self._attribute(attribute)

    def _secondary_layers(self) -> None:
        """Hash RNA material/UV fallbacks only when matching native data was not already hashed."""
        material_index = cast("Attribute | None", self.mesh.attributes.get("material_index"))
        if (material_index is None or material_index.domain != "FACE" or
                material_index.data_type != "INT" or len(cast("IntAttribute", material_index).data) != len(self.mesh.polygons)):
            # Native FACE INT is not guaranteed for every evaluated Mesh. Keep
            # the RNA path unless the same values were hashed as native data.
            self._numeric(self.mesh.polygons, "material_index", "i", 1)
        for layer in self.mesh.uv_layers:
            self.digest.update(layer.name.encode())
            native_uv = cast("Attribute | None", self.mesh.attributes.get(layer.name))
            if (native_uv is None or native_uv.domain != "CORNER" or
                    native_uv.data_type != "FLOAT2" or len(cast("Float2Attribute", native_uv).data) != len(layer.data)):
                # Blender 5.2 exposes a CORNER FLOAT2 UV map through *both* APIs.
                # The native-attribute loop already hashed its values. Fall back
                # when evaluated geometry does not expose a matching layer.
                self._numeric(layer.data, "uv", "f", 2)
        for material in self.mesh.materials:
            self.digest.update(str(material.as_pointer() if material else 0).encode())

    def hexdigest(self) -> str:
        """Return the unchanged publication fingerprint for the complete source Mesh."""
        self._topology()
        self._attributes()
        self._secondary_layers()
        return self.digest.hexdigest()


def _publication_fingerprint(mesh: Mesh) -> str:
    """Fingerprint the *entire* evaluated source Mesh used by direct publication.

    This is independent of the callback cache: a new edge, UV or material
    must republish the native mesh even when Python observes the same buffers.
    Unsupported exotic attributes use a conservative representation instead
    of silently dropping them from the freshness test.
    """
    return _MeshPublicationFingerprint(mesh).hexdigest()


class _ModifierEvaluation:
    """Own one synchronous evaluation without changing persistent runtime binding state."""

    # Warning depths include run() and the public facade, preserving the caller location.
    def __init__(
        self,
        owner: Object,
        binding: RuntimeModifierBinding,
        scene: Scene,
        skip_unchanged: bool,
    ) -> None:
        """Borrow one binding and retain exact candidate/previous-publication ownership for this evaluation."""
        self.owner = owner
        self.binding = binding
        self.scene = scene
        self.skip_unchanged = skip_unchanged
        self.new_mesh: Mesh | None = None
        self.previous_published = self.binding.last_published

    def _validate_source(self) -> None:
        """Validate source trust and exclusive root ownership before synchronizing the private source."""
        import bpy
        if self.binding.prepared.source_origin is not None:
            if not runtime_source_active(self.binding.prepared.source_namespace,
                                         self.binding.prepared.source_origin,
                                         self.binding.prepared.source_package_id):
                raise ValueError("Mesh Compute source owner is no longer active")
        if any(other.as_pointer() != self.owner.as_pointer() and any(
                mod.type == "NODES" and cast("NodesModifier", mod).node_group is not None and
                cast("NodeTree", cast("NodesModifier", mod).node_group).as_pointer() == self.binding.group.as_pointer()
        for mod in other.modifiers) for other in bpy.data.objects):
            raise ValueError("Mesh Compute root was shared across Objects")

    def _synchronize_source(self) -> None:
        """Mirror owner geometry, transform, frame and input values in their existing read/write order."""
        self.binding.source_object.data = self.owner.data
        self.binding.source_object.matrix_world = self.owner.matrix_world.copy()
        self.binding.source_scene.frame_set(self.scene.frame_current, subframe=self.scene.frame_subframe)
        _mirror_prefix_inputs(self.binding)
        self.binding.source_object.update_tag(refresh={'OBJECT', 'DATA', 'TIME'})

    def _numerical_result(self, temporary_mesh: Mesh) -> None:
        """Capture detached numerical inputs and reuse or normalize the callback result exactly once."""
        parameters = runtime_parameters_from_evaluated(temporary_mesh, self.binding.prepared.scalar_keys)
        self.inputs = mesh_inputs_from_evaluated(temporary_mesh, self.binding.prepared.reads)
        self.key = fingerprint_mesh_inputs(
            self.inputs, declared_reads=self.binding.prepared.reads, parameters=parameters,
            implementation_fingerprint=str(id(self.binding.prepared.kernel)),
        )
        if self.binding.numerical_key == self.key and self.binding.numerical_result is not None:
            self.normalized = self.binding.numerical_result
        else:
            raw: object = self.binding.prepared.kernel(self.inputs, **parameters)
            self.normalized = normalize_mesh_result(
                raw, vertex_count=self.inputs.vertex_count, writes=self.binding.prepared.writes
            )

    def _prepare_candidate(self) -> bool:
        """Prepare transport output or capture the unchanged result, always clearing the temporary evaluated Mesh."""
        import bpy
        with cast("AbstractContextManager[object]", bpy.context.temp_override(scene=self.binding.source_scene, view_layer=self.binding.source_scene.view_layers[0])):
            self.binding.source_scene.view_layers[0].update()
            depsgraph = bpy.context.evaluated_depsgraph_get()
            evaluated = self.binding.source_object.evaluated_get(depsgraph)
            temporary_mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
            try:
                self._numerical_result(temporary_mesh)
                self.publication_key = _publication_fingerprint(temporary_mesh)
                if (self.skip_unchanged and self.binding.status == "READY" and
                        self.binding.numerical_key == self.key and self.binding.publication_key == self.publication_key):
                    self.unchanged_result = cast("Mesh | None", self.binding.prepared.result_proxy.data)
                    return True
                candidate = EvaluatedMeshCompute(self.inputs, self.normalized)
                self.new_mesh = direct_mesh_update.prepare_publication(
                    evaluated, depsgraph, candidate,
                    temporary_attribute_names=tuple(v[0] for v in self.binding.prepared.scalar_keys.values()),
                )
            finally:
                evaluated.to_mesh_clear()
        return False

    def _publish(self) -> Mesh:
        """Swap the proxy, require its group tag, commit cache/status and only then retire the prior Mesh."""
        previous = cast("Mesh | None", self.binding.prepared.result_proxy.data)
        self.binding.prepared.result_proxy.data = self.new_mesh
        # Blender must accept the group tag before the runtime records this
        # generation as committed. A tagging exception is fail-closed and the
        # just-installed candidate is then removed by exact physical identity.
        _tag_published_group(self.binding.group)
        self.binding.numerical_key = self.key
        self.binding.publication_key = self.publication_key
        self.binding.numerical_result = self.normalized
        self.binding.last_published = self.new_mesh
        self.binding.status = "READY"
        self.binding.last_error = None
        # Candidate initial empty Mesh is transaction-owned; retire separately
        # when its group is safely destroyed, not by name/metadata here.
        if previous is self.previous_published:
            try:
                _retire_previous_published(self.binding, previous)
            except Exception as retire_error:
                # Pointer publication has committed: an old-ID retirement
                # warning must not invalidate the new authoritative result.
                warnings.warn(f"Mesh Compute retained previous Mesh: {retire_error}",
                              RuntimeWarning, stacklevel=4)
        return cast("Mesh", self.new_mesh)

    def _gate_error_output(self, previous: Mesh | None) -> None:
        """Install the empty fail-closed result and preserve the original secondary-tag warning behavior."""
        import bpy
        if previous is None or len(previous.vertices) != 0:
            empty = bpy.data.meshes.new("NodeForge.MeshComputeInvalid")
            try:
                self.binding.prepared.result_proxy.data = empty
            except BaseException:
                if empty.users == 0:
                    bpy.data.meshes.remove(empty)
                raise
            self.binding.last_published = empty
            # The original error remains authoritative if Blender cannot
            # also invalidate the consumer group.
            try:
                self.binding.group.update_tag()
            except Exception as tag_error:
                warnings.warn(f"Mesh Compute could not tag invalid output: {tag_error}",
                              RuntimeWarning, stacklevel=5)

    def _cleanup_candidate(self) -> None:
        """Remove only this evaluation's unreferenced candidate by exact physical identity."""
        import bpy
        if (self.new_mesh is not None and self.binding.prepared.result_proxy.data is not self.new_mesh
                and self.new_mesh.users == 0 and any(mesh is self.new_mesh for mesh in bpy.data.meshes)):
            try:
                bpy.data.meshes.remove(self.new_mesh)
            except Exception as cleanup_error:
                warnings.warn(f"Mesh Compute retained unreferenced candidate Mesh: {cleanup_error}",
                              RuntimeWarning, stacklevel=5)

    def _fail(self, exc: BaseException) -> None:
        """Record the same failure state, empty the public gate and clean up without replacing the primary error."""
        self.binding.status = "ERROR"
        self.binding.last_error = str(exc)
        self.binding.publication_key = None
        # Fail closed even if a candidate Mesh was already installed. The
        # proxy's physical ID, not a manifest label, determines what to change.
        previous = cast("Mesh | None", self.binding.prepared.result_proxy.data)
        try:
            self._gate_error_output(previous)
            if (self.previous_published is not None and
                    self.binding.prepared.result_proxy.data is not self.previous_published):
                try:
                    _retire_previous_published(self.binding, self.previous_published)
                except Exception as retire_error:
                    warnings.warn(f"Mesh Compute retained previous Mesh after error: {retire_error}",
                                  RuntimeWarning, stacklevel=4)
        finally:
            self._cleanup_candidate()

    def run(self) -> Mesh | None:
        """Run capture and publication with the original fail-closed exception boundary."""
        try:
            self._validate_source()
            self._synchronize_source()
            if self._prepare_candidate():
                return self.unchanged_result
            return self._publish()
        except BaseException as exc:
            self._fail(exc)
            raise


def evaluate_modifier_binding(
    owner: Object,
    modifier: NodesModifier | None = None,
    *,
    source_scene: Scene | None = None,
    skip_unchanged: bool = False,
) -> Mesh | None:
    """Synchronously evaluate a committed GN prefix, compute and publish its result.

    Registered handlers also invoke this synchronously, skipping publication
    only if both numerical inputs and the entire native source are unchanged.
    """
    import bpy

    binding = get_modifier_binding(owner, modifier)
    if _modifier_identity(binding.modifier) in _GUARDED_MODIFIERS:
        raise ValueError("Mesh Compute Reload has suspended this modifier")
    scene = source_scene or bpy.context.scene
    return _ModifierEvaluation(owner, binding, scene, skip_unchanged).run()


@dataclass
class ModifierInputMigration:
    """Reversible Blender 5.2 RNA/FCurve edits scoped to one modifier group swap."""

    modifier: NodesModifier
    old_group: NodeTree
    new_group: NodeTree
    values: dict[str, _ModifierInputSnapshot]
    target_ids: dict[str, str]
    curves: list[tuple[FCurve, str, str]]
    installed: bool = False

    def install(self) -> None:
        """Assign candidate group and retarget only verified declaration-keyed inputs."""
        self.modifier.node_group = self.new_group
        self.installed = True  # Must be set immediately: all edits below can fail.
        for stable_key, state in self.values.items():
            new_input = getattr(getattr(self.modifier.properties, "inputs"), self.target_ids[stable_key])
            for field in state["companions"]:
                if not hasattr(new_input, field):
                    raise ValueError("Mesh Compute Reload cannot preserve modifier attribute-mode input")
            new_input.value = state["value"]
            for field, field_value in state["companions"].items():
                setattr(new_input, field, field_value)
        for curve, old_path, new_path in self.curves:
            curve.data_path = new_path

    def rollback(self) -> None:
        """Restore FCurve paths and the exact old modifier group/value state."""
        if not self.installed:
            return
        for curve, old_path, _ in self.curves:
            curve.data_path = old_path
        self.modifier.node_group = self.old_group
        for stable_key, state in self.values.items():
            old_input = getattr(getattr(self.modifier.properties, "inputs"), state["identifier"])
            old_input.value = state["value"]
            for field, field_value in state["companions"].items():
                setattr(old_input, field, field_value)
        self.installed = False


def prepare_modifier_input_migration(
    owner: Object, modifier: NodesModifier, old_group, new_group
) -> ModifierInputMigration:
    """Resolve durable declarations and reject unmappable animated inputs before cutover.

    NodeForge's InputDeclarationId is authoritative; display names and the
    Blender Socket_N identifier are physical locators only, not identity.
    """

    def declaration_socket_map(group: NodeTree) -> dict[str, tuple[str, _InputDeclarationRecord]]:
        sockets = {}
        occurrence = {}
        for item in _tree_interface(group).items_tree:
            if not _is_socket_item(item) or item.in_out != "INPUT":
                continue
            key = (item.name, item.socket_type)
            index = occurrence.get(key, 0)
            occurrence[key] = index + 1
            sockets[(item.name, item.socket_type, index)] = item.identifier
        result = {}
        for stable_key, record in _get_group_input_declarations(group).items():
            physical = (record["display_name"], record["socket_type"], record["occurrence"])
            identifier = sockets.get(physical)
            if identifier is None:
                raise CompileError("Mesh Compute Reload declaration has no physical socket")
            result[stable_key] = (identifier, record)
        return result

    old = declaration_socket_map(old_group)
    new = declaration_socket_map(new_group)
    if not old or not new:
        raise CompileError("Mesh Compute Reload requires stored input declarations")
    values = {}
    new_ids = {}
    old_id_to_new_id = {}
    for stable_key, (identifier, record) in old.items():
        if record["socket_type"] not in {"NodeSocketFloat", "NodeSocketInt", "NodeSocketBool"}:
            continue
        replacement = new.get(stable_key)
        if replacement is None or replacement[1]["socket_type"] != record["socket_type"]:
            raise CompileError("Mesh Compute Reload removed or changed a declared scalar input")
        dest_id = replacement[0]
        old_input = getattr(getattr(modifier.properties, "inputs"), identifier)
        companions = {}
        for field in ("use_attribute", "attribute_name"):
            if hasattr(old_input, field):
                companions[field] = getattr(old_input, field)
        values[stable_key] = {"identifier": identifier, "value": old_input.value,
                              "companions": companions}
        new_ids[stable_key] = dest_id
        old_id_to_new_id[identifier] = dest_id

    animation = owner.animation_data
    if animation is not None and len(animation.drivers):
        raise CompileError("Mesh Compute Reload does not support driven modifier inputs")
    if animation is not None and len(animation.nla_tracks):
        raise CompileError("Mesh Compute Reload does not support NLA modifier animations")
    curves = []
    if animation is not None and animation.action is not None:
        action = animation.action
        # Action v2 can have multiple independently owned channel bags. Never
        # rewrite another object's slot merely because an Action is shared.
        active_slot = animation.action_slot
        if active_slot is None:
            raise CompileError("Mesh Compute Reload requires an active action slot")
        all_curves = [curve for layer in action.layers for strip in layer.strips
                      for bag in cast("ActionKeyframeStrip", strip).channelbags if bag.slot_handle == active_slot.handle
                      for curve in bag.fcurves]
        prefix = f'modifiers["{modifier.name}"].properties.inputs.'
        for curve in all_curves:
            if not curve.data_path.startswith(prefix):
                continue
            suffix = curve.data_path[len(prefix):]
            old_id, dot, attribute = suffix.partition(".")
            if not dot or attribute != "value" or old_id not in old_id_to_new_id:
                raise CompileError("Mesh Compute Reload cannot map an animated modifier property")
            new_path = prefix + old_id_to_new_id[old_id] + ".value"
            curves.append((curve, curve.data_path, new_path))
    return ModifierInputMigration(modifier, old_group, new_group, values, new_ids, curves)
