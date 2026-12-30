"""Blender-independent physical build request for prepared NodeForge groups."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import TYPE_CHECKING, Mapping, MutableMapping, TypeAlias, Protocol, Callable

from ..core.compiler_identities import FunctionId

if TYPE_CHECKING:
    from ..semantic.function_instances import FunctionCompilationTrace
    from ..semantic.source_callable_session import SourceCallableSession
    from bpy.types import NodeTree, Object
    from .group_backend import BlenderGroupBuildTransaction
    from .generated_resources import GeneratedResourceTransaction

FunctionGroupCacheKey: TypeAlias = tuple[str, FunctionId, str] | tuple[str, FunctionId] | tuple[str, str]
FunctionGroupCache: TypeAlias = MutableMapping[FunctionGroupCacheKey, "NodeTree"]

from ..semantic.group import SemanticGroupCompilation


class GroupPublicationBackend(Protocol):
    """Expose the two physical publication operations borrowed by materializers."""

    def create_or_update(
        self,
        request: BlenderGroupBuildRequest,
        *,
        finalize_before_commit: Callable[[NodeTree], None] | None = None,
    ) -> NodeTree:
        """Publish one prepared source group in its existing transaction."""
        ...

    def publish_candidate(
        self,
        *,
        name: str,
        existing_group: NodeTree | None,
        build_tx: BlenderGroupBuildTransaction,
        populate: Callable[[NodeTree, GeneratedResourceTransaction], object],
        preserve_if_equivalent: bool = False,
        outermost: bool = False,
        finalize_before_commit: Callable[[NodeTree], None] | None = None,
    ) -> NodeTree:
        """Publish one callback-populated candidate through the same lifecycle."""
        ...


@dataclass(frozen=True)
class BlenderGroupBuildRequest:
    """Carry one prepared group plus the physical state needed for publication."""

    prepared_compilation: SemanticGroupCompilation
    name: str
    existing_group: NodeTree | None = None
    helper_namespace: str | None = None
    function_group_cache: FunctionGroupCache | None = None
    function_group_transaction: BlenderGroupBuildTransaction | None = None
    function_compilation_trace: FunctionCompilationTrace | None = None
    function_compilation_inputs: Mapping[str, object] | None = None
    function_instance_key: str | None = None
    source_callable_session: SourceCallableSession | None = None
    preserve_if_equivalent: bool = False
    mesh_compute_modifier_target: Object | None = None
    mesh_compute_replaced_group: NodeTree | None = None

    def __post_init__(self) -> None:
        """Freeze detached mapping data and validate the prepared artifact boundary."""
        if not isinstance(self.prepared_compilation, SemanticGroupCompilation):
            raise TypeError("prepared_compilation must be SemanticGroupCompilation")
        if not isinstance(self.name, str) or not self.name:
            raise ValueError("name must be a non-empty string")
        if self.helper_namespace is not None and not isinstance(self.helper_namespace, str):
            raise TypeError("helper_namespace must be a string or None")
        if self.function_compilation_inputs is not None:
            object.__setattr__(
                self,
                "function_compilation_inputs",
                MappingProxyType(dict(self.function_compilation_inputs)),
            )
        if self.function_instance_key is not None and not isinstance(self.function_instance_key, str):
            raise TypeError("function_instance_key must be a string or None")
        if not isinstance(self.preserve_if_equivalent, bool):
            raise TypeError("preserve_if_equivalent must be bool")
        if (self.mesh_compute_replaced_group is not None and
                (self.existing_group is not None or self.mesh_compute_modifier_target is None)):
            raise ValueError("Fresh Mesh Compute replacement requires an exclusive modifier target")


__all__ = ["BlenderGroupBuildRequest"]
