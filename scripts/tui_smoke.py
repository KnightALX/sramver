"""Headless smoke test for the sramver Textual TUI (Git tree + Provenance + Diff + Audit)."""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from sramver.tui import SramverTUI
from textual.widgets import DataTable, ListView, Static, TabbedContent

MACRO = "sky130_sram_2kbyte_1rw1r_32x512_8"


async def main() -> None:
    app = SramverTUI(ROOT / "demo_repo", MACRO)
    async with app.run_test(size=(150, 42)) as pilot:
        await pilot.pause()
        lv = app.query_one("#dag-list", ListView)
        tbl = app.query_one("#prov-table", DataTable)
        print("tree_nodes:", len(lv.children))
        print("tree_rows:")
        for n in app.nodes:
            print("  ", n["rail"].plain, "|", n["release"], "|", n["branch"], "|", n["maturity"], "|", n["change_short"])
        print("prov_rows:", tbl.row_count)
        print("prov_row0:", tbl.get_row_at(0))
        out_dir = ROOT / "demo_screenshots"
        out_dir.mkdir(exist_ok=True)
        svg = app.export_screenshot()
        (out_dir / "tui_provenance.svg").write_text(svg, encoding="utf-8")
        print("screenshot_provenance_svg_bytes:", len(svg))
        await pilot.press("2")
        await pilot.pause()
        print("active_after_2:", app.query_one("#tabs", TabbedContent).active)
        await pilot.press("b")
        await pilot.pause()
        print("pinned_base:", app.pinned_base_release)
        diff_banner = app.query_one("#diff-banner", Static).render()
        print("diff_banner:", str(diff_banner).replace("\n", " | ")[:200])
        await pilot.press("3")
        await pilot.pause()
        print("active_after_3:", app.query_one("#tabs", TabbedContent).active)
        audit_render = app.query_one("#audit-view", Static).render()
        print("audit_render_type:", type(audit_render).__name__)
        audit_plain = getattr(audit_render, "plain", None)
        print("audit_head:", (audit_plain if audit_plain is not None else repr(audit_render))[:220].replace("\n", " | "))
        await pilot.press("1")
        await pilot.pause()
        await pilot.press("2")
        await pilot.pause()
        await pilot.press("j")
        await pilot.pause()
        print("selected_after_j:", lv.index, app.nodes[lv.index]["release"])
        banner2 = app.query_one("#diff-banner", Static).render()
        detail2 = app.query_one("#diff-detail-view", Static).render()
        print("diff_banner_after_j:", getattr(banner2, "plain", repr(banner2))[:200])
        print("diff_detail_head:", getattr(detail2, "plain", repr(detail2))[:260].replace("\n", " | "))
        svg_diff = app.export_screenshot()
        (out_dir / "tui_diff.svg").write_text(svg_diff, encoding="utf-8")
        print("screenshot_diff_svg_bytes:", len(svg_diff))
        await pilot.press("3")
        await pilot.pause()
        svg_audit = app.export_screenshot()
        (out_dir / "tui_audit.svg").write_text(svg_audit, encoding="utf-8")
        print("screenshot_audit_svg_bytes:", len(svg_audit))


if __name__ == "__main__":
    asyncio.run(main())
