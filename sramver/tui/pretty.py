"""Presentation helpers for the sramver v2 TUI (display only, no queries written)."""
from __future__ import annotations

from typing import Any, Optional

from rich.text import Text

from .. import corner_view

LANE_COLORS = ["#38bdf8", "#f59e0b", "#a78bfa", "#34d399", "#f472b6", "#facc15"]

MATURITY_COLORS = {
    "early": "#94a3b8",
    "pre": "#60a5fa",
    "rel": "#4ade80",
    "eco": "#fb923c",
}
MATURITY_RANK = {"early": 0, "pre": 1, "rel": 2, "eco": 3}

VIEW_ORDER = ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"]

DIM = "#64748b"
MUTED = "#94a3b8"
TEXT = "#e2e8f0"
BRIGHT = "#f8fafc"

STATUS_STYLE = {
    "MODIFIED": "bold #fbbf24",
    "CHANGED": "bold #fbbf24",
    "ADDED": "bold #4ade80",
    "SLOT_ADDED": "bold #4ade80",
    "METADATA_ONLY": "bold #22d3ee",
    "REMOVED": "bold #f87171",
    "SLOT_REMOVED": "bold #f87171",
    "INHERITED": "#475569",
}

OP_STATUS = {
    "add": "ADDED",
    "replace": "MODIFIED",
    "metadata_only": "METADATA_ONLY",
    "remove": "REMOVED",
}


def view_key(view: str) -> tuple[int, str]:
    return (VIEW_ORDER.index(view) if view in VIEW_ORDER else len(VIEW_ORDER), view)


def short_views(views: list[str], limit: int = 4) -> str:
    uniq = sorted(dict.fromkeys(v for v in views if v), key=view_key)
    if len(uniq) > limit:
        return ", ".join(uniq[: limit - 1]) + f" +{len(uniq) - limit + 1}"
    return ", ".join(uniq)


def release_maturity(release: Optional[dict[str, Any]]) -> Optional[str]:
    if not release:
        return None
    mats = [c.get("maturity") for c in (release.get("changed") or []) if c.get("maturity")]
    if not mats:
        mats = list((release.get("maturity_counts") or {}).keys())
    if not mats:
        return None
    return max(mats, key=lambda m: MATURITY_RANK.get(m, -1))


def changed_views(release: Optional[dict[str, Any]], instance: Optional[str] = None) -> list[str]:
    if not release:
        return []
    views: list[str] = []
    for ch in release.get("changed") or []:
        if instance and ch.get("instance") != instance:
            continue
        for slot in ch.get("slot_changes") or []:
            views.append(str(slot).split(":", 1)[0])
    return views


def _rail_text(rail: str, lane: int) -> Text:
    """Colour graph glyphs: node in maturity-neutral bright, rails per lane."""
    out = Text()
    for pos, ch in enumerate(rail):
        col = pos // 2
        color = LANE_COLORS[col % len(LANE_COLORS)]
        if ch == "●":
            out.append(ch, style=f"bold {color}")
        elif ch == " ":
            out.append(" ")
        else:
            out.append(ch, style=color)
    return out


def _connector_line(row: dict[str, Any], width: int) -> Text:
    """Vertical continuation under a commit row, based on lanes_after."""
    after = list(row.get("lanes_after") or [])
    out = Text()
    for col in range(width):
        if col < len(after) and after[col] is not None:
            out.append("│", style=LANE_COLORS[col % len(LANE_COLORS)])
        else:
            out.append(" ")
        if col < width - 1:
            out.append(" ")
    return out


def dag_item(
    row: dict[str, Any],
    rail_width: int,
    instance: Optional[str],
    is_base: bool = False,
) -> Text:
    """Two-line DAG row: rail + release + maturity (+branch); connector + changed views."""
    lane = int(row.get("lane", 0) or 0)
    rail = str(row.get("rail", ""))
    release = row.get("release") or {}
    release_id = row.get("release_id")
    text = Text()
    rt = _rail_text(rail, lane)
    text.append_text(rt)
    text.append(" " * max(rail_width - len(rail), 0) + "  ")
    if release_id:
        text.append(str(release_id), style=f"bold {BRIGHT}")
        mat = release_maturity(release)
        if mat:
            text.append("  ")
            text.append(mat, style=MATURITY_COLORS.get(mat, MUTED))
        if release.get("gate_passed") is False:
            text.append("  gate FAIL", style="bold #f87171")
    else:
        label = "init" if not row.get("parents") else str(row.get("short", ""))[:7]
        text.append(label, style=DIM)
        if row.get("parents"):
            text.append("  (no release)", style=DIM)
    for branch in row.get("branches") or []:
        text.append(f"  [{branch}]", style="bold #4ade80")
    if is_base:
        text.append("  ◆ base", style="bold #f472b6")
    text.append("\n")
    conn = _connector_line(row, max(rail_width // 2 + 1, 1))
    # pad connector to rail width
    text.append_text(conn)
    text.append(" " * max(rail_width - len(conn.plain), 0) + "  ")
    if release_id and release:
        views = changed_views(release, instance)
        if not views:
            views = changed_views(release)
            sub = short_views(views)
            if sub:
                text.append(sub, style="#334155")
        else:
            text.append(short_views(views), style=DIM)
    return text


def lineage_item(entry: dict[str, Any], is_current: bool) -> Text:
    text = Text()
    text.append("● " if is_current else "○ ", style="#38bdf8" if is_current else "#475569")
    text.append(str(entry.get("release_id", "")), style=f"bold {BRIGHT}" if is_current else TEXT)
    mat = str(entry.get("maturity", ""))
    text.append("  ")
    text.append(mat, style=MATURITY_COLORS.get(mat, MUTED))
    count = int(entry.get("slot_change_count", 0) or 0)
    text.append(f"  {count} slot{'s' if count != 1 else ''}", style=MUTED if count else DIM)
    return text


def status_text(status: str) -> Text:
    label = {"SLOT_ADDED": "ADDED", "SLOT_REMOVED": "REMOVED"}.get(status, status)
    return Text(label, style=STATUS_STYLE.get(status, MUTED))


def _pad(text: Text, width: int) -> Text:
    out = text.copy()
    if len(out.plain) < width:
        out.append(" " * (width - len(out.plain)))
    return out


def _tui_summary(g: dict[str, Any]) -> Text:
    t = Text()
    counts = g["counts"]
    first = True
    for key, n in counts.items():
        if not first:
            t.append(" · ", style="#334155")
        first = False
        word = corner_view.PROV_WORD.get(key, key.lower())
        if key == "INHERITED":
            t.append(f"{n} inherited", style=DIM)
        else:
            t.append(f"{n} {word.upper() if key in ('MODIFIED', 'ADDED') else word}", style=STATUS_STYLE.get(key, MUTED))
    return t


def _tui_corner_line(
    r: dict[str, Any],
    view_w: int,
    status_w: int,
    corner_w: int,
    selected_slot: Optional[str],
    deliv_w: int = 10,
    origin_w: int = 10,
    ver_w: int = 7,
    show_ver: bool = True,
) -> Text:
    """Changed corner under a multi-corner view row, aligned to the table columns."""
    status = str(r.get("status"))
    inherited = status == "INHERITED"
    sel = selected_slot == r.get("slot")
    line = Text()
    line.append("▸ " if sel else "  ", style="bold #38bdf8")
    base = DIM if inherited else TEXT
    corner = str(r.get("corner"))
    line.append("└ ", style="#334155")
    line.append(corner, style=(f"bold {BRIGHT}" if sel else base))
    line.append(" " * max(view_w - 2 - len(corner), 1))
    st = status_text(status) if not inherited else Text("INHERITED", style="#475569")
    line.append_text(_pad(st, status_w))
    deliv = str(r.get("delivered_release") or "-")
    line.append(deliv.ljust(deliv_w), style=(f"bold {BRIGHT}" if not inherited else DIM))
    sem = str(r.get("semantic_origin_release") or "-")
    if sem != deliv:
        line.append(sem.ljust(origin_w), style="#22d3ee")
    else:
        line.append(" " * origin_w)
    if show_ver:
        ver = str(r.get("compiler_version") or "")
        line.append(ver.ljust(ver_w), style=MUTED if not inherited else DIM)
    date = r.get("header_date")
    if date:
        line.append(str(date)[:10], style=base)
    return line


def provenance_matrix(
    rows: list[dict[str, Any]],
    selected_slot: Optional[str] = None,
    *,
    hide_unchanged: bool = False,
    compact: bool = False,
) -> Text:
    """View-level provenance table with exception-first corner drill-down."""
    out = Text()
    if not rows:
        out.append("(no slots)", style=DIM)
        return out
    all_groups = corner_view.group_provenance_rows(rows)
    changed_groups = [
        g for g in all_groups
        if (g["multi"] and not g["all_inherited"]) or (not g["multi"] and g["rows"][0]["status"] != "INHERITED")
    ]
    unchanged_groups = [g for g in all_groups if g not in changed_groups]
    if hide_unchanged and changed_groups:
        groups = changed_groups
    else:
        groups = all_groups
        unchanged_groups = []

    show_ver = not compact
    longest_corner = max((len(str(r["corner"])) for r in rows if r.get("status") != "INHERITED"), default=0)
    view_w = max(
        10,
        max(len(g["view"]) + (len(f" ×{g['total']}") if g["multi"] else 0) for g in groups) + 2,
        longest_corner + 4,
    )
    status_w = (
        max(18, max(len(_tui_summary(g).plain) for g in groups if g["multi"]) + 2)
        if any(g["multi"] for g in groups)
        else 14
    )
    status_w = min(status_w, 36)
    deliv_w = max(
        9,
        max((len(str(r.get("delivered_release") or "-")) for r in rows), default=0) + 2,
        max((len(str(g["delivered"])) for g in groups if g["multi"]), default=0) + 2,
    )
    origin_w = max(
        8,
        max(
            (
                len(str(r.get("semantic_origin_release") or "-"))
                for r in rows
                if not compact or r.get("semantic_origin_release") != r.get("delivered_release")
            ),
            default=0,
        ) + 2,
        max(
            (
                len(str(g["origin"]))
                for g in groups
                if g["multi"] and (not compact or g["origin"] != g["delivered"])
            ),
            default=0,
        ) + 2,
    )
    ver_w = max(
        7,
        max((len(str(r.get("compiler_version") or "-")) for r in rows), default=0) + 2,
        max((len(str(g["version"])) for g in groups if g["multi"]), default=0) + 2,
    )
    header = Text()
    header.append("  ")
    header.append("View".ljust(view_w), style=f"bold {MUTED}")
    header.append("Status".ljust(status_w), style=f"bold {MUTED}")
    header.append("Deliv.".ljust(deliv_w), style=f"bold {MUTED}")
    header.append("Origin".ljust(origin_w), style=f"bold {MUTED}")
    if show_ver:
        header.append("Ver".ljust(ver_w), style=f"bold {MUTED}")
    header.append("Date", style=f"bold {MUTED}")
    out.append_text(header)
    out.append("\n")
    max_corners = 3 if compact else 5
    for g in groups:
        if not g["multi"]:
            r = g["rows"][0]
            inherited = r["status"] == "INHERITED"
            sel = selected_slot == r["slot"]
            line = Text()
            line.append("▸ " if sel else "  ", style="bold #38bdf8")
            base = DIM if inherited else TEXT
            line.append(g["view"].ljust(view_w), style=(f"bold {TEXT}" if not inherited else DIM))
            st = status_text(r["status"]) if not inherited else Text("INHERITED", style="#475569")
            line.append_text(_pad(st, status_w))
            deliv = str(r.get("delivered_release") or "-")
            line.append(deliv.ljust(deliv_w), style=(f"bold {BRIGHT}" if not inherited else DIM))
            sem = str(r.get("semantic_origin_release") or "-")
            sem_disp = "" if (compact and sem == deliv) else sem
            sem_style = "#22d3ee" if r["status"] == "METADATA_ONLY" else base
            line.append(sem_disp.ljust(origin_w), style=sem_style)
            if show_ver:
                ver = str(r.get("compiler_version") or "-")
                line.append(ver.ljust(ver_w), style=base)
            date = r.get("header_date")
            if date:
                line.append(str(date)[:10], style=base)
            out.append_text(line)
            out.append("\n")
            continue
        all_inh = g["all_inherited"]
        base = DIM if all_inh else TEXT
        shown_corners = g["changed_shown"][:max_corners]
        extra_more = len(g["changed_shown"][max_corners:]) + len(g["changed_more"])
        sel_in_view = bool(selected_slot) and any(r["slot"] == selected_slot for r in g["rows"])
        line = Text()
        line.append("▸ " if sel_in_view and not any(r["slot"] == selected_slot for r in shown_corners) else "  ", style="bold #38bdf8")
        line.append(g["view"], style=(f"bold {TEXT}" if not all_inh else DIM))
        line.append(f" ×{g['total']}", style=DIM)
        used = len(g["view"]) + len(f" ×{g['total']}")
        line.append(" " * max(view_w - used, 1))
        line.append_text(_pad(_tui_summary(g), status_w))
        deliv = str(g["delivered"])
        orig = str(g["origin"])
        orig_disp = "" if (compact and orig == deliv) else orig
        line.append(deliv.ljust(deliv_w), style=(f"bold {BRIGHT}" if not all_inh else DIM))
        line.append(orig_disp.ljust(origin_w), style=base)
        if show_ver:
            v = str(g["version"])
            line.append(v.ljust(ver_w), style=base)
        if g["date"] != "—":
            d = str(g["date"])
            line.append("…".join(x[5:] if len(x) >= 10 and x[:4].isdigit() else x for x in d.split("…")), style=base)
        out.append_text(line)
        out.append("\n")
        for r in shown_corners:
            out.append_text(
                _tui_corner_line(
                    r, view_w, status_w, 0, selected_slot,
                    deliv_w=deliv_w, origin_w=origin_w, ver_w=ver_w, show_ver=show_ver,
                )
            )
            out.append("\n")
        if extra_more:
            out.append(f"      … +{extra_more} more", style=MUTED)
            out.append("\n")
        if g["inherited"]:
            label = f"    ▸ {len(g['inherited'])} unchanged corners"
            if g["inherited_uniform"]:
                label += f" ({g['inherited_uniform']})"
            out.append(label, style=DIM)
            sel_inh = [r for r in g["inherited"] if selected_slot == r["slot"]]
            if sel_inh:
                out.append("   selected ", style=DIM)
                out.append(str(sel_inh[0]["corner"]), style="bold #38bdf8")
            out.append("\n")
    if unchanged_groups:
        names = ", ".join(g["view"] for g in unchanged_groups)
        out.append(f"  + {len(unchanged_groups)} unchanged ({names})   [u: show all]\n", style=DIM)
    counts: dict[str, int] = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    bits = [f"{len(rows)} slots", f"{len(all_groups)} views"]
    for key in ("MODIFIED", "ADDED", "METADATA_ONLY", "REMOVED", "INHERITED"):
        if counts.get(key):
            bits.append(f"{counts[key]} {key.lower().replace('_', ' ')}")
    out.append("\n" + " · ".join(bits), style=DIM)
    return out


def provenance_detail(data: dict[str, Any], *, show_meta: bool = True) -> Text:
    """Selected slot: delivered vs semantic origin, header, timeline."""
    out = Text()
    at = data.get("at") or {}
    out.append(str(data.get("slot", "")), style=f"bold {BRIGHT}")
    out.append(f"  @ {at.get('release_id')}", style=MUTED)
    present = bool(data.get("present"))
    out.append("   present" if present else "   absent", style="#4ade80" if present else "#f87171")
    files = data.get("files") or []
    for f in files:
        header = f.get("header") or {}
        blob = f.get("blob") or {}
        out.append("\n\n")
        out.append(str(f.get("filename", "")), style=TEXT)
        out.append("\n\n  ")
        out.append("Delivered bytes   ", style=MUTED)
        out.append(str(f.get("delivered_release")), style=f"bold {BRIGHT}")
        out.append(f"   {f.get('delivered_tag') or ''}", style=DIM)
        out.append("\n  ")
        out.append("Semantic origin   ", style=MUTED)
        same = f.get("delivered_release") == f.get("semantic_origin_release")
        out.append(str(f.get("semantic_origin_release")), style=f"bold {BRIGHT}" if same else "bold #22d3ee")
        out.append(f"   {f.get('semantic_origin_tag') or ''}", style=DIM)
        if not same:
            out.append("   (header refreshed after semantic origin)", style=DIM)
        if isinstance(header, dict) and header.get("parsed"):
            out.append("\n\n  ")
            pairs = [
                ("create_by", header.get("create_by")),
                ("version", header.get("version")),
                ("date", header.get("date")),
                ("build_date", header.get("build_date")),
            ]
            for idx, (k, v) in enumerate(pairs):
                if idx:
                    out.append("    ")
                out.append(f"{k} ", style=DIM)
                out.append(str(v) if v not in (None, "") else "-", style=TEXT)
            if header.get("tool_name"):
                out.append("\n  ")
                out.append("tool ", style=DIM)
                out.append(str(header.get("tool_name")), style=MUTED)
        if show_meta:
            out.append("\n  ")
            out.append("sha256 ", style=DIM)
            out.append(str(blob.get("sha256") or "")[:16], style=DIM)
            out.append(f"   {blob.get('size')} bytes", style=DIM)
            out.append("   source ", style=DIM)
            out.append(str(f.get("source_rel_path") or "-"), style=DIM)
    if not files:
        out.append("\n\n  (no files at this revision)", style=DIM)
    timeline = data.get("timeline") or []
    if timeline:
        out.append("\n\n")
        out.append("Timeline", style=f"bold {MUTED}")
        op_colors = {
            "add": "#4ade80",
            "replace": "#fbbf24",
            "metadata_only": "#22d3ee",
            "remove": "#f87171",
            "inherit": "#64748b",
        }
        rel_w = max(12, max((len(str(ev.get("release_id", ""))) for ev in timeline), default=0) + 2)
        for ev in timeline:
            op = str(ev.get("op", ""))
            out.append("\n  ")
            out.append("● ", style=op_colors.get(op, MUTED))
            out.append(f"{str(ev.get('release_id', '')):<{rel_w}}", style=TEXT)
            out.append(f"{op:<15}", style=op_colors.get(op, MUTED))
            mat = str(ev.get("maturity", ""))
            out.append(f"{mat:<7}", style=MATURITY_COLORS.get(mat, MUTED))
            out.append(str(ev.get("created_at", ""))[:10], style=DIM)
    return out


def _num(v: Any) -> str:
    if isinstance(v, float):
        return f"{v:g}"
    return str(v)


def _bbox(b: Any) -> str:
    try:
        (x0, y0), (x1, y1) = b
        return f"[{_num(x0)}, {_num(y0)}] → [{_num(x1)}, {_num(y1)}]"
    except Exception:
        return str(b)


def _pin_shapes(shapes: Any) -> str:
    try:
        return "; ".join(f"{layer} {rect}" for layer, rect in shapes)
    except Exception:
        return str(shapes)


def _append_unified(out: Text, text_diff: Any, indent: str = "    ") -> None:
    td = text_diff or {}
    unified = td.get("unified_diff") or ""
    if not unified:
        return
    for line in unified.splitlines():
        if line.startswith("---") or line.startswith("+++"):
            continue
        out.append("\n" + indent)
        if line.startswith("@@"):
            out.append(line, style="#60a5fa")
        elif line.startswith("+"):
            out.append(line, style="#4ade80")
        elif line.startswith("-"):
            out.append(line, style="#f87171")
        else:
            out.append(line, style=MUTED)


def _fmt_summary_value(v: Any) -> str:
    if isinstance(v, list):
        return ", ".join(str(x) for x in v) or "∅"
    if isinstance(v, dict):
        return ", ".join(f"{k}={str(x).strip()}" for k, x in v.items()) or "∅"
    return str(v)


def diff_detail(diff: dict[str, Any], view: str, corner: str = "-") -> Text:
    kind = diff.get("kind", "unknown")
    out = Text()
    out.append("▸ ", style="#38bdf8")
    out.append(view.upper(), style="bold #fbbf24")
    if corner and corner != "-":
        out.append(f"  {corner}", style=MUTED)
    if kind == "metadata_only":
        out.append("   Header refresh", style=f"bold {TEXT}")
        before = diff.get("header_before") or {}
        after = diff.get("header_after") or {}
        out.append("\n    ")
        out.append(f"{'field':<12}{'before':<28}after", style=MUTED)
        for field in ("create_by", "date", "tool_name", "version", "build_date", "tag"):
            b, a = before.get(field), after.get(field)
            changed = b != a
            out.append("\n    ")
            out.append(f"{field:<12}", style=DIM)
            bs = str(b) if b not in (None, "") else "-"
            as_ = str(a) if a not in (None, "") else "-"
            out.append(f"{bs:<28}", style="#f87171" if changed else DIM)
            out.append(as_, style="bold #4ade80" if changed else DIM)
        out.append("\n    ")
        out.append(
            f"delivered {diff.get('delivered_release_before')} → {diff.get('delivered_release_after')}"
            f"    raw {str(diff.get('raw_sha256_before') or '')[:10]} → {str(diff.get('raw_sha256_after') or '')[:10]}",
            style=DIM,
        )
    elif kind == "lef":
        td = diff.get("text_diff") or {}
        out.append("   Structure diff", style=f"bold {TEXT}")
        out.append(f"    +{td.get('added_lines', 0)} / −{td.get('removed_lines', 0)} lines", style=DIM)
        if diff.get("size_changed"):
            out.append(f"\n    SIZE  {diff.get('size_before')} → {diff.get('size_after')}", style=TEXT)
        for pin in diff.get("changed_pins") or []:
            out.append(f"\n    PIN {pin.get('pin')}   ", style=f"bold {TEXT}")
            out.append(_pin_shapes(pin.get("before")), style="#f87171")
            out.append("  →  ", style=DIM)
            out.append(_pin_shapes(pin.get("after")), style="#4ade80")
        for obs in diff.get("obs_changes") or []:
            out.append(f"\n    OBS {obs.get('layer')}   ", style=f"bold {TEXT}")
            out.append(f"count {obs.get('count_before')} → {obs.get('count_after')}", style=TEXT)
            for rect in obs.get("added_rects") or []:
                out.append(f"   + RECT {rect}", style="#4ade80")
            for rect in obs.get("removed_rects") or []:
                out.append(f"   − RECT {rect}", style="#f87171")
        _append_unified(out, diff.get("text_diff"))
    elif kind == "nldm":
        out.append("   Liberty LUT diff", style=f"bold {TEXT}")
        out.append("\n    ")
        out.append("tables changed ", style=DIM)
        out.append(f"{diff.get('changed_tables_count', 0)} / {diff.get('total_tables_b', 0)}", style=f"bold {BRIGHT}")
        out.append("    max abs ", style=DIM)
        out.append(_num(diff.get("max_abs_delta", 0)), style=f"bold {BRIGHT}")
        out.append("    max rel ", style=DIM)
        out.append(f"{float(diff.get('max_rel_pct', 0) or 0):+.4g}%", style="bold #f87171")
        tables = diff.get("changed_tables") or []
        if tables:
            out.append("\n    ")
            out.append(f"{'table':<24}{'before':<18}{'after':<18}{'max abs':>9}{'max rel':>10}", style=MUTED)
            for t in tables:
                sb, sa = t.get("sample_before"), t.get("sample_after")
                fs = lambda v: ", ".join(_num(x) for x in v) if isinstance(v, list) else str(v)
                out.append("\n    ")
                out.append(f"{str(t.get('table')):<24}", style=TEXT)
                out.append(f"{fs(sb):<18}", style="#f87171")
                out.append(f"{fs(sa):<18}", style="#4ade80")
                out.append(f"{_num(t.get('max_abs_delta')):>9}", style=TEXT)
                out.append(f"{float(t.get('max_rel_pct', 0) or 0):+.4g}%".rjust(10), style="bold #fbbf24")
    elif kind == "gds":
        out.append("   Geometry XOR", style=f"bold {TEXT}")
        layers = diff.get("layer_diffs") or []
        layer_label = ", ".join(f"L{l.get('layer')}/{l.get('datatype')}" for l in layers) or "—"
        poly_label = ", ".join(
            f"{int(l.get('poly_count_delta', 0) or 0):+d} ({l.get('poly_count_before')} → {l.get('poly_count_after')})"
            for l in layers
        ) or "—"
        out.append("\n    ")
        out.append("Layer      ", style=DIM)
        out.append(layer_label, style=f"bold {BRIGHT}")
        out.append("      Polygons  ", style=DIM)
        out.append(poly_label, style=f"bold {BRIGHT}")
        out.append("\n    ")
        out.append("XOR Area   ", style=DIM)
        out.append(f"{_num(diff.get('total_xor_area_um2', 0))} um²", style="bold #fbbf24")
        if layers:
            out.append("      XOR BBox  ", style=DIM)
            out.append(_bbox(layers[0].get("xor_bbox")) + " um", style=TEXT)
        for l in layers[1:]:
            out.append(
                f"\n    {l.get('cell')}  L{l.get('layer')}/{l.get('datatype')}  "
                f"polys {l.get('poly_count_before')} → {l.get('poly_count_after')}  "
                f"xor {_num(l.get('xor_area_um2'))} um²  {_bbox(l.get('xor_bbox'))}",
                style=MUTED,
            )
        if diff.get("bbox_a") != diff.get("bbox_b"):
            out.append(f"\n    cell bbox  {_bbox(diff.get('bbox_a'))}  →  {_bbox(diff.get('bbox_b'))}", style=DIM)
    elif kind == "text":
        td = diff.get("text_diff") or {}
        out.append("   Header-stripped diff", style=f"bold {TEXT}")
        out.append(f"    +{td.get('added_lines', 0)} / −{td.get('removed_lines', 0)} lines", style=DIM)
        sb, sa = diff.get("summary_before"), diff.get("summary_after")
        if isinstance(sb, dict) and isinstance(sa, dict):
            chips = []
            for key in sorted(set(sb) | set(sa)):
                if sb.get(key) != sa.get(key):
                    chips.append((key, sb.get(key), sa.get(key)))
            for key, b, a in chips:
                out.append("\n    ")
                out.append(f"{key}: ", style=DIM)
                out.append(_fmt_summary_value(b), style="#f87171")
                out.append(" → ", style=DIM)
                out.append(_fmt_summary_value(a), style="#4ade80")
        _append_unified(out, diff.get("text_diff"))
    elif kind in ("db", "binary"):
        out.append("   Binary change (hash only)", style=f"bold {TEXT}")
        out.append("\n    ")
        out.append("sha256  ", style=DIM)
        out.append(
            f"{str(diff.get('raw_sha256_before') or '')[:12]} → {str(diff.get('raw_sha256_after') or '')[:12]}",
            style=TEXT,
        )
        out.append("    size  ", style=DIM)
        out.append(f"{diff.get('size_before')} → {diff.get('size_after')} bytes", style=TEXT)
    else:
        out.append(f"   {kind}", style=TEXT)
    return out


def _tui_slot_block(out: Text, slot: dict[str, Any]) -> None:
    view = str(slot.get("view") or str(slot.get("slot", "")).split(":", 1)[0])
    corner = str(slot.get("corner") or "-")
    status = str(slot.get("status", ""))
    added = slot.get("files_added") or []
    removed = slot.get("files_removed") or []
    if status in ("SLOT_ADDED", "SLOT_REMOVED") or added or removed:
        out.append("\n\n")
        out.append("▸ ", style="#38bdf8")
        out.append(view.upper(), style="bold #fbbf24")
        if corner != "-":
            out.append(f"  {corner}", style=MUTED)
        out.append("   ")
        out.append_text(status_text(status))
        for ref in added:
            out.append(f"\n    + {ref.get('filename')}", style="#4ade80")
        for ref in removed:
            out.append(f"\n    − {ref.get('filename')}", style="#f87171")
    for diff in slot.get("diffs") or []:
        out.append("\n\n")
        out.append_text(diff_detail(diff, view, corner))


def _tui_diff_aggregate(out: Text, g: dict[str, Any]) -> None:
    numeric = bool(g.get("has_numeric"))
    total = g.get("total")
    out.append("\n\n")
    out.append("▸ ", style="#38bdf8")
    out.append(str(g["view"]).upper(), style="bold #fbbf24")
    if total:
        out.append(f"   {g['changed']} / {total} corners changed", style=TEXT)
    else:
        out.append(f"   {g['changed']} corners changed", style=TEXT)
    out.append("\n   ")
    bits: list[tuple[str, str, str]] = []
    worst = g.get("worst")
    if numeric and worst is not None:
        bits.append(("worst", str(worst.get("corner") or "-"), "bold #fbbf24"))
        bits.append(("max rel", f"{g['max_rel']:+.4g}%", "bold #fbbf24"))
        bits.append(("max abs", f"{g['max_abs']:g}", TEXT))
    bits.append(("by status", str(g.get("breakdown") or "-"), MUTED))
    for i, (k, v, st) in enumerate(bits):
        if i:
            out.append("  ·  ", style="#334155")
        out.append(f"{k} ", style=DIM)
        out.append(v, style=st)
    ranked = g["ranked"]
    corner_w = max(12, max(len(str(s.get("corner") or "-")) for s in ranked) + 2)
    out.append(f"\n\n   Top {len(g['top'])} by ", style=DIM)
    out.append("max rel change" if numeric else "severity", style=MUTED)
    head = Text("\n   ")
    head.append("# ".ljust(4), style=f"bold {MUTED}")
    head.append("Corner".ljust(corner_w), style=f"bold {MUTED}")
    head.append("Status".ljust(15), style=f"bold {MUTED}")
    if numeric:
        head.append("Tables".ljust(9), style=f"bold {MUTED}")
        head.append("Max abs".rjust(9), style=f"bold {MUTED}")
        head.append("Max rel".rjust(10), style=f"bold {MUTED}")
    else:
        head.append("Change", style=f"bold {MUTED}")
    out.append_text(head)
    for i, s in enumerate(g["top"], start=1):
        line = Text("\n   ")
        line.append(f"{i}".ljust(4), style=DIM)
        line.append(str(s.get("corner") or s.get("slot")).ljust(corner_w), style=TEXT)
        line.append_text(_pad(status_text(str(s.get("status", ""))), 15))
        if numeric:
            line.append(corner_view.tables_label(s).ljust(9), style=MUTED)
            line.append(corner_view.abs_label(s).rjust(9), style=TEXT)
            line.append(corner_view.rel_label(s).rjust(10), style="bold #fbbf24")
        else:
            line.append(corner_view.tables_label(s), style=MUTED)
        out.append_text(line)
    if g["rest"]:
        out.append(f"\n   … +{len(g['rest'])} more changed corners (filter with p or inspect a single corner)", style=DIM)


def _tui_slot_one_liner(slot: dict[str, Any]) -> str:
    status = str(slot.get("status", ""))
    if status in ("ADDED", "REMOVED"):
        return status
    for diff in slot.get("diffs") or []:
        kind = str(diff.get("kind") or "")
        if kind == "nldm":
            tc = diff.get("changed_tables_count", 0)
            tb = diff.get("total_tables_b", 0)
            rel = float(diff.get("max_rel_pct", 0) or 0)
            abs_d = diff.get("max_abs_delta", 0)
            return f"{tc}/{tb} tables · max rel {rel:+.3g}% · Δ {_num(abs_d)}"
        if kind == "gds":
            return f"XOR {_num(diff.get('total_xor_area_um2', 0))} um²"
        if kind == "lef":
            if diff.get("size_changed"):
                return f"SIZE {diff.get('size_before')} → {diff.get('size_after')}"
            td = diff.get("text_diff") or {}
            if td:
                return f"+{td.get('added_lines', 0)} / -{td.get('removed_lines', 0)} lines"
            return "structure diff"
        if kind == "metadata_only":
            return "metadata only"
        if kind == "text":
            td = diff.get("text_diff") or {}
            return f"+{td.get('added_lines', 0)} / -{td.get('removed_lines', 0)} lines"
        if kind in ("db", "binary"):
            return f"binary {diff.get('size_before')} → {diff.get('size_after')} B"
    return status.lower() or "changed"


def _tui_slot_compact_line(out: Text, slot: dict[str, Any]) -> None:
    view = str(slot.get("view") or str(slot.get("slot", "")).split(":", 1)[0])
    corner = str(slot.get("corner") or "-")
    status = str(slot.get("status", ""))
    out.append("\n  ▸ ", style=DIM)
    out.append(view.upper().ljust(13), style=f"bold {TEXT}")
    if corner != "-":
        out.append(f"{corner:<14}", style=MUTED)
    st_color = "#4ade80" if status == "ADDED" else ("#f87171" if status == "REMOVED" else "#fbbf24")
    out.append(_tui_slot_one_liner(slot), style=st_color if status in ("ADDED", "REMOVED") else MUTED)


def diff_view(
    result: dict[str, Any],
    view_totals: Optional[dict[str, int]] = None,
    *,
    compact: bool = False,
) -> Text:
    out = Text()
    fr = result.get("from") or {}
    to = result.get("to") or {}
    summary = result.get("summary") or {}
    slots = result.get("slots") or []
    out.append("▌ ", style="#38bdf8")
    out.append(str(fr.get("release_id") or fr.get("ref") or "-"), style=f"bold {BRIGHT}")
    out.append(" → ", style=DIM)
    out.append(str(to.get("release_id") or to.get("ref") or "-"), style=f"bold {BRIGHT}")
    counters = [
        ("changed", summary.get("changed_slots", 0), "bold #fbbf24"),
        ("metadata only", summary.get("metadata_only_slots", 0), "bold #22d3ee"),
        ("added", summary.get("added_slots", 0), "bold #4ade80"),
        ("removed", summary.get("removed_slots", 0), "bold #f87171"),
    ]
    nonzero = [c for c in counters if c[1]] or [counters[0]]
    for name, count, style in nonzero:
        out.append("   ·   ", style="#334155")
        out.append(f"{count} {name}", style=style)
    views = short_views([str(s.get("view") or "") for s in slots], limit=9)
    if views:
        out.append(f"  ({views})", style=MUTED)
    if not slots:
        out.append("\n\n  No differences.", style=DIM)
    first_expanded = False
    for g in corner_view.group_diff_slots(slots, view_totals):
        if g["aggregate"]:
            _tui_diff_aggregate(out, g)
            first_expanded = True
        else:
            for slot in sorted(g["ranked"], key=lambda x: str(x.get("corner") or "")):
                if compact and first_expanded:
                    _tui_slot_compact_line(out, slot)
                else:
                    _tui_slot_block(out, slot)
                    first_expanded = True
    return out


def overview_view(
    row: Optional[dict[str, Any]],
    instance: Optional[str],
    revision_id: Optional[str],
    slot_count: int,
    base_release: Optional[str],
    param_filter: dict[str, str],
) -> Text:
    out = Text()
    if row is None:
        out.append("(no commit selected)", style=DIM)
        return out
    release = row.get("release")
    if not release:
        out.append("commit ", style=DIM)
        out.append(str(row.get("short", "")), style=TEXT)
        out.append("   (no release tag)\n", style=DIM)
        out.append(str(row.get("subject", "")), style=MUTED)
        return out
    out.append(str(release.get("release_id")), style=f"bold {BRIGHT}")
    gate_ok = bool(release.get("gate_passed"))
    out.append("    gate ", style=DIM)
    out.append("PASS" if gate_ok else "FAIL", style="bold #4ade80" if gate_ok else "bold #f87171")
    mat = release_maturity(release)
    if mat:
        out.append("    ")
        out.append(mat, style=f"bold {MATURITY_COLORS.get(mat, MUTED)}")
    for b in row.get("branches") or []:
        out.append(f"    [{b}]", style="bold #4ade80")
    out.append("\n\n")
    rows = [
        ("created", f"{str(release.get('created_at', ''))[:19].replace('T', ' ')}   by {release.get('author', '')}"),
        ("changed", f"{release.get('changed_instances', 0)} instance(s) · {release.get('changed_slots', 0)} slot(s)"),
        ("instances", str(release.get("instance_count", 0))),
    ]
    if release.get("description"):
        rows.append(("note", str(release.get("description"))))
    for k, v in rows:
        out.append(f"{k:<11}", style=DIM)
        out.append(v + "\n", style=TEXT)
    changed = release.get("changed") or []
    if changed:
        out.append("\n")
        out.append("Changed in this release", style=f"bold {MUTED}")
        for ch in changed:
            out.append("\n  ")
            out.append(str(ch.get("instance")), style=TEXT)
            m = str(ch.get("maturity", ""))
            out.append(f"  {m}", style=MATURITY_COLORS.get(m, MUTED))
            out.append("   ")
            out.append(", ".join(ch.get("slot_changes") or []), style=MUTED)
    out.append("\n\n")
    out.append("Selection", style=f"bold {MUTED}")
    out.append("\n  ")
    out.append("instance   ", style=DIM)
    out.append(str(instance), style=TEXT)
    out.append("\n  ")
    out.append("revision   ", style=DIM)
    out.append(str(revision_id or "-"), style=MUTED)
    out.append(f"   {slot_count} slots", style=DIM)
    if base_release:
        out.append("\n  ")
        out.append("base       ", style=DIM)
        out.append(str(base_release), style="bold #f472b6")
    if param_filter:
        out.append("\n  ")
        out.append("filter     ", style=DIM)
        out.append(" ".join(f"{k}={v}" for k, v in param_filter.items()), style="#fbbf24")
    out.append("\n\n")
    out.append(f"commit {str(row.get('short', ''))}  ·  {', '.join(row.get('tags') or []) or '-'}", style="#334155")
    return out


def slots_view(
    slots: dict[tuple[str, str], list[Any]],
    selected_slot: Optional[str],
    param_filter: dict[str, str],
) -> Text:
    out = Text()
    if param_filter:
        out.append("filter  ", style=DIM)
        out.append(" ".join(f"{k}={v}" for k, v in param_filter.items()) + "\n\n", style="#fbbf24")
    if not slots:
        out.append("(no slots)", style=DIM)
        return out
    grouped: dict[str, list[str]] = {}
    for view, corner in sorted(slots, key=lambda k: (view_key(k[0]), k[1])):
        grouped.setdefault(view, []).append(corner)
    for view, corners in grouped.items():
        out.append(f"{view:<9}", style=f"bold {TEXT}")
        out.append(f"{len(corners)} slot{'s' if len(corners) != 1 else ''}", style=DIM)
        files = sum(len(slots[(view, c)]) for c in corners)
        if files != len(corners):
            out.append(f" · {files} files", style=DIM)
        out.append("\n")
        shown = corners if len(corners) <= 12 else corners[:12]
        for corner in shown:
            key = f"{view}:{corner}"
            sel = key == selected_slot
            out.append("   ")
            out.append("▸ " if sel else "  ", style="bold #38bdf8")
            label = corner if corner != "-" else view
            out.append(label, style=f"bold {BRIGHT}" if sel else MUTED)
            n = len(slots[(view, corner)])
            if n > 1:
                out.append(f"  ({n} files)", style=DIM)
            out.append("\n")
        if len(corners) > 12:
            out.append(f"     … +{len(corners) - 12} more\n", style=DIM)
    out.append("\n[  /  ]  switch slot", style="#334155")
    return out
