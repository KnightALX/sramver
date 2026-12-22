"""Plan construction, gate checks and apply for sramver v2 releases."""
from __future__ import annotations

import json
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Sequence

from .blobstore import BlobStore, BlobStoreError
from .index import SnapshotError, load_baseline, loader_for, resolve_snapshot
from .models import (
    ArtifactRecord,
    BlobRef,
    ChangedEntry,
    InstanceRevision,
    MATURITIES,
    MATURITY_RANK,
    OP_METADATA_ONLY,
    OP_REMOVE,
    OP_ADD,
    OP_REPLACE,
    RELEASE_ID_RE,
    ReleaseDescriptor,
    SlotChange,
    compute_revision_id,
)
from .naming import IdentifiedFile
from .spec import GateSpec, ProjectSpec
from .store import GitStore

STATUS_ADDED = "ADDED"
STATUS_MODIFIED = "MODIFIED"
STATUS_METADATA_ONLY = "METADATA_ONLY"
STATUS_UNCHANGED = "UNCHANGED"
STATUS_REMOVED = "REMOVED"


class PlanError(RuntimeError):
    pass


class GateError(PlanError):
    def __init__(self, failures: Sequence[str]):
        self.failures = tuple(failures)
        super().__init__("gate failed: " + "; ".join(self.failures))


@dataclass(frozen=True)
class SlotDelta:
    instance: str
    view: str
    corner: str
    status: str
    op: Optional[str]
    files: tuple[ArtifactRecord, ...]
    previous: tuple[ArtifactRecord, ...] = ()


@dataclass(frozen=True)
class PlanResult:
    release_id: str
    base_release_id: Optional[str]
    base_commit: Optional[str]
    deltas: tuple[SlotDelta, ...]
    revisions: dict[str, InstanceRevision]
    release: Optional[ReleaseDescriptor]
    gate_failures: tuple[str, ...]
    unchanged: bool
    inherited_slots: int
    warnings: tuple[tuple[str, tuple[str, ...]], ...] = ()

    @property
    def changed_instances(self) -> tuple[str, ...]:
        return tuple(sorted(self.revisions))

    @property
    def changed_slot_count(self) -> int:
        return sum(len(rev.changes) for rev in self.revisions.values())


@dataclass(frozen=True)
class ApplyResult:
    release_id: str
    created: bool
    commit: Optional[str]
    tag: Optional[str]


def _slot_label(instance: str, view: str, corner: str) -> str:
    return f"{instance}:{view}:{corner}"


def _group_incoming(
    files: Sequence[IdentifiedFile], spec: ProjectSpec
) -> dict[tuple[str, str, str], list[IdentifiedFile]]:
    grouped: dict[tuple[str, str, str], list[IdentifiedFile]] = {}
    for item in files:
        collected = item.file
        ident = item.identification
        view = collected.view
        if view not in spec.views:
            raise PlanError(f"unknown view {view!r} for {collected.source_rel_path}")
        if not spec.views[view].corner and ident.corner != "-":
            raise PlanError(
                f"view {view} does not support corners: {collected.source_rel_path} corner={ident.corner!r}"
            )
        key = (ident.instance, view, ident.corner)
        grouped.setdefault(key, []).append(item)
    for key, items in grouped.items():
        by_name: dict[str, IdentifiedFile] = {}
        for it in items:
            name = it.file.filename
            previous = by_name.get(name)
            if previous is not None:
                if (
                    previous.file.raw_sha256 != it.file.raw_sha256
                    or previous.file.canonical_sha256 != it.file.canonical_sha256
                ):
                    raise PlanError(
                        f"duplicate filename in slot {_slot_label(*key)} with different content: {name}"
                    )
                continue
            by_name[name] = it
        grouped[key] = sorted(by_name.values(), key=lambda it: it.file.filename)
    return grouped


def _new_record(
    item: IdentifiedFile,
    release_id: str,
    semantic_origin_release: str,
    semantic_origin_revision: Optional[str],
) -> ArtifactRecord:
    f = item.file
    return ArtifactRecord(
        filename=f.filename,
        blob=BlobRef(f.raw_sha256, f.size),
        raw_sha256=f.raw_sha256,
        canonical_sha256=f.canonical_sha256,
        header=f.header,
        identification=item.identification,
        delivered_release=release_id,
        delivered_revision=None,
        semantic_origin_release=semantic_origin_release,
        semantic_origin_revision=semantic_origin_revision,
        source_rel_path=f.source_rel_path,
    )


def _build_delta(
    instance: str,
    view: str,
    corner: str,
    previous: Sequence[ArtifactRecord],
    incoming: Sequence[IdentifiedFile],
    release_id: str,
) -> SlotDelta:
    prev_sorted = tuple(sorted(previous, key=lambda r: r.filename))
    incoming_sorted = sorted(incoming, key=lambda it: it.file.filename)
    if not prev_sorted:
        records = tuple(
            sorted(
                (
                    _new_record(it, release_id, release_id, None)
                    for it in incoming_sorted
                ),
                key=lambda r: r.filename,
            )
        )
        return SlotDelta(instance, view, corner, STATUS_ADDED, OP_ADD, records, ())
    prev_by_name = {r.filename: r for r in prev_sorted}
    same_names = [r.filename for r in prev_sorted] == [it.file.filename for it in incoming_sorted]
    if same_names and all(
        prev_by_name[it.file.filename].raw_sha256 == it.file.raw_sha256
        for it in incoming_sorted
    ):
        return SlotDelta(
            instance, view, corner, STATUS_UNCHANGED, None, prev_sorted, prev_sorted
        )
    canonical_equal = same_names and all(
        prev_by_name[it.file.filename].canonical_sha256 == it.file.canonical_sha256
        for it in incoming_sorted
    )
    status = STATUS_METADATA_ONLY if canonical_equal else STATUS_MODIFIED
    op = OP_METADATA_ONLY if canonical_equal else OP_REPLACE
    records: list[ArtifactRecord] = []
    for item in incoming_sorted:
        f = item.file
        prev_rec = prev_by_name.get(f.filename)
        if prev_rec is None:
            candidates = [r for r in prev_sorted if r.canonical_sha256 == f.canonical_sha256]
            prev_rec = candidates[0] if candidates else None
        if (
            prev_rec is not None
            and prev_rec.filename == f.filename
            and prev_rec.raw_sha256 == f.raw_sha256
        ):
            records.append(prev_rec)
        elif prev_rec is not None and prev_rec.canonical_sha256 == f.canonical_sha256:
            records.append(
                _new_record(
                    item, release_id,
                    prev_rec.semantic_origin_release, prev_rec.semantic_origin_revision,
                )
            )
        else:
            records.append(_new_record(item, release_id, release_id, None))
    records.sort(key=lambda r: r.filename)
    return SlotDelta(instance, view, corner, status, op, tuple(records), prev_sorted)


def _parse_removals(
    removals: Sequence[str], spec: ProjectSpec
) -> list[tuple[str, str, str]]:
    parsed: list[tuple[str, str, str]] = []
    seen: set[tuple[str, str, str]] = set()
    for raw in removals:
        parts = raw.split(":")
        if len(parts) != 3 or not all(parts):
            raise PlanError(f"invalid remove spec {raw!r}; expected instance:view:corner")
        inst, view, corner = parts
        if view not in spec.views:
            raise PlanError(f"unknown view in remove spec: {raw!r}")
        if not spec.views[view].corner and corner != "-":
            raise PlanError(f"view {view} does not support corners; use '-' in remove spec {raw!r}")
        key = (inst, view, corner)
        if key in seen:
            raise PlanError(f"duplicate remove spec: {raw!r}")
        seen.add(key)
        parsed.append(key)
    return parsed


def _stamp_changes(
    changes: Sequence[SlotChange], revision_id: str, release_id: str
) -> tuple[SlotChange, ...]:
    stamped: list[SlotChange] = []
    for change in changes:
        if change.op == OP_REMOVE:
            stamped.append(change)
            continue
        files: list[ArtifactRecord] = []
        for rec in change.files:
            delivered_revision = rec.delivered_revision
            if rec.delivered_release == release_id and delivered_revision is None:
                delivered_revision = revision_id
            semantic_revision = rec.semantic_origin_revision
            if rec.semantic_origin_release == release_id and semantic_revision is None:
                semantic_revision = revision_id
            files.append(
                replace(
                    rec,
                    delivered_revision=delivered_revision,
                    semantic_origin_revision=semantic_revision,
                )
            )
        stamped.append(replace(change, files=tuple(files)))
    return tuple(stamped)


def _check_gate(
    spec: ProjectSpec,
    instance: str,
    maturity: str,
    slots: dict[tuple[str, str], list[ArtifactRecord]],
) -> list[str]:
    gate = spec.gates.get(maturity, GateSpec((), {}))
    failures: list[str] = []
    present_views = {view for view, _corner in slots}
    missing_views = [view for view in gate.required_views if view not in present_views]
    if missing_views:
        failures.append(
            f"instance {instance} maturity {maturity}: missing required views: "
            + ", ".join(missing_views)
        )
    for view in sorted(gate.required_slots):
        corners = gate.required_slots[view]
        present_corners = {corner for (v, corner) in slots if v == view}
        if not corners:
            if not present_corners:
                failures.append(
                    f"instance {instance} maturity {maturity}: missing required slot {view}:*"
                )
            continue
        for corner in corners:
            if corner not in present_corners:
                failures.append(
                    f"instance {instance} maturity {maturity}: missing required slot {view}:{corner}"
                )
    return failures


def build_plan(
    store: GitStore,
    spec: ProjectSpec,
    files: Sequence[IdentifiedFile],
    release_id: str,
    *,
    base: Optional[str] = None,
    description: str = "",
    author: str = "sramver",
    created_at: Optional[str] = None,
    maturity: Optional[str] = None,
    instance_maturities: Optional[dict[str, str]] = None,
    removals: Sequence[str] = (),
) -> PlanResult:
    if not RELEASE_ID_RE.match(release_id):
        raise PlanError(f"invalid release_id: {release_id!r}")
    if created_at is None:
        created_at = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    if store.tag_exists(release_id):
        raise PlanError(f"release {release_id} already exists")
    removal_keys = _parse_removals(removals, spec)
    baseline = load_baseline(store, base)
    loader = loader_for(store, baseline.commit) if baseline.commit else None
    parent_revisions: dict[str, InstanceRevision] = {}
    base_slots: dict[str, dict[tuple[str, str], list[ArtifactRecord]]] = {}
    for inst, rev_id in baseline.instances.items():
        if baseline.commit is None:
            raise PlanError(f"baseline has instance {inst} but no commit")
        parent_revisions[inst] = store.read_revision(inst, rev_id, commit=baseline.commit)
        try:
            base_slots[inst] = resolve_snapshot(loader, inst, rev_id)
        except SnapshotError as exc:
            raise PlanError(str(exc)) from exc
    grouped = _group_incoming(files, spec)
    warnings = tuple(
        (item.file.source_rel_path, tuple(item.file.warnings))
        for item in sorted(files, key=lambda it: it.file.source_rel_path)
        if item.file.warnings
    )
    delivered_instances = {inst for inst, _view, _corner in grouped}
    removed_instances = {inst for inst, _view, _corner in removal_keys}

    deltas: list[SlotDelta] = []
    changed_deltas_by_instance: dict[str, list[SlotDelta]] = {}
    for key in sorted(grouped):
        inst, view, corner = key
        previous = base_slots.get(inst, {}).get((view, corner), [])
        delta = _build_delta(inst, view, corner, previous, grouped[key], release_id)
        deltas.append(delta)
        if delta.status != STATUS_UNCHANGED:
            changed_deltas_by_instance.setdefault(inst, []).append(delta)
    for key in removal_keys:
        inst, view, corner = key
        if key in grouped:
            raise PlanError(f"slot {_slot_label(inst, view, corner)} is both delivered and removed")
        if (view, corner) not in base_slots.get(inst, {}):
            raise PlanError(f"cannot remove absent slot {_slot_label(inst, view, corner)}")
        delta = SlotDelta(
            inst, view, corner, STATUS_REMOVED, OP_REMOVE, (),
            tuple(base_slots[inst][(view, corner)]),
        )
        deltas.append(delta)
        changed_deltas_by_instance.setdefault(inst, []).append(delta)
    deltas.sort(key=lambda d: (d.instance, d.view, d.corner))

    overrides = dict(instance_maturities or {})
    for inst, stage in overrides.items():
        if stage not in MATURITIES:
            raise PlanError(f"invalid maturity for {inst}: {stage!r}")
        if inst not in baseline.instances and inst not in delivered_instances:
            raise PlanError(f"maturity override for unknown instance: {inst}")
    if maturity is not None and maturity not in MATURITIES:
        raise PlanError(f"invalid maturity: {maturity!r}")

    candidates = set(changed_deltas_by_instance) | set(overrides)
    if maturity is not None:
        candidates |= delivered_instances | removed_instances
    affected: list[tuple[str, str]] = []
    for inst in sorted(candidates):
        parent_rev = parent_revisions.get(inst)
        parent_maturity = parent_rev.maturity if parent_rev else None
        target = overrides.get(
            inst, maturity if maturity is not None else (parent_maturity or "early")
        )
        if target not in MATURITIES:
            raise PlanError(f"invalid maturity for {inst}: {target!r}")
        has_changes = bool(changed_deltas_by_instance.get(inst))
        if not has_changes and target == parent_maturity:
            continue
        affected.append((inst, target))

    gate_failures: list[str] = []
    revisions: dict[str, InstanceRevision] = {}
    stamped_files: dict[tuple[str, str, str], tuple[ArtifactRecord, ...]] = {}
    for inst, target in affected:
        parent_rev = parent_revisions.get(inst)
        parent_rid = parent_rev.revision_id if parent_rev else None
        parent_maturity = parent_rev.maturity if parent_rev else None
        if parent_maturity is not None and MATURITY_RANK[target] < MATURITY_RANK[parent_maturity]:
            gate_failures.append(
                f"instance {inst}: maturity downgrade {parent_maturity} -> {target} is not allowed"
            )
        if target == "eco" and parent_maturity not in ("rel", "eco"):
            gate_failures.append(f"instance {inst}: eco requires parent maturity rel or eco")
        slot_changes: list[SlotChange] = []
        for delta in changed_deltas_by_instance.get(inst, []):
            if delta.op == OP_REMOVE:
                slot_changes.append(SlotChange(delta.view, delta.corner, OP_REMOVE, ()))
            else:
                slot_changes.append(
                    SlotChange(delta.view, delta.corner, delta.op, delta.files)
                )
        slot_changes.sort(key=lambda c: (c.view, c.corner))
        draft_changes = tuple(slot_changes)
        revision_id = compute_revision_id(inst, parent_rid, target, draft_changes)
        stamped = _stamp_changes(draft_changes, revision_id, release_id)
        revision = InstanceRevision(
            inst, revision_id, parent_rid, target, release_id, created_at, stamped
        )
        revision.verify_id()
        new_snapshot = {k: list(v) for k, v in base_slots.get(inst, {}).items()}
        for change in stamped:
            key = (change.view, change.corner)
            if change.op == OP_REMOVE:
                new_snapshot.pop(key, None)
            else:
                new_snapshot[key] = list(change.files)
                stamped_files[(inst, change.view, change.corner)] = change.files
        gate_failures.extend(_check_gate(spec, inst, target, new_snapshot))
        revisions[inst] = revision

    final_deltas = tuple(
        replace(d, files=stamped_files[(d.instance, d.view, d.corner)])
        if (d.instance, d.view, d.corner) in stamped_files
        else d
        for d in deltas
    )
    changed_keys = {
        (d.instance, d.view, d.corner)
        for d in final_deltas
        if d.status in (STATUS_MODIFIED, STATUS_METADATA_ONLY, STATUS_REMOVED)
    }
    total_base_slots = sum(len(slots) for slots in base_slots.values())
    inherited_slots = max(0, total_base_slots - len(changed_keys))
    if not revisions:
        return PlanResult(
            release_id, baseline.release_id, baseline.commit, final_deltas,
            {}, None, (), True, inherited_slots, warnings,
        )
    instances_map = dict(baseline.instances)
    for inst, rev in revisions.items():
        instances_map[inst] = rev.revision_id
    instances_map = {k: instances_map[k] for k in sorted(instances_map)}
    changed_entries = tuple(
        ChangedEntry(
            inst, rev.revision_id, rev.parent_revision_id, rev.maturity,
            tuple(sorted(f"{c.view}:{c.corner}" for c in rev.changes)),
        )
        for inst, rev in sorted(revisions.items())
    )
    gate_info: dict[str, Any] = {
        "policy": {m: spec.gates[m].to_dict() for m in sorted(spec.gates)},
        "passed": not gate_failures,
        "checked_at": created_at,
    }
    if gate_failures:
        gate_info["failures"] = list(gate_failures)
    descriptor = ReleaseDescriptor(
        release_id, created_at, author, description, gate_info,
        instances_map, changed_entries,
    )
    return PlanResult(
        release_id, baseline.release_id, baseline.commit, final_deltas,
        revisions, descriptor, tuple(gate_failures), False, inherited_slots, warnings,
    )


def apply_plan(
    store: GitStore,
    blobstore: BlobStore,
    plan: PlanResult,
    drop_dir: Path | str,
) -> ApplyResult:
    if plan.unchanged:
        return ApplyResult(plan.release_id, False, None, None)
    if plan.gate_failures:
        raise GateError(plan.gate_failures)
    if plan.release is None:
        raise PlanError("plan has no release descriptor")
    if not store.is_clean():
        raise PlanError("metadata working tree is not clean")
    drop = Path(drop_dir)
    for inst in sorted(plan.revisions):
        for change in plan.revisions[inst].changes:
            for rec in change.files:
                sha = rec.blob.sha256
                if blobstore.exists(sha):
                    if not blobstore.verify(sha):
                        raise BlobStoreError(f"corrupt blob {sha}")
                    continue
                source = drop / rec.source_rel_path
                if rec.delivered_release != plan.release_id or not source.is_file():
                    raise PlanError(
                        f"missing blob {sha} for {rec.filename} and no drop source {source}"
                    )
                blobstore.put_file(source, expected_sha256=sha)
    metadata_files: dict[str, str] = {}
    for inst in sorted(plan.revisions):
        rev = plan.revisions[inst]
        rel = f"instances/{inst}/revisions/{rev.revision_id}.json"
        metadata_files[rel] = json.dumps(rev.to_dict(), ensure_ascii=False, indent=2) + "\n"
    metadata_files[f"releases/{plan.release_id}.json"] = (
        json.dumps(plan.release.to_dict(), ensure_ascii=False, indent=2) + "\n"
    )
    total_slots = sum(len(rev.changes) for rev in plan.revisions.values())
    revision_summary = ", ".join(
        f"{inst}@{plan.revisions[inst].revision_id}" for inst in sorted(plan.revisions)
    )
    message = (
        f"release {plan.release_id}: {len(plan.revisions)} instance(s), "
        f"{total_slots} slot change(s): {revision_summary}"
    )
    commit, tag = store.commit_release(metadata_files, plan.release_id, message)
    return ApplyResult(plan.release_id, True, commit, tag)
