"""Revision snapshot resolution and baseline loading."""
from __future__ import annotations

import copy

from dataclasses import dataclass
from typing import Any, Callable, Optional

from .blobstore import BlobStore
from .diff_engine import diff_artifacts
from .models import ArtifactRecord, InstanceRevision, REVISION_ID_RE, ReleaseDescriptor
from .cache import DIFF_INSTANCE_CACHE, PROVENANCE_CACHE, STATE_CACHE, _MISS
from .store import GitStore, GitStoreError

RevisionLoader = Callable[[str, str], InstanceRevision]
SlotKey = tuple[str, str]


class SnapshotError(RuntimeError):
    pass


@dataclass
class Baseline:
    commit: Optional[str]
    release_id: Optional[str]
    instances: dict[str, str]
    descriptor: Optional[ReleaseDescriptor]


def resolve_snapshot(
    loader: RevisionLoader, instance: str, revision_id: str
) -> dict[SlotKey, list[ArtifactRecord]]:
    seen: set[str] = set()
    chain: list[InstanceRevision] = []
    current: Optional[str] = revision_id
    while current is not None:
        if current in seen:
            raise SnapshotError(f"cycle in revision chain for {instance} at {current}")
        seen.add(current)
        try:
            revision = loader(instance, current)
        except (GitStoreError, ValueError, KeyError) as exc:
            raise SnapshotError(f"cannot load revision {instance}/{current}: {exc}") from exc
        if revision.instance != instance or revision.revision_id != current:
            raise SnapshotError(f"revision identity mismatch for {instance}/{current}")
        chain.append(revision)
        current = revision.parent_revision_id
    slots: dict[SlotKey, list[ArtifactRecord]] = {}
    for revision in reversed(chain):
        for change in revision.changes:
            key = (change.view, change.corner)
            if change.op == "remove":
                slots.pop(key, None)
            else:
                slots[key] = list(change.files)
    return slots


def loader_for(store: GitStore, commit: str) -> RevisionLoader:
    cache: dict[tuple[str, str], InstanceRevision] = {}
    batch_loaded: set[str] = set()

    def load(instance: str, revision_id: str) -> InstanceRevision:
        key = (instance, revision_id)
        if key in cache:
            return cache[key]
        if instance not in batch_loaded:
            batch_loaded.add(instance)
            for rid, rev in store.read_instance_revisions_batch(instance, commit=commit).items():
                cache[(instance, rid)] = rev
            if key in cache:
                return cache[key]
        cache[key] = store.read_revision(instance, revision_id, commit=commit)
        return cache[key]

    return load


def load_baseline(store: GitStore, base: Optional[str] = None) -> Baseline:
    if base:
        commit, release_id = store.resolve_release(base)
        if not store.is_ancestor(commit, "HEAD"):
            raise SnapshotError(f"base release {base} is not an ancestor of HEAD")
        descriptor = store.read_release(commit, release_id)
        return Baseline(commit, release_id, dict(descriptor.instances), descriptor)
    commit = store.head_commit()
    release_id = store.head_release_id()
    if release_id is None:
        if store.has_any_release_files(commit):
            raise SnapshotError("HEAD is not tagged as a release; pass --base <release>")
        return Baseline(commit, None, {}, None)
    descriptor = store.read_release(commit, release_id)
    return Baseline(commit, release_id, dict(descriptor.instances), descriptor)

@dataclass
class ResolvedSnapshot:
    instance: str
    commit: str
    release_id: Optional[str]
    revision_id: Optional[str]
    maturity: Optional[str]
    slots: dict[SlotKey, list[ArtifactRecord]]


def _resolve_release_state(
    store: GitStore,
    instance: str,
    commit: str,
    release_id: str,
    *,
    allow_missing: bool,
) -> ResolvedSnapshot:
    descriptor = store.read_release(commit, release_id)
    if instance not in descriptor.instances:
        if allow_missing:
            return ResolvedSnapshot(instance, commit, release_id, None, None, {})
        raise SnapshotError(f"instance {instance} is not present in release {release_id}")
    revision_id = descriptor.instances[instance]
    revision = store.read_revision(instance, revision_id, commit=commit)
    slots = resolve_snapshot(loader_for(store, commit), instance, revision_id)
    return ResolvedSnapshot(
        instance, commit, release_id, revision_id, revision.maturity, slots
    )


def _resolve_revision_ref(
    store: GitStore, instance: str, revision_id: str
) -> tuple[str, Optional[str]]:
    """Find a commit that contains the revision file, preferring its own release tag."""
    commits = store.list_commits()
    fallback: Optional[tuple[str, Optional[str]]] = None
    for row in commits:
        commit = row["hash"]
        for tag in row.get("tags") or []:
            if not tag.startswith("release/"):
                continue
            release_id = tag[len("release/"):]
            try:
                descriptor = store.read_release(commit, release_id)
            except (GitStoreError, ValueError, KeyError):
                continue
            if descriptor.instances.get(instance) != revision_id:
                continue
            try:
                revision = store.read_revision(instance, revision_id, commit=commit)
            except (GitStoreError, ValueError, KeyError):
                continue
            if revision.instance != instance or revision.revision_id != revision_id:
                continue
            if revision.release_id == release_id:
                return commit, release_id
            if fallback is None:
                fallback = (commit, release_id)
    if fallback is not None:
        return fallback
    for row in commits:
        commit = row["hash"]
        try:
            revision = store.read_revision(instance, revision_id, commit=commit)
        except (GitStoreError, ValueError, KeyError):
            continue
        if revision.instance != instance or revision.revision_id != revision_id:
            continue
        return commit, store.release_id_at_commit(commit)
    raise SnapshotError(
        f"revision {revision_id} not found for instance {instance}"
    )


def _resolve_revision_state(
    store: GitStore, instance: str, revision_id: str, commit: str
) -> ResolvedSnapshot:
    revision = store.read_revision(instance, revision_id, commit=commit)
    if revision.instance != instance or revision.revision_id != revision_id:
        raise SnapshotError(f"revision identity mismatch for {instance}/{revision_id}")
    slots = resolve_snapshot(loader_for(store, commit), instance, revision_id)
    return ResolvedSnapshot(
        instance, commit, revision.release_id, revision_id, revision.maturity, slots
    )


def resolve_instance_state(
    store: GitStore,
    instance: str,
    ref: Optional[str] = None,
    *,
    allow_missing: bool = False,
) -> ResolvedSnapshot:
    try:
        head = store.resolve_head_fast()
    except GitStoreError:
        head = ""
    cache_key = (str(store.repo), head, instance, ref, allow_missing)
    if head:
        cached = STATE_CACHE.get(cache_key)
        if cached is not _MISS:
            return cached

    def _compute() -> ResolvedSnapshot:
        if ref is None:
            commit = head or store.head_commit()
            tag_map = store.list_release_tags()
            matching = sorted(rid for rid, csha in tag_map.items() if csha == commit)
            release_id = matching[0] if matching else store.head_release_id()
            if release_id is None:
                raise SnapshotError(
                    "HEAD is not tagged as a release; pass a release or revision"
                )
            return _resolve_release_state(
                store, instance, commit, release_id, allow_missing=allow_missing
            )
        tag_map = store.list_release_tags()
        norm_ref = ref[len("release/"):] if ref.startswith("release/") else ref
        if norm_ref in tag_map:
            return _resolve_release_state(
                store, instance, tag_map[norm_ref], norm_ref, allow_missing=allow_missing
            )
        try:
            commit, release_id = store.resolve_release(ref)
        except GitStoreError:
            pass
        else:
            return _resolve_release_state(
                store, instance, commit, release_id, allow_missing=allow_missing
            )
        if REVISION_ID_RE.match(ref):
            commit, _release_id = _resolve_revision_ref(store, instance, ref)
            return _resolve_revision_state(store, instance, ref, commit)
        commit = store.resolve_commit(ref)
        matching = sorted(rid for rid, csha in tag_map.items() if csha == commit)
        release_id = matching[0] if matching else store.release_id_at_commit(commit)
        if release_id is None:
            raise SnapshotError(
                f"commit {ref} is not tagged as a release; pass --base <release>"
            )
        return _resolve_release_state(
            store, instance, commit, release_id, allow_missing=allow_missing
        )

    try:
        state = _compute()
    except (GitStoreError, ValueError, KeyError) as exc:
        raise SnapshotError(str(exc)) from exc
    if head:
        STATE_CACHE.put(cache_key, state)
    return state


def _record_ref(rec: ArtifactRecord) -> dict[str, Any]:
    return {
        "filename": rec.filename,
        "blob_sha256": rec.blob.sha256,
        "size": rec.blob.size,
        "raw_sha256": rec.raw_sha256,
        "canonical_sha256": rec.canonical_sha256,
        "delivered_release": rec.delivered_release,
        "delivered_revision": rec.delivered_revision,
        "semantic_origin_release": rec.semantic_origin_release,
        "semantic_origin_revision": rec.semantic_origin_revision,
        "source_rel_path": rec.source_rel_path,
    }


_STATUS_KEYS = ("CHANGED", "METADATA_ONLY", "SLOT_ADDED", "SLOT_REMOVED")


def diff_snapshots(
    instance: str,
    before_slots: dict[SlotKey, list[ArtifactRecord]],
    after_slots: dict[SlotKey, list[ArtifactRecord]],
    blobstore: BlobStore,
    *,
    view: Optional[str] = None,
    corner: Optional[str] = None,
    include_unchanged: bool = False,
    analysis_cache: Optional[dict[Any, Any]] = None,
) -> dict[str, Any]:
    def _matches(key: SlotKey) -> bool:
        slot_view, slot_corner = key
        if view is not None and slot_view != view:
            return False
        if corner is not None and slot_corner != corner:
            return False
        return True

    filtered_before = {k: v for k, v in before_slots.items() if _matches(k)}
    filtered_after = {k: v for k, v in after_slots.items() if _matches(k)}
    all_keys = sorted(set(filtered_before) | set(filtered_after))

    entries: list[dict[str, Any]] = []
    counts = {key: 0 for key in _STATUS_KEYS}
    by_view: dict[str, dict[str, int]] = {}

    for key in all_keys:
        slot_view, slot_corner = key
        before = sorted(filtered_before.get(key, []), key=lambda r: r.filename)
        after = sorted(filtered_after.get(key, []), key=lambda r: r.filename)
        files_added: list[dict[str, Any]] = []
        files_removed: list[dict[str, Any]] = []
        diffs: list[dict[str, Any]] = []

        if key not in filtered_before:
            status = "SLOT_ADDED"
            files_added = [_record_ref(rec) for rec in after]
        elif key not in filtered_after:
            status = "SLOT_REMOVED"
            files_removed = [_record_ref(rec) for rec in before]
        else:
            before_map = {rec.filename: rec for rec in before}
            after_map = {rec.filename: rec for rec in after}
            added_names = sorted(set(after_map) - set(before_map))
            removed_names = sorted(set(before_map) - set(after_map))
            common_names = sorted(set(before_map) & set(after_map))
            semantic = False
            meta = False
            for name in common_names:
                rec_a, rec_b = before_map[name], after_map[name]
                if (
                    rec_a.raw_sha256 == rec_b.raw_sha256
                    or rec_a.blob.sha256 == rec_b.blob.sha256
                ):
                    continue
                cache_key = (
                    slot_view,
                    slot_corner,
                    name,
                    rec_a.delivered_release,
                    rec_b.delivered_release,
                    rec_a.canonical_sha256,
                    rec_b.canonical_sha256,
                )
                if (
                    analysis_cache is not None
                    and rec_a.canonical_sha256 != rec_b.canonical_sha256
                    and cache_key in analysis_cache
                ):
                    semantic = True
                    diffs.append(analysis_cache[cache_key])
                    continue
                diff = diff_artifacts(rec_a, rec_b, slot_view, blobstore)
                kind = diff.get("kind")
                if kind == "metadata_only":
                    meta = True
                    diffs.append(diff)
                elif kind == "unchanged":
                    continue
                else:
                    semantic = True
                    if analysis_cache is not None:
                        analysis_cache[cache_key] = diff
                    diffs.append(diff)
            files_added = [_record_ref(after_map[n]) for n in added_names]
            files_removed = [_record_ref(before_map[n]) for n in removed_names]
            if added_names or removed_names:
                semantic = True
            if semantic:
                status = "CHANGED"
            elif meta:
                status = "METADATA_ONLY"
            else:
                status = "UNCHANGED"
            if status == "UNCHANGED" and not include_unchanged:
                continue

        entries.append(
            {
                "view": slot_view,
                "corner": slot_corner,
                "slot": f"{slot_view}:{slot_corner}",
                "status": status,
                "files_added": files_added,
                "files_removed": files_removed,
                "diffs": diffs,
            }
        )
        counts[status] = counts.get(status, 0) + 1
        view_counts = by_view.setdefault(slot_view, {key: 0 for key in _STATUS_KEYS})
        view_counts[status] = view_counts.get(status, 0) + 1

    summary = {
        "changed_slots": counts["CHANGED"],
        "metadata_only_slots": counts["METADATA_ONLY"],
        "added_slots": counts["SLOT_ADDED"],
        "removed_slots": counts["SLOT_REMOVED"],
        "by_view": by_view,
    }
    return {"slots": entries, "summary": summary}


def _state_ref(state: ResolvedSnapshot, ref: Optional[str]) -> dict[str, Any]:
    return {
        "ref": ref,
        "release_id": state.release_id,
        "revision_id": state.revision_id,
        "maturity": state.maturity,
        "commit": state.commit,
    }


def diff_instance(
    store: GitStore,
    blobstore: BlobStore,
    instance: str,
    from_ref: Optional[str],
    to_ref: Optional[str],
    *,
    view: Optional[str] = None,
    corner: Optional[str] = None,
    include_unchanged: bool = False,
    analysis_cache: Optional[dict[Any, Any]] = None,
) -> dict[str, Any]:
    try:
        head = store.resolve_head_fast()
    except GitStoreError:
        head = ""
    cas_id = str(getattr(blobstore, "root", id(blobstore)))
    cache_key = (
        str(store.repo),
        head,
        cas_id,
        instance,
        from_ref,
        to_ref,
        view,
        corner,
        include_unchanged,
    )
    if head and analysis_cache is None:
        cached = DIFF_INSTANCE_CACHE.get(cache_key)
        if cached is not _MISS:
            return copy.deepcopy(cached)
    from_state = resolve_instance_state(store, instance, from_ref, allow_missing=True)
    to_state = resolve_instance_state(store, instance, to_ref, allow_missing=False)
    result = diff_snapshots(
        instance,
        from_state.slots,
        to_state.slots,
        blobstore,
        view=view,
        corner=corner,
        include_unchanged=include_unchanged,
        analysis_cache=analysis_cache,
    )
    payload = {
        "instance": instance,
        "from": _state_ref(from_state, from_ref),
        "to": _state_ref(to_state, to_ref),
        "slots": result["slots"],
        "summary": result["summary"],
    }
    if head and analysis_cache is None:
        DIFF_INSTANCE_CACHE.put(cache_key, payload)
        return copy.deepcopy(payload)
    return payload


def _release_commit_tag(
    store: GitStore, release_id: Optional[str]
) -> tuple[Optional[str], Optional[str]]:
    if not release_id:
        return None, None
    tag_map = store.list_release_tags()
    norm = release_id[len("release/"):] if release_id.startswith("release/") else release_id
    if norm in tag_map:
        return tag_map[norm], store.tag_name(norm)
    try:
        commit, resolved_id = store.resolve_release(release_id)
    except GitStoreError:
        return None, None
    return commit, store.tag_name(resolved_id)


def _provenance_file(store: GitStore, rec: ArtifactRecord) -> dict[str, Any]:
    delivered_commit, delivered_tag = _release_commit_tag(store, rec.delivered_release)
    semantic_commit, semantic_tag = _release_commit_tag(
        store, rec.semantic_origin_release
    )
    return {
        "filename": rec.filename,
        "blob": rec.blob.to_dict(),
        "raw_sha256": rec.raw_sha256,
        "canonical_sha256": rec.canonical_sha256,
        "header": rec.header.to_dict(),
        "identification": rec.identification.to_dict(),
        "delivered_release": rec.delivered_release,
        "delivered_revision": rec.delivered_revision,
        "delivered_commit": delivered_commit,
        "delivered_tag": delivered_tag,
        "semantic_origin_release": rec.semantic_origin_release,
        "semantic_origin_revision": rec.semantic_origin_revision,
        "semantic_origin_commit": semantic_commit,
        "semantic_origin_tag": semantic_tag,
        "source_rel_path": rec.source_rel_path,
    }


def provenance(
    store: GitStore, instance: str, slot: str, rev: Optional[str] = None
) -> dict[str, Any]:
    if ":" not in slot:
        raise SnapshotError(f"slot must be view:corner, got {slot!r}")
    view, corner = slot.split(":", 1)
    if not view or not corner:
        raise SnapshotError(f"slot must be view:corner, got {slot!r}")
    try:
        head = store.resolve_head_fast()
    except GitStoreError:
        head = ""
    cache_key = (str(store.repo), head, instance, slot, rev)
    if head:
        cached = PROVENANCE_CACHE.get(cache_key)
        if cached is not _MISS:
            return copy.deepcopy(cached)

    state = resolve_instance_state(store, instance, rev)
    if state.revision_id is None:
        raise SnapshotError(f"instance {instance} has no revision in release {state.release_id}")

    rev_map = store.read_instance_revisions_batch(instance, commit=state.commit)
    events: list[dict[str, Any]] = []
    seen: set[str] = set()
    current: Optional[str] = state.revision_id
    while current is not None:
        if current in seen:
            raise SnapshotError(f"cycle in revision chain for {instance} at {current}")
        seen.add(current)
        try:
            revision = rev_map.get(current) or store.read_revision(instance, current, commit=state.commit)
        except (GitStoreError, ValueError, KeyError) as exc:
            raise SnapshotError(
                f"cannot load revision {instance}/{current}: {exc}"
            ) from exc
        change = next(
            (c for c in revision.changes if c.view == view and c.corner == corner), None
        )
        event_commit, event_tag = _release_commit_tag(store, revision.release_id)
        events.append(
            {
                "revision_id": revision.revision_id,
                "parent_revision_id": revision.parent_revision_id,
                "release_id": revision.release_id,
                "created_at": revision.created_at,
                "maturity": revision.maturity,
                "op": change.op if change is not None else "inherit",
                "commit": event_commit,
                "tag": event_tag,
                "files": (
                    [_provenance_file(store, rec) for rec in change.files]
                    if change is not None
                    else []
                ),
            }
        )
        if change is not None and change.op == "remove":
            break
        current = revision.parent_revision_id

    events.reverse()
    if all(event["op"] == "inherit" for event in events):
        raise SnapshotError(
            f"slot {view}:{corner} not found in {instance} at revision {state.revision_id}"
        )

    key = (view, corner)
    present = key in state.slots
    files = [_provenance_file(store, rec) for rec in state.slots.get(key, [])]
    at = {
        "release_id": state.release_id,
        "revision_id": state.revision_id,
        "commit": state.commit,
        "tag": store.tag_name(state.release_id) if state.release_id else None,
    }
    result = {
        "instance": instance,
        "slot": slot,
        "present": present,
        "at": at,
        "files": files,
        "timeline": events,
    }
    if head:
        PROVENANCE_CACHE.put(cache_key, result)
        return copy.deepcopy(result)
    return result

