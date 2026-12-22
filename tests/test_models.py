from sramver.models import (
    ArtifactRecord, BlobRef, ChangedEntry, HeaderInfo, Identification,
    InstanceRevision, ReleaseDescriptor, SlotChange, canonical_json,
    compute_revision_id,
)

SHA_A = "a" * 64
SHA_B = "b" * 64


def make_record(release="R1", revision=None, origin_release="R1", origin_revision=None, canonical=SHA_A):
    return ArtifactRecord(
        filename="macro1_TT_1p8V_25C.lib",
        blob=BlobRef(sha256=canonical, size=123),
        raw_sha256=canonical,
        canonical_sha256=canonical,
        header=HeaderInfo(create_by="eng00001", version="100e", parsed=True),
        identification=Identification(method="registry", instance="macro1", corner="TT_1p8V_25C"),
        delivered_release=release,
        delivered_revision=revision,
        semantic_origin_release=origin_release,
        semantic_origin_revision=origin_revision,
        source_rel_path="r1/macro1_TT_1p8V_25C.lib",
    )


def test_canonical_json_is_sorted_and_unicode_preserved():
    assert canonical_json({"b": 1, "a": "交付"}) == '{"a":"交付","b":1}'


def test_revision_id_ignores_backfilled_revision_fields():
    c1 = SlotChange("nldm", "TT_1p8V_25C", "add", (make_record(revision="111111111111"),))
    c2 = SlotChange("nldm", "TT_1p8V_25C", "add", (make_record(revision="222222222222"),))
    rid1 = compute_revision_id("macro1", None, "pre", [c1])
    rid2 = compute_revision_id("macro1", None, "pre", [c2])
    assert rid1 == rid2
    assert len(rid1) == 12


def test_revision_id_changes_with_parent_maturity_and_canonical():
    c1 = SlotChange("nldm", "TT_1p8V_25C", "add", (make_record(),))
    c2 = SlotChange("nldm", "TT_1p8V_25C", "add", (make_record(canonical=SHA_B),))
    assert compute_revision_id("macro1", None, "pre", [c1]) != compute_revision_id("macro1", "123456789abc", "pre", [c1])
    assert compute_revision_id("macro1", None, "pre", [c1]) != compute_revision_id("macro1", None, "rel", [c1])
    assert compute_revision_id("macro1", None, "pre", [c1]) != compute_revision_id("macro1", None, "pre", [c2])


def test_revision_roundtrip_and_verify_id():
    change = SlotChange("nldm", "TT_1p8V_25C", "add", (make_record(),))
    rid = compute_revision_id("macro1", None, "pre", [change])
    rev = InstanceRevision("macro1", rid, None, "pre", "R1", "2026-12-21T21:00:00+08:00", (change,))
    loaded = InstanceRevision.from_dict(rev.to_dict())
    assert loaded == rev
    loaded.verify_id()


def test_release_descriptor_roundtrip():
    desc = ReleaseDescriptor(
        release_id="R1",
        created_at="2026-12-21T21:00:00+08:00",
        author="eng00001",
        description="base",
        gate={"policy": {}, "passed": True, "checked_at": "2026-12-21T21:00:00+08:00"},
        instances={"macro1": "123456789abc"},
        changed=(ChangedEntry("macro1", "123456789abc", None, "pre", ("nldm:TT_1p8V_25C",)),),
    )
    assert ReleaseDescriptor.from_dict(desc.to_dict()) == desc
    assert desc.to_dict()["schema"] == "sramver.release.v2"
