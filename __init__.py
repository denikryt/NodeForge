"""NodeForge Blender addon package."""

from .core.version import NODEFORGE_VERSION

bl_info = {
    "name": "NodeForge",
    "author": "nachitima",
    "version": NODEFORGE_VERSION,
    "blender": (5, 2, 0),
    "location": "Text Editor > Compile Script; Geometry Nodes Editor > Sidebar > NodeForge",
    "description": "Compile a Python-like DSL into Geometry Nodes node groups. Catalog library: reusable functions, bundled examples, and user-owned local DSL scripts.",
    "category": "Node",
}

from .mesh_compute import mesh_compute
from .core.evaluation_modes import EvaluationMode
from .extension_semantic_api import RuntimeRef
from .extension_result_api import DynamicResults
from .extension_annotations import (
    Bool, Bundle, Color, Float, Geometry, Int, Material, Object, Rotation, String, Vector,
)



def register() -> None:
    """Register the NodeForge Blender add-on.

    The UI module imports bpy, so import it lazily to keep pure NodeForge
    submodules importable under ordinary CPython.
    """
    from .ui import register as _register

    return _register()


def unregister() -> None:
    """Unregister the NodeForge Blender add-on."""
    from .ui import unregister as _unregister

    return _unregister()


__all__ = [
    "bl_info", "register", "unregister", "mesh_compute", "EvaluationMode", "RuntimeRef",
    "Float", "Int", "Bool", "Vector", "Geometry", "Material",
    "Object", "String", "Bundle", "Rotation", "Color",
]
