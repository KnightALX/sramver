import asyncio
import hashlib
import subprocess
from pathlib import Path
from textual.widgets import Input, ListView, TabbedContent, TabPane
from scripts.openram_fixture import PRIMARY, SECONDARY
from sramver.tui.app import SramverTUI
from tests._repo_fixture import build_demo_repo


def _run(app, scenario):
    async def wrapper():
        async with app.run_test(size=(160, 45)) as pilot:
            await pilot.pause()
            return await scenario(pilot)
    return asyncio.run(wrapper())


def _git_state(repo):
    head = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    status = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain=v1"],
        capture_output=True, text=True, check=True,
    ).stdout
    return head, status


def _cas_state(blobs):
    return {
        str(p.relative_to(blobs)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted((blobs / "objects").rglob("*"))
        if p.is_file()
    }


def test_tui_layout_navigation_search_filter_help_and_guards(tmp_path):
    env = build_demo_repo(tmp_path, custA=True)
    app = SramverTUI(env.repo, blob_store=env.blobs)

    async def scenario(pilot):
        assert app.mode == "NORMAL"
        assert app.selected_commit is not None
        dag = app.query_one("#release-dag", ListView)
        assert dag.index == 0 and len(dag.children) == len(app.tree_data["commits"])
        tabs = app.query_one("#details-tabs", TabbedContent)
        assert [pane.id for pane in tabs.query(TabPane)] == [
            "tab-overview", "tab-slots", "tab-provenance", "tab-diff", "tab-audit"
        ]
        assert app.query_one("#overlay-backdrop").display is False
        assert app._details["overview"]

        first = app.selected_commit
        await pilot.press("j"); await pilot.pause()
        assert app.selected_commit != first
        await pilot.press("k"); await pilot.pause()
        assert app.selected_commit == first

        # Search by branch/release tag and by instance name.
        await pilot.press("slash"); await pilot.pause()
        assert app.mode == "SEARCH" and app.query_one("#overlay-backdrop").display is True
        app.query_one("#overlay-input", Input).value = "custA"
        await pilot.press("enter"); await pilot.pause()
        assert app.mode == "NORMAL" and app.selected_release_id == "R3-custA"
        assert app.query_one("#overlay-backdrop").display is False

        await pilot.press("slash"); await pilot.pause()
        app.query_one("#overlay-input", Input).value = SECONDARY
        await pilot.press("enter"); await pilot.pause()
        row = app._current_row()
        assert app.mode == "NORMAL"
        assert row is not None and row.get("release_id") is not None
        assert SECONDARY in row["release"]["instances"]

        await pilot.press("slash"); await pilot.pause()
        app.query_one("#overlay-input", Input).value = "no-such-xyz"
        await pilot.press("enter"); await pilot.pause()
        assert app.mode == "SEARCH"
        assert "No match for" in app.overlay_body
        assert app.query_one("#overlay-backdrop").display is True
        await pilot.press("escape"); await pilot.pause()
        assert app.mode == "NORMAL"

        await pilot.press("g"); await pilot.pause()
        app.query_one("#overlay-input", Input).value = "release/R2"
        await pilot.press("enter"); await pilot.pause()
        assert app.mode == "NORMAL" and app.selected_release_id == "R2"

        await pilot.press("p"); await pilot.pause()
        assert app.mode == "PARAM_FILTER"
        app.query_one("#overlay-input", Input).value = "view=nldm corner=TT_1p8V_25C"
        await pilot.press("enter"); await pilot.pause()
        assert app.mode == "NORMAL" and app.param_filter == {"view": "nldm", "corner": "TT_1p8V_25C"}
        await pilot.press("p"); await pilot.pause()
        app.query_one("#overlay-input", Input).value = ""
        await pilot.press("enter"); await pilot.pause()
        assert app.param_filter == {}

        await pilot.press("question_mark"); await pilot.pause()
        assert app.mode == "DETAIL" and app.overlay_title == "Help"
        assert "CONFIRM" in app.overlay_body and "read-only" in app.overlay_body.lower()
        await pilot.press("slash"); await pilot.pause()
        assert app.mode == "DETAIL" and app.overlay_title == "Help"
        await pilot.press("question_mark"); await pilot.pause()
        assert app.mode == "DETAIL" and app.overlay_title == "Help"
        await pilot.press("escape"); await pilot.pause()
        assert app.mode == "NORMAL" and app.query_one("#overlay-backdrop").display is False

        await pilot.press("slash"); await pilot.pause()
        await pilot.press("question_mark"); await pilot.pause()
        assert app.mode == "SEARCH" and app.overlay_title.startswith("Search")
        await pilot.press("escape"); await pilot.pause()
        assert app.mode == "NORMAL"

        await pilot.press("i"); await pilot.pause()
        assert app.mode == "SEARCH" and app.overlay_title == "Select instance"
        app.query_one("#overlay-input", Input).value = "sram_1rw1r_32_256"
        await pilot.press("enter"); await pilot.pause()
        assert app.mode == "NORMAL"
        assert app.current_instance == SECONDARY
        lineage = app.query_one("#instance-lineage", ListView)
        assert len(lineage.children) >= 1
        assert app.select_release("R4") is True
        await pilot.pause()
        assert len(lineage.children) >= 2
    _run(app, scenario)


def test_tui_provenance_diff_full_structures_missing_blob_and_readonly(tmp_path):
    env = build_demo_repo(tmp_path, custA=True)
    git_before = _git_state(env.repo)
    cas_before = _cas_state(env.blobs)
    app = SramverTUI(env.repo, blob_store=env.blobs)

    async def scenario(pilot):
        assert app.current_instance == PRIMARY
        assert app.select_release("R2") is True
        await pilot.pause()
        assert app.select_slot("lef", "-") is True
        await pilot.pause()
        body = app._details["provenance"]
        assert "delivered_release=R2" in body
        assert "delivered_tag=release/R2" in body
        assert "delivered_commit=" in body and "delivered_commit=None" not in body
        assert "semantic_origin_release=R1" in body
        assert "semantic_origin_tag=release/R1" in body
        assert "semantic_origin_commit=" in body and "semantic_origin_commit=None" not in body
        for field in ("create_by", "date", "tool_name", "version", "build_date", "tag", "parsed"):
            assert f"header.{field}=" in body
        assert "header.version=100f" in body
        assert "source_rel_path=" in body and "blob.sha256=" in body

        await pilot.press("r"); await pilot.pause()
        assert app.mode == "DETAIL" and app.provenance_data is not None
        assert [e["op"] for e in app.provenance_data["timeline"]] == ["add", "metadata_only"]
        assert app.overlay_title.startswith("Provenance")
        assert "delivered_release=R2" in app.overlay_body
        assert "semantic_origin_release=R1" in app.overlay_body
        assert "header.version=100f" in app.overlay_body
        await pilot.press("escape"); await pilot.pause()
        assert app.mode == "NORMAL"

        # Metadata-only diff must show both header field sets, not just a summary word.
        await pilot.press("d"); await pilot.pause()
        assert app.mode == "DETAIL" and app.diff_result is not None
        assert app.overlay_title == "Diff R1 -> R2"
        body = app.overlay_body
        assert "metadata_only (header only)" in body
        assert "header_before:" in body and "header_after:" in body
        assert "version: 100e" in body and "version: 100f" in body
        assert "raw_sha256_before=" in body and "raw_sha256_after=" in body
        assert "delivered_release_before=R1" in body and "delivered_release_after=R2" in body
        await pilot.press("escape"); await pilot.pause()

        # Structured diff must show full LEF/NLDM/GDS/text/DB detail and unified diffs.
        assert app.select_release("R3") is True
        await pilot.pause()
        await pilot.press("d"); await pilot.pause()
        assert app.mode == "DETAIL" and app.diff_result is not None
        assert app.overlay_title == "Diff R2 -> R3"
        assert app.diff_result["summary"]["changed_slots"] == 8
        body = app.overlay_body
        assert "changed=8" in body
        assert "LEF:" in body and "obs layer met3" in body
        assert "+ RECT 10.00 10.00 20.00 20.00" in body
        assert "NLDM:" in body and "max_rel_pct=" in body
        assert "GDS:" in body and "total_xor_area_um2=10.0" in body
        assert "layer 71/20" in body
        assert "TEXT view=cdl" in body and "TEXT view=verilog" in body
        assert "W=0.24" in body and "W=0.21" in body
        assert "unified_diff: +" in body and "@@" in body
        assert "DB (opaque binary):" in body
        await pilot.press("escape"); await pilot.pause()

        # Missing blob blocks diff and is visible in diff/audit panes.
        assert app.missing_blobs == []
        slots = app._snapshot_slots()
        assert len(slots) == 8
        victim = slots[("gds", "-")][0].blob.sha256
        assert app.cas.exists(victim)
        (env.blobs / "objects" / victim[:2] / victim).unlink()
        assert app.select_release("R3") is True
        await pilot.pause()
        assert app.missing_blobs == [victim]
        assert "Diff blocked: missing blob" in app._details["diff"]
        audit = app._details["audit"]
        audit_text = getattr(audit, "plain", str(audit))
        assert "MISSING" in audit_text and victim in audit_text
        await pilot.press("d"); await pilot.pause()
        assert app.mode == "DETAIL" and app.overlay_title == "Diff blocked"
        assert "missing" in app.overlay_body.lower() and victim in app.overlay_body
        assert app.diff_result is None
        await pilot.press("escape"); await pilot.pause()
        return victim
    victim = _run(app, scenario)
    assert _git_state(env.repo) == git_before
    expected_cas = dict(cas_before)
    expected_cas.pop(str((env.blobs / "objects" / victim[:2] / victim).relative_to(env.blobs)))
    assert _cas_state(env.blobs) == expected_cas


def test_tui_base_pin_confirm_untagged_commit_and_value_error(tmp_path, monkeypatch):
    env = build_demo_repo(tmp_path, custA=True)
    subprocess.run(
        ["git", "-C", str(env.repo), "-c", "user.name=test", "-c", "user.email=t@example.com",
         "commit", "--allow-empty", "-m", "wip untagged"],
        capture_output=True, text=True, check=True,
    )
    git_before = _git_state(env.repo)
    cas_before = _cas_state(env.blobs)
    app = SramverTUI(env.repo, blob_store=env.blobs)
    import sramver.tui.app as app_module

    async def scenario(pilot):
        untagged = [i for i, row in enumerate(app.commits) if row.get("release_id") is None]
        assert untagged
        app.select_commit(untagged[0])
        await pilot.pause()
        assert app.selected_release_id is None
        await pilot.press("b"); await pilot.pause()
        assert app.mode == "DETAIL" and app.overlay_title == "Base unavailable"
        assert app.base_commit is None
        await pilot.press("escape"); await pilot.pause()

        assert app.select_release("R1") is True
        await pilot.pause()
        await pilot.press("b"); await pilot.pause()
        assert app.mode == "NORMAL"
        assert app.base_release_id == "R1" and app.base_commit == app.selected_commit
        assert "Pinned base commit:" in app._details["diff"]

        assert app.select_release("R3") is True
        await pilot.pause()
        await pilot.press("d"); await pilot.pause()
        assert app.overlay_title == "Diff R1 -> R3"
        assert app.diff_result is not None and app.diff_result["from"]["release_id"] == "R1"
        await pilot.press("escape"); await pilot.pause()

        await pilot.press("c"); await pilot.pause()
        assert app.mode == "CONFIRM" and app.overlay_title == "Clear pinned base"
        assert "y" in app.overlay_body
        await pilot.press("escape"); await pilot.pause()
        assert app.mode == "NORMAL" and app.base_release_id == "R1"

        await pilot.press("c"); await pilot.pause()
        assert app.mode == "CONFIRM"
        await pilot.press("y"); await pilot.pause()
        assert app.mode == "NORMAL"
        assert app.base_commit is None and app.base_release_id is None
        assert app.diff_result is None
        assert app.query_one("#overlay-backdrop").display is False

        await pilot.press("c"); await pilot.pause()
        assert app.mode == "DETAIL" and app.overlay_title == "No pinned base"
        await pilot.press("escape"); await pilot.pause()

        def boom(*args, **kwargs):
            raise ValueError("boom from diff")
        monkeypatch.setattr(app_module, "diff_instance", boom)
        assert app.select_release("R3") is True
        await pilot.pause()
        await pilot.press("d"); await pilot.pause()
        assert app.mode == "DETAIL" and app.overlay_title == "Diff error"
        assert "boom from diff" in app.overlay_body
        assert app.diff_result is None
        await pilot.press("escape"); await pilot.pause()
    _run(app, scenario)
    assert _git_state(env.repo) == git_before
    assert _cas_state(env.blobs) == cas_before
