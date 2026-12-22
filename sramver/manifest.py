"""Declarative release.yaml ingestion, overlay manifest.json, provenance & release.log."""

from __future__ import annotations

import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

from .git_ops import commit_and_tag, current_branch, read_text_at_rev, file_exists_at_rev
from .header import analyze_file

CANONICAL_VIEWS = ["avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl"]
BINARY_VIEWS = {"gds", "db"}
VALID_MATURITIES = {"early", "pre", "rel", "eco"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _extract_db_embedded_lineage(db_path: Path) -> Optional[Dict[str, Any]]:
    """Inspect simulated/headered .db file for embedded JSON lineage metadata if present."""
    raw = db_path.read_bytes()
    marker = b"SRAMVER_DB_META:"
    idx = raw.find(marker)
    if idx == -1:
        return None
    end = raw.find(b"\n", idx)
    chunk = raw[idx + len(marker) : end if end != -1 else len(raw)]
    try:
        return json.loads(chunk.decode("utf-8"))
    except Exception:
        return None


def render_provenance_md(manifest: Dict[str, Any]) -> str:
    lines = [
        f"# Provenance Matrix: {manifest['macro']}",
        "",
        f"- **Release**: `{manifest['release']}`",
        f"- **Maturity**: `{manifest['maturity']}`",
        f"- **Branch**: `{manifest.get('branch', 'main')}`",
        f"- **Ingested At**: {manifest['ingested_at']}",
        f"- **Description**: {manifest.get('description', '')}",
        "",
        "| View | File | Status | Origin Release | Maturity | Compiler Version | Create By | Header Date | Canonical SHA256 (12) |",
        "|------|------|--------|----------------|----------|------------------|-----------|-------------|-----------------------|",
    ]
    views = manifest.get("views", {})
    for v in CANONICAL_VIEWS:
        if v not in views:
            lines.append(f"| {v} | *(missing)* | MISSING | - | - | - | - | - | - |")
            continue
        info = views[v]
        hdr = info.get("header") or {}
        lines.append(
            "| {view} | {fn} | {st} | {orig} | {mat} | {ver} | {cb} | {dt} | `{csha}` |".format(
                view=v,
                fn=info["filename"],
                st=info["status"],
                orig=info["origin_release"],
                mat=info["origin_maturity"],
                ver=hdr.get("version", "-"),
                cb=hdr.get("create_by", "-"),
                dt=hdr.get("date", "-"),
                csha=info["canonical_sha256"][:12],
            )
        )
    lines.append("")
    return "\n".join(lines)


def load_manifest_at_rev(repo_dir: Path, macro: str, rev: str = "HEAD") -> Optional[Dict[str, Any]]:
    rel_path = f"archive/{macro}/manifest.json"
    if not file_exists_at_rev(repo_dir, rev, rel_path):
        return None
    return json.loads(read_text_at_rev(repo_dir, rev, rel_path))


def ingest_release(repo_dir: Path, config_path: Path) -> Dict[str, Any]:
    """Ingest a declarative release.yaml into the unified archive/<macro>/ directory."""
    repo_dir = repo_dir.resolve()
    config_path = config_path.resolve()
    cfg = yaml.safe_load(config_path.read_text(encoding="utf-8"))

    macro: str = cfg["macro"]
    release: str = cfg["release"]
    maturity: str = cfg["maturity"]
    description: str = cfg.get("description", "")
    required_views: List[str] = cfg.get("required_views", [])
    incoming_views: Dict[str, str] = cfg.get("views", {}) or {}
    db_source_lib: Optional[str] = cfg.get("db_source_lib")

    if maturity not in VALID_MATURITIES:
        raise ValueError(f"Invalid maturity '{maturity}', must be one of {sorted(VALID_MATURITIES)}")

    archive_root = repo_dir / "archive" / macro
    archive_root.mkdir(parents=True, exist_ok=True)
    for v in CANONICAL_VIEWS:
        (archive_root / v).mkdir(parents=True, exist_ok=True)

    log_lines: List[str] = [
        "=== sramver ingest log ===",
        f"timestamp   : {_now_iso()}",
        f"macro       : {macro}",
        f"release     : {release}",
        f"maturity    : {maturity}",
        f"branch      : {current_branch(repo_dir)}",
        f"config_file : {config_path}",
        f"description : {description}",
        "",
    ]

    prev_manifest_path = archive_root / "manifest.json"
    prev_manifest: Optional[Dict[str, Any]] = None
    if prev_manifest_path.exists():
        prev_manifest = json.loads(prev_manifest_path.read_text(encoding="utf-8"))
        log_lines.append(f"base_release: {prev_manifest.get('release')} (overlay mode)")
    else:
        log_lines.append("base_release: <none> (initial release)")

    prev_views: Dict[str, Any] = (prev_manifest or {}).get("views", {})
    new_views: Dict[str, Any] = {}

    # 1. Process incoming views (overlay onto archive/<macro>/<view>/)
    for view, src_str in incoming_views.items():
        if view not in CANONICAL_VIEWS:
            raise ValueError(f"Unknown view '{view}'. Allowed: {CANONICAL_VIEWS}")
        src_path = Path(src_str)
        if not src_path.is_absolute():
            src_path = (config_path.parent / src_path).resolve()
        if not src_path.exists():
            raise FileNotFoundError(f"Source file for view '{view}' not found: {src_path}")

        view_dir = archive_root / view
        for old_f in view_dir.iterdir():
            if old_f.is_file() and old_f.name != src_path.name:
                old_f.unlink()

        dst_path = view_dir / src_path.name
        shutil.copy2(src_path, dst_path)

        analysis = analyze_file(dst_path, is_binary=(view in BINARY_VIEWS))
        prev_entry = prev_views.get(view)

        if prev_entry is None:
            status = "ADDED"
            origin_release = release
            origin_maturity = maturity
        elif analysis["canonical_sha256"] != prev_entry["canonical_sha256"]:
            status = "MODIFIED"
            origin_release = release
            origin_maturity = maturity
        elif analysis["raw_sha256"] != prev_entry["raw_sha256"]:
            status = "METADATA_ONLY"
            origin_release = prev_entry["origin_release"]
            origin_maturity = prev_entry["origin_maturity"]
        else:
            status = "UNCHANGED"
            origin_release = prev_entry["origin_release"]
            origin_maturity = prev_entry["origin_maturity"]

        entry: Dict[str, Any] = {
            "view": view,
            "filename": dst_path.name,
            "rel_path": f"archive/{macro}/{view}/{dst_path.name}",
            "status": status,
            "origin_release": origin_release,
            "origin_maturity": origin_maturity,
            "last_touched_release": release,
            "size_bytes": analysis["size_bytes"],
            "raw_sha256": analysis["raw_sha256"],
            "canonical_sha256": analysis["canonical_sha256"],
            "header": analysis["header"],
        }
        new_views[view] = entry
        log_lines.append(
            f"[DELIVERED] {view:8s} -> {dst_path.name} | status={status} | "
            f"origin={origin_release} | raw={analysis['raw_sha256'][:10]} | canon={analysis['canonical_sha256'][:10]}"
        )

    # 2. Inherit non-delivered views from previous manifest
    for view in CANONICAL_VIEWS:
        if view in new_views:
            continue
        if view in prev_views:
            inherited = dict(prev_views[view])
            inherited["status"] = "INHERITED"
            new_views[view] = inherited
            log_lines.append(
                f"[INHERITED] {view:8s} -> {inherited['filename']} | origin={inherited['origin_release']} ({inherited['origin_maturity']})"
            )

    # 3. Record .db lineage to corresponding .lib (nldm)
    if "db" in new_views:
        db_entry = new_views["db"]
        db_path = repo_dir / db_entry["rel_path"]
        embedded = _extract_db_embedded_lineage(db_path)
        lineage: Dict[str, Any] = {}
        if "nldm" in new_views:
            lineage["nldm_filename"] = new_views["nldm"]["filename"]
            lineage["derived_from_lib_raw_sha256"] = new_views["nldm"]["raw_sha256"]
            lineage["derived_from_lib_canonical_sha256"] = new_views["nldm"]["canonical_sha256"]
        if db_source_lib:
            lineage["declared_source_lib"] = db_source_lib
        if embedded:
            lineage["embedded_db_meta"] = embedded
            if "nldm" in new_views and embedded.get("lib_canonical_sha256"):
                lineage["lineage_verified"] = (
                    embedded["lib_canonical_sha256"] == new_views["nldm"]["canonical_sha256"]
                )
        db_entry["lineage"] = lineage

    # 4. Maturity completeness gate (gitplm-inspired required check)
    missing_required = [v for v in required_views if v not in new_views]
    if missing_required:
        log_lines.append(f"[GATE FAIL] Missing required views for maturity={maturity}: {missing_required}")
        (archive_root / "release.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")
        raise RuntimeError(
            f"Completeness gate failed for {release} ({maturity}): missing required views {missing_required}"
        )
    log_lines.append(f"[GATE PASS] Required views satisfied: {required_views}")

    # 5. Build manifest.json (SiliconCompiler-inspired schema)
    manifest: Dict[str, Any] = {
        "schema": "sramver.manifest.v1",
        "macro": macro,
        "release": release,
        "maturity": maturity,
        "branch": current_branch(repo_dir),
        "base_release": prev_manifest["release"] if prev_manifest else None,
        "description": description,
        "ingested_at": _now_iso(),
        "required_views": required_views,
        "views": new_views,
    }

    (archive_root / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (archive_root / "release_meta.yaml").write_text(
        yaml.safe_dump(
            {
                "macro": macro,
                "release": release,
                "maturity": maturity,
                "branch": manifest["branch"],
                "base_release": manifest["base_release"],
                "description": description,
                "required_views": required_views,
                "ingested_at": manifest["ingested_at"],
            },
            sort_keys=False,
            allow_unicode=True,
        ),
        encoding="utf-8",
    )
    (archive_root / "PROVENANCE.md").write_text(render_provenance_md(manifest), encoding="utf-8")
    (archive_root / "release.log").write_text("\n".join(log_lines) + "\n", encoding="utf-8")

    # 6. Git commit + tag
    tag_name = f"{macro}/{release}"
    summary_counts: Dict[str, int] = {}
    for v_info in new_views.values():
        summary_counts[v_info["status"]] = summary_counts.get(v_info["status"], 0) + 1
    commit_msg = (
        f"release({macro}): {release} [{maturity}] - {description}\n\n"
        f"Summary: {json.dumps(summary_counts)}"
    )
    short_sha = commit_and_tag(repo_dir, commit_msg, tag_name)
    manifest["commit_sha"] = short_sha
    manifest["tag"] = tag_name
    return manifest
