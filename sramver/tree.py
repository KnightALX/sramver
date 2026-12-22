"""Git release DAG layout and ASCII tree rendering for sramver v2."""
from __future__ import annotations

import copy
import json

from typing import Any, Iterable, Optional

from .cache import TREE_CACHE, _MISS
from .models import InstanceRevision, ReleaseDescriptor
from .store import GitStore, GitStoreError


def layout_dag(commits: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """Assign lanes and render rail strings for commits in newest-first topo order."""
    rows: list[dict[str, Any]] = []
    active: list[Optional[str]] = []
    for commit in commits:
        commit_hash = commit["hash"]
        parents = list(commit.get("parents") or [])

        lane: Optional[int] = next(
            (i for i, value in enumerate(active) if value == commit_hash), None
        )
        if lane is None:
            lane = next((i for i, value in enumerate(active) if value is None), None)
        if lane is None:
            active.append(None)
            lane = len(active) - 1

        active_before = list(active)
        active[lane] = None

        parent_targets: list[tuple[str, int]] = []
        assigned_targets: set[int] = set()
        for idx, parent in enumerate(parents):
            existing = next(
                (i for i, value in enumerate(active) if value == parent), None
            )
            if existing is not None:
                target = existing
            elif idx == 0 and active[lane] is None and lane not in assigned_targets:
                target = lane
            else:
                target = next(
                    (
                        i
                        for i, value in enumerate(active)
                        if value is None and i not in assigned_targets
                    ),
                    None,
                )
                if target is None:
                    active.append(None)
                    target = len(active) - 1
            active[target] = parent
            assigned_targets.add(target)
            parent_targets.append((parent, target))

        active_after = list(active)
        while active_after and active_after[-1] is None:
            active_after.pop()
        while active and active[-1] is None:
            active.pop()

        lanes_before: list[Optional[str]] = [
            None if i == lane else value for i, value in enumerate(active_before)
        ]
        while lanes_before and lanes_before[-1] is None:
            lanes_before.pop()

        targets = sorted({target for _parent, target in parent_targets})
        right_targets = [t for t in targets if t > lane]
        left_targets = [t for t in targets if t < lane]
        max_lanes = max(
            len(active_before),
            len(active_after),
            lane + 1,
            len(lanes_before),
            max((t + 1 for t in targets if t != lane), default=0),
        )
        chars = [" "] * (2 * max_lanes - 1)
        for i, value in enumerate(active_before):
            if value is not None and i != lane:
                chars[2 * i] = "│"
        chars[2 * lane] = "●"

        for p in left_targets:
            chars[2 * p + 1 : 2 * lane] = ["─"] * (2 * lane - (2 * p + 1))
        for p in left_targets:
            chars[2 * p] = "├" if active_before[p] is not None else "╭"

        for p in right_targets:
            chars[2 * lane + 1 : 2 * p] = ["─"] * (2 * p - (2 * lane + 1))
        rightmost = max(right_targets) if right_targets else None
        for p in right_targets:
            existed = p < len(active_before) and active_before[p] is not None
            if p == rightmost:
                chars[2 * p] = "┤" if existed else "╮"
            else:
                chars[2 * p] = "┼" if existed else "┬"

        # Horizontal connectors may cross active lanes between their endpoints.
        # Restore those intermediate vertical rails as crossings instead of
        # leaving the horizontal fill to erase them.
        for i, value in enumerate(active_before):
            if i != lane and value is not None and chars[2 * i] == "─":
                chars[2 * i] = "┼"

        rail = "".join(chars).rstrip()

        branches = list(commit.get("branches") or [])
        tags = list(commit.get("tags") or [])
        release_tags = [
            tag[len("release/"):] for tag in tags if tag.startswith("release/")
        ]
        row = dict(commit)
        row.update(
            {
                "lane": lane,
                "lane_count": max_lanes,
                "lanes_before": lanes_before,
                "lanes_after": active_after,
                "rail": rail,
                "branches": branches,
                "tags": tags,
                "is_release": bool(release_tags),
                "release_id": release_tags[0] if release_tags else None,
            }
        )
        rows.append(row)
    return rows


def build_tree(store: GitStore) -> dict[str, Any]:
    try:
        head = store.resolve_head_fast()
    except GitStoreError:
        head = ""
    cache_key = (str(store.repo), head)
    if head:
        cached = TREE_CACHE.get(cache_key)
        if cached is not _MISS:
            return copy.deepcopy(cached)

    commits = layout_dag(store.list_commits())
    releases: list[dict[str, Any]] = []
    branches: set[str] = set()
    instances_union: set[str] = set()

    rel_specs: list[str] = []
    for row in commits:
        branches.update(row.get("branches") or [])
        rid = row.get("release_id")
        if rid:
            rel_specs.append(f"{row['hash']}:releases/{rid}.json")
    rel_raw = store.read_texts_batch(rel_specs) if rel_specs else {}

    descriptors: dict[tuple[str, str], ReleaseDescriptor] = {}
    rev_specs: list[str] = []
    for row in commits:
        release_id = row.get("release_id")
        if not release_id:
            continue
        commit = row["hash"]
        spec = f"{commit}:releases/{release_id}.json"
        raw = rel_raw.get(spec)
        if raw is None:
            row["release"] = {"release_id": release_id, "error": f"missing {spec}"}
            continue
        try:
            data = json.loads(raw)
            if data.get("release_id") != release_id:
                raise ValueError(f"release_id mismatch in releases/{release_id}.json")
            descriptor = ReleaseDescriptor.from_dict(data)
        except (ValueError, KeyError, json.JSONDecodeError) as exc:
            row["release"] = {"release_id": release_id, "error": str(exc)}
            continue
        descriptors[(commit, release_id)] = descriptor
        for inst, rev_id in descriptor.instances.items():
            rev_specs.append(f"{commit}:instances/{inst}/revisions/{rev_id}.json")

    rev_raw = store.read_texts_batch(rev_specs) if rev_specs else {}

    for row in commits:
        release_id = row.get("release_id")
        if not release_id:
            continue
        commit = row["hash"]
        descriptor = descriptors.get((commit, release_id))
        if descriptor is None:
            continue
        instances: dict[str, dict[str, Any]] = {}
        maturity_counts: dict[str, int] = {}
        for instance in sorted(descriptor.instances):
            revision_id = descriptor.instances[instance]
            instances_union.add(instance)
            rspec = f"{commit}:instances/{instance}/revisions/{revision_id}.json"
            rtxt = rev_raw.get(rspec)
            if rtxt is None:
                instances[instance] = {
                    "revision_id": revision_id,
                    "error": f"missing {rspec}",
                }
                continue
            try:
                revision = InstanceRevision.from_dict(json.loads(rtxt))
            except (ValueError, KeyError, json.JSONDecodeError) as exc:
                instances[instance] = {
                    "revision_id": revision_id,
                    "error": str(exc),
                }
                continue
            instances[instance] = {
                "revision_id": revision_id,
                "maturity": revision.maturity,
                "parent_revision_id": revision.parent_revision_id,
                "slot_change_count": len(revision.changes),
            }
            maturity_counts[revision.maturity] = (
                maturity_counts.get(revision.maturity, 0) + 1
            )
        gate = descriptor.gate
        gate_passed = bool(gate.get("passed", False))
        release = {
            "release_id": release_id,
            "created_at": descriptor.created_at,
            "author": descriptor.author,
            "description": descriptor.description,
            "gate_passed": gate_passed,
            "gate": gate,
            "instance_count": len(descriptor.instances),
            "changed_instances": len(descriptor.changed),
            "changed_slots": sum(len(c.slot_changes) for c in descriptor.changed),
            "maturity_counts": maturity_counts,
            "instances": instances,
            "changed": [c.to_dict() for c in descriptor.changed],
        }
        row["release"] = release
        releases.append(
            {
                "release_id": release_id,
                "commit": commit,
                "short": row.get("short", commit[:7]),
                "date": row.get("date", ""),
                "author": row.get("author", descriptor.author),
                "gate_passed": gate_passed,
            }
        )
    result = {
        "commits": commits,
        "branches": sorted(branches),
        "releases": releases,
        "instances": sorted(instances_union),
    }
    if head:
        TREE_CACHE.put(cache_key, result)
        return copy.deepcopy(result)
    return result


def build_instance_lineage(
    store: GitStore, instance: str, revision_id: str, commit: str = "HEAD"
) -> list[dict[str, Any]]:
    rev_map = store.read_instance_revisions_batch(instance, commit=commit)
    tag_map = store.list_release_tags()
    chain = []
    seen: set[str] = set()
    current: Optional[str] = revision_id
    while current is not None:
        if current in seen:
            raise ValueError(f"cycle in revision chain for {instance} at {current}")
        seen.add(current)
        revision = rev_map.get(current) or store.read_revision(instance, current, commit=commit)
        chain.append(revision)
        current = revision.parent_revision_id
    lineage: list[dict[str, Any]] = []
    for revision in reversed(chain):
        release_commit = tag_map.get(revision.release_id)
        release_tag = store.tag_name(revision.release_id) if release_commit else None
        lineage.append(
            {
                "revision_id": revision.revision_id,
                "parent_revision_id": revision.parent_revision_id,
                "release_id": revision.release_id,
                "maturity": revision.maturity,
                "created_at": revision.created_at,
                "slot_change_count": len(revision.changes),
                "commit": release_commit,
                "tag": release_tag,
            }
        )
    return lineage


def format_ascii(tree_data: dict[str, Any]) -> str:
    lines: list[str] = []
    for row in tree_data.get("commits", []):
        line = (
            f"{row['rail']} {row.get('short', row.get('hash', '')[:7])} "
            f"{str(row.get('date', ''))[:10]} {row.get('author', '')} "
            f"{row.get('subject', '')}"
        )
        for branch in row.get("branches", []):
            line += f" [{branch}]"
        for tag in row.get("tags", []):
            if not tag.startswith("release/"):
                line += f" <{tag}>"
        lines.append(line)
        release = row.get("release")
        if release:
            indent = " " * (len(row["rail"]) + 1)
            if release.get("error"):
                lines.append(
                    f"{indent}release/{release.get('release_id', '?')} "
                    f"error={release['error']}"
                )
                continue
            maturity = ",".join(
                f"{key}={value}"
                for key, value in sorted(
                    release.get("maturity_counts", {}).items()
                )
            ) or "-"
            gate = "PASS" if release.get("gate_passed") else "FAIL"
            lines.append(
                f"{indent}release/{release['release_id']} gate={gate} "
                f"instances={release['instance_count']} "
                f"changed={release['changed_instances']} "
                f"slots={release['changed_slots']} maturity={maturity}"
            )
    return "\n".join(lines)
