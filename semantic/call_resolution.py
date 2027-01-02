"""Pure callable-name resolution records for NodeForge semantic analysis."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum, auto
from types import MappingProxyType
from typing import Mapping, TYPE_CHECKING, cast

from ..core.compiler_identities import (
    FunctionId,
    SourceDefinitionRef,
    library_function_id,
    library_function_id_for_record,
)
from ..core.source_catalog import LibraryEntryRecord, ambiguous_callable_error
from ..core.errors import CompileError
from .group_context import GROUP_CONTEXT_SPECS, GroupContextSlot
from ..core.extension_contracts import (
    ExtensionCallableId,
    TypeSpec,
    validate_extension_argument_positions,
    validate_structured_static_positions,
)
from ..core.nf_types import NFType
from ..core.class_types import ClassType, RuntimeType
from .ir import IRFunctionMaterialization, IRExtensionMaterialization

from .source_bindings import (
    SourceDefinitionBinding, LocalDirectoryNamespaceBinding, SourceModuleNamespaceBinding,
    LibraryBinding, PackageNamespaceBinding,
)
from ..core.local_index import LocalDirectoryCandidate

if TYPE_CHECKING:
    from .source_environment import PackageCallableExport


class CallableKind(Enum):
    """Identify the compiler-owned category selected for one source call."""

    BUILTIN = auto()
    LOCAL_FUNCTION = auto()
    LIBRARY = auto()
    MODULE_DEFINITION = auto()
    EXTENSION = auto()
    TOP_LEVEL_ONLY = auto()
    OBJECT_INFO = auto()


@dataclass(frozen=True)
class ResolvedCallable:
    """Describe one selected callable without backend implementation objects."""

    kind: CallableKind
    source_name: str
    target: object | None = None
    library_function_id: FunctionId | None = None

    def __post_init__(self) -> None:
        """Validate category-specific immutable identity fields."""
        if not isinstance(self.kind, CallableKind):
            raise TypeError("kind must be a CallableKind")
        if not isinstance(self.source_name, str) or not self.source_name:
            raise ValueError("source_name must be a non-empty string")
        if self.kind is CallableKind.LIBRARY:
            if self.target is None or not isinstance(self.library_function_id, FunctionId):
                raise ValueError("library call resolution requires binding and FunctionId")
        elif self.kind is CallableKind.MODULE_DEFINITION:
            if not isinstance(self.target, SourceDefinitionBinding) or self.library_function_id is not None:
                raise TypeError("module source call requires an exact SourceDefinitionBinding")
        elif self.kind is CallableKind.EXTENSION:
            if not isinstance(self.target, ExtensionCallableId):
                raise TypeError("extension call resolution requires ExtensionCallableId target")
            if self.library_function_id is not None:
                raise ValueError("extension call resolution cannot carry library_function_id")
        elif self.library_function_id is not None:
            raise ValueError("only library call resolution may carry library_function_id")


@dataclass(frozen=True)
class CallableEnvironment:
    """Immutable namespace snapshot used to resolve simple expression calls."""

    callable_builtins: frozenset[str]
    local_functions: Mapping[str, object]
    imported_functions: Mapping[str, LibraryBinding | SourceDefinitionBinding]
    package_namespaces: Mapping[str, PackageNamespaceBinding] = field(default_factory=dict)
    local_namespaces: Mapping[str, LocalDirectoryNamespaceBinding | SourceModuleNamespaceBinding] = field(default_factory=dict)
    local_definition_refs: Mapping[str, SourceDefinitionRef] = field(default_factory=dict)

    class_types: Mapping[str, ClassType] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Defensively freeze all name collections for one analysis invocation."""
        object.__setattr__(self, "callable_builtins", frozenset(self.callable_builtins))
        object.__setattr__(self, "local_functions", MappingProxyType(dict(self.local_functions)))
        object.__setattr__(self, "imported_functions", MappingProxyType(dict(self.imported_functions)))
        object.__setattr__(self, "class_types", MappingProxyType(dict(self.class_types)))
        refs = dict(self.local_definition_refs)
        if not set(refs).issubset(self.local_functions) or any(
            not isinstance(ref, SourceDefinitionRef) or getattr(self.local_functions[name], "name", None) != ref.name
            for name, ref in refs.items()
        ):
            raise TypeError("local_definition_refs must identify registered source definitions")
        object.__setattr__(self, "local_definition_refs", MappingProxyType(refs))
        package_namespaces = dict(self.package_namespaces)
        for alias, binding in package_namespaces.items():
            if not isinstance(alias, str) or not alias or getattr(binding, "source_name", None) != alias:
                raise TypeError("package_namespaces must map source aliases to package bindings")
        object.__setattr__(self, "package_namespaces", MappingProxyType(package_namespaces))
        local_namespaces = dict(self.local_namespaces)
        for alias, binding in local_namespaces.items():
            if not isinstance(binding, (LocalDirectoryNamespaceBinding, SourceModuleNamespaceBinding)) or binding.source_name != alias:
                raise TypeError("local_namespaces must map aliases to Local directory bindings")
        object.__setattr__(self, "local_namespaces", MappingProxyType(local_namespaces))


@dataclass(frozen=True)
class AnalyzedCallOperand:
    """Describe one normalized runtime operand without retaining its AST node."""

    parameter_name: str | None
    typ: RuntimeType
    parameter_index: int | None = None
    # Indexed slot of either a variadic parameter or a declared container.
    variadic_index: int | None = None

    def __post_init__(self) -> None:
        """Require canonical runtime type identity and optional source-call position."""
        if self.parameter_name is not None and not isinstance(self.parameter_name, str):
            raise TypeError("parameter_name must be a string or None")
        if not isinstance(self.typ, RuntimeType):
            raise TypeError("typ must be an NFType or ClassType")
        if self.parameter_index is not None and (
            not isinstance(self.parameter_index, int)
            or isinstance(self.parameter_index, bool)
            or self.parameter_index < 0
        ):
            raise ValueError("parameter_index must be None or a non-negative integer")
        if self.variadic_index is not None and (
            not isinstance(self.variadic_index, int)
            or isinstance(self.variadic_index, bool)
            or self.variadic_index < 0
        ):
            raise ValueError("variadic_index must be None or a non-negative integer")


@dataclass(frozen=True)
class AnalyzedStaticCallOperand:
    """Describe one detached source-call argument selected for static socket materialization."""

    parameter_index: int
    value: object
    variadic_index: int | None = None
    static_type: NFType | None = None

    def __post_init__(self) -> None:
        """Require one non-negative callable input position."""
        if (
            not isinstance(self.parameter_index, int)
            or isinstance(self.parameter_index, bool)
            or self.parameter_index < 0
        ):
            raise ValueError("parameter_index must be a non-negative integer")
        if self.variadic_index is not None and (
            not isinstance(self.variadic_index, int)
            or isinstance(self.variadic_index, bool)
            or self.variadic_index < 0
        ):
            raise ValueError("variadic_index must be None or a non-negative integer")


@dataclass(frozen=True)
class RuntimeCallResult:
    """Describe one ordinary runtime result of a normalized call."""

    typ: RuntimeType

    def __post_init__(self) -> None:
        """Require canonical runtime type identity."""
        if not isinstance(self.typ, RuntimeType):
            raise TypeError("typ must be an NFType or ClassType")


@dataclass(frozen=True)
class TupleCallResult:
    """Describe one fixed structural tuple returned by a normalized call."""

    types: tuple[RuntimeType, ...]

    def __post_init__(self) -> None:
        """Require at least one canonically typed member."""
        object.__setattr__(self, "types", tuple(self.types))
        if not self.types or not all(isinstance(typ, RuntimeType) for typ in self.types):
            raise TypeError("tuple call results require one or more runtime types")


@dataclass(frozen=True)
class ProjectedCallResult:
    """Describe a physical multi-result call with one source-visible projection."""

    types: tuple[NFType, ...]
    exposed_index: int
    context_writes: tuple[tuple[GroupContextSlot, int], ...] = ()

    def __post_init__(self) -> None:
        """Validate projected result indices and contextual result types."""
        object.__setattr__(self, "types", tuple(self.types))
        object.__setattr__(self, "context_writes", tuple(self.context_writes))
        if not self.types or not all(isinstance(typ, NFType) for typ in self.types):
            raise TypeError("projected call results require one or more NFType members")
        if not isinstance(self.exposed_index, int) or isinstance(self.exposed_index, bool):
            raise TypeError("exposed_index must be an integer")
        if not 0 <= self.exposed_index < len(self.types):
            raise ValueError("exposed_index is out of range")
        slots = []
        for item in self.context_writes:
            if not isinstance(item, tuple) or len(item) != 2:
                raise TypeError("context_writes must contain (GroupContextSlot, result_index) pairs")
            slot, result_index = item
            if not isinstance(slot, GroupContextSlot):
                raise TypeError("context write slot must be a GroupContextSlot")
            if not isinstance(result_index, int) or isinstance(result_index, bool) or not 0 <= result_index < len(self.types):
                raise ValueError("context write result index is out of range")
            if self.types[result_index] is not GROUP_CONTEXT_SPECS[slot].typ:
                raise TypeError("context write result type does not match slot type")
            slots.append(slot)
        if len(slots) != len(set(slots)):
            raise ValueError("one context slot may be written at most once per projected call")


@dataclass(frozen=True)
class ContextReadCallResult:
    """Describe a source call that reads one compiler-owned group-context slot."""

    slot: GroupContextSlot
    typ: NFType

    def __post_init__(self) -> None:
        """Require the result type to match the contextual slot contract."""
        if not isinstance(self.slot, GroupContextSlot):
            raise TypeError("slot must be a GroupContextSlot")
        if not isinstance(self.typ, NFType):
            raise TypeError("typ must be an NFType")
        if self.typ is not GROUP_CONTEXT_SPECS[self.slot].typ:
            raise TypeError("context read type does not match slot type")


@dataclass(frozen=True)
class NamedOutputsCallResult:
    """Describe structural named results in declared source order."""

    items: tuple[tuple[str, RuntimeType], ...]

    def __post_init__(self) -> None:
        """Require one or more unique named typed outputs."""
        object.__setattr__(self, "items", tuple(self.items))
        names = [name for name, _ in self.items]
        if not self.items or len(names) != len(set(names)):
            raise ValueError("named outputs require one or more unique names")
        if any(not isinstance(name, str) or not name for name in names):
            raise ValueError("named output names must be non-empty strings")
        if any(not isinstance(typ, RuntimeType) for _, typ in self.items):
            raise TypeError("named output types must be runtime types")


CallResultSpec = RuntimeCallResult | TupleCallResult | NamedOutputsCallResult | ProjectedCallResult | ContextReadCallResult


@dataclass(frozen=True)
class AnalyzedCall:
    """AST-free normalized semantic meaning for one IR-capable call."""

    target: ResolvedCallable
    runtime_operands: tuple[AnalyzedCallOperand, ...]
    options: tuple[tuple[str, object], ...]
    result: CallResultSpec
    source_function_id: FunctionId | None = None
    materialization: IRFunctionMaterialization | None = None
    extension_materialization: IRExtensionMaterialization | None = None
    static_operands: tuple[AnalyzedStaticCallOperand, ...] = ()
    extension_overload_index: int | None = None
    extension_state_type: TypeSpec | None = None
    extension_state: object | None = None

    structured_arguments: tuple[tuple[int, tuple[str | int, ...]], ...] = ()
    receiver_path: tuple[str, ...] | None = None

    def __post_init__(self) -> None:
        """Freeze normalized fields and reject non-core call targets."""
        self._validate_analyzed_fields()
        if self.target.kind in {CallableKind.LOCAL_FUNCTION, CallableKind.LIBRARY, CallableKind.MODULE_DEFINITION}:
            self._validate_source_call()
        elif self.target.kind is CallableKind.EXTENSION:
            self._validate_extension_call()
        elif self.source_function_id is not None or self.materialization is not None or self.static_operands:
            raise ValueError("only source-backed or extension analyzed calls may carry static metadata")
        elif self.extension_state_type is not None or self.extension_state is not None:
            raise ValueError("only extension analyzed calls may carry extension semantic state")
        elif self.extension_overload_index is not None:
            raise ValueError("only extension analyzed calls may carry extension overload index")
        elif any(item.variadic_index is not None for item in self.runtime_operands):
            raise ValueError("only extension analyzed calls may carry variadic positions")
        if not isinstance(self.result, (RuntimeCallResult, TupleCallResult, NamedOutputsCallResult, ProjectedCallResult, ContextReadCallResult)):
            raise TypeError("result must be a call result specification")

    def _validate_analyzed_fields(self) -> None:
        """Validate early metadata, freeze operands and validate shared position fields."""
        if self.extension_materialization is not None and not isinstance(self.extension_materialization, IRExtensionMaterialization):
            raise TypeError("extension_materialization must be IRExtensionMaterialization")
        if self.structured_arguments and (self.target.kind is not CallableKind.EXTENSION
                or self.extension_state_type is not None or self.extension_overload_index is not None):
            raise ValueError("Structured arguments require a non-overloaded backend-only extension")
        if self.target.kind is not CallableKind.EXTENSION and self.extension_materialization is not None:
            raise ValueError("only extension calls can carry IRExtensionMaterialization")
        if not isinstance(self.target, ResolvedCallable):
            raise TypeError("target must be a ResolvedCallable")
        object.__setattr__(self, "runtime_operands", tuple(self.runtime_operands))
        object.__setattr__(self, "options", tuple(self.options))
        object.__setattr__(self, "static_operands", tuple(self.static_operands))
        if not all(isinstance(item, AnalyzedCallOperand) for item in self.runtime_operands):
            raise TypeError("runtime_operands must contain AnalyzedCallOperand records")
        if (self.target.kind in {CallableKind.BUILTIN, CallableKind.EXTENSION, CallableKind.TOP_LEVEL_ONLY}
                and any(isinstance(item.typ, ClassType) for item in self.runtime_operands)):
            raise CompileError("Class values cannot cross a built-in or extension boundary")
        if not all(isinstance(item, AnalyzedStaticCallOperand) for item in self.static_operands):
            raise TypeError("static_operands must contain AnalyzedStaticCallOperand records")
        validate_structured_static_positions(self.static_operands, self.structured_arguments)

    def _validate_source_call(self) -> None:
        """Validate canonical source identity and ordered fixed parameter positions."""
        if not isinstance(self.source_function_id, FunctionId):
            raise TypeError("source-backed analyzed call requires FunctionId")
        if self.materialization is not None and self.materialization.callee != self.source_function_id:
            raise ValueError("source-call materialization must target source_function_id")
        positions = [item.parameter_index for item in self.runtime_operands]
        if any(position is None for position in positions):
            raise ValueError("source-call runtime operands require parameter positions")
        if any(item.variadic_index is not None for item in (*self.runtime_operands, *self.static_operands)):
            raise ValueError("source-call operands cannot carry extension variadic positions")
        positions = [int(position) for position in positions] + [item.parameter_index for item in self.static_operands]
        if len(positions) != len(set(positions)):
            raise ValueError("source-call parameter positions must be unique")
        if self.extension_overload_index is not None:
            raise ValueError("source-backed analyzed calls cannot carry extension overload index")

    def _validate_extension_call(self) -> None:
        """Validate extension occurrence, overload and semantic-state transport rules."""
        if (self.extension_materialization is not None
                and self.extension_materialization.call_site is not None
                and self.extension_materialization.call_site.callee != self.target.target):
            raise ValueError("extension occurrence does not match target")
        if self.source_function_id is not None or self.materialization is not None:
            raise ValueError("extension analyzed calls cannot carry source-call identity")
        if self.extension_overload_index is not None and (
            not isinstance(self.extension_overload_index, int)
            or isinstance(self.extension_overload_index, bool)
            or self.extension_overload_index < 0
        ):
            raise ValueError("extension_overload_index must be None or a non-negative integer")
        if self.extension_state_type is None:
            if self.extension_state is not None:
                raise ValueError("extension_state requires extension_state_type")
            validate_extension_argument_positions(
                ((item.parameter_index, item.variadic_index)
                 for item in (*self.runtime_operands, *self.static_operands)), self.structured_arguments
            )
        else:
            if not isinstance(self.extension_state_type, TypeSpec):
                raise TypeError("extension_state_type must be TypeSpec")
            if self.extension_overload_index is not None:
                raise ValueError("semantic-state extension calls cannot be overloaded")
            if self.static_operands:
                raise ValueError("semantic-state extension calls cannot carry public static operands")
            if any(item.parameter_index is not None or item.variadic_index is not None for item in self.runtime_operands):
                raise ValueError("semantic-state dependency operands cannot carry public parameter positions")


@dataclass(frozen=True)
class _UnresolvedCallable:
    """Sentinel preserving established diagnostics after pure name resolution."""


UNRESOLVED = _UnresolvedCallable()


def _resolved_from_library_binding(source_name: str, binding) -> ResolvedCallable:
    """Build the existing canonical call target for one exact library binding."""
    if isinstance(binding, SourceDefinitionBinding):
        return ResolvedCallable(CallableKind.MODULE_DEFINITION, source_name, binding)
    extension_callable_id = getattr(binding, "extension_callable_id", None)
    if extension_callable_id is not None:
        return ResolvedCallable(CallableKind.EXTENSION, source_name, target=extension_callable_id)
    record = binding.record
    if getattr(record, "kind", None) == "runtime":
        raise CompileError(f"Python Mesh Compute requires an explicit from {record.namespace}... import in the root script")
    function_id = library_function_id_for_record(record)
    return ResolvedCallable(
        CallableKind.LIBRARY,
        source_name,
        target=binding,
        library_function_id=function_id,
    )


def _resolved_from_package_export(source_name: str, export) -> ResolvedCallable:
    """Convert one owner-qualified package export to the existing canonical target kind."""
    extension_callable_id = getattr(export, "extension_callable_id", None)
    record = getattr(export, "record", None)
    if extension_callable_id is not None:
        return ResolvedCallable(CallableKind.EXTENSION, source_name, target=extension_callable_id)
    if record is None:
        raise ValueError("package export has no semantic target")
    if getattr(export, "definition", None) is not None:
        binding = SourceDefinitionBinding("functions", export.name, record, export.definition, export.source_snapshot)
        return ResolvedCallable(CallableKind.MODULE_DEFINITION, source_name, binding)

    binding = LibraryBinding("functions", export.name, record, None)
    function_id = library_function_id("functions", export.package_id, export.name)
    return ResolvedCallable(
        CallableKind.LIBRARY,
        source_name,
        target=binding,
        library_function_id=function_id,
    )


def package_candidates_for_unqualified(
    name: str, environment: CallableEnvironment
) -> tuple[tuple[str, PackageCallableExport], ...]:
    """Return exact imported-package candidates eligible for one bare source call."""
    if name in environment.callable_builtins or name in {"output", "store", "panel"}:
        return ()
    candidates = []
    for alias, binding in sorted(
        environment.package_namespaces.items(),
        key=lambda item: (item[0].lower(), getattr(item[1], "package_id", "")),
    ):
        namespace = binding.namespace
        export = namespace.find(name)
        if export is not None:
            candidates.append((alias, export))
    return tuple(candidates)


def qualified_package_spellings(name: str, environment: CallableEnvironment) -> tuple[str, ...]:
    """Return deterministic source-usable package qualifications for one member name."""
    return tuple(f"{alias}.{name}" for alias, _ in package_candidates_for_unqualified(name, environment))


def _local_candidate_spelling(alias: str, binding: LibraryBinding, environment: CallableEnvironment) -> str | None:
    """Offer a qualification only when ordinary lookup selects the same source."""
    # Only directory candidates reach this qualification check.
    namespace = cast(LocalDirectoryNamespaceBinding, environment.local_namespaces[alias])
    try:
        selected = namespace.index_snapshot.resolve_member(namespace.directory, binding.canonical_name)
    except CompileError:
        return None
    return f"{alias}.{binding.canonical_name}" if selected is binding.record else None


def local_directory_candidates_for_unqualified(
    name: str, environment: CallableEnvironment,
) -> tuple[tuple[str, LibraryBinding], ...]:
    """Select canonical .nf candidates from opted-in frozen directory namespaces."""

    if name in environment.callable_builtins or name in {"output", "store", "panel"}:
        return ()
    candidates = {}
    for alias, namespace in sorted(environment.local_namespaces.items()):
        if not getattr(namespace, "expose_unqualified", False):
            continue
        namespace = cast(LocalDirectoryNamespaceBinding, namespace)
        record = namespace.index_snapshot.resolve_member(
            namespace.directory, name, source_extensions=(".nf",),
        )
        if record is None or isinstance(record, LocalDirectoryCandidate):
            continue
        binding = LibraryBinding(namespace.namespace, record.name, record)
        identity = library_function_id_for_record(record)
        previous = candidates.get(identity)
        # A second alias may provide a valid qualification for the same canonical file.
        if previous is None or (
            _local_candidate_spelling(previous[0], previous[1], environment) is None
            and _local_candidate_spelling(alias, binding, environment) is not None
        ):
            candidates[identity] = (alias, binding)
    return tuple(candidates.values())


def _qualified_local_spellings(name: str, environment: CallableEnvironment) -> tuple[str, ...]:
    """Return verified Local qualifications for a value-bound or ambiguous name."""
    return tuple(spelling for alias, binding in local_directory_candidates_for_unqualified(name, environment)
                 if (spelling := _local_candidate_spelling(alias, binding, environment)) is not None)


def non_callable_source_binding_error(name: str, environment: CallableEnvironment) -> CompileError:
    """Report a source value that owns an otherwise namespace-callable bare name."""
    spellings = qualified_package_spellings(name, environment)
    local_candidates = local_directory_candidates_for_unqualified(name, environment)
    if local_candidates:
        alternatives = spellings + _qualified_local_spellings(name, environment)
        message = f"Cannot call {name!r}: the name is bound to a source value."
        if alternatives:
            message += " Use a qualified call: " + ", ".join(f"{item}(...)" for item in alternatives) + "."
        else:
            message += " Local sources: " + ", ".join(binding.record.source_origin for _, binding in local_candidates)
            message += ". Resolve the physical member collision before using a qualified call."
        return CompileError(message)
    message = f"Cannot call {name!r}: the name is bound to a source value."
    if len(spellings) == 1:
        message += f" Use {spellings[0]}(...) to call the package function."
    elif spellings:
        message += " Use a qualified package call: " + ", ".join(f"{item}(...)" for item in spellings) + "."
    return CompileError(message)

def resolve_package_callable(
    package_alias: str, member: str, environment: CallableEnvironment
) -> ResolvedCallable:
    """Resolve one explicit package alias/member without consulting bare namespaces."""
    binding = environment.package_namespaces.get(package_alias)
    if binding is None:
        raise CompileError(f"Unknown package namespace: {package_alias}")
    namespace = binding.namespace
    if "." not in member:
        alternatives = namespace.short_ambiguities.get(member)
        if alternatives:
            raise CompileError(
                f"Ambiguous callable {member!r}: "
                + ", ".join(f"{package_alias}.{path}(...)" for path in alternatives)
            )
        export = namespace.find(member)
    else:
        export = namespace.find_path(member)
    if export is None:
        parts = member.split(".")
        for index in range(1, len(parts)):
            prefix = ".".join(parts[:index])
            if prefix not in namespace.namespace_prefixes:
                raise CompileError(
                    f"Package {package_alias!r} has no namespace {prefix!r} in {member!r}"
                )
        if member in namespace.namespace_prefixes:
            raise CompileError(
                f"Package namespace {package_alias}.{member} is not callable; select a function"
            )
        raise CompileError(f"Package {package_alias!r} has no callable member {member!r}")
    return _resolved_from_package_export(f"{package_alias}.{member}", export)


def resolve_local_callable(alias: str, member: str, environment: CallableEnvironment) -> ResolvedCallable:
    """Resolve one frontend-only directory alias to an existing library call target."""

    binding = environment.local_namespaces[alias]
    if isinstance(binding, SourceModuleNamespaceBinding):
        return ResolvedCallable(CallableKind.MODULE_DEFINITION, f"{alias}.{member}", binding.member(member))
    record = binding.index_snapshot.resolve_member(binding.directory, member)
    if record is None:
        raise CompileError(f"{binding.namespace.title()} directory {binding.directory.physical_directory_origin!r} has no callable member {member!r}")
    if isinstance(record, LocalDirectoryCandidate):
        raise CompileError(f"{binding.namespace.title()} directory {member!r} is not callable; import a specific .nf file and function")
    source_path = getattr(record, "source_path", None)
    if source_path is not None and source_path.suffix == ".nf":
        raise CompileError(f"{binding.namespace.title()} file {member!r} is a module, not a callable; import a function from that file")
    return _resolved_from_library_binding(f"{alias}.{member}", LibraryBinding(binding.namespace, record.name, record))


def resolve_simple_callable(name: str, environment: CallableEnvironment) -> ResolvedCallable | _UnresolvedCallable:
    """Resolve one bare callable with core reservation and candidate ambiguity rules."""
    if name in environment.callable_builtins:
        return ResolvedCallable(CallableKind.BUILTIN, name, target=name)
    if name in {"output", "store"}:
        return ResolvedCallable(CallableKind.TOP_LEVEL_ONLY, name, target=name)

    is_local = name in environment.local_functions
    binding = environment.imported_functions.get(name)
    package_candidates = package_candidates_for_unqualified(name, environment)
    local_candidates = local_directory_candidates_for_unqualified(name, environment)
    if binding is not None and binding.namespace in {"local", "examples"}:
        # Runtime owners are extension targets, not .nf library FunctionIds.
        # Deduplicate against directory candidates by their exact source owner.
        def owner_identity(record: LibraryEntryRecord | None) -> FunctionId | tuple[str, str, str, str]:
            """Identify the selected runtime or DSL owner for candidate deduplication."""
            if record is not None and getattr(record, "kind", None) == "runtime":
                return ("runtime", record.namespace, record.package_id, record.source_origin)
            return library_function_id_for_record(record)
        identity = owner_identity(binding.record)
        local_candidates = tuple((alias, candidate) for alias, candidate in local_candidates
                                 if owner_identity(candidate.record) != identity)
    labels = []
    if is_local:
        labels.append(f"local function {name}")
    if binding is not None:
        labels.append(f"imported {name}")
    labels.extend(f"{alias}.{name}" for alias, _ in package_candidates)
    labels.extend(_local_candidate_spelling(alias, candidate, environment)
                  or f"{candidate.record.source_origin} (qualified member is ambiguous; resolve the physical collision)"
                  for alias, candidate in local_candidates)

    if not labels:
        return UNRESOLVED
    if len(labels) > 1:
        if local_candidates:
            error = ambiguous_callable_error(name, labels)
            alternatives = qualified_package_spellings(name, environment) + _qualified_local_spellings(name, environment)
            if alternatives:
                return_message = str(error) + "\n\nUse a qualified call: " + ", ".join(f"{item}(...)" for item in alternatives) + "."
                raise CompileError(return_message)
            raise error
        raise ambiguous_callable_error(name, labels, package=True)
    if is_local:
        return ResolvedCallable(
            CallableKind.LOCAL_FUNCTION, name,
            target=environment.local_definition_refs.get(name, name),
        )
    if binding is not None:
        return _resolved_from_library_binding(name, binding)
    if local_candidates:
        return _resolved_from_library_binding(name, local_candidates[0][1])
    _, export = package_candidates[0]
    return _resolved_from_package_export(name, export)


__all__ = [
    "AnalyzedCall",
    "AnalyzedCallOperand",
    "AnalyzedStaticCallOperand",
    "CallResultSpec",
    "CallableEnvironment",
    "CallableKind",
    "NamedOutputsCallResult",
    "ProjectedCallResult",
    "ContextReadCallResult",
    "ResolvedCallable",
    "RuntimeCallResult",
    "TupleCallResult",
    "UNRESOLVED",
    "non_callable_source_binding_error",
    "package_candidates_for_unqualified",
    "local_directory_candidates_for_unqualified",
    "qualified_package_spellings",
    "resolve_package_callable",
    "resolve_simple_callable",
]
