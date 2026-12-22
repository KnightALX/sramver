"""Pure per-view artifact diff engine (text/CDL/CPF/AVM/Verilog, LEF, Liberty, GDS, DB)."""

from __future__ import annotations

import copy

import difflib
import hashlib
import re
import tempfile
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .blobstore import BlobStore
from .cache import DIFF_ARTIFACT_CACHE, _MISS
from .header import strip_header_text
from .models import ArtifactRecord

VIEW_EXTENSIONS = {
    "lef": ".lef",
    "nldm": ".lib",
    "verilog": ".v",
    "vlog": ".v",
    "cdl": ".sp",
    "cpf": ".cpf",
    "avm": ".avm",
    "fastscan": ".mdt",
    "masis": ".masis",
    "ascii": ".ascii",
}


def _unified_diff_lines(text_a: str, text_b: str, label_a: str, label_b: str, max_lines: int = 80) -> Dict[str, Any]:
    lines_a = text_a.splitlines()
    lines_b = text_b.splitlines()
    diff = list(difflib.unified_diff(lines_a, lines_b, fromfile=label_a, tofile=label_b, lineterm="", n=2))
    added = sum(1 for ln in diff if ln.startswith("+") and not ln.startswith("+++"))
    removed = sum(1 for ln in diff if ln.startswith("-") and not ln.startswith("---"))
    return {
        "added_lines": added,
        "removed_lines": removed,
        "total_diff_lines": len(diff),
        "truncated": len(diff) > max_lines,
        "unified_diff": "\n".join(diff[:max_lines]),
    }


def _parse_lef_structure(text: str) -> Dict[str, Any]:
    size_m = re.search(r"^\s*SIZE\s+([\d.]+)\s+BY\s+([\d.]+)\s*;", text, re.MULTILINE)
    size = (float(size_m.group(1)), float(size_m.group(2))) if size_m else None

    pins: Dict[str, List[Tuple[str, str]]] = {}
    obs: Dict[str, List[str]] = defaultdict(list)

    in_pin: Optional[str] = None
    in_obs = False
    cur_layer: Optional[str] = None

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        m_pin = re.match(r"^PIN\s+(\S+)", line)
        if m_pin:
            in_pin = m_pin.group(1)
            in_obs = False
            pins.setdefault(in_pin, [])
            cur_layer = None
            continue
        if in_pin and line.startswith(f"END {in_pin}"):
            in_pin = None
            cur_layer = None
            continue
        if line == "OBS":
            in_obs = True
            in_pin = None
            cur_layer = None
            continue
        if in_obs and line == "END":
            in_obs = False
            cur_layer = None
            continue
        m_layer = re.match(r"^LAYER\s+(\S+)\s*;", line)
        if m_layer:
            cur_layer = m_layer.group(1)
            continue
        m_rect = re.match(r"^RECT\s+(.+?)\s*;", line)
        if m_rect and cur_layer:
            coords = " ".join(m_rect.group(1).split())
            if in_pin:
                pins[in_pin].append((cur_layer, coords))
            elif in_obs:
                obs[cur_layer].append(coords)

    return {"size": size, "pins": pins, "obs": dict(obs)}


def diff_lef(text_a: str, text_b: str, label_a: str, label_b: str) -> Dict[str, Any]:
    ca = strip_header_text(text_a, ".lef")
    cb = strip_header_text(text_b, ".lef")
    sa = _parse_lef_structure(ca)
    sb = _parse_lef_structure(cb)

    changed_pins = []
    all_pins = sorted(set(sa["pins"].keys()) | set(sb["pins"].keys()))
    for p in all_pins:
        pa = sa["pins"].get(p)
        pb = sb["pins"].get(p)
        if pa != pb:
            changed_pins.append({"pin": p, "before": pa, "after": pb})

    obs_changes = []
    all_layers = sorted(set(sa["obs"].keys()) | set(sb["obs"].keys()))
    for ly in all_layers:
        oa = sa["obs"].get(ly, [])
        ob = sb["obs"].get(ly, [])
        if oa != ob:
            added_rects = [r for r in ob if r not in oa]
            removed_rects = [r for r in oa if r not in ob]
            obs_changes.append({
                "layer": ly,
                "count_before": len(oa),
                "count_after": len(ob),
                "added_rects": added_rects,
                "removed_rects": removed_rects,
            })

    return {
        "kind": "lef",
        "size_before": sa["size"],
        "size_after": sb["size"],
        "size_changed": sa["size"] != sb["size"],
        "pin_count_before": len(sa["pins"]),
        "pin_count_after": len(sb["pins"]),
        "changed_pins": changed_pins,
        "obs_changes": obs_changes,
        "text_diff": _unified_diff_lines(ca, cb, label_a, label_b),
    }


def _parse_liberty_luts(text: str) -> Dict[str, List[float]]:
    """Extract named timing LUTs (cell_rise, cell_fall, rise_transition, fall_transition) as flat float lists."""
    luts: Dict[str, List[float]] = {}
    cur_scope: List[str] = []
    lines = text.splitlines()
    i = 0
    scope_re = re.compile(r"^\s*(cell|bus|pin)\s*\(\s*([^)]+)\s*\)\s*\{")
    table_re = re.compile(r"^\s*(cell_rise|cell_fall|rise_transition|fall_transition)\s*\(\s*([^)]*)\s*\)\s*\{")
    float_re = re.compile(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?")

    brace_depth = 0
    scope_depths: List[Tuple[int, str]] = []

    while i < len(lines):
        line = lines[i]
        m_scope = scope_re.match(line)
        if m_scope:
            name = m_scope.group(2).strip().strip('"')
            scope_depths.append((brace_depth + 1, f"{m_scope.group(1)}:{name}"))

        m_tbl = table_re.match(line)
        if m_tbl:
            tbl_type = m_tbl.group(1)
            prefix = "/".join(s[1] for s in scope_depths) if scope_depths else "root"
            # Collect lines until closing '}' of this table block
            block_lines = [line]
            sub_depth = line.count("{") - line.count("}")
            j = i + 1
            while j < len(lines) and sub_depth > 0:
                block_lines.append(lines[j])
                sub_depth += lines[j].count("{") - lines[j].count("}")
                j += 1
            block_str = "\n".join(block_lines)
            val_m = re.search(r"values\s*\((.*?)\)\s*;", block_str, re.DOTALL)
            if val_m:
                nums = [float(x) for x in float_re.findall(val_m.group(1))]
                key = f"{prefix}/{tbl_type}"
                # Disambiguate multiple timing arcs under same pin
                idx = 1
                unique_key = key
                while unique_key in luts:
                    idx += 1
                    unique_key = f"{key}#{idx}"
                luts[unique_key] = nums
            i = j
            continue

        brace_depth += line.count("{") - line.count("}")
        while scope_depths and brace_depth < scope_depths[-1][0]:
            scope_depths.pop()
        i += 1

    return luts


def diff_liberty(text_a: str, text_b: str) -> Dict[str, Any]:
    ca = strip_header_text(text_a, ".lib")
    cb = strip_header_text(text_b, ".lib")
    luts_a = _parse_liberty_luts(ca)
    luts_b = _parse_liberty_luts(cb)

    all_keys = sorted(set(luts_a.keys()) | set(luts_b.keys()))
    changed_tables = []
    global_max_abs = 0.0
    global_max_rel_pct = 0.0
    rel_pcts_changed: List[float] = []

    for k in all_keys:
        va = luts_a.get(k)
        vb = luts_b.get(k)
        if va is None or vb is None:
            changed_tables.append({"table": k, "status": "ADDED" if va is None else "REMOVED"})
            continue
        if len(va) != len(vb):
            changed_tables.append({"table": k, "status": "SHAPE_CHANGED", "len_a": len(va), "len_b": len(vb)})
            continue
        abs_deltas = [abs(b - a) for a, b in zip(va, vb)]
        rel_pcts = [((b - a) / a * 100.0) if abs(a) > 1e-12 else (0.0 if abs(b) <= 1e-12 else 100.0) for a, b in zip(va, vb)]
        max_abs = max(abs_deltas) if abs_deltas else 0.0
        # Signed max by magnitude
        max_rel = max(rel_pcts, key=lambda x: abs(x)) if rel_pcts else 0.0
        if max_abs > 1e-9:
            global_max_abs = max(global_max_abs, max_abs)
            if abs(max_rel) > abs(global_max_rel_pct):
                global_max_rel_pct = max_rel
            rel_pcts_changed.extend(rel_pcts)
            changed_tables.append({
                "table": k,
                "max_abs_delta": round(max_abs, 6),
                "max_rel_pct": round(max_rel, 4),
                "sample_before": va[:3],
                "sample_after": vb[:3],
            })

    mean_rel_pct = (sum(rel_pcts_changed) / len(rel_pcts_changed)) if rel_pcts_changed else 0.0
    return {
        "kind": "nldm",
        "total_tables_a": len(luts_a),
        "total_tables_b": len(luts_b),
        "changed_tables_count": len(changed_tables),
        "max_abs_delta": round(global_max_abs, 6),
        "max_rel_pct": round(global_max_rel_pct, 4),
        "mean_rel_pct_changed": round(mean_rel_pct, 4),
        "changed_tables": changed_tables[:20],
    }


def _poly_layer_signature(polys: List[Any]) -> str:
    h = hashlib.sha256()
    # Hash the full rounded vertex coordinates (not just bbox/count/area) so
    # polygons with identical bbox and area but different geometry still get XORed.
    items = []
    for p in polys:
        pts = tuple(
            (round(float(pt[0]), 6), round(float(pt[1]), 6))
            for pt in p.points
        )
        items.append(pts)
    items.sort()
    h.update(repr(items).encode("utf-8"))
    return h.hexdigest()


def diff_gds(bytes_a: bytes, bytes_b: bytes) -> Dict[str, Any]:
    import gdstk  # lazy import: keep non-GDS commands working without gdstk installed

    with tempfile.TemporaryDirectory() as td:
        pa = Path(td) / "a.gds"
        pb = Path(td) / "b.gds"
        pa.write_bytes(bytes_a)
        pb.write_bytes(bytes_b)
        lib_a = gdstk.read_gds(str(pa))
        lib_b = gdstk.read_gds(str(pb))

    tops_a = lib_a.top_level()
    tops_b = lib_b.top_level()
    if not tops_a or not tops_b:
        raise ValueError(
            f"GDS has no top-level cell (a_top_count={len(tops_a)}, b_top_count={len(tops_b)})"
        )
    top_a = tops_a[0]
    top_b = tops_b[0]

    def _flattened_top_polygons(tops: List[Any]) -> List[Any]:
        # Compare the full hierarchy as seen at every top-level cell: flatten
        # deep copies so references, placements, mirrors and arrays all turn
        # into polygons without mutating the parsed libraries.
        polygons: List[Any] = []
        for idx, top in enumerate(tops):
            flat = top.copy(f"{top.name}__sramver_flat_{idx}", deep_copy=True)
            flat.flatten(apply_repetitions=True)
            polygons.extend(flat.polygons)
        return polygons

    polys_a = _flattened_top_polygons(tops_a)
    polys_b = _flattened_top_polygons(tops_b)
    group_name = top_a.name if len(tops_a) == 1 else "TOP"

    by_ld_a: Dict[Tuple[int, int], List[Any]] = defaultdict(list)
    by_ld_b: Dict[Tuple[int, int], List[Any]] = defaultdict(list)
    for p in polys_a:
        by_ld_a[(p.layer, p.datatype)].append(p)
    for p in polys_b:
        by_ld_b[(p.layer, p.datatype)].append(p)

    layer_diffs = []
    total_xor_area = 0.0
    for ld in sorted(set(by_ld_a.keys()) | set(by_ld_b.keys())):
        la = by_ld_a.get(ld, [])
        lb = by_ld_b.get(ld, [])
        if len(la) == len(lb) and _poly_layer_signature(la) == _poly_layer_signature(lb):
            continue
        if not la:
            xor_polys = list(lb)
        elif not lb:
            xor_polys = list(la)
        else:
            xor_polys = gdstk.boolean(la, lb, "xor", layer=ld[0], datatype=ld[1])
        xor_area = sum(float(p.area()) for p in xor_polys)
        if xor_area > 0 or len(la) != len(lb):
            total_xor_area += xor_area
            xor_bbox = None
            if xor_polys:
                bbs = [p.bounding_box() for p in xor_polys]
                xmin = min(float(b[0][0]) for b in bbs)
                ymin = min(float(b[0][1]) for b in bbs)
                xmax = max(float(b[1][0]) for b in bbs)
                ymax = max(float(b[1][1]) for b in bbs)
                xor_bbox = [[round(xmin, 4), round(ymin, 4)], [round(xmax, 4), round(ymax, 4)]]
            layer_diffs.append({
                "cell": group_name,
                "layer": ld[0],
                "datatype": ld[1],
                "poly_count_before": len(la),
                "poly_count_after": len(lb),
                "poly_count_delta": len(lb) - len(la),
                "xor_polygon_count": len(xor_polys),
                "xor_area_um2": round(xor_area, 6),
                "xor_bbox": xor_bbox,
            })

    bb_a = top_a.bounding_box()
    bb_b = top_b.bounding_box()
    return {
        "kind": "gds",
        "top_cell_a": top_a.name,
        "top_cell_b": top_b.name,
        "unit_m": lib_b.unit,
        "dbu_m": lib_b.precision,
        "cell_count_a": len(lib_a.cells),
        "cell_count_b": len(lib_b.cells),
        "bbox_a": [[round(float(bb_a[0][0]), 4), round(float(bb_a[0][1]), 4)], [round(float(bb_a[1][0]), 4), round(float(bb_a[1][1]), 4)]],
        "bbox_b": [[round(float(bb_b[0][0]), 4), round(float(bb_b[0][1]), 4)], [round(float(bb_b[1][0]), 4), round(float(bb_b[1][1]), 4)]],
        "changed_cell_layers_count": len(layer_diffs),
        "total_xor_area_um2": round(total_xor_area, 6),
        "layer_diffs": layer_diffs,
    }


def _structural_summary_text(view: str, text: str) -> Dict[str, Any]:
    if view == "cdl":
        return {
            "subckts": re.findall(r"^\.SUBCKT\s+(\S+)", text, re.MULTILINE | re.IGNORECASE),
            "instance_count": sum(
                1 for line in text.splitlines() if line.strip().upper().startswith(("X", "M"))
            ),
        }
    if view == "cpf":
        return {
            "power_domains": re.findall(r"create_power_domain\s+-name\s+(\S+)", text),
            "power_modes": re.findall(r"create_power_mode\s+-name\s+(\S+)", text),
        }
    if view in ("verilog", "vlog"):
        return {
            "parameters": dict(
                re.findall(r"^\s*parameter\s+(\w+)\s*=([^;]+?)\s*;", text, re.MULTILINE)
            ),
            "modules": re.findall(r"^\s*module\s+(\w+)", text, re.MULTILINE),
        }
    if view == "avm":
        return {"line_count": sum(1 for line in text.splitlines() if line.strip())}
    return {}


def diff_text(
    view: str, text_a: str, text_b: str, label_a: str, label_b: str, filename: str = ""
) -> Dict[str, Any]:
    ext = VIEW_EXTENSIONS.get(view) or (Path(filename).suffix.lower() if filename else "")
    body_a = strip_header_text(text_a, ext)
    body_b = strip_header_text(text_b, ext)
    summary_before = _structural_summary_text(view, body_a)
    summary_after = _structural_summary_text(view, body_b)
    return {
        "kind": "text",
        "view": view,
        "summary_before": summary_before,
        "summary_after": summary_after,
        "summary_changed": summary_before != summary_after,
        "text_diff": _unified_diff_lines(body_a, body_b, label_a, label_b),
    }


def diff_artifacts(
    record_a: ArtifactRecord,
    record_b: ArtifactRecord,
    view: str,
    blobstore: BlobStore,
) -> Dict[str, Any]:
    if record_a.raw_sha256 == record_b.raw_sha256 or record_a.blob.sha256 == record_b.blob.sha256:
        return {"kind": "unchanged", "view": view}
    if record_a.canonical_sha256 == record_b.canonical_sha256:
        return {
            "kind": "metadata_only",
            "view": view,
            "header_before": record_a.header.to_dict(),
            "header_after": record_b.header.to_dict(),
            "raw_sha256_before": record_a.raw_sha256,
            "raw_sha256_after": record_b.raw_sha256,
            "delivered_release_before": record_a.delivered_release,
            "delivered_release_after": record_b.delivered_release,
        }
    if view == "db":
        return {
            "kind": "db",
            "view": view,
            "raw_sha256_before": record_a.raw_sha256,
            "raw_sha256_after": record_b.raw_sha256,
            "size_before": record_a.blob.size,
            "size_after": record_b.blob.size,
            "source_rel_path_before": record_a.source_rel_path,
            "source_rel_path_after": record_b.source_rel_path,
            "note": "Opaque binary compared by SHA-256 and size only.",
        }
    sha_a = record_a.blob.sha256
    sha_b = record_b.blob.sha256
    label_a = f"{record_a.delivered_release}:{record_a.filename}"
    label_b = f"{record_b.delivered_release}:{record_b.filename}"
    opts: tuple[Any, ...] = (
        ()
        if view in ("gds", "nldm")
        else (label_a, label_b, Path(record_b.filename).suffix.lower())
    )
    cache_key = ("v1", view, sha_a, sha_b, opts)
    cached = DIFF_ARTIFACT_CACHE.get(cache_key)
    if cached is not _MISS:
        has_fn = getattr(blobstore, "exists", None)
        if has_fn is None or (has_fn(sha_a) and has_fn(sha_b)):
            return copy.deepcopy(cached)

    bytes_a = blobstore.get(sha_a)
    bytes_b = blobstore.get(sha_b)
    if view == "gds":
        result = diff_gds(bytes_a, bytes_b)
        result["view"] = view
        DIFF_ARTIFACT_CACHE.put(cache_key, result)
        return copy.deepcopy(result)
    if b"\x00" in bytes_a[:8192] or b"\x00" in bytes_b[:8192]:
        return {
            "kind": "binary",
            "view": view,
            "raw_sha256_before": record_a.raw_sha256,
            "raw_sha256_after": record_b.raw_sha256,
            "size_before": record_a.blob.size,
            "size_after": record_b.blob.size,
            "source_rel_path_before": record_a.source_rel_path,
            "source_rel_path_after": record_b.source_rel_path,
            "note": "Opaque binary compared by SHA-256 and size only.",
        }
    text_a = bytes_a.decode("utf-8", errors="replace")
    text_b = bytes_b.decode("utf-8", errors="replace")
    if view == "lef":
        result = diff_lef(text_a, text_b, label_a, label_b)
    elif view == "nldm":
        result = diff_liberty(text_a, text_b)
    else:
        result = diff_text(view, text_a, text_b, label_a, label_b, filename=record_b.filename)
    DIFF_ARTIFACT_CACHE.put(cache_key, result)
    return copy.deepcopy(result)
