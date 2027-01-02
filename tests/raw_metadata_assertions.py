"""Assert that persisted raw-node metadata still describes a native graph copy."""
from NodeForge.core.errors import CompileError
from NodeForge.blender.raw_nodes import (
    RAW_SCHEMA_VERSION, INPUT_LITERAL, INPUT_SINGLE_LINK, INPUT_MULTI_LINK,
    raw_node_spec, resolve_socket, _resolve_physical_socket_ref,
    _same_blender_ref, _normalize_json_value, _normalized_equal,
    _normalize_socket_default, _require_multi_input,
)


def _resolve_spec_socket(node, locator, *, schema_version: int, direction: str, context: str):
    """Resolve one declared persisted locator according to its schema generation."""
    collection = node.outputs if direction == "output" else node.inputs
    if schema_version == 1:
        return resolve_socket(collection, locator, direction=direction, context=context)
    if schema_version == RAW_SCHEMA_VERSION:
        return _resolve_physical_socket_ref(collection, locator, direction=direction, context=context)
    raise CompileError(f"{context}: unsupported raw metadata schema version {schema_version!r}")


def _incoming_links_to(group, node, socket):
    return [
        link
        for link in group.links
        if _same_blender_ref(link.to_node, node) and _same_blender_ref(link.to_socket, socket)
    ]


def _ensure_unique_resolved_contracts(sockets, *, context: str) -> None:
    """Reject duplicate persisted contracts resolving to one physical socket."""
    for index, socket in enumerate(sockets):
        if any(_same_blender_ref(socket, other) for other in sockets[:index]):
            raise RuntimeError(context)


def validate_raw_node_after_cutover(node, group):
    """Validate a destination raw node against its versioned declared metadata."""
    spec = raw_node_spec(node)
    if getattr(node, "bl_idname", None) != spec["bl_idname"]:
        raise RuntimeError("raw node cutover validation bl_idname mismatch")
    for prop_name, expected in spec["props"].items():
        actual = _normalize_json_value(getattr(node, prop_name), f"raw-node cutover property {prop_name!r}")
        if not _normalized_equal(actual, expected):
            raise RuntimeError(f"raw node cutover validation property mismatch for {prop_name!r}")

    resolved_outputs = [
        _resolve_spec_socket(
            node,
            locator,
            schema_version=spec["schema_version"],
            direction="output",
            context="raw-node cutover validation",
        )
        for locator in spec["outputs"]
    ]
    _ensure_unique_resolved_contracts(
        resolved_outputs,
        context="raw node cutover validation duplicate output contract",
    )

    resolved_inputs = []
    for contract in spec["inputs"]:
        locator = contract["name"] if spec["schema_version"] == 1 else contract["socket"]
        socket = _resolve_spec_socket(
            node,
            locator,
            schema_version=spec["schema_version"],
            direction="input",
            context="raw-node cutover validation",
        )
        resolved_inputs.append(socket)
        mode = contract.get("mode")
        incoming = _incoming_links_to(group, node, socket)
        if mode == INPUT_LITERAL:
            expected = contract.get("default")
            actual = _normalize_socket_default(socket.default_value, "raw-node cutover input")
            if not _normalized_equal(actual, expected):
                raise RuntimeError("raw node cutover validation literal default mismatch")
            if incoming:
                raise RuntimeError("raw node cutover validation expected no links for literal input")
        elif mode == INPUT_SINGLE_LINK:
            if len(incoming) != 1:
                raise RuntimeError("raw node cutover validation expected one link for input")
        elif mode == INPUT_MULTI_LINK:
            _require_multi_input(socket, "raw-node cutover validation", getattr(socket, "identifier", "<input>"))
            if len(incoming) != int(contract.get("links", -1)):
                raise RuntimeError("raw node cutover validation multi-link count mismatch for input")
        else:
            raise RuntimeError(f"raw node cutover validation unknown input mode {mode!r}")

    _ensure_unique_resolved_contracts(
        resolved_inputs,
        context="raw node cutover validation duplicate input contract",
    )


