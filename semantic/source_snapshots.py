"""Immutable source declaration records retaining original AST identities."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Mapping

from ..core.class_types import ClassType
from ..core.compiler_identities import ModuleId, SourceDefinitionRef
from ..core.errors import CompileError


@dataclass(frozen=True)
class ClassDeclaration:
    """Capture AST fields and methods in declaration order for one source revision."""

    typ: ClassType
    fields: tuple[ast.AnnAssign, ...]
    methods: Mapping[str, ast.FunctionDef]

    def __post_init__(self) -> None:
        """Freeze source members without copying or executing their ASTs."""
        object.__setattr__(self, "fields", tuple(self.fields))
        object.__setattr__(self, "methods", MappingProxyType(dict(self.methods)))


@dataclass(frozen=True)
class SourceModuleSnapshot:
    """One validated text revision with its source declarations and statements.

    ``compile_time_candidates`` identifies syntactic assignment candidates;
    the residualizer alone decides which statements have no runtime effect.
    All other AST collections refer to nodes in the same ``tree`` object.
    """

    module_id: ModuleId
    source: str
    tree: ast.Module
    imports: tuple[ast.ImportFrom, ...]
    definitions: Mapping[str, ast.FunctionDef]
    compile_time_candidates: tuple[ast.Assign, ...]
    statements: tuple[ast.stmt, ...]
    classes: Mapping[str, ClassDeclaration] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Reject snapshots assembled from inconsistent declaration references."""
        if not isinstance(self.module_id, ModuleId):
            raise TypeError("SourceModuleSnapshot.module_id must be ModuleId")
        if not isinstance(self.source, str) or not isinstance(self.tree, ast.Module):
            raise TypeError("SourceModuleSnapshot needs source text and its AST module")
        if any(fn.name != name or fn not in self.tree.body for name, fn in self.definitions.items()):
            raise ValueError("Snapshot definitions must reference declared AST nodes")
        object.__setattr__(self, "definitions", MappingProxyType(dict(self.definitions)))
        object.__setattr__(self, "classes", MappingProxyType(dict(self.classes)))

    def definition(self, ref: SourceDefinitionRef) -> ast.FunctionDef:
        """Recover an exact free or class-owned declaration from its canonical path."""
        if ref.module != self.module_id:
            raise CompileError("Definition belongs to a different module")
        parts = ref.name.split(".")
        if len(parts) == 1:
            fn = self.definitions.get(parts[0])
        else:
            declaration = self.classes.get(parts[0])
            fn = None if declaration is None else declaration.methods.get(parts[1])
        if fn is None:
            raise CompileError(f"Unknown function {ref.name!r} in module {self.module_id.origin!r}")
        return fn

    def definition_ref(self, name: str) -> SourceDefinitionRef:
        """Return the stable identity of a declaration in this snapshot."""
        ref = SourceDefinitionRef(self.module_id, name)
        self.definition(ref)
        return ref
