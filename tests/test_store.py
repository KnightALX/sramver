import json
import subprocess
from pathlib import Path
import pytest
from sramver.models import InstanceRevision, compute_revision_id
from sramver.store import GitStore, GitStoreError


def init_store(tmp_path: Path) -> GitStore:
    store = GitStore(tmp_path / "meta")
    store.init("schema: sramver.project.v2\n")
    return store


def make_release(release_id="R1"):
    return {
        "schema": "sramver.release.v2",
        "release_id": release_id,
        "created_at": "2026-12-21T21:00:00+08:00",
        "author": "tester",
        "description": "test release",
        "gate": {"policy": {}, "passed": True, "checked_at": "2026-12-21T21:00:00+08:00"},
        "instances": {},
        "changed": [],
    }


def test_init_creates_only_metadata_and_ignores_local_config(tmp_path):
    store = init_store(tmp_path)
    assert (store.repo / "sramver.yaml").is_file()
    assert (store.repo / ".gitignore").read_text(encoding="utf-8") == ".sramver/\n"
    assert len(store.head_commit()) == 40
    assert store.is_clean()
    assert store.head_release_id() is None
    store.write_local_config(tmp_path / "blobs")
    assert store.read_local_config()["blob_store"] == str((tmp_path / "blobs").resolve())
    assert store.is_clean()


def test_commit_release_creates_annotated_tag_and_reads(tmp_path):
    store = init_store(tmp_path)
    payload = json.dumps(make_release(), ensure_ascii=False, indent=2) + "\n"
    commit, tag = store.commit_release({"releases/R1.json": payload}, "R1", "release R1")
    assert tag == "release/R1"
    assert store.tag_exists("R1")
    assert store.resolve_release("R1") == (commit, "R1")
    assert store.resolve_release("release/R1") == (commit, "R1")
    assert store.head_release_id() == "R1"
    release = store.read_release(commit, "R1")
    assert release.release_id == "R1"
    assert store.read_text_at(commit, "releases/R1.json") == payload
    tag_type = subprocess.run(
        ["git", "-C", str(store.repo), "cat-file", "-t", "release/R1"],
        capture_output=True, text=True, check=True,
    ).stdout.strip()
    assert tag_type == "tag"
    assert store.is_clean()


def test_read_revision_verifies_id_and_missing_path(tmp_path):
    store = init_store(tmp_path)
    rid = compute_revision_id("macro1", None, "pre", [])
    rev = InstanceRevision("macro1", rid, None, "pre", "R1", "2026-12-21T21:00:00+08:00", ())
    path = f"instances/macro1/revisions/{rid}.json"
    commit, _ = store.commit_release({path: json.dumps(rev.to_dict(), ensure_ascii=False)}, "R1", "rev")
    assert store.read_revision("macro1", rid, commit=commit) == rev
    with pytest.raises(GitStoreError):
        store.read_revision("macro1", "0" * 12, commit=commit)


def test_duplicate_release_and_dirty_tree_rejected(tmp_path):
    store = init_store(tmp_path)
    store.commit_release({"releases/R1.json": json.dumps(make_release())}, "R1", "r1")
    with pytest.raises(GitStoreError, match="already exists"):
        store.commit_release({"releases/R1.json": json.dumps(make_release())}, "R1", "again")
    (store.repo / "sramver.yaml").write_text("dirty\n", encoding="utf-8")
    with pytest.raises(GitStoreError, match="not clean"):
        store.commit_release({"releases/R2.json": json.dumps(make_release("R2"))}, "R2", "r2")


def test_failed_tag_rolls_back_commit_and_files(tmp_path, monkeypatch):
    store = init_store(tmp_path)
    old_head = store.head_commit()
    original = store._git

    def fake_git(*args, check=True, text=True):
        if args and args[0] == "tag" and "-a" in args:
            raise GitStoreError("simulated tag failure")
        return original(*args, check=check, text=text)

    monkeypatch.setattr(store, "_git", fake_git)
    with pytest.raises(GitStoreError, match="commit_release failed"):
        store.commit_release(
            {"releases/R1.json": json.dumps(make_release())}, "R1", "r1"
        )
    assert store.head_commit() == old_head
    assert not (store.repo / "releases" / "R1.json").exists()
    assert not store.tag_exists("R1")
    assert store.is_clean()
