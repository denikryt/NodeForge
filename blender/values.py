"""Typed Blender backend value carriers used during IR lowering."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeAlias

if TYPE_CHECKING:
    from bpy.types import NodeSocket, NodeTree

InputIntentKey: TypeAlias = tuple[int, str, str, int | None]
InputIntents: TypeAlias = dict[InputIntentKey, str]

from ..semantic.constants import TYPE_OBJECT
from ..core.nf_types import NFType
from ..core.class_types import ClassType, RuntimeType


class Value:
    """Typed reference to a Blender node socket produced by backend lowering."""

    def __init__(self, socket: NodeSocket | None, typ: RuntimeType) -> None:
        """Store the Blender socket and canonical NodeForge semantic type."""
        if not isinstance(typ, RuntimeType):
            raise TypeError("typ must be an NFType")
        if isinstance(typ, ClassType) and socket is None:
            raise TypeError("Class value requires a physical Bundle socket")
        self.socket = socket
        self.typ = typ


class ObjectValue(Value):
    """Object backend value with a cache for one explicit Object Info realization."""

    def __init__(self, socket: NodeSocket | None) -> None:
        """Initialize one Object socket and empty physical Object Info cache."""
        super().__init__(socket, TYPE_OBJECT)
        self._object_info_outputs: dict[str, Value] | None = None
        self._object_info_cache_config: tuple[str, bool] | None = None


def make_value(socket: NodeSocket | None, typ: RuntimeType) -> Value:
    """Wrap a Blender socket with the specialized backend carrier for *typ*."""
    if typ == TYPE_OBJECT:
        return ObjectValue(socket)
    return Value(socket, typ)


__all__ = ["Value", "ObjectValue", "make_value"]


from dataclasses import dataclass

from ..core.errors import CompileError
from ..core.value_defaults import canonicalize_group_input_default


@dataclass(frozen=True)
class ConstantPayload:
    """Canonical detached scalar/composite data suitable for a physical socket default."""

    typ: NFType
    value: object

    def __post_init__(self) -> None:
        """Normalize a valid typed constant without retaining Blender RNA objects."""
        if not isinstance(self.typ, NFType):
            raise TypeError("ConstantPayload.typ must be NFType")
        canonical = canonicalize_group_input_default(self.typ, self.value)
        object.__setattr__(self, "value", canonical)


class DeferredConstant:
    """Attempt-local typed constant, materialized only at a physical socket boundary.

    The identity of this carrier is significant: aliases keep this object and
    share its single producer once the value is physically required.
    """

    __slots__ = ("payload", "_owner_group", "_materialized", "_shared_runtime")

    def __init__(self, typ: NFType, value: object) -> None:
        """Create one canonical value without mutating any Blender node tree."""
        self.payload = ConstantPayload(typ, value)
        self._owner_group: NodeTree | None = None
        self._materialized: Value | None = None
        self._shared_runtime = False

    def share_runtime_consumers(self) -> None:
        """Use one physical producer for non-literal consumers of a shared inline value.

        Literal-only sockets may still consume the original constant directly.
        """
        self._shared_runtime = True

    @property
    def typ(self) -> NFType:
        """Return the original semantic type even after physical materialization."""
        return self.payload.typ

    @property
    def value(self) -> object:
        """Return immutable canonical constant data."""
        return self.payload.value

    def bind_group(self, group: NodeTree) -> None:
        """Pin this invocation-scoped carrier to its first physical Blender owner."""
        if self._owner_group is None:
            self._owner_group = group
        elif self._owner_group is not group:
            raise CompileError("Deferred constant cannot cross physical node-tree boundaries")


class AbsentOperand:
    """Typed omission owned by one physical lowering attempt and binding."""

    def __init__(self, typ: NFType, group: NodeTree, input_intents: InputIntents) -> None:
        """Keep type and tree-local intent without creating any producer."""
        if not isinstance(typ, NFType):
            raise TypeError("AbsentOperand.typ must be NFType")
        self.typ = typ
        self.group = group
        self.input_intents = input_intents
        self._object_info_outputs: dict[str, Value] | None = None
        self._object_info_cache_config: tuple[str, bool] | None = None

    def bind_group(self, group: NodeTree) -> None:
        """Reject transport across physical trees."""
        if group is not self.group:
            raise CompileError("Absent operand cannot cross physical node-tree boundaries")

    def copy(self, typ: NFType | None = None) -> AbsentOperand:
        """Start an independent binding (and Object Info cache) in the same tree."""
        return AbsentOperand(self.typ if typ is None else typ, self.group, self.input_intents)


BackendOperand = Value | DeferredConstant | AbsentOperand

__all__ += ["ConstantPayload", "DeferredConstant", "AbsentOperand", "BackendOperand"]
