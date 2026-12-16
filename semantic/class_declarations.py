"""Source-owned record declarations and selective type resolution helpers."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping

from ..errors import CompileError
from ..result_keys import validate_named_result_key
from .class_types import ClassType
from .constants import TYPE_TOKEN_NAMES, _ALLOWED_CONSTS
from .builtin_registry import BUILTIN_NAMES


@dataclass(frozen=True)
class ClassDeclaration:
    """Capture AST fields and methods in declaration order for one source revision."""

    typ: ClassType
    fields: tuple[ast.AnnAssign, ...]
    methods: Mapping[str, ast.FunctionDef]

    def __post_init__(self):
        """Freeze source members without copying or executing their ASTs."""
        object.__setattr__(self, "fields", tuple(self.fields))
        object.__setattr__(self, "methods", MappingProxyType(dict(self.methods)))


def annotation_path(annotation):
    """Return the qualified identifier path of a type annotation, or None."""
    if isinstance(annotation, ast.Name):
        return (annotation.id,)
    if isinstance(annotation, ast.Attribute):
        parent = annotation_path(annotation.value)
        if parent is not None:
            return (*parent, annotation.attr)
    return None


def parse_class_declaration(node: ast.ClassDef, module) -> ClassDeclaration:
    """Capture only ordered annotated instance fields and ordinary methods."""
    from .function_signatures import validate_function_parameters
    reserved = set(TYPE_TOKEN_NAMES) | set(_ALLOWED_CONSTS) | set(BUILTIN_NAMES) | {"output", "store", "panel", "input"}
    if node.name in reserved or node.decorator_list or node.bases or node.keywords or getattr(node, "type_params", ()):
        raise CompileError(f"Invalid class declaration {node.name!r} at line {node.lineno}")
    typ = ClassType(module, node.name)
    fields = []
    methods = {}
    names = set()
    for member in node.body:
        if isinstance(member, ast.AnnAssign) and isinstance(member.target, ast.Name) and member.simple:
            name = member.target.id
            try:
                validate_named_result_key(name)
            except ValueError as exc:
                raise CompileError(f"Invalid field {name!r} in {node.name}: {exc}") from exc
            if name == "Type" or annotation_path(member.annotation) is None:
                raise CompileError(f"Invalid field {name!r} in {node.name} at line {member.lineno}")
            fields.append(member)
        elif isinstance(member, ast.FunctionDef):
            name = member.name
            if member.decorator_list or getattr(member, "type_params", ()) or (name.startswith("__") and name.endswith("__")):
                raise CompileError(f"Unsupported method declaration {node.name}.{name} at line {member.lineno}")
            validate_function_parameters(member, allow_class_annotations=True, self_type=typ)
            methods[name] = member
        else:
            raise CompileError(f"Class {node.name} supports annotated fields and methods only at line {member.lineno}")
        if name in names:
            raise CompileError(f"Duplicate class member {node.name}.{name} at line {member.lineno}")
        names.add(name)
    if not fields:
        raise CompileError(f"Class {node.name} must declare at least one field")
    return ClassDeclaration(typ, tuple(fields), methods)

def resolve_visible_class(path, class_types, local_namespaces, package_namespaces, session):
    """Resolve constructor/type spelling against already selected namespace owners."""
    from .source_bindings import SourceModuleNamespaceBinding, LocalDirectoryNamespaceBinding
    from ..local_index import LocalDirectoryCandidate
    if not path:
        return None
    first, *rest = path
    if not rest:
        return class_types.get(first)
    package = package_namespaces.get(first)
    if package is not None:
        namespace = package.namespace
        # Ordinary callable paths are not class references.
        member = ".".join(rest)
        if len(rest) == 1 and not any(typ.name == member for typ in namespace.class_exports.values()):
            return None
        if len(rest) > 1 and member not in namespace.class_exports:
            return None
        typ = namespace.find_class(member)
        if typ is not None:
            session.module_snapshots.setdefault(typ.module, namespace.source_modules[typ.module])
        return typ
    binding = local_namespaces.get(first)
    if isinstance(binding, SourceModuleNamespaceBinding) and len(rest) == 1:
        decl = binding.snapshot.classes.get(rest[0])
        return None if decl is None else decl.typ
    if isinstance(binding, LocalDirectoryNamespaceBinding) and len(rest) >= 2:
        record = binding.directory
        for name in rest[:-1]:
            if not isinstance(record, LocalDirectoryCandidate):
                return None
            record = binding.index_snapshot.resolve_member(record, name)
        if getattr(record, "source_path", None) is None or record.source_path.suffix != ".nf":
            return None
        snapshot = session.capture_source_module(record)
        decl = snapshot.classes.get(rest[-1])
        return None if decl is None else decl.typ
    return None


def bind_constructor_arguments(call, layout):
    """Use the ordinary exact source binder with ordered field contracts."""
    from .callable_contracts import SourceCallableParameter, bind_unified_source_arguments
    parameters = tuple(SourceCallableParameter(
        index, field.name, field.name, field.name, field.typ, True, field.has_default,
    ) for index, field in enumerate(layout.fields))
    if any(isinstance(arg, ast.Starred) for arg in call.args):
        raise CompileError(f"{layout.typ.name}() does not support starred arguments")
    return bind_unified_source_arguments(
        parameters, tuple(call.args), tuple((item.arg, item.value) for item in call.keywords),
        function_name=layout.typ.name,
    )

def class_store_target(target):
    """Extract the existing root name and nonempty field path of a store target."""
    path = annotation_path(target)
    if path is None or len(path) < 2:
        raise CompileError("Class field assignment requires a name-rooted attribute path")
    return path[0], path[1:]


class ClassStoreExpression(ast.expr):
    """Internal expression for one transactionally analyzed functional field store."""
    _fields = ("root", "value")

    def __init__(self, target, value):
        name, self.path = class_store_target(target)
        self.root = ast.copy_location(ast.Name(id=name, ctx=ast.Load()), target)
        self.value = value
        ast.copy_location(self, target)
