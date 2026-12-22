"""Recursive collection, symlink skipping, and extension-based view classification."""
from __future__ import annotations

import fnmatch
import os
import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Optional

from .header import analyze_file
from .models import HeaderInfo
from .spec import ProjectSpec, ViewSpec


class CollectionError(RuntimeError):
    pass


@dataclass(frozen=True)
class CollectedFile:
    abs_path: Path
    filename: str
    source_rel_path: str
    view: str
    raw_sha256: str
    canonical_sha256: str
    size: int
    header: HeaderInfo
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class AutoDetectedView:
    name: str
    extension: str
    count: int
    total_files: int
    text: bool
    corner: bool
    candidates: tuple[tuple[str, int], ...] = ()
    skipped_files: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "extension": self.extension,
            "count": self.count,
            "total_files": self.total_files,
            "text": self.text,
            "corner": self.corner,
            "candidates": [
                {"extension": ext, "count": cnt} for ext, cnt in self.candidates
            ],
            "skipped_files": list(self.skipped_files),
        }


@dataclass(frozen=True)
class CollectionReport:
    files: list[CollectedFile]
    skipped_symlinks: tuple[str, ...] = ()
    auto_detected_views: tuple[AutoDetectedView, ...] = ()
    warnings: tuple[str, ...] = ()
    effective_spec: Optional[ProjectSpec] = None


def _is_excluded(rel: str, name: str, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern):
            return True
        if pattern.endswith("/**") and rel == pattern[:-3]:
            return True
    return False


def _is_binary_sample(data: bytes) -> bool:
    if not data:
        return False
    if b"\x00" in data:
        return True
    decoded = data.decode("utf-8", errors="replace")
    if not decoded:
        return False
    bad = sum(
        1
        for ch in decoded
        if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\t\n\r\f\v")
    )
    return (bad / len(decoded)) > 0.10


def _detect_is_text(paths: list[Path]) -> bool:
    for path in paths[:2]:
        try:
            with path.open("rb") as fh:
                sample = fh.read(8192)
        except OSError:
            continue
        if _is_binary_sample(sample):
            return False
    return True


def _detect_is_corner(
    paths: list[Path], spec: ProjectSpec, known_instances: tuple[str, ...]
) -> bool:
    patterns = spec.naming.corner_patterns
    strip_suffixes = spec.naming.corner_strip_suffixes
    ordered_instances = sorted(known_instances, key=len, reverse=True)

    def matches_corner(token: str) -> bool:
        if not token:
            return False
        cleaned = token
        for suf in strip_suffixes:
            if cleaned.endswith(suf) and len(cleaned) > len(suf):
                cleaned = cleaned[: -len(suf)]
        return any(re.match(p, cleaned, re.IGNORECASE) for p in patterns)

    for path in paths[:8]:
        stem = path.stem
        matched_inst = False
        for inst in ordered_instances:
            if stem == inst:
                matched_inst = True
                break
            if stem.startswith(inst + "_"):
                matched_inst = True
                if matches_corner(stem[len(inst) + 1 :]):
                    return True
                break
        if not matched_inst and "_" in stem:
            # Check trailing suffix splits when instance isn't pre-registered
            parts = stem.split("_")
            for idx in range(1, len(parts)):
                candidate = "_".join(parts[idx:])
                if matches_corner(candidate):
                    return True
    return False


def _auto_detect_views(
    root: Path,
    candidate_files: list[tuple[Path, str]],
    spec: ProjectSpec,
) -> tuple[dict[str, ViewSpec], list[AutoDetectedView], set[str], list[str]]:
    known_dirs = spec.dir_names()
    ignore_exts = set(spec.naming.auto_detect_ignore_extensions)
    by_top_dir: dict[str, list[tuple[Path, str]]] = {}
    for full, rel in candidate_files:
        parts = PurePosixPath(rel).parts
        if len(parts) <= 1:
            continue
        top = parts[0]
        if top.startswith(".") or top in known_dirs:
            continue
        by_top_dir.setdefault(top, []).append((full, rel))

    extra_views: dict[str, ViewSpec] = {}
    detected_list: list[AutoDetectedView] = []
    skipped_rels: set[str] = set()
    warnings: list[str] = []

    for top_dir in sorted(by_top_dir):
        items = by_top_dir[top_dir]
        # Only inspect directories that contain at least one unclassified non-hidden file
        unclassified: list[tuple[Path, str, str]] = []
        for full, rel in items:
            if full.name.startswith("."):
                continue
            ext = full.suffix.lower()
            if spec.view_for_extension(ext) is not None:
                continue
            unclassified.append((full, rel, ext))
        if not unclassified:
            continue

        counts: dict[str, int] = {}
        no_ext_rels: list[str] = []
        ignored_rels: list[str] = []
        for _full, rel, ext in unclassified:
            if not ext:
                no_ext_rels.append(rel)
            elif ext in ignore_exts:
                ignored_rels.append(rel)
            else:
                counts[ext] = counts.get(ext, 0) + 1

        if not counts:
            # Only ignored/no-ext files in this unknown subdir
            for rel in ignored_rels:
                skipped_rels.add(rel)
            if no_ext_rels:
                for rel in no_ext_rels:
                    skipped_rels.add(rel)
                warnings.append(
                    f"[auto-detect] view '{top_dir}': skipped {len(no_ext_rels)} file(s) without extension"
                )
            continue

        ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
        dominant_ext, dom_count = ranked[0]
        # Skip if another already-auto-detected view claimed this extension
        claimed_by = next(
            (v.name for v in extra_views.values() if dominant_ext in v.extensions),
            None,
        )
        if claimed_by is not None:
            warnings.append(
                f"[auto-detect] view '{top_dir}': dominant ext '{dominant_ext}' already claimed by auto-detected view '{claimed_by}'"
            )
            continue

        dom_paths = [full for full, _rel, ext in unclassified if ext == dominant_ext]
        is_text = _detect_is_text(dom_paths)
        is_corner = _detect_is_corner(dom_paths, spec, spec.naming.instances)

        other_rels = [
            rel
            for _full, rel, ext in unclassified
            if ext != dominant_ext
        ]
        for rel in other_rels:
            skipped_rels.add(rel)

        extra_views[top_dir] = ViewSpec(
            name=top_dir,
            extensions=(dominant_ext,),
            text=is_text,
            corner=is_corner,
            auto_detected=True,
        )
        detected_list.append(
            AutoDetectedView(
                name=top_dir,
                extension=dominant_ext,
                count=dom_count,
                total_files=len(unclassified),
                text=is_text,
                corner=is_corner,
                candidates=tuple(ranked),
                skipped_files=tuple(sorted(other_rels)),
            )
        )
        msg = (
            f"[auto-detected] view '{top_dir}' -> ext='{dominant_ext}' "
            f"({dom_count}/{len(unclassified)} files), text={is_text}, corner={is_corner}"
        )
        if other_rels:
            msg += f"; skipped {len(other_rels)} file(s) with other ext"
        if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
            cand_str = ", ".join(f"{e}:{c}" for e, c in ranked)
            msg += f" (TIE: {cand_str}; please verify and pin in sramver.yaml)"
        warnings.append(msg)

    return extra_views, detected_list, skipped_rels, warnings


def collect_drop_report(
    drop_dir: Path | str,
    spec: ProjectSpec,
    *,
    auto_detect_views: Optional[bool] = None,
) -> CollectionReport:
    root = Path(drop_dir)
    if not root.is_dir():
        raise CollectionError(f"drop_dir not found: {root}")

    effective_auto = (
        spec.naming.auto_detect_views
        if auto_detect_views is None
        else bool(auto_detect_views)
    )
    skipped_symlinks: list[str] = []
    candidate_files: list[tuple[Path, str]] = []

    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames.sort()
        filenames.sort()
        kept_dirs: list[str] = []
        for d in dirnames:
            full = Path(dirpath) / d
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                skipped_symlinks.append(rel)
                continue
            if _is_excluded(rel, d, spec.naming.exclude_globs):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        for fn in filenames:
            full = Path(dirpath) / fn
            rel = full.relative_to(root).as_posix()
            if full.is_symlink():
                skipped_symlinks.append(rel)
                continue
            if rel == "instances.yaml":
                continue
            if _is_excluded(rel, fn, spec.naming.exclude_globs):
                continue
            candidate_files.append((full, rel))

    candidate_files.sort(key=lambda item: item[1])

    extra_views: dict[str, ViewSpec] = {}
    detected_views: list[AutoDetectedView] = []
    skipped_rels: set[str] = set()
    warnings: list[str] = []

    if effective_auto:
        extra_views, detected_views, skipped_rels, warnings = _auto_detect_views(
            root, candidate_files, spec
        )
    effective_spec = spec.with_extra_views(extra_views) if extra_views else spec

    collected: list[CollectedFile] = []
    errors: list[str] = []
    for path, rel in candidate_files:
        if rel in skipped_rels:
            continue
        ext = path.suffix.lower()
        view = effective_spec.view_for_extension(ext)
        if view is None:
            errors.append(f"unclassified extension: {rel}")
            continue
        try:
            analysis = analyze_file(path, ext=ext, is_binary=not view.text)
        except OSError as exc:
            errors.append(f"cannot read {rel}: {exc}")
            continue
        collected.append(
            CollectedFile(
                abs_path=path.resolve(),
                filename=path.name,
                source_rel_path=rel,
                view=view.name,
                raw_sha256=analysis.raw_sha256,
                canonical_sha256=analysis.canonical_sha256,
                size=analysis.size_bytes,
                header=analysis.header,
                warnings=tuple(analysis.warnings),
            )
        )
    if errors:
        raise CollectionError("; ".join(errors))
    return CollectionReport(
        files=collected,
        skipped_symlinks=tuple(sorted(skipped_symlinks)),
        auto_detected_views=tuple(detected_views),
        warnings=tuple(warnings),
        effective_spec=effective_spec,
    )


def collect_drop(drop_dir: Path | str, spec: ProjectSpec) -> list[CollectedFile]:
    return collect_drop_report(drop_dir, spec).files
