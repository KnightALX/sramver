"""Thread-safe bounded LRU caches for read-only sramver queries.

All cache keys MUST isolate (repo_path, head_commit, ...) or immutable
content hashes (sha256) so cross-platform projects with identical names,
instances, and release IDs can never cross-contaminate.

Set environment variable SRAMVER_DISABLE_CACHE=1 to bypass all in-memory
caches (useful for benchmarking and debugging).
"""
from __future__ import annotations

import os
import threading
from collections import OrderedDict
from typing import Any, Generic, Hashable, TypeVar

K = TypeVar("K", bound=Hashable)
V = TypeVar("V")

_MISS = object()


def cache_enabled() -> bool:
    val = os.environ.get("SRAMVER_DISABLE_CACHE", "").strip().lower()
    return val not in ("1", "true", "yes", "on")


class BoundedLRU(Generic[K, V]):
    """Simple thread-safe bounded LRU cache with hit/miss counters."""

    def __init__(self, max_entries: int = 256, *, name: str = "lru") -> None:
        if max_entries < 1:
            raise ValueError("max_entries must be >= 1")
        self.max_entries = int(max_entries)
        self.name = name
        self._data: OrderedDict[K, V] = OrderedDict()
        self._lock = threading.RLock()
        self._hits = 0
        self._misses = 0

    def get(self, key: K, default: Any = _MISS) -> Any:
        if not cache_enabled():
            return default
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self._hits += 1
                return self._data[key]
            self._misses += 1
            return default

    def put(self, key: K, value: V) -> None:
        if not cache_enabled():
            return
        with self._lock:
            if key in self._data:
                self._data.move_to_end(key)
                self._data[key] = value
            else:
                self._data[key] = value
                while len(self._data) > self.max_entries:
                    self._data.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
            self._hits = 0
            self._misses = 0

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "name": self.name,
                "hits": self._hits,
                "misses": self._misses,
                "size": len(self._data),
                "max_entries": self.max_entries,
            }


# Repo-scoped caches: keys ALWAYS include (repo_resolved, head_commit, ...)
TREE_CACHE: BoundedLRU[tuple[Any, ...], Any] = BoundedLRU(max_entries=128, name="tree")
TAGS_CACHE: BoundedLRU[tuple[Any, ...], dict[str, str]] = BoundedLRU(max_entries=128, name="tags")
REVISIONS_CACHE: BoundedLRU[tuple[Any, ...], dict[str, Any]] = BoundedLRU(max_entries=256, name="revisions")
STATE_CACHE: BoundedLRU[tuple[Any, ...], Any] = BoundedLRU(max_entries=512, name="state")
PROVENANCE_CACHE: BoundedLRU[tuple[Any, ...], dict[str, Any]] = BoundedLRU(max_entries=512, name="provenance")
DIFF_INSTANCE_CACHE: BoundedLRU[tuple[Any, ...], dict[str, Any]] = BoundedLRU(max_entries=256, name="diff_instance")

# Content-addressed immutable diff cache: key is (algo_ver, view, sha_a, sha_b, options)
DIFF_ARTIFACT_CACHE: BoundedLRU[tuple[Any, ...], dict[str, Any]] = BoundedLRU(max_entries=1024, name="diff_artifact")

# Date drops directory scan cache: key is str(data_dir), value is (mtime_ns, ts, tuple[str, ...])
DROPS_CACHE: BoundedLRU[str, tuple[int, float, tuple[str, ...]]] = BoundedLRU(max_entries=256, name="drops")

ALL_CACHES: tuple[BoundedLRU[Any, Any], ...] = (
    TREE_CACHE,
    TAGS_CACHE,
    REVISIONS_CACHE,
    STATE_CACHE,
    PROVENANCE_CACHE,
    DIFF_INSTANCE_CACHE,
    DIFF_ARTIFACT_CACHE,
    DROPS_CACHE,
)


def clear_all_caches() -> None:
    for c in ALL_CACHES:
        c.clear()


def all_cache_stats() -> dict[str, dict[str, Any]]:
    return {c.name: c.stats() for c in ALL_CACHES}
