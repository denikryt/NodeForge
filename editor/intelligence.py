"""Blender-independent symbol completion and signature help for incomplete DSL text.

Catalog selection comes from the same ResolvedEnvironment used by the compiler.
Only the cursor context and preliminary display of source input declarations are
editor-specific. Dynamic result completion uses pure semantic compilation of
complete fragments, never the physical backend.
"""

from __future__ import annotations

import ast
import copy
import inspect
import io
import logging
import re
import tokenize
from dataclasses import dataclass, field, replace
from collections.abc import Callable, Iterator, Sequence, Collection, Iterable
from typing import TypeAlias, cast, TYPE_CHECKING

if TYPE_CHECKING:
    from ..environment.resolved_environment import ResolvedEnvironment
    from ..core.extension_contracts import TypeSpec, ExtensionParameterSpec, ExtensionCallableSpec
    from ..core.local_index import DirectorySourceIndex
    from ..core.source_catalog import LibraryEntryRecord
    from ..semantic.source_environment import PackageCallableExport, ResolvedPackageNamespace
from pathlib import Path

from ..semantic.builtin_registry import BUILTIN_NAMES
from ..semantic.constants import TYPE_TOKEN_NAMES
from ..core.result_keys import is_exact_attribute_key, validate_named_result_key
from ..core.errors import CompileError, InternalCompilerError
from ..core.extension_contracts import is_structured_parameter_type_spec

from ..core.compiler_identities import (
    ModuleId, GroupCompilationIdentity, module_definition_function_id,
)
from ..semantic.source_modules import parse_source_module
from ..semantic.source_callable_session import SourceCallableSession
from ..core.local_index import LocalDirectoryCandidate
from ..semantic.call_resolution import CallableKind, UNRESOLVED, resolve_simple_callable
from ..semantic.group import resolve_module_callable_environment, analyze_group_source
from ..semantic.parsing import annotation_path
from ..semantic.source_bindings import collect_function_lexical_inventory
from ..semantic.ir import IRAssign, IRBindLeaves, IRNamedOutputs, IRValue, IRResult
from ..semantic.source_snapshots import ClassDeclaration, SourceModuleSnapshot
from ..core.class_types import ClassType, ClassLayout, RuntimeType

_logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Parameter:
    """One displayable parameter with an optional usable keyword spelling."""

    name: str
    typ: str = ""
    default: str | None = None
    keyword: str | None = None
    display_label: str | None = None

    def label(self) -> str:
        """Render the source parameter name and optional Blender display label."""
        name = self.name if not self.display_label else f'{self.name} [{self.display_label}]'
        return f"{name}{': ' + self.typ if self.typ else ''}{' = ' + self.default if self.default is not None else ''}"


@dataclass(frozen=True)
class Output:
    """One named return value with a projected or unknown type."""

    name: str
    typ: str
    key: str | None = None


@dataclass(frozen=True)
class Signature:
    """Editor projection of one public callable alternative."""

    name: str
    parameters: tuple[Parameter, ...] = ()
    outputs: tuple[Output, ...] = ()
    source_record: object | None = field(default=None, compare=False, repr=False)
    result_kind: str = "positional"


@dataclass(frozen=True)
class Suggestion:
    """Selectable completion with a source replacement span in the current line."""

    label: str
    insert: str
    kind: str
    detail: str = ""


@dataclass(frozen=True)
class Assistance:
    """Cursor-scoped suggestions and signature help for one text snapshot."""

    candidates: tuple[Suggestion, ...] = ()
    signatures: tuple[Signature, ...] = ()
    active_parameter: int = 0
    replace_start: int = 0
    replace_end: int = 0
    line: int = 0


_SymbolTables: TypeAlias = dict[str, dict[str, tuple[Signature, ...]]]
_SignatureLookup: TypeAlias = Callable[[str], tuple[Signature, ...]]
_ReceiverContext: TypeAlias = tuple[
    ast.expr, str, list[ast.stmt], ast.FunctionDef | None, list[ast.stmt], ast.ClassDef | None,
]
_ResolvedReceiver: TypeAlias = tuple[IRResult, SourceCallableSession]


# A small explicit core subset, not a second exhaustive representation of the
# compiler's built-in call contracts. All other builtins still complete by name.
_CORE_SIGNATURES = {
    "cube": ("size: Vector | Float = 1.0",),
    "points": ("count: Int",),
    "vector": ("x: Float", "y: Float", "z: Float"),
    "transform": ("geometry: Geometry", "translation: Vector", "rotation: Vector", "scale: Vector | Float"),
    "set_position": ("geometry: Geometry", "position: Vector", "selection: Bool"),
    "join": ("geometries",),
}


# Only stable, unambiguous core results are declared here. The authoritative
# runtime contract remains in the semantic frontend.
_CORE_OUTPUT_TYPES = {
    "cube": "Geometry", "points": "Geometry", "vector": "Vector",
    "transform": "Geometry", "set_position": "Geometry", "join": "Geometry",
}


def _core_signature(name: str) -> Signature:
    """Return a curated core signature or an intentionally unspecified one."""
    params = []
    for label in _CORE_SIGNATURES.get(name, ()):
        head, separator, default = label.partition(" = ")
        key, colon, typ = head.partition(": ")
        positional_only = (name == "points" or name == "join" or
                           (name == "set_position" and key != "selection") or
                           (name == "transform" and key == "geometry"))
        params.append(Parameter(key, typ if colon else "", default if separator else None,
                                None if positional_only else key))
    typ = _CORE_OUTPUT_TYPES.get(name)
    outputs = (Output("Value", typ),) if typ else ()
    return Signature(name, tuple(params), outputs)


def _root_output_signatures() -> tuple[Signature, ...]:
    """Expose the three root directive forms, never ordinary return values."""
    return (
        Signature("output", (Parameter("geometry", "Geometry"),), result_kind="root_output"),
        Signature("output", (Parameter("a, b, ...", "Geometry variables"),), result_kind="root_output"),
        Signature("output", (Parameter('{"Label": geometry, ...}', "Geometry mapping"),), result_kind="root_output"),
    )


def _root_input_signatures() -> tuple[Signature, ...]:
    """Describe root input declarations, incoming geometry, and typed promotion."""
    return (
        Signature("input", (Parameter("value", "Compile-time value or type token"),
                            Parameter("name", "String", None, "name")), result_kind="root_input"),
        Signature("input", (Parameter("Geometry", "Incoming geometry"),), (Output("Geometry", "Geometry"),)),
        Signature("input", (), result_kind="root_input"),
    )


def _socket_selector_name(expr: ast.expr) -> str | None:
    """Return a literal raw-node socket selector label, never evaluating DSL code."""
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str) and expr.value:
        return expr.value
    if (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and
            expr.func.id == 'ID' and len(expr.args) == 1 and not expr.keywords):
        return _socket_selector_name(expr.args[0])
    return None


def _node_output_declarations(call: ast.expr) -> dict[str, Output] | None:
    """Project literal ``node(outputs={...})`` aliases and their types."""
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == 'node'):
        return None
    mapping = next((kw.value for kw in call.keywords if kw.arg == 'outputs'), None)
    if not isinstance(mapping, ast.Dict):
        return None
    outputs = {}
    for key, value in zip(mapping.keys, mapping.values):
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str) and key.value):
            continue
        alias = key.value
        label = alias.replace('_', ' ').title()
        typ = value
        if isinstance(value, ast.Tuple) and len(value.elts) == 2:
            selector, typ = value.elts
            literal = _socket_selector_name(selector)
            if literal is not None:
                label = literal
            elif not (isinstance(selector, ast.Constant) and type(selector.value) is int
                      and selector.value >= 0):
                continue
        if isinstance(typ, ast.Name) and typ.id in TYPE_TOKEN_NAMES:
            outputs[alias] = Output(label, typ.id)
    return outputs


def _direct_node_output(call: ast.expr) -> Output | None:
    """Read a single raw-node output selector and type from literal keywords."""
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
            and call.func.id == 'node'):
        return None
    keywords = {kw.arg: kw.value for kw in call.keywords if kw.arg is not None}
    typ = keywords.get('typ')
    selector = keywords.get('output')
    if not (isinstance(typ, ast.Name) and typ.id in TYPE_TOKEN_NAMES and selector is not None):
        return None
    return Output(_socket_selector_name(selector) or 'Value', typ.id)


def _source_return_values(fn: ast.FunctionDef, parameters: list[Parameter],
                          returned: ast.expr) -> tuple[Output, ...]:
    """Project the final straight-line return from known arguments and node sockets.

    Bindings are invalidated on assignment and ambiguous control flow. They are
    display metadata, not compiler type inference, and cannot execute source.
    """
    # A binding also tracks whether its label came from a raw socket selector.
    values: dict[str, tuple[Output, bool]] = {
        param.name: (Output(param.name.replace('_', ' ').title(), param.typ), False)
        for param in parameters if param.typ in TYPE_TOKEN_NAMES
    }
    raw_results: dict[str, dict[str, Output]] = {}

    def resolve(expr: ast.expr) -> tuple[Output, bool] | None:
        """Resolve a known value or selected raw socket in the current block."""
        if isinstance(expr, ast.Name):
            return values.get(expr.id)
        if isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            output = raw_results.get(expr.value.id, {}).get(expr.attr)
            return (output, True) if output is not None else None
        output = _direct_node_output(expr)
        return (output, True) if output is not None else None

    def invalidate_named_targets(tree: ast.AST) -> None:
        """Discard old metadata for names rebound by unsupported ``:=`` expressions."""
        for item in ast.walk(tree):
            if isinstance(item, ast.NamedExpr) and isinstance(item.target, ast.Name):
                raw_results.pop(item.target.id, None)
                values.pop(item.target.id, None)

    for statement in fn.body[:-1]:
        # Assignment expressions can rebind a name within another statement's RHS.
        invalidate_named_targets(statement)
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
            target = statement.targets[0].id
            declaration = _node_output_declarations(statement.value)
            source_results = (raw_results.get(statement.value.id) if isinstance(statement.value, ast.Name)
                              else None)
            bound = resolve(statement.value)
            raw_results.pop(target, None)
            values.pop(target, None)
            if declaration is not None:
                raw_results[target] = declaration
            elif source_results is not None:
                raw_results[target] = source_results.copy()
            elif bound is not None:
                output, from_socket = bound
                name = output.name if from_socket else target.replace('_', ' ').title()
                values[target] = (Output(name, output.typ), from_socket)
        elif isinstance(statement, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.Delete)):
            targets = (statement.targets if isinstance(statement, (ast.Assign, ast.Delete))
                       else (statement.target,))
            for target in targets:
                for item in ast.walk(target):
                    if isinstance(item, ast.Name):
                        raw_results.pop(item.id, None)
                        values.pop(item.id, None)
        elif not isinstance(statement, (ast.Expr, ast.Pass)):
            # A branch, loop, or other unsupported statement can rebind any local.
            raw_results.clear()
            values.clear()

    # A return tuple can rebind an earlier result before a later element reads it.
    invalidate_named_targets(returned)
    if isinstance(returned, ast.Dict):
        outputs = []
        for key, expr in zip(returned.keys, returned.values):
            if not isinstance(key, ast.Constant):
                return ()
            try:
                validate_named_result_key(key.value)
            except ValueError:
                return ()
            bound = resolve(expr)
            typ = bound[0].typ if bound else "?"
            if typ == "?" and isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
                typ = _CORE_OUTPUT_TYPES.get(expr.func.id, "?")
            outputs.append(Output(key.value, typ, key.value))
        return tuple(outputs) if len({o.key for o in outputs}) == len(outputs) else ()
    elements = returned.elts if isinstance(returned, ast.Tuple) else [returned]
    outputs = []
    duplicates: dict[str, int] = {}
    for index, expr in enumerate(elements):
        bound = resolve(expr)
        name = (bound[0].name if bound is not None else
                expr.id.replace('_', ' ').title() if isinstance(expr, ast.Name) else
                f'Value {index + 1}' if isinstance(returned, ast.Tuple) else 'Value')
        typ = bound[0].typ if bound is not None else '?'
        if typ == '?' and isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
            typ = _CORE_OUTPUT_TYPES.get(expr.func.id, '?')
        duplicates[name] = duplicates.get(name, 0) + 1
        outputs.append(Output(name if duplicates[name] == 1 else f'{name} {duplicates[name]}', typ))
    return tuple(outputs)


def _definition_signature(fn: ast.FunctionDef, display_name: str) -> Signature:
    """Project one source function's exact keyword and statically known result contract."""
    arguments = fn.args.args
    offset = len(arguments) - len(fn.args.defaults)
    parameters = []
    for index, arg in enumerate(arguments):
        typ = ast.unparse(arg.annotation) if arg.annotation is not None else ""
        label = None
        if (isinstance(arg.annotation, ast.Subscript)
                and isinstance(arg.annotation.value, (ast.Name, ast.Attribute))
                and isinstance(arg.annotation.slice, ast.Constant)
                and isinstance(arg.annotation.slice.value, str)):
            typ = ast.unparse(arg.annotation.value)
            label = arg.annotation.slice.value
        default = ast.unparse(fn.args.defaults[index - offset]) if index >= offset else None
        parameters.append(Parameter(arg.arg, typ, default, arg.arg, label))
    outputs = ()
    result_kind = "positional"
    if fn.body and isinstance(fn.body[-1], ast.Return) and fn.body[-1].value is not None:
        returned = fn.body[-1].value
        outputs = _source_return_values(fn, parameters, returned)
        if isinstance(returned, ast.Dict):
            result_kind = "named"
        elif not isinstance(returned, ast.Tuple):
            label = None
            if (isinstance(fn.returns, ast.Subscript) and
                    isinstance(fn.returns.value, (ast.Name, ast.Attribute)) and
                    isinstance(fn.returns.slice, ast.Constant) and
                    isinstance(fn.returns.slice.value, str)):
                label = fn.returns.slice.value
                annotation = ast.unparse(fn.returns.value)
            else:
                annotation = ast.unparse(fn.returns) if fn.returns is not None else None
            inferred = outputs[0]
            # Ordinary single-return labels remain "Value" unless a raw socket
            # or an explicit Type['Label'] gives a more meaningful source label.
            raw_socket = (isinstance(returned, ast.Call) and _direct_node_output(returned) is not None) or (
                isinstance(returned, ast.Attribute) and inferred.typ != '?')
            outputs = (Output(label or (inferred.name if raw_socket else 'Value'),
                              annotation or inferred.typ),)
    return Signature(display_name, tuple(parameters), outputs, result_kind=result_kind)


def _class_source_snapshot(source: str, session: SourceCallableSession) -> SourceModuleSnapshot | None:
    """Parse recoverable module declarations with the compiler's class parser.

    A broken expression at the caret must not hide earlier class declarations.
    Retain complete assignments because field defaults may use module constants.
    """

    lines = source.splitlines()
    while lines:
        try:
            tree = ast.parse("\n".join(lines))
            break
        except SyntaxError as exc:
            end = min(len(lines) - 1, max(0, (exc.lineno or 1) - 1))
            lines = lines[:end]
    else:
        return None
    declarations = [stmt for stmt in tree.body if isinstance(stmt, (ast.ClassDef, ast.FunctionDef, ast.ImportFrom, ast.Assign))]
    if not any(isinstance(stmt, ast.ClassDef) for stmt in declarations):
        return None
    module = ast.Module(body=declarations, type_ignores=[])
    try:
        snapshot = parse_source_module(ast.unparse(module), ModuleId("ROOT_TEXT", "editor"))
    except InternalCompilerError:
        raise
    except (CompileError, SyntaxError, ValueError, TypeError):
        return None
    session.module_snapshots[snapshot.module_id] = snapshot
    return snapshot


def _class_signature(session: SourceCallableSession, typ: ClassType, name: str) -> tuple[Signature, ...]:
    """Project the compiler-resolved ordered constructor fields and defaults."""
    try:
        layout = session.resolve_class_layout(typ)
        declaration = session.module_snapshots[typ.module].classes[typ.name]
    except InternalCompilerError:
        raise
    except (CompileError, OSError, ValueError, TypeError, KeyError):
        return ()
    parameters = tuple(
        Parameter(field.name, ast.unparse(source.annotation),
                  ast.unparse(source.value) if source.value is not None else None, field.name)
        for field, source in zip(layout.fields, declaration.fields)
    )
    return (Signature(name, parameters, (Output("Value", typ.name),), result_kind="class"),)


def _method_signature(fn: ast.FunctionDef, name: str) -> Signature:
    """Use the ordinary source signature projection without the implicit self."""
    signature = _definition_signature(fn, name)
    return replace(signature, parameters=signature.parameters[1:])


def _source_definitions(source: str) -> list[ast.FunctionDef]:
    """Retain complete definitions and usable headers in an incomplete editor buffer."""
    try:
        definitions = [statement for statement in ast.parse(source).body
                       if isinstance(statement, ast.FunctionDef)]
    except SyntaxError as exc:
        # Incomplete typing at the caret must not erase fully parsed definitions
        # above the error. Retain the old header fallback for incomplete bodies.
        lines = source.split('\n')
        end = min(len(lines) - 1, max(0, (exc.lineno or 1) - 1))
        while True:
            try:
                prefix = '\n'.join(lines[:end])
                definitions = [statement for statement in ast.parse(prefix).body
                               if isinstance(statement, ast.FunctionDef)]
                break
            except SyntaxError as prefix_error:
                # A truncated body can leave its own incomplete header.
                end = min(end - 1, max(0, (prefix_error.lineno or 1) - 1))
        for line in source.splitlines():
            if not line.startswith('def ') or not line.rstrip().endswith(':'):
                continue
            try:
                definition = ast.parse(line + '\n    pass').body[0]
            except SyntaxError:
                continue
            if isinstance(definition, ast.FunctionDef) and not any(fn.name == definition.name for fn in definitions):
                definitions.append(definition)
    return definitions


def _def_signatures(source: str) -> dict[str, tuple[Signature, ...]]:
    """Index declared signatures, even when the current expression is incomplete."""
    return {fn.name: (_definition_signature(fn, fn.name),) for fn in _source_definitions(source)}


def _source_imports(source: str) -> Iterator[ast.ImportFrom]:
    """Recover complete module imports independently of incomplete expressions."""
    for line in source.splitlines():
        if not line.startswith('from '):
            continue
        try:
            statement = ast.parse(line).body[0]
        except SyntaxError:
            continue
        if isinstance(statement, ast.ImportFrom):
            yield statement


def _typespec_label(spec: TypeSpec) -> str:
    """Convert an extension's frozen TypeSpec to a concise display label."""
    if spec.kind == "NF_SET":
        return " | ".join(sorted(t.value.title() for t in spec.nf_types))
    if spec.kind == "RECORD":
        return spec.record_type.name
    if is_structured_parameter_type_spec(spec):
        leaf = _typespec_label(spec.item)
        return f"dict[str, {leaf}]" if spec.kind == "DICT_STR" else f"list[{leaf}]"
    return spec.kind.title()


def _extension_default_label(parameter: ExtensionParameterSpec) -> str | None:
    """Display frozen structured defaults as the public list or dictionary."""
    if parameter.default is inspect.Parameter.empty:
        return None
    if is_structured_parameter_type_spec(parameter.type_spec):
        if parameter.type_spec.kind == "DICT_STR":
            return repr({key: leaf.value for key, leaf in parameter.default})
        return repr([leaf.value for leaf in parameter.default])
    return repr(parameter.default)


def _extension_signatures(name: str, specs: Iterable[ExtensionCallableSpec]) -> tuple[Signature, ...]:
    """Project all overloads of an Extension API callable without importing backends."""
    result = []
    for spec in specs:
        parameters = []
        for param in spec.parameters:
            default = _extension_default_label(param)
            kw = None if param.kind is inspect.Parameter.POSITIONAL_ONLY else param.name
            parameters.append(Parameter(param.name, _typespec_label(param.type_spec), default, kw))
        result_kind = "positional"
        if spec.result.kind == "DYNAMIC_RESULTS":
            result_kind = "dynamic"
            outputs = ()
        elif spec.result.kind == "NAMED_RESULTS":
            result_kind = "named"
            outputs = tuple(Output(key, typ.value.title(), key) for key, typ in spec.result.named_items)
        elif spec.result.kind == "TUPLE_FIXED":
            outputs = tuple(Output(f"Value {i + 1}", _typespec_label(item))
                            for i, item in enumerate(spec.result.items))
        else:
            outputs = (Output("Value", _typespec_label(spec.result)),)
        result.append(Signature(name, tuple(parameters), outputs, result_kind=result_kind))
    return tuple(result)


def _return_preview(signature: Signature) -> str:
    """Show short verified result types beside member-completion names."""
    if signature.result_kind == "dynamic":
        return "→ dynamic result (unresolved)"
    if signature.result_kind == "named":
        return "→ {" + ", ".join(f"{value.key}: {value.typ}" for value in signature.outputs) + "}"
    types = [value.typ for value in signature.outputs]
    if not types or "?" in types:
        return ""
    if len(types) == 1:
        return "→ " + types[0]
    return "→ (" + ", ".join(types) + ")"


class SymbolIndex:
    """Expose names and signatures selected by a compiler environment snapshot."""

    def __init__(self, environment: ResolvedEnvironment) -> None:
        """Retain one immutable environment; resolve imported names on demand."""
        self.environment = environment
        self._source_cache: dict[tuple[Path, str], tuple[int, Signature]] = {}

    def _class_session(self) -> SourceCallableSession:
        """Create one detached compiler session for an editor declaration query."""
        return SourceCallableSession(resolved_environment=self.environment)

    def _record_classes(self, record: LibraryEntryRecord | None) -> dict[str, tuple[Signature, ...]]:
        """Resolve class-only source files through the captured compiler owner."""
        if getattr(getattr(record, "source_path", None), "suffix", None) != ".nf":
            return {}
        session = self._class_session()
        try:
            snapshot = session.capture_source_module(record)
        except InternalCompilerError:
            raise
        except (CompileError, OSError, ValueError, TypeError):
            return {}
        return {name: signatures for name, declaration in snapshot.classes.items()
                if (signatures := _class_signature(session, declaration.typ, name))}

    def _record_signatures(
        self, record: LibraryEntryRecord | None, name: str, *, definition: str | None = None,
        snapshot: SourceModuleSnapshot | None = None,
    ) -> tuple[Signature, ...]:
        """Expose a selected `.nf` module definition, never a callable file."""
        path = getattr(record, 'source_path', None)
        if path is None or path.suffix != '.nf':
            return ()
        definition = definition or name
        try:
            if snapshot is not None:
                fn = snapshot.definitions.get(definition)
                if fn is None:
                    return ()
                signature = _definition_signature(fn, name)
            else:
                stamp = path.stat().st_mtime_ns
                key = (path, definition)
                cached = self._source_cache.get(key)
                if cached is not None and cached[0] == stamp:
                    signature = cached[1]
                else:
                    fn_sig = _def_signatures(path.read_text(encoding='utf-8')).get(definition)
                    if fn_sig is None:
                        signatures = self._record_classes(record).get(definition, ())
                        return tuple(replace(sig, name=name) for sig in signatures)
                    signature = fn_sig[0]
                    self._source_cache[key] = (stamp, signature)
                signature = replace(signature, name=name)
        except OSError:
            return ()
        return (signature,)

    def _module_members(self, record: LibraryEntryRecord | None) -> dict[str, tuple[Signature, ...]]:
        """Expose only real definitions in the explicitly selected `.nf` file."""
        path = getattr(record, 'source_path', None)
        if path is None or path.suffix != '.nf':
            return {}
        try:
            names = _def_signatures(path.read_text(encoding='utf-8'))
        except OSError:
            return {}
        members = {name: self._record_signatures(record, name, definition=name) for name in names}
        members.update(self._record_classes(record))
        return members

    def _export_signatures(self, export: PackageCallableExport, name: str) -> tuple[Signature, ...]:
        """Read source-backed or Extension API signatures of a selected export."""
        if export.extension_callable_id is not None:
            specs = self.environment.extension_registry.callable_specs(export.extension_callable_id)
            return _extension_signatures(name, specs)
        if export.record is not None:
            return self._record_signatures(export.record, name,
                                           definition=export.definition.name if export.definition else name,
                                           snapshot=export.source_snapshot)
        return ()

    def _package_members(self, namespace: ResolvedPackageNamespace, alias: str, namespaces: _SymbolTables) -> None:
        """Project a frozen canonical package tree into editor qualifier tables.

        Every namespace prefix is offered as a navigable member. Unique short
        aliases remain available on the import alias, while ambiguous leaves
        only appear beneath their exact canonical owner paths.
        """
        root = {
            name: self._export_signatures(export, name)
            for name, export in namespace.exports.items()
        }
        namespaces[alias] = root
        for prefix in sorted(namespace.namespace_prefixes):
            parent, _, leaf = prefix.rpartition('.')
            parent_key = f'{alias}.{parent}' if parent else alias
            namespaces.setdefault(parent_key, {}).setdefault(leaf, ())
            namespaces.setdefault(f'{alias}.{prefix}', {})
        for path, export in sorted(namespace.qualified_exports.items()):
            parent, _, leaf = path.rpartition('.')
            key = f'{alias}.{parent}' if parent else alias
            namespaces.setdefault(key, {})[leaf] = self._export_signatures(export, leaf)

        if namespace.class_exports:
            session = self._class_session()
            session.module_snapshots.update(namespace.source_modules)
            constructors = {}
            for path, typ in namespace.class_exports.items():
                parent, _, leaf = path.rpartition('.')
                key = f'{alias}.{parent}' if parent else alias
                signatures = _class_signature(session, typ, leaf)
                if signatures:
                    namespaces.setdefault(key, {})[leaf] = signatures
                    constructors[typ] = signatures
            for name, typ in namespace.short_class_exports.items():
                if typ in constructors:
                    root[name] = constructors[typ]

    def _directory_members(
        self, index: DirectorySourceIndex, directory: LocalDirectoryCandidate, alias: str,
        namespaces: _SymbolTables,
    ) -> None:
        """Expose module and directory members without treating files as callables."""

        members = {}
        for name in index.path_members.get(directory.import_path, {}):
            try:
                selected = index.resolve_member(directory, name)
            except Exception as exc:
                if isinstance(exc, InternalCompilerError) or not isinstance(exc, CompileError):
                    member = ".".join((index.namespace, *directory.import_path, name))
                    _logger.warning("Could not resolve editor catalog member %s: %s", member, exc, exc_info=True)
                continue
            if isinstance(selected, LocalDirectoryCandidate):
                members[name] = ()
                self._directory_members(index, selected, f'{alias}.{name}', namespaces)
            elif selected is not None:
                members[name] = ()
                namespaces[f'{alias}.{name}'] = self._module_members(selected)
        namespaces[alias] = members

    def _source_index(self, module: str) -> DirectorySourceIndex | None:
        """Select the compiler's captured Local or Examples directory index."""
        base = module.split('.')[0]
        catalog = self.environment.catalog(base)
        return catalog.local_index if base == 'local' else catalog.examples_index

    def _source_parent(self, module: str) -> LibraryEntryRecord | LocalDirectoryCandidate | None:
        """Resolve a qualified module using the same directory precedence as compilation."""
        base, *path = module.split('.')
        index = self._source_index(module)
        if not path or index is None:
            return None
        if base == 'examples':
            try:
                return index.resolve_directory(tuple(path))
            except CompileError:
                pass
        return index.resolve_path(tuple(path))

    def _source_import(
        self, module: str, name: str,
    ) -> tuple[LibraryEntryRecord | LocalDirectoryCandidate | None, str | None]:
        """Resolve an imported module/directory or a definition inside a file."""
        base, *path = module.split('.')
        catalog = self.environment.catalog(base)
        index = self._source_index(module)
        if index is None:
            return (catalog.find(name), None) if not path else (None, None)
        if not path:
            if base == 'examples':
                return catalog.select_import(module, name), None
            try:
                return index.resolve_path((name,)), None
            except CompileError:
                runtime = index.find_flat_function(name)
                if getattr(runtime, 'kind', None) == 'runtime':
                    return runtime, None
                raise
        parent = self._source_parent(module)
        if not isinstance(parent, LocalDirectoryCandidate):
            return parent, name
        if base == 'examples':
            return index.resolve_member(parent, name), None
        return index.resolve_path(tuple(path) + (name,)), None

    def import_names(self, module: str) -> set[str]:
        """Offer actual importable members of a root, directory, or source module."""
        if module == 'packages':
            return {ns.import_name for ns in self.environment.package_namespaces.values()
                    if ns.failure is None}
        base, *path = module.split('.')
        catalog = self.environment.catalog(base)
        index = self._source_index(module)
        if index is None:
            return set(catalog.names()) if not path else set()
        if path:
            parent = self._source_parent(module)
            if not isinstance(parent, LocalDirectoryCandidate):
                return set(self._module_members(parent))
            available = index.path_members.get(parent.import_path, {})
        else:
            available = set(index.path_members.get((), {})) | set(index.flat_names())
        result = set()
        for name in available:
            try:
                selected, _ = self._source_import(module, name)
                if selected is not None:
                    result.add(name)
            except (CompileError, OSError):
                continue
        return result

    def import_paths(self, module: str) -> set[str]:
        """Complete only physical path components after 'from local/examples.'."""
        base, *path = module.split('.')
        index = self._source_index(module)
        if index is None:
            return set()
        if path and not isinstance(self._source_parent(module), LocalDirectoryCandidate):
            return set()
        result = set()
        for name in index.path_members.get(tuple(path), {}):
            try:
                selected = self._source_parent(module + '.' + name)
                if isinstance(selected, LocalDirectoryCandidate) or getattr(getattr(selected, 'source_path', None), 'suffix', None) == '.nf':
                    result.add(name)
            except (CompileError, OSError):
                continue
        return result

    def symbols(self, source: str) -> dict[str, dict[str, tuple[Signature, ...]]]:
        """Bind imported packages and Local functions with the compiler's catalog rules.

        The result maps the empty qualifier to top-level names and namespace
        aliases to their member tables. Invalid/ambiguous names are omitted.
        """
        env = self.environment
        top = {name: (_core_signature(name),) for name in BUILTIN_NAMES
               if not name.startswith('input_')}
        top.update(_def_signatures(source))
        if re.search(r"(?m)^class\s+", source):
            session = self._class_session()
            snapshot = _class_source_snapshot(source, session)
            if snapshot is not None:
                for name, declaration in snapshot.classes.items():
                    signatures = _class_signature(session, declaration.typ, name)
                    if signatures:
                        top[name] = signatures
        top["input"] = _root_input_signatures()
        namespaces: dict[str, dict[str, tuple[Signature, ...]]] = {"": top}
        # Bind complete imports while the expression at the caret may be invalid.
        for statement in _source_imports(source):
            module = statement.module or ""
            if module == "packages":
                for item in statement.names:
                    namespace = env.package_by_import_name(item.name)
                    if namespace is None or namespace.failure is not None:
                        continue
                    self._package_members(namespace, item.asname or item.name, namespaces)
            elif module.split('.')[0] in {"local", "examples"}:
                for item in statement.names:
                    if item.name == '*':
                        continue
                    try:
                        selected, member = self._source_import(module, item.name)
                    except (CompileError, OSError):
                        continue
                    if selected is None:
                        continue
                    alias = item.asname or item.name
                    if member:
                        signatures = self._record_signatures(selected, alias, definition=member)
                        if signatures:
                            top[alias] = signatures
                    elif isinstance(selected, LocalDirectoryCandidate):
                        self._directory_members(self._source_index(module), selected, alias, namespaces)
                    else:
                        namespaces[alias] = self._module_members(selected)
        return namespaces


def _call_result_signature(
    call: ast.expr, names: _SymbolTables, shadowed: Collection[str], bare_signatures: _SignatureLookup,
) -> Signature | None:
    """Select only an unambiguous declared result schema for a simple callable path."""
    if not isinstance(call, ast.Call):
        return None
    path = ast.unparse(call.func).split('.')
    if not all(part.isidentifier() for part in path) or path[0] in shadowed:
        return None
    signatures = (bare_signatures(path[0]) if len(path) == 1 else
                  names.get('.'.join(path[:-1]), {}).get(path[-1], ()))
    if not signatures:
        return None
    first = signatures[0]
    if first.result_kind == 'dynamic' and all(s.result_kind == 'dynamic' for s in signatures):
        return first
    if first.result_kind == 'named' and all(s.result_kind == 'named' and s.outputs == first.outputs for s in signatures):
        return first
    return None


def _receiver_context(
    prefix: str, frames: Sequence[_CallFrame], source: str | None = None,
) -> _ReceiverContext | None:
    """Locate a completed receiver in a straight-line module or function body."""
    match = re.search(r'\.([^\W\d]\w*)?$', prefix)
    if not match:
        return None
    partial = match.group(1) or ''
    marker = 'nodeforge_editor_result_probe'
    while marker in (source or prefix):
        marker += '_'
    marked = prefix[:match.start() + 1] + marker
    tree = None
    if source is not None and len(source) > len(prefix):
        # Preserve complete declarations after the caret, especially other
        # methods in the containing class. Ignore the right-hand token suffix.
        tail = re.sub(r'^\w*', '', source[len(prefix):], count=1)
        try:
            tree = ast.parse(marked + tail)
        except SyntaxError:
            pass
    if tree is None:
        closing = ''.join({'(': ')', '[': ']', '{': '}'}[frame.open] for frame in reversed(frames))
        try:
            tree = ast.parse(marked + closing)
        except SyntaxError:
            return None
    receiver = next((node.value for node in ast.walk(tree)
                     if isinstance(node, ast.Attribute) and node.attr == marker), None)
    if receiver is None:
        return None
    def contains(statement: ast.stmt) -> bool:
        """Check whether a statement owns the receiver occurrence."""
        return any(node is receiver for node in ast.walk(statement))
    previous = []
    for position, statement in enumerate(tree.body):
        if not contains(statement):
            previous.append(statement)
            continue
        # Source declarations are module-wide. Never include subsequent
        # executable statements in a receiver probe.
        previous += [item for item in tree.body[position + 1:]
                     if isinstance(item, (ast.ClassDef, ast.FunctionDef, ast.ImportFrom))]
        if isinstance(statement, ast.FunctionDef):
            prior = []
            for child in statement.body:
                if contains(child):
                    if not isinstance(child, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return)):
                        return None
                    return receiver, partial, previous, statement, prior, None
                prior.append(child)
            return None
        if isinstance(statement, ast.ClassDef):
            for member in statement.body:
                if isinstance(member, ast.FunctionDef) and contains(member):
                    prior = []
                    for child in member.body:
                        if contains(child):
                            if not isinstance(child, (ast.Assign, ast.AnnAssign, ast.Expr, ast.Return)):
                                return None
                            return receiver, partial, previous, member, prior, statement
                        prior.append(child)
            return None
        if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.Expr)):
            return receiver, partial, previous, None, previous, None
        return None
    return None


def _bare_signature_lookup(source: str, names: _SymbolTables, index: SymbolIndex) -> _SignatureLookup:
    """Select bare signatures through the compiler's declaration-only name resolution."""
    imports = tuple(_source_imports(source))
    if not any(statement.module == 'packages' for statement in imports):
        return lambda name: names[''].get(name, ())


    try:
        # Name resolution needs only declarations. Do not compile incomplete
        # bodies or residualize arbitrary module statements to display a schema.
        definitions = [ast.FunctionDef(name=fn.name, args=fn.args,
                       body=[ast.Return(value=ast.Constant(value=0))], decorator_list=[],
                       returns=None, type_comment=None, type_params=[])
                       for fn in _source_definitions(source)]
        module = ast.Module(body=[*imports, *definitions], type_ignores=[])
        snapshot = parse_source_module(ast.unparse(ast.fix_missing_locations(module)),
                                       ModuleId('ROOT_TEXT', 'editor'))
        session = SourceCallableSession(resolved_environment=index.environment)
        environment, _ = resolve_module_callable_environment(snapshot, index.environment, session)
    except InternalCompilerError:
        raise
    except (CompileError, SyntaxError, ValueError, TypeError):
        return lambda name: ()

    def signatures(name: str) -> tuple[Signature, ...]:
        """Project only the callable selected by the compiler's namespace rules."""
        if name in environment.package_namespaces or name in environment.local_namespaces:
            return ()
        try:
            resolved = resolve_simple_callable(name, environment)
        except CompileError:
            return ()
        if resolved is UNRESOLVED:
            return ()
        if resolved.kind is CallableKind.EXTENSION:
            specs = index.environment.extension_registry.callable_specs(resolved.target)
            return _extension_signatures(name, specs)
        if resolved.kind is CallableKind.MODULE_DEFINITION:
            binding = resolved.target
            return index._record_signatures(binding.record, name, definition=binding.definition.name,
                                            snapshot=binding.snapshot)
        if resolved.kind is CallableKind.LIBRARY:
            binding = resolved.target
            return index._record_signatures(binding.record, name, definition=binding.canonical_name)
        return names[''].get(name, ())

    return signatures


def _receiver_owns_namespace_name(context: _ReceiverContext) -> bool:
    """A lexical receiver binding takes precedence over an imported qualifier."""
    receiver, _, _, function, _, _ = context
    path = annotation_path(receiver)
    return bool(function is not None and path and
                path[0] in collect_function_lexical_inventory(function).owned_names)


def _straight_line_result(
    context: _ReceiverContext, names: _SymbolTables, bare_signatures: _SignatureLookup,
) -> Signature | None:
    """Track only definite named bindings, invalidating ambiguous assignments."""
    receiver, _, _, function, prior, _ = context
    bindings = {}
    shadowed = set()
    if function is not None:
        shadowed.update(collect_function_lexical_inventory(function).owned_names)
    def schema(expr: ast.expr) -> Signature | None:
        """Look up a definite local binding or a declared call schema."""
        if isinstance(expr, ast.Name):
            return bindings.get(expr.id)
        return _call_result_signature(expr, names, shadowed, bare_signatures)
    for statement in prior:
        if isinstance(statement, ast.Assign) and len(statement.targets) == 1 and isinstance(statement.targets[0], ast.Name):
            target = statement.targets[0].id
            selected = schema(statement.value)
            bindings.pop(target, None)
            shadowed.add(target)
            if selected is not None:
                bindings[target] = selected
        elif isinstance(statement, (ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.Pass)):
            continue
        else:
            # Do not infer a receiver after a branch, mutation, or unknown rebinding.
            bindings.clear()
            shadowed.update(node.id for node in ast.walk(statement) if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)))
        if any(isinstance(node, ast.NamedExpr) for node in ast.walk(statement)):
            bindings.clear()
            shadowed.update(node.target.id for node in ast.walk(statement) if isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name))
    return schema(receiver)


def _resolved_receiver(context: _ReceiverContext, index: SymbolIndex) -> _ResolvedReceiver | None:
    """Use the existing pure compiler on a complete, straight-line receiver fragment."""
    receiver, _, module_prior, function, prior, owner = context
    allowed = (ast.ImportFrom, ast.FunctionDef, ast.ClassDef, ast.Assign, ast.Pass)
    if any(not isinstance(statement, allowed) for statement in module_prior):
        return None
    if any(not isinstance(statement, (ast.Assign, ast.Pass)) for statement in prior) and function is not None:
        return None
    # No loops, branches, mutation, or incomplete expressions are executed by the editor.
    probe = 'nodeforge_editor_probe'
    used = {node.id for statement in [*module_prior, *prior, receiver] for node in ast.walk(statement) if isinstance(node, ast.Name)}
    while probe in used:
        probe += '_'
    assignment = ast.Assign(targets=[ast.Name(id=probe, ctx=ast.Store())], value=receiver)
    session = SourceCallableSession(resolved_environment=index.environment)
    identity = GroupCompilationIdentity(None, 'editor', 'editor', 'editor')
    try:
        if function is None:
            module = ast.Module(body=[*module_prior, assignment], type_ignores=[])
            source = ast.unparse(ast.fix_missing_locations(module))
            prepared = analyze_group_source(source, compilation_identity=identity,
                                            resolved_environment=index.environment, source_callable_session=session)
            statements = prepared.body.statements
        else:
            # Prepare the containing typed function with only its complete preceding body.
            # The probe is the final structural assignment, followed by a scalar return.
            probe_fn = ast.FunctionDef(name=function.name, args=function.args,
                                      body=[*prior, assignment, ast.Return(value=ast.Constant(value=0))],
                                      decorator_list=[], returns=None, type_comment=None, type_params=[])
            declaration = probe_fn
            name = function.name
            if owner is not None:
                declaration = copy.copy(owner)
                declaration.body = [probe_fn if member is function else member for member in owner.body]
                name = f"{owner.name}.{function.name}"
            module = ast.Module(body=[*module_prior, declaration], type_ignores=[])
            source = ast.unparse(ast.fix_missing_locations(module))
            snapshot = parse_source_module(source, ModuleId('ROOT_TEXT', 'editor'))
            environment, constants = session.callable_environment_for_module(snapshot)
            definition = snapshot.definition_ref(name)
            function_id = module_definition_function_id(definition, '[]')
            prepared = session.prepare_definition(function_id=function_id, identity=identity,
                fn=snapshot.definition(definition), callable_environment=environment,
                compile_time_values=constants, helper_namespace='editor', source_module=snapshot)
            statements = prepared.group.body.statements[:-1]
        if not statements or not isinstance(statements[-1], (IRAssign, IRBindLeaves)):
            return None
        return statements[-1].value.result, session
    except InternalCompilerError:
        raise
    except (CompileError, OSError, SyntaxError, ValueError, TypeError, KeyError):
        return None


def _resolved_dynamic_outputs(resolved: _ResolvedReceiver | None) -> tuple[Output, ...]:
    """Display dynamic result types without treating classes as raw Bundle sockets."""
    if not resolved:
        return ()
    result, _ = resolved
    def label(typ: RuntimeType) -> str:
        """Display a nominal name or an ordinary runtime type token."""
        return typ.name if isinstance(typ, ClassType) else typ.value.title()
    if isinstance(result, IRValue):
        return (Output("Value", label(result.typ)),)
    if isinstance(result, IRNamedOutputs):
        return tuple(Output(key, label(value.typ), key) for key, value in result.items)
    return ()


def _resolved_class_members(resolved: _ResolvedReceiver | None) -> tuple[ClassLayout, ClassDeclaration] | None:
    """Return fields and private instance methods of a known nominal receiver."""
    if not resolved:
        return None
    result, session = resolved
    if not isinstance(result, IRValue) or not isinstance(result.typ, ClassType):
        return None
    try:
        layout = session.resolve_class_layout(result.typ)
        declaration = session.module_snapshots[result.typ.module].classes[result.typ.name]
    except InternalCompilerError:
        raise
    except (CompileError, KeyError):
        return None
    return layout, declaration


def _tokens_before(source: str, offset: int) -> Iterator[tokenize.TokenInfo]:
    """Yield tokens from the incomplete source prefix, ignoring tokenizer EOF errors."""
    text = source[:offset]
    try:
        yield from tokenize.generate_tokens(io.StringIO(text).readline)
    except (tokenize.TokenError, IndentationError):
        return


@dataclass
class _CallFrame:
    """Track one open delimiter and its completed call argument state."""

    open: str
    name: str | None
    root_output: bool
    arg_start: int
    open_position: int
    position: int = 0
    used: set[str] = field(default_factory=set)

    def advance(self, source: str, position: int) -> None:
        """Record a completed keyword before advancing to the next argument segment."""
        segment = source[self.arg_start:position]
        previous = re.match(r"\s*([A-Za-z_]\w*)\s*=", segment)
        if previous:
            self.used.add(previous.group(1))
        self.position += 1
        self.arg_start = position + 1


class _CursorAssistance:
    """Own tokens, call frames and completion results for one immutable source query."""

    def __init__(
        self, source: str, line: int, column: int, index: SymbolIndex, *, manual: bool,
    ) -> None:
        """Retain the caller-owned symbol index and raw caret coordinates for one query."""
        self.source = source
        self.line = line
        self.column = column
        self.index = index
        self.manual = manual

    def _assistance(
        self, candidates: tuple[Suggestion, ...], signatures: tuple[Signature, ...],
        active_parameter: int, replace_start: int,
    ) -> Assistance:
        """Replace a complete identifier, including its right-hand suffix and existing keyword equals."""
        end = self.column
        if candidates:
            end += len(re.match(r"\w*", self.lines[self.line][self.column:]).group())
            if all(item.kind == 'parameter' for item in candidates):
                equals = re.match(r'[^\S\n]*=', self.lines[self.line][end:])
                if equals:
                    end += len(equals.group())
        return Assistance(candidates, signatures, active_parameter, replace_start, end, self.line)

    def _capture_cursor(self) -> bool:
        """Capture line offsets and prefix tokens only after validating the caret line."""
        self.lines = self.source.split("\n")
        if not 0 <= self.line < len(self.lines):
            return False
        self.column = min(self.column, len(self.lines[self.line]))
        self.starts = [0]
        for item in self.lines:
            self.starts.append(self.starts[-1] + len(item) + 1)
        self.offset = self.starts[self.line] + self.column
        self.prefix = self.source[:self.offset]
        self.tokens = list(_tokens_before(self.source, self.offset))
        return True

    def _tokens_block_query(self) -> bool:
        """Reject comment and string positions before resolving any symbols."""
        for token in self.tokens:
            if token.start[0] - 1 > self.line:
                continue
            if token.type == tokenize.COMMENT and token.end[0] - 1 == self.line:
                return True
            if token.type == tokenize.ERRORTOKEN and token.string in {"'", '"'}:
                # An unmatched quote before the caret is an incomplete string.
                return True
            if token.type == tokenize.STRING:
                first = self.starts[token.start[0] - 1] + token.start[1]
                last = self.starts[token.end[0] - 1] + token.end[1]
                if first <= self.offset < last:
                    return True
        return False

    def _tail_has_open_quote(self) -> bool:
        """Check the untokenized tail for an unfinished quoted string."""
        last_token_end = 0
        if self.tokens:
            last = self.tokens[-1]
            if 0 < last.end[0] <= len(self.lines):
                last_token_end = self.starts[last.end[0] - 1] + last.end[1]
        quote = None
        escaped = False
        for character in self.prefix[last_token_end:]:
            if quote:
                if escaped:
                    escaped = False
                elif character == "\\":
                    escaped = True
                elif character == quote:
                    quote = None
            elif character in {"'", '"'}:
                quote = character
            elif character == "#":
                break
        return bool(quote)

    def _import_assistance(self) -> Assistance | None:
        """Resolve import syntax independently and retain its precedence over Core names."""
        line_prefix = self.lines[self.line][:self.column]
        if re.match(r"\s*from\b", line_prefix):
            members = re.fullmatch(
                r"\s*from\s+(packages|(?:local|examples)(?:\.[A-Za-z_]\w*)*)\s+import\b\s*(.*)",
                line_prefix,
            )
            paths = re.fullmatch(r"\s*from\s+((?:local|examples)(?:\.[A-Za-z_]\w*)*)\.([A-Za-z_]\w*)?", line_prefix)
            roots = re.fullmatch(r"\s*from\s+([A-Za-z_]\w*)?", line_prefix)
            partial = ""
            available = set()
            try:
                if members:
                    module, tail = members.groups()
                    earlier, _, partial = tail.rpartition(',')
                    partial = partial.lstrip()
                    if re.fullmatch(r"(?:[A-Za-z_]\w*)?", partial):
                        used = {part.strip().split()[0] for part in earlier.split(',') if part.strip()}
                        available = self.index.import_names(module) - used
                    else:
                        partial = ""
                elif paths:
                    module, partial = paths.groups()
                    partial = partial or ""
                    available = self.index.import_paths(module)
                elif roots:
                    partial = roots.group(1) or ""
                    available = {"local", "examples", "packages"}
            except (CompileError, OSError):
                pass
            candidates = tuple(Suggestion(name, name, "import") for name in sorted(available)
                               if name.startswith(partial) and name != partial)
            return self._assistance(candidates, (), 0, self.column - len(partial))

    def _bare_signatures(self, name: str) -> tuple[Signature, ...]:
        """Reuse one declaration-only bare signature lookup within this query."""
        if name == "input":
            return _root_input_signatures()
        declared = self.names[''].get(name, ())
        if declared and declared[0].result_kind == "class":
            return declared
        if self.lookup is None:
            self.lookup = _bare_signature_lookup(self.source, self.names, self.index)
        return self.lookup(name)

    def _capture_frames(self) -> None:
        """Track nested delimiters and completed arguments without parsing incomplete source."""
        self.frames: list[_CallFrame] = []
        for tok in self.tokens:
            if tok.type != tokenize.OP:
                continue
            position = self.starts[tok.start[0] - 1] + tok.start[1]
            if tok.string in "([{":
                before = self.source[:position]
                match = re.search(r"([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\s*$", before)
                name = match.group(1) if tok.string == "(" and match else None
                if name and re.search(r"\bdef\s+" + re.escape(name) + r"\s*$", before.rsplit("\n", 1)[-1]):
                    name = None
                root_output = name == "output" and not self.frames and re.fullmatch(r"output\s*", before.rsplit("\n", 1)[-1]) is not None
                self.frames.append(_CallFrame(open=tok.string, name=name, root_output=root_output,
                                              arg_start=position + 1, open_position=position))
            elif tok.string in ")]}":
                if self.frames:
                    self.frames.pop()
            elif tok.string == "," and self.frames and self.frames[-1].open == "(":
                self.frames[-1].advance(self.source, position)

    def _resolve_call_signatures(self, frame: _CallFrame) -> None:
        """Resolve root directives and namespace calls before applying lexical receiver shadowing."""
        # The caller selects only frames carrying a callable name.
        path = cast(str, frame.name).split(".")
        self.signatures = (_root_output_signatures() if frame.root_output else
                      self._bare_signatures(path[0]) if len(path) == 1 else
                      self.names.get(".".join(path[:-1]), {}).get(path[-1], ()))
        before_call = self.source[:frame.open_position].rstrip()
        # Chained receivers end in a dotted method name even when the
        # preceding call cannot match a simple path. A lexical receiver
        # takes priority over a namespace with the same spelling.
        context = _receiver_context(before_call, self.frames[:self.frames.index(frame)], self.source)
        if context is not None:
            shadowed = _receiver_owns_namespace_name(context)
            if not self.signatures or len(path) == 1 or shadowed:
                owner = _resolved_class_members(_resolved_receiver(context, self.index))
                if owner is not None:
                    method = owner[1].methods.get(context[1])
                    self.signatures = (_method_signature(method, method.name),) if method is not None else ()
                elif shadowed or len(path) == 1:
                    self.signatures = ()
        elif len(path) == 1 and re.search(r"\.\w+$", before_call):
            # A truncated receiver must never acquire a bare function's signature.
            self.signatures = ()

    def _call_assistance(self) -> Assistance | None:
        """Select the active argument and offer unused keywords in their original signature order."""
        frame = next((item for item in reversed(self.frames) if item.name), None)
        self.signatures: tuple[Signature, ...] = ()
        self.active_parameter: int = 0
        if frame is not None:
            self._resolve_call_signatures(frame)
            self.active_parameter = frame.position
            segment = self.prefix[frame.arg_start:]
            named = re.match(r"\s*([A-Za-z_]\w*)\s*=", segment)
            used = set(frame.used)
            if named:
                used.add(named.group(1))
                for signature in self.signatures:
                    for i, parameter in enumerate(signature.parameters):
                        if parameter.keyword == named.group(1):
                            self.active_parameter = i
                            break
            if self.signatures and not named:
                partial_match = re.fullmatch(r"\s*([A-Za-z_]\w*)?", segment)
                if partial_match:
                    partial = partial_match.group(1) or ""
                    seen = {}
                    for signature in self.signatures:
                        for parameter in signature.parameters:
                            key = parameter.keyword
                            if key and key not in used and key.startswith(partial):
                                seen[key] = Suggestion(key + "=", key + "=", "parameter", parameter.label())
                    candidates = tuple(seen.values())
                    return self._assistance(candidates, self.signatures, self.active_parameter, self.column - len(partial))

    def _class_receiver_assistance(
        self, class_members: tuple[ClassLayout, ClassDeclaration], partial: str,
    ) -> Assistance:
        """Project class fields and methods in their declaration order."""
        layout, declaration = class_members
        fields = tuple(Suggestion(field.name, field.name, "field", ast.unparse(source.annotation))
                       for field, source in zip(layout.fields, declaration.fields)
                       if field.name.startswith(partial) and field.name != partial)
        methods = tuple(Suggestion(name, name, "function", _return_preview(_method_signature(fn, name)))
                        for name, fn in declaration.methods.items()
                        if name.startswith(partial) and name != partial)
        return self._assistance(fields + methods, self.signatures, self.active_parameter, self.column - len(partial))

    def _result_receiver_assistance(
        self, signature: Signature, resolved: _ResolvedReceiver | None, partial: str,
    ) -> Assistance:
        """Project static or dynamically resolved named outputs without changing active call help."""
        outputs = signature.outputs
        if signature.result_kind == 'dynamic':
            outputs = _resolved_dynamic_outputs(resolved)
            if outputs:
                signature = replace(signature, outputs=outputs,
                                    result_kind="named" if outputs[0].key is not None else "positional")
            if not self.signatures:
                self.signatures = (signature,)
        candidates = tuple(Suggestion(output.key, output.key, 'field', output.typ)
                           for output in outputs if is_exact_attribute_key(output.key)
                           and output.key.startswith(partial) and output.key != partial)
        return self._assistance(candidates, self.signatures, self.active_parameter, self.column - len(partial))

    def _receiver_assistance(self) -> Assistance | None:
        """Prefer lexical receivers, then class members and declared result projections."""
        receiver_context = _receiver_context(self.prefix, self.frames, self.source)
        if receiver_context is not None:
            receiver, partial, module_prior, function, prior, _ = receiver_context
            signature = _straight_line_result(receiver_context, self.names, self._bare_signatures)
            # Existing static named-result and namespace completion needs no
            # semantic probe. Other receivers may be nominal class instances.
            qualifier = ast.unparse(receiver)
            resolved = None
            shadowed = _receiver_owns_namespace_name(receiver_context)
            if ((signature is None or signature.result_kind == "dynamic")
                    and (qualifier not in self.names or signature is not None or shadowed)):
                resolved = _resolved_receiver(receiver_context, self.index)
            class_members = _resolved_class_members(resolved)
            if class_members is not None:
                return self._class_receiver_assistance(class_members, partial)
            if signature is not None:
                return self._result_receiver_assistance(signature, resolved, partial)
            if shadowed and qualifier in self.names:
                return self._assistance((), self.signatures, self.active_parameter, self.column - len(partial))

    def _namespace_assistance(self) -> Assistance:
        """Complete namespace or bare names using the exact caret replacement range."""
        suffix = self.prefix.split("\n")[-1]
        match = re.search(r"(?<![\w.])(?:([A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*)\.)?([A-Za-z_]\w*)?$", suffix)
        if match:
            qualifier, partial = match.groups()
            partial = partial or ""
            table = self.names.get(qualifier or "", {})
            if qualifier is not None or len(partial) >= 2 or self.manual:
                candidates = tuple(
                    Suggestion(name, name, "function", _return_preview(sigs[0]) if sigs else "")
                    for name, sigs in sorted(table.items()) if name.startswith(partial) and name != partial
                )
                if qualifier is None and not self.frames and suffix == partial and "output".startswith(partial) and partial != "output":
                    candidates += (Suggestion("output", "output", "function", "Top-level only · Geometry"),)
                return self._assistance(candidates, self.signatures, self.active_parameter, self.column - len(partial))
        return Assistance((), self.signatures, self.active_parameter, self.column, self.column, self.line)

    def resolve(self) -> Assistance:
        """Resolve one query in the established lexical, import, call and receiver precedence."""
        if not self._capture_cursor():
            return Assistance()
        if self._tokens_block_query() or self._tail_has_open_quote():
            return Assistance(line=self.line)
        selected = self._import_assistance()
        if selected is not None:
            return selected
        self.names: _SymbolTables = self.index.symbols(self.source)
        self.lookup: _SignatureLookup | None = None
        self._capture_frames()
        selected = self._call_assistance()
        if selected is not None:
            return selected
        selected = self._receiver_assistance()
        if selected is not None:
            return selected
        return self._namespace_assistance()


def cursor_assistance(source: str, line: int, column: int, index: SymbolIndex, *, manual: bool = False) -> Assistance:
    """Return member/name/keyword completions and signature help at the caret.

    Token depth, rather than comma counting in raw text, identifies the current
    argument even with nested calls, lists and strings. Parsing incomplete
    Python is intentionally not required.
    """
    return _CursorAssistance(source, line, column, index, manual=manual).resolve()
