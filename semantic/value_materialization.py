"""Backend-independent realization decisions for conditionally physical values.

Both prepared graph ownership and Blender lowering use these decisions. They
operate on typed IR slots and the caller's deferred/physical operand state,
without evaluating source expressions or allocating nodes.
"""

from ..core.nf_types import NFType
from .ir import IRCall, IRCallableKind, IRVectorLiteral


def vector_components_are_deferred(operation, operand_is_deferred):
    """Return whether every normalized vector component can remain constant."""
    for mode, payload in dict(operation.options)["components"]:
        if mode == "const":
            if type(payload) not in {int, float}:
                return False
        elif mode == "runtime":
            operand = operation.arguments[payload].value
            if operand.typ not in {NFType.FLOAT, NFType.INT} or not operand_is_deferred(payload):
                return False
        else:
            return False
    return True


def named_vector_requires_output(program):
    """Recognize a deferred named Vector construction that has physical identity."""
    return program.result.typ is NFType.VECTOR and any(
        isinstance(op, IRVectorLiteral)
        or (isinstance(op, IRCall) and op.target.kind is IRCallableKind.BUILTIN
            and op.target.name == "vector")
        for op in program.operations
    )


def join_is_identity(operand_count):
    """A single Geometry operand is returned unchanged; zero or many build nodes."""
    return operand_count == 1
