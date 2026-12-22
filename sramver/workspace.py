"""Multi-platform / multi-project workspace registry and read-only overview layer."""
from __future__ import annotations

import fnmatch
import json
import concurrent.futures
import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional, Sequence

import yaml

from .cache import DROPS_CACHE, _MISS, cache_enabled
from .store import GitStore, GitStoreError
from .tree import build_tree

SUMMARY_CACHE_SCHEMA_VERSION = "2"
DROPS_CACHE_TTL_S = 5.0

WORKSPACE_SCHEMA = "sramver.workspace.v1"
_PLATFORM_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
_PROJECT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_DATE_DROP_RE = re.compile(r"^\d{8}")
_MATURITY_RANK = {"early": 0, "pre": 1, "rel": 2, "eco": 3}


class WorkspaceError(ValueError):
    """Raised when workspace.yaml or project resolution is invalid."""


@dataclass(frozen=True)
class PlatformSpec:
    name: str
    data_root: Path
    blob_store: Optional[Path] = None
    spec_template: Optional[Path] = None
    exclude_projects: tuple[str, ...] = ()


@dataclass(frozen=True)
class WorkspaceSpec:
    name: str
    config_path: Path
    base_dir: Path
    meta_root: Path
    blob_store: Path
    cache_path: Optional[Path]
    default_spec: Optional[Path]
    exclude_projects: tuple[str, ...]
    platforms: dict[str, PlatformSpec]


@dataclass(frozen=True)
class ProjectRef:
    platform: str
    name: str
    key: str
    data_dir: Path
    repo_dir: Path
    blob_store: Path
    spec_path: Optional[Path]
    initialized: bool


def _resolve_path(base_dir: Path, raw: Any, field: str) -> Path:
    if not isinstance(raw, str) or not raw.strip():
        raise WorkspaceError(f"{field} must be a non-empty path string")
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = base_dir / p
    return p.resolve()


def _resolve_optional_path(base_dir: Path, raw: Any, field: str) -> Optional[Path]:
    if raw is None or raw == "":
        return None
    return _resolve_path(base_dir, raw, field)


def _str_tuple(raw: Any, field: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or not all(isinstance(x, str) for x in raw):
        raise WorkspaceError(f"{field} must be a list of strings")
    return tuple(raw)


def load_workspace(path: Path | str) -> WorkspaceSpec:
    cfg_path = Path(path).expanduser().resolve()
    if not cfg_path.is_file():
        raise WorkspaceError(f"workspace config not found: {cfg_path}")
    try:
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise WorkspaceError(f"failed to parse workspace config {cfg_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise WorkspaceError("workspace config must be a YAML mapping")
    schema = raw.get("schema")
    if schema != WORKSPACE_SCHEMA:
        raise WorkspaceError(
            f"unsupported workspace schema {schema!r}; expected {WORKSPACE_SCHEMA!r}"
        )
    base_dir = cfg_path.parent
    name = str(raw.get("name") or base_dir.name).strip() or "sramver-workspace"
    meta_root = _resolve_path(base_dir, raw.get("meta_root"), "meta_root")
    blob_store = _resolve_path(base_dir, raw.get("blob_store"), "blob_store")
    cache_path = _resolve_optional_path(base_dir, raw.get("cache_path"), "cache_path")
    default_spec = _resolve_optional_path(base_dir, raw.get("default_spec"), "default_spec")
    exclude_projects = _str_tuple(raw.get("exclude_projects"), "exclude_projects")

    raw_platforms = raw.get("platforms")
    if not isinstance(raw_platforms, dict) or not raw_platforms:
        raise WorkspaceError("platforms must be a non-empty mapping")

    platforms: dict[str, PlatformSpec] = {}
    for pname, pcfg in raw_platforms.items():
        if not isinstance(pname, str) or not _PLATFORM_NAME_RE.match(pname):
            raise WorkspaceError(f"invalid platform name: {pname!r}")
        if not isinstance(pcfg, dict):
            raise WorkspaceError(f"platform {pname!r} must be a mapping")
        data_root = _resolve_path(base_dir, pcfg.get("data_root"), f"platforms.{pname}.data_root")
        p_blob = _resolve_optional_path(
            base_dir, pcfg.get("blob_store"), f"platforms.{pname}.blob_store"
        )
        p_spec = _resolve_optional_path(
            base_dir, pcfg.get("spec_template"), f"platforms.{pname}.spec_template"
        )
        p_excl = _str_tuple(
            pcfg.get("exclude_projects"), f"platforms.{pname}.exclude_projects"
        )
        platforms[pname] = PlatformSpec(
            name=pname,
            data_root=data_root,
            blob_store=p_blob,
            spec_template=p_spec,
            exclude_projects=p_excl,
        )

    return WorkspaceSpec(
        name=name,
        config_path=cfg_path,
        base_dir=base_dir,
        meta_root=meta_root,
        blob_store=blob_store,
        cache_path=cache_path,
        default_spec=default_spec,
        exclude_projects=exclude_projects,
        platforms=platforms,
    )


def _is_excluded_project(name: str, patterns: tuple[str, ...]) -> bool:
    return any(fnmatch.fnmatch(name, pat) for pat in patterns)


def _is_real_dir(path: Path) -> bool:
    try:
        return path.is_dir() and not path.is_symlink()
    except OSError:
        return False


def discover_projects(ws: WorkspaceSpec) -> list[ProjectRef]:
    refs: list[ProjectRef] = []
    for pname in sorted(ws.platforms.keys()):
        pspec = ws.platforms[pname]
        excl = ws.exclude_projects + pspec.exclude_projects
        found: set[str] = set()

        # 1) Live data_root first-level real subdirectories (skip symlinks & excludes)
        try:
            if _is_real_dir(pspec.data_root):
                for entry in pspec.data_root.iterdir():
                    if not _is_real_dir(entry):
                        continue
                    if _is_excluded_project(entry.name, excl):
                        continue
                    found.add(entry.name)
        except OSError:
            # Offline / unmounted data_root is allowed; fall back to metadata repos
            pass

        # 2) Already-initialized metadata repos under meta_root/<platform>/
        meta_platform_dir = ws.meta_root / pname
        try:
            if _is_real_dir(meta_platform_dir):
                for entry in meta_platform_dir.iterdir():
                    if not _is_real_dir(entry):
                        continue
                    if _is_excluded_project(entry.name, excl):
                        continue
                    if (entry / ".git").exists():
                        found.add(entry.name)
        except OSError:
            pass

        effective_blob = pspec.blob_store or ws.blob_store
        effective_spec = pspec.spec_template or ws.default_spec
        for proj in sorted(found):
            repo_dir = (ws.meta_root / pname / proj).resolve()
            data_dir = (pspec.data_root / proj).resolve()
            initialized = (repo_dir / ".git").exists()
            refs.append(
                ProjectRef(
                    platform=pname,
                    name=proj,
                    key=f"{pname}/{proj}",
                    data_dir=data_dir,
                    repo_dir=repo_dir,
                    blob_store=effective_blob,
                    spec_path=effective_spec,
                    initialized=initialized,
                )
            )
    refs.sort(key=lambda r: (r.platform, r.name))
    return refs


def resolve_project_ref(ws: WorkspaceSpec, platform: str, project: str) -> ProjectRef:
    if platform not in ws.platforms:
        raise WorkspaceError(f"unknown platform: {platform!r}")
    for ref in discover_projects(ws):
        if ref.platform == platform and ref.name == project:
            return ref
    raise WorkspaceError(f"project not found: {platform}/{project}")


def init_project(
    ws: WorkspaceSpec,
    platform: str,
    project: str,
    *,
    spec_override: Optional[Path | str] = None,
) -> dict[str, Any]:
    if platform not in ws.platforms:
        raise WorkspaceError(f"unknown platform: {platform!r}")
    if not project or not _PROJECT_NAME_RE.match(project):
        raise WorkspaceError(f"invalid project name: {project!r}")

    pspec = ws.platforms[platform]
    repo_dir = (ws.meta_root / platform / project).resolve()
    blob_store = (pspec.blob_store or ws.blob_store).resolve()
    key = f"{platform}/{project}"

    store = GitStore(repo_dir)
    if (repo_dir / ".git").exists():
        try:
            head = store.head_commit()
            _ensure_local_config(repo_dir, blob_store)
            blob_store.mkdir(parents=True, exist_ok=True)
            return {
                "platform": platform,
                "project": project,
                "key": key,
                "repo": str(repo_dir),
                "blob_store": str(blob_store),
                "commit": head,
                "status": "already_initialized",
            }
        except GitStoreError:
            pass

    spec_src = (
        Path(spec_override).expanduser().resolve()
        if spec_override is not None
        else (pspec.spec_template or ws.default_spec)
    )
    if spec_src is None or not spec_src.is_file():
        raise WorkspaceError(
            f"spec template not found for {key}: {spec_src}"
        )

    spec_text = spec_src.read_text(encoding="utf-8")
    head = store.init(spec_text)
    blob_store.mkdir(parents=True, exist_ok=True)
    _ensure_local_config(repo_dir, blob_store)
    return {
        "platform": platform,
        "project": project,
        "key": key,
        "repo": str(repo_dir),
        "blob_store": str(blob_store),
        "commit": head,
        "status": "initialized",
    }


def _ensure_local_config(repo_dir: Path, blob_store: Path) -> None:
    cfg_dir = repo_dir / ".sramver"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    cfg_file = cfg_dir / "config.json"
    existing: dict[str, Any] = {}
    if cfg_file.is_file():
        try:
            loaded = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}
    if existing.get("blob_store") != str(blob_store):
        existing["blob_store"] = str(blob_store)
        cfg_file.write_text(
            json.dumps(existing, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
            newline="\n",
        )


def list_date_drops(project_ref: ProjectRef) -> list[str]:
    """List YYYYMMDD* entity subdirectories under data_dir with mtime_ns + short TTL caching."""
    data_dir = project_ref.data_dir
    try:
        st = os.stat(data_dir)
    except OSError:
        return []
    if not _is_real_dir(data_dir):
        return []
    cache_key = str(data_dir)
    now = time.monotonic()
    if cache_enabled():
        cached = DROPS_CACHE.get(cache_key)
        if cached is not _MISS:
            c_mtime, c_ts, c_drops = cached
            if c_mtime == st.st_mtime_ns and (now - c_ts) <= DROPS_CACHE_TTL_S:
                return list(c_drops)

    drops: list[str] = []
    try:
        with os.scandir(data_dir) as it:
            for entry in it:
                if _DATE_DROP_RE.match(entry.name) and entry.is_dir(follow_symlinks=False):
                    drops.append(entry.name)
    except OSError:
        return []
    drops.sort()
    if cache_enabled():
        DROPS_CACHE.put(cache_key, (st.st_mtime_ns, now, tuple(drops)))
    return drops


class SummaryCache:
    """Thread-safe WAL SQLite read-only summary cache keyed by (platform, project) + HEAD."""

    SCHEMA_VERSION = SUMMARY_CACHE_SCHEMA_VERSION

    def __init__(self, db_path: Path | str):
        self._available = False
        self._lock = threading.RLock()
        self.hits = 0
        self.misses = 0
        try:
            self.db_path = Path(db_path).resolve()
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            with self._connect() as conn:
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                conn.execute("PRAGMA busy_timeout=5000")
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS cache_meta (
                        key TEXT PRIMARY KEY,
                        value TEXT NOT NULL
                    )
                    """
                )
                row = conn.execute(
                    "SELECT value FROM cache_meta WHERE key = 'schema_version'"
                ).fetchone()
                if not row or row[0] != self.SCHEMA_VERSION:
                    conn.execute("DROP TABLE IF EXISTS project_summary")
                    conn.execute(
                        "INSERT OR REPLACE INTO cache_meta (key, value) VALUES ('schema_version', ?)",
                        (self.SCHEMA_VERSION,),
                    )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS project_summary (
                        platform TEXT NOT NULL,
                        project TEXT NOT NULL,
                        head_commit TEXT NOT NULL,
                        payload TEXT NOT NULL,
                        updated_at REAL NOT NULL,
                        PRIMARY KEY (platform, project)
                    )
                    """
                )
            self._available = True
        except (sqlite3.Error, OSError, ValueError):
            self._available = False

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout=5000")
        return conn

    @property
    def available(self) -> bool:
        return self._available

    def get(self, platform: str, project: str, head_commit: str) -> Optional[dict[str, Any]]:
        if not self._available:
            return None
        with self._lock:
            try:
                with self._connect() as conn:
                    row = conn.execute(
                        "SELECT head_commit, payload FROM project_summary WHERE platform = ? AND project = ?",
                        (platform, project),
                    ).fetchone()
                if row and row[0] == head_commit:
                    self.hits += 1
                    data = json.loads(row[1])
                    if isinstance(data, dict):
                        return data
            except (sqlite3.Error, OSError, json.JSONDecodeError):
                return None
            self.misses += 1
            return None

    def get_many(
        self, keys: Sequence[tuple[str, str, str]]
    ) -> dict[tuple[str, str], dict[str, Any]]:
        """Batch lookup for [(platform, project, head_commit), ...] in a single SQLite query."""
        if not self._available or not keys:
            return {}
        expected = {(p, n): h for p, n, h in keys}
        found: dict[tuple[str, str], dict[str, Any]] = {}
        with self._lock:
            try:
                with self._connect() as conn:
                    rows = conn.execute(
                        "SELECT platform, project, head_commit, payload FROM project_summary"
                    ).fetchall()
                for plat, proj, cached_head, payload_txt in rows:
                    k = (plat, proj)
                    if k in expected and cached_head == expected[k]:
                        try:
                            data = json.loads(payload_txt)
                            if isinstance(data, dict):
                                found[k] = data
                        except json.JSONDecodeError:
                            continue
            except (sqlite3.Error, OSError):
                return {}
            self.hits += len(found)
            self.misses += len(expected) - len(found)
        return found

    def put(self, platform: str, project: str, head_commit: str, payload: dict[str, Any]) -> None:
        self.set_many([(platform, project, head_commit, payload)])

    def set_many(
        self, entries: Sequence[tuple[str, str, str, dict[str, Any]]]
    ) -> None:
        """Batch upsert [(platform, project, head_commit, payload), ...] in a single transaction."""
        if not self._available or not entries:
            return
        now = time.time()
        params = [
            (plat, proj, head, json.dumps(payload), now)
            for plat, proj, head, payload in entries
        ]
        with self._lock:
            try:
                with self._connect() as conn:
                    conn.executemany(
                        """
                        INSERT INTO project_summary (platform, project, head_commit, payload, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(platform, project) DO UPDATE SET
                            head_commit = excluded.head_commit,
                            payload = excluded.payload,
                            updated_at = excluded.updated_at
                        """,
                        params,
                    )
            except (sqlite3.Error, OSError):
                pass


def _release_maturity(release: dict[str, Any]) -> Optional[str]:
    mats = [c.get("maturity") for c in (release.get("changed") or []) if c.get("maturity")]
    if not mats:
        mats = list((release.get("maturity_counts") or {}).keys())
    if not mats:
        return None
    return max(mats, key=lambda m: _MATURITY_RANK.get(str(m), -1))


def _compute_project_summary(
    ref: ProjectRef,
    head: str,
    drops: list[str],
) -> tuple[dict[str, Any], list[str]]:
    """Compute a project summary from GitStore + build_tree (pure read, thread-safe)."""
    store = GitStore(ref.repo_dir)
    base: dict[str, Any] = {
        "platform": ref.platform,
        "project": ref.name,
        "key": ref.key,
        "initialized": True,
        "head_commit": head,
        "branch_count": 0,
        "release_count": 0,
        "instance_count": 0,
        "latest_release": None,
        "latest_maturity": None,
        "gate_passed": None,
        "changed_instances": 0,
        "changed_slots": 0,
        "latest_date": None,
        "latest_author": None,
        "pending_drops": len(drops),
        "status": "empty",
        "error": None,
    }
    try:
        tree_data = build_tree(store)
    except (GitStoreError, OSError, ValueError) as exc:
        base["status"] = "error"
        base["error"] = str(exc)
        return base, []

    releases = tree_data.get("releases") or []
    release_ids = [str(r.get("release_id")) for r in releases if r.get("release_id")]
    pending = len([d for d in drops if d not in set(release_ids)])

    summary: dict[str, Any] = {
        "platform": ref.platform,
        "project": ref.name,
        "key": ref.key,
        "initialized": True,
        "head_commit": head,
        "branch_count": len(tree_data.get("branches") or []),
        "release_count": len(releases),
        "instance_count": len(tree_data.get("instances") or []),
        "latest_release": None,
        "latest_maturity": None,
        "gate_passed": None,
        "changed_instances": 0,
        "changed_slots": 0,
        "latest_date": None,
        "latest_author": None,
        "pending_drops": pending,
        "status": "empty",
        "error": None,
    }

    if releases:
        latest_entry = releases[0]
        latest_id = latest_entry.get("release_id")
        latest_commit = latest_entry.get("commit")
        commit_row = next(
            (
                c
                for c in (tree_data.get("commits") or [])
                if (c.get("hash") or c.get("commit")) == latest_commit
            ),
            None,
        )
        rel_obj = (commit_row or {}).get("release") or {}
        changed_list = rel_obj.get("changed") or []
        changed_slots = sum(len(ch.get("slot_changes") or []) for ch in changed_list)
        gate_passed = rel_obj.get("gate_passed")
        if gate_passed is None:
            gate_passed = latest_entry.get("gate_passed")
        created_at = (
            rel_obj.get("created_at")
            or (commit_row or {}).get("date")
            or latest_entry.get("date")
        )
        author = (
            rel_obj.get("author")
            or (commit_row or {}).get("author")
            or latest_entry.get("author")
        )
        summary.update(
            {
                "latest_release": latest_id,
                "latest_maturity": _release_maturity(rel_obj),
                "gate_passed": gate_passed,
                "changed_instances": len(changed_list),
                "changed_slots": changed_slots,
                "latest_date": str(created_at)[:10] if created_at else None,
                "latest_author": author,
                "status": "gate_fail" if gate_passed is False else "ok",
            }
        )
    return summary, release_ids


def summarize_project(
    ref: ProjectRef,
    cache: Optional[SummaryCache] = None,
) -> dict[str, Any]:
    drops = list_date_drops(ref)
    if not ref.initialized:
        return {
            "platform": ref.platform,
            "project": ref.name,
            "key": ref.key,
            "initialized": False,
            "head_commit": None,
            "branch_count": 0,
            "release_count": 0,
            "instance_count": 0,
            "latest_release": None,
            "latest_maturity": None,
            "gate_passed": None,
            "changed_instances": 0,
            "changed_slots": 0,
            "latest_date": None,
            "latest_author": None,
            "pending_drops": len(drops),
            "status": "uninitialized",
            "error": None,
        }

    store = GitStore(ref.repo_dir)
    try:
        head = store.resolve_head_fast()
    except (GitStoreError, OSError) as exc:
        return {
            "platform": ref.platform,
            "project": ref.name,
            "key": ref.key,
            "initialized": True,
            "head_commit": None,
            "branch_count": 0,
            "release_count": 0,
            "instance_count": 0,
            "latest_release": None,
            "latest_maturity": None,
            "gate_passed": None,
            "changed_instances": 0,
            "changed_slots": 0,
            "latest_date": None,
            "latest_author": None,
            "pending_drops": len(drops),
            "status": "error",
            "error": str(exc),
        }

    if cache is not None:
        cached = cache.get(ref.platform, ref.name, head)
        if cached is not None:
            out = dict(cached)
            ingested = set(out.pop("_release_ids", []))
            out["pending_drops"] = len([d for d in drops if d not in ingested])
            return out

    summary, release_ids = _compute_project_summary(ref, head, drops)
    if cache is not None and summary.get("status") != "error":
        to_cache = dict(summary)
        to_cache["_release_ids"] = release_ids
        cache.put(ref.platform, ref.name, head, to_cache)
    return summary


def build_overview(
    ws: WorkspaceSpec,
    *,
    platform: Optional[str] = None,
    use_cache: bool = True,
    max_workers: Optional[int] = None,
) -> dict[str, Any]:
    if platform is not None and platform not in ws.platforms:
        raise WorkspaceError(f"unknown platform: {platform!r}")
    refs = discover_projects(ws)
    if platform is not None:
        refs = [r for r in refs if r.platform == platform]

    cache: Optional[SummaryCache] = None
    if use_cache and ws.cache_path is not None:
        cache = SummaryCache(ws.cache_path)

    # Step 1: fast HEAD + drops resolution (0 git subprocesses on normal repos)
    drops_map: dict[str, list[str]] = {r.key: list_date_drops(r) for r in refs}
    heads_map: dict[str, str] = {}
    head_errors: dict[str, str] = {}
    for ref in refs:
        if not ref.initialized:
            continue
        try:
            heads_map[ref.key] = GitStore(ref.repo_dir).resolve_head_fast()
        except (GitStoreError, OSError) as exc:
            head_errors[ref.key] = str(exc)

    # Step 2: single batch SQLite lookup for all initialized projects
    cached_map: dict[tuple[str, str], dict[str, Any]] = {}
    if cache is not None and heads_map:
        lookup_keys = [
            (ref.platform, ref.name, heads_map[ref.key])
            for ref in refs
            if ref.key in heads_map
        ]
        cached_map = cache.get_many(lookup_keys)

    # Step 3: compute misses (in parallel when >1 miss and max_workers != 1)
    misses = [
        ref
        for ref in refs
        if ref.key in heads_map and (ref.platform, ref.name) not in cached_map
    ]
    computed: dict[str, tuple[dict[str, Any], list[str]]] = {}
    if misses:
        workers = (
            max(1, int(max_workers))
            if max_workers is not None
            else min(8, max(1, os.cpu_count() or 4))
        )
        if workers == 1 or len(misses) == 1:
            for ref in misses:
                computed[ref.key] = _compute_project_summary(
                    ref, heads_map[ref.key], drops_map[ref.key]
                )
        else:
            with concurrent.futures.ThreadPoolExecutor(
                max_workers=min(workers, len(misses))
            ) as pool:
                futs = {
                    pool.submit(
                        _compute_project_summary, ref, heads_map[ref.key], drops_map[ref.key]
                    ): ref.key
                    for ref in misses
                }
                for fut in concurrent.futures.as_completed(futs):
                    key = futs[fut]
                    try:
                        computed[key] = fut.result()
                    except Exception as exc:
                        ref_obj = next(r for r in misses if r.key == key)
                        computed[key] = (
                            {
                                "platform": ref_obj.platform,
                                "project": ref_obj.name,
                                "key": ref_obj.key,
                                "initialized": True,
                                "head_commit": heads_map.get(key),
                                "branch_count": 0,
                                "release_count": 0,
                                "instance_count": 0,
                                "latest_release": None,
                                "latest_maturity": None,
                                "gate_passed": None,
                                "changed_instances": 0,
                                "changed_slots": 0,
                                "latest_date": None,
                                "latest_author": None,
                                "pending_drops": len(drops_map[key]),
                                "status": "error",
                                "error": str(exc),
                            },
                            [],
                        )

    # Step 4: single batch SQLite transaction write for newly computed summaries
    if cache is not None and computed:
        to_write = []
        for ref in misses:
            summary, rel_ids = computed[ref.key]
            if summary.get("status") != "error":
                payload = dict(summary)
                payload["_release_ids"] = rel_ids
                to_write.append((ref.platform, ref.name, heads_map[ref.key], payload))
        if to_write:
            cache.set_many(to_write)

    # Step 5: assemble rows in deterministic (platform, name) order
    rows: list[dict[str, Any]] = []
    for ref in refs:
        drops = drops_map[ref.key]
        if not ref.initialized:
            rows.append(
                {
                    "platform": ref.platform,
                    "project": ref.name,
                    "key": ref.key,
                    "initialized": False,
                    "head_commit": None,
                    "branch_count": 0,
                    "release_count": 0,
                    "instance_count": 0,
                    "latest_release": None,
                    "latest_maturity": None,
                    "gate_passed": None,
                    "changed_instances": 0,
                    "changed_slots": 0,
                    "latest_date": None,
                    "latest_author": None,
                    "pending_drops": len(drops),
                    "status": "uninitialized",
                    "error": None,
                }
            )
        elif ref.key in head_errors:
            rows.append(
                {
                    "platform": ref.platform,
                    "project": ref.name,
                    "key": ref.key,
                    "initialized": True,
                    "head_commit": None,
                    "branch_count": 0,
                    "release_count": 0,
                    "instance_count": 0,
                    "latest_release": None,
                    "latest_maturity": None,
                    "gate_passed": None,
                    "changed_instances": 0,
                    "changed_slots": 0,
                    "latest_date": None,
                    "latest_author": None,
                    "pending_drops": len(drops),
                    "status": "error",
                    "error": head_errors[ref.key],
                }
            )
        elif (ref.platform, ref.name) in cached_map:
            out = dict(cached_map[(ref.platform, ref.name)])
            ingested = set(out.pop("_release_ids", []))
            out["pending_drops"] = len([d for d in drops if d not in ingested])
            rows.append(out)
        else:
            summary, _ = computed[ref.key]
            rows.append(summary)

    counts = {"ok": 0, "gate_fail": 0, "empty": 0, "uninitialized": 0, "error": 0}
    for r in rows:
        st = r.get("status")
        if st in counts:
            counts[st] += 1

    return {
        "workspace": ws.name,
        "config_path": str(ws.config_path),
        "platforms": sorted(ws.platforms.keys()),
        "platform_count": len(ws.platforms),
        "total_projects": len(rows),
        "pass_count": counts["ok"],
        "fail_count": counts["gate_fail"],
        "empty_count": counts["empty"],
        "uninitialized_count": counts["uninitialized"],
        "error_count": counts["error"],
        "attention_count": (
            counts["gate_fail"]
            + counts["empty"]
            + counts["uninitialized"]
            + counts["error"]
        ),
        "cache_hits": cache.hits if cache is not None else 0,
        "cache_misses": cache.misses if cache is not None else 0,
        "projects": rows,
    }
