"""Catalog and package UI lists and their Scene collection projections."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from bpy.types import Context, UILayout, bpy_prop_collection
    from .properties import NF_Properties, NF_FunctionItem, NF_PackageItem

from pathlib import Path

from bpy.types import UIList

from ..environment import packages
from ..environment.catalog import structural_examples_records
from ..environment.local_sources import ensure_local_catalog_dir, local_browser_records

from collections import Counter


_PACKAGE_BOOTSTRAP_ERRORS: tuple[str, ...] = ()


def _package_display_name(identifier: str) -> str:
    """Remove only the NodeForge vendor prefix from a displayed package ID."""
    return identifier.removeprefix("nodeforge.")


class NF_UL_function_library(UIList):
    """Draw available function-library entries in the N-panel."""

    def draw_item(
        self, context: "Context", layout: "UILayout", data: "NF_Properties", item: "NF_FunctionItem", icon: int,
        active_data: "NF_Properties", active_propname: str, index: int,
    ) -> None:
        """Draw one catalog entry while keeping Local folders selectable."""
        row = layout.row(align=True)
        kind = getattr(item, "kind", "")
        if kind in {"folder", "linked_folder"}:
            row.label(text=item.name, icon='FILE_FOLDER')
            op = row.operator(
                "nf.open_local_folder",
                text="",
                icon='FORWARD',
                emboss=False,
            )
            op.path = item.path
            return
        if kind in {"missing_linked_folder", "missing_linked_script"}:
            row.label(text=item.name, icon='ERROR')
            return
        if kind == "linked_script":
            row.label(text=item.name, icon='LINKED')
            return
        row.label(
            text=getattr(item, "source_label", "") or item.name,
            icon='CONSOLE' if kind in {'runtime', 'extension', 'native'} or item.path.endswith('.py') else 'NODETREE',
        )
        if getattr(item, "package_id", ""):
            right = row.row(align=True)
            right.alignment = 'RIGHT'
            right.label(text=_package_display_name(item.package_id))


class NF_UL_packages(UIList):
    """Draw installed NodeForge packages."""

    def draw_item(
        self, context: "Context", layout: "UILayout", data: "NF_Properties", item: "NF_PackageItem", icon: int,
        active_data: "NF_Properties", active_propname: str, index: int,
    ) -> None:
        """Draw one installed package or invalid package diagnostic."""
        row = layout.row(align=True)
        label = _package_display_name(item.id or item.package_id or item.name)
        icon_name = 'ERROR' if item.invalid_reason else 'INFO' if item.compatibility_warning else 'PACKAGE'
        row.label(text=label, icon=icon_name)
        right = row.row(align=True)
        right.alignment = 'RIGHT'
        right.label(text=item.version)


def _refresh_package_items(props: "NF_Properties") -> int:
    """Reload active and invalid package records into the Scene collection."""
    old_index = getattr(props, "package_index", 0)
    old_id = ""
    if 0 <= old_index < len(props.package_items):
        old_id = props.package_items[old_index].package_id
    props.package_items.clear()
    for record in packages.active_package_records(include_invalid=True):
        item = props.package_items.add()
        if isinstance(record, packages.PackageDiagnostic):
            item.id = record.package_id
            item.package_id = record.package_id
            item.name = record.name or record.package_id
            item.version = record.version
            item.origin = record.origin
            item.status = "invalid"
            item.path = record.path
            item.compatibility_warning = ""
            item.invalid_reason = record.message
            continue
        manifest = record.manifest
        item.id = manifest.package_id
        item.package_id = manifest.package_id
        item.name = manifest.name
        item.version = manifest.version
        item.origin = str(record.state_record.get("origin") or manifest.origin)
        item.status = "installed"
        item.path = str(manifest.root)
        item.invalid_reason = ""
        item.compatibility_warning = packages.package_compatibility_warning(manifest)
    props.package_index = 0
    if old_id:
        for index, item in enumerate(props.package_items):
            if item.package_id == old_id:
                props.package_index = index
                break
    return len(props.package_items)


def _selected_package_item(props: "NF_Properties | None") -> "NF_PackageItem | None":
    """Return the selected installed package row, or None."""
    if props is None:
        return None
    index = getattr(props, "package_index", 0)
    if 0 <= index < len(props.package_items):
        return props.package_items[index]
    return None


def _items_for_namespace(props: "NF_Properties", namespace: str) -> "tuple[bpy_prop_collection[NF_FunctionItem], str]":
    """Return the UI collection/index pair for a library namespace."""
    if namespace == "examples":
        return props.example_items, "example_index"
    if namespace == "local":
        return props.local_items, "local_index"
    raise ValueError(f"Unknown library namespace: {namespace}")


def _managed_local_browser_directory(props: "NF_Properties | None") -> Path | None:
    """Return the current managed Local directory, or None inside an external source."""
    root = ensure_local_catalog_dir().resolve()
    raw = getattr(props, "local_browser_path", "") if props is not None else ""
    if not raw:
        return root
    current = Path(raw).expanduser().resolve(strict=False)
    try:
        current.relative_to(root)
    except ValueError:
        return None
    return current if current.is_dir() else root


def _refresh_catalog_items(props: "NF_Properties", namespace: str) -> int:
    """Reload one catalog folder into its Scene collection property."""
    items, index_prop = _items_for_namespace(props, namespace)
    old_index = getattr(props, index_prop)
    old_name = ""
    old_path = ""
    old_kind = ""
    old_package_id = ""
    if 0 <= old_index < len(items):
        old_name = items[old_index].name
        old_path = getattr(items[old_index], "path", "")
        old_kind = getattr(items[old_index], "kind", "")
        old_package_id = getattr(items[old_index], "package_id", "")
    items.clear()
    if namespace == "local":
        records = local_browser_records(getattr(props, "local_browser_path", ""))
        props.local_browser_managed = _managed_local_browser_directory(props) is not None
    else:
        records = [record.as_dict() for record in structural_examples_records()]
    duplicate_names = Counter(record.get("name", "") for record in records) if namespace == "examples" else {}
    for record in records:
        item = items.add()
        item.name = record.get("name", "")
        item.kind = record.get("kind", "")
        item.path = record.get("path", "")
        item.folder_path = record.get("folder_path", "")
        if hasattr(item, "package_id"):
            item.package_id = record.get("package_id", "")
            item.package_name = record.get("package_name", "")
        if hasattr(item, "root_path"):
            item.root_path = str(record.get("root_path", ""))
            # File rows show their own names; qualify duplicate Examples only.
            label = ""
            if namespace == "examples" and duplicate_names[record.get("name", "")] > 1:
                label = "/".join(part for part in (record.get("folder_path", ""), record.get("name", "")) if part)
            item.source_label = label
            item.managed = bool(record.get("managed", False))
    setattr(props, index_prop, 0)
    if old_name:
        for index, item in enumerate(items):
            if namespace == "local":
                if item.name == old_name and item.path == old_path and item.kind == old_kind:
                    setattr(props, index_prop, index)
                    break
            elif (item.name == old_name and item.path == old_path
                  and getattr(item, "package_id", "") == old_package_id):
                setattr(props, index_prop, index)
                break
    return len(records)


def _selected_catalog_item(props: "NF_Properties | None", namespace: str) -> "NF_FunctionItem | None":
    """Return the selected catalog-library item, or None."""
    if props is None:
        return None
    items, index_prop = _items_for_namespace(props, namespace)
    index = getattr(props, index_prop)
    if 0 <= index < len(items):
        return items[index]
    return None
