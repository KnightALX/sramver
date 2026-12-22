#!/usr/bin/env python3
"""Generate a self-contained multi-platform (P1A / P1B / P1C) demo workspace in seconds.

Usage:
    python scripts/make_multiplatform_demo.py --out /tmp/sramver_ws_demo
    python -m sramver.webapp --workspace /tmp/sramver_ws_demo/workspace.yaml
"""
from __future__ import annotations

import argparse
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sramver.cli import main as cli_main
from sramver.workspace import discover_projects, init_project, load_workspace

INST = "sram_sp_256x64_m4"


def _write_gds_or_bytes(path: Path, box_w: float, box_h: float, marker: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        import gdstk

        lib = gdstk.Library(unit=1e-6, precision=1e-9)
        cell = lib.new_cell(INST)
        cell.add(gdstk.rectangle((0.0, 0.0), (box_w, box_h), layer=1, datatype=0))
        lib.write_gds(str(path))
    except Exception:
        path.write_bytes(f"GDS_{marker}_{box_w}x{box_h}".encode("utf-8"))


def _write_drop(
    drop_dir: Path,
    *,
    platform: str,
    project: str,
    tag: str,
    corners: list[str],
    lef_w: float,
    lef_h: float,
    delay_base: float,
    gds_w: float,
    include_all_views: bool = True,
) -> None:
    drop_dir.mkdir(parents=True, exist_ok=True)
    # Multi-corner views: avm, nldm
    for c in corners:
        p_avm = drop_dir / "avm" / f"{INST}_{c}.avm"
        p_avm.parent.mkdir(parents=True, exist_ok=True)
        p_avm.write_text(
            f"# create_by : eng00001\n# date : 2026-12-01\n# version : 1.2\n"
            f"AVM_CELL {INST} {platform}_{project.upper()} {c} {tag}\n",
            encoding="utf-8",
        )
        p_lib = drop_dir / "nldm" / f"{INST}_{c}.lib"
        p_lib.parent.mkdir(parents=True, exist_ok=True)
        v1 = f"{delay_base:.3f}"
        v2 = f"{delay_base + 0.015:.3f}"
        v3 = f"{delay_base + 0.030:.3f}"
        p_lib.write_text(
            f"/* create_by : eng00001 */\n/* date : 2026-12-01 */\n"
            f"library({INST}_{c}) {{\n"
            f"  cell({INST}) {{\n"
            f"    pin(Q) {{\n"
            f"      timing() {{\n"
            f"        cell_rise(template_1x3) {{\n"
            f"          values(\"{v1}, {v2}, {v3}\");\n"
            f"        }}\n"
            f"      }}\n"
            f"    }}\n"
            f"  }}\n"
            f"}}\n",
            encoding="utf-8",
        )

    # Single-corner views
    (drop_dir / "lef").mkdir(parents=True, exist_ok=True)
    (drop_dir / "lef" / f"{INST}.lef").write_text(
        f"MACRO {INST}\n  SIZE {lef_w:.1f} BY {lef_h:.1f} ;\n  ORIGIN 0 0 ;\nEND {INST}\n",
        encoding="utf-8",
    )
    if not include_all_views:
        return

    (drop_dir / "db").mkdir(parents=True, exist_ok=True)
    (drop_dir / "db" / f"{INST}.db").write_bytes(
        f"DB_{platform}_{project}_{tag}".encode("utf-8") + struct.pack(">I", len(tag))
    )
    (drop_dir / "cpf").mkdir(parents=True, exist_ok=True)
    (drop_dir / "cpf" / f"{INST}.cpf").write_text(
        f"create_power_domain -name PD_{platform}_{project.upper()}_{tag}\n",
        encoding="utf-8",
    )
    _write_gds_or_bytes(drop_dir / "gds" / f"{INST}.gds", gds_w, 12.0, f"{platform}_{tag}")
    (drop_dir / "cdl").mkdir(parents=True, exist_ok=True)
    (drop_dir / "cdl" / f"{INST}.cdl").write_text(
        f".SUBCKT {INST} VDD VSS\n* {platform}_{project.upper()} {tag}\n.ENDS\n",
        encoding="utf-8",
    )
    (drop_dir / "ascii").mkdir(parents=True, exist_ok=True)
    (drop_dir / "ascii" / f"{INST}.ascii").write_text(
        f"ASCII_MAP {platform}_{project.upper()} {tag}\nCELL {INST}\n",
        encoding="utf-8",
    )
    (drop_dir / "fastscan").mkdir(parents=True, exist_ok=True)
    (drop_dir / "fastscan" / f"{INST}.mdt").write_text(
        f"// fastscan {platform}_{project.upper()} {tag}\n"
        f"model {INST} (clk, addr, ce) (\n  primitive = _and (clk, addr);\n)\n",
        encoding="utf-8",
    )
    (drop_dir / "masis").mkdir(parents=True, exist_ok=True)
    (drop_dir / "masis" / f"{INST}.masis").write_text(
        f"MASIS_VER 2.1\nPLATFORM {platform}_{project.upper()}\nREV {tag}\nCELL {INST}\n",
        encoding="utf-8",
    )
    (drop_dir / "vlog").mkdir(parents=True, exist_ok=True)
    (drop_dir / "vlog" / f"{INST}.v").write_text(
        f"// create_by : eng00001\n// date : 2026-12-01\n// version : 1.2\n"
        f"module {INST} (input clk, input [7:0] addr, input {platform.lower()}_ce);\n"
        f"  // Platform: {platform}_{project.upper()} rev={tag}\n"
        f"endmodule\n",
        encoding="utf-8",
    )


def _ingest(repo: Path, drop: Path, release: str, maturity: str, *, allow_gate_fail: bool = False) -> None:
    if not allow_gate_fail:
        rc = cli_main([
            "ingest", "--repo", str(repo), "--release", release,
            "--maturity", maturity, "--author", "demo", str(drop),
        ])
        if rc != 0:
            raise RuntimeError(f"ingest failed ({rc}) for {repo} {release}")
        return
    # Deliberate gate-fail release for demoing Attention / FAIL status in portal
    import dataclasses, json
    from sramver.blobstore import DirectoryCasStore
    from sramver.collector import collect_drop
    from sramver.naming import identify_files
    from sramver.plan import apply_plan, build_plan
    from sramver.spec import load_spec
    from sramver.store import GitStore

    store = GitStore(repo)
    spec = load_spec(repo / 'sramver.yaml')
    cfg = json.loads((repo / ".sramver" / "config.json").read_text(encoding="utf-8"))
    cas = DirectoryCasStore(Path(cfg["blob_store"]))
    identified = identify_files(collect_drop(drop, spec), spec)
    plan = build_plan(store, spec, identified, release, maturity=maturity, author="demo")
    apply_plan(store, cas, dataclasses.replace(plan, gate_failures=()), drop)


def generate_demo_workspace(out_dir: Path, *, overwrite: bool = True) -> Path:
    out_dir = out_dir.resolve()
    if out_dir.exists() and overwrite:
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cas_dir = out_dir / "cas"
    meta_root = out_dir / "meta"
    data_root = out_dir / "data_collect"

    spec_yaml = out_dir / "default_spec.yaml"
    spec_yaml.write_text(
        """schema: sramver.project.v2
views:
  avm:      {extensions: [".avm"],        text: true,  corner: true}
  nldm:     {extensions: [".lib"],        text: true,  corner: true}
  lef:      {extensions: [".lef"],        text: true,  corner: false}
  db:       {extensions: [".db"],         text: false, corner: false}
  cpf:      {extensions: [".cpf"],        text: true,  corner: false}
  gds:      {extensions: [".gds"],        text: false, corner: false}
  cdl:      {extensions: [".sp", ".cdl"], text: true,  corner: false}
  verilog:  {enabled: false}
  vlog:     {extensions: [".v", ".sv"],   text: true,  corner: false}
  fastscan: {extensions: [".mdt"],        text: true,  corner: false}
  masis:    {extensions: [".masis"],      text: true,  corner: false}
  ascii:    {extensions: [".ascii"],      text: true,  corner: false}
naming:
  instances: []
  exclude_globs: ["cksum", "cksum/**"]
  corner_strip_suffixes: []
  corner_patterns: ["^(?:ss|tt|ff|fs|sf)[a-z0-9_]*$"]
  auto_detect_views: true
gates:
  early: {required_views: [lef]}
  pre:   {required_views: [lef, nldm, vlog]}
  rel:   {required_views: [lef, nldm, vlog, gds, cdl, db]}
  eco:   {required_views: [lef, nldm, vlog]}
""",
        encoding="utf-8",
    )

    ws_yaml = out_dir / "workspace.yaml"
    ws_yaml.write_text(
        f"""schema: sramver.workspace.v1
name: multi-platform-demo
meta_root: {meta_root}
blob_store: {cas_dir}
default_spec: {spec_yaml}
cache_db: {out_dir / 'summary_cache.sqlite3'}
platforms:
  P1A:
    data_root: {data_root / 'P1A'}
  P1B:
    data_root: {data_root / 'P1B'}
  P1C:
    data_root: {data_root / 'P1C'}
""",
        encoding="utf-8",
    )

    # Create project directories across 3 platforms
    plat_projects = {
        "P1A": ["macro_a", "nova", "orbit", "beacon", "flux"],
        "P1B": ["macro_a", "aries", "luna", "nova", "zephyr"],
        "P1C": ["atlas", "crest", "drift", "ember", "spark"],
    }
    for plat, names in plat_projects.items():
        for name in names:
            (data_root / plat / name).mkdir(parents=True, exist_ok=True)

    ws = load_workspace(ws_yaml)
    by_key = {(p.platform, p.name): p for p in discover_projects(ws)}

    # 1. P1A/macro_a: 2 branches (master + eco-fix), 4 releases, 3 corners, 2 pending drops
    p_p1a_yh = by_key[("P1A", "macro_a")]
    init_project(ws, p_p1a_yh.platform, p_p1a_yh.name)
    p1a_corners = ["ff0p88vn40c", "ss0p72v125c", "tt0p8v25c"]
    d1 = data_root / "P1A" / "macro_a" / "20261101"
    d2 = data_root / "P1A" / "macro_a" / "20261115"
    d3 = data_root / "P1A" / "macro_a" / "20261201"
    d_eco = data_root / "P1A" / "macro_a" / "20261120_eco"
    _write_drop(d1, platform="P1A", project="macro_a", tag="v1_early", corners=p1a_corners, lef_w=10.0, lef_h=12.0, delay_base=0.180, gds_w=10.0)
    _write_drop(d2, platform="P1A", project="macro_a", tag="v2_pre", corners=p1a_corners, lef_w=10.0, lef_h=12.0, delay_base=0.185, gds_w=10.0)
    _write_drop(d3, platform="P1A", project="macro_a", tag="v3_rel", corners=p1a_corners, lef_w=10.5, lef_h=12.0, delay_base=0.190, gds_w=10.5)
    _write_drop(d_eco, platform="P1A", project="macro_a", tag="eco1", corners=p1a_corners, lef_w=10.3, lef_h=12.0, delay_base=0.186, gds_w=10.3)
    _ingest(p_p1a_yh.repo_dir, d1, "20261101", "early")
    _ingest(p_p1a_yh.repo_dir, d2, "20261115", "rel")
    # Branch eco-fix off 20261115
    subprocess.run(["git", "-C", str(p_p1a_yh.repo_dir), "branch", "eco-fix"], check=True, capture_output=True)
    _ingest(p_p1a_yh.repo_dir, d3, "20261201", "rel")
    subprocess.run(["git", "-C", str(p_p1a_yh.repo_dir), "checkout", "eco-fix"], check=True, capture_output=True)
    _ingest(p_p1a_yh.repo_dir, d_eco, "20261120_eco", "eco")
    # Add 2 un-ingested pending date drops
    (data_root / "P1A" / "macro_a" / "20261218").mkdir(parents=True, exist_ok=True)
    (data_root / "P1A" / "macro_a" / "20261221").mkdir(parents=True, exist_ok=True)

    # 2. P1B/macro_a: SAME project name, SAME instance, SAME release_id 20261201, DIFFERENT content & 2 corners
    p_p1b_yh = by_key[("P1B", "macro_a")]
    init_project(ws, p_p1b_yh.platform, p_p1b_yh.name)
    p1b_corners = ["ss0p72v125c", "tt0p8v25c"]
    y1 = data_root / "P1B" / "macro_a" / "20261110"
    y2 = data_root / "P1B" / "macro_a" / "20261201"
    _write_drop(y1, platform="P1B", project="macro_a", tag="p1b_v1", corners=p1b_corners, lef_w=24.0, lef_h=12.0, delay_base=0.480, gds_w=24.0)
    _write_drop(y2, platform="P1B", project="macro_a", tag="p1b_v2_rel", corners=p1b_corners, lef_w=24.9, lef_h=12.0, delay_base=0.497, gds_w=24.85)
    _ingest(p_p1b_yh.repo_dir, y1, "20261110", "pre")
    _ingest(p_p1b_yh.repo_dir, y2, "20261201", "rel")
    (data_root / "P1B" / "macro_a" / "20261220").mkdir(parents=True, exist_ok=True)

    # 3. Remaining projects across P1A / P1B / P1C
    for plat, names in plat_projects.items():
        for idx, name in enumerate(names):
            if name == "macro_a":
                continue
            ref = by_key[(plat, name)]
            # Leave P1C/crest uninitialized with 2 pending drops
            if plat == "P1C" and name == "crest":
                (data_root / plat / name / "20261219").mkdir(parents=True, exist_ok=True)
                (data_root / plat / name / "20261221").mkdir(parents=True, exist_ok=True)
                continue
            init_project(ws, ref.platform, ref.name)
            # Leave P1B/zephyr initialized but empty (0 releases)
            if plat == "P1B" and name == "zephyr":
                continue
            # P1C/ember and P1A/flux: deliberate gate FAIL (missing required rel views)
            if (plat == "P1C" and name == "ember") or (plat == "P1A" and name == "flux"):
                drop = data_root / plat / name / "20261208"
                _write_drop(
                    drop,
                    platform=plat,
                    project=name,
                    tag="incomplete",
                    corners=["tt0p8v25c"],
                    lef_w=12.0,
                    lef_h=10.0,
                    delay_base=0.220,
                    gds_w=12.0,
                    include_all_views=False,
                )
                _ingest(ref.repo_dir, drop, "20261208", "rel", allow_gate_fail=True)
                (data_root / plat / name / "20261220").mkdir(parents=True, exist_ok=True)
                continue
            # Normal PASS projects
            mat = ["early", "pre", "rel", "pre"][idx % 4]
            rel_id = f"2026120{idx + 2}"
            drop = data_root / plat / name / rel_id
            _write_drop(
                drop,
                platform=plat,
                project=name,
                tag=f"{plat.lower()}_{name}_v1",
                corners=["tt0p8v25c"],
                lef_w=14.0 + idx,
                lef_h=12.0,
                delay_base=0.200 + idx * 0.01,
                gds_w=14.0 + idx,
            )
            _ingest(ref.repo_dir, drop, rel_id, mat)
            if idx % 3 == 0:
                (data_root / plat / name / "20261221").mkdir(parents=True, exist_ok=True)

    return ws_yaml


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Generate a ready-to-run 3-platform (P1A/P1B/P1C) x 15-project sramver demo workspace."
    )
    parser.add_argument("--out", default="/tmp/sramver_ws_demo", help="output directory (default: /tmp/sramver_ws_demo)")
    parser.add_argument("--no-overwrite", action="store_true", help="fail if output directory already exists")
    args = parser.parse_args(argv)
    out = Path(args.out)
    if args.no_overwrite and out.exists():
        print(f"error: output directory already exists: {out}", file=sys.stderr)
        return 1
    ws_yaml = generate_demo_workspace(out, overwrite=not args.no_overwrite)
    print(f"Created multi-platform demo workspace: {ws_yaml}")
    print(f"  1) CLI overview:  python -m sramver workspace overview --workspace {ws_yaml}")
    print(f"  2) Web portal:    python -m sramver.webapp --workspace {ws_yaml} --port 8050")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
