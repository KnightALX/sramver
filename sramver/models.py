"""Data models and deterministic hashing for sramver v2."""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Optional

MATURITIES = ("early", "pre", "rel", "eco")
MATURITY_RANK = {"early": 0, "pre": 1, "rel": 2, "eco": 3}
IDENTIFICATION_METHODS = ("registry", "inferred", "override")
OP_ADD = "add"
OP_REPLACE = "replace"
OP_METADATA_ONLY = "metadata_only"
OP_REMOVE = "remove"
OPS = (OP_ADD, OP_REPLACE, OP_METADATA_ONLY, OP_REMOVE)
REVISION_ID_RE = re.compile(r"^[0-9a-f]{12}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
RELEASE_ID_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


@dataclass(frozen=True)
class HeaderInfo:
    create_by: Optional[str] = None
    date: Optional[str] = None
    tool_name: Optional[str] = None
    version: Optional[str] = None
    build_date: Optional[str] = None
    tag: Optional[str] = None
    parsed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "create_by": self.create_by,
            "date": self.date,
            "tool_name": self.tool_name,
            "version": self.version,
            "build_date": self.build_date,
            "tag": self.tag,
            "parsed": self.parsed,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "HeaderInfo":
        return cls(
            create_by=d.get("create_by"),
            date=d.get("date"),
            tool_name=d.get("tool_name"),
            version=d.get("version"),
            build_date=d.get("build_date"),
            tag=d.get("tag"),
            parsed=bool(d.get("parsed", False)),
        )


@dataclass(frozen=True)
class BlobRef:
    sha256: str
    size: int

    def __post_init__(self) -> None:
        if not SHA256_RE.match(self.sha256):
            raise ValueError(f"invalid blob sha256: {self.sha256!r}")
        if self.size < 0:
            raise ValueError("blob size must be >= 0")

    def to_dict(self) -> dict[str, Any]:
        return {"sha256": self.sha256, "size": self.size}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "BlobRef":
        return cls(sha256=d["sha256"], size=int(d["size"]))


@dataclass(frozen=True)
class Identification:
    method: str
    instance: str
    corner: str

    def __post_init__(self) -> None:
        if self.method not in IDENTIFICATION_METHODS:
            raise ValueError(f"invalid identification method: {self.method!r}")
        if not self.instance or not self.corner:
            raise ValueError("identification requires instance and corner")

    def to_dict(self) -> dict[str, Any]:
        return {"method": self.method, "instance": self.instance, "corner": self.corner}

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "Identification":
        return cls(method=d["method"], instance=d["instance"], corner=d["corner"])


@dataclass(frozen=True)
class ArtifactRecord:
    filename: str
    blob: BlobRef
    raw_sha256: str
    canonical_sha256: str
    header: HeaderInfo
    identification: Identification
    delivered_release: str
    delivered_revision: Optional[str]
    semantic_origin_release: str
    semantic_origin_revision: Optional[str]
    source_rel_path: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "filename": self.filename,
            "blob": self.blob.to_dict(),
            "raw_sha256": self.raw_sha256,
            "canonical_sha256": self.canonical_sha256,
            "header": self.header.to_dict(),
            "identification": self.identification.to_dict(),
            "delivered_release": self.delivered_release,
            "delivered_revision": self.delivered_revision,
            "semantic_origin_release": self.semantic_origin_release,
            "semantic_origin_revision": self.semantic_origin_revision,
            "source_rel_path": self.source_rel_path,
        }

    def hash_dict(self) -> dict[str, Any]:
        d = self.to_dict()
        d.pop("delivered_revision", None)
        d.pop("semantic_origin_revision", None)
        return d

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ArtifactRecord":
        return cls(
            filename=d["filename"],
            blob=BlobRef.from_dict(d["blob"]),
            raw_sha256=d["raw_sha256"],
            canonical_sha256=d["canonical_sha256"],
            header=HeaderInfo.from_dict(d["header"]),
            identification=Identification.from_dict(d["identification"]),
            delivered_release=d["delivered_release"],
            delivered_revision=d.get("delivered_revision"),
            semantic_origin_release=d["semantic_origin_release"],
            semantic_origin_revision=d.get("semantic_origin_revision"),
            source_rel_path=d["source_rel_path"],
        )


@dataclass(frozen=True)
class SlotChange:
    view: str
    corner: str
    op: str
    files: tuple[ArtifactRecord, ...] = ()

    def __post_init__(self) -> None:
        if self.op not in OPS:
            raise ValueError(f"invalid slot op: {self.op!r}")
        if self.op == OP_REMOVE and self.files:
            raise ValueError("remove change must have empty files")
        if self.op in (OP_ADD, OP_REPLACE, OP_METADATA_ONLY) and not self.files:
            raise ValueError(f"{self.op} change requires at least one file")

    def to_dict(self) -> dict[str, Any]:
        return {
            "view": self.view,
            "corner": self.corner,
            "op": self.op,
            "files": [f.to_dict() for f in self.files],
        }

    def hash_dict(self) -> dict[str, Any]:
        return {
            "view": self.view,
            "corner": self.corner,
            "op": self.op,
            "files": [f.hash_dict() for f in self.files],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SlotChange":
        return cls(
            view=d["view"],
            corner=d["corner"],
            op=d["op"],
            files=tuple(ArtifactRecord.from_dict(x) for x in d.get("files", [])),
        )


def compute_revision_id(
    instance: str,
    parent_revision_id: Optional[str],
    maturity: str,
    changes: list[SlotChange] | tuple[SlotChange, ...],
) -> str:
    payload = {
        "instance": instance,
        "parent_revision_id": parent_revision_id,
        "maturity": maturity,
        "changes": [c.hash_dict() for c in changes],
    }
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return digest[:12]


@dataclass(frozen=True)
class InstanceRevision:
    instance: str
    revision_id: str
    parent_revision_id: Optional[str]
    maturity: str
    release_id: str
    created_at: str
    changes: tuple[SlotChange, ...]

    def __post_init__(self) -> None:
        if self.maturity not in MATURITIES:
            raise ValueError(f"invalid maturity: {self.maturity!r}")
        if not REVISION_ID_RE.match(self.revision_id):
            raise ValueError(f"invalid revision_id: {self.revision_id!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "sramver.revision.v2",
            "instance": self.instance,
            "revision_id": self.revision_id,
            "parent_revision_id": self.parent_revision_id,
            "maturity": self.maturity,
            "release_id": self.release_id,
            "created_at": self.created_at,
            "changes": [c.to_dict() for c in self.changes],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "InstanceRevision":
        if d.get("schema") != "sramver.revision.v2":
            raise ValueError(f"unsupported revision schema: {d.get('schema')!r}")
        return cls(
            instance=d["instance"],
            revision_id=d["revision_id"],
            parent_revision_id=d.get("parent_revision_id"),
            maturity=d["maturity"],
            release_id=d["release_id"],
            created_at=d["created_at"],
            changes=tuple(SlotChange.from_dict(x) for x in d.get("changes", [])),
        )

    def verify_id(self) -> None:
        expected = compute_revision_id(
            self.instance, self.parent_revision_id, self.maturity, self.changes
        )
        if expected != self.revision_id:
            raise ValueError(
                f"revision_id mismatch: stored={self.revision_id} recomputed={expected}"
            )


@dataclass(frozen=True)
class ChangedEntry:
    instance: str
    revision_id: str
    previous_revision_id: Optional[str]
    maturity: str
    slot_changes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "instance": self.instance,
            "revision_id": self.revision_id,
            "previous_revision_id": self.previous_revision_id,
            "maturity": self.maturity,
            "slot_changes": list(self.slot_changes),
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ChangedEntry":
        return cls(
            instance=d["instance"],
            revision_id=d["revision_id"],
            previous_revision_id=d.get("previous_revision_id"),
            maturity=d["maturity"],
            slot_changes=tuple(d.get("slot_changes", [])),
        )


@dataclass(frozen=True)
class ReleaseDescriptor:
    release_id: str
    created_at: str
    author: str
    description: str
    gate: dict[str, Any]
    instances: dict[str, str]
    changed: tuple[ChangedEntry, ...]

    def __post_init__(self) -> None:
        if not RELEASE_ID_RE.match(self.release_id):
            raise ValueError(f"invalid release_id: {self.release_id!r}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": "sramver.release.v2",
            "release_id": self.release_id,
            "created_at": self.created_at,
            "author": self.author,
            "description": self.description,
            "gate": self.gate,
            "instances": dict(self.instances),
            "changed": [c.to_dict() for c in self.changed],
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "ReleaseDescriptor":
        if d.get("schema") != "sramver.release.v2":
            raise ValueError(f"unsupported release schema: {d.get('schema')!r}")
        return cls(
            release_id=d["release_id"],
            created_at=d["created_at"],
            author=d["author"],
            description=d.get("description", ""),
            gate=d.get("gate", {}),
            instances=dict(d.get("instances", {})),
            changed=tuple(ChangedEntry.from_dict(x) for x in d.get("changed", [])),
        )
