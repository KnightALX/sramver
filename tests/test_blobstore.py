import hashlib
from pathlib import Path
import pytest
from sramver.blobstore import BlobStoreError, DirectoryCasStore


def test_put_bytes_roundtrip_and_layout(tmp_path):
    store = DirectoryCasStore(tmp_path / "blobs")
    data = b"hello sram\n"
    sha = hashlib.sha256(data).hexdigest()
    assert store.put_bytes(data) == sha
    assert store.get(sha) == data
    assert store.exists(sha) and store.verify(sha)
    assert (tmp_path / "blobs" / "objects" / sha[:2] / sha).is_file()


def test_put_file_deduplicates(tmp_path):
    store = DirectoryCasStore(tmp_path / "blobs")
    f1 = tmp_path / "a.bin"
    f2 = tmp_path / "b.bin"
    payload = b"\x00\x01binary"
    f1.write_bytes(payload)
    f2.write_bytes(payload)
    sha1 = store.put_file(f1)
    sha2 = store.put_file(f2)
    assert sha1 == sha2 == hashlib.sha256(payload).hexdigest()
    objects = list((tmp_path / "blobs" / "objects").rglob("*")) 
    assert len([p for p in objects if p.is_file()]) == 1


def test_expected_sha_mismatch_rejects(tmp_path):
    store = DirectoryCasStore(tmp_path / "blobs")
    f = tmp_path / "changed.lef"
    f.write_text("changed", encoding="utf-8")
    with pytest.raises(BlobStoreError, match="expected"):
        store.put_file(f, expected_sha256="0" * 64)
    objects_dir = tmp_path / "blobs" / "objects"
    assert not objects_dir.exists() or not any(objects_dir.rglob("*"))


def test_corrupted_blob_detected(tmp_path):
    store = DirectoryCasStore(tmp_path / "blobs")
    sha = store.put_bytes(b"good")
    target = tmp_path / "blobs" / "objects" / sha[:2] / sha
    target.write_bytes(b"bad!")
    with pytest.raises(BlobStoreError, match="corrupt"):
        store.get(sha)


def test_corrupt_existing_blob_rejected_on_put(tmp_path):
    store = DirectoryCasStore(tmp_path / "blobs")
    payload = b"good"
    sha = store.put_bytes(payload)
    target = tmp_path / "blobs" / "objects" / sha[:2] / sha
    target.write_bytes(b"corrupted")
    with pytest.raises(BlobStoreError, match="corrupt existing"):
        store.put_bytes(payload)
    assert not store.exists("../bad") and not store.verify("../bad")


def test_invalid_sha_rejected(tmp_path):
    store = DirectoryCasStore(tmp_path / "blobs")
    with pytest.raises(BlobStoreError, match="invalid sha256"):
        store.get("../../etc/passwd")


def test_directory_cas_store_reads_without_creating_root(tmp_path):
    root = tmp_path / "missing-cas"
    store = DirectoryCasStore(root)
    assert not root.exists()
    assert not store.exists("a" * 64)
    assert not store.verify("a" * 64)
    assert not root.exists()
