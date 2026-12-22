"""Tests for macro_a flat-by-view workflow, custom views, symlinks, auto-detect, and incremental export."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import pytest

from sramver import cli, corner_view
from sramver.blobstore import DirectoryCasStore
from sramver.collector import CollectionError, collect_drop, collect_drop_report
from sramver.diff_engine import diff_artifacts
from sramver.export import ExportError, export_release, export_release_report
from sramver.index import diff_instance
from sramver.models import ArtifactRecord, BlobRef, HeaderInfo, Identification
from sramver.spec import ConfigError, load_spec
from sramver.store import GitStore
from sramver.webapp import _diff_cards, create_app, query_provenance_matrix, render_provenance_matrix

ROOT = Path(__file__).resolve().parents[1]


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _header(ver: str = "100e", date: str = "2026-11-15 10:00:00") -> str:
    return (
        "/*==============================================================================\n"
        " * Create by : eng00001\n"
        f" * Date : {date}\n"
        " *==============================================================================\n"
        " * Tool Name : DemoSRAM Compiler(STD)\n"
        f" * Version : {ver}\n"
        " * Build Date : 2026-11-01\n"
        " * Tag : \n"
        " *==============================================================================*/\n\n"
    )


def test_macro_a_example_spec_loads_custom_views_and_disables_verilog():
    spec = load_spec(ROOT / "examples" / "symlink_drop_sramver.yaml")
    assert "verilog" not in spec.views
    assert spec.views["vlog"].extensions == (".v", ".sv")
    assert spec.views["fastscan"].extensions == (".mdt",)
    assert spec.views["masis"].extensions == (".masis",)
    assert spec.views["ascii"].extensions == (".ascii",)
    assert spec.naming.auto_detect_views is True
    assert "cksum" in spec.naming.exclude_globs
    assert "vlog" in spec.gates["rel"].required_views
    assert "fastscan" in spec.gates["rel"].required_views


def test_dir_name_alias_and_duplicate_extension_protection(tmp_path: Path):
    cfg = tmp_path / "alias.yaml"
    cfg.write_text(
        "schema: sramver.project.v2\n"
        "views:\n"
        "  verilog: {dir_name: vlog}\n"
        "  fastscan: {extensions: ['.mdt'], text: true, corner: false}\n",
        encoding="utf-8",
    )
    spec = load_spec(cfg)
    assert spec.views["verilog"].dir_name == "vlog"
    assert spec.dir_name_for_view("verilog") == "vlog"
    assert "vlog" in spec.dir_names()
    assert "fastscan" in spec.views

    # Adding vlog without disabling verilog still triggers duplicate extension error
    bad = tmp_path / "dup.yaml"
    bad.write_text(
        "schema: sramver.project.v2\n"
        "views:\n"
        "  vlog: {extensions: ['.v'], text: true, corner: false}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="duplicate extension"):
        load_spec(bad)


def test_collector_skips_directory_and_file_symlinks_and_cksum(tmp_path: Path):
    spec = load_spec(ROOT / "examples" / "symlink_drop_sramver.yaml")
    baseline = tmp_path / "macro_a"
    _write(baseline / "avm" / "sram_a.avm", "PORT clk INPUT\n")
    _write(baseline / "lef" / "sram_a.lef", "MACRO sram_a\nEND sram_a\n")

    daily = tmp_path / "20261115"
    daily.mkdir()
    os.symlink(baseline / "avm", daily / "avm")
    (daily / "lef").mkdir()
    os.symlink(baseline / "lef" / "sram_a.lef", daily / "lef" / "sram_a.lef")
    _write(daily / "fastscan" / "sram_a.mdt", "model sram_a ()\n")
    _write(daily / "cksum" / "all.cksum", "12345 10 sram_a.mdt\n")
    _write(daily / "sram_a.md5", "deadbeef  sram_a.mdt\n")

    report = collect_drop_report(daily, spec)
    assert [f.source_rel_path for f in report.files] == ["fastscan/sram_a.mdt"]
    assert report.files[0].view == "fastscan"
    assert "avm" in report.skipped_symlinks
    assert "lef/sram_a.lef" in report.skipped_symlinks


def test_auto_detect_views_text_binary_corner_tie_and_strict_mode(tmp_path: Path):
    spec_strict = load_spec(ROOT / "project.yaml")
    drop = tmp_path / "drop"
    # Text non-corner unknown view with stray file
    _write(drop / "mystery" / "sram_a.myst", "line1\nline2\n")
    _write(drop / "mystery" / "sram_b.myst", "line3\n")
    _write(drop / "mystery" / "README.notes", "ignore me\n")
    _write(drop / "mystery" / "run.log", "ignored log\n")
    # Binary unknown view
    bin_dir = drop / "binview"
    bin_dir.mkdir(parents=True)
    (bin_dir / "sram_a.qbin").write_bytes(b"\x00\x01\x02\x03BINHEADER")
    # Corner-bearing unknown view
    _write(drop / "pvtrpt" / "sram_a_SS_0p81V_125C.rpt", "delay 1.2\n")
    _write(drop / "pvtrpt" / "sram_a_TT_0p90V_25C.rpt", "delay 1.0\n")
    # Tie case (1 .aaa vs 1 .bbb -> deterministic .aaa + tie warning)
    _write(drop / "tiedview" / "sram_a.bbb", "b\n")
    _write(drop / "tiedview" / "sram_a.aaa", "a\n")

    # Default strict mode rejects unclassified extensions
    with pytest.raises(CollectionError, match="unclassified extension"):
        collect_drop(drop, spec_strict)

    # Enabling auto_detect_views resolves all four subdirs cleanly
    report = collect_drop_report(drop, spec_strict, auto_detect_views=True)
    by_name = {v.name: v for v in report.auto_detected_views}
    assert set(by_name) == {"mystery", "binview", "pvtrpt", "tiedview"}
    assert by_name["mystery"].extension == ".myst"
    assert by_name["mystery"].text is True
    assert by_name["mystery"].corner is False
    assert "mystery/README.notes" in by_name["mystery"].skipped_files
    assert by_name["binview"].extension == ".qbin"
    assert by_name["binview"].text is False
    assert by_name["pvtrpt"].extension == ".rpt"
    assert by_name["pvtrpt"].corner is True
    assert by_name["tiedview"].extension == ".aaa"
    assert any("TIE:" in w for w in report.warnings)
    assert report.effective_spec is not None
    assert "mystery" in report.effective_spec.views


def test_flat_by_view_incremental_atomic_export_and_collision(tmp_path: Path):
    repo = tmp_path / "meta"
    cas_dir = tmp_path / "cas"
    spec_path = ROOT / "examples" / "symlink_drop_sramver.yaml"
    assert cli.main(["init", "--repo", str(repo), "--spec", str(spec_path), "--blob-store", str(cas_dir)]) == 0

    # R1 baseline: flat-by-view drop with 11 views
    d1 = tmp_path / "drop_r1"
    inst = "sram_macro_a_64x32"
    _write(d1 / "avm" / f"{inst}.avm", _header("100e") + "PORT clk INPUT\n")
    _write(d1 / "nldm" / f"{inst}_TT_0p90V_25C.lib", _header("100e") + 'library (x) { cell_rise (d) { values ("1.0"); } }\n')
    _write(d1 / "lef" / f"{inst}.lef", _header("100e") + f"MACRO {inst}\nEND {inst}\n")
    (d1 / "db").mkdir(parents=True, exist_ok=True)
    (d1 / "db" / f"{inst}.db").write_bytes(b"\x00DB_V1")
    _write(d1 / "cpf" / f"{inst}.cpf", _header("100e") + "create_power_domain -name PD\n")
    _write(d1 / "vlog" / f"{inst}.v", _header("100e") + f"module {inst};\nparameter W=32;\nendmodule\n")
    (d1 / "gds").mkdir(parents=True, exist_ok=True)
    (d1 / "gds" / f"{inst}.gds").write_bytes(b"\x00GDS_V1_BIG")
    _write(d1 / "cdl" / f"{inst}.sp", _header("100e") + f".SUBCKT {inst} A\n.ENDS\n")
    _write(d1 / "fastscan" / f"{inst}.mdt", _header("100e") + f"model {inst} ()\n")
    _write(d1 / "masis" / f"{inst}.masis", _header("100e") + "MASIS_V1\n")
    _write(d1 / "ascii" / f"{inst}.ascii", _header("100e") + "ASCII_V1\n")

    assert cli.main([
        "ingest", str(d1), "--repo", str(repo), "--release", "R1",
        "--maturity", "rel", "--blob-store", str(cas_dir),
    ]) == 0

    out_macro_a = tmp_path / "macro_a_out"
    cas = DirectoryCasStore(cas_dir)
    r1_written = export_release(repo, "R1", out_macro_a, cas, layout="flat-by-view")
    assert len(r1_written) == 11
    assert (out_macro_a / "vlog" / f"{inst}.v").is_file()
    assert (out_macro_a / "fastscan" / f"{inst}.mdt").is_file()
    assert (out_macro_a / "masis" / f"{inst}.masis").is_file()
    assert (out_macro_a / "ascii" / f"{inst}.ascii").is_file()

    # Record mtime of unchanged gds file
    gds_path = out_macro_a / "gds" / f"{inst}.gds"
    old_mtime = gds_path.stat().st_mtime_ns
    time.sleep(0.02)

    # R2 daily drop: symlinks to macro_a_out + real update to vlog (semantic) + fastscan (metadata_only) + mystery view
    d2 = tmp_path / "20261115"
    d2.mkdir()
    for view_name in ("avm", "nldm", "lef", "db", "cpf", "gds", "cdl", "masis", "ascii"):
        os.symlink(out_macro_a / view_name, d2 / view_name)
    _write(d2 / "vlog" / f"{inst}.v", _header("100f", "2026-11-16 10:00:00") + f"module {inst};\nparameter W=64;\nendmodule\n")
    _write(d2 / "fastscan" / f"{inst}.mdt", _header("100f", "2026-11-16 10:00:00") + f"model {inst} ()\n")
    _write(d2 / "mystery" / f"{inst}.myst", "MYSTERY_V1\n")
    _write(d2 / "cksum" / "check.cksum", "99999 10 foo\n")

    assert cli.main([
        "ingest", str(d2), "--repo", str(repo), "--release", "R2",
        "--maturity", "rel", "--auto-detect-views", "--blob-store", str(cas_dir),
    ]) == 0

    # Dry-run incremental export should not write mystery file yet
    dry = export_release_report(
        repo, "R2", out_macro_a, cas,
        layout="flat-by-view", only_changed=True, dry_run=True,
    )
    assert dry.base_release_id == "R1"
    assert len(dry.written) == 3  # vlog + fastscan (metadata_only) + mystery
    assert len(dry.skipped_unchanged) == 9
    assert not (out_macro_a / "mystery" / f"{inst}.myst").exists()

    # Real incremental atomic export
    rep = export_release_report(
        repo, "R2", out_macro_a, cas,
        layout="flat-by-view", only_changed=True, atomic=True,
    )
    assert len(rep.written) == 3
    assert len(rep.skipped_unchanged) == 9
    assert (out_macro_a / "mystery" / f"{inst}.myst").read_text(encoding="utf-8") == "MYSTERY_V1\n"
    assert "parameter W=64;" in (out_macro_a / "vlog" / f"{inst}.v").read_text(encoding="utf-8")
    # Unchanged gds was NOT rewritten
    assert gds_path.stat().st_mtime_ns == old_mtime
    # No leftover temp files
    assert not list(out_macro_a.rglob("*.sramver-tmp-*"))

    # Verify diff_engine + corner_view + webapp handle vlog, fastscan, mystery cleanly
    diff_res = diff_instance(GitStore(repo), cas, inst, "R1", "R2")
    views_in_diff = {s["view"] for s in diff_res["slots"]}
    assert views_in_diff == {"vlog", "fastscan", "mystery"}
    vlog_slot = next(s for s in diff_res["slots"] if s["view"] == "vlog")
    assert vlog_slot["diffs"][0]["summary_before"]["parameters"] == {"W": "32"}
    assert vlog_slot["diffs"][0]["summary_after"]["parameters"] == {"W": "64"}

    prov_info = query_provenance_matrix(repo, inst, "R2")
    groups = corner_view.group_provenance_rows(prov_info["rows"])
    assert "vlog" in [g["view"] for g in groups]
    assert "fastscan" in [g["view"] for g in groups]
    assert "mystery" in [g["view"] for g in groups]
    # Webapp renders without KeyError and includes dynamic views in diff-view dropdown
    assert render_provenance_matrix(prov_info) is not None
    assert _diff_cards(diff_res) is not None
    app = create_app(repo, str(cas_dir))
    from plotly.utils import PlotlyJSONEncoder
    layout_json = json.dumps(app.layout, cls=PlotlyJSONEncoder)
    assert '"fastscan"' in layout_json and '"vlog"' in layout_json and '"mystery"' in layout_json


def test_flat_by_view_collision_raises_export_error(tmp_path: Path):
    from sramver.models import ChangedEntry, InstanceRevision, ReleaseDescriptor, SlotChange, compute_revision_id
    repo = tmp_path / "meta"
    store = GitStore(repo)
    store.init("schema: sramver.project.v2\n")
    cas = DirectoryCasStore(tmp_path / "cas")
    b1, b2 = b"MACRO A\nEND A\n", b"MACRO B\nEND B\n"
    s1, s2 = cas.put_bytes(b1), cas.put_bytes(b2)

    def make_rev(inst: str, sha: str, size: int) -> InstanceRevision:
        rec = ArtifactRecord(
            filename="shared.lef", blob=BlobRef(sha, size), raw_sha256=sha, canonical_sha256=sha,
            header=HeaderInfo(parsed=False), identification=Identification("registry", inst, "-"),
            delivered_release="R1", delivered_revision=None, semantic_origin_release="R1",
            semantic_origin_revision=None, source_rel_path=f"{inst}/shared.lef",
        )
        changes = (SlotChange("lef", "-", "add", (rec,)),)
        rid = compute_revision_id(inst, None, "early", changes)
        return InstanceRevision(
            revision_id=rid, instance=inst, parent_revision_id=None,
            release_id="R1", created_at="2026-12-22T09:00:00+08:00",
            maturity="early", changes=changes,
        )

    rev_a = make_rev("inst_a", s1, len(b1))
    rev_b = make_rev("inst_b", s2, len(b2))
    desc = ReleaseDescriptor(
        release_id="R1", created_at="2026-12-22T09:00:00+08:00", author="tester",
        description="collision test", gate={"policy": {}, "passed": True, "checked_at": "t"},
        instances={"inst_a": rev_a.revision_id, "inst_b": rev_b.revision_id},
        changed=(
            ChangedEntry("inst_a", rev_a.revision_id, None, "early", ("lef:-",)),
            ChangedEntry("inst_b", rev_b.revision_id, None, "early", ("lef:-",)),
        ),
    )
    store.commit_release({
        f"instances/inst_a/revisions/{rev_a.revision_id}.json": json.dumps(rev_a.to_dict()),
        f"instances/inst_b/revisions/{rev_b.revision_id}.json": json.dumps(rev_b.to_dict()),
        "releases/R1.json": json.dumps(desc.to_dict()),
    }, "R1", "release R1")

    with pytest.raises(ExportError, match="collision"):
        export_release(repo, "R1", tmp_path / "flat_out", cas, layout="flat-by-view")


def test_diff_artifacts_handles_unknown_binary_view(tmp_path: Path):
    cas = DirectoryCasStore(tmp_path / "cas")
    b1 = b"\x00\x01BIN_V1"
    b2 = b"\x00\x02BIN_V2_LONGER"
    sha1 = cas.put_bytes(b1)
    sha2 = cas.put_bytes(b2)
    r1 = ArtifactRecord(
        filename="a.qbin", blob=BlobRef(sha1, len(b1)), raw_sha256=sha1, canonical_sha256=sha1,
        header=HeaderInfo(parsed=False), identification=Identification("inferred", "a", "-"),
        delivered_release="R1", delivered_revision=None, semantic_origin_release="R1",
        semantic_origin_revision=None, source_rel_path="binview/a.qbin",
    )
    r2 = ArtifactRecord(
        filename="a.qbin", blob=BlobRef(sha2, len(b2)), raw_sha256=sha2, canonical_sha256=sha2,
        header=HeaderInfo(parsed=False), identification=Identification("inferred", "a", "-"),
        delivered_release="R2", delivered_revision=None, semantic_origin_release="R2",
        semantic_origin_revision=None, source_rel_path="binview/a.qbin",
    )
    res = diff_artifacts(r1, r2, "binview", cas)
    assert res["kind"] == "binary"
    assert res["size_before"] == len(b1)
    assert res["size_after"] == len(b2)
