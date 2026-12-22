"""Tests verifying high-SNR streamlined GUI & TUI behavior."""
from __future__ import annotations

import asyncio
from pathlib import Path
from dash import html

from sramver.tui import pretty
from sramver.tui.app import SramverTUI
from sramver.webapp import (
    _diff_cards,
    _render_overview_kpis,
    _render_overview_table,
    query_diff,
    query_provenance,
    query_provenance_matrix,
    render_provenance,
    render_provenance_matrix,
)
from tests._repo_fixture import PRIMARY, build_demo_repo


def _walk(node):
    if node is None:
        return
    yield node
    children = getattr(node, "children", None)
    if isinstance(children, (list, tuple)):
        for c in children:
            yield from _walk(c)
    elif children is not None:
        yield from _walk(children)


def test_gui_overview_table_slim_5_columns_and_4_kpis():
    ov = {
        "total_projects": 2,
        "pass_count": 1,
        "attention_count": 1,
        "projects": [
            {
                "platform": "P1A",
                "project": "macro_a",
                "key": "P1A/macro_a",
                "status": "ok",
                "gate_passed": True,
                "latest_release": "20261201",
                "latest_maturity": "rel",
                "changed_instances": 1,
                "changed_slots": 15,
                "latest_date": "2026-12-22",
                "pending_drops": 2,
            },
            {
                "platform": "P1C",
                "project": "ember",
                "key": "P1C/ember",
                "status": "gate_fail",
                "gate_passed": False,
                "latest_release": "20261208",
                "latest_maturity": "rel",
                "changed_instances": 1,
                "changed_slots": 3,
                "latest_date": "2026-12-22",
                "pending_drops": 0,
            },
        ],
    }
    kpis = _render_overview_kpis(ov)
    assert len(kpis.children) == 4
    tbl = _render_overview_table(ov["projects"])
    ths = [n.children for n in _walk(tbl) if isinstance(n, html.Th)]
    assert ths == ["Project", "Latest", "Gate", "Changes", "Updated"]


def test_gui_diff_collapses_non_first_cards_and_slot_provenance_collapsed(tmp_path: Path):
    env = build_demo_repo(tmp_path, custA=True)
    # Diff with multiple changed slots (R1 -> R4 on PRIMARY has lef + nldm)
    res = query_diff(env.repo, env.blobs, PRIMARY, "R1", "R4")
    cards = _diff_cards(res)
    # Collect top-level slot <details> cards (excluding Slot aggregate & raw json)
    slot_details = [
        c for c in cards.children
        if isinstance(c, html.Details) and getattr(c, "open", None) is not None
    ]
    assert len(slot_details) >= 1
    assert slot_details[0].open is True
    for later in slot_details[1:]:
        assert later.open is False

    # Slot provenance defaults to collapsed <details>
    prov = render_provenance(query_provenance(env.repo, PRIMARY, "lef:-", "R2"))
    details = [n for n in _walk(prov) if isinstance(n, html.Details)]
    assert details and details[0].open is False

    # Provenance matrix collapses unchanged views when changed views exist
    mat = render_provenance_matrix({
        "instance": PRIMARY,
        "release_id": "R3",
        "rows": [
            {"view": "lef", "corner": "-", "slot": "lef:-", "status": "MODIFIED",
             "delivered_release": "R3", "semantic_origin_release": "R3", "header_date": "2026-12-22"},
            {"view": "gds", "corner": "-", "slot": "gds:-", "status": "INHERITED",
             "delivered_release": "R1", "semantic_origin_release": "R1", "header_date": "2026-12-01"},
            {"view": "cdl", "corner": "-", "slot": "cdl:-", "status": "INHERITED",
             "delivered_release": "R1", "semantic_origin_release": "R1", "header_date": "2026-12-01"},
        ],
    })
    mat_details = [n for n in _walk(mat) if isinstance(n, html.Details)]
    assert any("2 unchanged views" in str(d.children[0].children) for d in mat_details)


def test_tui_slim_provenance_and_diff_toggles(tmp_path: Path):
    env = build_demo_repo(tmp_path, custA=True)
    rows = [
        {
            "view": "lef",
            "corner": "-",
            "slot": "lef:-",
            "status": "MODIFIED",
            "delivered_release": "R3",
            "semantic_origin_release": "R3",
            "compiler_version": "100f",
            "header_date": "2026-12-22",
        },
        {
            "view": "gds",
            "corner": "-",
            "slot": "gds:-",
            "status": "INHERITED",
            "delivered_release": "R1",
            "semantic_origin_release": "R1",
            "compiler_version": "100e",
            "header_date": "2026-12-01",
        },
    ]
    slim_text = pretty.provenance_matrix(rows, hide_unchanged=True, compact=True).plain
    assert "lef" in slim_text
    assert "+ 1 unchanged (gds)" in slim_text
    assert "Ver" not in slim_text

    app = SramverTUI(env.repo, blob_store=env.blobs)

    async def scenario():
        async with app.run_test(size=(120, 40)) as pilot:
            await pilot.pause()
            assert app.show_unchanged is False
            assert app.show_meta is False
            await pilot.press("u")
            await pilot.pause()
            assert app.show_unchanged is True
            await pilot.press("m")
            await pilot.pause()
            assert app.show_meta is True

    asyncio.run(scenario())
