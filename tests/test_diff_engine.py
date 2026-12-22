import hashlib
from pathlib import Path
import gdstk
from scripts.inject_header import inject_into_text
from sramver.diff_engine import diff_artifacts, diff_gds, diff_lef, diff_liberty, diff_text
from sramver.header import parse_header_text, strip_header_text
from sramver.models import ArtifactRecord, BlobRef, HeaderInfo, Identification

def _record(name, text, view, version="100e", release="R1"):
    data = text.encode("utf-8")
    parsed = parse_header_text(text)
    canonical = strip_header_text(text, Path(name).suffix)
    return ArtifactRecord(
        filename=name, blob=BlobRef(hashlib.sha256(data).hexdigest(), len(data)),
        raw_sha256=hashlib.sha256(data).hexdigest(),
        canonical_sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        header=parsed.info, identification=Identification("registry", "macro", "-"),
        delivered_release=release, delivered_revision=None,
        semantic_origin_release=release, semantic_origin_revision=None,
        source_rel_path=name,
    )

class _Boom:
    def get(self, sha):
        raise AssertionError("blobstore must not be read")

def test_metadata_only_and_unchanged_short_circuit():
    body = "VERSION 5.4 ;\nMACRO m\nEND m\n"
    a = inject_into_text(body, ".lef", create_by="n1", date="2026-06-25 18:38:51", tool_name="T", version="100e", build_date="2026-06-17", tag="")
    b = inject_into_text(body, ".lef", create_by="n1", date="2026-06-26 09:00:00", tool_name="T", version="100f", build_date="2026-06-17", tag="")
    ra, rb = _record("m.lef", a, "lef"), _record("m.lef", b, "lef", "100f", "R2")
    assert ra.canonical_sha256 == rb.canonical_sha256
    res = diff_artifacts(ra, rb, "lef", _Boom())
    assert res["kind"] == "metadata_only"
    assert res["header_before"]["version"] == "100e" and res["header_after"]["version"] == "100f"
    assert diff_artifacts(ra, ra, "lef", _Boom())["kind"] == "unchanged"

def test_lef_and_liberty_structured_diff():
    lef_a = "VERSION 5.4 ;\nMACRO m\n  PIN a\n    LAYER met4 ;\n    RECT 115.6 0.0 115.98 1.06 ;\n  END a\n  OBS\n    LAYER met3 ;\n    RECT 0 0 1 1 ;\n  END\nEND m\n"
    lef_b = lef_a.replace("115.98 1.06", "116.10 1.20").replace("    LAYER met3 ;\n    RECT 0 0 1 1 ;", "    LAYER met3 ;\n    RECT 10.00 10.00 20.00 20.00 ;\n    RECT 0 0 1 1 ;")
    lef = diff_lef(lef_a, lef_b, "a", "b")
    assert lef["kind"] == "lef" and len(lef["changed_pins"]) == 1
    assert lef["obs_changes"][0]["layer"] == "met3"
    assert "10.00 10.00 20.00 20.00" in lef["obs_changes"][0]["added_rects"]
    lib_a = 'library (m) {\n  cell (c) {\n    cell_rise (delay) {\n      values ( "1.000000", "2.000000" );\n    }\n  }\n}\n'
    lib_b = lib_a.replace("1.000000", "1.035000").replace("2.000000", "2.070000")
    lib = diff_liberty(lib_a, lib_b)
    assert lib["changed_tables_count"] == 1
    assert abs(lib["max_rel_pct"] - 3.5) < 0.01

def _gds_bytes(tmp_path, extra):
    p = tmp_path / ("a.gds" if not extra else "b.gds")
    lib = gdstk.Library("t")
    cell = gdstk.Cell("top")
    cell.add(gdstk.rectangle((0, 0), (10, 10), layer=71, datatype=20))
    if extra:
        cell.add(gdstk.rectangle((20, 0), (24, 2.5), layer=71, datatype=20))
    lib.add(cell)
    lib.write_gds(str(p))
    return p.read_bytes()

def test_gds_xor_area_10_um2(tmp_path):
    a, b = _gds_bytes(tmp_path, False), _gds_bytes(tmp_path, True)
    res = diff_gds(a, b)
    assert res["kind"] == "gds"
    assert abs(res["total_xor_area_um2"] - 10.0) < 1e-6
    ld = [x for x in res["layer_diffs"] if x.get("layer") == 71 and x.get("datatype") == 20][0]
    assert abs(ld["xor_area_um2"] - 10.0) < 1e-6

def test_text_structural_summary_and_unified_diff():
    cdl = diff_text("cdl", ".SUBCKT m\nX0 a b c W=0.21\n.ENDS\n", ".SUBCKT m\nX0 a b c W=0.24\n.ENDS\n", "a", "b")
    assert cdl["kind"] == "text" and cdl["summary_before"]["instance_count"] == 1
    assert "W=0.24" in cdl["text_diff"]["unified_diff"]
    v = diff_text("verilog", "module m;\n  parameter DELAY = 3 ;\nendmodule\n", "module m;\n  parameter DELAY = 4 ;\nendmodule\n", "a", "b")
    assert v["summary_before"]["parameters"]["DELAY"] == " 3" and v["summary_after"]["parameters"]["DELAY"] == " 4"
    assert v["summary_changed"] is True


def _write_gds(tmp_path, name, build):
    lib = gdstk.Library("t")
    build(lib)
    p = tmp_path / name
    lib.write_gds(str(p))
    return p.read_bytes()


def test_gds_diff_flattens_references_arrays_and_multiple_tops(tmp_path):
    # H1: top cell has no polygons of its own; only a placed child reference moves.
    def build_ref(origin):
        def _b(lib):
            child = gdstk.Cell("child")
            child.add(gdstk.rectangle((0, 0), (10, 10), layer=1, datatype=0))
            top = gdstk.Cell("top")
            top.add(gdstk.Reference(child, origin=origin))
            lib.add(child, top)
        return _b

    a = _write_gds(tmp_path, "ref_a.gds", build_ref((0, 0)))
    b = _write_gds(tmp_path, "ref_b.gds", build_ref((5, 0)))
    res = diff_gds(a, b)
    assert abs(res["total_xor_area_um2"] - 100.0) < 1e-6
    assert any(ld.get("layer") == 1 and ld.get("datatype") == 0 for ld in res["layer_diffs"])

    # Array/repetition count change must also be observed after flatten.
    def build_array(cols):
        def _b(lib):
            child = gdstk.Cell("child")
            child.add(gdstk.rectangle((0, 0), (10, 10), layer=2, datatype=0))
            top = gdstk.Cell("top")
            top.add(gdstk.Reference(child, origin=(0, 0), columns=cols, rows=1, spacing=(20, 0)))
            lib.add(child, top)
        return _b

    arr_a = _write_gds(tmp_path, "arr_a.gds", build_array(2))
    arr_b = _write_gds(tmp_path, "arr_b.gds", build_array(3))
    arr = diff_gds(arr_a, arr_b)
    assert abs(arr["total_xor_area_um2"] - 100.0) < 1e-6

    # Two top-level cells: changing only the second top cell must be caught.
    def build_multi(second_extra):
        def _b(lib):
            t1 = gdstk.Cell("top1")
            t1.add(gdstk.rectangle((0, 0), (10, 10), layer=3, datatype=0))
            t2 = gdstk.Cell("top2")
            t2.add(gdstk.rectangle((0, 0), (10, 10), layer=3, datatype=0))
            if second_extra:
                t2.add(gdstk.rectangle((20, 0), (25, 0 + 2), layer=3, datatype=0))
            lib.add(t1, t2)
        return _b

    m_a = _write_gds(tmp_path, "multi_a.gds", build_multi(False))
    m_b = _write_gds(tmp_path, "multi_b.gds", build_multi(True))
    multi = diff_gds(m_a, m_b)
    assert abs(multi["total_xor_area_um2"] - 10.0) < 1e-6


def test_gds_signature_collision_not_skipped(tmp_path):
    # Same bbox (10x10), same vertex count (3), same area (50) but mirrored triangles.
    def build(flip):
        def _b(lib):
            cell = gdstk.Cell("top")
            pts = [(0, 0), (10, 0), (0, 10)] if not flip else [(10, 10), (0, 10), (10, 0)]
            cell.add(gdstk.Polygon(pts, layer=9, datatype=0))
            lib.add(cell)
        return _b

    a = _write_gds(tmp_path, "tri_a.gds", build(False))
    b = _write_gds(tmp_path, "tri_b.gds", build(True))
    res = diff_gds(a, b)
    assert res["total_xor_area_um2"] > 0
    assert any(ld.get("layer") == 9 for ld in res["layer_diffs"])
