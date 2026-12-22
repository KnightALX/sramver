from dataclasses import replace
from pathlib import Path
import json
import pytest
from sramver.blobstore import BlobStoreError, DirectoryCasStore
from sramver.export import ExportError, export_release
from sramver.index import SnapshotError, loader_for, resolve_snapshot
from sramver.models import (
    ArtifactRecord, BlobRef, ChangedEntry, HeaderInfo, Identification,
    InstanceRevision, ReleaseDescriptor, SlotChange, compute_revision_id,
)
from sramver.store import GitStore


def rec(filename, view, sha, release="R1"):
    return ArtifactRecord(
        filename=filename, blob=BlobRef(sha, 1), raw_sha256=sha, canonical_sha256=sha,
        header=HeaderInfo(parsed=False),
        identification=Identification("registry", "macro1", "-"),
        delivered_release=release, delivered_revision=None,
        semantic_origin_release=release, semantic_origin_revision=None,
        source_rel_path=filename,
    )


def make_rev(instance, parent, maturity, changes, release="R1"):
    rid = compute_revision_id(instance, parent, maturity, changes)
    stamped = []
    for ch in changes:
        files = tuple(
            replace(
                f,
                delivered_revision=rid if f.delivered_release == release else f.delivered_revision,
                semantic_origin_revision=rid if f.semantic_origin_release == release else f.semantic_origin_revision,
            )
            for f in ch.files
        )
        stamped.append(replace(ch, files=files))
    return InstanceRevision(instance, rid, parent, maturity, release, "2026-12-21T21:00:00+08:00", tuple(stamped))


def test_resolve_snapshot_inherits_overrides_and_tombstones():
    a = "a" * 64
    b = "b" * 64
    c = "c" * 64
    r1 = make_rev("macro1", None, "pre", (
        SlotChange("lef", "-", "add", (rec("macro1.lef", "lef", a),)),
        SlotChange("nldm", "TT_1p8V_25C", "add", (rec("macro1_TT_1p8V_25C.lib", "nldm", a),)),
    ))
    r2 = make_rev("macro1", r1.revision_id, "pre", (
        SlotChange("lef", "-", "remove", ()),
        SlotChange("nldm", "TT_1p8V_25C", "metadata_only", (rec("macro1_TT_1p8V_25C.lib", "nldm", b, release="R2"),)),
        SlotChange("cdl", "-", "add", (rec("macro1.sp", "cdl", c, release="R2"),)),
    ), release="R2")
    revs = {r1.revision_id: r1, r2.revision_id: r2}
    slots = resolve_snapshot(lambda inst, rid: revs[rid], "macro1", r2.revision_id)
    assert set(slots) == {("nldm", "TT_1p8V_25C"), ("cdl", "-")}
    assert slots[("nldm", "TT_1p8V_25C")][0].raw_sha256 == b
    assert slots[("cdl", "-")][0].raw_sha256 == c


def test_resolve_snapshot_cycle_and_missing_error():
    revs = {
        "111111111111": InstanceRevision("macro1", "111111111111", "222222222222", "pre", "R1", "t", ()),
        "222222222222": InstanceRevision("macro1", "222222222222", "111111111111", "pre", "R1", "t", ()),
    }
    with pytest.raises(SnapshotError, match="cycle"):
        resolve_snapshot(lambda inst, rid: revs[rid], "macro1", "111111111111")
    with pytest.raises(SnapshotError, match="cannot load"):
        resolve_snapshot(lambda inst, rid: revs[rid], "macro1", "999999999999")


def test_export_release_materializes_and_detects_missing_blob(tmp_path):
    repo = tmp_path / "meta"
    store = GitStore(repo)
    store.init("schema: sramver.project.v2\n")
    cas = DirectoryCasStore(tmp_path / "blobs")
    data = b"MACRO macro1\nEND macro1\n"
    import hashlib
    sha = hashlib.sha256(data).hexdigest()
    cas.put_bytes(data)
    record = ArtifactRecord(
        filename="macro1.lef", blob=BlobRef(sha, len(data)), raw_sha256=sha, canonical_sha256=sha,
        header=HeaderInfo(parsed=False), identification=Identification("registry", "macro1", "-"),
        delivered_release="R1", delivered_revision=None, semantic_origin_release="R1",
        semantic_origin_revision=None, source_rel_path="drop/macro1.lef",
    )
    changes = (SlotChange("lef", "-", "add", (record,)),)
    rid = compute_revision_id("macro1", None, "pre", changes)
    rev = make_rev("macro1", None, "pre", changes)
    assert rev.revision_id == rid
    descriptor = ReleaseDescriptor(
        release_id="R1", created_at="2026-12-21T21:00:00+08:00", author="tester",
        description="base", gate={"policy": {}, "passed": True, "checked_at": "t"},
        instances={"macro1": rid},
        changed=(ChangedEntry("macro1", rid, None, "pre", ("lef:-",)),),
    )
    store.commit_release({
        f"instances/macro1/revisions/{rid}.json": json.dumps(rev.to_dict(), ensure_ascii=False),
        "releases/R1.json": json.dumps(descriptor.to_dict(), ensure_ascii=False),
    }, "R1", "release R1")
    out = tmp_path / "archive"
    written = export_release(repo, "R1", out, cas)
    assert written == [out / "macro1" / "lef" / "macro1.lef"]
    assert (out / "macro1" / "lef" / "macro1.lef").read_bytes() == data
    with pytest.raises(ExportError, match="instance"):
        export_release(repo, "R1", out, cas, instance="nope")
    cas.object_path(sha).unlink()
    with pytest.raises(BlobStoreError, match="missing blob"):
        export_release(repo, "R1", tmp_path / "archive2", cas)
