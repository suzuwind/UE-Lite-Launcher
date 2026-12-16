"""Persistent configuration management for UE Light Launcher."""

from __future__ import annotations

import json
import os
import string
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List


def get_app_dir() -> Path:
    """Return directory containing the executable (when frozen) or source script."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


DEFAULT_CONFIG_PATH = get_app_dir() / "config.json"


def discover_default_scan_roots() -> List[str]:
    """Return sensible existing directories across local drives to scan by default."""
    candidates: List[str] = []
    seen_norm: set[str] = set()
    common_subpaths = [
        "ue",
        "UE",
        "Unreal",
        "UnrealProjects",
        "Unreal Projects",
        "Projects",
        "Program Files\\Epic Games",
    ]

    def _add_if_dir(path_str: str) -> None:
        if not os.path.isdir(path_str):
            return
        norm = os.path.normpath(path_str)
        key = os.path.normcase(norm)
        if key not in seen_norm:
            seen_norm.add(key)
            candidates.append(norm)

    for letter in string.ascii_uppercase:
        drive = f"{letter}:\\"
        if not os.path.exists(drive):
            continue
        for sub in common_subpaths:
            _add_if_dir(os.path.join(drive, sub))

    home = Path.home()
    for user_sub in (
        home / "Documents" / "Unreal Projects",
        home / "Desktop",
        home / "Documents",
        home / "Downloads",
        home / "OneDrive" / "Desktop",
        home / "OneDrive" / "Documents",
    ):
        _add_if_dir(str(user_sub))

    return candidates


@dataclass(slots=True)
class LauncherConfig:
    """User preferences, scan roots, and per-project overrides."""

    scan_roots: List[str] = field(default_factory=discover_default_scan_roots)
    manual_engine_paths: List[str] = field(default_factory=list)
    manual_project_paths: List[str] = field(default_factory=list)

    # Window & mouse defaults
    window_mode: str = "windowed"  # "windowed" | "borderless" | "fullscreen"
    resolution: str = "1280x720"
    custom_width: int = 1280
    custom_height: int = 720
    monitor_index: int = 0
    mouse_free: bool = True  # Launch without capturing mouse; click viewport to capture+lock inside window
    mouse_release_key: str = "F8"  # Custom hotkey to release/summon mouse out of UE window
    extra_args: str = ""

    # View & engine matching preferences
    auto_scan_drives: bool = True
    group_by_version: bool = True
    version_axis: str = "original"  # "original" | "adapted"
    adaptation_policy: str = "smart_compatible"  # "smart_compatible" | "latest_first" | "exact_only"
    preview_mode: str = "fast_no_engine"  # "fast_no_engine" | "engine_game"
    minimize_on_launch: bool = False
    sidebar_filter: str = "all"  # "all" | "recent"

    # Launch optimization & versioned shared DDC
    memory_protection: bool = True
    shared_ddc_dir: str = ""

    # Per-project overrides: normalized uproject path -> engine root path
    project_engine_overrides: Dict[str, str] = field(default_factory=dict)
    recent_projects: List[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "LauncherConfig":
        defaults = cls()
        known = {f: data[f] for f in cls.__dataclass_fields__ if f in data}
        merged = asdict(defaults)
        merged.update(known)
        return cls(**merged)


def load_config(path: Path = DEFAULT_CONFIG_PATH) -> LauncherConfig:
    """Load launcher config from JSON, returning defaults if missing or invalid."""
    if not path.exists():
        cfg = LauncherConfig()
        save_config(cfg, path)
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            cfg = LauncherConfig.from_dict(raw)
            # If config was copied from another machine and none of its scan_roots exist here, refresh defaults
            if cfg.scan_roots and not any(os.path.isdir(r) for r in cfg.scan_roots):
                cfg.scan_roots = discover_default_scan_roots()
            return cfg
    except (OSError, json.JSONDecodeError):
        pass
    return LauncherConfig()


def save_config(cfg: LauncherConfig, path: Path = DEFAULT_CONFIG_PATH) -> None:
    """Persist launcher config atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    os.replace(tmp_path, path)
