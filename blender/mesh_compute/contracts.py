"""Validated Mesh Compute payload shared by runtime and physical transports."""

from __future__ import annotations

from dataclasses import dataclass

from ...mesh_compute import MeshInputs, MeshComputeResult


@dataclass(frozen=True)
class EvaluatedMeshCompute:
    """A validated result ready for a transport to publish into a fresh Blender ID."""

    inputs: MeshInputs
    result: MeshComputeResult
