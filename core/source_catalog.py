"""Shared catalog records, canonical source identities and ambiguity diagnostics."""

from __future__ import annotations

from collections.abc import Iterable

import keyword
import os
import re
from dataclasses import dataclass
from pathlib import Path

from .errors import CompileError


@dataclass(frozen=True)
class LibraryEntryRecord:
    """One concrete source/native file that exposes a public catalog name."""

    namespace: str
    name: str
    kind: str
    path: Path
    source_path: Path | None = None
    module_path: Path | None = None
    interface_path: Path | None = None
    folder_path: str = ""
    package_id: str = ""
    package_name: str = ""
    package_version: str = ""
    source_origin: str = ""

    def as_dict(self) -> dict[str, str]:
        """Return a UI/test-friendly dictionary representation."""
        return {
            "namespace": self.namespace,
            "name": self.name,
            "kind": self.kind,
            "path": str(self.path),
            "folder_path": self.folder_path,
            "package_id": self.package_id,
            "package_name": self.package_name,
            "package_version": self.package_version,
        }


def _is_valid_function_name(name: str) -> bool:
    """Return True when a file/directory stem can be called as a Python-like function."""
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", name or ""))


def _is_public_function_name(name: str) -> bool:
    """Return True for callable names exposed to user imports."""
    return _is_valid_function_name(name) and not name.startswith("_")


def _canonical_path(path: Path | str) -> Path:
    """Resolve a physical source path without requiring the target to exist."""
    return Path(path).expanduser().resolve(strict=False)


def _path_key(path: Path | str) -> str:
    """Return the platform-normalized canonical pathname identity."""
    return os.path.normcase(str(_canonical_path(path)))


def is_public_local_name(name: str) -> bool:
    """Require an entire public ASCII identifier usable in Python import syntax."""
    return _is_public_function_name(name) and name.isidentifier() and not keyword.iskeyword(name)


def ambiguous_callable_error(
    name: str, labels: Iterable[str], suggestions: Iterable[str] = (), *, package: bool = False,
) -> CompileError:
    """Format candidate ambiguity at the shared Local/package resolution boundary."""
    if package:
        return CompileError(
            f"Ambiguous callable {name!r}: {', '.join(labels)}. "
            "Use a qualified package call or an import alias to select one candidate."
        )
    message = f"Ambiguous callable {name!r}.\n\nCandidates:\n" + "\n".join(f"  {label}" for label in labels)
    if suggestions:
        message += "\n\nUse an explicit import:\n" + "\n".join(f"  {item}" for item in suggestions)
    return CompileError(message)
