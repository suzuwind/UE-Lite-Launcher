"""Entry point for UE Light Launcher."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from engine_matcher import match_engine_for_project
from launcher_config import DEFAULT_CONFIG_PATH, load_config
from ue_scanner import normalize_path, scan_engines, scan_projects


def print_scan_report(config_path: Path) -> int:
    """Print discovered UE engines, version groups, and auto-matched engines to stdout."""
    cfg = load_config(config_path)
    engines = scan_engines(
        cfg.scan_roots,
        manual_engine_paths=cfg.manual_engine_paths,
        max_depth=3,
        auto_scan_drives=cfg.auto_scan_drives,
    )
    projects = scan_projects(
        cfg.scan_roots,
        manual_project_paths=cfg.manual_project_paths,
        max_depth=4,
        engine_roots=[e.root_path for e in engines],
        auto_scan_drives=cfg.auto_scan_drives,
    )

    print(f"Scan roots: {cfg.scan_roots}")
    print(f"Discovered engines ({len(engines)}):")
    for e in engines:
        print(f"  - UE {e.version_str} | {e.root_path} | guid={e.guid or 'None'} | source={e.source}")

    print(f"\nDiscovered projects ({len(projects)}):")
    for p in projects:
        m = match_engine_for_project(
            p,
            engines,
            overrides=cfg.project_engine_overrides,
            policy=cfg.adaptation_policy,
        )
        eng_str = f"UE {m.engine.version_str} ({m.engine.root_path})" if m.engine else "NONE"
        print(
            f"  - {p.name} | group={p.original_version_group} | assoc={p.engine_association} "
            f"| match={m.badge_text} -> {eng_str} | {m.reason}"
        )
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lite Launcher (Unreal Engine)")
    parser.add_argument(
        "--scan-report",
        action="store_true",
        help="Scan local UE engines & projects and print version matching report without opening GUI.",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Optional custom config.json path.",
    )
    args = parser.parse_args(argv)

    if args.scan_report:
        return print_scan_report(args.config)

    from ui_app import run_gui

    return run_gui(config_path=args.config)


if __name__ == "__main__":
    sys.exit(main())
