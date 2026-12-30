"""Command-line interface for GD Next."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .catalog import CatalogError, load_main_tiers, sync_catalog
from .recommend import build_recommendations
from .savefile import SaveFileError, default_save_path, extract_profile, load_save


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _default_data_dir() -> Path:
    return Path("data")


def command_sync(args: argparse.Namespace) -> int:
    try:
        result = sync_catalog(args.data_dir)
    except CatalogError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print("GDDP catalog synchronized:")
    print(f"  Source: {result['source']}")
    print(f"  Time:   {result['synced_at']}")
    for name, size in result["files"].items():
        print(f"  {name}: {size:,} bytes")
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    save_path = Path(args.save).expanduser() if args.save else default_save_path()
    try:
        save = load_save(save_path)
        profile = extract_profile(save)
        tiers = load_main_tiers(Path(args.data_dir) / "main-list.json")
        result = build_recommendations(profile, tiers, limit=args.limit)
    except (SaveFileError, CatalogError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        _print_json(result)
        return 0

    print("GD Next — local profile analysis")
    print("=" * 36)
    print(f"Save:                 {save_path}")
    print(f"Player:               {result['player_name'] or '(not found in save)'}")
    print(f"Completed online:     {result['completed_online_count']}")
    print(
        f"Current GDDP tier:    {result['current_tier']} "
        f"({result['current_tier_completed']}/{result['current_tier_requirement']})"
    )

    groups = [
        ("FINISH FIRST", "finish_first"),
        ("COMFORT", "comfort"),
        ("STRETCH", "stretch"),
        ("REACH", "reach"),
    ]
    for title, key in groups:
        print(f"\n{title}")
        items = result["recommendations"][key]
        if not items:
            print("  No candidates in this category.")
            continue
        for item in items:
            suffix = f" — {item['best_progress']}% best" if item["best_progress"] else ""
            print(f"  ID {item['level_id']} | {item['tier']}{suffix}")
            print(f"    {item['reason']}")

    print("\nMethod note:")
    print(f"  {result['method']}")
    print("  Names and skill tags will be enriched from GDDL in a later milestone.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gdnext",
        description="Analyze a Geometry Dash Windows save locally and suggest progression levels.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    sync_parser = subparsers.add_parser("sync-catalog", help="Download the public GDDP catalog.")
    sync_parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    sync_parser.set_defaults(func=command_sync)

    analyze_parser = subparsers.add_parser("analyze", help="Analyze CCGameManager.dat.")
    analyze_parser.add_argument("save", nargs="?", help="Path to CCGameManager.dat; auto-detected on Windows if omitted.")
    analyze_parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    analyze_parser.add_argument("--limit", type=int, default=5, choices=range(1, 21), metavar="1..20")
    analyze_parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    analyze_parser.set_defaults(func=command_analyze)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
