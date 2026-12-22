"""Header parsing, canonical hashing, and git textconv for sramver v2."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .models import HeaderInfo

MAX_HEADER_LINES = 50
MAX_HEADER_BYTES = 8192

HEADER_FIELD_MAP = {
    "create by": "create_by",
    "date": "date",
    "tool name": "tool_name",
    "version": "version",
    "build date": "build_date",
    "tag": "tag",
}
COMMENT_PREFIX_RE = re.compile(r"^\s*(?://|#|\*+|/\*+)\s?")
RULE_LINE_RE = re.compile(r"^\s*(?:(?://|#|\*|/\*)\s*)?={10,}\s*(?:\*/)?\s*$")
KV_RE = re.compile(
    r"^\s*(?:(?://|#|\*|/\*)\s*)?([A-Za-z][A-Za-z ]*?)\s*:\s*(.*?)\s*(?:\*/)?\s*$"
)
LIB_DATE_NOISE_RE = re.compile(r"^\s*date\s*:\s*.*?;\s*$", re.IGNORECASE)
LIB_COMMENT_NOISE_RE = re.compile(r"^\s*/\*.*?\*/\s*$")
LIB_NOISE_RES = (LIB_DATE_NOISE_RE, LIB_COMMENT_NOISE_RE)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class ParsedHeader:
    info: HeaderInfo
    body_start: int
    style: Optional[str] = None
    warnings: list[str] = field(default_factory=list)


@dataclass
class FileAnalysis:
    raw_sha256: str
    canonical_sha256: str
    size_bytes: int
    header: HeaderInfo
    warnings: list[str] = field(default_factory=list)


def parse_header_text(
    text: str,
    max_lines: int = MAX_HEADER_LINES,
    max_bytes: int = MAX_HEADER_BYTES,
) -> ParsedHeader:
    if text.startswith("\ufeff"):
        text = text[1:]
    snippet = text[:max_bytes]
    lines = snippet.splitlines(keepends=True)[:max_lines]
    values: dict[str, Optional[str]] = {}
    rules = 0
    header_started = False
    last_header_idx = -1
    style: Optional[str] = None
    for idx, raw_line in enumerate(lines):
        line = raw_line.rstrip("\r\n")
        stripped = line.strip()
        if not stripped:
            continue
        if not header_started:
            if stripped.startswith("/*"):
                style = "block_comment"
            elif stripped.startswith("//"):
                style = "line_comment"
            elif stripped.startswith("#"):
                style = "hash"
            elif stripped.startswith("*"):
                style = "star"
            else:
                break
            header_started = True
        if stripped in ("/*", "*/"):
            if stripped == "*/":
                last_header_idx = idx
                break
            continue
        if RULE_LINE_RE.match(line):
            rules += 1
            last_header_idx = idx
            if rules >= 3 and values:
                break
            continue
        match = KV_RE.match(line)
        if match:
            key = match.group(1).strip().lower()
            if key in HEADER_FIELD_MAP:
                value = match.group(2).strip()
                values[HEADER_FIELD_MAP[key]] = value or None
                last_header_idx = idx
                continue
        if COMMENT_PREFIX_RE.match(line):
            last_header_idx = idx
            continue
        break
    if not values:
        return ParsedHeader(
            info=HeaderInfo(parsed=False),
            body_start=0,
            style=style,
            warnings=["header_missing"],
        )
    missing = [attr for attr in HEADER_FIELD_MAP.values() if values.get(attr) is None]
    warnings = [f"missing_header_fields:{','.join(missing)}"] if missing else []
    body_start = last_header_idx + 1 if last_header_idx >= 0 else 0
    while body_start < len(lines) and not lines[body_start].strip():
        body_start += 1
    info = HeaderInfo(
        create_by=values.get("create_by"),
        date=values.get("date"),
        tool_name=values.get("tool_name"),
        version=values.get("version"),
        build_date=values.get("build_date"),
        tag=values.get("tag"),
        parsed=True,
    )
    return ParsedHeader(info=info, body_start=body_start, style=style, warnings=warnings)


def _strip_lib_noise(lines: list[str]) -> list[str]:
    kept: list[str] = []
    depth = 0
    for line in lines:
        top_level = depth <= 1
        if not (top_level and any(p.match(line) for p in LIB_NOISE_RES)):
            kept.append(line)
        depth += line.count("{") - line.count("}")
        if depth < 0:
            depth = 0
    return kept


def strip_header_text(text: str, ext: str = "") -> str:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    if normalized.startswith("\ufeff"):
        normalized = normalized[1:]
    parsed = parse_header_text(normalized)
    lines = normalized.splitlines(keepends=True)
    body = lines[parsed.body_start:] if parsed.info.parsed else lines
    if ext.lower() == ".lib":
        body = _strip_lib_noise(body)
    return "".join(body)


def analyze_file(
    path: Path | str,
    ext: Optional[str] = None,
    is_binary: bool = False,
) -> FileAnalysis:
    p = Path(path)
    data = p.read_bytes()
    suffix = ext if ext is not None else p.suffix
    raw_sha = sha256_bytes(data)
    size = len(data)
    if is_binary:
        return FileAnalysis(raw_sha, raw_sha, size, HeaderInfo(parsed=False), [])
    text = data.decode("utf-8", errors="replace")
    parsed = parse_header_text(text)
    canonical = strip_header_text(text, suffix)
    canonical_sha = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return FileAnalysis(raw_sha, canonical_sha, size, parsed.info, parsed.warnings)


def textconv_file(path: Path | str) -> str:
    p = Path(path)
    text = p.read_text(encoding="utf-8", errors="replace")
    return strip_header_text(text, p.suffix)
