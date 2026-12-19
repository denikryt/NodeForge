"""Blender UI package; lifecycle entry points are imported lazily by the add-on."""

from .registration import register, unregister

__all__ = ["register", "unregister"]
