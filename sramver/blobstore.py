"""Content-addressed blob storage for sramver v2."""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Optional

SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class BlobStoreError(RuntimeError):
    pass


class BlobStore(ABC):
    @abstractmethod
    def put_file(self, path: Path | str, expected_sha256: Optional[str] = None) -> str:
        raise NotImplementedError

    @abstractmethod
    def put_bytes(self, data: bytes, expected_sha256: Optional[str] = None) -> str:
        raise NotImplementedError

    @abstractmethod
    def get(self, sha256: str) -> bytes:
        raise NotImplementedError

    @abstractmethod
    def exists(self, sha256: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def verify(self, sha256: str) -> bool:
        raise NotImplementedError


class DirectoryCasStore(BlobStore):
    def __init__(self, root: Path | str):
        # Read-only consumers (TUI/Web) must not materialize the CAS directory.
        self.root = Path(root)

    def object_path(self, sha256: str) -> Path:
        if not SHA256_RE.match(sha256):
            raise BlobStoreError(f"invalid sha256: {sha256!r}")
        return self.root / "objects" / sha256[:2] / sha256

    @staticmethod
    def _hash_file(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    @staticmethod
    def _install_temp(tmp_path: str, target: Path) -> None:
        os.replace(tmp_path, target)

    def put_bytes(self, data: bytes, expected_sha256: Optional[str] = None) -> str:
        digest = hashlib.sha256(data).hexdigest()
        if expected_sha256 is not None and expected_sha256 != digest:
            raise BlobStoreError(
                f"expected sha256 {expected_sha256} but bytes hash to {digest}"
            )
        target = self.object_path(digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            if self._hash_file(target) != digest:
                raise BlobStoreError(f"corrupt existing blob {digest}")
            return digest
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
                fh.flush()
                os.fsync(fh.fileno())
            self._install_temp(tmp, target)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return digest

    def put_file(self, path: Path | str, expected_sha256: Optional[str] = None) -> str:
        src = Path(path)
        digest = self._hash_file(src)
        if expected_sha256 is not None and expected_sha256 != digest:
            raise BlobStoreError(
                f"expected sha256 {expected_sha256} but file {src} hashes to {digest}"
            )
        target = self.object_path(digest)
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            if self._hash_file(target) != digest:
                raise BlobStoreError(f"corrupt existing blob {digest}")
            return digest
        fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as dst, src.open("rb") as inp:
                shutil.copyfileobj(inp, dst, 1024 * 1024)
                dst.flush()
                os.fsync(dst.fileno())
            if self._hash_file(Path(tmp)) != digest:
                raise BlobStoreError(f"source file changed while copying: {src}")
            self._install_temp(tmp, target)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        return digest

    def get(self, sha256: str) -> bytes:
        path = self.object_path(sha256)
        if not path.is_file():
            raise BlobStoreError(f"missing blob {sha256}")
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != sha256:
            raise BlobStoreError(f"corrupt blob {sha256}")
        return data

    def exists(self, sha256: str) -> bool:
        if not SHA256_RE.match(sha256):
            return False
        return self.object_path(sha256).is_file()

    def verify(self, sha256: str) -> bool:
        if not SHA256_RE.match(sha256):
            return False
        path = self.object_path(sha256)
        if not path.is_file():
            return False
        return self._hash_file(path) == sha256
