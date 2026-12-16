"""Native typed Bundle realization for detached source class contracts."""
from ..errors import CompileError
from ..nf_types import NFType
from ..semantic.class_types import class_type_marker, physical_type
from .nodes import _new_node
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


def _signature(group, node_type, layout, x, y):
    """Create the exact ordered native signature, including the Type marker."""
    rows = (("Type", "STRING"), *((item.name, _CLASS_BUNDLE_ITEM_TYPES[physical_type(item.typ)]) for item in layout.fields))
    node = _new_node(group, node_type, x, y)
    try:
        for name, typ in rows:
            item = node.bundle_items.new(typ, name)
            item.structure_type = "AUTO"
        node.define_signature = True
        if tuple((item.name, item.socket_type) for item in node.bundle_items) != rows:
            raise CompileError("Blender changed the declared class Bundle signature")
        sockets = node.inputs if node_type == "NodeCombineBundle" else node.outputs
        if tuple(sockets[index].name for index in range(len(rows))) != tuple(name for name, _ in rows):
            raise CompileError("Blender changed the declared class socket names")
    except (RuntimeError, ValueError, KeyError, TypeError) as exc:
        raise CompileError(f"Could not define {layout.typ.name} Bundle signature: {exc}") from exc
    return node


def construct_class(group, layout, operands, x, y):
    """Create exactly one Combine Bundle for a constructor occurrence."""
    node = _signature(group, "NodeCombineBundle", layout, x, y)
    deliver_input(group, node.inputs[0], DeferredConstant(NFType.STRING, class_type_marker(layout.typ)),
                  context=f"{layout.typ.name}.Type")
    for index, (field, operand) in enumerate(zip(layout.fields, operands), 1):
        deliver_input(group, node.inputs[index], operand, context=f"{layout.typ.name}.{field.name}")
    return make_value(node.outputs["Bundle"], layout.typ)


def read_class_field(group, layout, value, name, cache, x, y):
    """Separate a physical Bundle once per socket and class in its receiving tree."""
    if not isinstance(value, Value) or value.typ != layout.typ:
        raise CompileError("Invalid class field receiver")
    key = (value.socket.as_pointer(), layout.typ)
    projections = cache.get(key)
    if projections is None:
        node = _signature(group, "NodeSeparateBundle", layout, x, y)
        deliver_input(group, node.inputs["Bundle"], value, context=f"{layout.typ.name} Bundle")
        projections = {field.name: node.outputs[index]
                       for index, field in enumerate(layout.fields, 1)}
        cache[key] = projections
    typ = next(field.typ for field in layout.fields if field.name == name)
    return make_value(projections[name], typ)


def store_class_field(group, operation, value, item, x, y):
    """Create a Store Bundle Item using the declared leaf type and exact path."""
    node = _new_node(group, "NodeStoreBundleItem", x, y)
    try:
        node.socket_type = _CLASS_BUNDLE_ITEM_TYPES[physical_type(operation.leaf_type)]
        node.structure_type = "AUTO"
    except (RuntimeError, ValueError, KeyError, TypeError) as exc:
        raise CompileError(f"Failed to configure class field store: {exc}") from exc
    deliver_input(group, node.inputs["Bundle"], value, context="class field store Bundle")
    deliver_input(group, node.inputs["Path"], DeferredConstant(NFType.STRING, "/".join(operation.path)),
                  context="class field store path")
    deliver_input(group, node.inputs["Item"], item, context="class field store value")
    return make_value(node.outputs["Bundle"], operation.result.typ)
