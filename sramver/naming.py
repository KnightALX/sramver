"""Instance and corner identification from filenames, directories, and spec."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Iterable

import yaml

from .collector import CollectedFile
from .models import Identification
from .spec import NamingSpec, ProjectSpec

INSTANCE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
DEFAULT_VARIANT_SUFFIXES = ("_analytical", "_pruned")


class NamingError(RuntimeError):
    pass


@dataclass(frozen=True)
class IdentifiedFile:
    file: CollectedFile
    identification: Identification


def load_drop_instances(drop_dir: Path | str) -> list[str]:
    path = Path(drop_dir) / "instances.yaml"
    if not path.is_file():
        return []
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except yaml.YAMLError as exc:
        raise NamingError(f"invalid instances.yaml: {exc}") from exc
    if isinstance(data, dict):
        raw = data.get("instances")
    elif isinstance(data, list):
        raw = data
    else:
        raise NamingError("instances.yaml must be a list or a mapping with 'instances'")
    if raw is None:
        return []
    if not isinstance(raw, list) or any(not isinstance(x, str) or not INSTANCE_RE.match(x) for x in raw):
        raise NamingError("instances.yaml entries must be valid instance names")
    return list(raw)


def _normalize_corner(raw_suffix: str, naming: NamingSpec) -> tuple[str, bool]:
    if raw_suffix == "":
        return "-", False
    corner = raw_suffix
    stripped = False
    for suffix in naming.corner_strip_suffixes:
        if corner.endswith(suffix) and len(corner) > len(suffix):
            corner = corner[: -len(suffix)]
            stripped = True
    if not stripped and any(raw_suffix.endswith(v) for v in DEFAULT_VARIANT_SUFFIXES):
        raise NamingError(
            f"corner variant suffix is not configured in corner_strip_suffixes: {raw_suffix}"
        )
    return corner, stripped


def _matches_pattern(corner: str, naming: NamingSpec) -> bool:
    return any(re.match(pattern, corner, re.IGNORECASE) for pattern in naming.corner_patterns)


def _candidate_sources(
    files: list[CollectedFile],
    spec: ProjectSpec,
    existing_instances: Iterable[str],
    drop_instances: Iterable[str],
) -> dict[str, str]:
    sources: dict[str, str] = {}

    def add(instance: str, method: str) -> None:
        if not INSTANCE_RE.match(instance):
            raise NamingError(f"invalid instance name in registry: {instance!r}")
        sources.setdefault(instance, method)

    for instance in spec.naming.instances:
        add(instance, "registry")
    for instance in existing_instances:
        add(instance, "registry")
    for instance in drop_instances:
        add(instance, "registry")
    all_stems = [Path(f.filename).stem for f in files]
    known = set(sources)
    for f in files:
        if not spec.views[f.view].corner:
            stem = Path(f.filename).stem
            if INSTANCE_RE.match(stem):
                sources.setdefault(stem, "inferred")
        for part in PurePosixPath(f.source_rel_path).parts[:-1]:
            if not INSTANCE_RE.match(part):
                continue
            if part in known or any(
                stem == part or stem.startswith(part + "_") for stem in all_stems
            ):
                sources.setdefault(part, "inferred")
    return sources


def _identify_corner(
    stem: str, sources: dict[str, str], candidates: list[str], naming: NamingSpec
) -> Identification:
    for instance in candidates:
        if stem == instance:
            return Identification(sources[instance], instance, "-")
        if stem.startswith(instance + "_"):
            raw = stem[len(instance) + 1:]
            if not raw:
                continue
            corner, _ = _normalize_corner(raw, naming)
            if corner != "-" and not _matches_pattern(corner, naming):
                continue
            return Identification(sources[instance], instance, corner)
    matches: list[Identification] = []
    for idx, ch in enumerate(stem):
        if ch != "_":
            continue
        instance = stem[:idx]
        raw = stem[idx + 1:]
        if not raw or not INSTANCE_RE.match(instance):
            continue
        corner, _ = _normalize_corner(raw, naming)
        if corner == "-" or not _matches_pattern(corner, naming):
            continue
        matches.append(Identification("inferred", instance, corner))
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        options = ", ".join(f"{m.instance}:{m.corner}" for m in matches)
        raise NamingError(f"ambiguous instance/corner for {stem}: {options}")
    listed = ", ".join(candidates) or "-"
    raise NamingError(
        f"cannot identify instance/corner for {stem} (candidates: {listed})"
    )


def identify_files(
    files: list[CollectedFile],
    spec: ProjectSpec,
    existing_instances: Iterable[str] = (),
    drop_instances: Iterable[str] = (),
) -> list[IdentifiedFile]:
    sources = _candidate_sources(files, spec, existing_instances, drop_instances)
    candidates = sorted(sources, key=lambda name: (-len(name), name))
    identified: list[IdentifiedFile] = []
    for f in files:
        view = spec.views[f.view]
        stem = Path(f.filename).stem
        if view.corner:
            ident = _identify_corner(stem, sources, candidates, spec.naming)
        else:
            if stem not in sources:
                raise NamingError(f"cannot identify instance/corner for {stem}")
            ident = Identification(sources[stem], stem, "-")
        identified.append(IdentifiedFile(file=f, identification=ident))
    return sorted(identified, key=lambda item: item.file.source_rel_path)
