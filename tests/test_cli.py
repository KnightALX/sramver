import json
from pathlib import Path
from sramver.cli import main
from sramver.store import GitStore

SPEC_YAML = """schema: sramver.project.v2
gates:
  pre:
    required_views: [lef, verilog, nldm, cdl]
  rel:
    required_views: [avm, nldm, lef, db, cpf, verilog, gds, cdl]
  eco:
    required_views: [avm, nldm, lef, db, cpf, verilog, gds, cdl]
"""


def write_drop(root, files):
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_cli_init_plan_ingest_export_and_gate_failure(tmp_path, capsys):
    spec = tmp_path / "project.yaml"
    spec.write_text(SPEC_YAML, encoding="utf-8")
    repo = tmp_path / "meta"
    blobs = tmp_path / "blobs"
    drop1 = write_drop(tmp_path / "drop1", {
        "macro1.lef": "LEF R1\n",
        "macro1.v": "module macro1; endmodule\n",
        "macro1_TT_1p8V_25C.lib": "library(macro1) {}\n",
        "macro1.sp": ".SUBCKT macro1\n.ENDS\n",
    })
    assert main(["init", "--repo", str(repo), "--spec", str(spec), "--blob-store", str(blobs)]) == 0
    capsys.readouterr()
    assert main([
        "plan", str(drop1), "--repo", str(repo), "--release", "R1",
        "--maturity", "pre", "--dry-run", "--json",
    ]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["gate_passed"] is True
    assert any(
        w["path"] == "macro1.lef" and "header_missing" in w["warnings"]
        for w in payload["warnings"]
    )
    statuses = {(d["view"], d["corner"]): d["status"] for d in payload["deltas"]}
    assert statuses[("lef", "-")] == "ADDED"
    assert statuses[("nldm", "TT_1p8V_25C")] == "ADDED"
    assert payload["revisions"]["macro1"]["maturity"] == "pre"
    store = GitStore(repo)
    assert store.head_release_id() is None
    assert main([
        "ingest", str(drop1), "--repo", str(repo), "--release", "R1",
        "--maturity", "pre", "--author", "tester", "--json",
    ]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["applied"]["created"] is True
    assert applied["applied"]["tag"] == "release/R1"
    assert store.head_release_id() == "R1"
    drop2 = write_drop(tmp_path / "drop2", {"macro1.lef": "LEF R2\n"})
    assert main([
        "ingest", str(drop2), "--repo", str(repo), "--release", "R2",
        "--author", "tester", "--json",
    ]) == 0
    payload2 = json.loads(capsys.readouterr().out)
    assert payload2["gate_passed"] is True
    assert store.head_release_id() == "R2"
    archive = tmp_path / "archive"
    assert main([
        "export", "--repo", str(repo), "--release", "R2", "--out", str(archive),
    ]) == 0
    capsys.readouterr()
    assert (archive / "macro1" / "lef" / "macro1.lef").read_text(encoding="utf-8") == "LEF R2\n"
    assert (archive / "macro1" / "verilog" / "macro1.v").read_text(encoding="utf-8") == "module macro1; endmodule\n"
    assert (archive / "macro1" / "nldm" / "macro1_TT_1p8V_25C.lib").exists()
    head_before = store.head_commit()
    bad = write_drop(tmp_path / "bad", {"newmacro.lef": "LEF\n"})
    assert main([
        "ingest", str(bad), "--repo", str(repo), "--release", "R3", "--maturity", "rel",
    ]) == 1
    out = capsys.readouterr()
    assert "Gate: FAIL" in out.out
    assert store.head_commit() == head_before
    assert not store.tag_exists("R3")
    assert store.is_clean()


def test_cli_textconv_strips_header(tmp_path, capsys):
    sample = tmp_path / "sample.v"
    sample.write_text(
        "// ==========\n// Create by : n1\n// Version : 100e\n// ==========\nmodule m; endmodule\n",
        encoding="utf-8",
    )
    assert main(["textconv", str(sample)]) == 0
    out = capsys.readouterr().out
    assert "module m; endmodule" in out
    assert "Version : 100e" not in out
