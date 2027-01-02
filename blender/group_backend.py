"""Attempt-owned native GeometryNodeTree construction and publication."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, Callable, Sequence, TypedDict, cast

if TYPE_CHECKING:
    from bpy.types import ID, NodeTree, NodesModifier
    from ..semantic.group import SemanticGroupCompilation
    from ..semantic.source_callable_session import SourceCallableSession

import bpy

from ..core.errors import CompileError, CompileRecoveryError, InternalCompilerError
from ..core.compiler_identities import GroupCompilationIdentity
from .group_build_request import BlenderGroupBuildRequest, FunctionGroupCache, FunctionGroupCacheKey
from .interface import has_named_results, _idprop_to_plain
from . import generated_resources
from .group_authority import (
    TRANSACTION_PRIVATE_PROP,
    is_authority_ineligible_group,
    mark_transaction_private,
    record_session_published_groups,
)
from ..semantic.function_instances import (
    FUNCTION_ROOT_OWNER_ID_PROP,
    FunctionCompilationTrace,
    function_group_owner_scope as make_function_group_owner_scope,
    interface_contract,
    new_root_owner_id,
    stored_fingerprint,
    stored_interface_contract,
    validate_root_owner_id,
)

from .extension_group_materializer import retire_unused_extension_groups
from .node_selection import select_new_nodes

def _remove_node_group_if_live(group: NodeTree | None, *, failures: list[Exception] | None = None) -> bool:
    """Remove the exact live group; optionally aggregate physical cleanup failure."""
    if group is None or not _node_group_is_live(group):
        return True
    try:
        bpy.data.node_groups.remove(group, do_unlink=True)
        return True
    except Exception as exc:
        if failures is not None:
            failures.append(exc)
        return False


def _node_group_is_live(group: NodeTree | None) -> bool:
    """Return True when *group* is still present in ``bpy.data.node_groups``."""
    if group is None:
        return False
    try:
        pointer = int(group.as_pointer())
    except Exception:
        pointer = id(group)
    for candidate in bpy.data.node_groups:
        try:
            if int(candidate.as_pointer()) == pointer:
                return True
        except Exception:
            if candidate is group:
                return True
    return False


def _transaction_owns_group(transaction: BlenderGroupBuildTransaction | None, group: NodeTree) -> bool:
    """Return True for temporary groups owned by the active transaction."""
    return bool(transaction is not None and hasattr(transaction, "owns_group") and transaction.owns_group(group))


def _validate_root_owner_id_uniqueness(
    root_id: str, existing_group: NodeTree | None = None, transaction: BlenderGroupBuildTransaction | None = None
) -> str:
    """Reject duplicate live root-owner identities without allocating a replacement."""
    root_id = validate_root_owner_id(root_id)
    duplicates = []
    for group in bpy.data.node_groups:
        if existing_group is not None and group is existing_group:
            continue
        if _transaction_owns_group(transaction, group):
            continue
        if is_authority_ineligible_group(group):
            continue
        candidate = group.get(FUNCTION_ROOT_OWNER_ID_PROP)
        if candidate and validate_root_owner_id(candidate) == root_id:
            duplicates.append(getattr(group, "name", "<unnamed>"))
    if duplicates:
        raise CompileError(f"Multiple root node groups share NodeForge owner ID {root_id}")
    return root_id


def _root_owner_id_for_build(
    existing_group: NodeTree | None, transaction: BlenderGroupBuildTransaction | None = None
) -> str:
    """Return the persistent or candidate root owner ID using the established rules."""
    if existing_group is not None:
        existing = existing_group.get(FUNCTION_ROOT_OWNER_ID_PROP)
        root_id = validate_root_owner_id(existing) if existing else new_root_owner_id()
    else:
        root_id = new_root_owner_id()
    return _validate_root_owner_id_uniqueness(root_id, existing_group, transaction)


def resolve_root_group_compilation_identity(
    existing_group: NodeTree | None = None, transaction: BlenderGroupBuildTransaction | None = None
) -> GroupCompilationIdentity:
    """Resolve one final durable root identity before semantic group preparation."""
    root_id = _root_owner_id_for_build(existing_group, transaction)
    owner_scope = make_function_group_owner_scope("ROOT", root_id)
    return GroupCompilationIdentity(root_id, owner_scope, owner_scope, owner_scope)



@dataclass
class _WorkingTree:
    """One native allocation and its final authority/resource obligations."""

    original: NodeTree | None
    tree: NodeTree
    final_name: str
    resource_transaction: generated_resources.GeneratedResourceTransaction | None
    old_manifest: generated_resources.ResourceManifest | None = None
    new_manifest: generated_resources.ResourceManifest | None = None
    captured_resources: tuple[tuple[generated_resources.GeneratedResourceRef, ID], ...] = ()
    ready: bool = False


class _BuildSavepoint(TypedDict):
    """Capture allocation cursors and exact materialization cache snapshots."""

    working: int
    external: int
    cache_snapshots: list[tuple[FunctionGroupCache, dict[FunctionGroupCacheKey, NodeTree]]]


def _projected_dependency_order(records: Sequence[_WorkingTree]) -> tuple[_WorkingTree, ...]:
    """Return dependency-first native working records, rejecting projected cycles."""
    by_working = {row.tree.as_pointer(): row for row in records}
    replacements = {row.original.as_pointer(): row.tree for row in records if row.original is not None}
    sorter = TopologicalSorter()
    trees = {}
    pending = [row.tree for row in reversed(records)]
    while pending:
        tree = pending.pop()
        key = tree.as_pointer()
        if key in trees:
            continue
        trees[key] = tree
        children = []
        for node in tree.nodes:
            child = getattr(node, "node_tree", None)
            if child is not None:
                children.append(replacements.get(child.as_pointer(), child))
        sorter.add(key, *(child.as_pointer() for child in children))
        pending.extend(reversed(children))

    try:
        ordered = tuple(sorter.static_order())
    except CycleError as error:
        raise CompileError("Projected native node group dependency cycle: "
                           + " -> ".join(trees[key].name for key in error.args[1])) from error
    return tuple(by_working[key] for key in ordered if key in by_working)


class BlenderGroupBuildTransaction:
    """Own nested GeometryNodeTree mutations for one outer build attempt."""

    def __init__(self) -> None:
        self._cache_owners: list[FunctionGroupCache] = []
        self._closed = False
        # Exact modifier/runtime side effects must share the group PONR.
        self._external_rollback: list[Callable[[], None]] = []
        self._binding_commit: list[Callable[[], None]] = []
        self._working: list[_WorkingTree] = []
        self._working_by_original: dict[int, _WorkingTree] = {}
        self._publication_started = False

    def working_for(self, original: NodeTree) -> NodeTree:
        """Resolve an original to its existing attempt-owned working replacement."""
        row = self._working_by_original.get(self._group_key(original))
        return row.tree if row is not None else original

    def allocate_working(
        self,
        *,
        original: NodeTree | None = None,
        name: str | None = None,
        resource_transaction: generated_resources.GeneratedResourceTransaction | None = None,
    ) -> NodeTree:
        """Register native copy/fresh allocation immediately, before fallible setup."""
        if self._closed or self._publication_started:
            raise CompileError("Native working trees require an open build attempt")
        if original is not None:
            if not _node_group_is_live(original) or is_authority_ineligible_group(original):
                raise CompileError("Working copy requires an existing authoritative node group")
            if self.working_for(original) is not original:
                raise CompileError("A native replacement is already allocated for this group")
            final_name = original.name
            tree = original.copy()
        else:
            tree = bpy.data.node_groups.new(cast(str, name), "GeometryNodeTree")
            final_name = tree.name
        row = _WorkingTree(original, tree, final_name, resource_transaction)
        self._working.append(row)
        if original is not None:
            self._working_by_original[self._group_key(original)] = row
        try:
            mark_transaction_private(tree)
            if original is not None:
                tree.use_fake_user = original.use_fake_user
                row.old_manifest = generated_resources.read_group_manifest(original)
                row.captured_resources = generated_resources.capture_owned_resource_ids(
                    original, row.old_manifest,
                )
            return tree
        except Exception as error:
            failures = self._discard_native_from(len(self._working) - 1)
            if failures:
                raise CompileRecoveryError(error, failures, phase="discard") from error
            raise

    def resources_for(self, tree: NodeTree) -> generated_resources.GeneratedResourceTransaction | None:
        """Return the one registered generation for an attempt-owned tree."""
        row = next((row for row in self._working if row.tree is tree), None)
        if row is None:
            raise CompileError("Tree has no attempt-owned resource generation")
        return row.resource_transaction

    def complete_working(
        self, tree: NodeTree, *, new_manifest: generated_resources.ResourceManifest | None = None
    ) -> None:
        """Record final readiness only after the owning builder finishes all edits."""
        row = next((row for row in self._working if row.tree is tree), None)
        if row is None or self._publication_started or self._closed:
            raise CompileError("Cannot complete a tree outside its working attempt")
        row.new_manifest = new_manifest
        row.ready = True

    def _discard_native_from(self, cursor: int) -> list[Exception]:
        """Dispose attempt allocations and resources in reverse order; return cleanup errors."""
        failures = []
        rows = self._working[cursor:]
        for row in reversed(rows):
            if row.original is not None:
                self._working_by_original.pop(self._group_key(row.original), None)
            if _remove_node_group_if_live(row.tree, failures=failures):
                self._rollback_resource_transaction(row.resource_transaction, failures)
        del self._working[cursor:]
        return failures

    def _native_readiness(self) -> tuple[_WorkingTree, ...]:
        """Validate final native IDs, names, authority and projected dependency order."""
        names = set()
        for row in self._working:
            if (not row.ready or not _node_group_is_live(row.tree)
                    or not is_authority_ineligible_group(row.tree)):
                raise CompileError("Native working tree is not ready for publication")
            if row.new_manifest is not None and generated_resources.read_group_manifest(row.tree) != row.new_manifest:
                raise CompileError("Working tree resource manifest changed before publication")
            if row.final_name in names:
                raise CompileError("Multiple working trees claim the same final name")
            names.add(row.final_name)
            if row.original is not None:
                if (not _node_group_is_live(row.original)
                        or is_authority_ineligible_group(row.original)
                        or row.original.bl_idname != row.tree.bl_idname
                        or row.original.name != row.final_name):
                    raise CompileError("Original native authority changed before publication")
            elif row.tree.name != row.final_name:
                raise CompileError("Fresh native authority name changed before publication")
        return _projected_dependency_order(self._working)

    def _remap_native(self, original: NodeTree, working: NodeTree) -> None:
        """Publish a single unchanged original through Blender's native user remap."""
        original.user_remap(working)

    def _finalize_native_authority(self, row: _WorkingTree) -> None:
        """Release the logical name and ownership of an already remapped original."""
        original = cast("NodeTree", row.original)
        mark_transaction_private(original)
        original.use_fake_user = False
        original.name = "NodeForge Retired " + uuid.uuid4().hex
        row.tree.name = row.final_name
        if row.tree.name != row.final_name:
            raise CompileError(f"Cannot finalize native authority name {row.final_name!r}")

    def _retire_native_original(self, row: _WorkingTree) -> None:
        """Remove only a demoted original with no remaining real native users."""
        original = cast("NodeTree", row.original)
        if original.users:
            raise CompileError(f"Retired original {row.final_name!r} still has native users")
        bpy.data.node_groups.remove(original, do_unlink=False)

    def _publish_native(self) -> None:
        """Publish fully built native IDs; never reverse a started remap."""
        try:
            ordered = self._native_readiness()
        except Exception as error:
            try:
                self.rollback()
            except CompileRecoveryError as cleanup:
                raise CompileRecoveryError(error, (cleanup.primary_error, *cleanup.cleanup_errors),
                                           phase="discard") from error
            raise
        pairs = tuple(row for row in ordered if row.original is not None)
        completed = []
        phase = "remap"
        try:
            self._publication_started = True
            for row in pairs:
                self._remap_native(cast("NodeTree", row.original), row.tree)
                completed.append(row.final_name)
            # All remaps completed. Make the actual live consumers' groups
            # authoritative before fallible deletion of any superseded ID.
            phase = "authority finalization"
            for row in pairs:
                self._finalize_native_authority(row)
            for row in ordered:
                del row.tree[TRANSACTION_PRIVATE_PROP]
            record_session_published_groups(row.tree for row in ordered)
            phase = "runtime binding publication"
            for action in self._binding_commit:
                action()
            self._external_rollback.clear()
            self._binding_commit.clear()
            phase = "resource ownership"
            for row in ordered:
                if row.resource_transaction is not None:
                    row.resource_transaction.mark_committed()
            phase = "original retirement"
            for row in pairs:
                self._retire_native_original(row)
            phase = "resource retirement"
            for row in ordered:
                if row.old_manifest is not None:
                    new = row.new_manifest or generated_resources.build_manifest(
                        row.old_manifest["owner_group_uuid"], [],
                    )
                    generated_resources.cleanup_previous_after_commit(
                        row.old_manifest, new, captured_ids=row.captured_resources,
                    )
            retire_unused_extension_groups()
        except Exception as error:
            failures = []
            # Even an attempted remap can have made copies/resources live. Preserve
            # these allocations and never claim the attempt was cleanly discarded.
            for row in ordered:
                tx = row.resource_transaction
                if tx is not None and not tx.committed:
                    try:
                        tx.mark_committed()
                    except Exception as exc:
                        failures.append(exc)
            raise CompileRecoveryError(error, failures, phase=phase, completed=completed,
                                       pending=[row.final_name for row in pairs
                                                if row.final_name not in completed]) from error
        finally:
            self._closed = True
            self._working.clear()
            self._working_by_original.clear()

    def register_external_cutover(self, *, rollback: Callable[[], None], commit: Callable[[], None]) -> None:
        """Register a prepared runtime installation in the existing group transaction.

        `commit` must only change prevalidated process-local references and cannot
        perform Blender operations. `rollback` restores the modifier and live
        resources before candidate node groups are destroyed.
        """
        if self._closed:
            raise RuntimeError("Cannot register runtime cutover after group commit")
        self._external_rollback.append(rollback)
        self._binding_commit.append(commit)

    @staticmethod
    def _group_key(group: NodeTree) -> int:
        """Return process-local physical identity for one Blender group."""
        try:
            return int(group.as_pointer())
        except Exception:
            return id(group)

    def owns_group(self, group: NodeTree | None) -> bool:
        """Return True when *group* is physical state owned by this attempt."""
        if group is None:
            return False
        key = self._group_key(group)
        return any(self._group_key(row.tree) == key for row in self._working)

    def register_cache(self, cache: FunctionGroupCache | None) -> None:
        """Track a build-local materialization cache for exact savepoint rollback."""
        if cache is not None and cache not in self._cache_owners:
            self._cache_owners.append(cache)

    def savepoint(self) -> _BuildSavepoint:
        """Return a checkpoint for attempt-local allocation/cache cleanup."""
        cache_snapshots = [
            (cache, dict(cache))
            for cache in self._cache_owners
            if hasattr(cache, "keys") and hasattr(cache, "clear") and hasattr(cache, "update")
        ]
        return {
            "working": len(self._working),
            "external": len(self._external_rollback),
            "cache_snapshots": cache_snapshots,
        }

    @staticmethod
    def _rollback_resource_transaction(
        tx: generated_resources.GeneratedResourceTransaction | None, failures: list[Exception]
    ) -> None:
        """Rollback one generated-resource transaction and collect failures."""
        if tx is None:
            return
        try:
            tx.rollback()
        except Exception as exc:
            failures.append(exc)

    def _rollback_from(self, external_cursor: int, working_cursor: int) -> list[Exception]:
        """Undo the requested attempt suffix and return all cleanup errors."""
        failures = []
        for action in reversed(self._external_rollback[external_cursor:]):
            try:
                action()
            except Exception as exc:
                failures.append(exc)
        del self._external_rollback[external_cursor:]
        del self._binding_commit[external_cursor:]
        failures.extend(self._discard_native_from(working_cursor))
        return failures

    def rollback_to_savepoint(self, savepoint: _BuildSavepoint) -> None:
        """Undo work after *savepoint* while preserving earlier accepted mutations."""
        if self._closed:
            return
        failures = self._rollback_from(int(savepoint["external"]), savepoint["working"])
        for cache, snapshot in savepoint.get("cache_snapshots", []):
            try:
                cache.clear()
                cache.update(snapshot)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise CompileRecoveryError(failures[0], failures[1:], phase="savepoint discard") from failures[0]

    def rollback(self) -> None:
        """Restore all groups/resources to the outer-attempt state."""
        if self._closed:
            return
        failures = self._rollback_from(0, 0)
        self._closed = True
        if failures:
            raise CompileRecoveryError(failures[0], failures[1:], phase="discard") from failures[0]

    def commit(self) -> None:
        """Publish prepared native IDs and any registered runtime binding."""
        if self._closed:
            return

        if self._working or self._binding_commit:
            self._publish_native()
            return

        self._closed = True

class BlenderGroupBackend:
    """Own physical GeometryNodeTree publication for prepared semantic compilations."""

    def __init__(
        self,
        *,
        populate_candidate: Callable[..., object],
        prepare_compilation: Callable[..., SemanticGroupCompilation] | None = None,
        source_callable_session_factory: Callable[[], SourceCallableSession] | None = None,
    ) -> None:
        """Bind population and orchestration-owned preparation/session callbacks."""
        self._populate_candidate = populate_candidate
        self._prepare_compilation = prepare_compilation
        self._source_callable_session_factory = source_callable_session_factory

    def new_source_callable_session(self) -> SourceCallableSession:
        """Obtain a source session from the orchestration-owned factory."""
        if self._source_callable_session_factory is None:
            raise InternalCompilerError("Internal error: Blender group backend has no source-session factory")
        return self._source_callable_session_factory()

    def resolve_root_compilation_identity(
        self, existing_group: NodeTree | None = None, transaction: BlenderGroupBuildTransaction | None = None
    ) -> GroupCompilationIdentity:
        """Resolve the final root identity before semantic preparation."""
        return resolve_root_group_compilation_identity(existing_group, transaction)

    def prepare_source_compilation(
        self, source: str, *, compilation_identity: GroupCompilationIdentity, **kwargs: object
    ) -> SemanticGroupCompilation:
        """Invoke the compiler-owned pure preparation callback for one source snapshot."""
        if self._prepare_compilation is None:
            raise InternalCompilerError("Internal error: Blender group backend has no semantic preparation callback")
        return self._prepare_compilation(source, compilation_identity=compilation_identity, **kwargs)

    def compile_group_callback(self, source: str, name: str = "NodeForge Group", **kwargs: object) -> None:
        """Reject the removed raw-source backend entry point."""
        raise CompileError(
            'Raw-source backend compilation is unsupported; '
            'supply prepared typed IR via BlenderGroupBuildRequest'
        )

    def create_or_update(
        self,
        request: BlenderGroupBuildRequest,
        *,
        finalize_before_commit: Callable[[NodeTree], None] | None = None,
    ) -> NodeTree:
        """Publish one already-prepared semantic compilation atomically."""
        if not isinstance(request, BlenderGroupBuildRequest):
            raise TypeError("request must be BlenderGroupBuildRequest")
        identity = request.prepared_compilation.identity
        runtime_owners = [owner for owner, _fingerprint in request.prepared_compilation.extension_dependencies
                          if owner and owner[0] in {"local-runtime", "examples-runtime"}]
        if runtime_owners and request.mesh_compute_modifier_target is None:
            raise CompileError(
                "Mesh Compute requires a root modifier; nested GeometryNodeGroup publication is unsupported"
            )
        if request.mesh_compute_modifier_target is not None and not runtime_owners:
            raise CompileError("Mesh Compute modifier requires one imported Mesh Compute stage")
        outermost = request.function_group_transaction is None
        build_tx = request.function_group_transaction or BlenderGroupBuildTransaction()
        if identity.root_owner_id is not None:
            # Fresh Mesh Compute Reload is the sole case with one still-live
            # authoritative root bearing this owner ID. Its exact replacement
            # is validated against the target modifier before this build.
            replaced = request.mesh_compute_replaced_group
            if replaced is not None:
                if request.existing_group is not None or request.mesh_compute_modifier_target is None:
                    raise CompileError("Mesh Compute fresh replacement requires a root modifier target")
                owner = request.mesh_compute_modifier_target
                if (not owner.modifiers or owner.modifiers[0].type != "NODES" or
                        cast("NodesModifier", owner.modifiers[0]).node_group is not replaced or
                        getattr(replaced, "get", lambda key: None)(FUNCTION_ROOT_OWNER_ID_PROP) != identity.root_owner_id):
                    raise CompileError("Mesh Compute replacement no longer owns the original root")
            _validate_root_owner_id_uniqueness(identity.root_owner_id,
                                               request.existing_group or replaced, build_tx)
        active_cache = request.function_group_cache
        if active_cache is None:
            active_cache = {}
        build_tx.register_cache(active_cache)
        active_trace = request.function_compilation_trace or FunctionCompilationTrace()
        request = replace(
            request,
            function_group_cache=active_cache,
            function_group_transaction=build_tx,
            function_compilation_trace=active_trace,
        )

        return self.publish_candidate(
            name=request.name,
            existing_group=request.existing_group,
            build_tx=build_tx,
            populate=lambda candidate, resources: self._populate(candidate, request, resources),
            preserve_if_equivalent=request.preserve_if_equivalent,
            outermost=outermost,
            finalize_before_commit=finalize_before_commit,
        )

    def publish_candidate(
        self,
        *,
        name: str,
        existing_group: NodeTree | None,
        build_tx: BlenderGroupBuildTransaction,
        populate: Callable[[NodeTree, generated_resources.GeneratedResourceTransaction], object],
        preserve_if_equivalent: bool = False,
        outermost: bool = False,
        finalize_before_commit: Callable[[NodeTree], None] | None = None,
    ) -> NodeTree:
        """Publish a populated source or extension group through one shared lifecycle.

        The caller resolves unique authority and supplies its metadata builder;
        only this method creates private candidates and cutover/rollback state.
        Nested extension builders pass the active transaction with outermost=False.
        """
        if not isinstance(name, str) or not name:
            raise ValueError("Candidate group name must be a non-empty string")
        if not isinstance(build_tx, BlenderGroupBuildTransaction) or build_tx._closed:
            raise ValueError("Candidate publication requires one open group transaction")
        if not callable(populate):
            raise TypeError("Candidate publication requires a populate callback")
        if existing_group is not None and getattr(existing_group, "bl_idname", None) != "GeometryNodeTree":
            raise CompileError("Selected node group is not a GeometryNodeTree")
        if existing_group is not None:
            working = build_tx.working_for(existing_group)
            if working is not existing_group:
                return working
        savepoint = build_tx.savepoint()
        old_manifest = (generated_resources.read_group_manifest(existing_group)
                        if existing_group is not None else None)
        owner = old_manifest["owner_group_uuid"] if old_manifest else uuid.uuid4().hex
        resources = generated_resources.GeneratedResourceTransaction(owner_group_uuid=owner)
        try:
            group = build_tx.allocate_working(original=existing_group, name=name,
                                              resource_transaction=resources)
            populate(group, resources)
            manifest = resources.manifest() if resources.resources or old_manifest is not None else None
            if manifest is not None:
                generated_resources.write_group_manifest(group, manifest)
            if finalize_before_commit is not None:
                finalize_before_commit(group)
            if (existing_group is not None and preserve_if_equivalent
                    and self._equivalent_working(existing_group, group)):
                build_tx.rollback_to_savepoint(savepoint)
                if outermost:
                    build_tx.commit()
                return existing_group
            select_new_nodes(group, tuple(group.nodes))
            build_tx.complete_working(group, new_manifest=manifest)
            if outermost:
                build_tx.commit()
            return group
        except Exception as error:
            if not build_tx._closed:
                try:
                    if outermost:
                        build_tx.rollback()
                    else:
                        build_tx.rollback_to_savepoint(savepoint)
                except CompileRecoveryError as cleanup:
                    raise CompileRecoveryError(error, (cleanup.primary_error, *cleanup.cleanup_errors),
                                               phase="discard") from error
            raise

    @staticmethod
    def _equivalent_working(original: NodeTree, working: NodeTree) -> bool:
        """Reuse an equivalent authority without mutating it or its local UI state."""
        old_fp = stored_fingerprint(original)
        contract = stored_interface_contract(original)
        if not (old_fp and old_fp == stored_fingerprint(working) and contract
                and contract == interface_contract(original) == interface_contract(working)
                and has_named_results(original) == has_named_results(working)):
            return False
        ignored = {TRANSACTION_PRIVATE_PROP, generated_resources.GROUP_MANIFEST_PROP}
        def metadata(group: NodeTree) -> dict[str, object]:
            return {key: _idprop_to_plain(group[key]) for key in group.keys() if key not in ignored}
        return metadata(original) == metadata(working)

    def _populate(
        self,
        group: NodeTree,
        request: BlenderGroupBuildRequest,
        resource_tx: generated_resources.GeneratedResourceTransaction,
    ) -> object:
        """Populate an owned candidate from prepared semantics only."""
        return self._populate_candidate(
            group,
            request=request,
            generated_resource_transaction=resource_tx,
            group_backend=self,
        )

__all__ = [
    "BlenderGroupBackend",
    "BlenderGroupBuildRequest",
    "BlenderGroupBuildTransaction",
    "_node_group_is_live",
    "_root_owner_id_for_build",
    "resolve_root_group_compilation_identity",
]
