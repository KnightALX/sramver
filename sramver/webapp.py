"""Read-only Dash web view over the sramver v2 release tree query layer.

Presentation layer redesigned for clarity (compact top bar, Git DAG with
maturity colours, provenance matrix, change-focused diff cards).  All query
functions, component ids and callback contracts of rev2 are preserved.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, quote, urlencode

try:
    import numpy  # noqa: F401  # avoid lazy-import thread race in Dash/Plotly
except ImportError:
    pass

import plotly.graph_objects as go
from dash import Dash, Input, Output, State, ctx, dcc, html
from dash.exceptions import PreventUpdate

from .blobstore import DirectoryCasStore
from .index import diff_instance, provenance, resolve_instance_state
from .spec import ConfigError, load_spec
from .store import GitStore, GitStoreError
from .tree import build_instance_lineage, build_tree
from .workspace import (
    WorkspaceError,
    WorkspaceSpec,
    build_overview,
    discover_projects,
    load_workspace,
    resolve_project_ref,
)
from . import corner_view

LANE_PALETTE = (
    "#2563eb",
    "#d97706",
    "#16a34a",
    "#7c3aed",
    "#dc2626",
    "#0891b2",
    "#be185d",
    "#4d7c0f",
)

MATURITY_COLORS = {
    "early": "#94a3b8",
    "pre": "#3b82f6",
    "rel": "#22c55e",
    "eco": "#f97316",
}
MATURITY_RANK = {"early": 0, "pre": 1, "rel": 2, "eco": 3}

VIEW_ORDER = ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"]
VIEW_VALUES = ["all", "avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"]

STATUS_STYLE = {
    "MODIFIED": ("#b45309", "#fef3c7"),
    "CHANGED": ("#b45309", "#fef3c7"),
    "ADDED": ("#15803d", "#dcfce7"),
    "SLOT_ADDED": ("#15803d", "#dcfce7"),
    "METADATA_ONLY": ("#0e7490", "#cffafe"),
    "REMOVED": ("#b91c1c", "#fee2e2"),
    "SLOT_REMOVED": ("#b91c1c", "#fee2e2"),
    "INHERITED": ("#94a3b8", "transparent"),
}

FONT = "Inter, system-ui, -apple-system, 'Segoe UI', sans-serif"
MONO = "'JetBrains Mono', ui-monospace, 'DejaVu Sans Mono', monospace"

C_TEXT = "#0f172a"
C_MUTED = "#64748b"
C_FAINT = "#94a3b8"
C_LINE = "#e5e9f0"
C_BG = "#f5f7fa"

_MONO_STYLE = {"fontFamily": MONO, "fontSize": "12px"}

_HEADER_FIELDS = (
    "create_by",
    "date",
    "tool_name",
    "version",
    "build_date",
    "tag",
    "parsed",
)


def _resolve_blob_store(repo: Path | str, explicit: Optional[str] = None) -> Path:
    if explicit:
        return Path(explicit)
    env = os.environ.get("SRAMVER_BLOB_STORE")
    if env:
        return Path(env)
    store = GitStore(repo)
    cfg = store.read_local_config()
    value = cfg.get("blob_store")
    if isinstance(value, str) and value:
        return Path(value)
    raise ValueError(
        "blob store not configured; pass --blob-store or set SRAMVER_BLOB_STORE"
    )


def _view_sort_key(view: str) -> tuple[int, str]:
    return (VIEW_ORDER.index(view) if view in VIEW_ORDER else len(VIEW_ORDER), view)


def _short_views(views: list[str], limit: int = 4) -> str:
    views = sorted(dict.fromkeys(views), key=_view_sort_key)
    if not views:
        return ""
    if len(views) > limit:
        return ", ".join(views[: limit - 1]) + f" +{len(views) - limit + 1}"
    return ", ".join(views)


def _release_maturity(release: dict[str, Any]) -> Optional[str]:
    changed = release.get("changed") or []
    mats = [c.get("maturity") for c in changed if c.get("maturity")]
    if not mats:
        mats = list((release.get("maturity_counts") or {}).keys())
    if not mats:
        return None
    return max(mats, key=lambda m: MATURITY_RANK.get(m, -1))


def _lane_branches(commits: list[dict[str, Any]]) -> dict[int, str]:
    """Map each lane to a branch label (branch tip, else most frequent branch)."""
    labels: dict[int, str] = {}
    for row in commits:
        lane = int(row.get("lane", 0) or 0)
        for b in row.get("branches") or []:
            labels.setdefault(lane, str(b))
    return labels


def build_release_figure(
    tree_data: dict[str, Any], selected: Optional[str] = None
) -> go.Figure:
    """Compact Git DAG: oldest on the left, one swim lane per branch."""
    commits = list(tree_data.get("commits") or [])
    n = len(commits)
    index_by_hash = {row["hash"]: i for i, row in enumerate(commits)}

    def xpos(i: int) -> float:
        return float(n - 1 - i)

    edge_x: list[Optional[float]] = []
    edge_y: list[Optional[float]] = []
    shapes: list[dict[str, Any]] = []
    for i, row in enumerate(commits):
        for parent in row.get("parents") or []:
            j = index_by_hash.get(parent)
            if j is None:
                continue
            # keep rev2 edge trace data (invisible) for compatibility
            edge_x.extend([i, j, None])
            edge_y.extend([-row["lane"], -commits[j]["lane"], None])
            x0, y0 = xpos(j), -commits[j]["lane"]  # parent (older, left)
            x1, y1 = xpos(i), -row["lane"]  # child
            lane_color = LANE_PALETTE[int(row.get("lane", 0) or 0) % len(LANE_PALETTE)]
            if y0 == y1:
                path = f"M {x0},{y0} L {x1},{y1}"
                color = lane_color
            else:
                # branch / merge: smooth curve leaving the parent lane
                color = LANE_PALETTE[int(commits[j].get("lane", 0) or 0) % len(LANE_PALETTE)]
                if commits[j]["lane"] == row["lane"]:
                    color = lane_color
                dx = (x1 - x0) * 0.55
                path = f"M {x0},{y0} C {x0 + dx},{y0} {x1 - dx},{y1} {x1},{y1}"
            shapes.append(
                dict(
                    type="path",
                    path=path,
                    xref="x",
                    yref="y",
                    line=dict(color=color, width=2.4),
                    layer="below",
                )
            )

    nodes_x: list[float] = []
    nodes_y: list[int] = []
    colors: list[str] = []
    symbols: list[str] = []
    sizes: list[int] = []
    line_colors: list[str] = []
    line_widths: list[float] = []
    texts: list[str] = []
    hovers: list[str] = []
    custom: list[Any] = []
    annotations: list[dict[str, Any]] = []

    lanes = sorted({int(r.get("lane", 0) or 0) for r in commits}) or [0]

    for i, row in enumerate(commits):
        lane = int(row.get("lane", 0) or 0)
        release_id = row.get("release_id")
        is_release = bool(row.get("is_release"))
        release = row.get("release") or {}
        nodes_x.append(xpos(i))
        nodes_y.append(-lane)
        maturity = _release_maturity(release) if is_release else None
        if is_release:
            colors.append(MATURITY_COLORS.get(maturity or "", LANE_PALETTE[lane % len(LANE_PALETTE)]))
        else:
            colors.append("#cbd5e1")
        symbols.append("diamond" if is_release else "circle")
        is_sel = bool(selected) and release_id == selected
        sizes.append((17 if is_release else 10) if is_sel else (13 if is_release else 8))
        line_colors.append("#0f172a" if is_sel else "#ffffff")
        line_widths.append(2.5 if is_sel else 1.5)
        label = release_id if release_id else ("init" if not row.get("parents") else row.get("short", row["hash"][:7]))
        branch_list = [str(b) for b in (row.get("branches") or []) if str(b)]
        weight = "700" if is_sel else "500"
        color = C_TEXT if is_release else C_FAINT
        texts.append(f"<span style='color:{color};font-weight:{weight}'>{label}</span>")
        custom.append(release_id or "")

        # subtitle kept in hover tooltip only to keep the DAG clean and scannable

        short = row.get("short", row["hash"][:7])
        branches = ", ".join(row.get("branches") or []) or "-"
        tags = ", ".join(row.get("tags") or []) or "-"
        hover_lines: list[str] = []
        if release_id:
            hover_lines.append(f"<b>{release_id}</b>  ·  release/{release_id}")
        hover_lines.append(f"{short} {row.get('subject', '')}".strip())
        hover_lines.append(f"{row.get('date', '')} · {row.get('author', '')}")
        if branches != "-" or tags != "-":
            hover_lines.append(f"branches: {branches} · tags: {tags}")
        if release_id and release:
            gate = "PASS" if release.get("gate_passed") else "FAIL"
            mats = ", ".join(
                f"{k}×{v}" for k, v in sorted((release.get("maturity_counts") or {}).items())
            )
            hover_lines.append(
                "gate: {} · instances: {} · changed: {} · slots: {}".format(
                    gate,
                    release.get("instance_count", 0),
                    release.get("changed_instances", 0),
                    release.get("changed_slots", 0),
                )
            )
            if mats:
                hover_lines.append(f"maturity: {mats}")
            if release.get("description"):
                hover_lines.append(f"{release.get('description')}")
            hover_lines.append("<i>click to inspect</i>")
        hovers.append("<br>".join(hover_lines))

    # branch labels: next to each branch tip (lane labels are ambiguous when a
    # branch continues on the trunk lane)
    tip_rows: dict[str, int] = {}
    for i, row in enumerate(commits):
        for b in row.get("branches") or []:
            tip_rows.setdefault(str(b), i)
    for b, i in tip_rows.items():
        lane = int(commits[i].get("lane", 0) or 0)
        annotations.append(
            dict(
                x=xpos(i),
                y=-lane,
                text=f"<b>{b}</b>",
                showarrow=False,
                xanchor="center",
                yshift=-22,
                font=dict(size=11, color=LANE_PALETTE[lane % len(LANE_PALETTE)], family=FONT),
            )
        )

    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=edge_x,
            y=edge_y,
            mode="lines",
            line=dict(color="rgba(0,0,0,0)", width=0),
            opacity=0,
            hoverinfo="skip",
            showlegend=False,
            connectgaps=False,
        )
    )
    fig.add_trace(
        go.Scatter(
            x=nodes_x,
            y=nodes_y,
            mode="markers+text",
            text=texts,
            textposition="top center",
            textfont=dict(size=12, family=FONT),
            hovertext=hovers,
            hovertemplate="%{hovertext}<extra></extra>",
            hoverinfo="text",
            customdata=custom,
            marker=dict(
                color=colors,
                symbol=symbols,
                size=sizes,
                line=dict(color=line_colors, width=line_widths),
            ),
            showlegend=False,
            cliponaxis=False,
        )
    )
    max_lane = max(lanes) if lanes else 0
    fig.update_layout(
        height=148 if max_lane == 0 else 148 + 36 * max_lane,
        margin=dict(l=56, r=32, t=24, b=22),
        plot_bgcolor="#ffffff",
        paper_bgcolor="#ffffff",
        shapes=shapes,
        annotations=annotations,
        hoverlabel=dict(bgcolor="#0f172a", font=dict(color="#f8fafc", size=11.5, family=FONT)),
        xaxis=dict(
            showgrid=False,
            zeroline=False,
            showticklabels=False,
            visible=False,
            range=[-0.5, max(n - 1, 0) + 1.1],
        ),
        yaxis=dict(
            showgrid=False,
            zeroline=False,
            showticklabels=False,
            visible=False,
            range=[-max_lane - 0.55, 0.75],
        ),
    )
    return fig


def _kpi(label: str, value: str, accent: str = "#e2e8f0") -> html.Div:
    return html.Div(
        style={
            "backgroundColor": "#f8fafc",
            "border": "1px solid #e8edf3",
            "borderLeft": f"3px solid {accent}",
            "borderRadius": "6px",
            "padding": "6px 12px",
            "minWidth": "120px",
        },
        children=[
            html.Div(label, style={"fontSize": "11px", "color": C_MUTED}),
            html.Div(
                value,
                style={
                    "fontSize": "13.5px",
                    "fontWeight": "600",
                    "color": C_TEXT,
                    "marginTop": "2px",
                    "fontFamily": MONO,
                },
            ),
        ],
    )


def _badge(text: str, fg: str, bg: str, mono: bool = True) -> html.Span:
    return html.Span(
        text,
        style={
            "display": "inline-block",
            "fontSize": "11px",
            "fontWeight": "700",
            "color": fg,
            "backgroundColor": bg,
            "borderRadius": "4px",
            "padding": "1px 7px",
            "fontFamily": MONO if mono else FONT,
            "letterSpacing": "0.2px",
            "whiteSpace": "nowrap",
        },
    )


def _view_badge(view: str) -> html.Span:
    return _badge(view.upper(), "#92400e", "#fef3c7")


def _status_badge(status: str) -> html.Span:
    fg, bg = STATUS_STYLE.get(status, (C_MUTED, "#f1f5f9"))
    label = {"SLOT_ADDED": "ADDED", "SLOT_REMOVED": "REMOVED"}.get(status, status)
    return _badge(label, fg, bg if bg != "transparent" else "#f1f5f9")


def _fmt_num(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:g}"
    return str(value)


def _fmt_bbox(bbox: Any) -> str:
    try:
        (x0, y0), (x1, y1) = bbox
        return f"[{_fmt_num(x0)}, {_fmt_num(y0)}] → [{_fmt_num(x1)}, {_fmt_num(y1)}]"
    except Exception:
        return str(bbox)


def _colored_diff(text_diff: Any) -> Optional[html.Div]:
    td = text_diff or {}
    unified = td.get("unified_diff") or ""
    if not unified:
        return None
    rows: list[Any] = []
    for line in unified.splitlines():
        if line.startswith("---") or line.startswith("+++"):
            continue
        style = {
            "fontFamily": MONO,
            "fontSize": "12px",
            "whiteSpace": "pre",
            "padding": "1px 10px",
            "lineHeight": "1.55",
            "color": "#334155",
        }
        if line.startswith("@@"):
            style.update({"color": "#2563eb", "backgroundColor": "#f8fafc"})
        elif line.startswith("+"):
            style.update({"color": "#166534", "backgroundColor": "#dcfce7"})
        elif line.startswith("-"):
            style.update({"color": "#991b1b", "backgroundColor": "#fee2e2"})
        rows.append(html.Div(line if line else " ", style=style))
    return html.Div(
        rows,
        style={
            "border": "1px solid #e8edf3",
            "borderRadius": "6px",
            "overflowX": "auto",
            "marginTop": "8px",
            "padding": "4px 0",
            "backgroundColor": "#ffffff",
        },
    )


def _delta_lines(text_diff: Any) -> str:
    td = text_diff or {}
    return f"+{td.get('added_lines', 0)} / −{td.get('removed_lines', 0)} lines"


def _th(text: str, align: str = "left") -> html.Th:
    return html.Th(
        text,
        style={
            "textAlign": align,
            "fontSize": "11px",
            "fontWeight": "600",
            "color": C_MUTED,
            "padding": "5px 10px",
            "borderBottom": f"1px solid {C_LINE}",
            "whiteSpace": "nowrap",
        },
    )


def _td(value: Any, mono: bool = False, color: str = C_TEXT, bold: bool = False, align: str = "left") -> html.Td:
    style: dict[str, Any] = {
        "padding": "5px 10px",
        "fontSize": "12.5px",
        "color": color,
        "textAlign": align,
        "borderBottom": "1px solid #f1f5f9",
        "whiteSpace": "nowrap",
    }
    if mono:
        style["fontFamily"] = MONO
        style["fontSize"] = "12px"
    if bold:
        style["fontWeight"] = "600"
    return html.Td(value, style=style)


def _table(headers: list[Any], rows: list[Any]) -> html.Table:
    return html.Table(
        style={"borderCollapse": "collapse", "width": "100%"},
        children=[html.Thead(html.Tr(headers)), html.Tbody(rows)],
    )


def _header_compare(diff: dict[str, Any]) -> html.Div:
    before = diff.get("header_before") or {}
    after = diff.get("header_after") or {}
    rows = []
    for field in _HEADER_FIELDS:
        b, a = before.get(field), after.get(field)
        changed = b != a
        rows.append(
            html.Tr(
                [
                    _td(field, mono=True, color=C_MUTED),
                    _td("—" if b in (None, "") else str(b), mono=True, color="#b91c1c" if changed else C_MUTED),
                    _td("—" if a in (None, "") else str(a), mono=True, color="#15803d" if changed else C_MUTED, bold=changed),
                ]
            )
        )
    return html.Div(
        [
            html.Div(
                [
                    html.Span("metadata_only", style={"fontWeight": "700", "color": "#0e7490"}),
                    html.Span(
                        "  · header only, semantic content unchanged",
                        style={"color": C_MUTED},
                    ),
                ],
                style={"fontSize": "12.5px", "marginBottom": "6px"},
            ),
            html.Div(
                _table([_th("Header field"), _th("Before"), _th("After")], rows),
                style={"maxWidth": "720px"},
            ),
            html.Div(
                [
                    html.Span(
                        f"delivered {diff.get('delivered_release_before')} → {diff.get('delivered_release_after')}",
                    ),
                    html.Span(
                        f"   raw sha {str(diff.get('raw_sha256_before') or '')[:10]} → "
                        f"{str(diff.get('raw_sha256_after') or '')[:10]}",
                        style={"fontFamily": MONO},
                    ),
                ],
                style={"fontSize": "11.5px", "color": C_FAINT, "marginTop": "6px"},
            ),
        ]
    )


def _card_title(view: str, kind_label: str, extra: Optional[str] = None) -> html.Div:
    children: list[Any] = [
        _view_badge(view),
        html.Span(kind_label, style={"fontWeight": "600", "fontSize": "13px", "color": C_TEXT}),
    ]
    if extra:
        children.append(html.Span(extra, style={"fontSize": "12px", "color": C_MUTED, "marginLeft": "auto"}))
    return html.Div(
        children,
        style={"display": "flex", "gap": "10px", "alignItems": "center", "marginBottom": "10px"},
    )


def _kpi_row(items: list[Any]) -> html.Div:
    return html.Div(items, style={"display": "flex", "gap": "10px", "flexWrap": "wrap"})


def _pin_shapes(shapes: Any) -> str:
    try:
        return "; ".join(f"{layer} {rect}" for layer, rect in shapes)
    except Exception:
        return str(shapes)


def _summary_chips(before: Any, after: Any) -> Optional[html.Div]:
    if not isinstance(before, dict) or not isinstance(after, dict):
        return None
    chips: list[Any] = []
    for key in sorted(set(before) | set(after)):
        b, a = before.get(key), after.get(key)
        if b == a:
            continue
        def fmt(v: Any) -> str:
            if isinstance(v, list):
                return ", ".join(str(x) for x in v) or "∅"
            if isinstance(v, dict):
                return ", ".join(f"{k}={str(x).strip()}" for k, x in v.items()) or "∅"
            return str(v)
        chips.append(
            html.Span(
                [
                    html.Span(f"{key}: ", style={"color": C_MUTED}),
                    html.Span(fmt(b), style={"color": "#b91c1c"}),
                    html.Span(" → ", style={"color": C_FAINT}),
                    html.Span(fmt(a), style={"color": "#15803d", "fontWeight": "600"}),
                ],
                style={
                    "fontSize": "12px",
                    "fontFamily": MONO,
                    "backgroundColor": "#f8fafc",
                    "border": "1px solid #e8edf3",
                    "borderRadius": "5px",
                    "padding": "2px 8px",
                },
            )
        )
    if not chips:
        return None
    return html.Div(chips, style={"display": "flex", "gap": "8px", "flexWrap": "wrap", "marginBottom": "4px"})


def _diff_detail_block(diff: dict[str, Any], view: str = "", corner: str = "-") -> html.Div:
    kind = diff.get("kind", "unknown")
    view = view or str(diff.get("view") or kind)
    parts: list[Any] = []
    corner_label = f"corner {corner}" if corner and corner != "-" else None
    if kind == "metadata_only":
        parts.append(_card_title(view, "Header refresh", corner_label))
        parts.append(_header_compare(diff))
    elif kind == "lef":
        parts.append(_card_title(view, "Structure diff", _delta_lines(diff.get("text_diff"))))
        rows: list[Any] = []
        if diff.get("size_changed"):
            rows.append(
                html.Tr([
                    _td("SIZE", mono=True, bold=True),
                    _td(f"{diff.get('size_before')} → {diff.get('size_after')}", mono=True),
                ])
            )
        for pin in diff.get("changed_pins") or []:
            rows.append(
                html.Tr([
                    _td(f"PIN {pin.get('pin')}", mono=True, bold=True),
                    _td(
                        [
                            html.Span(_pin_shapes(pin.get("before")), style={"color": "#b91c1c"}),
                            html.Span("  →  ", style={"color": C_FAINT}),
                            html.Span(_pin_shapes(pin.get("after")), style={"color": "#15803d"}),
                        ],
                        mono=True,
                    ),
                ])
            )
        for obs in diff.get("obs_changes") or []:
            detail: list[Any] = [
                html.Span(f"OBS count {obs.get('count_before')} → {obs.get('count_after')}"),
            ]
            for rect in obs.get("added_rects") or []:
                detail.append(html.Span(f"   + RECT {rect}", style={"color": "#15803d"}))
            for rect in obs.get("removed_rects") or []:
                detail.append(html.Span(f"   − RECT {rect}", style={"color": "#b91c1c"}))
            rows.append(
                html.Tr([
                    _td(f"OBS layer {obs.get('layer')}", mono=True, bold=True),
                    _td(detail, mono=True),
                ])
            )
        if rows:
            parts.append(
                html.Div(
                    _table([_th("Object"), _th("Change")], rows),
                    style={"maxWidth": "860px"},
                )
            )
        block = _colored_diff(diff.get("text_diff"))
        if block is not None:
            parts.append(block)
    elif kind == "nldm":
        parts.append(_card_title(view, "Liberty LUT diff", corner_label))
        parts.append(
            _kpi_row([
                _kpi(
                    "Tables changed",
                    f"{diff.get('changed_tables_count', 0)} / {diff.get('total_tables_b', 0)}",
                    "#2563eb",
                ),
                _kpi("Max abs delta", f"{_fmt_num(diff.get('max_abs_delta', 0))}", "#7c3aed"),
                _kpi("Max rel change", f"{float(diff.get('max_rel_pct', 0) or 0):+.4g}%", "#dc2626"),
            ])
        )
        rows = []
        for table in diff.get("changed_tables") or []:
            sb, sa = table.get("sample_before"), table.get("sample_after")
            fmt_s = lambda v: ", ".join(_fmt_num(x) for x in v) if isinstance(v, list) else str(v)
            rows.append(
                html.Tr([
                    _td(str(table.get("table")), mono=True, bold=True),
                    _td(fmt_s(sb), mono=True, color="#b91c1c"),
                    _td(fmt_s(sa), mono=True, color="#15803d"),
                    _td(_fmt_num(table.get("max_abs_delta")), mono=True, align="right"),
                    _td(f"{float(table.get('max_rel_pct', 0) or 0):+.4g}%", mono=True, align="right", bold=True),
                ])
            )
        if rows:
            parts.append(
                html.Div(
                    _table(
                        [_th("Table"), _th("Before (sample)"), _th("After (sample)"), _th("Max abs", "right"), _th("Max rel", "right")],
                        rows,
                    ),
                    style={"marginTop": "10px", "maxWidth": "900px"},
                )
            )
    elif kind == "gds":
        parts.append(_card_title(view, "Geometry XOR", f"top {diff.get('top_cell_b') or diff.get('top_cell_a')}"))
        layers = diff.get("layer_diffs") or []
        layer_label = ", ".join(f"L{l.get('layer')}/{l.get('datatype')}" for l in layers) or "—"
        poly_label = ", ".join(
            f"{int(l.get('poly_count_delta', 0) or 0):+d} ({l.get('poly_count_before')}→{l.get('poly_count_after')})"
            for l in layers
        ) or "—"
        bbox_label = _fmt_bbox(layers[0].get("xor_bbox")) if layers else "—"
        parts.append(
            _kpi_row([
                _kpi("Layer", layer_label, "#d97706"),
                _kpi("Polygons", poly_label, "#2563eb"),
                _kpi("XOR Area", f"{_fmt_num(diff.get('total_xor_area_um2', 0))} um²", "#dc2626"),
                _kpi("XOR BBox (um)", bbox_label, "#64748b"),
            ])
        )
        if len(layers) > 1 or any(l.get("cell") not in (None, diff.get("top_cell_b")) for l in layers):
            rows = [
                html.Tr([
                    _td(str(l.get("cell")), mono=True),
                    _td(f"{l.get('layer')}/{l.get('datatype')}", mono=True),
                    _td(f"{l.get('poly_count_before')} → {l.get('poly_count_after')}", mono=True),
                    _td(f"{_fmt_num(l.get('xor_area_um2'))} um²", mono=True),
                    _td(_fmt_bbox(l.get("xor_bbox")), mono=True),
                ])
                for l in layers
            ]
            parts.append(
                html.Div(
                    _table([_th("Cell"), _th("Layer"), _th("Polygons"), _th("XOR area"), _th("XOR bbox")], rows),
                    style={"marginTop": "10px"},
                )
            )
        if diff.get("bbox_a") != diff.get("bbox_b"):
            parts.append(
                html.Div(
                    f"cell bbox {_fmt_bbox(diff.get('bbox_a'))}  →  {_fmt_bbox(diff.get('bbox_b'))}",
                    style={"fontSize": "11.5px", "color": C_FAINT, "marginTop": "8px", "fontFamily": MONO},
                )
            )
    elif kind == "text":
        parts.append(_card_title(view, "Header-stripped diff", _delta_lines(diff.get("text_diff"))))
        chips = _summary_chips(diff.get("summary_before"), diff.get("summary_after"))
        if chips is not None:
            parts.append(chips)
        block = _colored_diff(diff.get("text_diff"))
        if block is not None:
            parts.append(block)
    elif kind in ("db", "binary"):
        parts.append(_card_title(view, "Binary change (hash only)"))
        parts.append(
            _kpi_row([
                _kpi(
                    "SHA-256",
                    f"{str(diff.get('raw_sha256_before') or '')[:12]} → {str(diff.get('raw_sha256_after') or '')[:12]}",
                    "#7c3aed",
                ),
                _kpi("Size (bytes)", f"{diff.get('size_before')} → {diff.get('size_after')}", "#64748b"),
            ])
        )
        parts.append(
            html.Div(
                f"source {diff.get('source_rel_path_before')} → {diff.get('source_rel_path_after')}",
                style={"fontSize": "11.5px", "color": C_FAINT, "marginTop": "8px"},
            )
        )
    else:
        parts.append(_card_title(view or kind, str(kind)))
        parts.append(
            html.Pre(
                json.dumps(diff, ensure_ascii=False, indent=2, sort_keys=True),
                style=_MONO_STYLE,
            )
        )
    return html.Div(parts)


def _slot_aggregate(result: dict[str, Any]) -> html.Details:
    slots = result.get("slots") or []
    grouped: dict[tuple[str, str], dict[str, int]] = {}
    for slot in slots:
        slot_key = str(slot.get("slot", ""))
        view = slot.get("view") or (slot_key.split(":", 1)[0] if ":" in slot_key else slot_key)
        corner = slot.get("corner") or (slot_key.split(":", 1)[1] if ":" in slot_key else "-")
        counts = grouped.setdefault((str(view), str(corner)), {})
        status = str(slot.get("status", ""))
        counts[status] = counts.get(status, 0) + 1
    children: list[Any] = []
    if slots:
        rows = [
            html.Tr(
                [
                    _td(view, mono=True),
                    _td(corner, mono=True, color=C_MUTED),
                    _td(", ".join(f"{name}={count}" for name, count in sorted(counts.items())), color=C_MUTED),
                ]
            )
            for (view, corner), counts in sorted(grouped.items(), key=lambda kv: (_view_sort_key(kv[0][0]), kv[0][1]))
        ]
        children.append(_table([_th("view"), _th("corner"), _th("status counts")], rows))
    by_view = (result.get("summary") or {}).get("by_view") or {}
    if by_view:
        children.append(
            html.Div(
                "by_view: "
                + "; ".join(
                    f"{view} {dict(sorted(counts.items()))}"
                    for view, counts in sorted(by_view.items())
                ),
                style={"fontSize": "11.5px", "color": C_MUTED, "marginTop": "4px"},
            )
        )
    return html.Details(
        [
            html.Summary(
                "Slot aggregate (view / corner)",
                style={"cursor": "pointer", "fontSize": "11.5px", "color": C_FAINT},
            ),
            html.Div(children, style={"marginTop": "6px"}),
        ],
        style={"marginTop": "10px"},
    )


def _slot_one_liner(slot: dict[str, Any]) -> str:
    status = str(slot.get("status", ""))
    if status == "ADDED":
        added = slot.get("files_added") or []
        return f"added ({len(added)} file{'s' if len(added) != 1 else ''})" if added else "added"
    if status == "REMOVED":
        removed = slot.get("files_removed") or []
        return f"removed ({len(removed)} file{'s' if len(removed) != 1 else ''})" if removed else "removed"
    for diff in slot.get("diffs") or []:
        kind = str(diff.get("kind") or "")
        if kind == "nldm":
            tc = diff.get("changed_tables_count", 0)
            tb = diff.get("total_tables_b", 0)
            rel = float(diff.get("max_rel_pct", 0) or 0)
            abs_d = diff.get("max_abs_delta", 0)
            return f"{tc}/{tb} tables · max rel {rel:+.3g}% · Δ {_fmt_num(abs_d)}"
        if kind == "gds":
            xor_a = diff.get("total_xor_area_um2", 0)
            layers = diff.get("layer_diffs") or []
            return f"XOR {_fmt_num(xor_a)} um²" + (f" · {len(layers)} layer{'s' if len(layers) != 1 else ''}" if layers else "")
        if kind == "lef":
            bits = []
            if diff.get("size_changed"):
                bits.append(f"SIZE {diff.get('size_before')} → {diff.get('size_after')}")
            pins = diff.get("changed_pins") or []
            if pins:
                bits.append(f"{len(pins)} pin{'s' if len(pins) != 1 else ''}")
            obs = diff.get("obs_changes") or []
            if obs:
                bits.append(f"{len(obs)} obs")
            if bits:
                return " · ".join(bits)
            dl = _delta_lines(diff.get("text_diff"))
            return dl or "structure changed"
        if kind == "metadata_only":
            hc = diff.get("header_diff") or diff.get("changes") or {}
            if isinstance(hc, dict) and hc:
                k, ch = next(iter(hc.items()))
                if isinstance(ch, dict):
                    return f"metadata only · {k}: {ch.get('before')} → {ch.get('after')}"
            return "metadata only"
        if kind == "text":
            dl = _delta_lines(diff.get("text_diff"))
            return dl or "text changed"
        if kind in ("db", "binary"):
            return f"binary {diff.get('size_before')} → {diff.get('size_after')} B"
    return status.lower() or "changed"


def _slot_card(slot: dict[str, Any], default_open: bool = False) -> html.Details:
    status = str(slot.get("status", ""))
    view = str(slot.get("view") or str(slot.get("slot", "")).split(":", 1)[0])
    corner = str(slot.get("corner") or "-")
    body: list[Any] = []
    added = slot.get("files_added") or []
    removed = slot.get("files_removed") or []
    if added or removed:
        body.append(
            html.Div(
                "files: "
                + " / ".join(
                    [f"+{a.get('filename')}" for a in added]
                    + [f"-{r.get('filename')}" for r in removed]
                ),
                style={"fontSize": "12px", "color": C_MUTED, "marginBottom": "4px"},
            )
        )
    for diff in slot.get("diffs") or []:
        body.append(_diff_detail_block(diff, view=view, corner=corner))
    summary_items: list[Any] = [_view_badge(view)]
    if corner != "-":
        summary_items.append(
            html.Span(corner, style={"fontFamily": MONO, "fontSize": "12px", "color": C_TEXT, "fontWeight": "600"})
        )
    if status not in ("CHANGED",):
        summary_items.append(_status_badge(status))
    summary_items.append(
        html.Span(_slot_one_liner(slot), style={"fontFamily": MONO, "fontSize": "12px", "color": C_MUTED})
    )
    return html.Details(
        open=default_open,
        style={
            "backgroundColor": "#ffffff",
            "border": f"1px solid {C_LINE}",
            "borderRadius": "8px",
            "padding": "8px 14px",
            "marginTop": "6px",
        },
        children=[
            html.Summary(
                summary_items,
                style={
                    "cursor": "pointer",
                    "display": "flex",
                    "gap": "8px",
                    "alignItems": "center",
                    "flexWrap": "wrap",
                    "userSelect": "none",
                },
            ),
            html.Div(body, style={"marginTop": "10px", "paddingTop": "8px", "borderTop": "1px solid #f1f5f9"}),
        ],
    )


def _kpi(label: str, value: Any, color: str = C_TEXT) -> html.Div:
    return html.Div(
        [
            html.Div(label, style={"fontSize": "10.5px", "color": C_FAINT, "letterSpacing": "0.02em"}),
            html.Div(value, style={"fontSize": "13px", "fontWeight": "600", "color": color, "fontFamily": MONO, "marginTop": "1px"}),
        ],
        style={"minWidth": "120px"},
    )


def _diff_rank_table(slots: list[dict[str, Any]], numeric: bool) -> html.Div:
    if numeric:
        headers = [_th("#"), _th("Corner"), _th("Status"), _th("Tables"), _th("Max abs"), _th("Max rel")]
    else:
        headers = [_th("#"), _th("Corner"), _th("Status"), _th("Change")]
    rows = []
    for idx, s in enumerate(slots, start=1):
        status = str(s.get("status", ""))
        corner = str(s.get("corner") or "-")
        cells = [
            _td(str(idx), color=C_FAINT),
            _td(corner if corner != "-" else str(s.get("slot", "")), mono=True),
            _td(_status_badge(status) if status != "CHANGED" else html.Span("CHANGED", style={"color": "#b45309", "fontSize": "11.5px", "fontWeight": "600"})),
        ]
        if numeric:
            rel = corner_view.rel_label(s)
            cells += [
                _td(corner_view.tables_label(s), mono=True, color=C_MUTED),
                _td(corner_view.abs_label(s), mono=True),
                _td(rel, mono=True, bold=True, color="#b45309" if rel != "—" else C_FAINT),
            ]
        else:
            cells.append(_td(corner_view.tables_label(s), mono=True, color=C_MUTED))
        rows.append(html.Tr(cells))
    return _table(headers, rows)


def _diff_aggregate_card(group: dict[str, Any], single_corner_hint: bool = True) -> html.Div:
    view = str(group["view"])
    total = group.get("total")
    changed = int(group["changed"])
    numeric = bool(group.get("has_numeric"))
    title_bits: list[Any] = [
        html.Span(view.upper(), style={"fontWeight": "700", "fontSize": "13px", "fontFamily": MONO}),
        html.Span(
            f"  ·  {changed} / {total} corners changed" if total else f"  ·  {changed} corners changed",
            style={"fontSize": "12.5px", "color": C_MUTED},
        ),
    ]
    kpis: list[Any] = []
    worst = group.get("worst")
    if numeric and worst is not None:
        kpis.append(_kpi("worst corner", str(worst.get("corner") or "-"), "#b45309"))
        kpis.append(_kpi("max rel change", f"{group['max_rel']:+.4g}%", "#b45309"))
        kpis.append(_kpi("max abs delta", f"{group['max_abs']:g}"))
    kpis.append(_kpi("by status", group.get("breakdown") or "—", C_MUTED))
    children: list[Any] = [
        html.Div(title_bits, style={"display": "flex", "alignItems": "baseline", "gap": "4px"}),
        html.Div(kpis, style={"display": "flex", "gap": "28px", "flexWrap": "wrap", "marginTop": "8px"}),
        html.Div(
            [html.Span(f"Top {len(group['top'])} by ", style={"color": C_FAINT}),
             html.Span("max rel change" if numeric else "severity", style={"color": C_MUTED, "fontWeight": "600"})],
            style={"fontSize": "11.5px", "margin": "10px 0 4px 0"},
        ),
        _diff_rank_table(group["top"], numeric),
    ]
    rest = group.get("rest") or []
    if rest:
        remaining: list[Any] = [
            html.Div(
                [
                    html.Span(
                        str(s.get("corner") or s.get("slot")),
                        title=f"{s.get('status')} · {corner_view.rel_label(s)}",
                        style={
                            "fontFamily": MONO, "fontSize": "11.5px", "color": C_MUTED,
                            "backgroundColor": "#f8fafc", "border": "1px solid #e8edf3",
                            "borderRadius": "4px", "padding": "1px 7px",
                        },
                    )
                    for s in rest[: corner_view.EXPANDED_CHIP_LIMIT]
                ],
                style={"display": "flex", "flexWrap": "wrap", "gap": "5px"},
            )
        ]
        if len(rest) > corner_view.EXPANDED_CHIP_LIMIT:
            remaining.append(
                html.Div(f"showing first {corner_view.EXPANDED_CHIP_LIMIT} of {len(rest)}", style={"fontSize": "11px", "color": C_FAINT, "marginTop": "4px"})
            )
        if single_corner_hint:
            remaining.append(
                html.Div(
                    "Pick one corner in the Corner selector above to open its full structured diff.",
                    style={"fontSize": "11px", "color": C_FAINT, "marginTop": "4px"},
                )
            )
        children.append(
            html.Details(
                [
                    html.Summary(
                        f"+{len(rest)} more changed corners",
                        style={"cursor": "pointer", "fontSize": "12px", "color": C_MUTED},
                    ),
                    html.Div(remaining, style={"marginTop": "6px"}),
                ],
                style={"marginTop": "6px"},
            )
        )
    children.append(
        html.Details(
            [
                html.Summary("full cards", style={"cursor": "pointer", "fontSize": "11px", "color": C_FAINT}),
                html.Div([_slot_card(s) for s in group["ranked"]]),
            ],
            style={"marginTop": "4px"},
        )
    )
    return html.Div(
        children,
        style={
            "backgroundColor": "#ffffff",
            "border": f"1px solid {C_LINE}",
            "borderLeft": "3px solid #d97706",
            "borderRadius": "8px",
            "padding": "10px 14px",
            "marginTop": "8px",
        },
    )


def _diff_cards(result: dict[str, Any], view_totals: Optional[dict[str, int]] = None) -> html.Div:
    summary = result.get("summary") or {}
    from_ref = result.get("from") or {}
    to_ref = result.get("to") or {}
    slots = result.get("slots") or []
    from_label = from_ref.get("release_id") or from_ref.get("ref") or "-"
    to_label = to_ref.get("release_id") or to_ref.get("ref") or "-"

    changed_views = _short_views([str(s.get("view") or "") for s in slots], limit=9)
    chips: list[Any] = []
    counters = [
        ("changed", summary.get("changed_slots", 0), "#b45309"),
        ("metadata only", summary.get("metadata_only_slots", 0), "#0e7490"),
        ("added", summary.get("added_slots", 0), "#15803d"),
        ("removed", summary.get("removed_slots", 0), "#b91c1c"),
    ]
    nonzero = [c for c in counters if c[1]]
    if not nonzero:
        nonzero = [counters[0]]
    summary_children: list[Any] = [
        html.Span(str(from_label), style={"fontWeight": "600"}),
        html.Span(" → ", style={"color": C_FAINT}),
        html.Span(str(to_label), style={"fontWeight": "600"}),
        html.Span("·", style={"color": "#cbd5e1"}),
    ]
    for idx, (name, count, color) in enumerate(nonzero):
        if idx:
            summary_children.append(html.Span("·", style={"color": "#cbd5e1"}))
        summary_children.append(
            html.Span(
                [html.Span(str(count), style={"fontWeight": "700"}), f" {name}"],
                style={"color": color},
            )
        )
    if changed_views:
        summary_children.append(
            html.Span(f"({changed_views})", style={"color": C_MUTED})
        )
    summary_bar = html.Div(
        summary_children,
        style={
            "display": "flex",
            "gap": "8px",
            "alignItems": "center",
            "flexWrap": "wrap",
            "fontSize": "13px",
            "padding": "8px 12px",
            "backgroundColor": "#f8fafc",
            "borderRadius": "6px",
        },
    )
    children: list[Any] = [summary_bar]
    if not slots:
        children.append(
            html.Div(
                "No differences.",
                style={"color": C_MUTED, "fontSize": "13px", "padding": "14px 4px 4px 4px"},
            )
        )
    first_card = True
    for group in corner_view.group_diff_slots(slots, view_totals):
        if group["aggregate"]:
            children.append(_diff_aggregate_card(group))
            first_card = False
        else:
            for slot in sorted(group["ranked"], key=lambda x: str(x.get("corner") or "")):
                children.append(_slot_card(slot, default_open=first_card))
                first_card = False
    children.append(_slot_aggregate(result))
    children.append(
        html.Details(
            [
                html.Summary("raw json", style={"cursor": "pointer", "fontSize": "11.5px", "color": C_FAINT}),
                html.Pre(
                    json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True),
                    style={
                        **_MONO_STYLE,
                        "fontSize": "11px",
                        "backgroundColor": "#f8fafc",
                        "padding": "8px 10px",
                        "borderRadius": "6px",
                        "maxHeight": "360px",
                        "overflow": "auto",
                    },
                ),
            ],
            style={"marginTop": "6px"},
        )
    )
    return html.Div(children)


def query_release_overview(repo: Path | str, release_id: str) -> dict[str, Any]:
    store = GitStore(repo)
    commit, resolved_id = store.resolve_release(release_id)
    descriptor = store.read_release(commit, resolved_id)
    return {
        "release_id": resolved_id,
        "commit": commit,
        "created_at": descriptor.created_at,
        "author": descriptor.author,
        "description": descriptor.description,
        "gate": descriptor.gate,
        "gate_passed": bool(descriptor.gate.get("passed", False)),
        "instances": dict(descriptor.instances),
        "changed": len(descriptor.changed),
        "slots": sum(len(c.slot_changes) for c in descriptor.changed),
        "changed_detail": [c.to_dict() for c in descriptor.changed],
    }


def _dot_stat(label: str, value: str, color: str) -> html.Span:
    return html.Span(
        [
            html.Span(label, style={"color": C_MUTED, "marginRight": "5px"}),
            html.Span(value, style={"color": color, "fontWeight": "600"}),
        ],
        style={"fontSize": "12.5px", "whiteSpace": "nowrap"},
    )


def render_release_overview(info: dict[str, Any]) -> html.Div:
    gate_passed = bool(info.get("gate_passed"))
    changed_detail = info.get("changed_detail") or []
    mats = sorted({c.get("maturity") for c in changed_detail if c.get("maturity")}, key=lambda m: MATURITY_RANK.get(m, -1))
    instances = info.get("instances") or {}
    created = str(info.get("created_at", ""))
    created_short = created[:16].replace("T", " ")
    items: list[Any] = [
        html.Span(str(info.get("release_id", "")), style={"fontWeight": "700", "fontSize": "14px"}),
        _dot_stat("gate", "PASS" if gate_passed else "FAIL", "#16a34a" if gate_passed else "#dc2626"),
    ]
    if mats:
        items.append(
            html.Span(
                [_badge(m, MATURITY_COLORS.get(m, C_MUTED), "#f1f5f9") for m in mats],
                style={"display": "inline-flex", "gap": "4px"},
            )
        )
    items.extend(
        [
            html.Span(
                f"{info.get('slots', 0)} changed",
                style={"fontSize": "12.5px", "color": C_TEXT if info.get("slots", 0) else C_FAINT, "fontWeight": "500"},
            ),
            html.Span(
                f"{created_short[:10]} · {info.get('author', '')}",
                style={"fontSize": "11.5px", "color": C_FAINT},
            ),
        ]
    )
    strip = html.Div(
        items,
        style={"display": "flex", "gap": "12px", "alignItems": "center", "flexWrap": "wrap"},
    )
    detail_lines: list[Any] = [
        html.Div(f"release: {info.get('release_id', '')} · commit {str(info.get('commit', ''))[:12]}"),
        html.Div(f"created_at: {info.get('created_at', '')} · author: {info.get('author', '')}"),
        html.Div(
            f"gate: {'PASS' if gate_passed else 'FAIL'} · instances: "
            + (", ".join(f"{name}={rev}" for name, rev in sorted(instances.items())) or "-")
        ),
        html.Div(f"changed: {info.get('changed', 0)} · slots: {info.get('slots', 0)}"),
    ]
    for c in changed_detail:
        detail_lines.append(
            html.Div(
                f"  {c.get('instance')} @ {c.get('revision_id')} ({c.get('maturity')}): "
                + ", ".join(c.get("slot_changes") or [])
            )
        )
    details = html.Details(
        [
            html.Summary("details", style={"cursor": "pointer", "fontSize": "11.5px", "color": C_FAINT}),
            html.Div(detail_lines, style={"fontSize": "12px", "color": C_MUTED, "lineHeight": "1.7", "fontFamily": MONO, "marginTop": "4px"}),
        ],
        style={"marginLeft": "auto"},
    )
    return html.Div(
        [strip, details],
        style={"display": "flex", "alignItems": "center", "gap": "12px", "flexWrap": "wrap"},
    )


def query_instance_lineage(
    repo: Path | str, instance: str, release_id: str
) -> list[dict[str, Any]]:
    store = GitStore(repo)
    commit, resolved_id = store.resolve_release(release_id)
    descriptor = store.read_release(commit, resolved_id)
    revision_id = descriptor.instances.get(instance)
    if revision_id is None:
        return []
    return build_instance_lineage(store, instance, revision_id, commit=commit)


def query_diff(
    repo: Path | str,
    blob_store: Path | str,
    instance: str,
    from_ref: str,
    to_ref: str,
    view: Optional[str] = None,
    corner: Optional[str] = None,
) -> dict[str, Any]:
    store = GitStore(repo)
    cas = DirectoryCasStore(blob_store)
    return diff_instance(
        store, cas, instance, from_ref, to_ref, view=view, corner=corner
    )


def query_instance_slots(
    repo: Path | str, instance: str, release_id: str
) -> list[str]:
    store = GitStore(repo)
    state = resolve_instance_state(store, instance, release_id)
    return [f"{view}:{corner}" for view, corner in sorted(state.slots)]


def query_provenance(
    repo: Path | str, instance: str, slot: str, release_id: str
) -> dict[str, Any]:
    store = GitStore(repo)
    return provenance(store, instance, slot, rev=release_id)


_OP_STATUS = {
    "add": "ADDED",
    "replace": "MODIFIED",
    "metadata_only": "METADATA_ONLY",
    "remove": "REMOVED",
}


def query_provenance_matrix(
    repo: Path | str, instance: str, release_id: str
) -> dict[str, Any]:
    """Per-slot provenance for one instance at one release (read-only)."""
    store = GitStore(repo)
    commit, resolved_id = store.resolve_release(release_id)
    state = resolve_instance_state(store, instance, resolved_id)
    ops: dict[tuple[str, str], str] = {}
    revision = None
    if state.revision_id:
        try:
            revision = store.read_revision(instance, state.revision_id, commit=commit)
        except (GitStoreError, ValueError, KeyError):
            revision = None
    if revision is not None and revision.release_id == resolved_id:
        for change in revision.changes:
            ops[(change.view, change.corner)] = change.op
    rows: list[dict[str, Any]] = []
    for (view, corner), records in sorted(
        state.slots.items(), key=lambda kv: (_view_sort_key(kv[0][0]), kv[0][1])
    ):
        rec = records[0]
        op = ops.get((view, corner))
        if op:
            status = _OP_STATUS.get(op, op.upper())
        elif rec.delivered_release == resolved_id:
            status = "MODIFIED"
        else:
            status = "INHERITED"
        header = rec.header
        rows.append(
            {
                "slot": f"{view}:{corner}",
                "view": view,
                "corner": corner,
                "status": status,
                "files": len(records),
                "filenames": [r.filename for r in records],
                "delivered_release": rec.delivered_release,
                "semantic_origin_release": rec.semantic_origin_release,
                "compiler_version": getattr(header, "version", None),
                "header_date": getattr(header, "date", None),
                "create_by": getattr(header, "create_by", None),
                "maturity": state.maturity,
            }
        )
    return {
        "instance": instance,
        "release_id": resolved_id,
        "revision_id": state.revision_id,
        "maturity": state.maturity,
        "rows": rows,
    }


def _maturity_text(maturity: Any) -> html.Span:
    m = str(maturity or "")
    return html.Span(m or "—", style={"color": MATURITY_COLORS.get(m, C_FAINT), "fontWeight": "600"})


def _prov_status_cell(status: str) -> Any:
    if status == "INHERITED":
        return html.Span("INHERITED", style={"color": C_FAINT, "fontSize": "11.5px", "fontWeight": "600"})
    return _status_badge(status)


def _prov_summary_cell(group: dict[str, Any]) -> Any:
    """Aggregate status chips for a multi-corner view row."""
    counts = group["counts"]
    chips: list[Any] = []
    for key, n in counts.items():
        word = {
            "MODIFIED": "modified", "ADDED": "added", "METADATA_ONLY": "metadata",
            "REMOVED": "removed", "INHERITED": "inherited",
        }.get(key, key.lower())
        if key == "INHERITED":
            chips.append(html.Span(f"{n} inherited", style={"color": C_FAINT, "fontSize": "12px"}))
        else:
            fg, bg = STATUS_STYLE.get(key, (C_MUTED, "#f1f5f9"))
            chips.append(_badge(f"{n} {word.upper() if key in ('MODIFIED', 'ADDED', 'REMOVED') else word}", fg, bg, mono=False))
    return html.Span(
        [c for pair in zip(chips, [html.Span(" · ", style={"color": "#cbd5e1"})] * len(chips)) for c in pair][:-1],
        style={"display": "inline-flex", "gap": "6px", "alignItems": "center", "flexWrap": "wrap"},
    )


def _corner_chips(rows: list[dict[str, Any]], limit: int) -> html.Div:
    chips = []
    for r in rows[:limit]:
        status = str(r.get("status"))
        inherited = status == "INHERITED"
        fg, bg = STATUS_STYLE.get(status, (C_MUTED, "#f1f5f9"))
        chips.append(
            html.Span(
                str(r.get("corner")),
                title=f"{r.get('slot')} · {status} · delivered {r.get('delivered_release')} · origin {r.get('semantic_origin_release')}",
                style={
                    "fontFamily": MONO,
                    "fontSize": "11.5px",
                    "color": C_MUTED if inherited else fg,
                    "backgroundColor": "#f8fafc" if inherited else bg,
                    "border": "1px solid #e8edf3" if inherited else "1px solid transparent",
                    "borderRadius": "4px",
                    "padding": "1px 7px",
                    "whiteSpace": "nowrap",
                },
            )
        )
    children: list[Any] = [html.Div(chips, style={"display": "flex", "flexWrap": "wrap", "gap": "5px"})]
    if len(rows) > limit:
        children.append(
            html.Div(
                f"showing first {limit} of {len(rows)} · use the slot selector in Slot provenance to inspect one corner",
                style={"fontSize": "11px", "color": C_FAINT, "marginTop": "5px"},
            )
        )
    return html.Div(children)


def _grouped_chips(rows: list[dict[str, Any]], limit: int) -> html.Div:
    """Chip grid grouped by PVT process prefix (SS / TT / FF ...)."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(corner_view.process_group(str(r.get("corner"))), []).append(r)
    blocks = []
    remaining = limit
    for name in sorted(groups):
        items = groups[name]
        shown = items[: max(remaining, 0)]
        remaining -= len(shown)
        blocks.append(
            html.Div(
                [
                    html.Div(
                        [html.Span(name, style={"fontWeight": "700", "color": C_MUTED}), html.Span(f"  ×{len(items)}", style={"color": C_FAINT})],
                        style={"fontSize": "11.5px", "fontFamily": MONO, "marginBottom": "4px"},
                    ),
                    _corner_chips(shown, len(shown)) if shown else None,
                ],
                style={"marginBottom": "8px"},
            )
        )
    if len(rows) > limit:
        blocks.append(
            html.Div(
                f"showing first {limit} of {len(rows)} corners · pick a corner in the Slot provenance selector for details",
                style={"fontSize": "11px", "color": C_FAINT},
            )
        )
    return html.Div(blocks)


def _sub_td(content: Any, first: bool = False) -> html.Td:
    return html.Td(
        content,
        style={
            "padding": "3px 10px 3px 28px" if first else "3px 10px",
            "borderBottom": "1px solid #f7f9fb",
            "whiteSpace": "nowrap",
            "fontSize": "12px",
            "verticalAlign": "middle",
        },
    )


def _sub_row(cells_count: int, content: Any, indent: bool = True) -> html.Tr:
    return html.Tr(html.Td(content, colSpan=cells_count, style={"padding": "2px 10px 4px 28px", "borderBottom": "1px solid #f7f9fb"}))


def _corner_row(r: dict[str, Any]) -> html.Tr:
    """Changed corner under a view row, aligned to the view table columns."""
    status = str(r.get("status"))
    date = r.get("header_date")
    origin = r.get("semantic_origin_release")
    origin_differs = origin != r.get("delivered_release")
    vu: Any = html.Span(str(date)[:10], style={"fontFamily": MONO, "color": C_FAINT}) if date else html.Span("—", style={"color": C_FAINT})
    return html.Tr(
        [
            _sub_td(
                [
                    html.Span("└", style={"color": "#cbd5e1", "marginRight": "8px"}),
                    html.Span(str(r.get("corner")), style={"fontFamily": MONO, "color": C_TEXT}),
                ],
                first=True,
            ),
            _sub_td(_prov_status_cell(status)),
            _sub_td(html.Span(str(r.get("delivered_release") or "—"), style={"fontWeight": "600", "fontSize": "12.5px"})),
            _sub_td(html.Span(str(origin), style={"color": "#0e7490"}) if origin_differs else ""),
            _sub_td(vu),
        ]
    )


def _details_inline(summary: Any, content: Any) -> html.Details:
    return html.Details(
        [
            html.Summary(summary, style={"cursor": "pointer", "fontSize": "12px", "color": C_MUTED, "padding": "2px 0"}),
            html.Div(content, style={"margin": "4px 0 4px 18px"}),
        ]
    )


def render_provenance_matrix(info: dict[str, Any]) -> html.Div:
    rows_data = info.get("rows") or []
    if not rows_data:
        return html.Div(
            f"{info.get('instance')} has no deliverables in {info.get('release_id')}.",
            style={"color": C_MUTED, "fontSize": "13px", "padding": "8px 0"},
        )
    groups = corner_view.group_provenance_rows(rows_data)
    headers = [_th("View"), _th("Status"), _th("Delivered"), _th("Origin"), _th("Updated")]
    for h, w in zip(headers, ("24%", "24%", "18%", "18%", "16%")):
        h.style = {**(h.style or {}), "width": w}
    ncol = len(headers)

    def _build_group_rows(g: dict[str, Any]) -> list[Any]:
        out: list[Any] = []
        if not g["multi"]:
            r = g["rows"][0]
            inherited = r["status"] == "INHERITED"
            base = C_FAINT if inherited else C_TEXT
            deliv = str(r.get("delivered_release") or "—")
            orig = str(r.get("semantic_origin_release") or "—")
            orig_disp = "" if orig == deliv else orig
            date = str(r.get("header_date"))[:10] if r.get("header_date") else "—"
            out.append(
                html.Tr(
                    [
                        _td(g["view"], mono=True, bold=not inherited, color=base if inherited else C_TEXT),
                        _td(_prov_status_cell(str(r["status"]))),
                        _td(deliv, bold=not inherited, color=base),
                        _td(
                            orig_disp,
                            color="#0e7490" if r["status"] == "METADATA_ONLY" else base,
                        ),
                        _td(date, mono=True, color=C_FAINT if date == "—" else base),
                    ]
                )
            )
            return out
        all_inh = g["all_inherited"]
        base = C_FAINT if all_inh else C_TEXT
        orig_disp = "" if g["origin"] == g["delivered"] else g["origin"]
        out.append(
            html.Tr(
                [
                    _td(
                        [
                            html.Span(g["view"]),
                            html.Span(f"  ×{g['total']}", style={"color": C_FAINT, "fontSize": "11px", "fontWeight": "400"}),
                        ],
                        mono=True, bold=not all_inh, color=base,
                    ),
                    _td(_prov_summary_cell(g)),
                    _td(g["delivered"], bold=not all_inh, color=base),
                    _td(orig_disp, color=base),
                    _td(g["date"], mono=True, color=C_FAINT if g["date"] == "—" else base),
                ],
                style={"backgroundColor": "#ffffff"},
            )
        )
        shown = g["changed_shown"][:3]
        extra_changed = list(g["changed_shown"][3:]) + list(g["changed_more"])
        for r in shown:
            out.append(_corner_row(r))
        if extra_changed:
            out.append(
                _sub_row(
                    ncol,
                    _details_inline(
                        f"+{len(extra_changed)} more changed corners",
                        _grouped_chips(extra_changed, corner_view.EXPANDED_CHIP_LIMIT),
                    ),
                )
            )
        if g["inherited"]:
            label = f"{len(g['inherited'])} unchanged corners"
            if g["inherited_uniform"]:
                label += f" ({g['inherited_uniform']})"
            out.append(
                _sub_row(
                    ncol,
                    _details_inline(
                        label,
                        _grouped_chips(g["inherited"], corner_view.EXPANDED_CHIP_LIMIT),
                    ),
                )
            )
        return out

    changed_groups = [
        g for g in groups
        if (g["multi"] and not g["all_inherited"]) or (not g["multi"] and g["rows"][0]["status"] != "INHERITED")
    ]
    unchanged_groups = [g for g in groups if g not in changed_groups]

    body: list[Any] = []
    if changed_groups:
        for g in changed_groups:
            body.extend(_build_group_rows(g))
    else:
        for g in groups:
            body.extend(_build_group_rows(g))
        unchanged_groups = []

    children: list[Any] = [
        html.Table(
            style={"borderCollapse": "collapse", "width": "100%", "tableLayout": "fixed"},
            children=[
                html.Thead(html.Tr(headers)),
                html.Tbody(body),
            ],
        )
    ]
    if unchanged_groups:
        unch_names = ", ".join(g["view"] for g in unchanged_groups)
        unch_rows: list[Any] = []
        for g in unchanged_groups:
            unch_rows.extend(_build_group_rows(g))
        children.append(
            html.Details(
                style={"marginTop": "8px"},
                children=[
                    html.Summary(
                        f"{len(unchanged_groups)} unchanged views ({unch_names})",
                        style={"cursor": "pointer", "fontSize": "12px", "color": C_MUTED},
                    ),
                    html.Table(
                        style={"borderCollapse": "collapse", "width": "100%", "tableLayout": "fixed", "marginTop": "6px"},
                        children=[html.Tbody(unch_rows)],
                    ),
                ],
            )
        )
    counts: dict[str, int] = {}
    for r in rows_data:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    foot_bits = [f"{len(rows_data)} slots", f"{len(groups)} views"]
    for key in ("MODIFIED", "ADDED", "METADATA_ONLY", "REMOVED", "INHERITED"):
        if counts.get(key):
            foot_bits.append(f"{counts[key]} {key.lower().replace('_', ' ')}")
    children.append(
        html.Div(
            " · ".join(foot_bits),
            style={"fontSize": "11.5px", "color": C_FAINT, "marginTop": "8px"},
        )
    )
    return html.Div(children)


def _kv(label: str, value: Any, mono: bool = False) -> html.Div:
    return html.Div(
        [
            html.Div(label, style={"fontSize": "11px", "color": C_MUTED}),
            html.Div(
                "—" if value in (None, "") else str(value),
                style={
                    "fontSize": "12.5px",
                    "color": C_TEXT,
                    "fontFamily": MONO if mono else FONT,
                    "marginTop": "1px",
                    "wordBreak": "break-all",
                },
            ),
        ],
        style={"minWidth": "120px"},
    )


def _provenance_file_block(entry: dict[str, Any]) -> html.Div:
    header = entry.get("header") or {}
    blob = entry.get("blob") or {}
    delivered = entry.get("delivered_release")
    semantic = entry.get("semantic_origin_release")
    meta_only = delivered != semantic
    origin_cards = html.Div(
        [
            html.Div(
                [
                    html.Div("Delivered bytes", style={"fontSize": "11px", "color": C_MUTED}),
                    html.Div(
                        [
                            html.Span(str(delivered), style={"fontWeight": "700", "fontSize": "14px"}),
                            html.Span(
                                f"  {entry.get('delivered_tag') or ''}",
                                style={"color": C_FAINT, "fontSize": "11.5px", "fontFamily": MONO},
                            ),
                        ]
                    ),
                ],
                style={
                    "borderLeft": "3px solid #2563eb",
                    "backgroundColor": "#f8fafc",
                    "padding": "6px 12px",
                    "borderRadius": "6px",
                    "minWidth": "170px",
                },
            ),
            html.Div(
                [
                    html.Div("Semantic origin", style={"fontSize": "11px", "color": C_MUTED}),
                    html.Div(
                        [
                            html.Span(str(semantic), style={"fontWeight": "700", "fontSize": "14px"}),
                            html.Span(
                                f"  {entry.get('semantic_origin_tag') or ''}",
                                style={"color": C_FAINT, "fontSize": "11.5px", "fontFamily": MONO},
                            ),
                        ]
                    ),
                ],
                style={
                    "borderLeft": f"3px solid {'#0891b2' if meta_only else '#94a3b8'}",
                    "backgroundColor": "#f8fafc",
                    "padding": "6px 12px",
                    "borderRadius": "6px",
                    "minWidth": "170px",
                },
            ),
        ],
        style={"display": "flex", "gap": "10px", "flexWrap": "wrap"},
    )
    header_items = [
        _kv(field.replace("_", " "), header.get(field), mono=True)
        for field in ("create_by", "date", "tool_name", "version", "build_date", "tag")
    ]
    hashes = html.Div(
        [
            _kv("source", entry.get("source_rel_path"), mono=True),
            _kv("raw sha256", str(entry.get("raw_sha256") or blob.get("sha256") or "")[:16], mono=True),
            _kv("canonical sha256", str(entry.get("canonical_sha256") or "")[:16] or None, mono=True),
            _kv("size", f"{blob.get('size')} bytes" if blob.get("size") is not None else None),
            _kv("delivered revision", entry.get("delivered_revision"), mono=True),
            _kv("semantic revision", entry.get("semantic_origin_revision"), mono=True),
        ],
        style={"display": "flex", "gap": "18px", "flexWrap": "wrap", "marginTop": "10px"},
    )
    return html.Div(
        [
            html.Div(
                str(entry.get("filename", "")),
                style={"fontWeight": "600", "fontSize": "12.5px", "fontFamily": MONO, "marginBottom": "8px"},
            ),
            origin_cards,
            html.Div(
                header_items,
                style={"display": "flex", "gap": "18px", "flexWrap": "wrap", "marginTop": "10px"},
            ),
            # hashes / revisions kept for traceability (collapsed by default)
            html.Details(
                [
                    html.Summary("Technical metadata (SHA-256 / revision)", style={"cursor": "pointer", "fontSize": "11px", "color": C_FAINT}),
                    hashes,
                    html.Div(
                        [
                            html.Div(
                                f"delivered: release={entry.get('delivered_release')} "
                                f"revision={entry.get('delivered_revision')} "
                                f"commit={entry.get('delivered_commit')} "
                                f"tag={entry.get('delivered_tag')}"
                            ),
                            html.Div(
                                f"semantic_origin: release={entry.get('semantic_origin_release')} "
                                f"revision={entry.get('semantic_origin_revision')} "
                                f"commit={entry.get('semantic_origin_commit')} "
                                f"tag={entry.get('semantic_origin_tag')}"
                            ),
                            html.Div(
                                f"source={entry.get('source_rel_path')} · "
                                f"blob={blob.get('sha256')} ({blob.get('size')} bytes)"
                            ),
                            html.Div(
                                "header: "
                                + " · ".join(f"{field}={header.get(field)}" for field in _HEADER_FIELDS)
                            ),
                        ],
                        style={"fontSize": "11px", "color": C_MUTED, "fontFamily": MONO, "lineHeight": "1.7"},
                    ),
                ],
                style={"marginTop": "8px"},
            ),
        ],
        style={
            "border": f"1px solid {C_LINE}",
            "borderRadius": "8px",
            "padding": "10px 14px",
            "marginBottom": "8px",
        },
    )


def render_provenance(info: dict[str, Any]) -> html.Div:
    at = info.get("at") or {}
    files = info.get("files") or []
    timeline = info.get("timeline") or []
    present = bool(info.get("present"))
    head = html.Div(
        [
            html.Span(str(info.get("slot", "")), style={"fontWeight": "700", "fontFamily": MONO, "fontSize": "13px"}),
            html.Span(
                f"@ {at.get('release_id')}",
                style={"color": C_MUTED, "fontSize": "12.5px"},
            ),
            _badge("present" if present else "absent", "#15803d" if present else "#b91c1c", "#dcfce7" if present else "#fee2e2"),
            html.Span(
                f"{len(timeline)} events · {len(files)} file(s)",
                style={"color": C_FAINT, "fontSize": "12px", "marginLeft": "auto"},
            ),
        ],
        style={"display": "flex", "gap": "10px", "alignItems": "center", "marginBottom": "10px"},
    )
    file_blocks = (
        [_provenance_file_block(entry) for entry in files]
        if files
        else [html.Div("No files present at this slot.", style={"fontSize": "12px", "color": C_MUTED})]
    )
    steps: list[Any] = []
    op_color = {
        "add": "#16a34a",
        "replace": "#d97706",
        "metadata_only": "#0891b2",
        "remove": "#dc2626",
        "inherit": "#94a3b8",
    }
    for idx, event in enumerate(timeline):
        op = str(event.get("op", ""))
        color = op_color.get(op, C_MUTED)
        steps.append(
            html.Div(
                [
                    html.Div(
                        style={"display": "flex", "flexDirection": "column", "alignItems": "center", "width": "14px"},
                        children=[
                            html.Div(style={"width": "10px", "height": "10px", "borderRadius": "50%", "backgroundColor": color, "marginTop": "4px"}),
                            html.Div(style={"width": "2px", "flex": "1", "backgroundColor": C_LINE}) if idx < len(timeline) - 1 else None,
                        ],
                    ),
                    html.Div(
                        [
                            html.Span(
                                str(event.get("release_id", "")),
                                style={"fontWeight": "600", "minWidth": "88px", "display": "inline-block"},
                            ),
                            html.Span(
                                op,
                                style={
                                    "color": color,
                                    "fontWeight": "600",
                                    "fontFamily": MONO,
                                    "fontSize": "12px",
                                    "minWidth": "96px",
                                    "display": "inline-block",
                                },
                            ),
                            _maturity_text(event.get("maturity")),
                            html.Span(
                                str(event.get("created_at", ""))[:10],
                                style={"color": C_FAINT, "fontSize": "12px"},
                            ),
                            html.Span(
                                str(event.get("tag") or ""),
                                style={"color": C_FAINT, "fontSize": "11.5px", "fontFamily": MONO},
                            ),
                        ],
                        style={
                            "fontSize": "12.5px",
                            "paddingBottom": "8px",
                            "display": "flex",
                            "flexWrap": "wrap",
                            "alignItems": "baseline",
                            "columnGap": "14px",
                            "rowGap": "2px",
                        },
                    ),
                ],
                style={"display": "flex", "gap": "10px"},
            )
        )
    timeline_rows = [
        html.Tr(
            [
                html.Td(str(event.get("release_id", ""))),
                html.Td(str(event.get("op", ""))),
                html.Td(str(event.get("revision_id", ""))),
                html.Td(str(event.get("maturity", ""))),
                html.Td(str(event.get("commit", ""))),
                html.Td(str(event.get("tag", ""))),
            ]
        )
        for event in timeline
    ]
    raw_timeline = html.Details(
        [
            html.Summary("timeline table", style={"cursor": "pointer", "fontSize": "11px", "color": C_FAINT}),
            html.Table(
                [
                    html.Thead(
                        html.Tr([html.Th(h) for h in ("release", "op", "revision", "maturity", "commit", "tag")])
                    ),
                    html.Tbody(timeline_rows),
                ],
                style={"fontSize": "11px", "fontFamily": MONO},
            ),
        ],
        style={"marginTop": "4px"},
    )
    summary_line = f"{info.get('slot', '')} @ {at.get('release_id') or '-'} · {'present' if present else 'absent'} · {len(timeline)} events"
    return html.Div(
        [
            html.Details(
                open=False,
                children=[
                    html.Summary(
                        summary_line,
                        style={"cursor": "pointer", "fontSize": "12.5px", "color": C_MUTED, "fontFamily": MONO},
                    ),
                    html.Div(
                        [
                            head,
                            *file_blocks,
                            html.Div("Timeline", style={"fontSize": "12px", "fontWeight": "600", "color": C_MUTED, "margin": "10px 0 8px 0"}),
                            *steps,
                            raw_timeline,
                        ],
                        style={"marginTop": "10px"},
                    ),
                ],
            )
        ]
    )


def _lineage_table(lineage: list[dict[str, Any]]) -> html.Div:
    if not lineage:
        return html.Div("No revisions.", style={"color": C_MUTED, "fontSize": "12.5px"})
    rows = []
    last = len(lineage) - 1
    for idx, entry in enumerate(lineage):
        count = entry.get("slot_change_count", 0)
        rows.append(
            html.Tr(
                [
                    _td(
                        [
                            html.Span(
                                "●" if idx == last else "○",
                                style={"color": "#2563eb" if idx == last else "#cbd5e1", "marginRight": "8px"},
                            ),
                            html.Span(str(entry.get("release_id", "")), style={"fontWeight": "600" if idx == last else "500"}),
                        ]
                    ),
                    _td(_maturity_text(entry.get("maturity"))),
                    _td(
                        f"{count} slot{'s' if count != 1 else ''}",
                        color=C_TEXT if count else C_FAINT,
                    ),
                    _td(str(entry.get("created_at", ""))[:10], color=C_MUTED),
                    _td(str(entry.get("revision_id", ""))[:8], mono=True, color=C_FAINT),
                ]
            )
        )
    return html.Div(_table([_th("Release"), _th("Maturity"), _th("Changes"), _th("Date"), _th("Revision")], rows))


_CARD = {
    "backgroundColor": "#ffffff",
    "borderRadius": "10px",
    "padding": "14px 18px",
    "marginBottom": "14px",
    "border": f"1px solid {C_LINE}",
}

_TITLE = {"fontSize": "14px", "fontWeight": "700", "color": C_TEXT}

_DD = {"fontSize": "12.5px"}

INDEX_CSS = """
body { margin: 0; background: #f5f7fa; }
.Select-control, .dash-dropdown { border-radius: 6px !important; }
.sv-dd .Select-control { border-color: #dbe1ea; }
details > summary { list-style: none; }
details > summary::-webkit-details-marker { display: none; }
details > summary::before { content: "▸ "; color: #94a3b8; }
details[open] > summary::before { content: "▾ "; }
.dash-graph .cursor-pointer { cursor: pointer; }
"""


def _legend() -> html.Div:
    items = []
    for name in ("early", "pre", "rel", "eco"):
        items.append(
            html.Span(
                [
                    html.Span(
                        style={
                            "display": "inline-block",
                            "width": "8px",
                            "height": "8px",
                            "borderRadius": "50%",
                            "backgroundColor": MATURITY_COLORS[name],
                            "marginRight": "5px",
                        }
                    ),
                    name,
                ],
                style={"fontSize": "11.5px", "color": C_MUTED, "display": "inline-flex", "alignItems": "center"},
            )
        )
    return html.Div(items, style={"display": "flex", "gap": "12px", "alignItems": "center"})


def _section_head(title: str, controls: list[Any], hint: Optional[str] = None) -> html.Div:
    left: list[Any] = [html.Span(title, style=_TITLE)]
    if hint:
        left.append(html.Span(hint, style={"fontSize": "12px", "color": C_FAINT}))
    return html.Div(
        [
            html.Div(left, style={"display": "flex", "gap": "10px", "alignItems": "baseline"}),
            html.Div(
                controls,
                style={"display": "flex", "gap": "8px", "alignItems": "center", "flexWrap": "wrap", "marginLeft": "auto"},
            ),
        ],
        style={"display": "flex", "gap": "12px", "alignItems": "center", "marginBottom": "10px", "flexWrap": "wrap"},
    )


def _label(text: str) -> html.Span:
    return html.Span(text, style={"fontSize": "12px", "color": C_MUTED})


def create_app(repo: Path | str, blob_store: Optional[str] = None) -> Dash:
    repo = Path(repo).resolve()
    cas_path = _resolve_blob_store(repo, blob_store)
    tree_data = build_tree(GitStore(repo))
    releases = tree_data["releases"]
    release_options = [
        {"label": f"{r['release_id']} ({r['short']})", "value": r["release_id"]}
        for r in releases
    ]
    default_release = releases[0]["release_id"] if releases else None
    diff_from_default = (
        releases[1]["release_id"] if len(releases) > 1 else default_release
    )
    instances = tree_data["instances"]
    instance_options = [{"label": name, "value": name} for name in instances]
    default_instance = instances[0] if instances else None
    discovered_views: set[str] = set()
    spec_file = repo / "sramver.yaml"
    if spec_file.is_file():
        try:
            discovered_views.update(load_spec(spec_file).views.keys())
        except ConfigError:
            pass
    for row in tree_data.get("commits") or []:
        rel_obj = row.get("release") or {}
        for ch in rel_obj.get("changed") or []:
            for sc in ch.get("slot_changes") or []:
                if ":" in str(sc):
                    discovered_views.add(str(sc).split(":", 1)[0])
    if not discovered_views:
        discovered_views.update(VIEW_ORDER)
    view_values = ["all", *sorted(discovered_views, key=_view_sort_key)]

    app = Dash(__name__)
    app.title = "sramver"
    app.index_string = (
        "<!DOCTYPE html><html><head>{%metas%}<title>{%title%}</title>{%favicon%}{%css%}"
        "<style>" + INDEX_CSS + "</style></head><body>{%app_entry%}"
        "<footer>{%config%}{%scripts%}{%renderer%}</footer></body></html>"
    )

    app.layout = html.Div(
        style={
            "fontFamily": FONT,
            "backgroundColor": C_BG,
            "minHeight": "100vh",
            "padding": "16px 24px 28px 24px",
            "color": C_TEXT,
        },
        children=[
            html.Div(
                style={"maxWidth": "1200px", "margin": "0 auto"},
                children=[
                    # ---- single-line top bar ----
                    html.Div(
                        style={
                            "display": "flex",
                            "alignItems": "center",
                            "gap": "14px",
                            "marginBottom": "12px",
                            "paddingBottom": "10px",
                            "borderBottom": f"1px solid {C_LINE}",
                        },
                        children=[
                            html.Span("sramver", style={"fontSize": "15px", "fontWeight": "700", "color": "#2563eb"}),
                            dcc.Dropdown(
                                id="instance-select",
                                options=instance_options,
                                value=default_instance,
                                clearable=False,
                                style={**_DD, "width": "340px", "fontWeight": "600"},
                            ),
                            html.Span(
                                f"{len(tree_data.get('branches', []))} branches · "
                                f"{len(releases)} releases · {len(instances)} instances",
                                style={"fontSize": "12px", "color": C_FAINT, "marginLeft": "auto"},
                            ),
                        ],
                    ),
                    # ---- version tree ----
                    html.Div(
                        style={**_CARD, "padding": "12px 18px 4px 18px"},
                        children=[
                            html.Div(
                                [
                                    html.Span("Version Tree", style=_TITLE),
                                    html.Span(
                                        None,
                                        style={"fontSize": "11.5px", "color": C_FAINT},
                                    ),
                                    html.Div(_legend(), style={"marginLeft": "auto"}),
                                ],
                                style={"display": "flex", "gap": "10px", "alignItems": "center"},
                            ),
                            dcc.Graph(
                                id="release-dag",
                                figure=build_release_figure(tree_data, selected=default_release),
                                config={"displayModeBar": False},
                            ),
                        ],
                    ),
                    # ---- release strip + provenance matrix ----
                    html.Div(
                        style=_CARD,
                        children=[
                            _section_head(
                                "Provenance",
                                [
                                    _label("release"),
                                    dcc.Dropdown(
                                        id="release-select",
                                        options=release_options,
                                        value=default_release,
                                        clearable=False,
                                        style={**_DD, "width": "210px"},
                                    ),
                                ],
                                
                            ),
                            html.Div(
                                id="release-overview",
                                children=(
                                    render_release_overview(query_release_overview(repo, default_release))
                                    if default_release
                                    else ""
                                ),
                                style={
                                    "padding": "6px 0 10px 0",
                                    "borderBottom": "1px solid #f1f5f9",
                                    "marginBottom": "6px",
                                },
                            ),
                            html.Div(id="prov-matrix"),
                            html.Details(
                                [
                                    html.Summary(
                                        "Instance lineage",
                                        style={"cursor": "pointer", "fontSize": "12px", "color": C_MUTED},
                                    ),
                                    html.Div(id="instance-lineage", style={"marginTop": "6px", "maxWidth": "640px"}),
                                ],
                                style={"marginTop": "10px"},
                            ),
                        ],
                    ),
                    # ---- diff ----
                    html.Div(
                        style=_CARD,
                        children=[
                            _section_head(
                                "Diff",
                                [
                                    dcc.Dropdown(
                                        id="diff-from",
                                        options=release_options,
                                        value=diff_from_default,
                                        clearable=False,
                                        style={**_DD, "width": "190px"},
                                    ),
                                    html.Span("→", style={"color": C_MUTED, "fontWeight": "600"}),
                                    dcc.Dropdown(
                                        id="diff-to",
                                        options=release_options,
                                        value=default_release,
                                        clearable=False,
                                        style={**_DD, "width": "190px"},
                                    ),
                                    dcc.Dropdown(
                                        id="diff-view",
                                        options=[
                                            {"label": "all views" if v == "all" else v, "value": v}
                                            for v in view_values
                                        ],
                                        value="all",
                                        clearable=False,
                                        style={**_DD, "width": "120px"},
                                    ),
                                    dcc.Dropdown(
                                        id="diff-corner",
                                        options=[{"label": "all", "value": "all"}],
                                        value="all",
                                        clearable=False,
                                        placeholder="corner",
                                        style={**_DD, "width": "170px"},
                                    ),
                                ],
                            ),
                            html.Div(id="diff-output"),
                        ],
                    ),
                    # ---- slot provenance detail ----
                    html.Div(
                        style={**_CARD, "marginBottom": "0"},
                        children=[
                            _section_head(
                                "Slot provenance",
                                [
                                    dcc.Dropdown(
                                        id="prov-slot",
                                        options=[],
                                        value=None,
                                        clearable=False,
                                        placeholder="select view:corner slot",
                                        style={**_DD, "width": "260px"},
                                    ),
                                ],
                                
                            ),
                            html.Div(id="prov-output"),
                        ],
                    ),
                ],
            )
        ],
    )

    @app.callback(
        Output("release-select", "value"),
        Input("release-dag", "clickData"),
    )
    def select_release_from_dag(click_data: Optional[dict[str, Any]]):
        try:
            point = (click_data or {}).get("points", [])[0]
        except (IndexError, AttributeError):
            raise PreventUpdate
        release_id = point.get("customdata")
        if not release_id:
            raise PreventUpdate
        return release_id

    @app.callback(
        Output("release-dag", "figure"),
        Input("release-select", "value"),
    )
    def highlight_release(release_value: Optional[str]):
        return build_release_figure(tree_data, selected=release_value)

    @app.callback(
        Output("prov-matrix", "children"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_prov_matrix(release_value: Optional[str], instance_value: Optional[str]):
        if not release_value or not instance_value:
            return html.Div("Select an instance and a release.", style={"color": C_MUTED, "fontSize": "13px"})
        try:
            return render_provenance_matrix(
                query_provenance_matrix(repo, instance_value, release_value)
            )
        except (ValueError, OSError, RuntimeError, GitStoreError, KeyError) as exc:
            return html.Div(f"Provenance unavailable: {exc}", style={"color": "#b91c1c", "fontSize": "12.5px"})

    @app.callback(
        Output("release-overview", "children"),
        Input("release-select", "value"),
    )
    def update_release_overview(release_value: Optional[str]):
        if not release_value:
            return ""
        try:
            return render_release_overview(query_release_overview(repo, release_value))
        except (ValueError, OSError, RuntimeError) as exc:
            return html.Div(f"error: {exc}")

    @app.callback(
        Output("instance-lineage", "children"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_instance_lineage(release_value: Optional[str], instance: Optional[str]):
        if not release_value or not instance:
            return ""
        try:
            lineage = query_instance_lineage(repo, instance, release_value)
            if not lineage:
                return html.Div(
                    f"instance {instance} is not present in release {release_value}",
                    style={"color": C_MUTED, "fontSize": "13px"},
                )
            return html.Div(_lineage_table(lineage))
        except (ValueError, OSError, RuntimeError) as exc:
            return html.Div(f"error: {exc}")

    @app.callback(
        Output("diff-corner", "options"),
        Output("diff-corner", "value"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_corner_options(
        release_value: Optional[str], instance_value: Optional[str]
    ):
        default = [{"label": "all", "value": "all"}]
        if not release_value or not instance_value:
            return default, "all"
        try:
            slots = query_instance_slots(repo, instance_value, release_value)
        except (ValueError, OSError, RuntimeError, GitStoreError):
            return default, "all"
        corners = sorted(
            {
                slot.split(":", 1)[1]
                for slot in slots
                if ":" in slot and slot.split(":", 1)[1] != "-"
            }
        )
        return default + [{"label": c, "value": c} for c in corners], "all"

    @app.callback(
        Output("prov-slot", "options"),
        Output("prov-slot", "value"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_prov_slot_options(
        release_value: Optional[str], instance_value: Optional[str]
    ):
        if not release_value or not instance_value:
            return [], None
        try:
            slots = query_instance_slots(repo, instance_value, release_value)
        except (ValueError, OSError, RuntimeError, GitStoreError):
            return [], None
        options = [{"label": slot, "value": slot} for slot in slots]
        return options, (slots[0] if slots else None)

    @app.callback(
        Output("diff-output", "children"),
        Input("diff-from", "value"),
        Input("diff-to", "value"),
        Input("diff-view", "value"),
        Input("instance-select", "value"),
        Input("diff-corner", "value"),
    )
    def update_diff(
        from_id: Optional[str],
        to_id: Optional[str],
        view: Optional[str],
        instance: Optional[str],
        corner: Optional[str],
    ):
        if not from_id or not to_id or not instance:
            return html.Div("Select two releases to compare.", style={"color": C_MUTED, "fontSize": "13px"})
        try:
            result = query_diff(
                repo,
                cas_path,
                instance,
                from_id,
                to_id,
                view=None if view in (None, "", "all") else view,
                corner=None if corner in (None, "", "all") else corner,
            )
            totals = None
            try:
                to_ref = (result.get("to") or {}).get("release_id") or to_id
                state = resolve_instance_state(GitStore(repo), instance, to_ref, allow_missing=True)
                totals = {}
                for (v, _c) in state.slots:
                    totals[v] = totals.get(v, 0) + 1
            except Exception:  # totals are decorative only
                totals = None
            return _diff_cards(result, totals)
        except (ValueError, OSError, RuntimeError, GitStoreError) as exc:
            return html.Div(f"error: {exc}", style={"color": "#b91c1c", "fontSize": "12.5px"})

    @app.callback(
        Output("prov-output", "children"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
        Input("prov-slot", "value"),
    )
    def update_provenance(
        release_value: Optional[str],
        instance_value: Optional[str],
        slot_value: Optional[str],
    ):
        if not release_value or not instance_value or not slot_value:
            return html.Div("Select a slot to trace its origin.", style={"color": C_MUTED, "fontSize": "13px"})
        try:
            return render_provenance(
                query_provenance(repo, instance_value, slot_value, release_value)
            )
        except (ValueError, OSError, RuntimeError, GitStoreError) as exc:
            return html.Div(f"error: {exc}")

    return app


def _discover_repo_views(repo: Path, tree_data: dict[str, Any]) -> list[str]:
    discovered: set[str] = set()
    spec_file = repo / "sramver.yaml"
    if spec_file.is_file():
        try:
            discovered.update(load_spec(spec_file).views.keys())
        except ConfigError:
            pass
    for row in tree_data.get("commits") or []:
        rel_obj = row.get("release") or {}
        for ch in rel_obj.get("changed") or []:
            for sc in ch.get("slot_changes") or []:
                if ":" in str(sc):
                    discovered.add(str(sc).split(":", 1)[0])
    if not discovered:
        discovered.update(VIEW_ORDER)
    return ["all", *sorted(discovered, key=_view_sort_key)]


def _resolve_project_context(
    ws: WorkspaceSpec,
    platform: str,
    project: str,
    requested_release: Optional[str] = None,
) -> dict[str, Any]:
    ref = resolve_project_ref(ws, platform, project)
    ctx_data: dict[str, Any] = {
        "platform": ref.platform,
        "project": ref.name,
        "key": ref.key,
        "repo": str(ref.repo_dir),
        "blob_store": str(ref.blob_store),
        "data_dir": str(ref.data_dir),
        "initialized": ref.initialized,
        "status": "uninitialized",
        "error": None,
        "notice": None,
        "branches": [],
        "releases": [],
        "release_options": [],
        "default_release": None,
        "diff_from_default": None,
        "instances": [],
        "instance_options": [],
        "default_instance": None,
        "view_options": [{"label": "all views", "value": "all"}],
        "tree_data": None,
    }
    if not ref.initialized:
        return ctx_data
    try:
        tree_data = build_tree(GitStore(ref.repo_dir))
    except (GitStoreError, OSError, ValueError) as exc:
        ctx_data["status"] = "error"
        ctx_data["error"] = str(exc)
        return ctx_data

    releases = tree_data.get("releases") or []
    instances = tree_data.get("instances") or []
    release_ids = [r["release_id"] for r in releases]
    release_options = [
        {"label": f"{r['release_id']} ({r['short']})", "value": r["release_id"]}
        for r in releases
    ]
    default_release = release_ids[0] if release_ids else None
    notice = None
    if requested_release:
        if requested_release in release_ids:
            default_release = requested_release
        elif release_ids:
            notice = (
                f"Release {requested_release!r} not found in {ref.key}; "
                f"showing latest release {default_release!r}."
            )
    if default_release and len(release_ids) > 1:
        idx = release_ids.index(default_release)
        diff_from_default = (
            release_ids[idx + 1] if idx + 1 < len(release_ids) else release_ids[0]
        )
    else:
        diff_from_default = default_release

    views = _discover_repo_views(ref.repo_dir, tree_data)
    ctx_data.update(
        {
            "status": "ok" if releases else "empty",
            "notice": notice,
            "branches": tree_data.get("branches") or [],
            "releases": releases,
            "release_options": release_options,
            "default_release": default_release,
            "diff_from_default": diff_from_default,
            "instances": instances,
            "instance_options": [{"label": name, "value": name} for name in instances],
            "default_instance": instances[0] if instances else None,
            "view_options": [
                {"label": "all views" if v == "all" else v, "value": v} for v in views
            ],
            "tree_data": tree_data,
        }
    )
    return ctx_data


def _render_ws_status_badge(status: str, gate_passed: Optional[bool]) -> html.Span:
    if status == "ok":
        return html.Span(
            "PASS",
            style={
                "fontSize": "11px",
                "fontWeight": "600",
                "color": "#15803d",
                "backgroundColor": "#dcfce7",
                "padding": "2px 8px",
                "borderRadius": "10px",
            },
        )
    if status == "gate_fail":
        return html.Span(
            "FAIL",
            style={
                "fontSize": "11px",
                "fontWeight": "700",
                "color": "#b91c1c",
                "backgroundColor": "#fee2e2",
                "padding": "2px 8px",
                "borderRadius": "10px",
            },
        )
    if status == "empty":
        return html.Span(
            "EMPTY",
            style={
                "fontSize": "11px",
                "fontWeight": "600",
                "color": "#475569",
                "backgroundColor": "#f1f5f9",
                "padding": "2px 8px",
                "borderRadius": "10px",
            },
        )
    if status == "uninitialized":
        return html.Span(
            "UNINIT",
            style={
                "fontSize": "11px",
                "fontWeight": "600",
                "color": "#64748b",
                "backgroundColor": "#f1f5f9",
                "border": f"1px solid {C_LINE}",
                "padding": "1px 7px",
                "borderRadius": "10px",
            },
        )
    return html.Span(
        "ERROR",
        style={
            "fontSize": "11px",
            "fontWeight": "700",
            "color": "#991b1b",
            "backgroundColor": "#fecaca",
            "padding": "2px 8px",
            "borderRadius": "10px",
        },
    )


def _render_overview_kpis(ov: dict[str, Any]) -> html.Div:
    def _kpi(label: str, value: Any, color: str = C_TEXT) -> html.Div:
        return html.Div(
            style={
                "flex": "1",
                "minWidth": "130px",
                "padding": "8px 14px",
                "borderRight": f"1px solid {C_LINE}",
            },
            children=[
                html.Div(label, style={"fontSize": "11.5px", "color": C_MUTED, "fontWeight": "500"}),
                html.Div(str(value), style={"fontSize": "22px", "fontWeight": "700", "color": color, "marginTop": "2px"}),
            ],
        )

    att_count = int(ov.get("attention_count", 0))
    pending_total = sum(int(p.get("pending_drops") or 0) for p in (ov.get("projects") or []))
    items = [
        _kpi("Projects", ov.get("total_projects", 0), C_TEXT),
        _kpi("Pass", ov.get("pass_count", 0), "#15803d"),
        _kpi("Attention", att_count, "#dc2626" if att_count else C_MUTED),
        _kpi("Pending", pending_total, "#b45309" if pending_total else C_MUTED),
    ]
    items[-1].style["borderRight"] = "none"
    return html.Div(
        style={
            **_CARD,
            "padding": "4px 6px",
            "display": "flex",
            "flexWrap": "wrap",
            "alignItems": "stretch",
        },
        children=items,
    )


def _render_overview_table(
    rows: list[dict[str, Any]],
    platform_filter: Optional[str] = None,
    status_filter: Optional[str] = None,
    search_text: Optional[str] = None,
) -> html.Div:
    q = (search_text or "").strip().lower()
    filtered = []
    for r in rows:
        if platform_filter and platform_filter != "all" and r.get("platform") != platform_filter:
            continue
        st = r.get("status")
        if status_filter == "attention" and st == "ok":
            continue
        elif status_filter and status_filter not in ("all", "attention") and st != status_filter:
            continue
        if q:
            hay = " ".join(
                str(r.get(k) or "")
                for k in ("platform", "project", "key", "latest_release", "latest_author")
            ).lower()
            if q not in hay:
                continue
        filtered.append(r)

    if not filtered:
        return html.Div(
            "No projects match the current filter.",
            style={"padding": "20px 8px", "color": C_MUTED, "fontSize": "13px"},
        )

    th_style = {
        "textAlign": "left",
        "fontSize": "11.5px",
        "fontWeight": "600",
        "color": C_MUTED,
        "padding": "8px 10px",
        "borderBottom": f"1px solid {C_LINE}",
        "whiteSpace": "nowrap",
    }
    headers = [
        "Project",
        "Latest",
        "Gate",
        "Changes",
        "Updated",
    ]
    body_rows = []
    for r in filtered:
        st = str(r.get("status") or "")
        is_fail = st in ("gate_fail", "error")
        is_muted = st in ("empty", "uninitialized")
        row_bg = "#fff1f2" if is_fail else "transparent"
        td_base = {
            "padding": "7px 10px",
            "fontSize": "12.5px",
            "borderBottom": "1px solid #f1f5f9",
            "color": C_FAINT if is_muted else C_TEXT,
            "whiteSpace": "nowrap",
        }
        href = f"/?{urlencode({'platform': r['platform'], 'project': r['project']})}"
        rel_label = r.get("latest_release") or "—"
        ch_inst = int(r.get("changed_instances") or 0)
        ch_slots = int(r.get("changed_slots") or 0)
        if not r.get("latest_release"):
            changes_label = "—"
        elif ch_inst > 1:
            changes_label = f"{ch_slots} slots · {ch_inst} inst"
        else:
            changes_label = f"{ch_slots} slots"
        drops = int(r.get("pending_drops") or 0)
        latest_children: list[Any] = [
            html.Span(rel_label, style={"fontFamily": MONO, "fontSize": "12px"}),
        ]
        if r.get("latest_maturity"):
            latest_children.append(
                html.Span(
                    _maturity_text(r.get("latest_maturity")),
                    style={"marginLeft": "8px", "fontSize": "11.5px"},
                )
            )
        if drops > 0:
            latest_children.append(
                html.Span(
                    f"+{drops} pending",
                    style={
                        "marginLeft": "8px",
                        "fontSize": "11px",
                        "fontWeight": "600",
                        "color": "#b45309",
                        "backgroundColor": "#fef3c7",
                        "padding": "1px 6px",
                        "borderRadius": "10px",
                    },
                )
            )
        body_rows.append(
            html.Tr(
                style={"backgroundColor": row_bg},
                children=[
                    html.Td(
                        html.Div(
                            [
                                html.Span(
                                    r["platform"],
                                    style={
                                        "fontSize": "11px",
                                        "fontWeight": "600",
                                        "fontFamily": MONO,
                                        "color": "#1d4ed8" if not is_muted else C_MUTED,
                                        "backgroundColor": "#eff6ff" if not is_muted else "#f8fafc",
                                        "padding": "1px 6px",
                                        "borderRadius": "5px",
                                        "marginRight": "8px",
                                    },
                                ),
                                html.A(
                                    r["project"],
                                    href=href,
                                    style={
                                        "fontWeight": "600",
                                        "color": "#0f172a" if not is_muted else C_MUTED,
                                        "textDecoration": "none",
                                    },
                                ),
                            ],
                            style={"display": "flex", "alignItems": "center"},
                        ),
                        style=td_base,
                    ),
                    html.Td(latest_children, style=td_base),
                    html.Td(_render_ws_status_badge(st, r.get("gate_passed")), style=td_base),
                    html.Td(changes_label, style={**td_base, "color": C_MUTED, "fontSize": "12px"}),
                    html.Td(
                        r.get("latest_date") or "—",
                        style={**td_base, "fontFamily": MONO, "fontSize": "12px", "color": C_MUTED},
                    ),
                ],
            )
        )

    count_note = (
        [
            html.Div(
                f"{len(filtered)} of {len(rows)} projects",
                style={"fontSize": "11.5px", "color": C_FAINT, "marginBottom": "6px"},
            )
        ]
        if len(filtered) != len(rows)
        else []
    )
    return html.Div(
        count_note
        + [
            html.Div(
                html.Table(
                    [
                        html.Thead(html.Tr([html.Th(h, style=th_style) for h in headers])),
                        html.Tbody(body_rows),
                    ],
                    style={"width": "100%", "borderCollapse": "collapse"},
                ),
                style={"overflowX": "auto"},
            ),
        ]
    )


def _render_empty_project_card(ws: WorkspaceSpec, pctx: dict[str, Any]) -> html.Div:
    status = pctx.get("status")
    key = pctx.get("key")
    platform = pctx.get("platform")
    project = pctx.get("project")
    if status == "uninitialized":
        title = f"{key} is not initialized yet"
        desc = "Initialize its metadata Git repository to start tracking releases."
        cmd = f"sramver workspace init --workspace {ws.config_path} --platform {platform} --project {project}"
    elif status == "empty":
        title = f"{key} has no releases yet"
        desc = "The metadata repository is initialized, waiting for its first ingest."
        cmd = f"sramver ingest --repo {pctx['repo']} --release <release_id> {pctx['data_dir']}"
    else:
        title = f"{key} could not be loaded"
        desc = str(pctx.get("error") or "unknown error")
        cmd = ""

    children: list[Any] = [
        html.Div(title, style={"fontSize": "15px", "fontWeight": "600", "color": C_TEXT}),
        html.Div(desc, style={"fontSize": "13px", "color": C_MUTED, "marginTop": "6px"}),
        html.Div(
            f"data_dir: {pctx.get('data_dir')}   ·   repo: {pctx.get('repo')}",
            style={"fontSize": "11.5px", "fontFamily": MONO, "color": C_FAINT, "marginTop": "10px"},
        ),
    ]
    if cmd:
        children.append(
            html.Pre(
                cmd,
                style={
                    "marginTop": "12px",
                    "padding": "10px 12px",
                    "backgroundColor": "#f8fafc",
                    "border": f"1px solid {C_LINE}",
                    "borderRadius": "6px",
                    "fontSize": "12px",
                    "fontFamily": MONO,
                    "color": C_TEXT,
                    "overflowX": "auto",
                },
            )
        )
    return html.Div(style=_CARD, children=children)


def create_workspace_app(workspace: Path | str) -> Dash:
    ws = load_workspace(workspace)
    initial_ov = build_overview(ws, use_cache=True)
    platforms = sorted(ws.platforms.keys())
    platform_options = [{"label": p, "value": p} for p in platforms]

    app = Dash(__name__, suppress_callback_exceptions=True)
    app.title = f"sramver · {ws.name}"
    app.index_string = (
        "<!DOCTYPE html><html><head>{%metas%}<title>{%title%}</title>{%favicon%}{%css%}"
        "<style>" + INDEX_CSS + "</style></head><body>{%app_entry%}"
        "<footer>{%config%}{%scripts%}{%renderer%}</footer></body></html>"
    )

    app.layout = html.Div(
        style={
            "fontFamily": FONT,
            "backgroundColor": C_BG,
            "minHeight": "100vh",
            "padding": "16px 24px 28px 24px",
            "color": C_TEXT,
        },
        children=[
            dcc.Location(id="ws-url", refresh=False),
            dcc.Store(id="ws-active-project", data=None),
            html.Div(
                style={"maxWidth": "1240px", "margin": "0 auto"},
                children=[
                    # ---- single-line unified top bar ----
                    html.Div(
                        style={
                            "display": "flex",
                            "alignItems": "center",
                            "gap": "10px",
                            "flexWrap": "wrap",
                            "marginBottom": "14px",
                            "paddingBottom": "10px",
                            "borderBottom": f"1px solid {C_LINE}",
                        },
                        children=[
                            html.A(
                                "sramver",
                                href="/",
                                style={
                                    "fontSize": "15px",
                                    "fontWeight": "700",
                                    "color": "#2563eb",
                                    "textDecoration": "none",
                                },
                            ),
                            html.A(
                                "Overview",
                                id="ws-overview-btn",
                                href="/",
                                style={
                                    "fontSize": "12px",
                                    "fontWeight": "600",
                                    "color": C_TEXT,
                                    "backgroundColor": "#ffffff",
                                    "border": f"1px solid {C_LINE}",
                                    "borderRadius": "6px",
                                    "padding": "4px 10px",
                                    "textDecoration": "none",
                                },
                            ),
                            dcc.Dropdown(
                                id="ws-platform-select",
                                options=platform_options,
                                value=None,
                                placeholder="Platform",
                                clearable=True,
                                style={**_DD, "width": "125px", "fontWeight": "600"},
                            ),
                            dcc.Dropdown(
                                id="ws-project-select",
                                options=[],
                                value=None,
                                placeholder="Project",
                                clearable=True,
                                style={**_DD, "width": "190px", "fontWeight": "600"},
                            ),
                            html.Div(
                                id="ws-instance-wrap",
                                style={"display": "none"},
                                children=[
                                    dcc.Dropdown(
                                        id="instance-select",
                                        options=[],
                                        value=None,
                                        placeholder="Instance",
                                        clearable=False,
                                        style={**_DD, "width": "280px", "fontWeight": "600"},
                                    )
                                ],
                            ),
                            html.Span(
                                id="ws-top-stats",
                                children=f"{initial_ov['platform_count']} platforms · {initial_ov['total_projects']} projects",
                                style={"fontSize": "12px", "color": C_FAINT, "marginLeft": "auto"},
                            ),
                        ],
                    ),
                    # ---- Overview pane ----
                    html.Div(
                        id="ws-overview-pane",
                        style={"display": "block"},
                        children=[
                            html.Div(id="ws-ov-kpis", children=_render_overview_kpis(initial_ov)),
                            html.Div(
                                style=_CARD,
                                children=[
                                    html.Div(
                                        style={
                                            "display": "flex",
                                            "alignItems": "center",
                                            "gap": "10px",
                                            "flexWrap": "wrap",
                                            "marginBottom": "12px",
                                        },
                                        children=[
                                            html.Span(
                                                "Projects",
                                                style={"fontSize": "14px", "fontWeight": "600", "marginRight": "6px"},
                                            ),
                                            dcc.Dropdown(
                                                id="ws-ov-platform",
                                                options=[
                                                    {"label": "All platforms", "value": "all"},
                                                    *[{"label": p, "value": p} for p in platforms],
                                                ],
                                                value="all",
                                                clearable=False,
                                                style={**_DD, "width": "150px"},
                                            ),
                                            dcc.Dropdown(
                                                id="ws-ov-status",
                                                options=[
                                                    {"label": "All statuses", "value": "all"},
                                                    {"label": "Attention", "value": "attention"},
                                                    {"label": "Gate FAIL", "value": "gate_fail"},
                                                    {"label": "PASS", "value": "ok"},
                                                    {"label": "Empty", "value": "empty"},
                                                    {"label": "Uninitialized", "value": "uninitialized"},
                                                ],
                                                value="all",
                                                clearable=False,
                                                style={**_DD, "width": "155px"},
                                            ),
                                            dcc.Input(
                                                id="ws-ov-search",
                                                type="text",
                                                value="",
                                                placeholder="Search project, platform, or release…",
                                                style={
                                                    "fontSize": "12.5px",
                                                    "padding": "6px 10px",
                                                    "borderRadius": "6px",
                                                    "border": f"1px solid {C_LINE}",
                                                    "width": "260px",
                                                    "outline": "none",
                                                },
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        id="ws-ov-table",
                                        children=_render_overview_table(initial_ov["projects"]),
                                    ),
                                ],
                            ),
                        ],
                    ),
                    # ---- Project Detail pane (reuses exact 4 single-repo cards) ----
                    html.Div(
                        id="ws-detail-pane",
                        style={"display": "none"},
                        children=[
                            html.Div(id="ws-detail-banner"),
                            html.Div(
                                id="ws-cards-wrap",
                                style={"display": "none"},
                                children=[
                                    html.Div(
                                        style=_CARD,
                                        children=[
                                            _section_head(
                                                "Version Tree",
                                                [
                                                    html.Span(
                                                        [
                                                            html.Span(
                                                                "●",
                                                                style={"color": MATURITY_COLORS[m], "marginRight": "4px"},
                                                            ),
                                                            m,
                                                        ],
                                                        style={"fontSize": "11.5px", "color": C_MUTED},
                                                    )
                                                    for m in ("early", "pre", "rel", "eco")
                                                ],
                                                
                                            ),
                                            dcc.Graph(
                                                id="release-dag",
                                                figure=go.Figure(),
                                                config={"displayModeBar": False},
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        style=_CARD,
                                        children=[
                                            _section_head(
                                                "Provenance",
                                                [
                                                    _label("release"),
                                                    dcc.Dropdown(
                                                        id="release-select",
                                                        options=[],
                                                        value=None,
                                                        clearable=False,
                                                        style={**_DD, "width": "210px"},
                                                    ),
                                                ],
                                                
                                            ),
                                            html.Div(
                                                id="release-overview",
                                                style={
                                                    "padding": "6px 0 10px 0",
                                                    "borderBottom": "1px solid #f1f5f9",
                                                    "marginBottom": "6px",
                                                },
                                            ),
                                            html.Div(id="prov-matrix"),
                                            html.Details(
                                                [
                                                    html.Summary(
                                                        "Instance lineage",
                                                        style={"cursor": "pointer", "fontSize": "12px", "color": C_MUTED},
                                                    ),
                                                    html.Div(
                                                        id="instance-lineage",
                                                        style={"marginTop": "6px", "maxWidth": "640px"},
                                                    ),
                                                ],
                                                style={"marginTop": "10px"},
                                            ),
                                        ],
                                    ),
                                    html.Div(
                                        style=_CARD,
                                        children=[
                                            _section_head(
                                                "Diff",
                                                [
                                                    dcc.Dropdown(
                                                        id="diff-from",
                                                        options=[],
                                                        value=None,
                                                        clearable=False,
                                                        style={**_DD, "width": "190px"},
                                                    ),
                                                    html.Span("→", style={"color": C_MUTED, "fontWeight": "600"}),
                                                    dcc.Dropdown(
                                                        id="diff-to",
                                                        options=[],
                                                        value=None,
                                                        clearable=False,
                                                        style={**_DD, "width": "190px"},
                                                    ),
                                                    dcc.Dropdown(
                                                        id="diff-view",
                                                        options=[{"label": "all views", "value": "all"}],
                                                        value="all",
                                                        clearable=False,
                                                        style={**_DD, "width": "120px"},
                                                    ),
                                                    dcc.Dropdown(
                                                        id="diff-corner",
                                                        options=[{"label": "all", "value": "all"}],
                                                        value="all",
                                                        clearable=False,
                                                        placeholder="corner",
                                                        style={**_DD, "width": "170px"},
                                                    ),
                                                ],
                                            ),
                                            html.Div(id="diff-output"),
                                        ],
                                    ),
                                    html.Div(
                                        style={**_CARD, "marginBottom": "0"},
                                        children=[
                                            _section_head(
                                                "Slot provenance",
                                                [
                                                    dcc.Dropdown(
                                                        id="prov-slot",
                                                        options=[],
                                                        value=None,
                                                        clearable=False,
                                                        placeholder="select view:corner slot",
                                                        style={**_DD, "width": "260px"},
                                                    ),
                                                ],
                                                
                                            ),
                                            html.Div(id="prov-output"),
                                        ],
                                    ),
                                ],
                            ),
                        ],
                    ),
                ],
            ),
        ],
    )

    @app.callback(
        Output("ws-ov-kpis", "children"),
        Output("ws-ov-table", "children"),
        Input("ws-url", "search"),
        Input("ws-ov-platform", "value"),
        Input("ws-ov-status", "value"),
        Input("ws-ov-search", "value"),
    )
    def update_overview(
        search: Optional[str],
        ov_platform: Optional[str],
        ov_status: Optional[str],
        ov_search: Optional[str],
    ):
        ov = build_overview(ws, use_cache=True)
        return (
            _render_overview_kpis(ov),
            _render_overview_table(
                ov["projects"],
                platform_filter=ov_platform,
                status_filter=ov_status,
                search_text=ov_search,
            ),
        )

    @app.callback(
        Output("ws-url", "search"),
        Input("ws-platform-select", "value"),
        Input("ws-project-select", "value"),
        State("ws-url", "search"),
        prevent_initial_call=True,
    )
    def navigate_from_selectors(
        platform_val: Optional[str],
        project_val: Optional[str],
        current_search: Optional[str],
    ):
        trig = ctx.triggered_id
        params = parse_qs((current_search or "").lstrip("?"))
        cur_p = (params.get("platform") or [None])[0]
        cur_n = (params.get("project") or [None])[0]

        if trig == "ws-platform-select":
            if not platform_val:
                if cur_p is None and cur_n is None:
                    raise PreventUpdate
                return ""
            if platform_val == cur_p and cur_n:
                raise PreventUpdate
            refs = [r for r in discover_projects(ws) if r.platform == platform_val]
            if not refs:
                return ""
            target = refs[0].name
            new_search = "?" + urlencode({"platform": platform_val, "project": target})
            if new_search == (current_search or ""):
                raise PreventUpdate
            return new_search

        if trig == "ws-project-select":
            if not platform_val or not project_val:
                if cur_p is None and cur_n is None:
                    raise PreventUpdate
                return ""
            new_search = "?" + urlencode({"platform": platform_val, "project": project_val})
            if new_search == (current_search or ""):
                raise PreventUpdate
            return new_search

        raise PreventUpdate

    @app.callback(
        Output("ws-active-project", "data"),
        Output("ws-platform-select", "value"),
        Output("ws-project-select", "options"),
        Output("ws-project-select", "value"),
        Output("ws-instance-wrap", "style"),
        Output("instance-select", "options"),
        Output("instance-select", "value"),
        Output("release-select", "options"),
        Output("release-select", "value"),
        Output("diff-from", "options"),
        Output("diff-from", "value"),
        Output("diff-to", "options"),
        Output("diff-to", "value"),
        Output("diff-view", "options"),
        Output("diff-view", "value"),
        Output("ws-top-stats", "children"),
        Output("ws-overview-pane", "style"),
        Output("ws-detail-pane", "style"),
        Output("ws-detail-banner", "children"),
        Output("ws-cards-wrap", "style"),
        Input("ws-url", "search"),
    )
    def sync_from_url(search: Optional[str]):
        params = parse_qs((search or "").lstrip("?"))
        platform = (params.get("platform") or [None])[0]
        project = (params.get("project") or [None])[0]
        req_release = (params.get("release") or [None])[0]

        if not platform or not project:
            ov = build_overview(ws, use_cache=True)
            stats = f"{ov['platform_count']} platforms · {ov['total_projects']} projects"
            return (
                None,
                None,
                [],
                None,
                {"display": "none"},
                [],
                None,
                [],
                None,
                [],
                None,
                [],
                None,
                [{"label": "all views", "value": "all"}],
                "all",
                stats,
                {"display": "block"},
                {"display": "none"},
                None,
                {"display": "none"},
            )

        proj_refs = [r for r in discover_projects(ws) if r.platform == platform]
        proj_options = [{"label": r.name, "value": r.name} for r in proj_refs]

        try:
            pctx = _resolve_project_context(ws, platform, project, requested_release=req_release)
        except WorkspaceError as exc:
            banner = html.Div(
                style=_CARD,
                children=[
                    html.Div("Project not found", style={"fontSize": "15px", "fontWeight": "600", "color": "#b91c1c"}),
                    html.Div(str(exc), style={"fontSize": "13px", "color": C_MUTED, "marginTop": "6px"}),
                ],
            )
            return (
                None,
                platform if platform in ws.platforms else None,
                proj_options,
                None,
                {"display": "none"},
                [],
                None,
                [],
                None,
                [],
                None,
                [],
                None,
                [{"label": "all views", "value": "all"}],
                "all",
                f"{platform}/{project} · not found",
                {"display": "none"},
                {"display": "block"},
                banner,
                {"display": "none"},
            )

        active = {
            "platform": pctx["platform"],
            "project": pctx["project"],
            "key": pctx["key"],
            "repo": pctx["repo"],
            "blob_store": pctx["blob_store"],
            "status": pctx["status"],
            "instances": pctx["instances"],
            "release_ids": [r["release_id"] for r in pctx["releases"]],
        }

        if pctx["status"] != "ok":
            stats = f"{pctx['key']} · {pctx['status']}"
            return (
                active,
                pctx["platform"],
                proj_options,
                pctx["project"],
                {"display": "none"},
                [],
                None,
                [],
                None,
                [],
                None,
                [],
                None,
                [{"label": "all views", "value": "all"}],
                "all",
                stats,
                {"display": "none"},
                {"display": "block"},
                _render_empty_project_card(ws, pctx),
                {"display": "none"},
            )

        notice_el = None
        if pctx.get("notice"):
            notice_el = html.Div(
                pctx["notice"],
                style={
                    "backgroundColor": "#fef3c7",
                    "color": "#92400e",
                    "fontSize": "12.5px",
                    "padding": "8px 12px",
                    "borderRadius": "8px",
                    "marginBottom": "10px",
                },
            )

        stats = (
            f"{pctx['key']} · {len(pctx['branches'])} branches · "
            f"{len(pctx['releases'])} releases · {len(pctx['instances'])} instances"
        )
        return (
            active,
            pctx["platform"],
            proj_options,
            pctx["project"],
            {"display": "block"},
            pctx["instance_options"],
            pctx["default_instance"],
            pctx["release_options"],
            pctx["default_release"],
            pctx["release_options"],
            pctx["diff_from_default"],
            pctx["release_options"],
            pctx["default_release"],
            pctx["view_options"],
            "all",
            stats,
            {"display": "none"},
            {"display": "block"},
            notice_el,
            {"display": "block"},
        )

    @app.callback(
        Output("release-select", "value", allow_duplicate=True),
        Input("release-dag", "clickData"),
        State("ws-active-project", "data"),
        prevent_initial_call=True,
    )
    def select_release_from_dag(
        click_data: Optional[dict[str, Any]],
        active: Optional[dict[str, Any]],
    ):
        if not active or active.get("status") != "ok":
            raise PreventUpdate
        try:
            point = (click_data or {}).get("points", [])[0]
        except (IndexError, AttributeError):
            raise PreventUpdate
        release_id = point.get("customdata")
        if not release_id or release_id not in (active.get("release_ids") or []):
            raise PreventUpdate
        return release_id

    @app.callback(
        Output("release-dag", "figure"),
        Input("ws-active-project", "data"),
        Input("release-select", "value"),
    )
    def highlight_release(active: Optional[dict[str, Any]], release_value: Optional[str]):
        if not active or active.get("status") != "ok":
            return go.Figure()
        rel_ids = active.get("release_ids") or []
        sel = release_value if release_value in rel_ids else (rel_ids[0] if rel_ids else None)
        try:
            tree_data = build_tree(GitStore(Path(active["repo"])))
            return build_release_figure(tree_data, selected=sel)
        except (GitStoreError, OSError, ValueError):
            return go.Figure()

    @app.callback(
        Output("release-overview", "children"),
        Input("ws-active-project", "data"),
        Input("release-select", "value"),
    )
    def update_release_overview(active: Optional[dict[str, Any]], release_value: Optional[str]):
        if not active or active.get("status") != "ok" or not release_value:
            return ""
        if release_value not in (active.get("release_ids") or []):
            return ""
        try:
            return render_release_overview(query_release_overview(Path(active["repo"]), release_value))
        except (ValueError, OSError, RuntimeError, GitStoreError) as exc:
            return html.Div(f"error: {exc}")

    @app.callback(
        Output("prov-matrix", "children"),
        Input("ws-active-project", "data"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_prov_matrix(
        active: Optional[dict[str, Any]],
        release_value: Optional[str],
        instance_value: Optional[str],
    ):
        if not active or active.get("status") != "ok" or not release_value or not instance_value:
            return ""
        if release_value not in (active.get("release_ids") or []) or instance_value not in (active.get("instances") or []):
            return ""
        try:
            return render_provenance_matrix(
                query_provenance_matrix(Path(active["repo"]), instance_value, release_value)
            )
        except (ValueError, OSError, RuntimeError, GitStoreError, KeyError) as exc:
            return html.Div(f"Provenance unavailable: {exc}", style={"color": "#b91c1c", "fontSize": "12.5px"})

    @app.callback(
        Output("instance-lineage", "children"),
        Input("ws-active-project", "data"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_instance_lineage(
        active: Optional[dict[str, Any]],
        release_value: Optional[str],
        instance: Optional[str],
    ):
        if not active or active.get("status") != "ok" or not release_value or not instance:
            return ""
        if release_value not in (active.get("release_ids") or []) or instance not in (active.get("instances") or []):
            return ""
        try:
            lineage = query_instance_lineage(Path(active["repo"]), instance, release_value)
            if not lineage:
                return html.Div(
                    f"instance {instance} is not present in release {release_value}",
                    style={"color": C_MUTED, "fontSize": "13px"},
                )
            return html.Div(_lineage_table(lineage))
        except (ValueError, OSError, RuntimeError, GitStoreError) as exc:
            return html.Div(f"error: {exc}")

    @app.callback(
        Output("diff-corner", "options"),
        Output("diff-corner", "value"),
        Input("ws-active-project", "data"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_corner_options(
        active: Optional[dict[str, Any]],
        release_value: Optional[str],
        instance_value: Optional[str],
    ):
        default = [{"label": "all", "value": "all"}]
        if not active or active.get("status") != "ok" or not release_value or not instance_value:
            return default, "all"
        if release_value not in (active.get("release_ids") or []) or instance_value not in (active.get("instances") or []):
            return default, "all"
        try:
            slots = query_instance_slots(Path(active["repo"]), instance_value, release_value)
        except (ValueError, OSError, RuntimeError, GitStoreError):
            return default, "all"
        corners = sorted(
            {
                slot.split(":", 1)[1]
                for slot in slots
                if ":" in slot and slot.split(":", 1)[1] != "-"
            }
        )
        return default + [{"label": c, "value": c} for c in corners], "all"

    @app.callback(
        Output("prov-slot", "options"),
        Output("prov-slot", "value"),
        Input("ws-active-project", "data"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
    )
    def update_prov_slot_options(
        active: Optional[dict[str, Any]],
        release_value: Optional[str],
        instance_value: Optional[str],
    ):
        if not active or active.get("status") != "ok" or not release_value or not instance_value:
            return [], None
        if release_value not in (active.get("release_ids") or []) or instance_value not in (active.get("instances") or []):
            return [], None
        try:
            slots = query_instance_slots(Path(active["repo"]), instance_value, release_value)
        except (ValueError, OSError, RuntimeError, GitStoreError):
            return [], None
        options = [{"label": slot, "value": slot} for slot in slots]
        return options, (slots[0] if slots else None)

    @app.callback(
        Output("diff-output", "children"),
        Input("ws-active-project", "data"),
        Input("diff-from", "value"),
        Input("diff-to", "value"),
        Input("diff-view", "value"),
        Input("instance-select", "value"),
        Input("diff-corner", "value"),
    )
    def update_diff(
        active: Optional[dict[str, Any]],
        from_id: Optional[str],
        to_id: Optional[str],
        view: Optional[str],
        instance: Optional[str],
        corner: Optional[str],
    ):
        if not active or active.get("status") != "ok" or not from_id or not to_id or not instance:
            return ""
        rel_ids = active.get("release_ids") or []
        if from_id not in rel_ids or to_id not in rel_ids or instance not in (active.get("instances") or []):
            return ""
        try:
            repo_path = Path(active["repo"])
            cas_path = Path(active["blob_store"])
            result = query_diff(
                repo_path,
                cas_path,
                instance,
                from_id,
                to_id,
                view=None if view in (None, "", "all") else view,
                corner=None if corner in (None, "", "all") else corner,
            )
            totals: Optional[dict[str, int]] = None
            try:
                slots = query_instance_slots(repo_path, instance, to_id)
                totals = {}
                for slot in slots:
                    v = slot.split(":", 1)[0]
                    totals[v] = totals.get(v, 0) + 1
            except (ValueError, OSError, RuntimeError, GitStoreError):
                totals = None
            return _diff_cards(result, totals)
        except (ValueError, OSError, RuntimeError, GitStoreError) as exc:
            return html.Div(f"error: {exc}", style={"color": "#b91c1c", "fontSize": "12.5px"})

    @app.callback(
        Output("prov-output", "children"),
        Input("ws-active-project", "data"),
        Input("release-select", "value"),
        Input("instance-select", "value"),
        Input("prov-slot", "value"),
    )
    def update_provenance(
        active: Optional[dict[str, Any]],
        release_value: Optional[str],
        instance_value: Optional[str],
        slot_value: Optional[str],
    ):
        if not active or active.get("status") != "ok" or not release_value or not instance_value or not slot_value:
            return ""
        if release_value not in (active.get("release_ids") or []) or instance_value not in (active.get("instances") or []):
            return ""
        try:
            return render_provenance(
                query_provenance(Path(active["repo"]), instance_value, slot_value, release_value)
            )
        except (ValueError, OSError, RuntimeError, GitStoreError) as exc:
            return html.Div(f"error: {exc}")

    return app


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m sramver.webapp",
        description="Launch the read-only sramver v2 Dash view (single repo or multi-platform workspace portal)",
    )
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--repo", help="path to a single v2 metadata repository")
    target.add_argument("--workspace", help="path to workspace.yaml for multi-platform portal mode")
    parser.add_argument("--blob-store", help="path to the CAS blob store (single-repo mode)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8050)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.workspace:
            ws_path = Path(args.workspace).resolve()
            ws = load_workspace(ws_path)
            app = create_workspace_app(ws_path)
            print(
                f"[sramver] mode=workspace-portal  platforms={len(ws.platforms)}  "
                f"projects={len(discover_projects(ws))}  url=http://{args.host}:{args.port}",
                flush=True,
            )
        else:
            repo_path = Path(args.repo).resolve()
            app = create_app(repo_path, args.blob_store)
            print(
                f"[sramver] mode=single-repo  repo={repo_path}  url=http://{args.host}:{args.port}\n"
                f"[sramver] tip: pass --workspace <workspace.yaml> for multi-platform / multi-project portal",
                flush=True,
            )
    except (ValueError, OSError, RuntimeError, GitStoreError, WorkspaceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    app.run(host=args.host, port=args.port, debug=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
