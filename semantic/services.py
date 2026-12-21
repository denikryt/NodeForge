"""Structural service contracts consumed by semantic analysis."""

from __future__ import annotations

from typing import Iterable, Mapping, Protocol

from ..core.extension_contracts import ExtensionCallableId, ExtensionCallableSpec, ExtensionTypeId, TypeSpec
from ..core.extension_values import NominalTypeRegistry
from ..core.nf_types import NFType


class ExtensionRegistryView(NominalTypeRegistry, Protocol):
    """Borrow normalized extension contracts and semantic invocation services."""

    def callable_specs(self, callable_id: ExtensionCallableId) -> tuple[ExtensionCallableSpec, ...]:
        """Return the ordered alternatives of a callable family."""
        ...

    def contains(self, callable_id: ExtensionCallableId) -> bool:
        """Report whether a callable identity belongs to this registry."""
        ...

    def owner_fingerprint(self, owner_key: tuple[str, ...]) -> str:
        """Return the admitted owner's code fingerprint."""
        ...

    def most_specific_common_nominal_base(self, type_ids: Iterable[ExtensionTypeId]) -> ExtensionTypeId:
        """Resolve the unique most-specific common nominal base."""
        ...

    def invoke_result_resolver(
        self, callable_id: ExtensionCallableId, arguments: Mapping[str, object], *, overload_index: int | None = None,
    ) -> NFType | tuple[tuple[str, NFType], ...]:
        """Resolve the call-local executable result schema."""
        ...

    def semantic_return_type(self, callable_id: ExtensionCallableId) -> TypeSpec | None:
        """Return the optional semantic implementation return contract."""
        ...

    def invoke_semantic(self, callable_id: ExtensionCallableId, *args: object, **kwargs: object) -> object:
        """Invoke the registered semantic implementation."""
        ...

    def has_implementation(self, callable_id: ExtensionCallableId) -> bool:
        """Report whether a physical implementation is declared."""
        ...
