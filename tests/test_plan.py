import hashlib
from pathlib import Path
import pytest
from sramver.blobstore import DirectoryCasStore
from sramver.collector import CollectedFile
from sramver.index import loader_for, resolve_snapshot
from sramver.models import HeaderInfo, Identification, MATURITIES, OP_METADATA_ONLY, OP_REMOVE
from sramver.naming import IdentifiedFile
from sramver.plan import (
    GateError, PlanError, STATUS_ADDED, STATUS_METADATA_ONLY, STATUS_MODIFIED,
    STATUS_REMOVED, STATUS_UNCHANGED, apply_plan, build_plan,
)
from sramver.spec import (
    DEFAULT_CORNER_PATTERNS, DEFAULT_VIEWS, GateSpec, NamingSpec, ProjectSpec, ViewSpec,
)
from sramver.store import GitStore


def make_spec():
    views = {
        name: ViewSpec(name, tuple(cfg["extensions"]), cfg["text"], cfg["corner"])
        for name, cfg in DEFAULT_VIEWS.items()
    }
    naming = NamingSpec(
        instances=("macro1", "macro2"), exclude_globs=(), corner_strip_suffixes=(),
        corner_patterns=DEFAULT_CORNER_PATTERNS,
    )
    gates = {m: GateSpec((), {}) for m in MATURITIES}
    gates["pre"] = GateSpec(("lef", "verilog", "nldm", "cdl"), {})
    all_views = ("avm", "nldm", "lef", "db", "cpf", "verilog", "gds", "cdl")
    gates["rel"] = GateSpec(all_views, {})
    gates["eco"] = GateSpec(all_views, {})
    return ProjectSpec(views=views, naming=naming, gates=gates)


def make_input(
    drop: Path, rel: str, filename: str, view: str, corner: str = "-",
    instance: str = "macro1", raw: bytes | None = None,
    canonical_text: bytes | None = None, version: str = "100e",
):
    path = drop / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    data = raw if raw is not None else f"body {filename}\n".encode()
    path.write_bytes(data)
    raw_sha = hashlib.sha256(data).hexdigest()
    canonical_sha = hashlib.sha256(canonical_text if canonical_text is not None else data).hexdigest()
    header = HeaderInfo(
        create_by="eng00001", date="2026-06-25 18:38:51",
        tool_name="DemoSRAM Compiler(STD)", version=version,
        build_date="2026-06-17", tag=None, parsed=True,
    )
    collected = CollectedFile(
        abs_path=path, filename=filename, source_rel_path=rel, view=view,
        raw_sha256=raw_sha, canonical_sha256=canonical_sha, size=len(data),
        header=header, warnings=(),
    )
    return IdentifiedFile(file=collected, identification=Identification("registry", instance, corner))


def make_repo(tmp_path):
    store = GitStore(tmp_path / "meta")
    store.init("schema: sramver.project.v2\n")
    return store, DirectoryCasStore(tmp_path / "blobs")


def base_files(drop, macro="macro1"):
    return [
        make_input(drop, f"r1/{macro}.lef", f"{macro}.lef", "lef", instance=macro),
        make_input(drop, f"r1/{macro}.v", f"{macro}.v", "verilog", instance=macro),
        make_input(
            drop, f"r1/{macro}_TT_1p8V_25C.lib", f"{macro}_TT_1p8V_25C.lib",
            "nldm", corner="TT_1p8V_25C", instance=macro,
        ),
        make_input(drop, f"r1/{macro}.sp", f"{macro}.sp", "cdl", instance=macro),
        make_input(drop, f"r1/{macro}.cpf", f"{macro}.cpf", "cpf", instance=macro),
    ]


def test_build_and_apply_root_release_then_idempotent(tmp_path):
    spec = make_spec()
    store, cas = make_repo(tmp_path)
    drop = tmp_path / "drop"
    plan = build_plan(
        store, spec, base_files(drop), "R1", maturity="pre", author="tester",
        created_at="2026-12-21T21:00:00+08:00", description="base",
    )
    assert plan.unchanged is False and plan.gate_failures == ()
    statuses = {(d.view, d.corner): d.status for d in plan.deltas}
    assert statuses[("lef", "-")] == STATUS_ADDED
    assert statuses[("nldm", "TT_1p8V_25C")] == STATUS_ADDED
    rev = plan.revisions["macro1"]
    rev.verify_id()
    assert rev.parent_revision_id is None and rev.maturity == "pre"
    assert len(rev.changes) == 5
    assert plan.release is not None
    assert plan.release.instances == {"macro1": rev.revision_id}
    assert plan.release.gate["passed"] is True
    lef_change = [c for c in rev.changes if c.view == "lef"][0]
    rec = lef_change.files[0]
    assert rec.delivered_release == "R1" and rec.delivered_revision == rev.revision_id
    assert rec.semantic_origin_release == "R1" and rec.semantic_origin_revision == rev.revision_id
    result = apply_plan(store, cas, plan, drop)
    assert result.created is True and result.tag == "release/R1"
    assert store.head_release_id() == "R1"
    head_after = store.head_commit()
    assert store.is_clean()
    same = build_plan(store, spec, base_files(drop), "R2", author="t", created_at="t2")
    assert same.unchanged is True and same.revisions == {} and same.release is None
    assert all(d.status == STATUS_UNCHANGED for d in same.deltas)
    again = apply_plan(store, cas, same, drop)
    assert again.created is False and again.commit is None
    assert store.head_commit() == head_after and not store.tag_exists("R2")
    with pytest.raises(PlanError, match="already exists"):
        build_plan(store, spec, base_files(drop), "R1", author="t", created_at="t3")


def test_metadata_only_refresh_preserves_semantic_origin(tmp_path):
    spec = make_spec()
    store, cas = make_repo(tmp_path)
    drop = tmp_path / "drop"
    r1 = build_plan(store, spec, base_files(drop), "R1", maturity="pre", author="t", created_at="t1")
    apply_plan(store, cas, r1, drop)
    r1_rev = r1.revisions["macro1"]
    body = b"body macro1.lef\n"
    r2_lef = make_input(
        drop, "r2/macro1.lef", "macro1.lef", "lef",
        raw=b"# refreshed header\n" + body, canonical_text=body, version="100f",
    )
    r2 = build_plan(store, spec, [r2_lef], "R2", author="t", created_at="t2")
    assert r2.gate_failures == ()
    delta = [d for d in r2.deltas if d.view == "lef"][0]
    assert delta.status == STATUS_METADATA_ONLY and delta.op == OP_METADATA_ONLY
    rev2 = r2.revisions["macro1"]
    assert rev2.parent_revision_id == r1_rev.revision_id
    assert len(rev2.changes) == 1
    change = rev2.changes[0]
    assert (change.view, change.corner, change.op) == ("lef", "-", OP_METADATA_ONLY)
    rec = change.files[0]
    assert rec.delivered_release == "R2" and rec.delivered_revision == rev2.revision_id
    assert rec.semantic_origin_release == "R1"
    assert rec.semantic_origin_revision == r1_rev.revision_id
    assert r2.release is not None
    assert r2.release.changed[0].slot_changes == ("lef:-",)
    apply_plan(store, cas, r2, drop)
    commit, rid = store.resolve_release("R2")
    rev_id = store.read_release(commit, rid).instances["macro1"]
    slots = resolve_snapshot(loader_for(store, commit), "macro1", rev_id)
    assert slots[("lef", "-")][0].raw_sha256 == rec.raw_sha256
    assert slots[("verilog", "-")][0].delivered_release == "R1"
    assert slots[("nldm", "TT_1p8V_25C")][0].delivered_release == "R1"


def test_partial_corner_refresh_and_gate_failure_blocks_apply(tmp_path):
    spec = make_spec()
    store, cas = make_repo(tmp_path)
    drop = tmp_path / "drop"
    r1 = build_plan(store, spec, base_files(drop), "R1", maturity="pre", author="t", created_at="t1")
    apply_plan(store, cas, r1, drop)
    ss = make_input(
        drop, "r2/macro1_SS_1p8V_25C.lib", "macro1_SS_1p8V_25C.lib",
        "nldm", corner="SS_1p8V_25C", raw=b"ss body\n",
    )
    r2 = build_plan(store, spec, [ss], "R2", author="t", created_at="t2")
    assert list(r2.revisions) == ["macro1"]
    rev2 = r2.revisions["macro1"]
    assert rev2.maturity == "pre" and len(rev2.changes) == 1
    assert rev2.changes[0].corner == "SS_1p8V_25C" and rev2.changes[0].op == "add"
    assert r2.release is not None
    assert r2.release.changed[0].slot_changes == ("nldm:SS_1p8V_25C",)
    assert r2.deltas[0].status == STATUS_ADDED
    apply_plan(store, cas, r2, drop)
    lef2 = make_input(drop, "r3/macro2.lef", "macro2.lef", "lef", instance="macro2")
    r3 = build_plan(store, spec, [lef2], "R3", maturity="rel", author="t", created_at="t3")
    assert r3.gate_failures
    assert any("missing required views" in f and "cdl" in f for f in r3.gate_failures)
    head_before = store.head_commit()
    with pytest.raises(GateError):
        apply_plan(store, cas, r3, drop)
    assert store.head_commit() == head_before
    assert not store.tag_exists("R3") and store.is_clean()
    assert not cas.exists(lef2.file.raw_sha256)
    eco = build_plan(
        store, spec, [], "R4", instance_maturities={"macro1": "eco"},
        author="t", created_at="t4",
    )
    assert any("eco requires" in f for f in eco.gate_failures)
    down = build_plan(
        store, spec, [], "R5", instance_maturities={"macro1": "early"},
        author="t", created_at="t5",
    )
    assert down.revisions["macro1"].changes == ()
    assert down.revisions["macro1"].parent_revision_id == rev2.revision_id
    assert any("downgrade" in f for f in down.gate_failures)


def test_remove_writes_tombstone_and_rejects_invalid_removals(tmp_path):
    spec = make_spec()
    store, cas = make_repo(tmp_path)
    drop = tmp_path / "drop"
    r1 = build_plan(store, spec, base_files(drop), "R1", maturity="pre", author="t", created_at="t1")
    assert r1.gate_failures == ()
    apply_plan(store, cas, r1, drop)
    r1_rev = r1.revisions["macro1"]
    r2 = build_plan(store, spec, [], "R2", removals=["macro1:cpf:-"], author="t", created_at="t2")
    assert r2.deltas[0].status == STATUS_REMOVED
    assert r2.deltas[0].op == OP_REMOVE and r2.deltas[0].files == ()
    rev2 = r2.revisions["macro1"]
    assert rev2.parent_revision_id == r1_rev.revision_id
    assert len(rev2.changes) == 1 and rev2.changes[0].op == OP_REMOVE
    assert r2.release is not None and r2.release.changed[0].slot_changes == ("cpf:-",)
    assert r2.gate_failures == ()
    apply_plan(store, cas, r2, drop)
    commit, rid = store.resolve_release("R2")
    rev_id = store.read_release(commit, rid).instances["macro1"]
    slots = resolve_snapshot(loader_for(store, commit), "macro1", rev_id)
    assert ("cpf", "-") not in slots and ("lef", "-") in slots
    with pytest.raises(PlanError, match="absent slot"):
        build_plan(store, spec, [], "R3", removals=["macro1:cpf:-"], author="t", created_at="t3")
    with pytest.raises(PlanError, match="invalid remove spec"):
        build_plan(store, spec, [], "R3", removals=["bad"], author="t", created_at="t3")
    lef = make_input(drop, "r3/macro1.lef", "macro1.lef", "lef")
    with pytest.raises(PlanError, match="both delivered and removed"):
        build_plan(store, spec, [lef], "R3", removals=["macro1:lef:-"], author="t", created_at="t3")


def test_dirty_metadata_tree_blocks_before_any_cas_write(tmp_path):
    spec = make_spec()
    store, cas = make_repo(tmp_path)
    drop = tmp_path / "drop"
    plan = build_plan(store, spec, base_files(drop), "R1", maturity="pre", author="t", created_at="t1")
    head_before = store.head_commit()
    (store.repo / "dirty_untracked.txt").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(PlanError, match="not clean"):
        apply_plan(store, cas, plan, drop)
    assert store.head_commit() == head_before
    assert not store.tag_exists("R1")
    for item in [plan.revisions["macro1"]]:
        for change in item.changes:
            for rec in change.files:
                assert not cas.exists(rec.blob.sha256)


def test_duplicate_filename_same_content_dedupes_and_different_content_conflicts(tmp_path):
    spec = make_spec()
    store, _cas = make_repo(tmp_path)
    drop = tmp_path / "drop"
    a = make_input(drop, "a/macro1.lef", "macro1.lef", "lef")
    b = make_input(drop, "b/macro1.lef", "macro1.lef", "lef")
    plan = build_plan(store, spec, [a, b], "R1", author="t", created_at="t1")
    assert len(plan.deltas) == 1
    assert [r.filename for r in plan.deltas[0].files] == ["macro1.lef"]
    c = make_input(drop, "c/macro1.lef", "macro1.lef", "lef", raw=b"different body\n")
    with pytest.raises(PlanError, match="different content"):
        build_plan(store, spec, [a, c], "R2", author="t", created_at="t2")


def test_commit_message_lists_instance_revision_and_warnings_surface(tmp_path):
    spec = make_spec()
    store, cas = make_repo(tmp_path)
    drop = tmp_path / "drop"
    plan = build_plan(store, spec, base_files(drop), "R1", maturity="pre", author="t", created_at="t1")
    apply_plan(store, cas, plan, drop)
    subject = store._git("log", "-1", "--format=%s").stdout.strip()
    assert plan.revisions["macro1"].revision_id in subject
    assert "macro1@" in subject

    hand = make_input(drop, "r2/macro2.lef", "macro2.lef", "lef", instance="macro2")
    from dataclasses import replace as dc_replace
    hand = IdentifiedFile(
        file=dc_replace(hand.file, warnings=("header_missing",)),
        identification=hand.identification,
    )
    warned = build_plan(store, spec, [hand], "R2", author="t", created_at="t2")
    assert warned.warnings == (("r2/macro2.lef", ("header_missing",)),)

