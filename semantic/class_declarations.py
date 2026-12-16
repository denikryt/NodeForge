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
