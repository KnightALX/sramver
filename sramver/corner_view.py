"""Pure aggregation helpers for corner-heavy views (presentation only).

Used by the Dash web view and the Textual TUI so that views with hundreds of
corners collapse to one summary row / card, with exception-first drill-down.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional

VIEW_ORDER = ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"]

# provenance status priority (most important first)
PROV_PRIORITY = ["REMOVED", "MODIFIED", "ADDED", "METADATA_ONLY", "INHERITED"]
PROV_WORD = {
    "REMOVED": "removed",
    "MODIFIED": "modified",
    "ADDED": "added",
    "METADATA_ONLY": "metadata",
    "INHERITED": "inherited",
}

# diff slot status priority
DIFF_PRIORITY = ["SLOT_REMOVED", "CHANGED", "SLOT_ADDED", "METADATA_ONLY"]
DIFF_WORD = {
    "SLOT_REMOVED": "removed",
    "CHANGED": "changed",
    "SLOT_ADDED": "added",
    "METADATA_ONLY": "metadata",
}

MAX_CHANGED_INLINE = 5   # changed corners shown directly under a view row
DIFF_CARD_LIMIT = 3      # <= this many changed corners of a view -> individual cards
DIFF_TOP_N = 8           # rows in the Top-N table
EXPANDED_CHIP_LIMIT = 60 # chips shown when expanding inherited/remaining corners

_PROCESS_RE = re.compile(r"^([A-Za-z]+)")


def view_sort_key(view: str) -> tuple[int, str]:
    return (VIEW_ORDER.index(view) if view in VIEW_ORDER else len(VIEW_ORDER), view)


def process_group(corner: str) -> str:
    """PVT process prefix of a corner name, e.g. 'SS_0p9V_125C' -> 'SS'."""
    m = _PROCESS_RE.match(corner or "")
    return m.group(1).upper() if m else "OTHER"


def _counts(items: Iterable[str], order: list[str]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for s in items:
        counts[s] = counts.get(s, 0) + 1
    ordered = {k: counts[k] for k in order if counts.get(k)}
    for k in sorted(counts):
        if k not in ordered:
            ordered[k] = counts[k]
    return ordered


def summary_phrase(counts: dict[str, int], words: dict[str, str], total: Optional[int] = None) -> str:
    """'1 modified · 6 inherited' ; all-inherited -> '7 inherited'."""
    parts = [f"{n} {words.get(k, k.lower())}" for k, n in counts.items() if n]
    return " · ".join(parts)


def _distinct(values: Iterable[Any]) -> list[str]:
    out: list[str] = []
    for v in values:
        s = "" if v is None else str(v)
        if s and s not in out:
            out.append(s)
    return out


def _natural_key(text: str) -> list[Any]:
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", text)]


def release_summary(values: Iterable[Any]) -> str:
    """One release if uniform, otherwise 'latest / other' style short list."""
    vals = ["" if v is None else str(v) for v in values]
    distinct = _distinct(vals)
    if not distinct:
        return "—"
    if len(distinct) == 1:
        return distinct[0]
    freq: dict[str, int] = {}
    for v in vals:
        if v:
            freq[v] = freq.get(v, 0) + 1
    def _desc(v: str) -> tuple:
        return tuple((-x, "") if isinstance(x, int) else (0, x) for x in _natural_key(v))

    ranked = sorted(distinct, key=lambda v: (-freq[v], _desc(v)))
    # dominant first; show at most two labels
    rest = sorted(ranked[1:], key=_desc)
    if len(rest) == 1:
        return f"{ranked[0]}/{rest[0]}"
    return f"{ranked[0]}/{rest[0]}+{len(rest) - 1}"


def version_summary(rows: list[dict[str, Any]]) -> str:
    versions = _distinct(r.get("compiler_version") for r in rows)
    if not versions:
        return "—"
    if len(versions) == 1:
        return versions[0]
    # newest by header date if available
    dated = sorted(
        (r for r in rows if r.get("compiler_version")),
        key=lambda r: str(r.get("header_date") or ""),
    )
    newest = str(dated[-1].get("compiler_version")) if dated else versions[0]
    if len(versions) == 2:
        other = [v for v in versions if v != newest][0]
        return f"{newest}/{other}"
    return f"{newest}+{len(versions) - 1}"


def date_summary(rows: list[dict[str, Any]]) -> str:
    dates = sorted({str(r.get("header_date"))[:10] for r in rows if r.get("header_date")})
    if not dates:
        return "—"
    if len(dates) == 1:
        return dates[0]
    first, last = dates[0], dates[-1]
    if first[:4] == last[:4]:
        last = last[5:]
    return f"{first}…{last}"


def group_provenance_rows(
    rows: list[dict[str, Any]], max_changed: int = MAX_CHANGED_INLINE
) -> list[dict[str, Any]]:
    """Group per-slot provenance rows by view.

    Each group: view, total, multi (total > 1), counts, summary, delivered,
    origin, version, date, changed (sorted by priority), changed_shown,
    changed_more, inherited, inherited_groups (process prefix -> corners),
    all_inherited, rows.
    """
    by_view: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_view.setdefault(str(r.get("view")), []).append(r)
    groups: list[dict[str, Any]] = []
    for view in sorted(by_view, key=view_sort_key):
        items = sorted(by_view[view], key=lambda r: str(r.get("corner")))
        counts = _counts((str(r.get("status")) for r in items), PROV_PRIORITY)
        changed = [r for r in items if r.get("status") != "INHERITED"]
        changed.sort(
            key=lambda r: (
                PROV_PRIORITY.index(r["status"]) if r.get("status") in PROV_PRIORITY else 99,
                str(r.get("corner")),
            )
        )
        inherited = [r for r in items if r.get("status") == "INHERITED"]
        inh_groups: dict[str, list[dict[str, Any]]] = {}
        for r in inherited:
            inh_groups.setdefault(process_group(str(r.get("corner"))), []).append(r)
        groups.append(
            {
                "view": view,
                "total": len(items),
                "multi": len(items) > 1,
                "counts": counts,
                "summary": summary_phrase(counts, PROV_WORD),
                "delivered": release_summary(r.get("delivered_release") for r in items),
                "origin": release_summary(r.get("semantic_origin_release") for r in items),
                "version": version_summary(items),
                "date": date_summary(items),
                "changed": changed,
                "changed_shown": changed[:max_changed],
                "changed_more": changed[max_changed:],
                "inherited": inherited,
                "inherited_groups": dict(sorted(inh_groups.items())),
                "inherited_uniform": _uniform_label(inherited),
                "all_inherited": bool(items) and not changed,
                "rows": items,
            }
        )
    return groups


def _uniform_label(rows: list[dict[str, Any]]) -> str:
    if not rows:
        return ""
    bits = []
    rel = _distinct(r.get("delivered_release") for r in rows)
    if len(rel) == 1:
        bits.append(f"all {rel[0]}")
    elif rel:
        bits.append(f"{len(rel)} releases")
    ver = _distinct(r.get("compiler_version") for r in rows)
    if len(ver) == 1:
        bits.append(ver[0])
    elif ver:
        bits.append(f"{len(ver)} versions")
    return " · ".join(bits)


def slot_magnitude(slot: dict[str, Any]) -> tuple[float, float]:
    """(max_rel_pct, max_abs_delta) across the slot's diffs; 0 when not numeric."""
    rel = 0.0
    absd = 0.0
    for d in slot.get("diffs") or []:
        kind = d.get("kind")
        if kind == "nldm":
            rel = max(rel, abs(float(d.get("max_rel_pct") or 0)))
            absd = max(absd, abs(float(d.get("max_abs_delta") or 0)))
        elif kind == "gds":
            absd = max(absd, abs(float(d.get("total_xor_area_um2") or 0)))
        elif kind in ("text", "lef"):
            td = d.get("text_diff") or {}
            absd = max(absd, float((td.get("added_lines") or 0) + (td.get("removed_lines") or 0)))
    return rel, absd


def rank_diff_slots(slots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sort by status severity, then by relative change magnitude (desc)."""
    def key(slot: dict[str, Any]):
        status = str(slot.get("status", ""))
        pri = DIFF_PRIORITY.index(status) if status in DIFF_PRIORITY else len(DIFF_PRIORITY)
        rel, absd = slot_magnitude(slot)
        return (pri, -rel, -absd, str(slot.get("corner", "")))
    return sorted(slots, key=key)


def group_diff_slots(
    slots: list[dict[str, Any]],
    view_totals: Optional[dict[str, int]] = None,
    card_limit: int = DIFF_CARD_LIMIT,
    top_n: int = DIFF_TOP_N,
) -> list[dict[str, Any]]:
    """Group changed diff slots by view and decide card vs aggregate rendering."""
    by_view: dict[str, list[dict[str, Any]]] = {}
    for s in slots:
        view = str(s.get("view") or str(s.get("slot", "")).split(":", 1)[0])
        by_view.setdefault(view, []).append(s)
    groups: list[dict[str, Any]] = []
    for view in sorted(by_view, key=view_sort_key):
        items = by_view[view]
        ranked = rank_diff_slots(items)
        counts = _counts((str(s.get("status")) for s in items), DIFF_PRIORITY)
        numeric = [s for s in ranked if slot_magnitude(s)[0] or slot_magnitude(s)[1]]
        worst = numeric[0] if numeric else (ranked[0] if ranked else None)
        max_rel = max((slot_magnitude(s)[0] for s in items), default=0.0)
        max_abs = 0.0
        for s in items:
            for d in s.get("diffs") or []:
                if d.get("kind") == "nldm":
                    max_abs = max(max_abs, abs(float(d.get("max_abs_delta") or 0)))
        total = (view_totals or {}).get(view)
        groups.append(
            {
                "view": view,
                "changed": len(items),
                "total": total,
                "aggregate": len(items) > card_limit,
                "counts": counts,
                "breakdown": summary_phrase(counts, DIFF_WORD),
                "ranked": ranked,
                "top": ranked[:top_n],
                "rest": ranked[top_n:],
                "worst": worst,
                "max_rel": max_rel,
                "max_abs": max_abs,
                "has_numeric": bool(numeric) and any(
                    d.get("kind") == "nldm" for s in items for d in (s.get("diffs") or [])
                ),
            }
        )
    return groups


def tables_label(slot: dict[str, Any]) -> str:
    for d in slot.get("diffs") or []:
        if d.get("kind") == "nldm":
            return f"{d.get('changed_tables_count', 0)} / {d.get('total_tables_b', 0)}"
        if d.get("kind") == "gds":
            return f"xor {d.get('total_xor_area_um2', 0)} um²"
        if d.get("kind") in ("text", "lef"):
            td = d.get("text_diff") or {}
            return f"+{td.get('added_lines', 0)}/−{td.get('removed_lines', 0)}"
        if d.get("kind") == "metadata_only":
            return "header"
    return "—"


def rel_label(slot: dict[str, Any]) -> str:
    for d in slot.get("diffs") or []:
        if d.get("kind") == "nldm":
            return f"{float(d.get('max_rel_pct', 0) or 0):+.4g}%"
    return "—"


def abs_label(slot: dict[str, Any]) -> str:
    for d in slot.get("diffs") or []:
        if d.get("kind") == "nldm":
            v = d.get("max_abs_delta", 0)
            return f"{v:g}" if isinstance(v, float) else str(v)
    return "—"
