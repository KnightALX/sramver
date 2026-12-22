"""Generate v2 OpenRAM/sky130 fixture drops R1-R5, custA and OpenRAM boundary."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sys
import urllib.request
from pathlib import Path
from typing import Any, Iterable, Optional

import gdstk

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.inject_header import inject_into_text, refresh_into_text
from sramver.header import strip_header_text

PRIMARY = "sky130_sram_2kbyte_1rw1r_32x512_8"
SECONDARY = "sram_1rw1r_32_256_8_sky130"
PRIMARY_LIB = f"{PRIMARY}_TT_1p8V_25C.lib"
SECONDARY_CORNERS = (
    "FF_1p8V_25C", "SS_1p8V_25C", "TT_1p7V_25C", "TT_1p8V_0C",
    "TT_1p8V_100C", "TT_1p8V_25C", "TT_1p9V_25C",
)
OPENRAM_FILES = (
    "sram_2_16_1_freepdk45.lef", "sram_2_16_1_freepdk45.sp",
    "sram_2_16_1_freepdk45.v", "sram_2_16_1_freepdk45_TT_1p0V_25C.lib",
    "sram_2_16_1_freepdk45_TT_1p0V_25C_pruned.lib",
    "sram_2_16_1_freepdk45_FF_1p0V_25C_analytical.lib",
    "sram_2_16_1_scn4m_subm.lef", "sram_2_16_1_scn4m_subm.sp",
    "sram_2_16_1_scn4m_subm.v", "sram_2_16_1_scn4m_subm_TT_5p0V_25C.lib",
    "sram_2_16_1_scn4m_subm_TT_5p0V_25C_pruned.lib",
)
RAW_BASE = "https://raw.githubusercontent.com/VLSIDA/sky130_sram_macros/main"
OPENRAM_RAW_BASE = "https://raw.githubusercontent.com/VLSIDA/OpenRAM/stable/compiler/tests/golden"
TOOL_NAME = "DemoSRAM Compiler(STD)"
R1_STAMP = dict(
    version="100e", date="2026-06-25 18:38:51",
    build_date="2026-06-17", create_by="eng00001", tag="",
)
CELL_RISE_RE = re.compile(
    r"(cell_rise\s*\([^)]*\)\s*\{.*?values\s*\()(.*?)(\)\s*;.*?\})",
    re.DOTALL,
)
FLOAT_RE = re.compile(r"\d+\.\d+")


class FixtureError(RuntimeError):
    pass


def _sky130_required() -> list[tuple[str, str]]:
    req = [
        (PRIMARY, f"{PRIMARY}.lef"), (PRIMARY, f"{PRIMARY}.v"),
        (PRIMARY, f"{PRIMARY}.sp"), (PRIMARY, f"{PRIMARY}.gds"),
        (PRIMARY, PRIMARY_LIB),
        (SECONDARY, f"{SECONDARY}.lef"), (SECONDARY, f"{SECONDARY}.v"),
        (SECONDARY, f"{SECONDARY}.sp"), (SECONDARY, f"{SECONDARY}.gds"),
    ]
    req += [(SECONDARY, f"{SECONDARY}_{c}.lib") for c in SECONDARY_CORNERS]
    return req


def _fetch(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=120) as resp:
            data = resp.read()
    except OSError as exc:
        raise FixtureError(f"failed to fetch {url}: {exc}") from exc
    dest.write_bytes(data)


def resolve_sky130(explicit: Optional[str], fetch: bool) -> Path:
    if explicit:
        root = Path(explicit)
    else:
        candidates = [
            ROOT / "scratch" / "upstream" / "sky130_sram_macros",
            ROOT / "samples" / "sky130_sparse",
        ]
        root = next((c for c in candidates if (c / PRIMARY).is_dir()), candidates[0])
    missing = [(m, f) for m, f in _sky130_required() if not (root / m / f).is_file()]
    if missing and fetch:
        for macro, name in missing:
            _fetch(f"{RAW_BASE}/{macro}/{name}", root / macro / name)
        missing = []
    if missing:
        joined = ", ".join(f"{m}/{f}" for m, f in missing)
        raise FixtureError(
            f"missing sky130 source files: {joined}; pass --sky130 <checkout> or --fetch"
        )
    return root


def resolve_openram(explicit: Optional[str], fetch: bool) -> Optional[Path]:
    if explicit:
        root = Path(explicit)
    else:
        candidates = [
            ROOT / "scratch" / "upstream" / "OpenRAM",
            ROOT / "samples" / "OpenRAM",
        ]
        root = next(
            (c for c in candidates if any((c / "compiler" / "tests" / "golden").glob("sram_2_16_1_*"))),
            candidates[0],
        )
    candidates = [root / "compiler" / "tests" / "golden", root]
    golden = next(
        (c for c in candidates if c.is_dir() and any(c.glob("sram_2_16_1_*"))),
        candidates[0],
    )
    present = [n for n in OPENRAM_FILES if (golden / n).is_file()]
    if not present and fetch:
        for name in OPENRAM_FILES:
            _fetch(f"{OPENRAM_RAW_BASE}/{name}", golden / name)
        present = list(OPENRAM_FILES)
    return golden if present else None


def _read(path: Path, label: str) -> str:
    if not path.is_file():
        raise FixtureError(f"missing {label}: {path}")
    return path.read_text(encoding="utf-8", errors="replace")


def _replace_required(text: str, old: str, new: str, label: str) -> str:
    if old not in text:
        raise FixtureError(f"fixture pattern not found for {label}")
    return text.replace(old, new, 1)


def _stamp(
    dest: Path,
    body: str,
    ext: str,
    *,
    version: str = "100e",
    date: str = "2026-06-25 18:38:51",
    build_date: str = "2026-06-17",
    create_by: str = "eng00001",
    tag: str = "",
) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    stamped = inject_into_text(
        body, ext, create_by=create_by, date=date, tool_name=TOOL_NAME,
        version=version, build_date=build_date, tag=tag,
    )
    dest.write_text(stamped, encoding="utf-8")
    return stamped


def _refresh_stamp(
    dest: Path,
    source_text: str,
    ext: str,
    *,
    version: str,
    date: str,
    build_date: str,
    create_by: str = "eng00001",
    tag: str = "",
) -> str:
    dest.parent.mkdir(parents=True, exist_ok=True)
    stamped = refresh_into_text(
        source_text, ext, create_by=create_by, date=date, tool_name=TOOL_NAME,
        version=version, build_date=build_date, tag=tag,
    )
    dest.write_text(stamped, encoding="utf-8")
    return stamped


def make_cpf_body(macro: str, extra: bool = False) -> str:
    body = f"""set_cpf_version 2.0
set_hierarchy_separator /
set_design {macro}

create_power_nets -nets {{vccd1}} -voltage 1.80
create_ground_nets -nets {{vssd1}}

create_power_domain -name PD_CORE -default
update_power_domain -name PD_CORE -primary_power_net vccd1 -primary_ground_net vssd1

create_nominal_condition -name NC_TYP -voltage 1.80
create_power_mode -name PM_ACTIVE -domain_conditions {{PD_CORE@NC_TYP}} -default
"""
    if extra:
        body += """
# Fixture synthetic CPF change (does not represent a real tool output)
create_power_domain -name PD_RET_FIXTURE -instances {bitcell_array}
update_power_domain -name PD_RET_FIXTURE -primary_power_net vccd1 -primary_ground_net vssd1
create_nominal_condition -name NC_RET -voltage 1.20
create_power_mode -name PM_SLEEP_FIXTURE -domain_conditions {PD_CORE@NC_TYP PD_RET_FIXTURE@NC_RET}
"""
    body += "\nend_design\n"
    return body


def make_avm_body(macro: str, extra: bool = False) -> str:
    body = f"""# Abstract Verification Model (AVM) for {macro}
MACRO {macro}
  ARCH 1RW1R
  PORT clk0 INPUT CLOCK
  PORT csb0 INPUT CONTROL
  PORT web0 INPUT CONTROL
END_MACRO
"""
    if extra:
        body = body.replace("END_MACRO", "  REMARK R3_FIXTURE_SYNTHETIC\nEND_MACRO")
    return body


def make_synthetic_db(lib_path: Path, out_db: Path) -> None:
    data = lib_path.read_bytes()
    text = data.decode("utf-8", errors="replace")
    canonical = strip_header_text(text, ".lib")
    meta = {
        "fixture": True,
        "source_lib": lib_path.name,
        "lib_raw_sha256": hashlib.sha256(data).hexdigest(),
        "lib_canonical_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
    }
    header_blob = (
        b"\x89SRAMVER_FIXTURE_DB\x00\x01SRAMVER_DB_META:"
        + json.dumps(meta, sort_keys=True).encode("utf-8")
        + b"\n\x00\xff"
    )
    payload = hashlib.sha512(canonical.encode("utf-8")).digest() * 32
    out_db.parent.mkdir(parents=True, exist_ok=True)
    out_db.write_bytes(header_blob + payload)


def scale_cell_rise(lib_text: str, factor: float = 1.035) -> str:
    def repl(match: re.Match) -> str:
        scaled = FLOAT_RE.sub(
            lambda fm: f"{float(fm.group(0)) * factor:.6f}", match.group(2)
        )
        return match.group(1) + scaled + match.group(3)

    out, count = CELL_RISE_RE.subn(repl, lib_text)
    if count == 0:
        raise FixtureError("no cell_rise table found in Liberty source")
    return out


def modify_lef_body(lef_text: str) -> str:
    text = _replace_required(
        lef_text,
        "RECT  115.6 0.0 115.98 1.06 ;",
        "RECT  115.6 0.0 116.10 1.20 ;",
        "LEF din0[0] RECT",
    )
    return _replace_required(
        text,
        "   LAYER  met3 ;\n",
        "   LAYER  met3 ;\n      RECT  10.00 10.00 20.00 20.00 ;\n",
        "LEF OBS met3 layer",
    )


def modify_cdl_body(cdl_text: str) -> str:
    return _replace_required(
        cdl_text,
        "X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15",
        "X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.24 L=0.15",
        "CDL X0 W=0.21",
    )


def modify_verilog_body(verilog_text: str) -> str:
    return _replace_required(
        verilog_text,
        "parameter DELAY = 3 ;",
        "parameter DELAY = 4 ;",
        "Verilog DELAY parameter",
    )


def add_gds_rect(raw_gds: Path, out_gds: Path) -> None:
    lib = gdstk.read_gds(str(raw_gds))
    tops = lib.top_level()
    if not tops:
        raise FixtureError(f"no top cell in GDS: {raw_gds}")
    tops[0].add(gdstk.rectangle((685.0, 10.0), (689.0, 12.5), layer=71, datatype=20))
    out_gds.parent.mkdir(parents=True, exist_ok=True)
    lib.write_gds(str(out_gds))


def _reset_dirs(out: Path, names: Iterable[str]) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name in names:
        target = out / name
        if target.exists():
            shutil.rmtree(target)


def generate_fixture(
    sky130: Path, openram_golden: Optional[Path], out: Path
) -> dict[str, Any]:
    sky130 = Path(sky130)
    out = Path(out)
    _reset_dirs(out, ["r1", "r2", "r3", "r4", "custA", "r5_gate_fail", "openram"])
    pdir = sky130 / PRIMARY
    sdir = sky130 / SECONDARY
    raw_lef = _read(pdir / f"{PRIMARY}.lef", "primary LEF")
    raw_v = _read(pdir / f"{PRIMARY}.v", "primary Verilog")
    raw_sp = _read(pdir / f"{PRIMARY}.sp", "primary CDL")
    raw_lib = _read(pdir / PRIMARY_LIB, "primary Liberty")

    r1 = out / "r1"
    _stamp(r1 / f"{PRIMARY}.lef", raw_lef, ".lef", **R1_STAMP)
    _stamp(r1 / f"{PRIMARY}.v", raw_v, ".v", **R1_STAMP)
    _stamp(r1 / f"{PRIMARY}.sp", raw_sp, ".sp", **R1_STAMP)
    _stamp(r1 / PRIMARY_LIB, raw_lib, ".lib", **R1_STAMP)
    _stamp(r1 / f"{PRIMARY}.cpf", make_cpf_body(PRIMARY), ".cpf", **R1_STAMP)
    _stamp(r1 / f"{PRIMARY}.avm", make_avm_body(PRIMARY), ".avm", **R1_STAMP)
    make_synthetic_db(r1 / PRIMARY_LIB, r1 / f"{PRIMARY}.db")
    shutil.copy2(pdir / f"{PRIMARY}.gds", r1 / f"{PRIMARY}.gds")

    s_lef = _read(sdir / f"{SECONDARY}.lef", "secondary LEF")
    s_v = _read(sdir / f"{SECONDARY}.v", "secondary Verilog")
    s_sp = _read(sdir / f"{SECONDARY}.sp", "secondary CDL")
    _stamp(r1 / f"{SECONDARY}.lef", s_lef, ".lef", **R1_STAMP)
    _stamp(r1 / f"{SECONDARY}.v", s_v, ".v", **R1_STAMP)
    _stamp(r1 / f"{SECONDARY}.sp", s_sp, ".sp", **R1_STAMP)
    for corner in SECONDARY_CORNERS:
        body = _read(sdir / f"{SECONDARY}_{corner}.lib", f"secondary Liberty {corner}")
        _stamp(r1 / f"{SECONDARY}_{corner}.lib", body, ".lib", **R1_STAMP)
    _stamp(r1 / f"{SECONDARY}.cpf", make_cpf_body(SECONDARY), ".cpf", **R1_STAMP)
    _stamp(r1 / f"{SECONDARY}.avm", make_avm_body(SECONDARY), ".avm", **R1_STAMP)
    make_synthetic_db(
        r1 / f"{SECONDARY}_TT_1p8V_25C.lib", r1 / f"{SECONDARY}.db"
    )
    shutil.copy2(sdir / f"{SECONDARY}.gds", r1 / f"{SECONDARY}.gds")

    r2 = out / "r2"
    _refresh_stamp(
        r2 / f"{PRIMARY}.lef",
        (r1 / f"{PRIMARY}.lef").read_text(encoding="utf-8"),
        ".lef", version="100f", date="2026-06-26 09:00:00", build_date="2026-06-17",
    )
    _refresh_stamp(
        r2 / f"{PRIMARY}.v",
        (r1 / f"{PRIMARY}.v").read_text(encoding="utf-8"),
        ".v", version="100f", date="2026-06-26 09:00:00", build_date="2026-06-17",
    )

    r3 = out / "r3"
    r3_stamp = dict(version="100g", date="2026-07-01 10:00:00", build_date="2026-06-28")
    _stamp(r3 / f"{PRIMARY}.lef", modify_lef_body(raw_lef), ".lef", **r3_stamp)
    _stamp(r3 / f"{PRIMARY}.v", modify_verilog_body(raw_v), ".v", **r3_stamp)
    lib3_body = scale_cell_rise(raw_lib, 1.035)
    lib3_path = r3 / PRIMARY_LIB
    _stamp(lib3_path, lib3_body, ".lib", **r3_stamp)
    _stamp(r3 / f"{PRIMARY}.sp", modify_cdl_body(raw_sp), ".sp", **r3_stamp)
    add_gds_rect(pdir / f"{PRIMARY}.gds", r3 / f"{PRIMARY}.gds")
    _stamp(r3 / f"{PRIMARY}.cpf", make_cpf_body(PRIMARY, extra=True), ".cpf", **r3_stamp)
    _stamp(r3 / f"{PRIMARY}.avm", make_avm_body(PRIMARY, extra=True), ".avm", **r3_stamp)
    make_synthetic_db(lib3_path, r3 / f"{PRIMARY}.db")

    r4 = out / "r4"
    ss_body = scale_cell_rise(
        _read(sdir / f"{SECONDARY}_SS_1p8V_25C.lib", "secondary SS Liberty"), 1.035
    )
    _stamp(
        r4 / f"{SECONDARY}_SS_1p8V_25C.lib", ss_body, ".lib",
        version="100h", date="2026-07-02 09:00:00", build_date="2026-07-01",
    )

    cust_a = out / "custA"
    _stamp(
        cust_a / f"{PRIMARY}.cpf", make_cpf_body(PRIMARY, extra=True), ".cpf",
        version="100e-custA", date="2026-07-10 16:40:00",
        build_date="2026-07-09", create_by="eng00003", tag="CUSTA-LP",
    )

    gate_fail = out / "r5_gate_fail"
    _stamp(
        gate_fail / f"{PRIMARY}.lef", modify_lef_body(raw_lef), ".lef",
        version="100h", date="2026-07-11 09:00:00", build_date="2026-07-10",
    )

    openram_files: list[str] = []
    if openram_golden is not None and Path(openram_golden).is_dir():
        target = out / "openram"
        wanted = set(OPENRAM_FILES)
        for src in sorted(Path(openram_golden).iterdir()):
            if not src.is_file() or src.name not in wanted:
                continue
            _stamp(target / src.name, _read(src, "OpenRAM golden"), src.suffix, **R1_STAMP)
            openram_files.append(src.name)

    manifest: dict[str, Any] = {
        "fixture": "openram-sky130-v2",
        "primary_instance": PRIMARY,
        "secondary_instance": SECONDARY,
        "secondary_corners": list(SECONDARY_CORNERS),
        "openram_files": openram_files,
        "synthetic": ["*.cpf", "*.avm", "*.db"],
        "releases": {
            "r1": {"description": "baseline, all views", "files": sorted(p.name for p in r1.iterdir())},
            "r2": {
                "description": "header-only refresh",
                "files": sorted(p.name for p in r2.iterdir()),
                "metadata_only": [f"{PRIMARY}:lef:-", f"{PRIMARY}:verilog:-"],
            },
            "r3": {
                "description": "body changes",
                "files": sorted(p.name for p in r3.iterdir()),
                "modified": [
                    f"{PRIMARY}:lef:-", f"{PRIMARY}:verilog:-",
                    f"{PRIMARY}:nldm:TT_1p8V_25C", f"{PRIMARY}:cdl:-",
                    f"{PRIMARY}:gds:-", f"{PRIMARY}:cpf:-",
                    f"{PRIMARY}:avm:-", f"{PRIMARY}:db:-",
                ],
                "gds_xor": {"layer": 71, "datatype": 20, "bbox": [685.0, 10.0, 689.0, 12.5], "area_um2": 10.0},
                "lib_scale": 1.035,
            },
            "r4": {
                "description": "single-corner partial refresh",
                "files": sorted(p.name for p in r4.iterdir()),
                "instance": SECONDARY, "corner": "SS_1p8V_25C",
                "changed_slot": f"{SECONDARY}:nldm:SS_1p8V_25C",
            },
            "custA": {
                "description": "branch change from release/R3",
                "files": sorted(p.name for p in cust_a.iterdir()),
                "base": "release/R3",
            },
            "r5_gate_fail": {
                "description": "rel gate failure experiment",
                "files": sorted(p.name for p in gate_fail.iterdir()),
                "release": "R5-fail", "maturity": "rel",
                "remove": f"{PRIMARY}:cdl:-",
            },
        },
    }
    (out / "fixture_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate SRAM v2 OpenRAM/sky130 fixture drops"
    )
    parser.add_argument("--sky130", help="local sky130_sram_macros checkout or samples dir")
    parser.add_argument("--openram", help="local OpenRAM checkout or golden dir")
    parser.add_argument("--out", default=str(ROOT / "scratch" / "drop"))
    parser.add_argument("--fetch", action="store_true", help="download missing upstream files")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        sky130 = resolve_sky130(args.sky130, args.fetch)
        openram = resolve_openram(args.openram, args.fetch)
        out = Path(args.out)
        manifest = generate_fixture(sky130, openram, out)
    except (FixtureError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"fixture drops written to {out.resolve()}")
    print(
        f"r1 files: {len(manifest['releases']['r1']['files'])}; "
        f"openram files: {len(manifest['openram_files'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
