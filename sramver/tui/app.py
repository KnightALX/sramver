"""Read-only Textual TUI for sramver v2 release tree, diff, provenance and audit."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import (
    Footer,
    Header,
    Input,
    ListItem,
    ListView,
    Static,
    TabbedContent,
    TabPane,
)

from ..blobstore import BlobStoreError, DirectoryCasStore
from ..index import (
    SnapshotError,
    diff_instance,
    loader_for,
    provenance,
    resolve_snapshot,
    resolve_instance_state,
)
from ..store import GitStore, GitStoreError
from ..tree import build_instance_lineage, build_tree
from . import pretty
from .pretty import OP_STATUS

LANE_COLORS = [
    "#38bdf8",
    "#f59e0b",
    "#a78bfa",
    "#34d399",
    "#f472b6",
    "#facc15",
]


class SramverTUI(App):
    """Three-pane read-only TUI over the sramver v2 query layer."""

    CSS = """
    Screen {
        layout: vertical;
        background: #0b1220;
    }
    #topbar {
        height: 1;
        padding: 0 1;
        background: #0f172a;
    }
    #body {
        height: 1fr;
    }
    #left {
        width: 34%;
        layout: vertical;
        background: #0b1220;
        border-right: solid #1e293b;
    }
    #dag-pane {
        height: 1fr;
    }
    #lineage-pane {
        height: auto;
        max-height: 40%;
        border-top: solid #1e293b;
    }
    #right {
        width: 66%;
        background: #0b1220;
    }
    #details-tabs {
        height: 1fr;
    }
    TabbedContent ContentSwitcher {
        padding: 1 2;
    }
    Tabs {
        background: #0b1220;
    }
    .pane-title {
        text-style: bold;
        color: #94a3b8;
        padding: 1 1 0 1;
    }
    #release-dag, #instance-lineage {
        height: 1fr;
        background: #0b1220;
        padding: 0 1;
    }
    #instance-lineage {
        height: auto;
    }
    ListView > ListItem {
        background: #0b1220;
        padding: 0 1;
    }
    ListView > ListItem.-highlight {
        background: #172554;
    }
    ListView:focus > ListItem.-highlight {
        background: #1e3a8a;
    }
    #overlay-backdrop {
        display: none;
        layer: overlay;
        width: 100%;
        height: 100%;
        background: #020617 70%;
        align: center middle;
    }
    #overlay {
        width: 84%;
        height: 76%;
        background: #0f172a;
        border: round #334155;
        padding: 1 2;
    }
    #overlay-title {
        text-style: bold;
        color: #f8fafc;
        padding: 0 0 1 0;
    }
    #overlay-body {
        padding: 0;
    }
    Footer {
        background: #0f172a;
    }
    """

    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("question_mark", "help", "Help"),
        Binding("slash", "search", "Search"),
        Binding("p", "param_filter", "Filter"),
        Binding("g", "goto", "Goto"),
        Binding("i", "instance_picker", "Instance"),
        Binding("b", "set_base", "Base"),
        Binding("c", "clear_base", "Clear base", show=False),
        Binding("1", "show_tab('tab-provenance')", "Provenance"),
        Binding("2", "show_tab('tab-diff')", "Diff"),
        Binding("3", "show_tab('tab-audit')", "Audit"),
        Binding("4", "show_tab('tab-overview')", "Overview", show=False),
        Binding("5", "show_tab('tab-slots')", "Slots", show=False),
        Binding("right_square_bracket", "slot_next", "Next slot", show=False),
        Binding("left_square_bracket", "slot_prev", "Prev slot", show=False),
        Binding("y", "confirm", "Confirm", show=False),
        Binding("u", "toggle_unchanged", "Unchanged"),
        Binding("m", "toggle_meta", "Details"),
        Binding("d", "diff", "Diff", show=False),
        Binding("r", "provenance", "Prov", show=False),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
        Binding("escape", "cancel_or_close", "Esc"),
        Binding("tab", "focus_next", "Focus", show=False),
    ]

    HELP_TEXT = (
        "Navigation\n"
        "  j / k or arrow keys   move commit selection\n"
        "  Tab                   cycle focus\n"
        "  /                     search releases / tags / instances / commits\n"
        "  g                     goto exact release / tag / commit\n"
        "  p                     parametric filter: view=... corner=... release=...\n"
        "  i                     instance picker\n"
        "  b                     pin current release as diff base\n"
        "  c then y              clear pinned base (CONFIRM mode; Esc cancels)\n"
        "  d                     diff selected release against parent/pinned base\n"
        "  r                     provenance for selected slot\n"
        "  ?                     this help\n"
        "  q                     quit\n"
        "  Esc                   close overlay / cancel\n\n"
        "Modes: NORMAL / SEARCH / PARAM_FILTER / DETAIL / CONFIRM.\n"
        "This TUI is read-only: it never writes Git or modifies deliverables;\n"
        "CONFIRM is only used for local view state (clearing a pinned base)."
    )

    def __init__(
        self,
        repo: Path | str,
        blob_store: Path | str | None = None,
        instance: Optional[str] = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(**kwargs)
        self.repo = Path(repo).resolve()
        self.store = GitStore(self.repo)
        cas_path = (
            blob_store
            or os.environ.get("SRAMVER_BLOB_STORE")
            or self.store.read_local_config().get("blob_store")
        )
        self.cas = DirectoryCasStore(cas_path) if cas_path else None
        self.instance_hint = instance
        self.tree_data = build_tree(self.store)
        self.commits = self.tree_data.get("commits", [])
        instances = self.tree_data.get("instances", [])
        self.mode = "NORMAL"
        self.selected_commit: Optional[str] = None
        self.selected_release_id: Optional[str] = None
        self.selected_slot: Optional[str] = None
        self.show_unchanged: bool = False
        self.show_meta: bool = False
        self.selected_revision_id: Optional[str] = None
        self.current_instance: Optional[str] = instance or (
            instances[0] if instances else None
        )
        self.base_commit: Optional[str] = None
        self.base_release_id: Optional[str] = None
        self.param_filter: dict[str, str] = {}
        self.overlay_title = ""
        self.overlay_body = ""
        self.missing_blobs: list[str] = []
        self.provenance_data: Optional[dict[str, Any]] = None
        self.diff_result: Optional[dict[str, Any]] = None
        self._overlay_purpose: Optional[str] = None
        self._ui_ready = False
        self._selected_slot_records: dict[str, list[Any]] = {}
        self._details: dict[str, Any] = {}

    def compose(self) -> ComposeResult:
        yield Static("", id="topbar", markup=False)
        with Horizontal(id="body"):
            with Vertical(id="left"):
                with Vertical(id="dag-pane"):
                    yield Static("Git Tree", classes="pane-title")
                    yield ListView(id="release-dag")
                with Vertical(id="lineage-pane"):
                    yield Static("Instance Lineage", id="lineage-title", classes="pane-title")
                    yield ListView(id="instance-lineage")
            with Vertical(id="right"):
                with TabbedContent(id="details-tabs"):
                    with TabPane("Overview", id="tab-overview"):
                        yield Static("", id="overview-body", markup=False)
                    with TabPane("Slots", id="tab-slots"):
                        yield Static("", id="slots-body", markup=False)
                    with TabPane("Provenance", id="tab-provenance"):
                        yield Static("", id="provenance-body", markup=False)
                    with TabPane("Diff", id="tab-diff"):
                        yield Static("", id="diff-body", markup=False)
                    with TabPane("Audit", id="tab-audit"):
                        yield Static("", id="audit-body", markup=False)
        with Container(id="overlay-backdrop"):
            with VerticalScroll(id="overlay"):
                yield Static("", id="overlay-title", markup=False)
                yield Input(id="overlay-input")
                yield Static("", id="overlay-body", markup=False)
        yield Footer()

    async def on_mount(self) -> None:
        await self._populate_dag()
        self._ui_ready = True
        if self.commits:
            self.select_commit(0)
        else:
            self.refresh_lineage()
            self.refresh_details()
        self.query_one("#release-dag", ListView).focus()
        self.refresh_details()

    async def _populate_dag(self) -> None:
        lv = self.query_one("#release-dag", ListView)
        lv.clear()
        items: list[ListItem] = []
        rail_width = max((len(str(r.get("rail", ""))) for r in self.commits), default=1)
        for row in self.commits:
            text = pretty.dag_item(
                row,
                rail_width,
                self.current_instance,
                is_base=bool(self.base_commit) and row.get("hash") == self.base_commit,
            )
            items.append(ListItem(Static(text, markup=False)))
        if items:
            await lv.extend(items)
        lv.index = 0

    async def _redraw_dag(self) -> None:
        try:
            lv = self.query_one("#release-dag", ListView)
            idx = lv.index
            rail_width = max((len(str(r.get("rail", ""))) for r in self.commits), default=1)
            for row, item in zip(self.commits, lv.children):
                static = item.query_one(Static)
                static.update(
                    pretty.dag_item(
                        row,
                        rail_width,
                        self.current_instance,
                        is_base=bool(self.base_commit) and row.get("hash") == self.base_commit,
                    )
                )
            lv.index = idx
        except Exception:
            pass

    def _current_row(self) -> Optional[dict[str, Any]]:
        for row in self.commits:
            if row.get("hash") == self.selected_commit:
                return row
        return None

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        if not self._ui_ready:
            return
        if event.list_view.id != "release-dag":
            return
        idx = event.list_view.index
        if idx is None or idx < 0 or idx >= len(self.commits):
            return
        if self.commits[idx]["hash"] == self.selected_commit:
            return
        self.select_commit(idx)

    def select_commit(self, index: int) -> None:
        if index < 0 or index >= len(self.commits):
            return
        row = self.commits[index]
        self.selected_commit = row["hash"]
        release = row.get("release")
        self.selected_release_id = row.get("release_id")
        self.selected_slot = None
        self.selected_revision_id = None
        if release:
            instances = release.get("instances", {}) or {}
            if self.current_instance is None and instances:
                self.current_instance = sorted(instances)[0]
            if self.current_instance in instances:
                info = instances[self.current_instance]
                if isinstance(info, dict):
                    self.selected_revision_id = info.get("revision_id")
                else:
                    self.selected_revision_id = info
        self.refresh_lineage()
        self.refresh_details()

    def select_release(self, release_id: str) -> bool:
        for idx, row in enumerate(self.commits):
            if row.get("release_id") == release_id:
                try:
                    lv = self.query_one("#release-dag", ListView)
                    lv.index = idx
                except Exception:
                    pass
                self.select_commit(idx)
                return True
        return False

    def select_slot(self, view: str, corner: str) -> bool:
        if not self.current_instance or not self.selected_commit:
            return False
        slots = self._snapshot_slots()
        key = (view, corner)
        if key not in slots:
            return False
        self.selected_slot = f"{view}:{corner}"
        self.refresh_details()
        return True

    def refresh_lineage(self) -> None:
        if not self._ui_ready:
            return
        try:
            lv = self.query_one("#instance-lineage", ListView)
        except Exception:
            return
        lv.clear()
        items: list[ListItem] = []
        if (
            self.selected_release_id
            and self.selected_revision_id
            and self.current_instance
        ):
            try:
                rows = build_instance_lineage(
                    self.store,
                    self.current_instance,
                    self.selected_revision_id,
                    commit=self.selected_commit or "HEAD",
                )
            except (GitStoreError, ValueError, KeyError) as exc:
                rows = []
                items.append(
                    ListItem(Static(Text(f"lineage error: {exc}"), markup=False))
                )
            for i, r in enumerate(rows):
                text = pretty.lineage_item(r, is_current=(i == len(rows) - 1))
                items.append(ListItem(Static(text, markup=False)))
            try:
                self.query_one("#lineage-title", Static).update(
                    Text.assemble(("Instance Lineage  ", "bold #94a3b8"), (str(self.current_instance), "#64748b"))
                )
            except Exception:
                pass
        else:
            items.append(
                ListItem(Static(Text("(no release selected)"), markup=False))
            )
        if items:
            lv.extend(items)

    def _snapshot_slots(self) -> dict[tuple[str, str], list[Any]]:
        if (
            not self.selected_revision_id
            or not self.current_instance
            or not self.selected_commit
        ):
            return {}
        try:
            return resolve_snapshot(
                loader_for(self.store, self.selected_commit),
                self.current_instance,
                self.selected_revision_id,
            )
        except (SnapshotError, GitStoreError, ValueError, KeyError):
            return {}

    def _filter_slots(
        self, slots: dict[tuple[str, str], list[Any]]
    ) -> dict[tuple[str, str], list[Any]]:
        flt = self.param_filter or {}
        if not flt:
            return dict(slots)
        release_flt = flt.get("release")
        if release_flt and self.selected_release_id != release_flt:
            return {}
        view_flt = flt.get("view")
        corner_flt = flt.get("corner")
        result: dict[tuple[str, str], list[Any]] = {}
        for key, records in slots.items():
            view, corner = key
            if view_flt and view != view_flt:
                continue
            if corner_flt and corner != corner_flt:
                continue
            result[key] = records
        return result

    def _missing_from_slots(
        self, slots: dict[tuple[str, str], list[Any]]
    ) -> list[str]:
        if self.cas is None:
            return []
        missing: list[str] = []
        for records in slots.values():
            for rec in records:
                sha = rec.blob.sha256
                if not self.cas.exists(sha) and sha not in missing:
                    missing.append(sha)
        return missing

    def refresh_details(self) -> None:
        try:
            slots = self._snapshot_slots()
        except Exception:
            slots = {}
        self.missing_blobs = self._missing_from_slots(slots)
        if slots:
            if self.selected_slot not in {
                f"{view}:{corner}" for view, corner in slots
            }:
                view, corner = sorted(slots)[0]
                self.selected_slot = f"{view}:{corner}"
        else:
            self.selected_slot = None
        if self.selected_slot and self.selected_slot in {
            f"{view}:{corner}" for view, corner in slots
        }:
            view, corner = self.selected_slot.split(":", 1)
            self._selected_slot_records = {
                self.selected_slot: slots.get((view, corner), [])
            }
        else:
            self._selected_slot_records = {}

        overview = self._render_overview(slots)
        slots_text = self._render_slots(slots)
        prov_text = self._render_provenance_panel()
        diff_text = self._render_diff_panel()
        audit_text = self._render_audit(slots)
        self._details = {
            "overview": overview,
            "slots": slots_text,
            "provenance": prov_text,
            "diff": diff_text,
            "audit": audit_text,
        }
        try:
            row = self._current_row()
            self.query_one("#overview-body", Static).update(
                pretty.overview_view(
                    row,
                    self.current_instance,
                    self.selected_revision_id,
                    len(slots),
                    self.base_release_id,
                    self.param_filter,
                )
            )
            self.query_one("#slots-body", Static).update(
                pretty.slots_view(self._filter_slots(slots), self.selected_slot, self.param_filter)
                if (row and row.get("release"))
                else Text("(no release selected)", style="#64748b")
            )
            self.query_one("#provenance-body", Static).update(self._pretty_provenance(slots))
            self.query_one("#diff-body", Static).update(self._pretty_diff())
            self.query_one("#audit-body", Static).update(self._pretty_audit(slots))
            self._update_topbar()
        except Exception:
            pass

    # ---- presentation-only renderers (do not change _details / overlay_body) ----

    def _update_topbar(self) -> None:
        try:
            bar = self.query_one("#topbar", Static)
        except Exception:
            return
        t = Text()
        t.append("sramver", style="bold #38bdf8")
        t.append("  ·  ", style="#334155")
        t.append(str(self.current_instance or "-"), style="bold #f8fafc")
        if self.selected_release_id:
            t.append("  ·  ", style="#334155")
            t.append(str(self.selected_release_id), style="#94a3b8")
        releases = len(self.tree_data.get("releases", []) or [])
        branches = len(self.tree_data.get("branches", []) or [])
        right = f"{releases} releases · {branches} branches"
        if self.base_release_id:
            right = f"base {self.base_release_id}   " + right
        try:
            width = self.size.width
        except Exception:
            width = 160
        used = len(t.plain)
        t.append(" " * max(width - used - len(right) - 2, 2))
        t.append(right, style="#64748b")
        bar.update(t)

    def _matrix_rows(self, slots: dict[tuple[str, str], list[Any]]) -> list[dict[str, Any]]:
        ops: dict[tuple[str, str], str] = {}
        if self.current_instance and self.selected_revision_id and self.selected_commit:
            try:
                rev = self.store.read_revision(
                    self.current_instance,
                    self.selected_revision_id,
                    commit=self.selected_commit,
                )
                if rev.release_id == self.selected_release_id:
                    for ch in rev.changes:
                        ops[(ch.view, ch.corner)] = ch.op
            except (GitStoreError, ValueError, KeyError):
                ops = {}
        rows: list[dict[str, Any]] = []
        for (view, corner), records in sorted(
            slots.items(), key=lambda kv: (pretty.view_key(kv[0][0]), kv[0][1])
        ):
            rec = records[0]
            op = ops.get((view, corner))
            if op:
                status = OP_STATUS.get(op, op.upper())
            elif getattr(rec, "delivered_release", None) == self.selected_release_id:
                status = "MODIFIED"
            elif op is None and False:
                status = "REMOVED"
            else:
                status = "INHERITED"
            header = getattr(rec, "header", None)
            rows.append(
                {
                    "slot": f"{view}:{corner}",
                    "view": view,
                    "corner": corner,
                    "status": status,
                    "delivered_release": getattr(rec, "delivered_release", None),
                    "semantic_origin_release": getattr(rec, "semantic_origin_release", None),
                    "compiler_version": getattr(header, "version", None),
                    "header_date": getattr(header, "date", None),
                }
            )
        return rows

    def _pretty_provenance(self, slots: dict[tuple[str, str], list[Any]]) -> Text:
        row = self._current_row()
        if row is None or not row.get("release"):
            return Text("(no release selected)", style="#64748b")
        filtered = self._filter_slots(slots)
        out = Text()
        out.append(str(self.selected_release_id), style="bold #f8fafc")
        out.append("   slot provenance", style="#64748b")
        if self.param_filter:
            out.append("   filter ", style="#64748b")
            out.append(" ".join(f"{k}={v}" for k, v in self.param_filter.items()), style="#fbbf24")
        out.append("\n\n")
        out.append_text(
            pretty.provenance_matrix(
                self._matrix_rows(filtered),
                self.selected_slot,
                hide_unchanged=not self.show_unchanged,
                compact=True,
            )
        )
        prov_state = str(self._details.get("provenance", ""))
        if self.provenance_data is not None and self.selected_slot:
            out.append("\n\n")
            out.append("─" * 60 + "\n", style="#1e293b")
            out.append_text(pretty.provenance_detail(self.provenance_data, show_meta=self.show_meta))
        elif self.selected_slot and prov_state.startswith("Provenance unavailable"):
            out.append("\n\n" + prov_state, style="#f87171")
        out.append("\n\nu  unchanged    m  metadata    ]/[  slot    r  full", style="#334155")
        return out

    def _diff_refs(self) -> tuple[Optional[str], Optional[str]]:
        if self.base_commit and self.base_release_id:
            from_ref: Optional[str] = self.base_release_id
        else:
            from_ref = self._parent_release_ref()
        return from_ref, self.selected_release_id

    def _view_totals(self, result: Optional[dict[str, Any]]) -> Optional[dict[str, int]]:
        """Corners per view in the 'to' release (display only, for 'N / M' labels)."""
        if not result or not self.current_instance:
            return None
        to_ref = (result.get("to") or {}).get("release_id") or (result.get("to") or {}).get("ref")
        if not to_ref:
            return None
        try:
            state = resolve_instance_state(self.store, self.current_instance, to_ref, allow_missing=True)
        except Exception:
            return None
        totals: dict[str, int] = {}
        for (view, _corner) in state.slots:
            totals[view] = totals.get(view, 0) + 1
        return totals

    def _pretty_diff(self) -> Text:
        out = Text()
        if self.cas is None:
            return Text("BlobStore not configured: diff unavailable", style="#fbbf24")
        if self.missing_blobs:
            out.append("Diff blocked: missing blob(s)\n", style="bold #f87171")
            for sha in self.missing_blobs:
                out.append(f"  MISSING {sha}\n", style="#f87171")
            return out
        if self.diff_result is not None:
            out.append_text(pretty.diff_view(self.diff_result, self._view_totals(self.diff_result)))
            if self.base_release_id:
                out.append(f"\n\n◆ pinned base {self.base_release_id}    c  clear", style="#f472b6")
            return out
        from_ref, to_ref = self._diff_refs()
        if not to_ref or not self.current_instance:
            return Text("(select a release to compare)", style="#64748b")
        if not from_ref:
            out.append(str(to_ref), style="bold #f8fafc")
            out.append("   first release: no parent to compare. Press b on another release to pin a base.", style="#64748b")
            return out
        try:
            preview = diff_instance(
                self.store,
                self.cas,
                self.current_instance,
                from_ref,
                to_ref,
                view=self.param_filter.get("view"),
                corner=self.param_filter.get("corner"),
            )
        except (SnapshotError, GitStoreError, BlobStoreError, ValueError) as exc:
            return Text(f"Diff failed: {exc}", style="#f87171")
        out.append_text(pretty.diff_view(preview, self._view_totals(preview), compact=not self.show_meta))
        out.append("\n\n")
        if self.base_release_id:
            out.append(f"◆ pinned base {self.base_release_id}    ", style="#f472b6")
        else:
            out.append("vs parent    ", style="#334155")
        out.append(("m  compact" if self.show_meta else "m  expand all") + "    d  full diff    b  pin base", style="#334155")
        return out

    def _pretty_audit(self, slots: dict[tuple[str, str], list[Any]]) -> Text:
        text = Text()
        row = self._current_row()
        release = row.get("release") if row else None
        if release:
            release_id = release.get("release_id")
            text.append(str(release_id), style="bold #f8fafc")
            text.append("    audit\n\n", style="#64748b")
            try:
                info = self.store.tag_info(release_id)
            except GitStoreError as exc:
                text.append(f"tag info unavailable: {exc}\n", style="#f87171")
            else:
                text.append("Annotated tag\n", style="bold #94a3b8")
                pairs = [
                    ("tag", info.get("tag")),
                    ("tagger", f"{info.get('tagger_name')}   {info.get('tagger_date')}"),
                    ("target", info.get("target_short")),
                    ("subject", info.get("subject")),
                ]
                for k, v in pairs:
                    text.append(f"  {k:<9}", style="#64748b")
                    text.append(f"{v}\n", style="#e2e8f0")
        else:
            text.append("(non-release commit)\n", style="#64748b")
        text.append("\nBlob objects\n", style="bold #94a3b8")
        if self.cas is None:
            text.append("  BlobStore not configured: object presence unknown\n", style="yellow")
        else:
            total = 0
            missing = 0
            for records in slots.values():
                for rec in records:
                    total += 1
                    if not self.cas.exists(rec.blob.sha256):
                        missing += 1
                        text.append(f"  MISSING {rec.blob.sha256} {rec.filename}\n", style="bold #ef4444")
            if missing:
                text.append(f"  checked {total} file(s), {missing} missing\n", style="bold #ef4444")
            else:
                text.append(f"  ✓ {total} file(s) present in blob store\n", style="#4ade80")
        if release:
            gate = release.get("gate_passed")
            text.append("\nGate\n", style="bold #94a3b8")
            text.append("  PASS\n" if gate else "  FAIL\n", style="bold #4ade80" if gate else "bold #ef4444")
        if self.param_filter:
            text.append(f"\nParam filter: {self.param_filter}\n", style="#fbbf24")
        return text


    def _render_overview(
        self, slots: dict[tuple[str, str], list[Any]]
    ) -> str:
        row = self._current_row()
        lines: list[str] = []
        if row is None:
            return "(no commit selected)"
        lines.append("Commit")
        lines.append(f"  hash: {row.get('hash')}")
        lines.append(f"  short: {row.get('short')}")
        lines.append(f"  author: {row.get('author')}")
        lines.append(f"  date: {row.get('date')}")
        lines.append(f"  subject: {row.get('subject')}")
        branches = row.get("branches") or []
        tags = row.get("tags") or []
        lines.append(f"  branches: {', '.join(branches) if branches else '-'}")
        lines.append(f"  tags: {', '.join(tags) if tags else '-'}")
        release = row.get("release")
        if release:
            lines.append("")
            lines.append(f"Release {release.get('release_id')}")
            lines.append(f"  created_at: {release.get('created_at')}")
            lines.append(f"  author: {release.get('author')}")
            lines.append(f"  description: {release.get('description')}")
            gate = "PASS" if release.get("gate_passed") else "FAIL"
            lines.append(f"  gate: {gate}")
            maturity_counts = release.get("maturity_counts", {}) or {}
            maturity = ", ".join(
                f"{k}={v}" for k, v in sorted(maturity_counts.items())
            ) or "-"
            lines.append(f"  maturity: {maturity}")
            lines.append(
                f"  instances: {release.get('instance_count')} "
                f"changed_instances: {release.get('changed_instances')} "
                f"changed_slots: {release.get('changed_slots')}"
            )
            changed = release.get("changed", []) or []
            if changed:
                lines.append("  changed:")
                for entry in changed:
                    lines.append(
                        f"    {entry.get('instance')} "
                        f"rev={entry.get('revision_id')} "
                        f"prev={entry.get('previous_revision_id')} "
                        f"maturity={entry.get('maturity')} "
                        f"slots={', '.join(entry.get('slot_changes', []) or [])}"
                    )
        else:
            lines.append("")
            lines.append("(non-release commit)")
        lines.append("")
        lines.append("Selection")
        lines.append(f"  instance: {self.current_instance}")
        lines.append(f"  revision: {self.selected_revision_id}")
        lines.append(f"  selected_slot: {self.selected_slot}")
        lines.append(
            f"  slots (all/filtered): {len(slots)} / "
            f"{len(self._filter_slots(slots))}"
        )
        if self.param_filter:
            lines.append(f"  param_filter: {self.param_filter}")
        if self.base_commit:
            lines.append(
                f"  pinned base: {self.base_release_id or self.base_commit}"
            )
        return "\n".join(lines)

    def _render_slots(
        self, slots: dict[tuple[str, str], list[Any]]
    ) -> str:
        row = self._current_row()
        if row is None or not row.get("release"):
            return "(no release)"
        filtered = self._filter_slots(slots)
        lines: list[str] = []
        if self.param_filter:
            lines.append(f"Filter: {self.param_filter}")
        if not filtered:
            lines.append("(no slots)")
            return "\n".join(lines)
        aggregate: dict[str, list[str]] = {}
        for view, corner in sorted(filtered):
            aggregate.setdefault(view, []).append(corner)
        for view in sorted(aggregate):
            corners = sorted(aggregate[view])
            lines.append(f"{view}: {len(corners)} corner(s)")
            shown = corners if len(corners) <= 8 else corners[:8]
            for corner in shown:
                marker = "> " if f"{view}:{corner}" == self.selected_slot else "  "
                lines.append(f"  {marker}{view}:{corner}")
            if len(corners) > 8:
                lines.append(f"  ... +{len(corners) - 8} more")
        return "\n".join(lines)

    def _render_provenance_panel(self) -> str:
        if not self.selected_slot or not self.current_instance:
            return "(no slot selected)"
        ref = self.selected_release_id
        try:
            data = provenance(
                self.store, self.current_instance, self.selected_slot, rev=ref
            )
        except (SnapshotError, GitStoreError, BlobStoreError, ValueError) as exc:
            self.provenance_data = None
            return f"Provenance unavailable: {exc}"
        self.provenance_data = data
        return self._build_provenance_body(data)

    def _build_provenance_body(self, data: dict[str, Any]) -> str:
        lines: list[str] = []
        lines.append(f"Instance: {data.get('instance')}")
        lines.append(f"Slot: {data.get('slot')}")
        at = data.get("at", {}) or {}
        lines.append(
            f"At: release={at.get('release_id')} revision={at.get('revision_id')} "
            f"tag={at.get('tag')} commit={at.get('commit')}"
        )
        lines.append(f"Present: {data.get('present')}")
        lines.append("")
        lines.append("Delivered / Semantic origin")
        files = data.get("files", []) or []
        if not files:
            lines.append("  (no files at this revision)")
        for f in files:
            lines.append(f"  file: {f.get('filename')}")
            lines.append(
                f"    delivered_release={f.get('delivered_release')} "
                f"delivered_revision={f.get('delivered_revision')} "
                f"delivered_commit={f.get('delivered_commit')} "
                f"delivered_tag={f.get('delivered_tag')}"
            )
            lines.append(
                f"    semantic_origin_release={f.get('semantic_origin_release')} "
                f"semantic_origin_revision={f.get('semantic_origin_revision')} "
                f"semantic_origin_commit={f.get('semantic_origin_commit')} "
                f"semantic_origin_tag={f.get('semantic_origin_tag')}"
            )
            lines.append(f"    source_rel_path={f.get('source_rel_path')}")
            blob = f.get("blob", {}) or {}
            lines.append(
                f"    blob.sha256={blob.get('sha256')} size={blob.get('size')}"
            )
            header = f.get("header") or {}
            if isinstance(header, dict):
                for key in (
                    "create_by", "date", "tool_name", "version",
                    "build_date", "tag", "parsed",
                ):
                    lines.append(f"    header.{key}={header.get(key)}")
            else:
                lines.append(f"    header={header}")
        lines.append("")
        lines.append("Timeline")
        for event in data.get("timeline", []) or []:
            lines.append(
                f"  {event.get('release_id')} {event.get('revision_id')} "
                f"{event.get('op')} {event.get('tag')} "
                f"{event.get('created_at')}"
            )
        return "\n".join(lines)

    def _render_diff_panel(self) -> str:
        row = self._current_row()
        lines: list[str] = []
        if self.base_commit:
            base_desc = self.base_release_id or self.base_commit
        else:
            base_desc = self._parent_release_ref()
        lines.append(
            f"Compare {self.current_instance} from {base_desc or '(none)'} "
            f"to {self.selected_release_id or '(no release)'}"
        )
        if self.base_commit:
            lines.append(f"Pinned base commit: {self.base_commit}")
        if self.param_filter:
            lines.append(f"Filter: {self.param_filter}")
        if self.cas is None:
            lines.append("BlobStore not configured: object presence unknown")
        elif self.missing_blobs:
            lines.append(
                "Diff blocked: missing blob(s): "
                + ", ".join(self.missing_blobs)
            )
        if self.diff_result is not None:
            lines.append("")
            lines.append(self._render_diff_summary(self.diff_result))
        else:
            lines.append("Press d to run diff.")
        return "\n".join(lines)

    def _render_diff_summary(self, result: dict[str, Any]) -> str:
        lines: list[str] = []
        fr = result.get("from", {}) or {}
        to = result.get("to", {}) or {}
        lines.append(
            f"Diff {fr.get('release_id') or fr.get('ref')} -> "
            f"{to.get('release_id') or to.get('ref')} "
            f"({result.get('instance')})"
        )
        summary = result.get("summary", {}) or {}
        lines.append(
            f"changed={summary.get('changed_slots', 0)} "
            f"metadata_only={summary.get('metadata_only_slots', 0)} "
            f"added={summary.get('added_slots', 0)} "
            f"removed={summary.get('removed_slots', 0)}"
        )
        for slot in result.get("slots", []) or []:
            lines.append("")
            lines.append(f"{slot.get('status')} {slot.get('slot')}")
            for ref in slot.get("files_added", []) or []:
                lines.append(f"  + {ref.get('filename')} {ref.get('blob_sha256', '')[:12]}")
            for ref in slot.get("files_removed", []) or []:
                lines.append(f"  - {ref.get('filename')} {ref.get('blob_sha256', '')[:12]}")
            for diff in slot.get("diffs", []) or []:
                lines.extend(_render_diff_detail(diff, indent="  "))
        return "\n".join(lines)

    def _render_audit(
        self, slots: dict[tuple[str, str], list[Any]]
    ) -> Text:
        text = Text()
        row = self._current_row()
        release = row.get("release") if row else None
        if release:
            release_id = release.get("release_id")
            try:
                info = self.store.tag_info(release_id)
            except GitStoreError as exc:
                text.append(f"tag info unavailable: {exc}\n")
            else:
                text.append("Annotated tag\n", style="bold")
                for key in (
                    "tag",
                    "object_type",
                    "tagger_name",
                    "tagger_email",
                    "tagger_date",
                    "subject",
                    "target_short",
                ):
                    text.append(f"  {key}: {info.get(key)}\n")
        else:
            text.append("(non-release commit)\n")
        if self.selected_commit:
            try:
                stat = self.store._git(
                    "show",
                    "--shortstat",
                    "--format=",
                    self.selected_commit,
                    check=False,
                ).stdout.strip()
            except Exception:
                stat = ""
            text.append("\nCommit stat\n")
            text.append(f"  {stat or '(no stat)'}\n")
        text.append("\nBlob object presence\n")
        if self.cas is None:
            text.append(
                "  BlobStore not configured: object presence unknown\n",
                style="yellow",
            )
        else:
            total = 0
            missing = 0
            for records in slots.values():
                for rec in records:
                    total += 1
                    if not self.cas.exists(rec.blob.sha256):
                        missing += 1
                        text.append(
                            f"  MISSING {rec.blob.sha256} {rec.filename}\n",
                            style="bold #ef4444",
                        )
            text.append(f"  checked {total} file(s), {missing} missing\n")
        if self.param_filter:
            text.append(f"\nParam filter: {self.param_filter}\n")
        return text

    def _show_overlay(
        self,
        mode: str,
        title: str,
        body: str,
        *,
        input_visible: bool = False,
        purpose: Optional[str] = None,
        placeholder: str = "",
    ) -> None:
        self.mode = mode
        self.overlay_title = title
        self.overlay_body = body
        self._overlay_purpose = purpose
        try:
            backdrop = self.query_one("#overlay-backdrop")
            backdrop.display = True
            self.query_one("#overlay-title", Static).update(Text(title))
            self.query_one("#overlay-body", Static).update(self._pretty_overlay(purpose, body))
            input_w = self.query_one("#overlay-input", Input)
            input_w.display = input_visible
            input_w.value = ""
            input_w.placeholder = placeholder
            overlay = self.query_one("#overlay", VerticalScroll)
            overlay.scroll_home(animate=False)
            if input_visible:
                input_w.focus()
            else:
                overlay.focus()
        except Exception:
            pass

    def _pretty_overlay(self, purpose: Optional[str], body: str) -> Any:
        try:
            if purpose == "diff" and self.diff_result is not None and self.mode == "DETAIL":
                return pretty.diff_view(self.diff_result)
            if (
                purpose == "provenance"
                and self.provenance_data is not None
                and self.mode == "DETAIL"
                and self.overlay_title.startswith("Provenance")
            ):
                return pretty.provenance_detail(self.provenance_data)
        except Exception:
            pass
        return Text(body)

    def _set_overlay_body(self, body: str) -> None:
        self.overlay_body = body
        try:
            self.query_one("#overlay-body", Static).update(
                self._pretty_overlay(self._overlay_purpose, body)
            )
        except Exception:
            pass

    def _hide_overlay(self) -> None:
        try:
            self.query_one("#overlay-backdrop").display = False
        except Exception:
            pass
        self.mode = "NORMAL"
        self._overlay_purpose = None
        try:
            self.query_one("#release-dag", ListView).focus()
        except Exception:
            pass

    def _show_search(
        self, title: str, body: str, purpose: str, placeholder: str
    ) -> None:
        self._show_overlay(
            "SEARCH",
            title,
            body,
            input_visible=True,
            purpose=purpose,
            placeholder=placeholder,
        )

    def action_search(self) -> None:
        if self.mode != "NORMAL":
            return
        self._show_search(
            "Search releases / tags / instances / commits",
            "Type text and press Enter; Esc cancels.",
            "search",
            "e.g. R2, custA, release/R3, commit sha",
        )

    def action_goto(self) -> None:
        if self.mode != "NORMAL":
            return
        self._show_search(
            "Goto release / tag / commit",
            "Type an exact release id, tag, or commit sha and press Enter; Esc cancels.",
            "goto",
            "e.g. R3, release/R3, 7f9c9fa",
        )

    def action_instance_picker(self) -> None:
        if self.mode != "NORMAL":
            return
        self._show_search(
            "Select instance",
            "Type part of an instance name and press Enter; Esc cancels.",
            "instance",
            "e.g. sky130 or sram_1rw1r",
        )

    def action_param_filter(self) -> None:
        if self.mode != "NORMAL":
            return
        self._show_overlay(
            "PARAM_FILTER",
            "Parametric filter",
            "key=value pairs separated by spaces: view=nldm corner=TT_1p8V_25C release=R3",
            input_visible=True,
            purpose="param",
            placeholder="view=... corner=... release=...",
        )

    def action_help(self) -> None:
        if self.mode != "NORMAL":
            return
        self._show_overlay("DETAIL", "Help", self.HELP_TEXT, input_visible=False)

    def action_set_base(self) -> None:
        if self.mode != "NORMAL":
            return
        if self.selected_commit is None:
            return
        release_id = self.selected_release_id
        if release_id is None:
            try:
                release_id = self.store.release_id_at_commit(
                    self.selected_commit
                )
            except GitStoreError:
                release_id = None
        if release_id is None:
            self._show_overlay(
                "DETAIL",
                "Base unavailable",
                "Pinned base must be a release commit (tagged release/<id>); "
                f"{self.selected_commit[:12]} is not a release.",
                input_visible=False,
                purpose="base",
            )
            return
        self.base_commit = self.selected_commit
        self.base_release_id = release_id
        self.diff_result = None
        self.refresh_details()
        self.call_later(self._redraw_dag)

    def action_clear_base(self) -> None:
        if self.mode != "NORMAL":
            return
        if not self.base_commit:
            self._show_overlay(
                "DETAIL",
                "No pinned base",
                "No pinned base is set.",
                input_visible=False,
                purpose="base",
            )
            return
        desc = self.base_release_id or self.base_commit
        self._show_overlay(
            "CONFIRM",
            "Clear pinned base",
            f"Clear pinned base {desc}? Press y to confirm, Esc to cancel.",
            input_visible=False,
            purpose="clear_base",
        )

    def action_confirm(self) -> None:
        if self.mode != "CONFIRM":
            return
        if self._overlay_purpose == "clear_base":
            self.base_commit = None
            self.base_release_id = None
            self.diff_result = None
            self.refresh_details()
            self.call_later(self._redraw_dag)
            self._hide_overlay()

    def action_diff(self) -> None:
        if self.mode != "NORMAL":
            return
        if (
            self.cas is None
            or self.selected_commit is None
            or self.selected_release_id is None
            or self.current_instance is None
        ):
            self.diff_result = None
            self._show_overlay(
                "DETAIL",
                "Diff unavailable",
                "Diff unavailable: select a release commit, an instance, and configure a BlobStore.",
                input_visible=False,
                purpose="diff",
            )
            return
        slots = self._snapshot_slots()
        self.missing_blobs = self._missing_from_slots(slots)
        if self.missing_blobs:
            self.diff_result = None
            body = "Diff blocked: missing blob(s):\n" + "\n".join(
                f"MISSING {sha}" for sha in self.missing_blobs
            )
            self.refresh_details()
            self._show_overlay(
                "DETAIL",
                "Diff blocked",
                body,
                input_visible=False,
                purpose="diff",
            )
            return
        if self.base_commit and self.base_release_id:
            from_ref: Optional[str] = self.base_release_id
        else:
            from_ref = self._parent_release_ref()
        if not from_ref:
            self.diff_result = None
            self._show_overlay(
                "DETAIL",
                "Diff unavailable",
                "No base release to compare against; press b to pin base.",
                input_visible=False,
                purpose="diff",
            )
            return
        to_ref = self.selected_release_id
        try:
            result = diff_instance(
                self.store,
                self.cas,
                self.current_instance,
                from_ref,
                to_ref,
                view=self.param_filter.get("view"),
                corner=self.param_filter.get("corner"),
            )
        except (SnapshotError, GitStoreError, BlobStoreError, ValueError) as exc:
            self.diff_result = None
            self._show_overlay(
                "DETAIL",
                "Diff error",
                f"Diff failed: {exc}",
                input_visible=False,
                purpose="diff",
            )
            return
        self.diff_result = result
        body = self._render_diff_summary(result)
        self.refresh_details()
        self._show_overlay(
            "DETAIL",
            f"Diff {from_ref} -> {to_ref}",
            body,
            input_visible=False,
            purpose="diff",
        )

    def action_provenance(self) -> None:
        if self.mode != "NORMAL":
            return
        if not self.selected_slot or not self.current_instance:
            self.provenance_data = None
            self._show_overlay(
                "DETAIL",
                "Provenance unavailable",
                "Provenance unavailable: no slot selected.",
                input_visible=False,
                purpose="provenance",
            )
            return
        try:
            data = provenance(
                self.store,
                self.current_instance,
                self.selected_slot,
                rev=self.selected_release_id,
            )
        except (SnapshotError, GitStoreError, BlobStoreError, ValueError) as exc:
            self.provenance_data = None
            self._show_overlay(
                "DETAIL",
                "Provenance error",
                f"Provenance failed: {exc}",
                input_visible=False,
                purpose="provenance",
            )
            return
        self.provenance_data = data
        body = self._build_provenance_body(data)
        self.refresh_details()
        self._show_overlay(
            "DETAIL",
            f"Provenance {self.current_instance} {self.selected_slot}",
            body,
            input_visible=False,
            purpose="provenance",
        )

    def action_cancel_or_close(self) -> None:
        if self.mode != "NORMAL":
            self._hide_overlay()

    def action_cursor_down(self) -> None:
        if self.mode != "NORMAL":
            return
        self._move_selection(1)

    def action_cursor_up(self) -> None:
        if self.mode != "NORMAL":
            return
        self._move_selection(-1)

    def _move_selection(self, delta: int) -> None:
        if not self.commits:
            return
        try:
            lv = self.query_one("#release-dag", ListView)
        except Exception:
            return
        idx = lv.index if lv.index is not None else 0
        new_idx = max(0, min(len(self.commits) - 1, idx + delta))
        if new_idx == idx:
            return
        lv.index = new_idx
        self.select_commit(new_idx)

    def action_focus_next(self) -> None:
        try:
            self.screen.focus_next()
        except Exception:
            pass

    def action_show_tab(self, tab_id: str) -> None:
        if self.mode != "NORMAL":
            return
        try:
            self.query_one("#details-tabs", TabbedContent).active = tab_id
        except Exception:
            pass

    def _cycle_slot(self, delta: int) -> None:
        if self.mode != "NORMAL":
            return
        slots = self._filter_slots(self._snapshot_slots())
        keys = [f"{v}:{c}" for v, c in sorted(slots, key=lambda k: (pretty.view_key(k[0]), k[1]))]
        if not keys:
            return
        idx = keys.index(self.selected_slot) if self.selected_slot in keys else 0
        self.selected_slot = keys[(idx + delta) % len(keys)]
        self.refresh_details()

    def action_slot_next(self) -> None:
        self._cycle_slot(1)

    def action_slot_prev(self) -> None:
        self._cycle_slot(-1)

    def action_toggle_unchanged(self) -> None:
        self.show_unchanged = not self.show_unchanged
        self.refresh_details()

    def action_toggle_meta(self) -> None:
        self.show_meta = not self.show_meta
        self.refresh_details()

    def action_quit(self) -> None:
        self.exit()

    def _parent_release_ref(self) -> Optional[str]:
        row = self._current_row()
        if not row:
            return None
        parents = row.get("parents") or []
        if not parents:
            return None
        parent = parents[0]
        try:
            release_id = self.store.release_id_at_commit(parent)
        except GitStoreError:
            release_id = None
        return release_id

    def _apply_param_filter(self, value: str) -> bool:
        parsed: dict[str, str] = {}
        for token in value.split():
            if "=" not in token:
                self._set_overlay_body(
                    f"Invalid filter token {token!r}; expected key=value. "
                    "Allowed keys: view, corner, release."
                )
                return False
            key, val = token.split("=", 1)
            key = key.strip()
            val = val.strip()
            if key not in ("view", "corner", "release"):
                self._set_overlay_body(
                    f"Unknown filter key {key!r}; allowed: view, corner, release."
                )
                return False
            if not val:
                self._set_overlay_body(f"Empty value for filter key {key!r}.")
                return False
            parsed[key] = val
        self.param_filter = parsed
        self.refresh_details()
        return True

    def _find_exact_row(self, value: str) -> Optional[int]:
        value = value.strip()
        if not value:
            return None
        for idx, row in enumerate(self.commits):
            tags = [str(t) for t in row.get("tags", []) or []]
            if (
                row.get("release_id") == value
                or value in tags
                or row.get("hash") == value
                or row.get("short") == value
            ):
                return idx
        if len(value) >= 4:
            for idx, row in enumerate(self.commits):
                if str(row.get("hash", "")).startswith(value):
                    return idx
        return None

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "overlay-input":
            return
        value = event.value.strip()
        if self.mode == "SEARCH":
            purpose = self._overlay_purpose
            if purpose == "search":
                if not value:
                    self._set_overlay_body("No match for ''")
                    return
                q = value.lower()
                for idx, row in enumerate(self.commits):
                    haystacks = [
                        row.get("release_id") or "",
                        row.get("hash", ""),
                        row.get("short", ""),
                        row.get("subject", ""),
                        row.get("author", ""),
                    ]
                    haystacks.extend(str(b) for b in row.get("branches", []) or [])
                    haystacks.extend(str(t) for t in row.get("tags", []) or [])
                    release = row.get("release") or {}
                    haystacks.extend(
                        str(name) for name in (release.get("instances") or {}).keys()
                    )
                    if any(q in str(h).lower() for h in haystacks):
                        self._select_index(idx)
                        self._hide_overlay()
                        return
                self._set_overlay_body(f"No match for {value!r}")
                return
            if purpose == "goto":
                idx = self._find_exact_row(value)
                if idx is None:
                    self._set_overlay_body(f"No exact match for {value!r}")
                    return
                self._select_index(idx)
                self._hide_overlay()
                return
            if purpose == "instance":
                instances = self.tree_data.get("instances", []) or []
                matches = [
                    inst for inst in instances if value.lower() in inst.lower()
                ] if value else []
                if not matches:
                    self._set_overlay_body(f"No instance matching {value!r}")
                    return
                chosen = value if value in matches else matches[0]
                self.current_instance = chosen
                row = self._current_row()
                release = row.get("release") if row else None
                if release and chosen in (release.get("instances", {}) or {}):
                    info = release["instances"][chosen]
                    self.selected_revision_id = (
                        info.get("revision_id")
                        if isinstance(info, dict)
                        else info
                    )
                else:
                    self.selected_revision_id = None
                self.selected_slot = None
                self.refresh_lineage()
                self.refresh_details()
                self._hide_overlay()
                return
            return
        if self.mode == "PARAM_FILTER":
            if self._apply_param_filter(value):
                self._hide_overlay()
            return

    def _select_index(self, idx: int) -> None:
        try:
            lv = self.query_one("#release-dag", ListView)
            lv.index = idx
        except Exception:
            pass
        self.select_commit(idx)


def run_tui(
    repo: Path | str,
    blob_store: Path | str | None = None,
    instance: Optional[str] = None,
) -> None:
    SramverTUI(repo, blob_store=blob_store, instance=instance).run()

def _header_block(header: Any, indent: str) -> list[str]:
    if not isinstance(header, dict):
        return [f"{indent}{header}"]
    return [
        f"{indent}{key}: {header.get(key)}"
        for key in (
            "create_by", "date", "tool_name", "version",
            "build_date", "tag", "parsed",
        )
    ]


def _render_diff_detail(diff: dict[str, Any], indent: str = "") -> list[str]:
    """Render the full structured diff payload, including unified text diffs."""
    kind = diff.get("kind", "unknown")
    lines: list[str] = []
    if kind == "metadata_only":
        lines.append(f"{indent}metadata_only (header only)")
        lines.append(f"{indent}  header_before:")
        lines.extend(_header_block(diff.get("header_before"), indent + "    "))
        lines.append(f"{indent}  header_after:")
        lines.extend(_header_block(diff.get("header_after"), indent + "    "))
        lines.append(
            f"{indent}  raw_sha256_before={diff.get('raw_sha256_before')}"
        )
        lines.append(
            f"{indent}  raw_sha256_after={diff.get('raw_sha256_after')}"
        )
        lines.append(
            f"{indent}  delivered_release_before={diff.get('delivered_release_before')} "
            f"delivered_release_after={diff.get('delivered_release_after')}"
        )
        return lines
    if kind == "lef":
        lines.append(
            f"{indent}LEF: size {diff.get('size_before')} -> "
            f"{diff.get('size_after')} (changed={diff.get('size_changed')}), "
            f"pins {diff.get('pin_count_before')} -> {diff.get('pin_count_after')}"
        )
        for pin in diff.get("changed_pins", []) or []:
            lines.append(
                f"{indent}  pin {pin.get('pin')}: {pin.get('before')} -> {pin.get('after')}"
            )
        for obs in diff.get("obs_changes", []) or []:
            lines.append(
                f"{indent}  obs layer {obs.get('layer')}: "
                f"{obs.get('count_before')} -> {obs.get('count_after')}"
            )
            for rect in obs.get("added_rects", []) or []:
                lines.append(f"{indent}    + RECT {rect}")
            for rect in obs.get("removed_rects", []) or []:
                lines.append(f"{indent}    - RECT {rect}")
        lines.extend(_render_text_diff(diff.get("text_diff"), indent + "  "))
        return lines
    if kind == "nldm":
        lines.append(
            f"{indent}NLDM: tables {diff.get('total_tables_a')} -> "
            f"{diff.get('total_tables_b')}, changed="
            f"{diff.get('changed_tables_count')}, max_abs_delta="
            f"{diff.get('max_abs_delta')}, max_rel_pct="
            f"{diff.get('max_rel_pct')}, mean_rel_pct_changed="
            f"{diff.get('mean_rel_pct_changed')}"
        )
        for table in diff.get("changed_tables", []) or []:
            lines.append(
                f"{indent}  table {table.get('table')}: status={table.get('status')} "
                f"max_abs_delta={table.get('max_abs_delta')} "
                f"max_rel_pct={table.get('max_rel_pct')} "
                f"sample {table.get('sample_before')} -> {table.get('sample_after')} "
                f"len_a={table.get('len_a')} len_b={table.get('len_b')}"
            )
        return lines
    if kind == "gds":
        lines.append(
            f"{indent}GDS: top {diff.get('top_cell_a')} -> {diff.get('top_cell_b')}, "
            f"cells {diff.get('cell_count_a')} -> {diff.get('cell_count_b')}, "
            f"unit_m={diff.get('unit_m')} dbu_m={diff.get('dbu_m')}"
        )
        lines.append(
            f"{indent}  bbox {diff.get('bbox_a')} -> {diff.get('bbox_b')}"
        )
        lines.append(
            f"{indent}  changed_cell_layers={diff.get('changed_cell_layers_count')} "
            f"total_xor_area_um2={diff.get('total_xor_area_um2')}"
        )
        for layer in diff.get("layer_diffs", []) or []:
            lines.append(
                f"{indent}  layer {layer.get('layer')}/{layer.get('datatype')} "
                f"polys {layer.get('poly_count_before')} -> "
                f"{layer.get('poly_count_after')}, xor_polygons="
                f"{layer.get('xor_polygon_count')}, xor_area_um2="
                f"{layer.get('xor_area_um2')}, bbox={layer.get('xor_bbox')}"
            )
        return lines
    if kind == "text":
        lines.append(
            f"{indent}TEXT view={diff.get('view')} "
            f"summary_changed={diff.get('summary_changed')}"
        )
        lines.append(
            f"{indent}  summary_before={json.dumps(diff.get('summary_before'), ensure_ascii=False, sort_keys=True)}"
        )
        lines.append(
            f"{indent}  summary_after={json.dumps(diff.get('summary_after'), ensure_ascii=False, sort_keys=True)}"
        )
        lines.extend(_render_text_diff(diff.get("text_diff"), indent + "  "))
        return lines
    if kind == "db":
        lines.append(
            f"{indent}DB (opaque binary): raw {diff.get('raw_sha256_before')} -> "
            f"{diff.get('raw_sha256_after')}"
        )
        lines.append(
            f"{indent}  size {diff.get('size_before')} -> {diff.get('size_after')}, "
            f"source {diff.get('source_rel_path_before')} -> "
            f"{diff.get('source_rel_path_after')}"
        )
        lines.append(f"{indent}  note: {diff.get('note')}")
        return lines
    lines.append(f"{indent}{kind}: {json.dumps(diff, ensure_ascii=False, sort_keys=True)}")
    return lines


def _render_text_diff(text_diff: Any, indent: str) -> list[str]:
    if not isinstance(text_diff, dict):
        return []
    lines = [
        f"{indent}unified_diff: +{text_diff.get('added_lines', 0)}"
        f"/-{text_diff.get('removed_lines', 0)} "
        f"total={text_diff.get('total_diff_lines', 0)} "
        f"truncated={text_diff.get('truncated')}"
    ]
    unified = text_diff.get("unified_diff") or ""
    if unified:
        for line in unified.splitlines():
            lines.append(f"{indent}  {line}")
    return lines
