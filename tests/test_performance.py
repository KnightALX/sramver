"""Comprehensive tests for Phase 2 performance optimizations and cache isolation."""
from __future__ import annotations

import concurrent.futures
import os
import sqlite3
import subprocess
import time
from pathlib import Path

import pytest

from sramver.blobstore import DirectoryCasStore
from sramver.cache import (
    BoundedLRU,
    DIFF_ARTIFACT_CACHE,
    all_cache_stats,
    clear_all_caches,
)
from sramver.cli import main as cli_main
from sramver.diff_engine import diff_artifacts
from sramver.index import diff_instance, provenance
from sramver.models import ArtifactRecord, BlobRef, HeaderInfo, Identification
from sramver.store import GitStore, GitStoreError
from sramver.tree import build_tree
from sramver.workspace import (
    SummaryCache,
    build_overview,
    init_project,
    list_date_drops,
    load_workspace,
    resolve_project_ref,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MACRO_A_SPEC = REPO_ROOT / "examples" / "symlink_drop_sramver.yaml"


def _write_mini_drop(drop_dir: Path, inst: str, *, tag: str, area: str) -> None:
    for v in ("nldm", "lef", "vlog"):
        (drop_dir / v).mkdir(parents=True, exist_ok=True)
    (drop_dir / "nldm" / f"{inst}_tt0p8v25c.lib").write_text(
        f'library ({inst}) {{\n  cell ({inst}) {{ area : {area}; }}\n}}\n',
        encoding="utf-8",
    )
    (drop_dir / "lef" / f"{inst}.lef").write_text(
        f"MACRO {inst}\n  SIZE {area} BY 10 ;\nEND {inst}\n", encoding="utf-8"
    )
    (drop_dir / "vlog" / f"{inst}.v").write_text(
        f"// tag: {tag}\nmodule {inst}(input clk_{tag});\nendmodule\n", encoding="utf-8"
    )


def test_resolve_head_fast_matches_git_across_ref_formats(tmp_path: Path):
    repo = tmp_path / "repo"
    store = GitStore(repo)

    # 1) Empty / uninitialized repo raises GitStoreError
    repo.mkdir()
    subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
    with pytest.raises(GitStoreError):
        store.resolve_head_fast()

    # 2) Loose branch ref
    head1 = store.init(MACRO_A_SPEC.read_text(encoding="utf-8"))
    assert store.resolve_head_fast() == head1
    assert store.resolve_head_fast() == store.head_commit()

    # 3) Packed refs (git pack-refs --all)
    subprocess.run(["git", "-C", str(repo), "pack-refs", "--all"], check=True, capture_output=True)
    assert store.resolve_head_fast() == head1
    assert store.resolve_head_fast() == store.head_commit()

    # 4) Detached HEAD
    subprocess.run(["git", "-C", str(repo), "checkout", "--detach", head1], check=True, capture_output=True)
    assert store.resolve_head_fast() == head1
    assert store.resolve_head_fast() == store.head_commit()

    # 5) Corrupt .git/HEAD falls back to git rev-parse (which raises GitStoreError)
    (repo / ".git" / "HEAD").write_text("not-a-valid-head\n", encoding="utf-8")
    with pytest.raises(GitStoreError):
        store.resolve_head_fast()


def test_batch_git_reads_match_individual_reads(tmp_path: Path):
    repo = tmp_path / "repo"
    cas = tmp_path / "cas"
    assert cli_main(["init", "--repo", str(repo), "--spec", str(MACRO_A_SPEC), "--blob-store", str(cas)]) == 0
    for idx, rel in enumerate(("R1", "R2", "R3"), start=1):
        d = tmp_path / f"d_{rel}"
        _write_mini_drop(d, "sram_batch", tag=f"v{idx}", area=str(100 + idx))
        assert cli_main(["ingest", "--repo", str(repo), "--release", rel, str(d)]) == 0

    store = GitStore(repo)
    tags = store.list_release_tags()
    assert set(tags.keys()) == {"R1", "R2", "R3"}
    for rid, csha in tags.items():
        expected_commit, _ = store.resolve_release(rid)
        assert csha == expected_commit

    specs = [f"{tags[rid]}:releases/{rid}.json" for rid in ("R1", "R2", "R3")] + [
        f"{tags['R3']}:releases/NO_SUCH.json"
    ]
    batch = store.read_texts_batch(specs)
    for rid in ("R1", "R2", "R3"):
        spec = f"{tags[rid]}:releases/{rid}.json"
        assert batch[spec] == store.read_text_at(tags[rid], f"releases/{rid}.json")
    assert batch[f"{tags['R3']}:releases/NO_SUCH.json"] is None

    revs = store.read_instance_revisions_batch("sram_batch", commit=tags["R3"])
    assert len(revs) == 3
    for rev_id, rev in revs.items():
        single = store.read_revision("sram_batch", rev_id, commit=tags["R3"])
        assert rev.to_dict() == single.to_dict()


def test_summary_cache_wal_multithread_schema_upgrade_and_drops_mtime(tmp_path: Path):
    db = tmp_path / "index.sqlite"
    cache = SummaryCache(db)
    assert cache.available

    # Verify WAL journal mode
    with sqlite3.connect(str(db)) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    assert str(mode).lower() == "wal"

    # Batch set_many / get_many
    entries = [
        ("P1A", f"proj_{i}", f"head_{i}", {"status": "ok", "idx": i})
        for i in range(15)
    ]
    cache.set_many(entries)
    got = cache.get_many([("P1A", f"proj_{i}", f"head_{i}") for i in range(15)])
    assert len(got) == 15
    assert got[("P1A", "proj_7")]["idx"] == 7

    # 12 threads x 20 concurrent read/write ops with zero 'database is locked'
    errors: list[Exception] = []

    def _worker(tid: int) -> None:
        try:
            for step in range(20):
                cache.set_many([("P1B", f"t{tid}_{step}", f"h{step}", {"t": tid, "s": step})])
                res = cache.get_many([("P1B", f"t{tid}_{step}", f"h{step}")])
                assert ("P1B", f"t{tid}_{step}") in res
        except Exception as exc:
            errors.append(exc)

    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
        list(pool.map(_worker, range(12)))
    assert errors == []

    # Schema version mismatch triggers clean rebuild
    with sqlite3.connect(str(db)) as conn:
        conn.execute("UPDATE cache_meta SET value = '1' WHERE key = 'schema_version'")
    rebuilt = SummaryCache(db)
    assert rebuilt.available
    assert rebuilt.get("P1A", "proj_0", "head_0") is None

    # list_date_drops mtime_ns invalidation
    ws_dir = tmp_path / "ws_drops"
    ws_dir.mkdir()
    ws_cfg = ws_dir / "workspace.yaml"
    ws_cfg.write_text(
        f"schema: sramver.workspace.v1\nname: d\nmeta_root: ./m\nblob_store: ./c\ndefault_spec: {MACRO_A_SPEC}\nplatforms:\n  P1A:\n    data_root: ./data/P1A\n",
        encoding="utf-8",
    )
    proj_data = ws_dir / "data" / "P1A" / "p1"
    (proj_data / "20261201").mkdir(parents=True)
    ws = load_workspace(ws_cfg)
    ref = resolve_project_ref(ws, "P1A", "p1")
    assert list_date_drops(ref) == ["20261201"]

    time.sleep(0.01)
    (proj_data / "20261202").mkdir()
    st = os.stat(proj_data)
    os.utime(proj_data, ns=(st.st_atime_ns, st.st_mtime_ns + 1_000_000))
    assert list_date_drops(ref) == ["20261201", "20261202"]


def test_bounded_lru_eviction_disable_env_and_cross_platform_isolation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    lru: BoundedLRU[str, int] = BoundedLRU(max_entries=2, name="unit")
    lru.put("a", 1)
    lru.put("b", 2)
    assert lru.get("a") == 1
    lru.put("c", 3)
    assert lru.get("b", None) is None
    assert lru.get("a") == 1
    assert lru.get("c") == 3
    st = lru.stats()
    assert st["size"] == 2 and st["hits"] == 3 and st["misses"] == 1

    monkeypatch.setenv("SRAMVER_DISABLE_CACHE", "1")
    assert lru.get("a", None) is None
    monkeypatch.delenv("SRAMVER_DISABLE_CACHE")
    assert lru.get("a") == 1

    # Cross-platform same-name/same-instance/same-release isolation under warm cache + concurrency
    clear_all_caches()
    ws_dir = tmp_path / "ws_iso"
    ws_dir.mkdir()
    ws_cfg = ws_dir / "workspace.yaml"
    ws_cfg.write_text(
        f"schema: sramver.workspace.v1\nname: iso\nmeta_root: ./m\nblob_store: ./cas\ncache_path: ./idx.sqlite\ndefault_spec: {MACRO_A_SPEC}\nplatforms:\n  P1A:\n    data_root: ./d/P1A\n  P1B:\n    data_root: ./d/P1B\n",
        encoding="utf-8",
    )
    ws = load_workspace(ws_cfg)
    init_project(ws, "P1A", "macro_a")
    init_project(ws, "P1B", "macro_a")
    ref_z = resolve_project_ref(ws, "P1A", "macro_a")
    ref_y = resolve_project_ref(ws, "P1B", "macro_a")

    dz1, dy1 = tmp_path / "dz1", tmp_path / "dy1"
    _write_mini_drop(dz1, "sram_same", tag="P1A_1", area="101")
    _write_mini_drop(dy1, "sram_same", tag="P1B_1", area="202")
    assert cli_main(["ingest", "--repo", str(ref_z.repo_dir), "--release", "20261201", str(dz1)]) == 0
    assert cli_main(["ingest", "--repo", str(ref_y.repo_dir), "--release", "20261201", str(dy1)]) == 0

    dz2, dy2 = tmp_path / "dz2", tmp_path / "dy2"
    _write_mini_drop(dz2, "sram_same", tag="P1A_2", area="111")
    _write_mini_drop(dy2, "sram_same", tag="P1B_2", area="222")
    assert cli_main(["ingest", "--repo", str(ref_z.repo_dir), "--release", "20261202", str(dz2)]) == 0
    assert cli_main(["ingest", "--repo", str(ref_y.repo_dir), "--release", "20261202", str(dy2)]) == 0

    store_z, store_y = GitStore(ref_z.repo_dir), GitStore(ref_y.repo_dir)
    cas = DirectoryCasStore(ws.blob_store)

    def _check_pair(_: int) -> None:
        tz = build_tree(store_z)
        ty = build_tree(store_y)
        assert tz["commits"][0]["hash"] != ty["commits"][0]["hash"]
        pz = provenance(store_z, "sram_same", "vlog:-", "20261202")
        py = provenance(store_y, "sram_same", "vlog:-", "20261202")
        assert pz["files"][0]["blob"]["sha256"] != py["files"][0]["blob"]["sha256"]
        dfz = diff_instance(store_z, cas, "sram_same", "20261201", "20261202", view="vlog")
        dfy = diff_instance(store_y, cas, "sram_same", "20261201", "20261202", view="vlog")
        assert "clk_P1A_2" in str(dfz) and "clk_P1B_2" not in str(dfz)
        assert "clk_P1B_2" in str(dfy) and "clk_P1A_2" not in str(dfy)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(_check_pair, range(16)))

    stats = all_cache_stats()
    assert stats["tree"]["hits"] > 0
    assert stats["provenance"]["hits"] > 0
    assert stats["diff_instance"]["hits"] > 0

    dz3 = tmp_path / "dz3"
    _write_mini_drop(dz3, "sram_same", tag="P1A_3", area="133")
    assert cli_main(["ingest", "--repo", str(ref_z.repo_dir), "--release", "20261203", str(dz3)]) == 0
    assert build_tree(store_z)["releases"][0]["release_id"] == "20261203"
    assert build_tree(store_y)["releases"][0]["release_id"] == "20261202"


def test_content_diff_cache_fast_path_and_immutability(tmp_path: Path):
    clear_all_caches()
    cas = DirectoryCasStore(tmp_path / "cas")
    b1 = b"module sram_x(input a);\nendmodule\n"
    b2 = b"module sram_x(input a, input b);\nendmodule\n"
    sha1 = cas.put_bytes(b1)
    sha2 = cas.put_bytes(b2)

    def _rec(sha: str, size: int, rel: str, fn: str) -> ArtifactRecord:
        return ArtifactRecord(
            filename=fn,
            blob=BlobRef(sha256=sha, size=size),
            raw_sha256=sha,
            canonical_sha256=sha,
            header=HeaderInfo(parsed=False),
            identification=Identification(method="registry", instance="sram_x", corner="-"),
            delivered_release=rel,
            delivered_revision="rev1",
            semantic_origin_release=rel,
            semantic_origin_revision="rev1",
            source_rel_path=f"vlog/{fn}",
        )

    r1 = _rec(sha1, len(b1), "R1", "sram_x.v")
    r2 = _rec(sha2, len(b2), "R2", "sram_x.v")

    same = diff_artifacts(r1, r1, "vlog", cas)
    assert same["kind"] == "unchanged"

    d1 = diff_artifacts(r1, r2, "vlog", cas)
    hits_before = DIFF_ARTIFACT_CACHE.stats()["hits"]
    d1["poisoned"] = True
    d2 = diff_artifacts(r1, r2, "vlog", cas)
    assert DIFF_ARTIFACT_CACHE.stats()["hits"] == hits_before + 1
    assert "poisoned" not in d2


def test_build_overview_parallel_equals_serial_and_isolates_corrupt_repo(tmp_path: Path):
    ws_dir = tmp_path / "ws_par"
    ws_dir.mkdir()
    ws_cfg = ws_dir / "workspace.yaml"
    ws_cfg.write_text(
        f"schema: sramver.workspace.v1\nname: par\nmeta_root: ./m\nblob_store: ./cas\ndefault_spec: {MACRO_A_SPEC}\nplatforms:\n  P1A:\n    data_root: ./d/P1A\n  P1B:\n    data_root: ./d/P1B\n",
        encoding="utf-8",
    )
    ws = load_workspace(ws_cfg)
    for plat, proj in [("P1A", "a"), ("P1A", "b"), ("P1B", "c"), ("P1B", "bad_repo")]:
        init_project(ws, plat, proj)
        ref = resolve_project_ref(ws, plat, proj)
        if proj != "bad_repo":
            d = tmp_path / f"d_{plat}_{proj}"
            _write_mini_drop(d, f"sram_{proj}", tag="v1", area="88")
            assert cli_main(["ingest", "--repo", str(ref.repo_dir), "--release", "R1", str(d)]) == 0
        else:
            (ref.repo_dir / ".git" / "HEAD").write_text("corrupt\n", encoding="utf-8")

    clear_all_caches()
    ov_serial = build_overview(ws, use_cache=False, max_workers=1)
    clear_all_caches()
    ov_parallel = build_overview(ws, use_cache=False, max_workers=4)

    assert ov_serial == ov_parallel
    assert ov_parallel["pass_count"] == 3
    assert ov_parallel["error_count"] == 1
    by_key = {r["key"]: r for r in ov_parallel["projects"]}
    assert by_key["P1B/bad_repo"]["status"] == "error"
    assert by_key["P1A/a"]["status"] == "ok"
