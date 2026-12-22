"""Materialize a release snapshot from the blob store into an archive tree."""
from __future__ import annotations

import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from .blobstore import BlobStore
from .index import loader_for, resolve_snapshot
from .models import ArtifactRecord
from .spec import ConfigError, ProjectSpec, load_spec
from .store import GitStore, GitStoreError

EXPORT_LAYOUTS = ("by-instance", "flat-by-view")


class ExportError(RuntimeError):
    pass


@dataclass(frozen=True)
class ExportReport:
    release_id: str
    out_dir: Path
    layout: str
    only_changed: bool
    base_release_id: Optional[str]
    dry_run: bool
    atomic: bool
    written: tuple[Path, ...]
    skipped_unchanged: tuple[Path, ...]


def _load_optional_spec(repo: Path) -> Optional[ProjectSpec]:
    spec_path = repo / "sramver.yaml"
    if not spec_path.is_file():
        return None
    try:
        return load_spec(spec_path)
    except ConfigError:
        return None


def _resolve_base_state(
    store: GitStore, commit: str, base: Optional[str]
) -> tuple[Optional[str], Optional[str], Optional[dict[str, str]]]:
    """Return (base_commit, base_release_id, base_instances_map) or (None, None, None)."""
    if base is not None:
        try:
            base_commit, base_rel = store.resolve_release(base)
            desc = store.read_release(base_commit, base_rel)
            return base_commit, base_rel, dict(desc.instances)
        except GitStoreError as exc:
            raise ExportError(f"cannot resolve base release {base!r}: {exc}") from exc

    cp = store._git("rev-parse", "--verify", f"{commit}^", check=False)
    if cp.returncode != 0:
        return None, None, None
    parent_commit = cp.stdout.strip()
    parent_rel = store.release_id_at_commit(parent_commit)
    if not parent_rel:
        return None, None, None
    desc = store.read_release(parent_commit, parent_rel)
    return parent_commit, parent_rel, dict(desc.instances)


def _atomic_write_bytes(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.parent / f".{dest.name}.sramver-tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    try:
        tmp.write_bytes(data)
        os.replace(tmp, dest)
    except BaseException:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def export_release_report(
    repo: Path | str,
    release_id: str,
    out_dir: Path | str,
    blobstore: BlobStore,
    instance: Optional[str] = None,
    *,
    layout: str = "by-instance",
    only_changed: bool = False,
    base: Optional[str] = None,
    atomic: bool = True,
    dry_run: bool = False,
) -> ExportReport:
    if layout not in EXPORT_LAYOUTS:
        raise ExportError(
            f"unsupported export layout {layout!r}; expected one of {', '.join(EXPORT_LAYOUTS)}"
        )
    store = GitStore(repo)
    commit, resolved_id = store.resolve_release(release_id)
    descriptor = store.read_release(commit, resolved_id)
    if instance is not None and instance not in descriptor.instances:
        raise ExportError(f"instance {instance} not present in release {resolved_id}")
    targets = [instance] if instance is not None else sorted(descriptor.instances)
    loader = loader_for(store, commit)
    spec = _load_optional_spec(store.repo)
    out_root = Path(out_dir)

    base_release_id: Optional[str] = None
    base_slots_by_inst: dict[str, dict[tuple[str, str], dict[str, ArtifactRecord]]] = {}
    if only_changed:
        base_commit, base_release_id, base_instances = _resolve_base_state(
            store, commit, base
        )
        if base_commit is not None and base_instances is not None:
            base_loader = loader_for(store, base_commit)
            for inst in targets:
                if inst in base_instances:
                    raw_slots = resolve_snapshot(base_loader, inst, base_instances[inst])
                    base_slots_by_inst[inst] = {
                        slot_key: {rec.filename: rec for rec in recs}
                        for slot_key, recs in raw_slots.items()
                    }

    # First pass: collect all target entries and check collisions across all instances
    planned: list[tuple[Path, ArtifactRecord, bool]] = []
    seen_paths: dict[str, str] = {}
    for inst in targets:
        slots = resolve_snapshot(loader, inst, descriptor.instances[inst])
        base_inst_slots = base_slots_by_inst.get(inst)
        for (view, corner), files in sorted(slots.items()):
            view_dir = spec.dir_name_for_view(view) if spec is not None else view
            base_slot_files = (
                base_inst_slots.get((view, corner), {})
                if base_inst_slots is not None
                else {}
            )
            for record in files:
                if layout == "flat-by-view":
                    rel_path = Path(view_dir) / record.filename
                else:
                    rel_path = Path(inst) / view_dir / record.filename
                key = rel_path.as_posix()
                if key in seen_paths and seen_paths[key] != record.blob.sha256:
                    raise ExportError(f"export path collision with different content: {key}")
                seen_paths[key] = record.blob.sha256

                unchanged = False
                if only_changed and base_inst_slots is not None:
                    prev = base_slot_files.get(record.filename)
                    if prev is not None and prev.blob.sha256 == record.blob.sha256:
                        unchanged = True
                planned.append((out_root / rel_path, record, unchanged))

    written: list[Path] = []
    skipped_unchanged: list[Path] = []
    for dest, record, unchanged in planned:
        if unchanged:
            skipped_unchanged.append(dest)
            continue
        if dry_run:
            written.append(dest)
            continue
        data = blobstore.get(record.blob.sha256)
        if atomic:
            _atomic_write_bytes(dest, data)
        else:
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        written.append(dest)

    return ExportReport(
        release_id=resolved_id,
        out_dir=out_root.resolve(),
        layout=layout,
        only_changed=only_changed,
        base_release_id=base_release_id,
        dry_run=dry_run,
        atomic=atomic,
        written=tuple(written),
        skipped_unchanged=tuple(skipped_unchanged),
    )


def export_release(
    repo: Path | str,
    release_id: str,
    out_dir: Path | str,
    blobstore: BlobStore,
    instance: Optional[str] = None,
    *,
    layout: str = "by-instance",
    only_changed: bool = False,
    base: Optional[str] = None,
    atomic: bool = True,
    dry_run: bool = False,
) -> list[Path]:
    report = export_release_report(
        repo,
        release_id,
        out_dir,
        blobstore,
        instance=instance,
        layout=layout,
        only_changed=only_changed,
        base=base,
        atomic=atomic,
        dry_run=dry_run,
    )
    return list(report.written)
