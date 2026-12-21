"""Immutable inputs of one semantic body lowering attempt."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping, TYPE_CHECKING

from ...core.compiler_identities import BindingId, InputDeclarationId, InterfaceInputOrigin
from ...core.errors import InternalCompilerError
from ..call_resolution import CallableEnvironment
from ..compile_time import CompileTimeSnapshot
from ..residualization import CompileTimeEffect
from ..runtime_bindings import RuntimeBindingSymbol
from ..runtime_capabilities import RuntimeRole
from ..source_callables import LocalReturnShape

if TYPE_CHECKING:
    from ...extensions.registry import ExtensionRegistry
    from ..source_callable_session import SourceCallableSession


@dataclass(frozen=True, slots=True, kw_only=True)
class BodyOwner:
    """Identify the logical and physical owners of the body."""

    owner_scope: str
    declaration_owner: str | None = None
    physical_owner_scope: str | None = None
    source_definition_owner: str | None = None
    root_source: str | None = None
    helper_namespace: str = "Group"


@dataclass(frozen=True, slots=True, kw_only=True)
class BodyEntryState:
    """Detach entry maps and validate binding and provenance identities."""

    runtime_bindings: Mapping[str, RuntimeBindingSymbol]
    compile_time: CompileTimeSnapshot
    reserved_name_labels: Mapping[str, str]
    interface_input_origins: Mapping[BindingId, InterfaceInputOrigin] = field(default_factory=dict)
    lexical_owned_names: frozenset[str] = frozenset()
    lexical_callable_aliases: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        """Check entry-local invariants before lowering begins."""
        bindings = dict(self.runtime_bindings)
        local_ids = [symbol.binding_id.local_id for symbol in bindings.values()]
        if len(local_ids) != len(set(local_ids)):
            raise InternalCompilerError("Internal error: duplicate body-entry BindingId")
        origins = dict(self.interface_input_origins)
        binding_ids = {symbol.binding_id for symbol in bindings.values()}
        if any(binding_id not in binding_ids for binding_id in origins):
            raise InternalCompilerError("Internal error: interface-input provenance references a non-entry binding")
        if not all(isinstance(origin, (BindingId, InputDeclarationId)) for origin in origins.values()):
            raise TypeError("interface-input provenance must use InterfaceInputOrigin identities")
        if not isinstance(self.compile_time, CompileTimeSnapshot):
            raise TypeError("initial_compile_time must be a CompileTimeSnapshot")
        object.__setattr__(self, "runtime_bindings", MappingProxyType(bindings))
        object.__setattr__(self, "reserved_name_labels", MappingProxyType(dict(self.reserved_name_labels)))
        object.__setattr__(self, "interface_input_origins", MappingProxyType(origins))
        object.__setattr__(self, "lexical_owned_names", frozenset(self.lexical_owned_names))
        object.__setattr__(self, "lexical_callable_aliases", frozenset(self.lexical_callable_aliases))


@dataclass(frozen=True, slots=True, kw_only=True)
class CompileTimeEffects:
    """Source-aligned and trailing erased compile-time actions."""

    before: tuple[tuple[CompileTimeEffect, ...], ...] = ()
    trailing: tuple[CompileTimeEffect, ...] = ()

    def __post_init__(self) -> None:
        """Detach the effect sequences from caller-owned containers."""
        object.__setattr__(self, "before", tuple(tuple(items) for items in self.before))
        object.__setattr__(self, "trailing", tuple(self.trailing))


@dataclass(frozen=True, slots=True, kw_only=True)
class BodyServices:
    """Borrow the existing callable environment and preparation services."""

    callable_environment: CallableEnvironment
    source_callable_session: SourceCallableSession | None = None
    extension_registry: ExtensionRegistry | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class BodyMode:
    """Select the existing root, nested and terminal-return lowering policy."""

    geometry_mode: bool = False
    allow_root_input: bool = False
    allow_root_output: bool = False
    runtime_role: RuntimeRole | None = None
    terminal_return_shape: LocalReturnShape | None = None
