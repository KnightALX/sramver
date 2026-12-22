import json
from pathlib import Path
import gdstk
from sramver.cli import main as cli_main
from sramver.header import parse_header_text, strip_header_text
from sramver.store import GitStore
from scripts.openram_fixture import (
    PRIMARY, SECONDARY, SECONDARY_CORNERS, generate_fixture,
)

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


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _make_gds(path: Path) -> None:
    lib = gdstk.Library("fake")
    cell = gdstk.Cell("top")
    cell.add(gdstk.rectangle((0, 0), (10, 10), layer=71, datatype=20))
    lib.add(cell)
    path.parent.mkdir(parents=True, exist_ok=True)
    lib.write_gds(str(path))


def _make_sources(tmp_path: Path):
    sky = tmp_path / "sky130"
    for macro, corners in ((PRIMARY, ("TT_1p8V_25C",)), (SECONDARY, SECONDARY_CORNERS)):
        d = sky / macro
        _write(d / f"{macro}.lef", LEF_TEMPLATE.format(macro=macro))
        _write(d / f"{macro}.v", V_TEMPLATE.format(macro=macro))
        _write(d / f"{macro}.sp", SP_TEMPLATE.format(macro=macro))
        _make_gds(d / f"{macro}.gds")
        for corner in corners:
            _write(
                d / f"{macro}_{corner}.lib",
                LIB_TEMPLATE.format(name=f"{macro}_{corner}"),
            )
    golden = tmp_path / "OpenRAM" / "compiler" / "tests" / "golden"
    for macro in ("sram_2_16_1_freepdk45", "sram_2_16_1_scn4m_subm"):
        _write(golden / f"{macro}.lef", LEF_TEMPLATE.format(macro=macro))
        _write(golden / f"{macro}.v", V_TEMPLATE.format(macro=macro))
        _write(golden / f"{macro}.sp", SP_TEMPLATE.format(macro=macro))
    _write(golden / "sram_2_16_1_freepdk45_TT_1p0V_25C.lib", LIB_TEMPLATE.format(name="freepdk45_TT"))
    _write(golden / "sram_2_16_1_freepdk45_TT_1p0V_25C_pruned.lib", LIB_TEMPLATE.format(name="freepdk45_pruned"))
    _write(golden / "sram_2_16_1_scn4m_subm_TT_5p0V_25C.lib", LIB_TEMPLATE.format(name="scn4m_TT"))
    return sky, golden


def test_fixture_generates_release_drops(tmp_path):
    sky, golden = _make_sources(tmp_path)
    out = tmp_path / "drop"
    manifest = generate_fixture(sky, golden, out)
    r1 = out / "r1"
    for name in (
        f"{PRIMARY}.lef", f"{PRIMARY}.v", f"{PRIMARY}.sp", f"{PRIMARY}.gds",
        f"{PRIMARY}_TT_1p8V_25C.lib", f"{PRIMARY}.cpf", f"{PRIMARY}.avm",
        f"{PRIMARY}.db", f"{SECONDARY}.lef", f"{SECONDARY}.gds", f"{SECONDARY}.db",
    ):
        assert (r1 / name).is_file(), name
    for corner in SECONDARY_CORNERS:
        assert (r1 / f"{SECONDARY}_{corner}.lib").is_file()
    r2 = out / "r2"
    assert sorted(p.name for p in r2.iterdir()) == sorted(
        [f"{PRIMARY}.lef", f"{PRIMARY}.v"]
    )
    r2_lef = (r2 / f"{PRIMARY}.lef").read_text(encoding="utf-8")
    r1_lef = (r1 / f"{PRIMARY}.lef").read_text(encoding="utf-8")
    assert parse_header_text(r2_lef).info.version == "100f"
    assert strip_header_text(r2_lef, ".lef") == strip_header_text(r1_lef, ".lef")
    r3 = out / "r3"
    assert parse_header_text((r3 / f"{PRIMARY}.lef").read_text(encoding="utf-8")).info.version == "100g"
    assert "1.035000" in (r3 / f"{PRIMARY}_TT_1p8V_25C.lib").read_text(encoding="utf-8")
    r4 = out / "r4"
    assert sorted(p.name for p in r4.iterdir()) == [f"{SECONDARY}_SS_1p8V_25C.lib"]
    r4_lib = (r4 / f"{SECONDARY}_SS_1p8V_25C.lib").read_text(encoding="utf-8")
    r1_ss = (r1 / f"{SECONDARY}_SS_1p8V_25C.lib").read_text(encoding="utf-8")
    assert parse_header_text(r4_lib).info.version == "100h"
    assert strip_header_text(r4_lib, ".lib") != strip_header_text(r1_ss, ".lib")
    assert sorted(p.name for p in (out / "custA").iterdir()) == [f"{PRIMARY}.cpf"]
    assert sorted(p.name for p in (out / "r5_gate_fail").iterdir()) == [f"{PRIMARY}.lef"]
    assert (out / "openram" / "sram_2_16_1_freepdk45.lef").is_file()
    assert (out / "openram" / "sram_2_16_1_freepdk45_TT_1p0V_25C_pruned.lib").is_file()
    assert manifest["releases"]["r4"]["instance"] == SECONDARY


def test_fixture_releases_through_cli(tmp_path, capsys):
    sky, golden = _make_sources(tmp_path)
    out = tmp_path / "drop"
    generate_fixture(sky, golden, out)
    repo = tmp_path / "meta"
    blobs = tmp_path / "cas"
    assert cli_main([
        "init", "--repo", str(repo), "--spec", str(ROOT / "project.yaml"),
        "--blob-store", str(blobs), "--json",
    ]) == 0
    capsys.readouterr()
    assert cli_main([
        "ingest", str(out / "r1"), "--repo", str(repo), "--release", "R1",
        "--maturity", "pre", "--json",
    ]) == 0
    payload1 = json.loads(capsys.readouterr().out)
    assert payload1["gate_passed"] is True
    store = GitStore(repo)
    assert store.head_release_id() == "R1"
    commit1, _ = store.resolve_release("R1")
    rel1 = store.read_release(commit1, "R1")
    assert len(rel1.instances) == 2

    assert cli_main([
        "ingest", str(out / "r2"), "--repo", str(repo), "--release", "R2",
        "--author", "tester",
    ]) == 0
    capsys.readouterr()
    commit2, _ = store.resolve_release("R2")
    rel2 = store.read_release(commit2, "R2")
    assert len(rel2.changed) == 1
    assert set(rel2.changed[0].slot_changes) == {"lef:-", "verilog:-"}

    assert cli_main([
        "ingest", str(out / "r3"), "--repo", str(repo), "--release", "R3",
        "--author", "tester",
    ]) == 0
    capsys.readouterr()
    commit3, _ = store.resolve_release("R3")
    rel3 = store.read_release(commit3, "R3")
    assert len(rel3.changed) == 1
    assert rel3.changed[0].instance == PRIMARY
    assert set(rel3.changed[0].slot_changes) == {
        "avm:-", "cdl:-", "cpf:-", "db:-", "gds:-", "lef:-",
        "nldm:TT_1p8V_25C", "verilog:-",
    }

    assert cli_main([
        "ingest", str(out / "r4"), "--repo", str(repo), "--release", "R4",
        "--author", "tester",
    ]) == 0
    capsys.readouterr()
    commit4, _ = store.resolve_release("R4")
    rel4 = store.read_release(commit4, "R4")
    assert len(rel4.changed) == 1
    assert rel4.changed[0].instance == SECONDARY
    assert rel4.changed[0].slot_changes == ("nldm:SS_1p8V_25C",)
    assert rel4.instances[PRIMARY] == rel3.instances[PRIMARY]
    assert rel4.instances[SECONDARY] != rel3.instances[SECONDARY]

    head_before = store.head_commit()
    code = cli_main([
        "ingest", str(out / "r5_gate_fail"), "--repo", str(repo),
        "--release", "R5-fail", "--maturity", "rel",
        "--remove", f"{PRIMARY}:cdl:-",
    ])
    captured = capsys.readouterr()
    assert code == 1
    assert "Gate: FAIL" in captured.out
    assert store.head_commit() == head_before
    assert not store.tag_exists("R5-fail")
