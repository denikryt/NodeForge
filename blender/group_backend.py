"""Attempt-owned native GeometryNodeTree construction and publication."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from typing import Callable

import bpy

from ..errors import CompileError, CompileRecoveryError
from ..compiler_identities import GroupCompilationIdentity
from .group_build_request import BlenderGroupBuildRequest
from .interface import has_named_results
from . import generated_resources
from .group_authority import (
    TRANSACTION_PRIVATE_PROP,
    forget as forget_provisional,
    is_authority_ineligible_group,
    mark_provisional,
    mark_transaction_private,
    publish as publish_provisional,
)
from ..function_instances import (
    FUNCTION_ROOT_OWNER_ID_PROP,
    FunctionCompilationTrace,
    function_group_owner_scope as make_function_group_owner_scope,
    interface_contract,
    new_root_owner_id,
    stored_fingerprint,
    stored_interface_contract,
    validate_root_owner_id,
)

def _remove_node_group_if_live(group, *, failures=None):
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


def _node_group_is_live(group):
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


def _transaction_owns_group(transaction, group) -> bool:
    """Return True for temporary groups owned by the active transaction."""
    return bool(transaction is not None and hasattr(transaction, "owns_group") and transaction.owns_group(group))


def _validate_root_owner_id_uniqueness(root_id, existing_group=None, transaction=None):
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
        try:
            candidate = group.get(FUNCTION_ROOT_OWNER_ID_PROP)
        except Exception:
            candidate = None
        if candidate and validate_root_owner_id(candidate) == root_id:
            duplicates.append(getattr(group, "name", "<unnamed>"))
    if duplicates:
        raise CompileError(f"Multiple root node groups share NodeForge owner ID {root_id}")
    return root_id


def _root_owner_id_for_build(existing_group, transaction=None):
    """Return the persistent or candidate root owner ID using the established rules."""
    if existing_group is not None:
        try:
            existing = existing_group.get(FUNCTION_ROOT_OWNER_ID_PROP)
        except Exception:
            existing = None
        root_id = validate_root_owner_id(existing) if existing else new_root_owner_id()
    else:
        root_id = new_root_owner_id()
    return _validate_root_owner_id_uniqueness(root_id, existing_group, transaction)


def resolve_root_group_compilation_identity(existing_group=None, transaction=None):
    """Resolve one final durable root identity before semantic group preparation."""
    root_id = _root_owner_id_for_build(existing_group, transaction)
    owner_scope = make_function_group_owner_scope("ROOT", root_id)
    return GroupCompilationIdentity(root_id, owner_scope, owner_scope, owner_scope)



@dataclass
class _WorkingTree:
    """One native allocation and its final authority/resource obligations."""

    original: object | None
    tree: object
    final_name: str
    resource_transaction: object | None
    old_manifest: dict | None = None
    new_manifest: dict | None = None
    captured_resources: tuple = ()
    ready: bool = False


def _projected_dependency_order(records):
    """Return dependency-first native working records, rejecting projected cycles."""
    by_working = {row.tree.as_pointer(): row for row in records}
    replacements = {row.original.as_pointer(): row.tree for row in records if row.original is not None}
    active = {}
    visited = set()
    stack = []
    ordered = []

    def visit(tree):
        """Visit native references with all scheduled replacements projected."""
        tree = replacements.get(tree.as_pointer(), tree)
        key = tree.as_pointer()
        if key in active:
            path = stack[active[key]:] + [tree]
            raise CompileError("Projected native node group dependency cycle: "
                               + " -> ".join(item.name for item in path))
        if key in visited:
            return
        active[key] = len(stack)
        stack.append(tree)
        for node in tree.nodes:
            child = getattr(node, "node_tree", None)
            if child is not None:
                visit(child)
        stack.pop()
        del active[key]
        visited.add(key)
        if key in by_working:
            ordered.append(by_working[key])

    for row in records:
        visit(row.tree)
    return tuple(ordered)


class BlenderGroupBuildTransaction:
    """Own nested GeometryNodeTree mutations for one outer build attempt."""

    def __init__(self):
        self._cache_owners = []
        self._closed = False
        # Exact modifier/runtime side effects must share the group PONR.
        self._external_rollback = []
        self._binding_commit = []
        self._working = []
        self._working_by_original = {}
        self._publication_started = False

    def working_for(self, original):
        """Resolve an original to its existing attempt-owned working replacement."""
        row = self._working_by_original.get(self._group_key(original))
        return row.tree if row is not None else original

    def allocate_working(self, *, original=None, name=None, resource_transaction=None):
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
            tree = bpy.data.node_groups.new(name, "GeometryNodeTree")
            final_name = tree.name
        row = _WorkingTree(original, tree, final_name, resource_transaction)
        self._working.append(row)
        if original is not None:
            self._working_by_original[self._group_key(original)] = row
        try:
            mark_transaction_private(tree)
            mark_provisional(tree)
            if original is not None:
                tree.use_fake_user = original.use_fake_user
                row.old_manifest = generated_resources.read_group_manifest(original)
                row.captured_resources = generated_resources.capture_owned_resource_ids(
                    original, row.old_manifest,
                )
            return tree
        except Exception as error:
            self._discard_native_from(len(self._working) - 1, primary=error)
            raise

    def resources_for(self, tree):
        """Return the one registered generation for an attempt-owned tree."""
        row = next((row for row in self._working if row.tree is tree), None)
        if row is None:
            raise CompileError("Tree has no attempt-owned resource generation")
        return row.resource_transaction

    def complete_working(self, tree, *, new_manifest=None):
        """Record final readiness only after the owning builder finishes all edits."""
        row = next((row for row in self._working if row.tree is tree), None)
        if row is None or self._publication_started or self._closed:
            raise CompileError("Cannot complete a tree outside its working attempt")
        row.new_manifest = new_manifest
        row.ready = True

    def _discard_native_from(self, cursor, *, primary=None, failures=None):
        """Dispose attempt allocations and resources in reverse order, aggregating errors."""
        owns_failures = failures is None
        if failures is None:
            failures = []
        rows = self._working[cursor:]
        for row in reversed(rows):
            if row.original is not None:
                self._working_by_original.pop(self._group_key(row.original), None)
            forget_provisional(row.tree)
            if _remove_node_group_if_live(row.tree, failures=failures):
                self._rollback_resource_transaction(row.resource_transaction, failures)
        del self._working[cursor:]
        if failures and owns_failures:
            raise CompileRecoveryError(primary or CompileError("Working tree discard"), failures,
                                       phase="discard") from (primary or failures[0])

    def _native_readiness(self):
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

    def _remap_native(self, original, working):
        """Publish a single unchanged original through Blender's native user remap."""
        original.user_remap(working)

    def _finalize_native_authority(self, row):
        """Release the logical name and ownership of an already remapped original."""
        mark_transaction_private(row.original)
        row.original.use_fake_user = False
        row.original.name = "NodeForge Retired " + uuid.uuid4().hex
        row.tree.name = row.final_name
        if row.tree.name != row.final_name:
            raise CompileError(f"Cannot finalize native authority name {row.final_name!r}")

    def _retire_native_original(self, row):
        """Remove only a demoted original with no remaining real native users."""
        if row.original.users:
            raise CompileError(f"Retired original {row.final_name!r} still has native users")
        bpy.data.node_groups.remove(row.original, do_unlink=False)

    def _publish_native(self):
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
                self._remap_native(row.original, row.tree)
                completed.append(row.final_name)
            # All remaps completed. Make the actual live consumers' groups
            # authoritative before fallible deletion of any superseded ID.
            phase = "authority finalization"
            for row in pairs:
                self._finalize_native_authority(row)
            for row in ordered:
                del row.tree[TRANSACTION_PRIVATE_PROP]
            publish_provisional([row.tree for row in ordered])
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
            from .extension_group_materializer import retire_unused_extension_groups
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

    def register_external_cutover(self, *, rollback, commit):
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
    def _group_key(group):
        """Return process-local physical identity for one Blender group."""
        try:
            return int(group.as_pointer())
        except Exception:
            return id(group)

    def owns_group(self, group) -> bool:
        """Return True when *group* is physical state owned by this attempt."""
        if group is None:
            return False
        key = self._group_key(group)
        return any(self._group_key(row.tree) == key for row in self._working)

    def register_cache(self, cache):
        """Track a build-local materialization cache for exact savepoint rollback."""
        if cache is not None and cache not in self._cache_owners:
            self._cache_owners.append(cache)

    def savepoint(self):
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
    def _rollback_resource_transaction(tx, failures):
        """Rollback one generated-resource transaction and collect failures."""
        if tx is None:
            return
        try:
            tx.rollback()
        except Exception as exc:
            failures.append(exc)

    def rollback_to_savepoint(self, savepoint):
        """Undo work after *savepoint* while preserving earlier accepted mutations."""
        if self._closed:
            return
        failures = []
        external_cursor = int(savepoint["external"])
        for action in reversed(self._external_rollback[external_cursor:]):
            try:
                action()
            except Exception as exc:
                failures.append(exc)
        del self._external_rollback[external_cursor:]
        del self._binding_commit[external_cursor:]
        self._discard_native_from(savepoint["working"], failures=failures)
        for cache, snapshot in savepoint.get("cache_snapshots", []):
            try:
                cache.clear()
                cache.update(snapshot)
            except Exception as exc:
                failures.append(exc)
        if failures:
            raise CompileRecoveryError(failures[0], failures[1:], phase="savepoint discard") from failures[0]

    def rollback(self):
        """Restore all groups/resources to the outer-attempt state."""
        if self._closed:
            return
        failures = []
        for action in reversed(self._external_rollback):
            try:
                action()
            except Exception as exc:
                failures.append(exc)
        self._external_rollback.clear()
        self._binding_commit.clear()
        self._discard_native_from(0, failures=failures)
        self._closed = True
        if failures:
            raise CompileRecoveryError(failures[0], failures[1:], phase="discard") from failures[0]

    def commit(self):
        """Publish prepared native IDs and any registered runtime binding."""
        if self._closed:
            return

        if self._working or self._binding_commit:
            self._publish_native()
            return

        self._closed = True

class BlenderGroupBackend:
    """Own physical GeometryNodeTree publication for prepared semantic compilations."""

    def __init__(self, *, populate_candidate: Callable[..., object], prepare_compilation: Callable[..., object] | None = None):
        """Bind physical population and optional public raw-source orchestration."""
        self._populate_candidate = populate_candidate
        self._prepare_compilation = prepare_compilation

    def resolve_root_compilation_identity(self, existing_group=None, transaction=None):
        """Resolve the final root identity before semantic preparation."""
        return resolve_root_group_compilation_identity(existing_group, transaction)

    def prepare_source_compilation(self, source: str, *, compilation_identity, **kwargs):
        """Invoke the compiler-owned pure preparation callback for one source snapshot."""
        if self._prepare_compilation is None:
            raise CompileError("Internal error: Blender group backend has no semantic preparation callback")
        return self._prepare_compilation(source, compilation_identity=compilation_identity, **kwargs)

    def compile_group_callback(self, source: str, name: str = "NodeForge Group", **kwargs):
        """Preserve the public raw-source API as prepare-then-publish orchestration."""
        existing_group = kwargs.pop("existing_group", None)
        preserve_if_equivalent = bool(kwargs.pop("preserve_if_equivalent", False))
        local_functions = kwargs.pop("local_functions", None)
        imported_library_functions = kwargs.pop("imported_library_functions", None)
        helper_namespace = kwargs.pop("helper_namespace", None) or name
        source_callable_session = kwargs.pop("source_callable_session", None)
        function_group_cache = kwargs.pop("function_group_cache", None)
        function_tx = kwargs.pop("function_group_transaction", None)
        local_tx = kwargs.pop("local_helper_transaction", None)
        function_tx = function_tx or local_tx
        function_compilation_trace = kwargs.pop("function_compilation_trace", None)
        function_compilation_inputs = kwargs.pop("function_compilation_inputs", None)
        function_instance_key = kwargs.pop("function_instance_key", None)
        if kwargs:
            unknown = ", ".join(sorted(kwargs))
            raise TypeError(f"Unsupported Blender group build option(s): {unknown}")
        identity = self.resolve_root_compilation_identity(existing_group, function_tx)
        prepared = self.prepare_source_compilation(
            source,
            compilation_identity=identity,
            helper_namespace=helper_namespace,
            inherited_local_functions=local_functions,
            inherited_imported_library_functions=imported_library_functions,
            source_callable_session=source_callable_session,
        )
        request = BlenderGroupBuildRequest(
            prepared_compilation=prepared,
            name=name,
            existing_group=existing_group,
            helper_namespace=helper_namespace,
            function_group_cache=function_group_cache,
            function_group_transaction=function_tx,
            function_compilation_trace=function_compilation_trace,
            function_compilation_inputs=function_compilation_inputs,
            function_instance_key=function_instance_key,
            source_callable_session=source_callable_session,
            preserve_if_equivalent=preserve_if_equivalent,
        )
        return self.create_or_update(request)

    def create_or_update(
        self,
        request: BlenderGroupBuildRequest,
        *,
        finalize_before_commit: Callable[[object], None] | None = None,
    ):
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
                        owner.modifiers[0].node_group is not replaced or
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
        self, *, name: str, existing_group, build_tx: BlenderGroupBuildTransaction,
        populate: Callable[[object, object], None], preserve_if_equivalent: bool = False,
        outermost: bool = False, finalize_before_commit: Callable[[object], None] | None = None,
    ):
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
            from .node_selection import select_new_nodes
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
    def _equivalent_working(original, working):
        """Reuse an equivalent authority without mutating it or its local UI state."""
        from .interface import _idprop_to_plain
        old_fp = stored_fingerprint(original)
        contract = stored_interface_contract(original)
        if not (old_fp and old_fp == stored_fingerprint(working) and contract
                and contract == interface_contract(original) == interface_contract(working)
                and has_named_results(original) == has_named_results(working)):
            return False
        ignored = {TRANSACTION_PRIVATE_PROP, generated_resources.GROUP_MANIFEST_PROP}
        def metadata(group):
            return {key: _idprop_to_plain(group[key]) for key in group.keys() if key not in ignored}
        return metadata(original) == metadata(working)

    def _populate(self, group, request, resource_tx):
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
