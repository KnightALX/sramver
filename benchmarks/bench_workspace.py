"""Reproducible Phase 2 performance benchmark for sramver multi-platform workspaces.

Usage:
  python benchmarks/bench_workspace.py --build-perf --out /tmp/bench_before.json
  python benchmarks/bench_workspace.py --out /tmp/bench_after.json --compare /tmp/bench_before.json
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shutil
import statistics
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from sramver.blobstore import DirectoryCasStore
from sramver.collector import collect_drop
from sramver.index import diff_instance, provenance, resolve_instance_state
from sramver.naming import identify_files
from sramver.plan import apply_plan, build_plan
from sramver.spec import load_spec
from sramver.store import GitStore
from sramver.tree import build_tree
from sramver.webapp import create_workspace_app, query_diff, query_provenance_matrix
from sramver.workspace import (
    build_overview,
    init_project,
    load_workspace,
    resolve_project_ref,
)

SPEC_SRC = REPO_ROOT / "examples" / "symlink_drop_sramver.yaml"
DEMO_31_WS = Path("/tmp/sramver_ws_demo/workspace.yaml")
PERF_50_DIR = Path("/tmp/sramver_ws_perf")
PERF_50_WS = PERF_50_DIR / "workspace.yaml"


class GitSubprocessCounter:
    """Thread-safe monkeypatch counter for subprocess.run(['git', ...])."""

    def __init__(self) -> None:
        self.count = 0
        self.git_time_s = 0.0
        self.by_cmd: dict[str, int] = {}
        self._lock = threading.Lock()
        self._orig = subprocess.run
        self._orig_popen = subprocess.Popen

    def reset(self) -> None:
        with self._lock:
            self.count = 0
            self.git_time_s = 0.0
            self.by_cmd.clear()

    def _wrapped(self, args: Any, *a: Any, **kw: Any) -> Any:
        is_git = False
        subcmd = ""
        if isinstance(args, (list, tuple)) and args and str(args[0]) == "git":
            is_git = True
            # skip "-C <dir>"
            i = 1
            while i < len(args) and str(args[i]) in ("-C",):
                i += 2
            subcmd = str(args[i]) if i < len(args) else "?"
        t0 = time.perf_counter()
        res = self._orig(args, *a, **kw)
        dt = time.perf_counter() - t0
        if is_git:
            with self._lock:
                self.count += 1
                self.git_time_s += dt
                self.by_cmd[subcmd] = self.by_cmd.get(subcmd, 0) + 1
        return res

    def _wrapped_popen(self, args: Any, *a: Any, **kw: Any) -> Any:
        if isinstance(args, (list, tuple)) and args and str(args[0]) == "git":
            i = 1
            while i < len(args) and str(args[i]) in ("-C",):
                i += 2
            subcmd = str(args[i]) if i < len(args) else "?"
            with self._lock:
                self.count += 1
                self.by_cmd[subcmd] = self.by_cmd.get(subcmd, 0) + 1
        return self._orig_popen(args, *a, **kw)

    @contextmanager
    def measure(self):
        self.reset()
        subprocess.Popen = self._wrapped_popen  # type: ignore[assignment]
        t0 = time.perf_counter()
        try:
            yield self
        finally:
            self.wall_ms = (time.perf_counter() - t0) * 1000.0
            subprocess.Popen = self._orig_popen  # type: ignore[assignment]


def _write_drop(
    drop_dir: Path,
    inst: str,
    *,
    tag: str,
    area: float,
    corners: list[str],
    views: list[str] | None = None,
) -> None:
    if drop_dir.exists():
        shutil.rmtree(drop_dir)
    all_views = views or ["avm", "nldm", "lef", "db", "cpf", "vlog", "cdl", "fastscan", "masis", "ascii"]
    for v in all_views:
        (drop_dir / v).mkdir(parents=True, exist_ok=True)
    if "avm" in all_views:
        (drop_dir / "avm" / f"{inst}_{corners[0]}.avm").write_text(
            f"// Tag: {tag}\nAVM_CELL {inst} {tag}\n", encoding="utf-8"
        )
    if "nldm" in all_views:
        for idx, c in enumerate(corners):
            d0 = round(0.18 + (idx % 10) * 0.015 + (area - 100.0) * 0.001, 4)
            (drop_dir / "nldm" / f"{inst}_{c}.lib").write_text(
                f'/* Date: 2026-12-01 */\nlibrary ({inst}_{c}) {{\n'
                f'  cell ({inst}) {{\n'
                f'    area : {area:.1f};\n'
                f'    pin (Q) {{ timing () {{ cell_rise (t2x2) {{\n'
                f'      values ("{d0}, {d0+0.02:.4f}", "{d0+0.03:.4f}, {d0+0.05:.4f}");\n'
                f'    }} }} }}\n'
                f'  }}\n}}\n',
                encoding="utf-8",
            )
    if "lef" in all_views:
        (drop_dir / "lef" / f"{inst}.lef").write_text(
            f"MACRO {inst}\n  SIZE {area/10:.1f} BY 12.0 ;\nEND {inst}\n", encoding="utf-8"
        )
    if "db" in all_views:
        (drop_dir / "db" / f"{inst}.db").write_bytes(f"\x00\x01DB_{tag}".encode())
    if "cpf" in all_views:
        (drop_dir / "cpf" / f"{inst}.cpf").write_text(
            f"create_power_domain -name PD_{tag}\n", encoding="utf-8"
        )
    if "vlog" in all_views:
        (drop_dir / "vlog" / f"{inst}.v").write_text(
            f"// Tag: {tag}\nmodule {inst}(input clk, input [7:0] addr);\n  // {tag}\nendmodule\n",
            encoding="utf-8",
        )
    if "cdl" in all_views:
        (drop_dir / "cdl" / f"{inst}.cdl").write_text(
            f".SUBCKT {inst} VDD VSS\n* {tag}\n.ENDS\n", encoding="utf-8"
        )
    if "fastscan" in all_views:
        (drop_dir / "fastscan" / f"{inst}.mdt").write_text(
            f"// fastscan {tag}\nmodel {inst} (clk, addr) ()\n", encoding="utf-8"
        )
    if "masis" in all_views:
        (drop_dir / "masis" / f"{inst}.masis").write_text(
            f"MASIS {tag}\nCELL {inst}\n", encoding="utf-8"
        )
    if "ascii" in all_views:
        (drop_dir / "ascii" / f"{inst}.ascii").write_text(
            f"ASCII {tag}\nINST {inst}\n", encoding="utf-8"
        )


def _ingest_one(repo_dir: Path, cas_dir: Path, drop_dir: Path, rel_id: str, maturity: str | None = "early") -> None:
    store = GitStore(repo_dir)
    cas = DirectoryCasStore(cas_dir)
    spec = load_spec(repo_dir / "sramver.yaml")
    collected = collect_drop(drop_dir, spec)
    identified = identify_files(collected, spec)
    plan = build_plan(store, spec, identified, rel_id, maturity=maturity, author="bench")
    apply_plan(store, cas, plan, drop_dir)


def build_perf_50_workspace(force: bool = False) -> Path:
    if PERF_50_WS.is_file() and not force:
        return PERF_50_WS
    if PERF_50_DIR.exists():
        shutil.rmtree(PERF_50_DIR)
    PERF_50_DIR.mkdir(parents=True)
    PERF_50_WS.write_text(
        f"""schema: sramver.workspace.v1
name: perf-50-portal
meta_root: ./meta
blob_store: ./cas
cache_path: ./index.sqlite
default_spec: {SPEC_SRC}
exclude_projects: [".*", "_*", "tmp*"]
platforms:
  P1A:
    data_root: ./data/P1A
  P1B:
    data_root: ./data/P1B
  P1C:
    data_root: ./data/P1C
""",
        encoding="utf-8",
    )
    ws = load_workspace(PERF_50_WS)
    tmp_drop = PERF_50_DIR / "_tmp_drop"

    # 50 projects: P1A (20, incl. heavy_sram & macro_a), P1B (15, incl. macro_a), P1C (15)
    plan_projs = {
        "P1A": ["heavy_sram", "macro_a"] + [f"z_proj_{i:02d}" for i in range(1, 19)],
        "P1B": ["macro_a"] + [f"y_proj_{i:02d}" for i in range(1, 15)],
        "P1C": [f"v_proj_{i:02d}" for i in range(1, 16)],
    }
    for plat, projs in plan_projs.items():
        for proj in projs:
            pdir = PERF_50_DIR / "data" / plat / proj
            pdir.mkdir(parents=True, exist_ok=True)
            for d in ("20261218", "20261219"):
                (pdir / d).mkdir(exist_ok=True)
            init_project(ws, plat, proj)

    # Heavy project: P1A/heavy_sram — 25 releases, 3 branches, 60 corners of nldm
    heavy_ref = resolve_project_ref(ws, "P1A", "heavy_sram")
    heavy_inst = "sram_heavy_512x128"
    corners_60 = [
        f"{p}{v}v{t}c"
        for p in ("ss", "tt", "ff", "fs", "sf")
        for v in ("0p65", "0p72", "0p80", "0p88")
        for t in ("m40", "25", "125")
    ]  # 5 * 4 * 3 = 60 corners!
    assert len(corners_60) == 60

    # First release: full 60 corners + all views
    _write_drop(tmp_drop, heavy_inst, tag="r01", area=100.0, corners=corners_60)
    _ingest_one(heavy_ref.repo_dir, heavy_ref.blob_store, tmp_drop, "R01", maturity="early")

    # Subsequent releases: update subset of 8 corners + vlog/lef/fastscan (realistic incremental daily drops!)
    for i in range(2, 18):
        sub_corners = corners_60[(i * 3) % 52 : (i * 3) % 52 + 8]
        _write_drop(tmp_drop, heavy_inst, tag=f"r{i:02d}", area=100.0 + i * 0.5, corners=sub_corners, views=["nldm", "vlog", "lef", "fastscan"])
        _ingest_one(heavy_ref.repo_dir, heavy_ref.blob_store, tmp_drop, f"R{i:02d}", maturity="pre")

    # Branch 2: eco-a off R10 (4 releases)
    subprocess.run(["git", "-C", str(heavy_ref.repo_dir), "checkout", "-b", "branch-a", "release/R10"], check=True, capture_output=True)
    for i in range(18, 22):
        sub_corners = corners_60[0:6]
        _write_drop(tmp_drop, heavy_inst, tag=f"r{i:02d}_a", area=110.0 + i * 0.5, corners=sub_corners, views=["nldm", "vlog"])
        _ingest_one(heavy_ref.repo_dir, heavy_ref.blob_store, tmp_drop, f"R{i:02d}", maturity="pre")

    # Branch 3: eco-b off R14 (4 releases)
    subprocess.run(["git", "-C", str(heavy_ref.repo_dir), "checkout", "-b", "branch-b", "release/R14"], check=True, capture_output=True)
    for i in range(22, 26):
        sub_corners = corners_60[10:16]
        _write_drop(tmp_drop, heavy_inst, tag=f"r{i:02d}_b", area=120.0 + i * 0.5, corners=sub_corners, views=["nldm", "vlog", "fastscan"])
        _ingest_one(heavy_ref.repo_dir, heavy_ref.blob_store, tmp_drop, f"R{i:02d}", maturity="pre")

    subprocess.run(["git", "-C", str(heavy_ref.repo_dir), "checkout", "master"], check=True, capture_output=True)

    # 49 normal projects (2 releases each so overview & tree do real work)
    for plat, projs in plan_projs.items():
        for proj in projs:
            if plat == "P1A" and proj == "heavy_sram":
                continue
            ref = resolve_project_ref(ws, plat, proj)
            inst = "sram_common_256x64" if proj == "macro_a" else f"sram_{proj}"
            _write_drop(tmp_drop, inst, tag=f"{plat}_{proj}_v1", area=90.0, corners=["tt0p8v25c", "ss0p72v125c"])
            _ingest_one(ref.repo_dir, ref.blob_store, tmp_drop, "20261115", maturity="early")
            _write_drop(tmp_drop, inst, tag=f"{plat}_{proj}_v2", area=92.5, corners=["tt0p8v25c"], views=["nldm", "vlog"])
            _ingest_one(ref.repo_dir, ref.blob_store, tmp_drop, "20261201", maturity="early")

    shutil.rmtree(tmp_drop, ignore_errors=True)
    return PERF_50_WS


def _clear_in_memory_caches() -> None:
    try:
        from sramver import cache as sramver_cache  # type: ignore[attr-defined]
        sramver_cache.clear_all_caches()
    except Exception:
        pass


def bench_workspace(ws_path: Path, label: str, heavy_platform: str, heavy_project: str) -> dict[str, Any]:
    ws = load_workspace(ws_path)
    counter = GitSubprocessCounter()
    res: dict[str, Any] = {"label": label, "workspace": str(ws_path)}

    # 1) Cold overview (no SQLite cache, no in-memory cache)
    _clear_in_memory_caches()
    if ws.cache_path and ws.cache_path.exists():
        ws.cache_path.unlink()
    with counter.measure():
        ov_cold = build_overview(ws, use_cache=False)
    res["overview_cold"] = {
        "ms": round(counter.wall_ms, 2),
        "git_calls": counter.count,
        "git_ms": round(counter.git_time_s * 1000.0, 2),
        "git_by_cmd": dict(counter.by_cmd),
        "projects": ov_cold["total_projects"],
    }

    # Prime SQLite cache
    _clear_in_memory_caches()
    build_overview(ws, use_cache=True)

    # 2) Warm overview (SQLite cache primed; clear in-memory caches to measure real cold-process SQLite hit!)
    _clear_in_memory_caches()
    with counter.measure():
        ov_warm_sqlite = build_overview(ws, use_cache=True)
    res["overview_warm_sqlite"] = {
        "ms": round(counter.wall_ms, 2),
        "git_calls": counter.count,
        "git_ms": round(counter.git_time_s * 1000.0, 2),
        "cache_hits": ov_warm_sqlite.get("cache_hits", 0),
        "cache_misses": ov_warm_sqlite.get("cache_misses", 0),
    }

    # 2b) Hot overview (in-process repeat call)
    with counter.measure():
        ov_hot = build_overview(ws, use_cache=True)
    res["overview_hot_repeat"] = {
        "ms": round(counter.wall_ms, 2),
        "git_calls": counter.count,
        "cache_hits": ov_hot.get("cache_hits", 0),
    }

    # 3) Incremental overview: add 1 new release to 1 project (then revert commit/tag to keep workspace clean!)
    inc_ref = resolve_project_ref(ws, "P1B", "macro_a")
    inc_store = GitStore(inc_ref.repo_dir)
    orig_head = inc_store.head_commit()
    inc_rel = "20261229_bench"
    tmp_inc = ws.base_dir / "_bench_inc_drop"
    inst_inc = build_tree(inc_store)["instances"][0]
    _write_drop(tmp_inc, inst_inc, tag="bench_inc", area=101.2, corners=["tt0p8v25c"], views=["vlog"])
    try:
        _ingest_one(inc_ref.repo_dir, inc_ref.blob_store, tmp_inc, inc_rel, maturity=None)
        with counter.measure():
            ov_inc = build_overview(ws, use_cache=True)
        res["overview_incremental_1proj"] = {
            "ms": round(counter.wall_ms, 2),
            "git_calls": counter.count,
            "git_ms": round(counter.git_time_s * 1000.0, 2),
            "cache_hits": ov_inc.get("cache_hits", 0),
            "cache_misses": ov_inc.get("cache_misses", 0),
        }
    finally:
        shutil.rmtree(tmp_inc, ignore_errors=True)
        subprocess.run(["git", "-C", str(inc_ref.repo_dir), "tag", "-d", f"release/{inc_rel}"], capture_output=True)
        subprocess.run(["git", "-C", str(inc_ref.repo_dir), "reset", "--hard", orig_head], capture_output=True)
        # Re-sync cache after reset
        build_overview(ws, use_cache=True)

    # 4) Heavy project queries (cold & warm)
    href = resolve_project_ref(ws, heavy_platform, heavy_project)
    hstore = GitStore(href.repo_dir)
    hcas = DirectoryCasStore(href.blob_store)

    _clear_in_memory_caches()
    with counter.measure():
        htree = build_tree(hstore)
    res["heavy_build_tree_cold"] = {
        "ms": round(counter.wall_ms, 2),
        "git_calls": counter.count,
        "git_by_cmd": dict(counter.by_cmd),
        "releases": len(htree["releases"]),
        "branches": len(htree["branches"]),
    }

    with counter.measure():
        build_tree(hstore)
    res["heavy_build_tree_warm"] = {"ms": round(counter.wall_ms, 2), "git_calls": counter.count}

    hinst = htree["instances"][0]
    rel_to = htree["releases"][0]["release_id"]
    rel_from = htree["releases"][1]["release_id"] if len(htree["releases"]) > 1 else rel_to

    _clear_in_memory_caches()
    with counter.measure():
        st = resolve_instance_state(hstore, hinst, rel_to)
    res["heavy_resolve_state_cold"] = {
        "ms": round(counter.wall_ms, 2),
        "git_calls": counter.count,
        "slots": len(st.slots),
    }

    with counter.measure():
        resolve_instance_state(hstore, hinst, rel_to)
    res["heavy_resolve_state_warm"] = {"ms": round(counter.wall_ms, 2), "git_calls": counter.count}

    k0 = sorted(st.slots.keys())[0]; slot_sample = f"{k0[0]}:{k0[1]}"
    _clear_in_memory_caches()
    with counter.measure():
        provenance(hstore, hinst, slot_sample, rel_to)
    res["heavy_provenance_cold"] = {"ms": round(counter.wall_ms, 2), "git_calls": counter.count}

    with counter.measure():
        provenance(hstore, hinst, slot_sample, rel_to)
    res["heavy_provenance_warm"] = {"ms": round(counter.wall_ms, 2), "git_calls": counter.count}

    _clear_in_memory_caches()
    with counter.measure():
        diff_instance(hstore, hcas, hinst, rel_from, rel_to)
    res["heavy_diff_cold"] = {"ms": round(counter.wall_ms, 2), "git_calls": counter.count}

    with counter.measure():
        diff_instance(hstore, hcas, hinst, rel_from, rel_to)
    res["heavy_diff_warm"] = {"ms": round(counter.wall_ms, 2), "git_calls": counter.count}

    # 5) Web portal concurrent query workload (8 threads x 40 ops: overview + project detail queries)
    app = create_workspace_app(ws_path)
    client = app.server.test_client()
    p1b_ref = resolve_project_ref(ws, "P1B", "macro_a")
    p1b_tree = build_tree(GitStore(p1b_ref.repo_dir))
    p1b_inst = p1b_tree["instances"][0]
    p1b_rel = p1b_tree["releases"][0]["release_id"]

    latencies: list[float] = []

    def _one_op(idx: int) -> float:
        t0 = time.perf_counter()
        kind = idx % 4
        if kind == 0:
            # Overview summary refresh
            build_overview(ws, use_cache=True)
        elif kind == 1:
            # Heavy project provenance matrix
            query_provenance_matrix(href.repo_dir, hinst, rel_to)
        elif kind == 2:
            # Heavy project diff
            query_diff(href.repo_dir, href.blob_store, hinst, rel_from, rel_to)
        else:
            # Cross-platform project provenance matrix
            query_provenance_matrix(p1b_ref.repo_dir, p1b_inst, p1b_rel)
        return (time.perf_counter() - t0) * 1000.0

    # Quick HTTP check on Flask server
    assert client.get("/").status_code == 200
    t_conc = time.perf_counter()
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        latencies = list(pool.map(_one_op, range(40)))
    total_conc_s = time.perf_counter() - t_conc
    latencies.sort()
    res["concurrent_40ops_8threads"] = {
        "total_ms": round(total_conc_s * 1000.0, 2),
        "qps": round(40.0 / total_conc_s, 1),
        "avg_ms": round(statistics.mean(latencies), 2),
        "p95_ms": round(latencies[int(0.95 * len(latencies)) - 1], 2),
    }

    return res


def print_comparison(before_path: Path, after: dict[str, Any]) -> None:
    before = json.loads(before_path.read_text(encoding="utf-8"))
    print("\n=== BEFORE vs AFTER COMPARISON ===")
    for ws_key in ("ws_31", "ws_50"):
        if ws_key not in before or ws_key not in after:
            continue
        b = before[ws_key]
        a = after[ws_key]
        print(f"\n[{ws_key}]")
        metrics = [
            "overview_cold",
            "overview_warm_sqlite",
            "overview_hot_repeat",
            "overview_incremental_1proj",
            "heavy_build_tree_cold",
            "heavy_build_tree_warm",
            "heavy_resolve_state_cold",
            "heavy_resolve_state_warm",
            "heavy_provenance_cold",
            "heavy_provenance_warm",
            "heavy_diff_cold",
            "heavy_diff_warm",
        ]
        print(f"{'Metric':<28} {'Before ms':>10} {'After ms':>10} {'Speedup':>9} {'Git B->A':>14}")
        for m in metrics:
            bm = b[m]["ms"]
            am = a[m]["ms"]
            sp = f"{bm / am:.1f}x" if am > 0 else "inf"
            bg = b[m].get("git_calls", "-")
            ag = a[m].get("git_calls", "-")
            print(f"{m:<28} {bm:>10.2f} {am:>10.2f} {sp:>9} {f'{bg}->{ag}':>14}")
        bc = b["concurrent_40ops_8threads"]
        ac = a["concurrent_40ops_8threads"]
        print(
            f"concurrent_40ops_8threads    "
            f"QPS {bc['qps']:.1f}->{ac['qps']:.1f} ({ac['qps']/bc['qps']:.1f}x) | "
            f"p95 {bc['p95_ms']:.1f}ms->{ac['p95_ms']:.1f}ms"
        )


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--build-perf", action="store_true", help="rebuild /tmp/sramver_ws_perf (50 projects)")
    parser.add_argument("--out", help="write benchmark JSON to path")
    parser.add_argument("--compare", help="compare against an earlier BEFORE JSON file")
    args = parser.parse_args()

    build_perf_50_workspace(force=args.build_perf)
    results: dict[str, Any] = {}
    if DEMO_31_WS.is_file():
        results["ws_31"] = bench_workspace(DEMO_31_WS, "31-projects-demo", "P1A", "macro_a")
    results["ws_50"] = bench_workspace(PERF_50_WS, "50-projects-perf", "P1A", "heavy_sram")

    if args.out:
        Path(args.out).write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"Wrote benchmark results to {args.out}")

    print(json.dumps(results, indent=2))
    if args.compare:
        print_comparison(Path(args.compare), results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
