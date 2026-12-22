import hashlib
import json
import subprocess
from pathlib import Path
from scripts.openram_fixture import PRIMARY, SECONDARY
from sramver.store import GitStore
from sramver.tree import build_tree
from sramver.webapp import (
    build_parser,
    build_release_figure,
    create_app,
    query_diff,
    query_instance_slots,
    query_provenance,
    query_release_overview,
    render_provenance,
    render_release_overview,
    _diff_cards,
)
from tests._repo_fixture import build_demo_repo


def _component_text(node):
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if isinstance(node, (int, float, bool)):
        return str(node)
    if isinstance(node, (list, tuple)):
        return "\n".join(_component_text(x) for x in node)
    if isinstance(node, dict):
        parts = []
        for key, value in node.items():
            if key in ("children", "label", "value", "placeholder"):
                parts.append(_component_text(value))
        return "\n".join(parts)
    children = getattr(node, "children", None)
    if children is not None:
        return _component_text(children)
    return str(node)


def _callback(app, key_part):
    matches = [
        entry["callback"].__wrapped__
        for key, entry in app.callback_map.items()
        if key_part in key
    ]
    assert len(matches) == 1, (key_part, list(app.callback_map))
    return matches[0]


def _repo_snapshot(env):
    head = subprocess.run(
        ["git", "-C", str(env.repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    status = subprocess.run(
        ["git", "-C", str(env.repo), "status", "--porcelain=v1"],
        capture_output=True, text=True, check=True,
    ).stdout
    objects = sorted(
        (
            str(p.relative_to(env.blobs)),
            hashlib.sha256(p.read_bytes()).hexdigest(),
        )
        for p in (env.blobs / "objects").rglob("*")
        if p.is_file()
    )
    return head, status, objects


def test_release_figure_has_branches_release_nodes_and_edges(tmp_path):
    env = build_demo_repo(tmp_path, custA=True)
    tree = build_tree(GitStore(env.repo))
    fig = build_release_figure(tree)
    assert len(fig.data) == 2
    edges, nodes = fig.data
    assert any(x is None for x in edges.x)
    text = [str(t) for t in nodes.text]
    assert any("R3-custA" in t and "custA" in t for t in text)
    assert any("release/R3-custA" in str(t) for t in nodes.hovertext)
    assert "diamond" in set(
        nodes.marker.symbol if isinstance(nodes.marker.symbol, tuple) else [nodes.marker.symbol]
    )
    assert len([t for t in text if "release/" in t or "R1" in t or "R2" in t or "R3" in t or "R4" in t]) >= 5


def test_webapp_read_only_queries_wiring_and_callbacks(tmp_path):
    env = build_demo_repo(tmp_path, custA=True)
    before = _repo_snapshot(env)
    untouched_blobs = tmp_path / "unused-cas"
    app = create_app(env.repo, env.blobs)
    assert not untouched_blobs.exists()
    create_app(env.repo, untouched_blobs)
    assert not untouched_blobs.exists()

    layout_text = json.dumps(
        app.layout,
        cls=app.server.config.get("DASH_JSON_ENCODER")
        or __import__("plotly.utils", fromlist=["PlotlyJSONEncoder"]).PlotlyJSONEncoder,
    )
    assert "Upload" not in layout_text and "Button" not in layout_text
    assert "dcc.Store" not in layout_text
    for component_id in ("release-dag", "diff-corner", "prov-slot", "prov-output", "diff-output"):
        assert component_id in layout_text

    outputs = {key: str(val.get("output", "")) for key, val in app.callback_map.items()}
    expected_outputs = {
        "release-overview.children",
        "instance-lineage.children",
        "diff-output.children",
        "prov-output.children",
    }
    assert expected_outputs <= set(outputs)
    assert any("diff-corner.options" in out and "diff-corner.value" in out for out in outputs.values())
    assert any("prov-slot.options" in out and "prov-slot.value" in out for out in outputs.values())
    for out in outputs.values():
        assert any(token in out for token in (".children", ".options", ".value", ".figure"))

    def inputs_for(output_part):
        matches = [
            entry
            for key, entry in app.callback_map.items()
            if output_part in key
        ]
        assert len(matches) == 1
        entry = matches[0]
        raw_inputs = entry.get("inputs") or []
        return {
            item.get("id") if isinstance(item, dict) else getattr(item, "id", None)
            for item in raw_inputs
        }

    assert {"release-select", "instance-select"} <= inputs_for("diff-corner.options")
    assert {"release-select", "instance-select"} <= inputs_for("prov-slot.options")
    assert {"release-select", "instance-select", "prov-slot"} <= inputs_for("prov-output.children")
    assert {"diff-from", "diff-to", "diff-view", "instance-select", "diff-corner"} <= inputs_for("diff-output.children")

    # Pure query functions.
    info = query_release_overview(env.repo, "R2")
    assert info["gate_passed"] is True and info["changed"] == 1 and info["slots"] == 2
    rendered = _component_text(render_release_overview(info))
    assert "R2" in rendered and "PASS" in rendered
    res = query_diff(env.repo, env.blobs, PRIMARY, "R2", "R3", view="lef")
    assert res["summary"]["changed_slots"] == 1
    cards_text = _component_text(_diff_cards(res))
    assert "Slot aggregate" in cards_text and "lef" in cards_text
    assert "changed_cells" not in cards_text
    slots = query_instance_slots(env.repo, PRIMARY, "R2")
    assert "lef:-" in slots
    prov_info = query_provenance(env.repo, PRIMARY, "lef:-", "R2")
    prov_text = _component_text(render_provenance(prov_info))
    assert "metadata_only" in prov_text and "version" in prov_text and "100f" in prov_text

    # Invoke the exact callback functions (wrapped callbacks require a Flask context).
    overview = _callback(app, "release-overview.children")("R3")
    assert "R3" in _component_text(overview) and "PASS" in _component_text(overview)
    lineage = _callback(app, "instance-lineage.children")("R3", PRIMARY)
    lineage_text = _component_text(lineage)
    assert "R1" in lineage_text or "pre" in lineage_text or "R3" in lineage_text

    corner_fn = _callback(app, "diff-corner.options")
    corner_options, corner_value = corner_fn("R3", SECONDARY)
    corner_values = [opt["value"] if isinstance(opt, dict) else getattr(opt, "value", None) for opt in corner_options]
    assert "all" in corner_values and "SS_1p8V_25C" in corner_values
    assert corner_value == "all"
    fallback_options, fallback_value = corner_fn("R2", "no-such-instance")
    assert fallback_options == [{"label": "all", "value": "all"}] and fallback_value == "all"

    slot_fn = _callback(app, "prov-slot.options")
    slot_options, slot_value = slot_fn("R2", PRIMARY)
    slot_values = [opt["value"] if isinstance(opt, dict) else getattr(opt, "value", None) for opt in slot_options]
    assert "lef:-" in slot_values and slot_value == slot_values[0]

    diff_fn = _callback(app, "diff-output.children")
    lef_text = _component_text(diff_fn("R2", "R3", "lef", PRIMARY, "all"))
    assert "OBS" in lef_text and "unified_diff" in lef_text and "10.00 10.00 20.00 20.00" in lef_text
    meta_text = _component_text(diff_fn("R1", "R2", "lef", PRIMARY, "all"))
    assert "metadata_only" in meta_text and "100e" in meta_text and "100f" in meta_text
    filtered = _component_text(diff_fn("R1", "R4", "nldm", SECONDARY, "SS_1p8V_25C"))
    assert "SS_1p8V_25C" in filtered and "NLDM" in filtered
    filtered_out = _component_text(diff_fn("R1", "R4", "nldm", SECONDARY, "TT_1p8V_25C"))
    assert "No differences." in filtered_out

    prov_fn = _callback(app, "prov-output.children")
    prov_cb_text = _component_text(prov_fn("R2", PRIMARY, "lef:-"))
    assert "metadata_only" in prov_cb_text and "100f" in prov_cb_text and "release/R1" in prov_cb_text
    err_text = _component_text(prov_fn("R2", PRIMARY, "bad-slot"))
    assert err_text.startswith("error:")

    after = _repo_snapshot(env)
    assert before == after

    parser = build_parser()
    args = parser.parse_args(["--repo", str(env.repo), "--port", "8060"])
    assert args.port == 8060 and args.host == "127.0.0.1"


def test_webapp_missing_blob_returns_error(tmp_path):
    from sramver.index import resolve_instance_state
    from sramver.store import GitStore
    env = build_demo_repo(tmp_path)
    app = create_app(env.repo, env.blobs)
    state = resolve_instance_state(GitStore(env.repo), PRIMARY, "R3")
    victim = state.slots[("lef", "-")][0].blob.sha256
    (env.blobs / "objects" / victim[:2] / victim).unlink()
    diff_fn = _callback(app, "diff-output.children")
    text = _component_text(diff_fn("R2", "R3", "lef", PRIMARY, "all"))
    assert text.startswith("error:")
    assert "corrupt" in text.lower() or "missing" in text.lower() or victim in text
