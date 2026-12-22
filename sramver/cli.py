"""Command line interface for sramver v2."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional, Sequence

from . import __version__
from .blobstore import BlobStoreError, DirectoryCasStore
from .collector import CollectionError, CollectionReport, collect_drop_report
from .export import EXPORT_LAYOUTS, ExportError, export_release_report
from .header import textconv_file
from .index import SnapshotError, diff_instance, load_baseline, provenance
from .models import MATURITIES
from .naming import NamingError, identify_files, load_drop_instances
from .plan import ApplyResult, PlanError, PlanResult, apply_plan, build_plan
from .spec import ConfigError, ProjectSpec, load_spec
from .store import GitStore, GitStoreError
from .tree import build_tree, format_ascii
from .workspace import (
    WorkspaceError,
    build_overview,
    discover_projects,
    init_project,
    list_date_drops,
    load_workspace,
)


class CliError(RuntimeError):
    pass


def _blob_store_path(repo: str, explicit: Optional[str]) -> Path:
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
    raise CliError("blob store not configured; pass --blob-store or set SRAMVER_BLOB_STORE")


def _blob_store(repo: str, explicit: Optional[str]) -> DirectoryCasStore:
    return DirectoryCasStore(_blob_store_path(repo, explicit))


def _project_spec(repo: str) -> ProjectSpec:
    path = Path(repo).resolve() / "sramver.yaml"
    if not path.is_file():
        raise CliError(f"sramver.yaml not found in {repo}; run sramver init first")
    return load_spec(path)


def _default_author(store: GitStore) -> str:
    cp = store._git("config", "--get", "user.name", check=False)
    return cp.stdout.strip() or "sramver"


def _parse_instance_maturities(values: Sequence[str]) -> dict[str, str]:
    result: dict[str, str] = {}
    for raw in values:
        if "=" not in raw:
            raise CliError(f"invalid --instance-maturity {raw!r}; expected instance=stage")
        inst, stage = (part.strip() for part in raw.split("=", 1))
        if not inst:
            raise CliError(f"invalid --instance-maturity {raw!r}; empty instance")
        if stage not in MATURITIES:
            raise CliError(f"invalid maturity for {inst}: {stage!r}")
        if inst in result:
            raise CliError(f"duplicate --instance-maturity for {inst}")
        result[inst] = stage
    return result


def _plan_payload(
    plan: PlanResult,
    applied: Optional[ApplyResult] = None,
    collection: Optional[CollectionReport] = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "release_id": plan.release_id,
        "base_release_id": plan.base_release_id,
        "base_commit": plan.base_commit,
        "unchanged": plan.unchanged,
        "inherited_slots": plan.inherited_slots,
        "changed_instances": list(plan.changed_instances),
        "changed_slot_count": plan.changed_slot_count,
        "gate_passed": not plan.gate_failures,
        "gate_failures": list(plan.gate_failures),
        "warnings": [
            {"path": path, "warnings": list(items)} for path, items in plan.warnings
        ],
        "deltas": [
            {
                "instance": d.instance,
                "view": d.view,
                "corner": d.corner,
                "status": d.status,
                "op": d.op,
                "files": [f.to_dict() for f in d.files],
            }
            for d in plan.deltas
        ],
        "revisions": {
            inst: rev.to_dict() for inst, rev in sorted(plan.revisions.items())
        },
        "release": plan.release.to_dict() if plan.release else None,
    }
    if collection is not None:
        payload["skipped_symlinks"] = list(collection.skipped_symlinks)
        payload["auto_detected_views"] = [
            v.to_dict() for v in collection.auto_detected_views
        ]
        if collection.warnings:
            payload["collection_warnings"] = list(collection.warnings)
    if applied is not None:
        payload["applied"] = {
            "created": applied.created,
            "commit": applied.commit,
            "tag": applied.tag,
        }
    return payload


def _print_plan_text(plan: PlanResult, collection: Optional[CollectionReport] = None) -> None:
    base = plan.base_release_id or "(none)"
    print(f"Release plan {plan.release_id} (base={base})")
    if plan.unchanged:
        print("  no changes (unchanged)")
    for delta in plan.deltas:
        print(
            f"  {delta.status:<13} {delta.instance}:{delta.view}:{delta.corner}"
            f" op={delta.op or '-'} files={len(delta.files)}"
        )
    print(
        f"  changed instances: {', '.join(plan.changed_instances) or '-'}; "
        f"changed slots: {plan.changed_slot_count}; inherited slots: {plan.inherited_slots}"
    )
    for inst, rev in sorted(plan.revisions.items()):
        print(
            f"  revision {inst}: {rev.revision_id} "
            f"parent={rev.parent_revision_id or '-'} maturity={rev.maturity}"
        )
    if plan.warnings:
        print("  warnings:")
        for path, items in plan.warnings:
            print(f"    {path}: {', '.join(items)}")
    if collection is not None:
        if collection.skipped_symlinks:
            print(
                f"  skipped symlinks ({len(collection.skipped_symlinks)}): "
                + ", ".join(collection.skipped_symlinks)
            )
        if collection.auto_detected_views:
            print("  auto-detected views:")
            for v in collection.auto_detected_views:
                print(
                    f"    {v.name}: ext={v.extension} ({v.count}/{v.total_files} files), "
                    f"text={v.text}, corner={v.corner}"
                )
            print("    hint: confirm and add these views to sramver.yaml to make them permanent")
        if collection.warnings:
            print("  collection notes:")
            for w in collection.warnings:
                print(f"    {w}")
    if plan.gate_failures:
        print("Gate: FAIL")
        for failure in plan.gate_failures:
            print(f"  - {failure}")
    else:
        print("Gate: PASS")


def _emit_plan(
    args: argparse.Namespace,
    plan: PlanResult,
    collection: Optional[CollectionReport] = None,
) -> None:
    if args.json:
        print(json.dumps(_plan_payload(plan, collection=collection), ensure_ascii=False, indent=2))
    else:
        _print_plan_text(plan, collection=collection)


def cmd_init(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    if not spec_path.is_file():
        raise CliError(f"spec file not found: {spec_path}")
    spec_text = spec_path.read_text(encoding="utf-8")
    load_spec(spec_path)
    store = GitStore(args.repo)
    commit = store.init(spec_text)
    cas = _blob_store(args.repo, args.blob_store)
    cfg_path = store.write_local_config(cas.root)
    payload = {
        "repo": str(store.repo),
        "commit": commit,
        "blob_store": str(cas.root),
        "config": str(cfg_path),
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print(
            f"Initialized metadata repo {store.repo} at {commit[:12]}; "
            f"blob store {cas.root}"
        )
    return 0


def _prepare_plan(args: argparse.Namespace) -> tuple[GitStore, PlanResult, CollectionReport]:
    spec = _project_spec(args.repo)
    store = GitStore(args.repo)
    drop_dir = Path(args.drop_dir)
    auto_flag = True if getattr(args, "auto_detect_views", False) else None
    report = collect_drop_report(drop_dir, spec, auto_detect_views=auto_flag)
    effective_spec = report.effective_spec or spec
    drop_instances = load_drop_instances(drop_dir)
    baseline = load_baseline(store, args.base)
    identified = identify_files(
        report.files, effective_spec,
        existing_instances=tuple(baseline.instances),
        drop_instances=drop_instances,
    )
    overrides = _parse_instance_maturities(args.instance_maturity)
    author = args.author or _default_author(store)
    plan = build_plan(
        store, effective_spec, identified, args.release,
        base=args.base,
        description=args.description or "",
        author=author,
        maturity=args.maturity,
        instance_maturities=overrides,
        removals=args.remove or [],
    )
    return store, plan, report


def cmd_plan(args: argparse.Namespace) -> int:
    _store, plan, report = _prepare_plan(args)
    _emit_plan(args, plan, report)
    return 0 if not plan.gate_failures else 1


def cmd_ingest(args: argparse.Namespace) -> int:
    store, plan, report = _prepare_plan(args)
    if args.dry_run:
        _emit_plan(args, plan, report)
        return 0 if not plan.gate_failures else 1
    if plan.gate_failures:
        _emit_plan(args, plan, report)
        return 1
    if plan.unchanged:
        _emit_plan(args, plan, report)
        if not args.json:
            print(f"Release {plan.release_id}: no changes; nothing committed")
        return 0
    cas = _blob_store(args.repo, args.blob_store)
    applied = apply_plan(store, cas, plan, args.drop_dir)
    if args.json:
        print(json.dumps(_plan_payload(plan, applied, collection=report), ensure_ascii=False, indent=2))
    else:
        _print_plan_text(plan, collection=report)
        print(
            f"Applied release {applied.release_id}: "
            f"commit {applied.commit[:12]} tag {applied.tag}"
        )
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    cas = _blob_store(args.repo, args.blob_store)
    report = export_release_report(
        args.repo,
        args.release,
        args.out,
        cas,
        instance=args.instance,
        layout=args.layout,
        only_changed=args.only_changed,
        base=args.base,
        atomic=not args.no_atomic,
        dry_run=args.dry_run,
    )
    payload = {
        "release_id": report.release_id,
        "out": str(report.out_dir),
        "layout": report.layout,
        "only_changed": report.only_changed,
        "base_release_id": report.base_release_id,
        "dry_run": report.dry_run,
        "atomic": report.atomic,
        "count": len(report.written),
        "skipped_count": len(report.skipped_unchanged),
        "files": [str(p) for p in report.written],
        "skipped_files": [str(p) for p in report.skipped_unchanged],
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        verb = "Would export" if report.dry_run else "Exported"
        extra = f", skipped {len(report.skipped_unchanged)} unchanged" if report.only_changed else ""
        print(
            f"{verb} {len(report.written)} file(s) from release {report.release_id} "
            f"to {payload['out']} (layout={report.layout}{extra})"
        )
    return 0


def cmd_textconv(args: argparse.Namespace) -> int:
    sys.stdout.write(textconv_file(args.path))
    return 0


def _ref_label(state: dict[str, Any]) -> str:
    for key in ("ref", "release_id", "revision_id"):
        value = state.get(key)
        if value:
            return str(value)
    return "-"


def _format_diff_line(diff: dict[str, Any]) -> str:
    kind = diff.get("kind")
    if kind == "metadata_only":
        before = (diff.get("header_before") or {}).get("version")
        after = (diff.get("header_after") or {}).get("version")
        return f"metadata_only version {before} -> {after}"
    if kind == "lef":
        return (
            f"lef changed_pins={len(diff.get('changed_pins', []))} "
            f"obs_changes={len(diff.get('obs_changes', []))}"
        )
    if kind == "nldm":
        return (
            f"nldm changed_tables={diff.get('changed_tables_count', 0)} "
            f"max_rel_pct={diff.get('max_rel_pct', 0)}"
        )
    if kind == "gds":
        return (
            f"gds xor_area={diff.get('total_xor_area_um2', 0)} "
            f"layer_diffs={len(diff.get('layer_diffs', []))}"
        )
    if kind in ("db", "binary"):
        before = str(diff.get("raw_sha256_before", ""))[:12]
        after = str(diff.get("raw_sha256_after", ""))[:12]
        return f"{kind} sha256 {before} -> {after}"
    if kind == "text":
        return (
            f"text view={diff.get('view', '')} "
            f"summary_changed={diff.get('summary_changed', False)}"
        )
    return str(kind)


def _print_diff_text(result: dict[str, Any]) -> None:
    summary = result.get("summary", {})
    print(
        f"Diff {result['instance']}: "
        f"{_ref_label(result.get('from', {}))} -> "
        f"{_ref_label(result.get('to', {}))}"
    )
    print(
        f"Summary: changed={summary.get('changed_slots', 0)} "
        f"metadata_only={summary.get('metadata_only_slots', 0)} "
        f"added={summary.get('added_slots', 0)} "
        f"removed={summary.get('removed_slots', 0)}"
    )
    for slot in result.get("slots", []):
        print(
            f"  {slot['status']:<13} {slot['slot']} "
            f"files_added={len(slot.get('files_added', []))} "
            f"files_removed={len(slot.get('files_removed', []))}"
        )
        for diff in slot.get("diffs", []):
            print(f"    {_format_diff_line(diff)}")


def cmd_diff(args: argparse.Namespace) -> int:
    store = GitStore(args.repo)
    cas = _blob_store(args.repo, args.blob_store)
    result = diff_instance(
        store,
        cas,
        args.instance,
        args.from_ref,
        args.to_ref,
        view=args.view,
        corner=args.corner,
    )
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        _print_diff_text(result)
    return 0


def cmd_provenance(args: argparse.Namespace) -> int:
    result = provenance(GitStore(args.repo), args.instance, args.slot, rev=args.rev)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    at = result.get("at", {})
    print(
        f"Provenance {result['instance']} {result['slot']} "
        f"at release={at.get('release_id') or '-'} "
        f"revision={at.get('revision_id') or '-'} "
        f"present={result.get('present')}"
    )
    print(f"Files ({len(result.get('files', []))}):")
    for rec in result.get("files", []):
        blob = rec.get("blob", {})
        print(
            f"  {rec.get('filename', '')} "
            f"delivered={rec.get('delivered_release') or '-'}"
            f"/{rec.get('delivered_revision') or '-'} "
            f"semantic={rec.get('semantic_origin_release') or '-'}"
            f"/{rec.get('semantic_origin_revision') or '-'} "
            f"tag={rec.get('delivered_tag') or '-'} "
            f"semantic_tag={rec.get('semantic_origin_tag') or '-'} "
            f"source={rec.get('source_rel_path') or '-'} "
            f"blob={blob.get('sha256', '-')}"
        )
        print(
            f"    delivered_commit={rec.get('delivered_commit') or '-'} "
            f"semantic_origin_commit={rec.get('semantic_origin_commit') or '-'}"
        )
        header = rec.get("header") or {}
        print(
            "    header: "
            f"create_by={header.get('create_by')} "
            f"date={header.get('date')} "
            f"tool_name={header.get('tool_name')} "
            f"version={header.get('version')} "
            f"build_date={header.get('build_date')} "
            f"tag={header.get('tag')} "
            f"parsed={header.get('parsed')}"
        )
    print("Timeline:")
    for event in result.get("timeline", []):
        print(
            "  "
            f"{event.get('release_id') or '-'} "
            f"{event.get('op') or '-'} "
            f"{event.get('revision_id') or '-'} "
            f"{event.get('maturity') or '-'} "
            f"{event.get('commit') or '-'} "
            f"{event.get('tag') or '-'}"
        )
    return 0


def cmd_tree(args: argparse.Namespace) -> int:
    tree_data = build_tree(GitStore(args.repo))
    if args.json:
        print(json.dumps(tree_data, ensure_ascii=False, indent=2))
    else:
        print(format_ascii(tree_data))
    return 0


def cmd_tui(args: argparse.Namespace) -> int:
    cas_path = str(_blob_store_path(args.repo, args.blob_store))
    from .tui import run_tui

    run_tui(args.repo, blob_store=cas_path, instance=args.instance)
    return 0




def cmd_workspace_scan(args: argparse.Namespace) -> int:
    ws = load_workspace(args.workspace)
    refs = discover_projects(ws)
    if args.platform:
        if args.platform not in ws.platforms:
            raise WorkspaceError(f"unknown platform: {args.platform!r}")
        refs = [r for r in refs if r.platform == args.platform]
    items = []
    for ref in refs:
        drops = list_date_drops(ref)
        items.append({
            "platform": ref.platform,
            "project": ref.name,
            "key": ref.key,
            "initialized": ref.initialized,
            "data_dir": str(ref.data_dir),
            "repo_dir": str(ref.repo_dir),
            "blob_store": str(ref.blob_store),
            "date_drops": drops,
            "date_drop_count": len(drops),
        })
    payload = {
        "workspace": ws.name,
        "platforms": sorted(ws.platforms.keys()),
        "total": len(items),
        "initialized": sum(1 for x in items if x["initialized"]),
        "uninitialized": sum(1 for x in items if not x["initialized"]),
        "projects": items,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    print(
        f"Workspace {ws.name}: {payload['total']} project(s) "
        f"({payload['initialized']} initialized, {payload['uninitialized']} uninitialized)"
    )
    if items:
        pw = max(8, max(len(x["platform"]) for x in items))
        nw = max(7, max(len(x["project"]) for x in items))
        print(f"  {'PLATFORM':<{pw}}  {'PROJECT':<{nw}}  {'STATUS':<13}  DROPS")
        for x in items:
            st = "initialized" if x["initialized"] else "uninitialized"
            print(f"  {x['platform']:<{pw}}  {x['project']:<{nw}}  {st:<13}  {x['date_drop_count']}")
    return 0


def cmd_workspace_init(args: argparse.Namespace) -> int:
    ws = load_workspace(args.workspace)
    targets: list[tuple[str, str]] = []
    if args.all:
        refs = discover_projects(ws)
        if args.platform:
            if args.platform not in ws.platforms:
                raise WorkspaceError(f"unknown platform: {args.platform!r}")
            refs = [r for r in refs if r.platform == args.platform]
        targets = [(r.platform, r.name) for r in refs]
    else:
        if not args.platform or not args.project:
            raise CliError("specify either --all or both --platform and --project")
        targets = [(args.platform, args.project)]
    results = [init_project(ws, p, n) for p, n in targets]
    payload = {
        "workspace": ws.name,
        "count": len(results),
        "initialized": sum(1 for r in results if r["status"] == "initialized"),
        "already_initialized": sum(1 for r in results if r["status"] == "already_initialized"),
        "results": results,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0
    for r in results:
        print(f"{r['status']:<20} {r['key']}  repo={r['repo']}  cas={r['blob_store']}")
    return 0


def cmd_workspace_overview(args: argparse.Namespace) -> int:
    ws = load_workspace(args.workspace)
    ov = build_overview(ws, platform=args.platform, use_cache=not args.no_cache)
    if args.json:
        print(json.dumps(ov, indent=2))
        return 0
    print(
        f"Workspace {ov['workspace']} · {ov['platform_count']} platforms · "
        f"{ov['total_projects']} projects (PASS={ov['pass_count']}, "
        f"FAIL={ov['fail_count']}, empty={ov['empty_count']}, "
        f"uninit={ov['uninitialized_count']})"
    )
    rows = ov["projects"]
    if rows:
        pw = max(8, max(len(r["platform"]) for r in rows))
        nw = max(7, max(len(r["project"]) for r in rows))
        rw = max(7, max(len(str(r["latest_release"] or "-")) for r in rows))
        print(
            f"  {'PLATFORM':<{pw}}  {'PROJECT':<{nw}}  {'RELEASE':<{rw}}  "
            f"{'MAT':<5}  {'STATUS':<13}  {'INST':>4}  {'DROPS':>5}  UPDATED"
        )
        for r in rows:
            rel = str(r["latest_release"] or "-")
            mat = str(r["latest_maturity"] or "-")
            st = str(r["status"])
            upd = str(r["latest_date"] or "-")
            print(
                f"  {r['platform']:<{pw}}  {r['project']:<{nw}}  {rel:<{rw}}  "
                f"{mat:<5}  {st:<13}  {r['instance_count']:>4}  {r['pending_drops']:>5}  {upd}"
            )
    return 0


def _add_ingest_arguments(parser: argparse.ArgumentParser, *, dry_run: bool) -> None:
    parser.add_argument("drop_dir")
    parser.add_argument("--repo", required=True)
    parser.add_argument("--release", required=True)
    parser.add_argument("--base")
    parser.add_argument("--maturity", choices=list(MATURITIES))
    parser.add_argument("--instance-maturity", action="append", default=[])
    parser.add_argument("--remove", action="append", default=[])
    parser.add_argument("--description", default="")
    parser.add_argument("--author")
    parser.add_argument("--blob-store")
    parser.add_argument("--auto-detect-views", action="store_true")
    parser.add_argument("--json", action="store_true")
    if dry_run:
        parser.add_argument("--dry-run", action="store_true")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sramver", description="SRAM delivery artifact version manager (v2)"
    )
    parser.add_argument(
        "--version", action="version", version=f"sramver {__version__}"
    )
    sub = parser.add_subparsers(dest="command")

    p_init = sub.add_parser("init", help="initialize a metadata repository")
    p_init.add_argument("--repo", required=True)
    p_init.add_argument("--spec", required=True)
    p_init.add_argument("--blob-store", required=True)
    p_init.add_argument("--json", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_plan = sub.add_parser("plan", help="preview an ingest plan without writing")
    _add_ingest_arguments(p_plan, dry_run=True)
    p_plan.set_defaults(func=cmd_plan)

    p_ingest = sub.add_parser("ingest", help="create a release commit and tag")
    _add_ingest_arguments(p_ingest, dry_run=True)
    p_ingest.set_defaults(func=cmd_ingest)

    p_export = sub.add_parser("export", help="materialize a release archive")
    p_export.add_argument("--repo", required=True)
    p_export.add_argument("--release", required=True)
    p_export.add_argument("--instance")
    p_export.add_argument("--out", required=True)
    p_export.add_argument("--layout", choices=list(EXPORT_LAYOUTS), default="by-instance")
    p_export.add_argument("--only-changed", action="store_true")
    p_export.add_argument("--base")
    p_export.add_argument("--dry-run", action="store_true")
    p_export.add_argument("--no-atomic", action="store_true")
    p_export.add_argument("--blob-store")
    p_export.add_argument("--json", action="store_true")
    p_export.set_defaults(func=cmd_export)

    p_textconv = sub.add_parser("textconv", help="strip SRAM header for git diff")
    p_textconv.add_argument("path")
    p_textconv.set_defaults(func=cmd_textconv)

    p_diff = sub.add_parser("diff", help="diff an instance between two revisions")
    p_diff.add_argument("instance")
    p_diff.add_argument("--repo", required=True)
    p_diff.add_argument("--from", dest="from_ref", required=True)
    p_diff.add_argument("--to", dest="to_ref", required=True)
    p_diff.add_argument("--view")
    p_diff.add_argument("--corner")
    p_diff.add_argument("--blob-store")
    p_diff.add_argument("--json", action="store_true")
    p_diff.set_defaults(func=cmd_diff)

    p_provenance = sub.add_parser("provenance", help="show slot provenance timeline")
    p_provenance.add_argument("instance")
    p_provenance.add_argument("--repo", required=True)
    p_provenance.add_argument("--slot", required=True)
    p_provenance.add_argument("--rev")
    p_provenance.add_argument("--json", action="store_true")
    p_provenance.set_defaults(func=cmd_provenance)

    p_tree = sub.add_parser("tree", help="show the release DAG and history")
    p_tree.add_argument("--repo", required=True)
    p_tree.add_argument("--graph", action="store_true")
    p_tree.add_argument("--json", action="store_true")
    p_tree.set_defaults(func=cmd_tree)

    p_tui = sub.add_parser("tui", help="launch the read-only TUI")
    p_tui.add_argument("--repo", required=True)
    p_tui.add_argument("--blob-store")
    p_tui.add_argument("--instance")
    p_tui.set_defaults(func=cmd_tui)

    p_ws = sub.add_parser("workspace", help="multi-platform workspace management")
    ws_sub = p_ws.add_subparsers(dest="workspace_command")

    p_ws_scan = ws_sub.add_parser("scan", help="discover projects and pending date drops")
    p_ws_scan.add_argument("--workspace", required=True)
    p_ws_scan.add_argument("--platform")
    p_ws_scan.add_argument("--json", action="store_true")
    p_ws_scan.set_defaults(func=cmd_workspace_scan)

    p_ws_init = ws_sub.add_parser("init", help="idempotently initialize project metadata repos")
    p_ws_init.add_argument("--workspace", required=True)
    p_ws_init.add_argument("--platform")
    p_ws_init.add_argument("--project")
    p_ws_init.add_argument("--all", action="store_true")
    p_ws_init.add_argument("--json", action="store_true")
    p_ws_init.set_defaults(func=cmd_workspace_init)

    p_ws_ov = ws_sub.add_parser("overview", help="show cross-platform project summary")
    p_ws_ov.add_argument("--workspace", required=True)
    p_ws_ov.add_argument("--platform")
    p_ws_ov.add_argument("--no-cache", action="store_true")
    p_ws_ov.add_argument("--json", action="store_true")
    p_ws_ov.set_defaults(func=cmd_workspace_overview)

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None) or not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        return int(args.func(args))
    except (
        CliError, ConfigError, CollectionError, NamingError, PlanError,
        SnapshotError, GitStoreError, BlobStoreError, ExportError, WorkspaceError, OSError,
        ValueError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
