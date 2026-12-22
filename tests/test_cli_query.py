import json
from sramver.cli import main
from sramver.store import GitStore
from scripts.openram_fixture import PRIMARY, SECONDARY
from tests._repo_fixture import build_demo_repo

def test_cli_diff_and_provenance_json(tmp_path, capsys):
    env = build_demo_repo(tmp_path)
    capsys.readouterr()
    assert main(["diff", PRIMARY, "--repo", str(env.repo), "--from", "R2", "--to", "R3", "--view", "lef", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["summary"]["changed_slots"] == 1
    assert payload["slots"][0]["slot"] == "lef:-" and payload["slots"][0]["status"] == "CHANGED"
    assert payload["slots"][0]["diffs"][0]["kind"] == "lef"
    assert main(["diff", PRIMARY, "--repo", str(env.repo), "--from", "R1", "--to", "R2", "--json"]) == 0
    p12 = json.loads(capsys.readouterr().out)
    assert p12["summary"]["metadata_only_slots"] == 2
    assert main(["provenance", PRIMARY, "--repo", str(env.repo), "--slot", "lef:-", "--rev", "R2", "--json"]) == 0
    prov = json.loads(capsys.readouterr().out)
    assert [e["op"] for e in prov["timeline"]] == ["add", "metadata_only"]
    assert prov["files"][0]["delivered_tag"] == "release/R2"
    assert prov["files"][0]["semantic_origin_tag"] == "release/R1"
    assert main(["provenance", SECONDARY, "--repo", str(env.repo), "--slot", "nldm:TT_1p8V_25C", "--rev", "R4", "--json"]) == 0
    p2 = json.loads(capsys.readouterr().out)
    assert p2["files"][0]["delivered_release"] == "R1"
    assert main(["diff", PRIMARY, "--repo", str(env.repo), "--from", "R2", "--to", "R3", "--view", "lef"]) == 0
    text = capsys.readouterr().out
    assert "Diff sky130_sram_2kbyte_1rw1r_32x512_8" in text and "CHANGED" in text and "lef" in text
    assert main(["provenance", PRIMARY, "--repo", str(env.repo), "--slot", "lef:-", "--rev", "R2"]) == 0
    ptxt = capsys.readouterr().out
    header_line = next(line for line in ptxt.splitlines() if "header:" in line)
    for field in ("create_by", "date", "tool_name", "version", "build_date", "tag", "parsed"):
        assert f"{field}=" in header_line
    assert "version=100f" in header_line
    assert "parsed=True" in header_line
    assert "delivered_commit=" in ptxt and "delivered_commit=None" not in ptxt
    assert "semantic_origin_commit=" in ptxt and "semantic_origin_commit=None" not in ptxt
    assert "tag=release/R2" in ptxt and "semantic_tag=release/R1" in ptxt

def test_cli_tree_json_and_ascii(tmp_path, capsys):
    env = build_demo_repo(tmp_path, custA=True)
    capsys.readouterr()
    assert main(["tree", "--repo", str(env.repo), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert "custA" in data["branches"]
    assert any(c.get("release_id") == "R3-custA" for c in data["commits"])
    assert main(["tree", "--repo", str(env.repo), "--graph"]) == 0
    text = capsys.readouterr().out
    assert "release/R1" in text and "custA" in text and "gate=PASS" in text

def test_cli_query_errors_return_one(tmp_path, capsys):
    env = build_demo_repo(tmp_path)
    capsys.readouterr()
    assert main(["diff", PRIMARY, "--repo", str(env.repo), "--from", "NOPE", "--to", "R3"]) == 1
    err = capsys.readouterr().err
    assert "error:" in err and "NOPE" in err
    assert main(["provenance", PRIMARY, "--repo", str(env.repo), "--slot", "bad"]) == 1
    assert "error:" in capsys.readouterr().err
