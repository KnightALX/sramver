"""Tests for Phase 1 multi-platform workspace registry, isolation, cache, CLI, Web & TUI spacing."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from sramver.blobstore import DirectoryCasStore
from sramver.cli import main as cli_main
from sramver.store import GitStore
from sramver.export import export_release_report
from sramver.index import diff_instance, provenance
from sramver.tui.pretty import provenance_detail, provenance_matrix
from sramver.webapp import (
    _resolve_project_context,
    create_workspace_app,
    render_provenance,
)
from sramver.workspace import (
    SummaryCache,
    WorkspaceError,
    build_overview,
    discover_projects,
    init_project,
    list_date_drops,
    load_workspace,
    resolve_project_ref,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
MACRO_A_SPEC = REPO_ROOT / "examples" / "symlink_drop_sramver.yaml"


def _write_drop(
    drop_dir: Path,
    instance: str,
    *,
    tag: str,
    area: str,
    shared_lef_content: str | None = None,
) -> None:
    for v in ("avm", "nldm", "lef", "vlog", "cpf", "ascii", "fastscan", "masis"):
        (drop_dir / v).mkdir(parents=True, exist_ok=True)
    (drop_dir / "avm" / f"{instance}_tt0p8v25c.avm").write_text(
        f"// tag: {tag}\nAVM_CELL {instance} {tag}\n", encoding="utf-8"
    )
    (drop_dir / "nldm" / f"{instance}_tt0p8v25c.lib").write_text(
        f'library ({instance}) {{\n  date : "2026-12-01";\n  cell ({instance}) {{ area : {area}; }}\n}}\n',
        encoding="utf-8",
    )
    lef_body = shared_lef_content or f"MACRO {instance}\n  SIZE {area} BY 10 ;\nEND {instance}\n"
    (drop_dir / "lef" / f"{instance}.lef").write_text(lef_body, encoding="utf-8")
    (drop_dir / "vlog" / f"{instance}.v").write_text(
        f"// tag: {tag}\nmodule {instance}(input clk_{tag});\nendmodule\n", encoding="utf-8"
    )
    (drop_dir / "cpf" / f"{instance}.cpf").write_text(
        f"create_power_domain -name PD_{tag}\n", encoding="utf-8"
    )
    (drop_dir / "ascii" / f"{instance}.ascii").write_text(
        f"ASCII_TABLE {tag}\n", encoding="utf-8"
    )
    (drop_dir / "fastscan" / f"{instance}.mdt").write_text(
        f"// fastscan {tag}\nmodel {instance} (clk_{tag}) ()\n", encoding="utf-8"
    )
    (drop_dir / "masis" / f"{instance}.masis").write_text(
        f"MASIS {tag}\nCELL {instance}\n", encoding="utf-8"
    )


def _write_ws_yaml(
    ws_dir: Path,
    *,
    per_platform_cas: bool = False,
    cache_name: str | None = "index.sqlite",
) -> Path:
    p1a_blob = "    blob_store: ./cas/P1A\n" if per_platform_cas else ""
    p1b_blob = "    blob_store: ./cas/P1B\n" if per_platform_cas else ""
    cache_line = f"cache_path: ./{cache_name}\n" if cache_name else ""
    ws_yaml = (
        "schema: sramver.workspace.v1\n"
        "name: test-portal\n"
        "meta_root: ./meta\n"
        "blob_store: ./cas\n"
        f"{cache_line}"
        f"default_spec: {MACRO_A_SPEC}\n"
        'exclude_projects: [".*", "_*", "tmp*"]\n'
        "platforms:\n"
        "  P1A:\n"
        "    data_root: ./data/P1A\n"
        f"{p1a_blob}"
        "  P1B:\n"
        "    data_root: ./data/P1B\n"
        f"{p1b_blob}"
        "  P1C:\n"
        "    data_root: ./data/P1C\n"
    )
    cfg = ws_dir / "workspace.yaml"
    cfg.write_text(ws_yaml, encoding="utf-8")
    return cfg


def test_load_workspace_relative_paths_and_validation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    ws_dir = tmp_path / "ws_root"
    ws_dir.mkdir()
    cfg = _write_ws_yaml(ws_dir)

    # Change cwd to a completely unrelated directory to verify relative paths resolve against workspace.yaml
    other_cwd = tmp_path / "unrelated_cwd"
    other_cwd.mkdir()
    monkeypatch.chdir(other_cwd)

    ws = load_workspace(cfg)
    assert ws.name == "test-portal"
    assert ws.meta_root == (ws_dir / "meta").resolve()
    assert ws.blob_store == (ws_dir / "cas").resolve()
    assert ws.cache_path == (ws_dir / "index.sqlite").resolve()
    assert ws.platforms["P1A"].data_root == (ws_dir / "data" / "P1A").resolve()

    # Invalid schema
    bad_schema = ws_dir / "bad_schema.yaml"
    bad_schema.write_text("schema: wrong.v1\nmeta_root: ./m\nblob_store: ./c\nplatforms: {P1A: {data_root: ./d}}\n")
    with pytest.raises(WorkspaceError, match="unsupported workspace schema"):
        load_workspace(bad_schema)

    # Invalid platform name
    bad_plat = ws_dir / "bad_plat.yaml"
    bad_plat.write_text("schema: sramver.workspace.v1\nmeta_root: ./m\nblob_store: ./c\nplatforms: {'P1A/bad': {data_root: ./d}}\n")
    with pytest.raises(WorkspaceError, match="invalid platform name"):
        load_workspace(bad_plat)


def test_discover_projects_skips_symlinks_excludes_and_supports_offline_meta(tmp_path: Path):
    ws_dir = tmp_path / "ws"
    ws_dir.mkdir()
    cfg = _write_ws_yaml(ws_dir)
    ws = load_workspace(cfg)

    p1a_data = ws_dir / "data" / "P1A"
    (p1a_data / "macro_a" / "20261115").mkdir(parents=True)
    (p1a_data / "macro_a" / "20261201_eco").mkdir(parents=True)
    (p1a_data / "macro_a" / "notes").mkdir(parents=True)
    (p1a_data / ".hidden").mkdir(parents=True)
    (p1a_data / "_scratch").mkdir(parents=True)
    (p1a_data / "tmp_test").mkdir(parents=True)
    real_ext = tmp_path / "external_proj"
    real_ext.mkdir()
    (p1a_data / "symlink_proj").symlink_to(real_ext)

    # Initialize an offline project under P1C whose data_root does not exist at all
    res = init_project(ws, "P1C", "offline_proj")
    assert res["status"] == "initialized"
    # Idempotent re-init
    res2 = init_project(ws, "P1C", "offline_proj")
    assert res2["status"] == "already_initialized"

    refs = discover_projects(ws)
    keys = [r.key for r in refs]
    assert keys == ["P1A/macro_a", "P1C/offline_proj"]

    yh = resolve_project_ref(ws, "P1A", "macro_a")
    assert yh.initialized is False
    assert list_date_drops(yh) == ["20261115", "20261201_eco"]


@pytest.mark.parametrize("per_platform_cas", [False, True])
def test_cross_platform_same_project_instance_release_isolation(
    tmp_path: Path, per_platform_cas: bool
):
    """P1A/macro_a and P1B/macro_a share project name, instance name, and release_id 20261201
    across all 8 views, with distinct content (and one identical LEF for CAS dedup check)."""
    ws_dir = tmp_path / f"ws_{'iso' if per_platform_cas else 'shared'}"
    ws_dir.mkdir()
    cfg = _write_ws_yaml(ws_dir, per_platform_cas=per_platform_cas)
    ws = load_workspace(cfg)

    for plat in ("P1A", "P1B"):
        init_project(ws, plat, "macro_a")

    ref_z = resolve_project_ref(ws, "P1A", "macro_a")
    ref_y = resolve_project_ref(ws, "P1B", "macro_a")
    if per_platform_cas:
        assert ref_z.blob_store != ref_y.blob_store
    else:
        assert ref_z.blob_store == ref_y.blob_store

    shared_lef = "MACRO sram_common_256x64\n  SIZE 42 BY 42 ;\nEND sram_common_256x64\n"
    inst = "sram_common_256x64"
    rel_id = "20261201"

    drop_z = tmp_path / "drop_z_20261201"
    drop_y = tmp_path / "drop_y_20261201"
    _write_drop(drop_z, inst, tag="P1A_ONLY", area="111.1", shared_lef_content=shared_lef)
    _write_drop(drop_y, inst, tag="P1B_ONLY", area="999.9", shared_lef_content=shared_lef)

    assert cli_main(["ingest", "--repo", str(ref_z.repo_dir), "--release", rel_id, str(drop_z)]) == 0
    assert cli_main(["ingest", "--repo", str(ref_y.repo_dir), "--release", rel_id, str(drop_y)]) == 0

    # Add a second release only to P1A and a different second release to P1B
    drop_z2 = tmp_path / "drop_z_20261210"
    drop_y2 = tmp_path / "drop_y_20261210"
    _write_drop(drop_z2, inst, tag="P1A_V2", area="122.2", shared_lef_content=shared_lef)
    _write_drop(drop_y2, inst, tag="P1B_V2", area="888.8", shared_lef_content=shared_lef)
    assert cli_main(["ingest", "--repo", str(ref_z.repo_dir), "--release", "20261210", str(drop_z2)]) == 0
    assert cli_main(["ingest", "--repo", str(ref_y.repo_dir), "--release", "20261210", str(drop_y2)]) == 0

    # Provenance isolation: LEF sha256 identical (deduped in shared CAS), vlog sha256 distinct
    prov_z_lef = provenance(GitStore(ref_z.repo_dir), inst, "lef:-", rel_id)
    prov_y_lef = provenance(GitStore(ref_y.repo_dir), inst, "lef:-", rel_id)
    assert prov_z_lef["files"][0]["blob"]["sha256"] == prov_y_lef["files"][0]["blob"]["sha256"]

    prov_z_vlog = provenance(GitStore(ref_z.repo_dir), inst, "vlog:-", rel_id)
    prov_y_vlog = provenance(GitStore(ref_y.repo_dir), inst, "vlog:-", rel_id)
    assert prov_z_vlog["files"][0]["blob"]["sha256"] != prov_y_vlog["files"][0]["blob"]["sha256"]

    # Diff isolation
    diff_z = diff_instance(GitStore(ref_z.repo_dir), DirectoryCasStore(ref_z.blob_store), inst, rel_id, "20261210", view="vlog")
    diff_y = diff_instance(GitStore(ref_y.repo_dir), DirectoryCasStore(ref_y.blob_store), inst, rel_id, "20261210", view="vlog")
    z_diff_text = json.dumps(diff_z)
    y_diff_text = json.dumps(diff_y)
    assert "clk_P1A_V2" in z_diff_text and "clk_P1B_V2" not in z_diff_text
    assert "clk_P1B_V2" in y_diff_text and "clk_P1A_V2" not in y_diff_text

    # Export isolation
    out_z = tmp_path / "exp_z"
    out_y = tmp_path / "exp_y"
    export_release_report(ref_z.repo_dir, rel_id, out_z, DirectoryCasStore(ref_z.blob_store), layout="flat-by-view")
    export_release_report(ref_y.repo_dir, rel_id, out_y, DirectoryCasStore(ref_y.blob_store), layout="flat-by-view")
    assert "clk_P1A_ONLY" in (out_z / "vlog" / f"{inst}.v").read_text(encoding="utf-8")
    assert "clk_P1B_ONLY" in (out_y / "vlog" / f"{inst}.v").read_text(encoding="utf-8")
    assert "PD_P1A_ONLY" in (out_z / "cpf" / f"{inst}.cpf").read_text(encoding="utf-8")
    assert "PD_P1B_ONLY" in (out_y / "cpf" / f"{inst}.cpf").read_text(encoding="utf-8")

    # Web portal context & callback rapid switching isolation
    ctx_z = _resolve_project_context(ws, "P1A", "macro_a", requested_release=rel_id)
    ctx_y = _resolve_project_context(ws, "P1B", "macro_a", requested_release=rel_id)
    assert ctx_z["key"] == "P1A/macro_a" and ctx_y["key"] == "P1B/macro_a"
    assert ctx_z["repo"] != ctx_y["repo"]

    app = create_workspace_app(cfg)
    assert app is not None
    # Verify switching P1A/macro_a <-> P1B/macro_a via _resolve_project_context returns isolated repos
    for _ in range(3):
        cz = _resolve_project_context(ws, "P1A", "macro_a")
        cy = _resolve_project_context(ws, "P1B", "macro_a")
        assert cz["repo"] == str(ref_z.repo_dir)
        assert cy["repo"] == str(ref_y.repo_dir)


def test_sqlite_cache_hit_and_head_invalidation(tmp_path: Path):
    ws_dir = tmp_path / "ws_cache"
    ws_dir.mkdir()
    cfg = _write_ws_yaml(ws_dir)
    ws = load_workspace(cfg)

    init_project(ws, "P1A", "alpha")
    ref = resolve_project_ref(ws, "P1A", "alpha")
    drop1 = tmp_path / "d1"
    _write_drop(drop1, "sram_a", tag="V1", area="50.0")
    assert cli_main(["ingest", "--repo", str(ref.repo_dir), "--release", "R1", str(drop1)]) == 0

    # First overview populates cache (miss)
    ov1 = build_overview(ws, use_cache=True)
    assert ov1["cache_misses"] == 1
    assert ov1["cache_hits"] == 0
    assert ov1["projects"][0]["latest_release"] == "R1"

    # Second overview hits cache
    ov2 = build_overview(ws, use_cache=True)
    assert ov2["cache_hits"] == 1
    assert ov2["cache_misses"] == 0
    assert ov2["projects"][0]["latest_release"] == "R1"

    # New commit invalidates cache automatically
    drop2 = tmp_path / "d2"
    _write_drop(drop2, "sram_a", tag="V2", area="60.0")
    assert cli_main(["ingest", "--repo", str(ref.repo_dir), "--release", "R2", str(drop2)]) == 0

    ov3 = build_overview(ws, use_cache=True)
    assert ov3["cache_misses"] == 1
    assert ov3["projects"][0]["latest_release"] == "R2"

    # Unwritable cache path gracefully degrades without raising
    ro_cache = SummaryCache(tmp_path / "no_such_dir" / "\0invalid")
    assert ro_cache.available is False


def test_cli_workspace_scan_init_overview_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]):
    ws_dir = tmp_path / "ws_cli"
    ws_dir.mkdir()
    cfg = _write_ws_yaml(ws_dir)
    (ws_dir / "data" / "P1A" / "proj_a" / "20261201").mkdir(parents=True)
    (ws_dir / "data" / "P1B" / "proj_b").mkdir(parents=True)

    assert cli_main(["workspace", "scan", "--workspace", str(cfg), "--json"]) == 0
    scan_out = json.loads(capsys.readouterr().out)
    assert scan_out["total"] == 2
    assert scan_out["uninitialized"] == 2

    assert cli_main(["workspace", "init", "--workspace", str(cfg), "--all", "--json"]) == 0
    init_out = json.loads(capsys.readouterr().out)
    assert init_out["initialized"] == 2

    assert cli_main(["workspace", "overview", "--workspace", str(cfg), "--json"]) == 0
    ov_out = json.loads(capsys.readouterr().out)
    assert ov_out["total_projects"] == 2
    assert ov_out["empty_count"] == 2


def test_long_release_id_spacing_in_tui_and_web():
    long_rel = "rel-macro_a-20261101"
    rows = [
        {
            "view": "vlog",
            "corner": "-",
            "slot": "vlog:-",
            "status": "MODIFIED",
            "delivered_release": long_rel,
            "semantic_origin_release": long_rel,
            "compiler_version": "v2.4",
            "header_date": "2026-11-15",
        },
        {
            "view": "nldm",
            "corner": "tt0p8v25c",
            "slot": "nldm:tt0p8v25c",
            "status": "ADDED",
            "delivered_release": long_rel,
            "semantic_origin_release": long_rel,
            "compiler_version": "-",
            "header_date": "2026-11-15",
        },
    ]
    mat_text = provenance_matrix(rows).plain
    # Ensure delivered_release and semantic_origin_release never touch each other
    assert f"{long_rel}{long_rel}" not in mat_text
    assert f"{long_rel}  {long_rel}" in mat_text

    prov_data = {
        "slot": "ascii:-",
        "at": {"release_id": long_rel},
        "present": True,
        "files": [],
        "timeline": [
            {
                "release_id": long_rel,
                "op": "add",
                "maturity": "early",
                "created_at": "2026-12-22T09:00:00Z",
                "tag": f"release/{long_rel}",
            }
        ],
    }
    detail_text = provenance_detail(prov_data).plain
    assert f"{long_rel}add" not in detail_text
    assert f"{long_rel}  add" in detail_text

    # Web render_provenance uses flex container with columnGap so release_id and op never collide
    web_div = render_provenance(prov_data)
    web_str = str(web_div)
    assert "columnGap" in web_str
