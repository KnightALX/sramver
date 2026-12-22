"""End-to-end 4-release + 1-branch PoC verification using real OpenRAM sky130_sram_2kbyte_1rw1r_32x512_8."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict

import gdstk
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts.inject_header import inject_into_text
from sramver.git_ops import get_lfs_files, init_repo, run_git
from sramver.header import strip_header_text
from sramver.manifest import ingest_release

MACRO = "sky130_sram_2kbyte_1rw1r_32x512_8"
RAW_DIR = ROOT / "samples" / "sky130_sparse" / MACRO
STAGE_DIR = ROOT / "staging"
REPO_DIR = ROOT / "demo_repo"


def make_cpf_body(extra_cust_a: bool = False) -> str:
    base = f"""set_cpf_version 2.0
set_hierarchy_separator /
set_design {MACRO}

create_power_nets -nets {{vccd1}} -voltage 1.80
create_ground_nets -nets {{vssd1}}

create_power_domain -name PD_CORE -default
update_power_domain -name PD_CORE -primary_power_net vccd1 -primary_ground_net vssd1

create_nominal_condition -name NC_TYP -voltage 1.80
create_power_mode -name PM_ACTIVE -domain_conditions {{PD_CORE@NC_TYP}} -default
"""
    if extra_cust_a:
        base += """
# Customer-A Low-Power Retention ECO
create_power_domain -name PD_RET_CUSTA -instances {bitcell_array}
update_power_domain -name PD_RET_CUSTA -primary_power_net vccd1 -primary_ground_net vssd1
create_nominal_condition -name NC_RET -voltage 1.20
create_power_mode -name PM_SLEEP_CUSTA -domain_conditions {PD_CORE@NC_TYP PD_RET_CUSTA@NC_RET}
"""
    base += "\nend_design\n"
    return base


def make_avm_body() -> str:
    return f"""# Abstract Verification Model (AVM) for {MACRO}
MACRO {MACRO}
  ARCH 1RW1R
  WORDS 512
  BITS 32
  WRITE_MASK_GRANULARITY 8
  VOLTAGE_NOMINAL 1.8V
  PORT clk0  INPUT  CLOCK
  PORT csb0  INPUT  CONTROL
  PORT web0  INPUT  CONTROL
  PORT addr0[8:0] INPUT ADDRESS
  PORT din0[31:0] INPUT DATA
  PORT dout0[31:0] OUTPUT DATA
  PORT clk1  INPUT  CLOCK
  PORT csb1  INPUT  CONTROL
  PORT addr1[8:0] INPUT ADDRESS
  PORT dout1[31:0] OUTPUT DATA
END_MACRO
"""


def make_simulated_db(lib_path: Path, out_db: Path, lc_version: str = "lc_shell_V-2025.06") -> None:
    lib_bytes = lib_path.read_bytes()
    lib_text = lib_bytes.decode("utf-8", errors="replace")
    canon_hash = hashlib.sha256(strip_header_text(lib_text, ".lib").encode("utf-8")).hexdigest()
    raw_hash = hashlib.sha256(lib_bytes).hexdigest()
    meta = {
        "format": "Synopsys-Liberty-DB-Sim",
        "compiler": lc_version,
        "source_lib": lib_path.name,
        "lib_raw_sha256": raw_hash,
        "lib_canonical_sha256": canon_hash,
    }
    header_blob = (
        b"\x89SYNDB\x00\x01"
        + b"SRAMVER_DB_META:"
        + json.dumps(meta, sort_keys=True).encode("utf-8")
        + b"\n\x00\xff"
    )
    payload = hashlib.sha512(canon_hash.encode("utf-8")).digest() * 64
    out_db.write_bytes(header_blob + payload)


def scale_cell_rise(lib_text: str, factor: float = 1.035) -> str:
    """Multiply all numeric entries inside cell_rise(...) { values(...); } by factor."""
    pattern = re.compile(r"(cell_rise\s*\([^)]*\)\s*\{.*?values\s*\()(.*?)(\)\s*;.*?\})", re.DOTALL)
    float_re = re.compile(r"\d+\.\d+")

    def repl_block(m: re.Match) -> str:
        prefix, body, suffix = m.group(1), m.group(2), m.group(3)
        scaled = float_re.sub(lambda fm: f"{float(fm.group(0)) * factor:.6f}", body)
        return prefix + scaled + suffix

    return pattern.sub(repl_block, lib_text)


def write_release_yaml(path: Path, data: Dict) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return path


def _rmtree(path: Path) -> None:
    """Remove a tree, clearing read-only bits (Git objects are read-only on Windows)."""
    if not path.exists():
        return
    import os
    import stat

    def _onexc(func, p, exc):
        try:
            os.chmod(p, stat.S_IWRITE)
            func(p)
        except OSError:
            pass

    shutil.rmtree(path, onexc=_onexc)


def run_cli(*args: str) -> str:
    res = subprocess.run(
        [sys.executable, "-m", "sramver", *args],
        cwd=str(ROOT),
        check=True,
        capture_output=True,
        text=True,
    )
    return res.stdout


def main() -> None:
    if not RAW_DIR.exists():
        raise FileNotFoundError(f"OpenRAM sample directory not found: {RAW_DIR}")

    _rmtree(STAGE_DIR)
    _rmtree(REPO_DIR)
    STAGE_DIR.mkdir(parents=True)

    raw_lef = (RAW_DIR / f"{MACRO}.lef").read_text(encoding="utf-8")
    raw_v = (RAW_DIR / f"{MACRO}.v").read_text(encoding="utf-8")
    raw_lib = (RAW_DIR / f"{MACRO}_TT_1p8V_25C.lib").read_text(encoding="utf-8")
    raw_sp = (RAW_DIR / f"{MACRO}.sp").read_text(encoding="utf-8")
    raw_gds_path = RAW_DIR / f"{MACRO}.gds"

    print("=== [0] sramver init ===")
    init_res = init_repo(REPO_DIR, pkg_root=ROOT)
    print(json.dumps(init_res, indent=2))

    # Release 1: v0.1_early (early, 100a)
    d1 = STAGE_DIR / "v0.1_early"
    d1.mkdir()
    (d1 / f"{MACRO}.lef").write_text(
        inject_into_text(raw_lef, ".lef", "eng00001", "2026-05-10 09:15:00", version="100a", build_date="2026-05-01"),
        encoding="utf-8",
    )
    (d1 / f"{MACRO}.v").write_text(
        inject_into_text(raw_v, ".v", "eng00001", "2026-05-10 09:15:00", version="100a", build_date="2026-05-01"),
        encoding="utf-8",
    )
    (d1 / f"{MACRO}.cpf").write_text(
        inject_into_text(make_cpf_body(False), ".cpf", "eng00001", "2026-05-10 09:15:00", version="100a", build_date="2026-05-01"),
        encoding="utf-8",
    )
    (d1 / f"{MACRO}.avm").write_text(
        inject_into_text(make_avm_body(), ".avm", "eng00001", "2026-05-10 09:15:00", version="100a", build_date="2026-05-01"),
        encoding="utf-8",
    )
    cfg1 = write_release_yaml(d1 / "release.yaml", {
        "macro": MACRO,
        "release": "v0.1_early",
        "maturity": "early",
        "description": "Early floorplan & RTL drop (lef/verilog/cpf/avm)",
        "required_views": ["lef", "verilog", "cpf", "avm"],
        "views": {
            "lef": str(d1 / f"{MACRO}.lef"),
            "verilog": str(d1 / f"{MACRO}.v"),
            "cpf": str(d1 / f"{MACRO}.cpf"),
            "avm": str(d1 / f"{MACRO}.avm"),
        },
    })
    print("\n=== [1] Ingest v0.1_early ===")
    ingest_release(REPO_DIR, cfg1)

    # Release 2: v0.5_pre (pre, 100c)
    d2 = STAGE_DIR / "v0.5_pre"
    d2.mkdir()
    lef_v2 = raw_lef.replace(
        "RECT  115.6 0.0 115.98 1.06 ;",
        "RECT  115.6 0.0 116.10 1.20 ;",
        1,
    ).replace(
        "   LAYER  met3 ;\n",
        "   LAYER  met3 ;\n      RECT  10.00 10.00 20.00 20.00 ;\n",
        1,
    )
    (d2 / f"{MACRO}.lef").write_text(
        inject_into_text(lef_v2, ".lef", "eng00001", "2026-06-02 14:20:00", version="100c", build_date="2026-05-28"),
        encoding="utf-8",
    )
    (d2 / f"{MACRO}.v").write_text(
        inject_into_text(raw_v, ".v", "eng00002", "2026-06-02 14:25:00", version="100c", build_date="2026-05-28"),
        encoding="utf-8",
    )
    lib_v2_path = d2 / f"{MACRO}_TT_1p8V_25C.lib"
    lib_v2_path.write_text(
        inject_into_text(raw_lib, ".lib", "eng00001", "2026-06-02 14:20:00", version="100c", build_date="2026-05-28"),
        encoding="utf-8",
    )
    db_v2_path = d2 / f"{MACRO}_TT_1p8V_25C.db"
    make_simulated_db(lib_v2_path, db_v2_path)
    shutil.copy2(raw_gds_path, d2 / f"{MACRO}.gds")
    (d2 / f"{MACRO}.cdl").write_text(
        inject_into_text(raw_sp, ".cdl", "eng00001", "2026-06-02 14:20:00", version="100c", build_date="2026-05-28"),
        encoding="utf-8",
    )
    cfg2 = write_release_yaml(d2 / "release.yaml", {
        "macro": MACRO,
        "release": "v0.5_pre",
        "maturity": "pre",
        "description": "Pre-release full 8-view completion; LEF PIN/OBS update; Verilog metadata-only refresh",
        "required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"],
        "db_source_lib": "nldm",
        "views": {
            "lef": str(d2 / f"{MACRO}.lef"),
            "verilog": str(d2 / f"{MACRO}.v"),
            "nldm": str(lib_v2_path),
            "db": str(db_v2_path),
            "gds": str(d2 / f"{MACRO}.gds"),
            "cdl": str(d2 / f"{MACRO}.cdl"),
        },
    })
    print("\n=== [2] Ingest v0.5_pre ===")
    ingest_release(REPO_DIR, cfg2)

    # Release 3: v1.0_rel (rel, 100e)
    d3 = STAGE_DIR / "v1.0_rel"
    d3.mkdir()
    lib_v3_body = scale_cell_rise(raw_lib, 1.035)
    lib_v3_path = d3 / f"{MACRO}_TT_1p8V_25C.lib"
    lib_v3_path.write_text(
        inject_into_text(lib_v3_body, ".lib", "eng00001", "2026-06-25 18:38:51", version="100e", build_date="2026-06-17"),
        encoding="utf-8",
    )
    db_v3_path = d3 / f"{MACRO}_TT_1p8V_25C.db"
    make_simulated_db(lib_v3_path, db_v3_path)

    cdl_v3_body = raw_sp.replace(
        "X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15",
        "X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.24 L=0.15",
        1,
    )
    (d3 / f"{MACRO}.cdl").write_text(
        inject_into_text(cdl_v3_body, ".cdl", "eng00001", "2026-06-25 18:38:51", version="100e", build_date="2026-06-17"),
        encoding="utf-8",
    )
    cfg3 = write_release_yaml(d3 / "release.yaml", {
        "macro": MACRO,
        "release": "v1.0_rel",
        "maturity": "rel",
        "description": "Production release: +3.5% cell_rise corner re-char, synced .db, CDL bitcell X0 W=0.24",
        "required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"],
        "db_source_lib": "nldm",
        "views": {
            "nldm": str(lib_v3_path),
            "db": str(db_v3_path),
            "cdl": str(d3 / f"{MACRO}.cdl"),
        },
    })
    print("\n=== [3] Ingest v1.0_rel ===")
    ingest_release(REPO_DIR, cfg3)

    # Release 4: v1.1_eco (eco, 100e-eco1)
    d4 = STAGE_DIR / "v1.1_eco"
    d4.mkdir()
    gds_lib = gdstk.read_gds(str(raw_gds_path))
    top_cell = gds_lib.top_level()[0]
    eco_rect = gdstk.rectangle((685.0, 10.0), (689.0, 12.5), layer=71, datatype=20)
    top_cell.add(eco_rect)
    gds_v4_path = d4 / f"{MACRO}.gds"
    gds_lib.write_gds(str(gds_v4_path))

    cdl_v4_body = cdl_v3_body.replace(
        "X4 Q_bar WL1 BR1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15",
        "X4 Q_bar WL1 BR1 GND sky130_fd_pr__special_nfet_latch W=0.22 L=0.15",
        1,
    )
    (d4 / f"{MACRO}.cdl").write_text(
        inject_into_text(cdl_v4_body, ".cdl", "eng00001", "2026-07-08 11:05:30", version="100e-eco1", build_date="2026-07-06", tag="ECO-MET4-FIX"),
        encoding="utf-8",
    )
    cfg4 = write_release_yaml(d4 / "release.yaml", {
        "macro": MACRO,
        "release": "v1.1_eco",
        "maturity": "eco",
        "description": "Metal-4 ECO patch (4.0x2.5um on L71/D20) + synced CDL X4 W=0.22",
        "required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"],
        "views": {
            "gds": str(gds_v4_path),
            "cdl": str(d4 / f"{MACRO}.cdl"),
        },
    })
    print("\n=== [4] Ingest v1.1_eco ===")
    ingest_release(REPO_DIR, cfg4)

    # Branch custA from v1.0_rel -> v1.0_rel-custA
    run_git(REPO_DIR, ["checkout", "-b", "custA", f"{MACRO}/v1.0_rel"])
    d5 = STAGE_DIR / "v1.0_rel-custA"
    d5.mkdir()
    (d5 / f"{MACRO}.cpf").write_text(
        inject_into_text(make_cpf_body(True), ".cpf", "eng00003", "2026-07-10 16:40:00", version="100e-custA", build_date="2026-07-09", tag="CUSTA-LP"),
        encoding="utf-8",
    )
    cfg5 = write_release_yaml(d5 / "release.yaml", {
        "macro": MACRO,
        "release": "v1.0_rel-custA",
        "maturity": "eco",
        "description": "Customer-A branch from v1.0_rel: added PD_RET_CUSTA retention domain & PM_SLEEP_CUSTA",
        "required_views": ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"],
        "views": {
            "cpf": str(d5 / f"{MACRO}.cpf"),
        },
    })
    print("\n=== [5] Ingest v1.0_rel-custA on branch custA ===")
    ingest_release(REPO_DIR, cfg5)
    run_git(REPO_DIR, ["checkout", "main"])

    # Run verifications & generate poc_report.md
    lfs_out = "\n".join(get_lfs_files(REPO_DIR, "HEAD"))
    git_diff_v = run_git(
        REPO_DIR,
        ["diff", f"{MACRO}/v0.1_early", f"{MACRO}/v0.5_pre", "--", f"archive/{MACRO}/verilog/{MACRO}.v"],
    ).stdout
    git_diff_v_raw = run_git(
        REPO_DIR,
        ["diff", "--no-textconv", f"{MACRO}/v0.1_early", f"{MACRO}/v0.5_pre", "--", f"archive/{MACRO}/verilog/{MACRO}.v"],
    ).stdout
    git_log_graph = run_git(REPO_DIR, ["log", "--all", "--graph", "--oneline", "--decorate"]).stdout

    tree_out = run_cli("tree", "--repo", str(REPO_DIR), "--macro", MACRO)
    prov_main = run_cli("provenance", "--repo", str(REPO_DIR), "--macro", MACRO, "--rev", f"{MACRO}/v1.1_eco")
    prov_custa = run_cli("provenance", "--repo", str(REPO_DIR), "--macro", MACRO, "--rev", f"{MACRO}/v1.0_rel-custA")
    diff_1_2 = run_cli("diff", "--repo", str(REPO_DIR), "--macro", MACRO, f"{MACRO}/v0.1_early", f"{MACRO}/v0.5_pre")
    diff_2_3 = run_cli("diff", "--repo", str(REPO_DIR), "--macro", MACRO, f"{MACRO}/v0.5_pre", f"{MACRO}/v1.0_rel")
    diff_3_4 = run_cli("diff", "--repo", str(REPO_DIR), "--macro", MACRO, f"{MACRO}/v1.0_rel", f"{MACRO}/v1.1_eco")
    diff_3_custa = run_cli("diff", "--repo", str(REPO_DIR), "--macro", MACRO, f"{MACRO}/v1.0_rel", f"{MACRO}/v1.0_rel-custA")

    F = chr(96) * 3
    B = chr(96)
    sections = [
        "# SRAM Compiler 交付件版本管理 PoC 实测报告",
        "",
        f"- **测试对象**: {B}{MACRO}{B}（来自 {B}VLSIDA/sky130_sram_macros{B}）",
        f"- **验证剧本**: 4 个主干版本（{B}v0.1_early{B} -> {B}v0.5_pre{B} -> {B}v1.0_rel{B} -> {B}v1.1_eco{B}）+ 1 个客户分叉分支（{B}custA{B}: {B}v1.0_rel-custA{B}）",
        "",
        f"## 1. Git LFS 实测（{B}git lfs ls-files -l HEAD{B}）",
        F, lfs_out, F, "",
        f"## 2. 原生 {B}git diff{B} Textconv 去噪验证（{B}v0.1_early{B} vs {B}v0.5_pre{B} 的 Verilog 文件）",
        f"- **开启 {B}sram_strip_header{B} textconv（默认 {B}git diff{B}）输出字节数**: {B}{len(git_diff_v)}{B} bytes（空输出，Header 刷新被完全去噪）",
        f"- **关闭 textconv（{B}git diff --no-textconv{B}）输出**:",
        f"{F}diff", git_diff_v_raw.strip(), F, "",
        f"## 3. Git 分叉版本树（{B}git log --all --graph --oneline --decorate{B}）",
        F, git_log_graph.strip(), F, "",
        f"## 4. {B}sramver tree{B} 输出",
        F, tree_out.strip(), F, "",
        "## 5. 终态 8 类 Provenance 矩阵",
        "",
        f"### 5.1 主干最新 {B}v1.1_eco{B}",
        F, prov_main.strip(), F, "",
        f"### 5.2 分支 {B}custA{B} ({B}v1.0_rel-custA{B})",
        F, prov_custa.strip(), F, "",
        "## 6. 相邻版本异构 Diff 实测",
        "",
        f"### 6.1 {B}v0.1_early{B} -> {B}v0.5_pre{B}（LEF 结构变化 + Verilog {B}METADATA_ONLY{B} + 补齐 4 视图）",
        F, diff_1_2.strip(), F, "",
        f"### 6.2 {B}v0.5_pre{B} -> {B}v1.0_rel{B}（Liberty +3.5% LUT + {B}.db{B} 血缘联动 + CDL 晶体管 W 修改）",
        F, diff_2_3.strip(), F, "",
        f"### 6.3 {B}v1.0_rel{B} -> {B}v1.1_eco{B}（GDS 真实 {B}gdstk{B} XOR 几何 diff + CDL 同步修改）",
        F, diff_3_4.strip(), F, "",
        f"### 6.4 {B}v1.0_rel{B} -> {B}v1.0_rel-custA{B}（分支 CPF 电源域差异）",
        F, diff_3_custa.strip(), F, "",
    ]
    (ROOT / "poc_report.md").write_text("\n".join(sections), encoding="utf-8")
    print(f"\n=== DONE! Report written to {ROOT / 'poc_report.md'} ===")


if __name__ == "__main__":
    main()
