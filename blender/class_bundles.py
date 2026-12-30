"""Native typed Bundle realization for detached source class contracts."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, MutableMapping, Sequence, cast

if TYPE_CHECKING:
    from bpy.stub_internal.rna_enums import NodeSocketDataTypeItems
    from bpy.types import NodeTree, Node, NodeSocket, NodeCombineBundle, NodeSeparateBundle, NodeStoreBundleItem
from .socket_types import node_inputs, node_outputs
from ..core.class_types import ClassLayout, ClassType
from ..semantic.ir import IRClassStore
from .values import BackendOperand
from ..core.errors import CompileError
from ..core.nf_types import NFType
from ..core.class_types import physical_type
from .constant_nodes import _new_node
from .input_delivery import deliver_input
from .values import make_value, DeferredConstant, Value


_CLASS_BUNDLE_ITEM_TYPES = {
    NFType.FLOAT: "FLOAT",
    NFType.INT: "INT",
    NFType.BOOL: "BOOLEAN",
    NFType.VECTOR: "VECTOR",
    NFType.COLOR: "RGBA",
    NFType.GEOMETRY: "GEOMETRY",
    NFType.MATERIAL: "MATERIAL",
    NFType.OBJECT: "OBJECT",
    NFType.STRING: "STRING",
    NFType.ROTATION: "ROTATION",
    NFType.BUNDLE: "BUNDLE",
}


def _signature(
    group: NodeTree,
    node_type: Literal["NodeCombineBundle", "NodeSeparateBundle"],
    layout: ClassLayout,
    x: float,
    y: float,
) -> NodeCombineBundle | NodeSeparateBundle:
    """Create the exact ordered native signature, including the Type marker."""
    rows = (("Type", "STRING"), *((item.name, _CLASS_BUNDLE_ITEM_TYPES[physical_type(item.typ)]) for item in layout.fields))
    node = cast("NodeCombineBundle | NodeSeparateBundle", _new_node(group, node_type, x, y))
    try:
        for name, typ in rows:
            item = node.bundle_items.new(cast("NodeSocketDataTypeItems", typ), name)
            item.structure_type = "AUTO"
        node.define_signature = True
        if tuple((item.name, item.socket_type) for item in node.bundle_items) != rows:
            raise CompileError("Blender changed the declared class Bundle signature")
        sockets = node_inputs(node) if node_type == "NodeCombineBundle" else node_outputs(node)
        if tuple(sockets[index].name for index in range(len(rows))) != tuple(name for name, _ in rows):
            raise CompileError("Blender changed the declared class socket names")
    except (RuntimeError, ValueError, KeyError, TypeError) as exc:
        raise CompileError(f"Could not define {layout.typ.name} Bundle signature: {exc}") from exc
    return node


def construct_class(
    group: NodeTree, layout: ClassLayout, operands: Sequence[BackendOperand], x: float, y: float
) -> Value:
    """Create exactly one Combine Bundle for a constructor occurrence."""
    node = _signature(group, "NodeCombineBundle", layout, x, y)
    deliver_input(group, node_inputs(node)[0], DeferredConstant(NFType.STRING, layout.type_marker),
                  context=f"{layout.typ.name}.Type")
    for index, (field, operand) in enumerate(zip(layout.fields, operands), 1):
        deliver_input(group, node_inputs(node)[index], operand, context=f"{layout.typ.name}.{field.name}")
    return make_value(node_outputs(node)["Bundle"], layout.typ)


def read_class_field(
    group: NodeTree,
    layout: ClassLayout,
    value: BackendOperand,
    name: str,
    cache: MutableMapping[tuple[int, ClassType], dict[str, NodeSocket]],
    x: float,
    y: float,
) -> Value:
    """Separate a physical Bundle once per socket and class in its receiving tree."""
    if not isinstance(value, Value) or value.typ != layout.typ:
        raise CompileError("Invalid class field receiver")
    key = (cast("NodeSocket", value.socket).as_pointer(), layout.typ)
    projections = cache.get(key)
    if projections is None:
        node = _signature(group, "NodeSeparateBundle", layout, x, y)
        deliver_input(group, node_inputs(node)["Bundle"], value, context=f"{layout.typ.name} Bundle")
        projections = {field.name: node_outputs(node)[index]
                       for index, field in enumerate(layout.fields, 1)}
        cache[key] = projections
    typ = next(field.typ for field in layout.fields if field.name == name)
    return make_value(projections[name], typ)


def store_class_field(
    group: NodeTree, operation: IRClassStore, value: BackendOperand, item: BackendOperand, x: float, y: float
) -> Value:
    """Create a Store Bundle Item using the declared leaf type and exact path."""
    node = cast("NodeStoreBundleItem", _new_node(group, "NodeStoreBundleItem", x, y))
    try:
        node.socket_type = cast("NodeSocketDataTypeItems", _CLASS_BUNDLE_ITEM_TYPES[physical_type(operation.leaf_type)])
        node.structure_type = "AUTO"
    except (RuntimeError, ValueError, KeyError, TypeError) as exc:
        raise CompileError(f"Failed to configure class field store: {exc}") from exc
    deliver_input(group, node_inputs(node)["Bundle"], value, context="class field store Bundle")
    deliver_input(group, node_inputs(node)["Path"], DeferredConstant(NFType.STRING, "/".join(operation.path)),
                  context="class field store path")
    deliver_input(group, node_inputs(node)["Item"], item, context="class field store value")
    return make_value(node_outputs(node)["Bundle"], operation.result.typ)
