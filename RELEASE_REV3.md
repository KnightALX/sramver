# sramver rev3 (`0.3.0-rev3`) Release Notes

Release date: 2026-12-22 (UTC+8)

## Overview

`rev3` consolidates all backend, multi-platform portal, performance, workflow, and UI/TUI refinements built on top of `rev2` (`0.2.0`), while preserving 100% compatibility with single-repo (`--repo`) CLI, Web, and TUI contracts.

## Highlights

### 1. Multi-Platform / Multi-Project Portal (Phase 1)
- New `sramver/workspace.py` supporting `schema: sramver.workspace.v1` (`examples/workspace_multiplatform.yaml`), mapping platforms (e.g. `P1A`, `P1B`, `P1C`) with independent per-project Git metadata repos (`meta/<platform>/<project>/`) and either global shared or per-platform isolated CAS (`blob_store`).
- Strict cross-platform isolation using `(platform, project)` composite keys across discovery, cache, export, and Web callbacks—verified against identical project names, 8 view types, instance names, and `release_id` values with distinct contents.
- New CLI commands: `sramver workspace scan`, `sramver workspace init`, `sramver workspace overview` (supporting `--platform`, `--all`, `--no-cache`, `--json`).
- Unified Dash portal (`python -m sramver.webapp --workspace workspace.yaml`): single-line top bar with `Overview` + cascading `[Platform] [Project] [Instance]` switchers, URL query routing (`/?platform=P&project=N[&release=R]`), and atomic state reset on project switch.

### 2. Multi-Project Read & Concurrency Performance (Phase 2, no automation)
- New `sramver/cache.py`: thread-safe bounded LRU caches isolated by `(repo_resolved, head_commit, ...)` and immutable SHA-256 diff keys (`SRAMVER_DISABLE_CACHE=1` disables all in-memory caches).
- `sramver/store.py`: `resolve_head_fast()` reads `.git/HEAD` / loose refs / `packed-refs` directly (falling back to `git rev-parse --verify HEAD`), reducing warm overview git subprocess calls to **0**. Added batched `list_release_tags()`, `read_texts_batch()` (`git cat-file --batch`), and `read_instance_revisions_batch()`.
- `sramver/workspace.py`: SQLite `SummaryCache` upgraded to **WAL mode** (`synchronous=NORMAL`, `busy_timeout=5000`, `schema_version="2"`, thread-safe `RLock`, single-transaction `get_many` / `set_many`), `mtime_ns` + 5s TTL `DROPS_CACHE` for date drops, and fault-isolated `ThreadPoolExecutor` cold-start refresh.
- Reproducible benchmark suite added at `benchmarks/bench_workspace.py`.
- Measured improvements on 50-project + heavy-project (25 releases / 3 branches / 60 corners) benchmark:
  - `overview_cold`: 540.82 ms → **138.84 ms** (3.9x)
  - `overview_warm_sqlite`: 81.03 ms → **8.10 ms** (10.0x, 50 → 0 git calls)
  - `overview_incremental_1proj`: 84.90 ms → **14.48 ms** (5.9x, 57 → 3 git calls)
  - `heavy_build_tree_cold`: 83.94 ms → **18.19 ms** (4.6x, 51 → 3 git calls)
  - `heavy_provenance_warm`: 104.13 ms → **0.16 ms** (650.8x, 0 git calls)
  - 8-thread concurrent mixed reads: 43.4 QPS (p95 477.2 ms) → **168.2 QPS (p95 182.2 ms)** (3.9x QPS)
- No automated ingest/cron/watcher/scheduler added, per user direction.

### 3. Production Workflow Adaptation (`macro_a` & Symlinked Date Drops)
- `sramver/spec.py` / `sramver/collector.py`: custom views (`fastscan:.mdt`, `masis:.masis`, `ascii:.ascii`), `dir_name`/`alias` mapping (e.g. `vlog:.v`), `enabled: false`, `os.walk(..., followlinks=False)` skipping symlinks explicitly, `cksum/**` exclusion, and opt-in `auto_detect_views` by dominant extension.
- `sramver/export.py` / `sramver/cli.py`: `--layout {by-instance,flat-by-view}`, `--only-changed`, `--base`, `--dry-run`, atomic temp-file + `os.replace` writes with collision checks.
- `sramver/diff_engine.py`: dynamic view handling and graceful binary size/sha256 fallback for unreadable GDS files.

### 4. High-SNR GUI & TUI Slimming + 100+ Corner Scaling
- Shared `sramver/corner_view.py` aggregates hundreds of corners into exception-first summary views and Top-N severity/magnitude diff tables.
- **Web Overview**: 9 columns → **5 columns** (`Project`, `Latest`, `Gate`, `Changes`, `Updated`); conditional `+N pending` badge only when >0; cleaner KPI strip.
- **Web Project Detail**: compact `148px` DAG (sub-labels moved to hover), single-line release header, 5-column Provenance hiding redundant `Origin == Delivered` and collapsing `INHERITED` views, compact single-line summary Diff `<details>` cards (first card expanded by default), and folded Slot provenance — cutting full-page height by ~51% (`8392px → 4062px` on `P1A/macro_a`).
- **TUI**: adaptive column widths eliminating long release-ID collisions, `u` toggle for unchanged views, `m` toggle for full metadata/diff expansion, single-line diff summaries by default.
- Fixed multi-threaded Dash/Plotly `numpy` lazy-import race.

## Quick Start

```bash
# Check version
python -m sramver --version

# Multi-platform portal
python -m sramver workspace scan --workspace examples/workspace_multiplatform.yaml
python -m sramver workspace init --workspace examples/workspace_multiplatform.yaml --all
python -m sramver.webapp --workspace examples/workspace_multiplatform.yaml --port 8050

# Single-repo mode (unchanged)
python -m sramver.webapp --repo <repo> --blob-store <cas> --port 8050
python -m sramver.tui.app --repo <repo> --blob-store <cas>

# Run tests & benchmark
pytest -q
python benchmarks/bench_workspace.py --out /tmp/bench.json
```

See `WORKSPACE_GUIDE.md`, `WORKFLOW_SYMLINK_DROP.md`, and `UI_REV2.md` for full details.

---

## Package Hygiene & Documentation Refresh (rev3 r2)
- Refreshed `README.md` to match `0.3.0-rev3` completely: upfront comparison of `--workspace` (multi-platform/multi-project portal) vs `--repo` (single-repo) modes, 30-second demo quickstart, accurate directory layout, and verified `python -m sramver` commands.
- Added `scripts/make_multiplatform_demo.py` to generate a self-contained 3-platform (`P1A`/`P1B`/`P1C`) × 15-project demo workspace in seconds.
- Removed residual `read-only` pill badges from both `create_app()` and `create_workspace_app()` top bars and added explicit startup mode banners (`mode=workspace-portal` vs `mode=single-repo`).
- Cleaned release archive: excluded legacy `scratch/`, old `demo_screenshots/` (`rev2_*`), and `docs/screenshots/v2/`; included up-to-date `docs/screenshots/rev3_proof_*.png` verification captures.
- Added `tests/test_release_smoke.py` covering end-to-end demo generation, portal HTTP 200 & cross-platform isolation, UI cleanliness, and README accuracy.
