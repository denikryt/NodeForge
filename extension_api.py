"""Public physical extension API backed by the Blender context owner."""

from __future__ import annotations

# Retain the names exposed by the original module alongside its declared API.
from .blender.extension_context import (
    ExtensionBackendContext,
    ExtensionBackendValue,
    TYPE_CHECKING,
    dataclass,
    validate_runtime_value_socket,
)
from .core.nf_types import NFType

__all__ = ["ExtensionBackendContext", "ExtensionBackendValue", "NFType"]
