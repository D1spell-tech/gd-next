"""Command-line interface for GD Next."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .catalog import CatalogError, load_main_tiers, sync_catalog
from .gddl import GDDLError, load_gddl_catalog, sync_gddl_catalog
from .recommend import build_recommendations, get_current_tier_index, get_progression_priority_ids
from .skill import build_skill_profile, build_skill_recommendations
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


def command_sync_gddl(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    try:
        tiers = load_main_tiers(data_dir / "main-list.json")
        if args.limit is not None and args.limit < 1:
            print("ERROR: --limit must be a positive integer.", file=sys.stderr)
            return 2

        completed_ids: list[int] = []
        priority_ids: list[int] = []
        if args.include_completed:
            save_path = Path(args.save).expanduser() if args.save else default_save_path()
            player_profile = extract_profile(load_save(save_path))
            completed_ids = player_profile["online_completed_ids"]
            current_index = get_current_tier_index(player_profile, tiers)
            priority_ids = get_progression_priority_ids(player_profile, tiers, lookahead=2)
            priority_tiers = [
                tier["name"]
                for tier in tiers[current_index : min(len(tiers), current_index + 3)]
            ]
            print(
                f"Using {len(completed_ids)} completed online level IDs from the local save "
                f"({save_path}). Individual IDs are sent to GDDL for metadata lookups; the save is not uploaded.",
                flush=True,
            )
            print(
                "Prioritizing current and next progression tiers: " + " -> ".join(priority_tiers),
                flush=True,
            )

        result = sync_gddl_catalog(
            tiers,
            data_dir / "gddl-levels.json",
            force=args.force,
            max_age_days=args.max_age_days,
            limit=args.limit,
            extra_level_ids=completed_ids,
            priority_level_ids=priority_ids,
            progress=lambda current, total, level_id: print(
                f"[{current}/{total}] Fetching GDDL data for level {level_id}...",
                flush=True,
            ),
        )
    except (CatalogError, GDDLError, SaveFileError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print("GDDL catalog synchronized:")
    print(f"  API:                 {result['api_version']}")
    print(f"  GDDP level IDs:      {result['gddp_level_ids']}")
    print(f"  Completed IDs:       {result['completed_level_ids']}")
    print(f"  Extra completed IDs: {result['additional_completed_level_ids']}")
    print(f"  Priority tier IDs:   {result['priority_level_ids']}")
    print(f"  Extra priority IDs:  {result['additional_priority_level_ids']}")
    print(f"  Total targets:       {result['total_target_level_ids']}")
    print(f"  Updated this run:    {result['updated_this_run']}")
    print(f"  Cached levels:       {result['cached_levels']}")
    print(f"  Not found on GDDL:   {result['not_found']}")
    print(f"  Remaining stale:     {result['remaining_stale']}")
    print(f"  Complete:            {'yes' if result['complete'] else 'no (run again to continue)'}")
    print(f"  Cache:               {data_dir / 'gddl-levels.json'}")
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    save_path = Path(args.save).expanduser() if args.save else default_save_path()
    data_dir = Path(args.data_dir)
    try:
        save = load_save(save_path)
        profile = extract_profile(save)
        tiers = load_main_tiers(data_dir / "main-list.json")
        baseline = build_recommendations(profile, tiers, limit=args.limit)

        gddl_cache_path = data_dir / "gddl-levels.json"
        gddl_levels = load_gddl_catalog(gddl_cache_path) if gddl_cache_path.exists() else {}
        skill_profile = build_skill_profile(profile, gddl_levels) if gddl_levels else None
        personalized = (
            build_skill_recommendations(profile, tiers, gddl_levels, skill_profile, limit=args.limit)
            if skill_profile else {"comfort": [], "stretch": [], "reach": []}
        )
        personalized_ready = bool(
            skill_profile
            and skill_profile.get("personalization_ready")
            and any(personalized.values())
        )
        result = dict(baseline)
        result["skill_profile"] = skill_profile
        result["skill_catalog_coverage"] = {
            "gddp_level_ids": sum(len(tier["level_ids"]) for tier in tiers),
            "cached_gddl_levels": len(gddl_levels),
            "completed_levels_with_gddl_data": skill_profile["rated_completed_levels"] if skill_profile else 0,
            "completed_levels_with_skill_tags": skill_profile["tagged_completed_levels"] if skill_profile else 0,
            "completed_online_levels": len(profile["online_completed_ids"]),
            "completed_ids_in_cache": sum(
                1 for level_id in profile["online_completed_ids"] if str(level_id) in gddl_levels
            ),
        }
        result["personalized_recommendations"] = personalized
        result["personalized"] = personalized_ready
        if personalized_ready:
            merged_recommendations = {
                "finish_first": baseline["recommendations"]["finish_first"],
            }
            lane_modes = {"finish_first": "gddp_progress"}
            for lane in ("comfort", "stretch", "reach"):
                if personalized[lane]:
                    merged_recommendations[lane] = personalized[lane]
                    lane_modes[lane] = "gddl_skill_fit"
                else:
                    merged_recommendations[lane] = baseline["recommendations"][lane]
                    lane_modes[lane] = "gddp_fallback"
            result["recommendations"] = merged_recommendations
            result["recommendation_modes"] = lane_modes
            result["method"] = (
                "Personalized GDDL skill fit where cached data is available; other lanes use the "
                "GDDP tier baseline. Skill estimates use completed-level ratings and community tag "
                "shares, with sparse observations shrunk toward the overall completed-level rating."
            )
        else:
            result["recommendation_modes"] = {key: "gddp_baseline" for key in baseline["recommendations"]}
            result["method"] = baseline["method"]
    except (SaveFileError, CatalogError, GDDLError) as exc:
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

    coverage = result["skill_catalog_coverage"]
    print(
        f"GDDL cache:           {coverage['cached_gddl_levels']} records "
        f"({coverage['gddp_level_ids']} GDDP candidates)"
    )
    print(
        f"Completed ID cache:   {coverage['completed_ids_in_cache']} / "
        f"{coverage['completed_online_levels']} online completions"
    )
    if skill_profile and skill_profile["overall_rating"] is not None:
        print(
            f"GDDL completed data:  {skill_profile['rated_completed_levels']} rated / "
            f"{skill_profile['tagged_completed_levels']} with skill tags"
        )
        print(f"Estimated GDDL rating: {skill_profile['overall_rating']:.2f}")
        print(
            f"Profile evidence:     {skill_profile['evidence_quality']} "
            f"({skill_profile['rated_completed_levels']} rated / "
            f"{skill_profile['tagged_completed_levels']} tagged completions)"
        )
        if skill_profile["personalization_ready"]:
            ranked = sorted(
                skill_profile["skills"].items(),
                key=lambda item: item[1]["relative_to_overall"],
                reverse=True,
            )
            strong = ", ".join(
                f"{details['label']} ({details['relative_to_overall']:+.1f})"
                for _, details in ranked[:3]
            )
            weak = ", ".join(
                f"{details['label']} ({details['relative_to_overall']:+.1f})"
                for _, details in ranked[-3:]
            )
            print(f"Relative strengths:   {strong}")
            print(f"Relative gaps:        {weak}")
        else:
            print("Relative skill data:  Provisional; not used for personalized ranking.")
            print("Personalized ranking: waiting for at least 8 rated and 6 tagged completions.")
    else:
        print("Skill profile:        Not enough completed-level GDDL data yet.")
        print("  Run `gdnext sync-gddl` to enrich the local GDDP catalog.")

    groups = [
        ("FINISH FIRST", "finish_first"),
        ("COMFORT", "comfort"),
        ("STRETCH", "stretch"),
        ("REACH", "reach"),
    ]
    for title, key in groups:
        print(f"\n{title}")
        items = result["recommendations"].get(key, [])
        if not items:
            print("  No candidates in this category.")
            continue
        for item in items:
            if "gddl_rating" in item:
                print(
                    f"  {item['name']} (ID {item['level_id']}) | {item['tier']} | "
                    f"GDDL {item['gddl_rating']:.1f} | match {item['confidence']}"
                )
                print(f"    {item['reason']}")
            else:
                suffix = f" — {item['best_progress']}% best" if item["best_progress"] else ""
                print(f"  ID {item['level_id']} | {item['tier']}{suffix}")
                print(f"    {item['reason']}")

    print("\nMethod note:")
    print(f"  {result['method']}")
    print("  Save data remains local; only public level metadata is downloaded.")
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

    gddl_parser = subparsers.add_parser("sync-gddl", help="Enrich GDDP levels with GDDL ratings and skill tags.")
    gddl_parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    gddl_parser.add_argument("--limit", type=int, help="Fetch at most this many missing/stale levels, then resume on the next run.")
    gddl_parser.add_argument("--max-age-days", type=int, default=14, help="Refresh cached GDDL records older than this many days.")
    gddl_parser.add_argument("--force", action="store_true", help="Refresh every cached level, ignoring cache age.")
    gddl_parser.add_argument(
        "--include-completed",
        action="store_true",
        help="Sync completed IDs and prioritize the current GDDP tier plus the next two tiers from the local save.",
    )
    gddl_parser.add_argument(
        "--save",
        help="Path to CCGameManager.dat used with --include-completed (defaults to the Windows save path).",
    )
    gddl_parser.set_defaults(func=command_sync_gddl)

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
