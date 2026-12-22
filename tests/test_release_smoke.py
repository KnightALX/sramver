"""End-to-end release smoke tests for rev3 multi-platform demo, UI cleanliness, and README accuracy."""
from __future__ import annotations

import json
from pathlib import Path

from scripts.make_multiplatform_demo import generate_demo_workspace
from sramver.cli import main as cli_main
from sramver.webapp import create_app, create_workspace_app
from sramver.workspace import build_overview, discover_projects, load_workspace

ROOT = Path(__file__).resolve().parents[1]


def _layout_json(app) -> str:
    enc = (
        app.server.config.get("DASH_JSON_ENCODER")
        or __import__("plotly.utils", fromlist=["PlotlyJSONEncoder"]).PlotlyJSONEncoder
    )
    return json.dumps(app.layout, cls=enc)


def _callback(app, output_part: str):
    matches = [
        entry["callback"].__wrapped__
        for key, entry in app.callback_map.items()
        if output_part in key
    ]
    assert len(matches) == 1, (output_part, list(app.callback_map))
    return matches[0]


def test_make_multiplatform_demo_end_to_end_and_portal_isolation(tmp_path: Path, capsys):
    ws_yaml = generate_demo_workspace(tmp_path / "demo_ws")
    assert ws_yaml.exists()
    capsys.readouterr()

    # 1. CLI scan & overview --json
    assert cli_main(["workspace", "scan", "--workspace", str(ws_yaml), "--json"]) == 0
    scan_data = json.loads(capsys.readouterr().out)
    assert scan_data["total"] == 15
    assert scan_data["uninitialized"] == 1  # P1C/crest

    assert cli_main(["workspace", "overview", "--workspace", str(ws_yaml), "--json"]) == 0
    ov_data = json.loads(capsys.readouterr().out)
    assert ov_data["platform_count"] == 3
    assert set(ov_data["platforms"]) == {"P1A", "P1B", "P1C"}
    assert ov_data["total_projects"] == 15
    assert ov_data["fail_count"] == 2
    assert ov_data["empty_count"] == 1
    assert ov_data["uninitialized_count"] == 1

    # 2. Multi-platform Web portal HTTP 200 + layout contains all 3 platforms & both macro_a links
    app = create_workspace_app(ws_yaml)
    client = app.server.test_client()
    resp = client.get("/")
    assert resp.status_code == 200

    layout_str = _layout_json(app)
    for token in ("P1A", "P1B", "P1C", "platform=P1A&project=macro_a", "platform=P1B&project=macro_a"):
        assert token in layout_str
    # No residual read-only badge pill or legacy hint subtitles
    assert '"read-only"' not in layout_str
    assert "click a release to inspect" not in layout_str
    assert "where each slot in the selected release comes from" not in layout_str

    # 3. Cross-platform isolation on same project/instance/release_id via portal context
    ws = load_workspace(ws_yaml)
    by_key = {(p.platform, p.name): p for p in discover_projects(ws)}
    p_z = by_key[("P1A", "macro_a")]
    p_y = by_key[("P1B", "macro_a")]
    assert p_z.repo_dir != p_y.repo_dir

    # Single-repo mode also cleanly constructed with zero read-only pill or legacy hint
    single_app = create_app(p_z.repo_dir, ws.blob_store)
    single_layout = _layout_json(single_app)
    assert '"read-only"' not in single_layout
    assert "click a release to inspect" not in single_layout
    assert "where each slot in the selected release comes from" not in single_layout


def test_readme_matches_rev3_cli_and_workspace_modes():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    for required in (
        "--workspace",
        "--repo",
        "workspace scan",
        "workspace overview",
        "scripts/make_multiplatform_demo.py",
        "WORKSPACE_GUIDE.md",
        "0.3.0-rev3",
    ):
        assert required in readme, f"Missing {required!r} in README.md"
    for stale in ("python -m sramver.cli", "git_ops.py", "manifest.py", "run_poc.py"):
        assert stale not in readme, f"Stale v1 reference {stale!r} still in README.md"
