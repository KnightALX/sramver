"""Unit tests for view-level corner aggregation (presentation helpers)."""
from sramver import corner_view as cv


def _prow(view, corner, status, delivered="R1", origin="R1", ver="100e", date="2026-06-25 10:00:00"):
    return {
        "slot": f"{view}:{corner}",
        "view": view,
        "corner": corner,
        "status": status,
        "delivered_release": delivered,
        "semantic_origin_release": origin,
        "compiler_version": ver,
        "header_date": date,
    }


def _corners(n):
    out = []
    for p in ("SS", "TT", "FF"):
        for v in ("0p72V", "0p81V", "0p90V", "0p99V"):
            for t in ("m40C", "25C", "125C"):
                for rc in ("cworst", "rcworst", "typical", "rcbest", "cbest"):
                    out.append(f"{p}_{v}_{t}_{rc}")
    return out[:n]


def test_single_slot_views_stay_single_rows():
    rows = [_prow("avm", "-", "INHERITED"), _prow("lef", "-", "METADATA_ONLY", "R2", "R1")]
    groups = cv.group_provenance_rows(rows)
    assert [g["view"] for g in groups] == ["avm", "lef"]
    assert all(not g["multi"] for g in groups)


def test_provenance_groups_by_view_exception_first():
    corners = _corners(180)
    rows = [_prow("avm", "-", "INHERITED")]
    for i, c in enumerate(corners):
        if i < 42:
            rows.append(_prow("nldm", c, "MODIFIED", "R3", "R3", "100g", "2026-07-03 14:20:00"))
        else:
            rows.append(_prow("nldm", c, "INHERITED"))
    groups = cv.group_provenance_rows(rows)
    assert len(groups) == 2  # one main row per view, not 181 rows
    nldm = next(g for g in groups if g["view"] == "nldm")
    assert nldm["multi"] and nldm["total"] == 180
    assert nldm["summary"] == "42 modified · 138 inherited"
    assert len(nldm["changed_shown"]) == 5
    assert len(nldm["changed_more"]) == 37
    assert len(nldm["inherited"]) == 138
    assert nldm["delivered"] == "R1/R3"
    assert nldm["version"] == "100g/100e"
    assert nldm["date"] == "2026-06-25…07-03"
    assert not nldm["all_inherited"]
    assert set(nldm["inherited_groups"]) <= {"SS", "TT", "FF"}


def test_all_inherited_multi_corner_view():
    rows = [_prow("nldm", c, "INHERITED") for c in _corners(7)]
    g = cv.group_provenance_rows(rows)[0]
    assert g["all_inherited"]
    assert g["summary"] == "7 inherited"
    assert g["inherited_uniform"] == "all R1 · 100e"
    assert g["delivered"] == "R1"


def test_release_summary_variants():
    assert cv.release_summary(["R1", "R1"]) == "R1"
    assert cv.release_summary(["R1", "R4", "R1"]) == "R1/R4"
    assert cv.release_summary(["R1"] * 5 + ["R2", "R3"]) == "R1/R3+1"
    assert cv.process_group("SS_0p90V_125C_cworst") == "SS"
    assert cv.process_group("-") == "OTHER"


def _dslot(corner, rel, status="CHANGED", absd=0.1):
    return {
        "view": "nldm",
        "corner": corner,
        "slot": f"nldm:{corner}",
        "status": status,
        "diffs": [{
            "kind": "nldm",
            "max_rel_pct": rel,
            "max_abs_delta": absd,
            "changed_tables_count": 1,
            "total_tables_b": 1,
        }],
    }


def test_diff_small_view_keeps_cards():
    groups = cv.group_diff_slots([_dslot("SS_1p8V_25C", 3.5)])
    assert len(groups) == 1 and not groups[0]["aggregate"]


def test_diff_large_view_aggregates_and_ranks_top8():
    corners = _corners(42)
    slots = [_dslot(c, float((i * 7) % 42) / 4 + 0.5, absd=0.01 * i) for i, c in enumerate(corners)]
    groups = cv.group_diff_slots(slots, {"nldm": 180})
    g = groups[0]
    assert g["aggregate"]
    assert g["changed"] == 42 and g["total"] == 180
    assert len(g["top"]) == 8 and len(g["rest"]) == 34
    rels = [cv.slot_magnitude(s)[0] for s in g["ranked"]]
    assert rels == sorted(rels, reverse=True)
    assert g["worst"] is g["ranked"][0]
    assert g["max_rel"] == max(rels)
    assert g["breakdown"] == "42 changed"
    assert cv.tables_label(g["top"][0]) == "1 / 1"


def test_diff_severity_beats_magnitude():
    slots = [_dslot("TT_25C", 9.0, "METADATA_ONLY"), _dslot("SS_25C", 1.0, "CHANGED")]
    ranked = cv.rank_diff_slots(slots)
    assert [s["corner"] for s in ranked] == ["SS_25C", "TT_25C"]
