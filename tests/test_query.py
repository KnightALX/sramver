import hashlib
import subprocess
from pathlib import Path
import pytest
from scripts.inject_header import inject_into_text
from sramver.cli import main as cli_main
from scripts.openram_fixture import PRIMARY, SECONDARY
from sramver.blobstore import DirectoryCasStore
from sramver.header import parse_header_text, strip_header_text
from sramver.index import SnapshotError, diff_instance, diff_snapshots, provenance, resolve_instance_state
from sramver.models import ArtifactRecord, BlobRef, Identification
from sramver.store import GitStore
from tests._repo_fixture import build_demo_repo

def test_diff_metadata_only_and_structured_changes(tmp_path):
    env = build_demo_repo(tmp_path)
    store, cas = GitStore(env.repo), DirectoryCasStore(env.blobs)
    r12 = diff_instance(store, cas, PRIMARY, "R1", "R2")
    assert r12["from"]["release_id"] == "R1" and r12["to"]["release_id"] == "R2"
    slots = {s["slot"]: s for s in r12["slots"]}
    assert set(slots) == {"lef:-", "verilog:-"}
    assert r12["summary"]["metadata_only_slots"] == 2 and r12["summary"]["changed_slots"] == 0
    assert slots["lef:-"]["status"] == "METADATA_ONLY"
    d = slots["lef:-"]["diffs"][0]
    assert d["kind"] == "metadata_only"
    assert d["header_before"]["version"] == "100e" and d["header_after"]["version"] == "100f"
    r23 = diff_instance(store, cas, PRIMARY, "R2", "R3")
    assert r23["summary"]["changed_slots"] == 8
    slots = {s["slot"]: s for s in r23["slots"]}
    assert set(slots) == {"avm:-", "cdl:-", "cpf:-", "db:-", "gds:-", "lef:-", "nldm:TT_1p8V_25C", "verilog:-"}
    lef = slots["lef:-"]["diffs"][0]
    assert lef["kind"] == "lef" and lef["obs_changes"][0]["layer"] == "met3"
    assert "10.00 10.00 20.00 20.00" in lef["obs_changes"][0]["added_rects"]
    nldm = slots["nldm:TT_1p8V_25C"]["diffs"][0]
    assert nldm["kind"] == "nldm" and nldm["changed_tables_count"] >= 1
    assert abs(nldm["max_rel_pct"] - 3.5) < 0.05
    gds = slots["gds:-"]["diffs"][0]
    assert gds["kind"] == "gds" and abs(gds["total_xor_area_um2"] - 10.0) < 1e-6
    assert any(ld.get("layer") == 71 and ld.get("datatype") == 20 for ld in gds["layer_diffs"])
    cdl = slots["cdl:-"]["diffs"][0]
    assert cdl["kind"] == "text" and "W=0.24" in cdl["text_diff"]["unified_diff"]
    assert slots["db:-"]["diffs"][0]["kind"] == "db"

def test_diff_filters_and_revision_resolution(tmp_path):
    env = build_demo_repo(tmp_path)
    store, cas = GitStore(env.repo), DirectoryCasStore(env.blobs)
    res = diff_instance(store, cas, PRIMARY, "R2", "R3", view="lef")
    assert [s["slot"] for s in res["slots"]] == ["lef:-"]
    assert res["summary"]["changed_slots"] == 1 and set(res["summary"]["by_view"]) == {"lef"}
    assert diff_instance(store, cas, PRIMARY, "R2", "R3", view="nldm", corner="SS_1p8V_25C")["slots"] == []
    state = resolve_instance_state(store, PRIMARY, "R4")
    commit, rel = store.resolve_release("R4")
    assert state.revision_id == store.read_release(commit, rel).instances[PRIMARY]
    assert state.maturity == "pre"
    with pytest.raises(SnapshotError):
        resolve_instance_state(store, PRIMARY, "NOPE")

def test_provenance_metadata_only_and_inherited_corner(tmp_path):
    env = build_demo_repo(tmp_path)
    store = GitStore(env.repo)
    p = provenance(store, PRIMARY, "lef:-", rev="R2")
    assert p["present"] is True and p["at"]["release_id"] == "R2"
    assert [e["op"] for e in p["timeline"]] == ["add", "metadata_only"]
    assert [e["release_id"] for e in p["timeline"]] == ["R1", "R2"]
    f = p["files"][0]
    assert f["delivered_release"] == "R2" and f["delivered_tag"] == "release/R2"
    assert f["delivered_revision"] == p["at"]["revision_id"]
    assert f["semantic_origin_release"] == "R1" and f["semantic_origin_tag"] == "release/R1"
    assert f["header"]["version"] == "100f" and f["blob"]["sha256"] == f["blob"]["sha256"].lower()
    q = provenance(store, SECONDARY, "nldm:TT_1p8V_25C", rev="R4")
    assert q["present"] is True and [e["op"] for e in q["timeline"]] == ["add", "inherit"]
    assert [e["release_id"] for e in q["timeline"]] == ["R1", "R4"]
    qf = q["files"][0]
    assert qf["delivered_release"] == "R1" and qf["semantic_origin_release"] == "R1"
    with pytest.raises(SnapshotError):
        provenance(store, PRIMARY, "bad", rev="R2")


def _cdl_record(name, body, release, version):
    text = inject_into_text(body, ".sp", create_by="n1", date="2026-06-25 18:38:51", tool_name="T", version=version, build_date="2026-06-17", tag="")
    data = text.encode("utf-8")
    canonical = strip_header_text(text, Path(name).suffix.lower())
    return ArtifactRecord(
        filename=name, blob=BlobRef(hashlib.sha256(data).hexdigest(), len(data)),
        raw_sha256=hashlib.sha256(data).hexdigest(),
        canonical_sha256=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        header=parse_header_text(text).info,
        identification=Identification("registry", "macro", "-"),
        delivered_release=release, delivered_revision=None,
        semantic_origin_release=release, semantic_origin_revision=None,
        source_rel_path=name,
    )


class _MemStore:
    def __init__(self, blobs):
        self.blobs = blobs

    def get(self, sha):
        return self.blobs[sha]


def test_analysis_cache_does_not_reuse_wrong_labels():
    body_a = ".SUBCKT m\nX0 a b c W=0.21\n.ENDS\n"
    body_b = ".SUBCKT m\nX0 a b c W=0.24\n.ENDS\n"
    ra = _cdl_record("a.sp", body_a, "R1", "100e")
    rb = _cdl_record("a.sp", body_b, "R2", "100f")
    store = _MemStore({ra.blob.sha256: body_a.encode(), rb.blob.sha256: body_b.encode()})
    cache = {}
    diff_snapshots("m", {("cdl", "-"): [ra]}, {("cdl", "-"): [rb]}, store, analysis_cache=cache)
    first = cache[next(iter(cache))]
    assert "R2:a.sp" in first["text_diff"]["unified_diff"]

    xa = _cdl_record("a.sp", body_a, "R3", "100g")
    xb = _cdl_record("a.sp", body_b, "R4", "100h")
    store2 = _MemStore({xa.blob.sha256: body_a.encode(), xb.blob.sha256: body_b.encode()})
    second = diff_snapshots("m", {("cdl", "-"): [xa]}, {("cdl", "-"): [xb]}, store2, analysis_cache=cache)
    unified = second["slots"][0]["diffs"][0]["text_diff"]["unified_diff"]
    assert "R4:a.sp" in unified and "R2:a.sp" not in unified


def test_revision_resolution_across_branches_and_missing_semantics(tmp_path):
    env = build_demo_repo(tmp_path, custA=True)
    store = GitStore(env.repo)
    r4_commit, _ = store.resolve_release("R4")
    r4_rev = store.read_release(r4_commit, "R4").instances[SECONDARY]
    state = resolve_instance_state(store, SECONDARY, r4_rev)
    assert state.commit == r4_commit and state.release_id == "R4"
    assert state.revision_id == r4_rev and state.maturity == "pre"
    r1_commit, _ = store.resolve_release("R1")
    r1_rev = store.read_release(r1_commit, "R1").instances[PRIMARY]
    st1 = resolve_instance_state(store, PRIMARY, r1_rev)
    assert st1.release_id == "R1" and st1.commit == r1_commit
    missing = resolve_instance_state(store, "no-such-instance", "R2", allow_missing=True)
    assert missing.slots == {} and missing.revision_id is None and missing.release_id == "R2"
    with pytest.raises(SnapshotError, match="not present"):
        resolve_instance_state(store, "no-such-instance", "R2")

    subprocess.run(
        ["git", "-C", str(env.repo), "-c", "user.name=test", "-c", "user.email=t@example.com",
         "commit", "--allow-empty", "-m", "untagged HEAD"],
        capture_output=True, text=True, check=True,
    )
    with pytest.raises(SnapshotError, match="HEAD is not tagged"):
        resolve_instance_state(store, PRIMARY)
    with pytest.raises(SnapshotError, match="not tagged as a release"):
        resolve_instance_state(store, PRIMARY, "HEAD")


def test_provenance_remove_tombstone_and_never_present_slot(tmp_path):
    env = build_demo_repo(tmp_path)
    store = GitStore(env.repo)
    empty_drop = tmp_path / "empty_drop"
    empty_drop.mkdir()
    assert cli_main([
        "ingest", str(empty_drop), "--repo", str(env.repo), "--release", "R5",
        "--remove", f"{SECONDARY}:nldm:TT_1p8V_25C", "--author", "tester",
    ]) == 0
    p = provenance(store, SECONDARY, "nldm:TT_1p8V_25C", rev="R5")
    assert p["present"] is False and p["files"] == []
    assert [e["op"] for e in p["timeline"]] == ["remove"]
    assert [e["release_id"] for e in p["timeline"]] == ["R5"]
    assert p["timeline"][-1]["revision_id"] == p["at"]["revision_id"]
    with pytest.raises(SnapshotError):
        provenance(store, PRIMARY, "cpf:no_such_corner", rev="R2")
