"""Project configuration schema and loader for sramver v2."""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

import yaml

from .models import MATURITIES

DEFAULT_VIEWS: dict[str, dict[str, Any]] = {
    "avm": {"extensions": [".avm"], "text": True, "corner": True},
    "nldm": {"extensions": [".lib"], "text": True, "corner": True},
    "lef": {"extensions": [".lef"], "text": True, "corner": False},
    "db": {"extensions": [".db"], "text": False, "corner": False},
    "cpf": {"extensions": [".cpf"], "text": True, "corner": False},
    "verilog": {"extensions": [".v", ".sv"], "text": True, "corner": False},
    "gds": {"extensions": [".gds"], "text": False, "corner": False},
    "cdl": {"extensions": [".sp", ".cdl"], "text": True, "corner": False},
}
DEFAULT_CORNER_PATTERNS = (
    r"^(?:ss|tt|ff|fs|sf|hh|ll|ml|hl)[a-z0-9_]*(?:_.*)?$",
)
DEFAULT_AUTO_DETECT_IGNORE_EXTENSIONS = (
    ".log",
    ".tmp",
    ".bak",
    ".swp",
    ".cksum",
    ".md5",
    ".sha256",
)
_VIEW_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class ViewSpec:
    name: str
    extensions: tuple[str, ...]
    text: bool
    corner: bool
    dir_name: Optional[str] = None
    auto_detected: bool = False

    def __post_init__(self) -> None:
        if not self.dir_name:
            object.__setattr__(self, "dir_name", self.name)


@dataclass(frozen=True)
class NamingSpec:
    instances: tuple[str, ...]
    exclude_globs: tuple[str, ...]
    corner_strip_suffixes: tuple[str, ...]
    corner_patterns: tuple[str, ...]
    auto_detect_views: bool = False
    auto_detect_ignore_extensions: tuple[str, ...] = DEFAULT_AUTO_DETECT_IGNORE_EXTENSIONS


@dataclass(frozen=True)
class GateSpec:
    required_views: tuple[str, ...]
    required_slots: dict[str, tuple[str, ...]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "required_views": list(self.required_views),
            "required_slots": {k: list(v) for k, v in self.required_slots.items()},
        }


@dataclass(frozen=True)
class ProjectSpec:
    views: dict[str, ViewSpec]
    naming: NamingSpec
    gates: dict[str, GateSpec]

    def view_for_extension(self, extension: str) -> ViewSpec | None:
        ext = extension.lower()
        for view in self.views.values():
            if ext in view.extensions:
                return view
        return None

    def dir_names(self) -> set[str]:
        names: set[str] = set()
        for view in self.views.values():
            names.add(view.name)
            if view.dir_name:
                names.add(view.dir_name)
        return names

    def dir_name_for_view(self, view_name: str) -> str:
        spec = self.views.get(view_name)
        if spec is not None and spec.dir_name:
            return spec.dir_name
        return view_name

    def with_extra_views(self, extra: dict[str, ViewSpec]) -> ProjectSpec:
        if not extra:
            return self
        merged = dict(self.views)
        merged.update(extra)
        return replace(self, views=merged)


def _string_list(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or any(not isinstance(x, str) for x in value):
        raise ConfigError(f"{field} must be a list of strings")
    return tuple(value)


def _validate_dir_name(raw: Any, view_name: str) -> Optional[str]:
    if raw is None:
        return None
    if not isinstance(raw, str) or not raw.strip():
        raise ConfigError(f"views.{view_name}.dir_name must be a non-empty string")
    cleaned = raw.strip()
    if "/" in cleaned or "\\" in cleaned or cleaned in (".", ".."):
        raise ConfigError(f"views.{view_name}.dir_name must be a single directory name: {raw!r}")
    return cleaned


def load_spec(path: Path | str) -> ProjectSpec:
    cfg_path = Path(path)
    try:
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"cannot read spec {cfg_path}: {exc}") from exc
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {cfg_path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("project spec must be a YAML mapping")
    if data.get("schema") != "sramver.project.v2":
        raise ConfigError("project spec schema must be 'sramver.project.v2'")

    raw_views = data.get("views") or {}
    if not isinstance(raw_views, dict):
        raise ConfigError("views must be a mapping")
    merged: dict[str, dict[str, Any]] = {k: dict(v) for k, v in DEFAULT_VIEWS.items()}
    for name, override in raw_views.items():
        if not isinstance(name, str) or not _VIEW_NAME_RE.match(name):
            raise ConfigError(f"invalid view name in views: {name!r}")
        if override is None:
            if name in merged:
                continue
            raise ConfigError(f"view {name} config must be a mapping")
        if not isinstance(override, dict):
            raise ConfigError(f"view {name} config must be a mapping")
        if "enabled" in override:
            if not isinstance(override["enabled"], bool):
                raise ConfigError(f"views.{name}.enabled must be a boolean")
            if not override["enabled"]:
                merged.pop(name, None)
                continue
        if name in merged:
            merged[name].update(override)
        else:
            merged[name] = {"text": True, "corner": False, **override}

    views: dict[str, ViewSpec] = {}
    seen_ext: dict[str, str] = {}
    for name, cfg in merged.items():
        exts = _string_list(cfg.get("extensions"), f"views.{name}.extensions")
        if not exts:
            raise ConfigError(f"view {name} requires at least one extension")
        normalized = tuple(e.lower() for e in exts)
        for e in normalized:
            if not e.startswith("."):
                raise ConfigError(f"extension {e!r} in view {name} must start with '.'")
            if e in seen_ext and seen_ext[e] != name:
                raise ConfigError(f"duplicate extension {e!r} in views {seen_ext[e]} and {name}")
            seen_ext[e] = name
        if not isinstance(cfg.get("text"), bool) or not isinstance(cfg.get("corner"), bool):
            raise ConfigError(f"view {name} requires boolean text and corner flags")
        raw_dir = cfg.get("dir_name") if cfg.get("dir_name") is not None else cfg.get("alias")
        dir_name = _validate_dir_name(raw_dir, name)
        views[name] = ViewSpec(
            name=name,
            extensions=normalized,
            text=cfg["text"],
            corner=cfg["corner"],
            dir_name=dir_name,
        )

    raw_naming = data.get("naming") or {}
    if not isinstance(raw_naming, dict):
        raise ConfigError("naming must be a mapping")
    instances = _string_list(raw_naming.get("instances"), "naming.instances")
    exclude_globs = _string_list(raw_naming.get("exclude_globs"), "naming.exclude_globs")
    strip_suffixes = _string_list(raw_naming.get("corner_strip_suffixes"), "naming.corner_strip_suffixes")
    patterns = _string_list(raw_naming.get("corner_patterns"), "naming.corner_patterns")
    if not patterns:
        patterns = DEFAULT_CORNER_PATTERNS
    for pattern in patterns:
        try:
            re.compile(pattern)
        except re.error as exc:
            raise ConfigError(f"invalid corner pattern {pattern!r}: {exc}") from exc
    auto_detect = raw_naming.get("auto_detect_views", False)
    if not isinstance(auto_detect, bool):
        raise ConfigError("naming.auto_detect_views must be a boolean")
    raw_ignore = raw_naming.get("auto_detect_ignore_extensions")
    if raw_ignore is None:
        ignore_exts = DEFAULT_AUTO_DETECT_IGNORE_EXTENSIONS
    else:
        parsed_ignore = _string_list(raw_ignore, "naming.auto_detect_ignore_extensions")
        ignore_exts = tuple(e.lower() for e in parsed_ignore)
        for e in ignore_exts:
            if not e.startswith("."):
                raise ConfigError(
                    f"extension {e!r} in naming.auto_detect_ignore_extensions must start with '.'"
                )
    naming = NamingSpec(
        instances=instances,
        exclude_globs=exclude_globs,
        corner_strip_suffixes=strip_suffixes,
        corner_patterns=patterns,
        auto_detect_views=auto_detect,
        auto_detect_ignore_extensions=ignore_exts,
    )

    raw_gates = data.get("gates") or {}
    if not isinstance(raw_gates, dict):
        raise ConfigError("gates must be a mapping")
    for maturity in raw_gates:
        if maturity not in MATURITIES:
            raise ConfigError(f"unknown maturity in gates: {maturity}")
    gates: dict[str, GateSpec] = {}
    for maturity in MATURITIES:
        gcfg = raw_gates.get(maturity) or {}
        if not isinstance(gcfg, dict):
            raise ConfigError(f"gate {maturity} must be a mapping")
        req_views = _string_list(gcfg.get("required_views"), f"gates.{maturity}.required_views")
        for view in req_views:
            if view not in views:
                raise ConfigError(f"unknown view in gates.{maturity}.required_views: {view}")
        raw_slots = gcfg.get("required_slots") or {}
        if not isinstance(raw_slots, dict):
            raise ConfigError(f"gates.{maturity}.required_slots must be a mapping")
        required_slots: dict[str, tuple[str, ...]] = {}
        for view, corners in raw_slots.items():
            if view not in views:
                raise ConfigError(f"unknown view in gates.{maturity}.required_slots: {view}")
            required_slots[view] = _string_list(corners, f"gates.{maturity}.required_slots.{view}")
        gates[maturity] = GateSpec(required_views=req_views, required_slots=required_slots)
    return ProjectSpec(views=views, naming=naming, gates=gates)
