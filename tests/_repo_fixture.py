import contextlib, io, subprocess
from dataclasses import dataclass
from pathlib import Path
import gdstk
from scripts.openram_fixture import PRIMARY, SECONDARY, SECONDARY_CORNERS, generate_fixture
from sramver.cli import main as cli_main

ROOT = Path(__file__).resolve().parents[1]
LEF_TEMPLATE = """VERSION 5.4 ;
MACRO {macro}
   PIN a
      LAYER met4 ;
      RECT  115.6 0.0 115.98 1.06 ;
   END a
   OBS
   LAYER  met3 ;
      RECT 0 0 1 1 ;
   END
END {macro}
"""
V_TEMPLATE = """module {macro};
  parameter DELAY = 3 ;
endmodule
"""
SP_TEMPLATE = """.SUBCKT {macro}
X0 Q WL1 BL1 GND sky130_fd_pr__special_nfet_latch W=0.21 L=0.15
.ENDS
"""
LIB_TEMPLATE = """library ({name}) {{
  cell_rise (delay) {{
    values ( "1.000000", "2.000000" );
  }}
  date : "2026-01-01" ;
}}
"""

def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")

def _make_gds(path):
    lib = gdstk.Library("fake")
    cell = gdstk.Cell("top")
    cell.add(gdstk.rectangle((0, 0), (10, 10), layer=71, datatype=20))
    lib.add(cell)
    path.parent.mkdir(parents=True, exist_ok=True)
    lib.write_gds(str(path))

def _make_sources(tmp_path):
    sky = tmp_path / "sky130"
    for macro, corners in ((PRIMARY, ("TT_1p8V_25C",)), (SECONDARY, SECONDARY_CORNERS)):
        d = sky / macro
        _write(d / f"{macro}.lef", LEF_TEMPLATE.format(macro=macro))
        _write(d / f"{macro}.v", V_TEMPLATE.format(macro=macro))
        _write(d / f"{macro}.sp", SP_TEMPLATE.format(macro=macro))
        _make_gds(d / f"{macro}.gds")
        for corner in corners:
            _write(d / f"{macro}_{corner}.lib", LIB_TEMPLATE.format(name=f"{macro}_{corner}"))
    golden = tmp_path / "OpenRAM" / "compiler" / "tests" / "golden"
    for macro in ("sram_2_16_1_freepdk45", "sram_2_16_1_scn4m_subm"):
        _write(golden / f"{macro}.lef", LEF_TEMPLATE.format(macro=macro))
        _write(golden / f"{macro}.v", V_TEMPLATE.format(macro=macro))
        _write(golden / f"{macro}.sp", SP_TEMPLATE.format(macro=macro))
    _write(golden / "sram_2_16_1_freepdk45_TT_1p0V_25C.lib", LIB_TEMPLATE.format(name="freepdk45_TT"))
    _write(golden / "sram_2_16_1_freepdk45_TT_1p0V_25C_pruned.lib", LIB_TEMPLATE.format(name="freepdk45_pruned"))
    _write(golden / "sram_2_16_1_scn4m_subm_TT_5p0V_25C.lib", LIB_TEMPLATE.format(name="scn4m_TT"))
    return sky, golden

@dataclass
class DemoEnv:
    drop: Path
    repo: Path
    blobs: Path
    manifest: dict

def _run_cli(args):
    buf_out, buf_err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
        code = cli_main(args)
    if code != 0:
        raise AssertionError(f"cli failed ({code}): {args}\n{buf_out.getvalue()}\n{buf_err.getvalue()}")

def build_demo_repo(tmp_path, *, custA=False):
    sky, golden = _make_sources(tmp_path)
    out = tmp_path / "drop"
    manifest = generate_fixture(sky, golden, out)
    repo, blobs = tmp_path / "meta", tmp_path / "cas"
    _run_cli(["init", "--repo", str(repo), "--spec", str(ROOT / "project.yaml"), "--blob-store", str(blobs)])
    _run_cli(["ingest", str(out / "r1"), "--repo", str(repo), "--release", "R1", "--maturity", "pre", "--author", "tester"])
    for rel in ("r2", "r3", "r4"):
        _run_cli(["ingest", str(out / rel), "--repo", str(repo), "--release", rel.upper(), "--author", "tester"])
    if custA:
        subprocess.run(["git", "-C", str(repo), "switch", "-c", "custA", "release/R3"], check=True, capture_output=True, text=True)
        _run_cli(["ingest", str(out / "custA"), "--repo", str(repo), "--release", "R3-custA", "--maturity", "rel", "--author", "tester"])
    return DemoEnv(drop=out, repo=repo, blobs=blobs, manifest=manifest)
