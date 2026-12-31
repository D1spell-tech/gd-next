"""Command-line interface for GD Next."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from .application import analyze_save
from .audit import build_catalog_audit
from .feedback import (
    FeedbackError,
    delete_feedback,
    get_feedback,
    list_feedback,
    load_feedback_map,
    merge_feedback_into_profile,
    set_feedback,
)
from .catalog import CatalogError, load_main_tiers, sync_catalog
from .gddl import (
    GDDLClient,
    GDDLError,
    load_gddl_catalog,
    load_gddl_discovery_ids,
    sync_gddl_catalog,
    sync_gddl_discovery_catalog,
)
from .recommend import build_recommendations, get_current_tier_index, get_progression_priority_ids
from .skill import build_skill_profile, build_skill_recommendations
from .telemetry import (
    TelemetryError,
    import_practice_coach_export,
    load_telemetry_map,
    merge_telemetry_into_profile,
    build_telemetry_consistency,
    build_telemetry_training_goals,
    summarize_telemetry,
)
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

        if args.discovery_limit < 1:
            print("ERROR: --discovery-limit must be a positive integer.", file=sys.stderr)
            return 2
        if args.refresh_discovery and not args.include_discovery:
            print("ERROR: --refresh-discovery requires --include-discovery.", file=sys.stderr)
            return 2

        completed_ids: list[int] = []
        priority_ids: list[int] = []
        discovery_ids: list[int] = []
        api_client = GDDLClient()
        if args.include_completed:
            save_path = Path(args.save).expanduser() if args.save else default_save_path()
            player_profile = extract_profile(load_save(save_path))
            manual_feedback = load_feedback_map(_feedback_database(data_dir))
            player_profile = merge_feedback_into_profile(player_profile, manual_feedback)
            telemetry = load_telemetry_map(_telemetry_database(data_dir))
            player_profile = merge_telemetry_into_profile(player_profile, telemetry)
            completed_ids = player_profile["online_completed_ids"]
            current_index = get_current_tier_index(player_profile, tiers)
            priority_ids = get_progression_priority_ids(player_profile, tiers, lookahead=2)
            priority_tiers = [
                tier["name"]
                for tier in tiers[current_index : min(len(tiers), current_index + 3)]
            ]
            print(
                f"Using {len(completed_ids)} completed online level IDs from the save, feedback and telemetry "
                f"({save_path}). Individual IDs are sent to GDDL for metadata lookups; neither local file is uploaded.",
                flush=True,
            )
            print(
                "Prioritizing current tier and next two tiers: " + " -> ".join(priority_tiers),
                flush=True,
            )

        if args.include_discovery:
            discovery_result = sync_gddl_discovery_catalog(
                data_dir / "gddl-discovery.json",
                max_candidates=args.discovery_limit,
                client=api_client,
                force=args.refresh_discovery,
                progress=lambda page, item_count, added: print(
                    f"Discovery page {page + 1}: {item_count} results, {added} new candidate IDs.",
                    flush=True,
                ),
            )
            discovery_ids = discovery_result["candidate_ids"]
            print(
                f"GDDL discovery pool: {len(discovery_ids)} candidate IDs "
                f"({discovery_result['new_candidates']} added this run; "
                f"remote results: {discovery_result['remote_total']}).",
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
            discovery_level_ids=discovery_ids,
            client=api_client,
            progress=lambda current, total, level_id: print(
                f"[{current}/{total}] Fetching GDDL data for level {level_id}...",
                flush=True,
            ),
        )
    except (CatalogError, GDDLError, SaveFileError, FeedbackError, TelemetryError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    print("GDDL catalog synchronized:")
    print(f"  API:                 {result['api_version']}")
    print(f"  GDDP level IDs:      {result['gddp_level_ids']}")
    print(f"  Completed IDs:       {result['completed_level_ids']}")
    print(f"  Extra completed IDs: {result['additional_completed_level_ids']}")
    print(f"  Priority tier IDs:   {result['priority_level_ids']}")
    print(f"  Extra priority IDs:  {result['additional_priority_level_ids']}")
    print(f"  Discovery IDs:       {result['discovery_level_ids']}")
    print(f"  Extra discovery IDs: {result['additional_discovery_level_ids']}")
    print(f"  Total targets:       {result['total_target_level_ids']}")
    print(f"  Updated this run:    {result['updated_this_run']}")
    print(f"  Cached levels:       {result['cached_levels']}")
    print(f"  Not found on GDDL:   {result['not_found']}")
    print(f"  Remaining stale:     {result['remaining_stale']}")
    print(f"  Complete:            {'yes' if result['complete'] else 'no (run again to continue)'}")
    print(f"  Cache:               {data_dir / 'gddl-levels.json'}")
    return 0


def _feedback_database(data_dir: Path) -> Path:
    return data_dir / "feedback.sqlite3"


def _telemetry_database(data_dir: Path) -> Path:
    return data_dir / "telemetry.sqlite3"


def command_telemetry_import(args: argparse.Namespace) -> int:
    try:
        result = import_practice_coach_export(
            args.file,
            _telemetry_database(Path(args.data_dir)),
        )
    except TelemetryError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print("Local practice telemetry imported:")
    print(f"  Source:              {result['source']} v{result['schema_version']}")
    print(f"  Levels:              {result['levels_seen']}")
    print(f"  Attempt records:     {result['attempts_seen']}")
    print(f"  New attempts:        {result['attempts_added']}")
    print(f"  Already present:     {result['attempts_already_present']}")
    print(f"  Already imported:    {'yes' if result['already_imported'] else 'no'}")
    print(f"  Local database:      {_telemetry_database(Path(args.data_dir))}")
    print("  Source export was read only; no data was uploaded.")
    return 0


def command_telemetry_summary(args: argparse.Namespace) -> int:
    try:
        telemetry = load_telemetry_map(_telemetry_database(Path(args.data_dir)))
        cache_path = Path(args.data_dir) / "gddl-levels.json"
        gddl_levels = load_gddl_catalog(cache_path) if cache_path.exists() else {}
    except (TelemetryError, GDDLError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.level_id is not None:
        telemetry = {
            key: value for key, value in telemetry.items()
            if int(value.get("level_id") or 0) == args.level_id
        }
    summary = summarize_telemetry(telemetry)
    consistency = build_telemetry_consistency(telemetry)
    goals = build_telemetry_training_goals(telemetry, gddl_levels)
    ordered = sorted(
        telemetry.values(),
        key=lambda item: (item["last_played_ms"], item["total_attempts"]),
        reverse=True,
    )

    if args.json:
        _print_json({
            "summary": summary,
            "consistency": consistency,
            "training_goals": goals,
            "levels": ordered[:100],
        })
        return 0

    if not telemetry:
        print("No matching local practice telemetry found.")
        return 0

    print("GD Next — local practice telemetry")
    print("=" * 37)
    print(f"Levels:              {summary['levels']}")
    print(f"Lifetime attempts:   {summary['lifetime_attempts']}")
    print(f"Retained attempts:   {summary['recorded_attempts']}")
    print(f"Deaths recorded:     {summary['deaths']}")
    print(f"Completions:         {summary['completions']}")
    print(f"Abandoned runs:      {summary['abandons']}")
    print(f"Practice attempts:   {summary['practice_attempts']}")
    if consistency["eligible_levels"]:
        print(
            f"Repeatability:       {consistency['median_consistency_score']:.1f}/100 "
            f"median across {consistency['eligible_levels']} online levels"
        )
        print(
            f"Median reach:        {consistency['median_reach_percent']:.1f}% "
            f"across the same levels"
        )
        print(
            "Score note:          100 minus the interquartile range of the latest "
            "5-20 normal full-run reaches; not a skill score."
        )
    else:
        print(
            "Repeatability:       Not enough evidence "
            "(need at least 5 retained normal full-run outcomes on an online level)."
        )
    if goals:
        print("")
        print("Cross-level practice themes:")
        for goal in goals:
            print(
                f"  {goal['label']}: {goal['supporting_levels']} levels, "
                f"{goal['deaths']}/{goal['reaches']} hotspot reaches"
            )
            for segment in goal["segments"][:3]:
                print(
                    f"    {segment['name']} (ID {segment['level_id']}) — "
                    f"{segment['start_percent']}-{segment['end_percent']}%"
                )
            print(f"    {goal['interpretation']}")
    else:
        print("")
        print(
            "Cross-level practice themes: Not enough evidence yet "
            "(need the same dominant GDDL tag across 3 online levels with repeated hotspots)."
        )
    print("")
    for record in ordered[:25]:
        label = record["name"] or f"Level {record['level_id']}"
        print(
            f"{label} [{record['level_type']}:{record['level_id']}] — "
            f"{record['total_attempts']} attempts, {record['deaths']} retained deaths, "
            f"best {record['best_percent']:.1f}%"
        )
        for hotspot in record["normal_hotspots"][:2]:
            print(
                f"  Normal-mode repeat zone {hotspot['start_percent']}-{hotspot['end_percent']}%: "
                f"{hotspot['deaths']}/{hotspot['reached']} reaches"
            )
    return 0


def _format_feedback(record: dict[str, Any]) -> str:
    return (
        f"ID {record['level_id']} | status={record.get('status') or '—'} | "
        f"difficulty={record.get('difficulty') or '—'} | "
        f"preference={record.get('preference') or '—'} | "
        f"adjustment={record.get('adjustment', 0):+d}"
    )


def command_feedback_set(args: argparse.Namespace) -> int:
    fields: dict[str, Any] = {}
    if args.status is not None:
        fields["status"] = None if args.status == "clear" else args.status
    if args.difficulty is not None:
        fields["difficulty"] = None if args.difficulty == "clear" else args.difficulty.replace("-", "_")
    if args.preference is not None:
        fields["preference"] = None if args.preference == "clear" else args.preference
    if args.adjustment is not None:
        fields["adjustment"] = args.adjustment
    if args.note is not None:
        fields["note"] = args.note or None
    if args.clear_note:
        fields["note"] = None
    if not fields:
        print("ERROR: specify at least one field to update.", file=sys.stderr)
        return 2
    try:
        record = set_feedback(_feedback_database(Path(args.data_dir)), args.level_id, fields)
    except FeedbackError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if record is None:
        print(f"Feedback for level {args.level_id} is now empty and was removed.")
    else:
        print("Feedback saved locally:")
        print(f"  {_format_feedback(record)}")
        if record.get("note"):
            print(f"  note: {record['note']}")
    return 0


def command_feedback_show(args: argparse.Namespace) -> int:
    try:
        record = get_feedback(_feedback_database(Path(args.data_dir)), args.level_id)
    except FeedbackError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.json:
        _print_json({"level_id": args.level_id, "record": record})
        return 0
    if record is None:
        print(f"No feedback stored for level {args.level_id}.")
        return 0
    print(_format_feedback(record))
    print(f"Updated: {record['updated_at']}")
    if record.get("note"):
        print(f"Note: {record['note']}")
    return 0


def command_feedback_list(args: argparse.Namespace) -> int:
    try:
        records = list_feedback(_feedback_database(Path(args.data_dir)), args.limit)
    except FeedbackError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    if args.json:
        _print_json({"count": len(records), "records": records})
        return 0
    if not records:
        print("No player feedback stored yet.")
        return 0
    print(f"Local feedback records: {len(records)}")
    for record in records:
        print(f"  {_format_feedback(record)}")
    return 0


def command_feedback_clear(args: argparse.Namespace) -> int:
    try:
        deleted = delete_feedback(_feedback_database(Path(args.data_dir)), args.level_id)
    except FeedbackError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(
        f"Feedback for level {args.level_id} removed."
        if deleted else f"No feedback existed for level {args.level_id}."
    )
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    save_path = Path(args.save).expanduser() if args.save else default_save_path()
    data_dir = Path(args.data_dir)
    try:
        result = analyze_save(save_path, data_dir, limit=args.limit)
    except (SaveFileError, CatalogError, GDDLError, FeedbackError, TelemetryError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    catalog_audit = result["catalog_audit"]
    skill_profile = result["skill_profile"]
    coverage = result["skill_catalog_coverage"]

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
    gddp_audit = catalog_audit["gddp"]
    print(
        f"GDDP cache audit:     {gddp_audit['fresh']} / {gddp_audit['total_unique']} fresh; "
        f"{gddp_audit['missing']} missing; {gddp_audit['stale']} stale"
    )
    if catalog_audit["discovery"]["sample_ids"]:
        print(
            f"GDDL discovery:       {catalog_audit['discovery']['sample_ids']} outside-GDDP candidates; "
            f"{catalog_audit['discovery']['cache']['rated']} rated"
        )
    for lane_name, lane_data in catalog_audit["lanes"].items():
        print(
            f"{lane_name.title()} pool:          {lane_data['cache']['fresh']} / "
            f"{lane_data['eligible_gddp_candidates']} fresh; "
            f"{lane_data['personalized_recommendations']} personalized"
        )
    print(
        f"Local feedback:       {result['feedback_summary']['records']} records "
        f"({result['feedback_summary']['played']} played, "
        f"{result['feedback_summary']['completed']} completed, "
        f"{result['feedback_summary']['disliked']} excluded)"
    )
    telemetry_summary = result["telemetry_summary"]
    if telemetry_summary["levels"]:
        print(
            f"Practice history:     {telemetry_summary['levels']} levels, "
            f"{telemetry_summary['lifetime_attempts']} attempts, "
            f"{telemetry_summary['deaths']} retained deaths"
        )
        consistency = result["telemetry_consistency"]
        if consistency["eligible_levels"]:
            print(
                f"Run repeatability:    {consistency['median_consistency_score']:.1f}/100 "
                f"across {consistency['eligible_levels']} online levels; "
                f"median reach {consistency['median_reach_percent']:.1f}%"
            )
        else:
            print("Run repeatability:    insufficient retained normal full-run data")
        for goal in result["telemetry_training_goals"]:
            print(
                f"Practice theme:       {goal['label']} — {goal['supporting_levels']} levels, "
                f"{goal['deaths']}/{goal['reaches']} reaches"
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
    print("  Save and feedback data remain local; only public level metadata is downloaded.")
    return 0


def command_gui(args: argparse.Namespace) -> int:
    """Launch the native Rust desktop application."""
    executable_name = "gd-next-ui.exe" if os.name == "nt" else "gd-next-ui"
    executable = shutil.which(executable_name)
    if executable is None:
        cli_dir = Path(sys.argv[0]).expanduser().resolve().parent
        sibling = cli_dir / executable_name
        if sibling.is_file():
            executable = str(sibling)
    if executable is None:
        print(
            "The Rust desktop application was not found. Download the matching "
            "Windows/Linux bundle from https://github.com/D1spell-tech/gd-next/releases/tag/v0.7.0 "
            "or put gd-next-ui next to the gdnext command.",
            file=sys.stderr,
        )
        return 2

    command = [executable, "--data-dir", str(args.data_dir), "--limit", str(args.limit)]
    if args.save:
        command.extend(["--save", str(Path(args.save).expanduser())])
    try:
        return subprocess.run(command, check=False).returncode
    except OSError as exc:
        print(f"Could not launch the Rust desktop application: {exc}", file=sys.stderr)
        return 2


def command_verify_cache(args: argparse.Namespace) -> int:
    save_path = Path(args.save).expanduser() if args.save else default_save_path()
    data_dir = Path(args.data_dir)
    try:
        profile = extract_profile(load_save(save_path))
        feedback = load_feedback_map(_feedback_database(data_dir))
        profile = merge_feedback_into_profile(profile, feedback)
        telemetry = load_telemetry_map(_telemetry_database(data_dir))
        profile = merge_telemetry_into_profile(profile, telemetry)
        tiers = load_main_tiers(data_dir / "main-list.json")
        gddl_path = data_dir / "gddl-levels.json"
        gddl_levels = load_gddl_catalog(gddl_path) if gddl_path.exists() else {}
        discovery_ids = load_gddl_discovery_ids(data_dir / "gddl-discovery.json")
        skill_profile = build_skill_profile(profile, gddl_levels) if gddl_levels else None
        recommendations = (
            build_skill_recommendations(
                profile, tiers, gddl_levels, skill_profile,
                discovery_level_ids=discovery_ids, feedback=feedback,
            )
            if skill_profile and skill_profile.get("personalization_ready")
            else {"comfort": [], "stretch": [], "reach": []}
        )
        audit = build_catalog_audit(
            profile,
            tiers,
            gddl_levels,
            discovery_level_ids=discovery_ids,
            personalized_recommendations=recommendations,
            max_age_days=args.max_age_days,
        )
    except (SaveFileError, CatalogError, GDDLError, FeedbackError, TelemetryError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        _print_json(audit)
        return 0

    gddp = audit["gddp"]
    status = "COMPLETE" if gddp["cache_complete"] else "INCOMPLETE"
    print("GD Next — catalog cache verification")
    print("=" * 39)
    print(f"GDDP unique IDs:       {gddp['total_unique']}")
    print(f"Fresh cache records:   {gddp['fresh']} / {gddp['total_unique']}")
    print(f"Rated records:         {gddp['rated']}")
    print(f"Records with tags:     {gddp['tagged']}")
    print(f"Missing records:       {gddp['missing']}")
    print(f"Stale records:         {gddp['stale']}")
    print(f"Explicit GDDL 404s:    {gddp['not_found']}")
    print(f"Full GDDP cache:       {status}")
    for lane, data in audit["lanes"].items():
        lane_cache = data["cache"]
        print(
            f"{lane.upper()} ({data['tier'] or 'no GDDP tier'}): "
            f"{lane_cache['fresh']}/{data['eligible_gddp_candidates']} fresh, "
            f"{lane_cache['rated']} rated, {lane_cache['tagged']} tagged; "
            f"{data['personalized_recommendations']} ranked "
            f"({data['discovery_recommendations']} from discovery)"
        )
    discovery = audit["discovery"]
    if discovery["sample_ids"]:
        print(
            f"GDDL discovery pool:   {discovery['sample_ids']} IDs; "
            f"{discovery['cache']['fresh']} fresh, "
            f"{discovery['cache']['rated']} rated, "
            f"{discovery['cache']['tagged']} tagged"
        )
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
    gddl_parser.add_argument(
        "--include-discovery",
        action="store_true",
        help="Add a bounded sample of popular, rated GDDL levels outside the GDDP catalog.",
    )
    gddl_parser.add_argument(
        "--discovery-limit",
        type=int,
        default=250,
        help="Maximum number of public GDDL discovery IDs to collect (default: 250).",
    )
    gddl_parser.add_argument(
        "--refresh-discovery",
        action="store_true",
        help="Restart the public GDDL discovery search from its first page.",
    )
    gddl_parser.set_defaults(func=command_sync_gddl)

    verify_parser = subparsers.add_parser(
        "verify-cache", help="Audit unique GDDP cache completeness and recommendation-lane coverage."
    )
    verify_parser.add_argument("save", nargs="?", help="Path to CCGameManager.dat; auto-detected on Windows if omitted.")
    verify_parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    verify_parser.add_argument("--max-age-days", type=int, default=14)
    verify_parser.add_argument("--json", action="store_true", help="Print machine-readable audit JSON.")
    verify_parser.set_defaults(func=command_verify_cache)

    analyze_parser = subparsers.add_parser("analyze", help="Analyze CCGameManager.dat.")
    analyze_parser.add_argument("save", nargs="?", help="Path to CCGameManager.dat; auto-detected on Windows if omitted.")
    analyze_parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    analyze_parser.add_argument("--limit", type=int, default=5, choices=range(1, 21), metavar="1..20")
    analyze_parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    analyze_parser.set_defaults(func=command_analyze)

    gui_parser = subparsers.add_parser("gui", help="Open the optional desktop interface.")
    gui_parser.add_argument("save", nargs="?", help="Path to CCGameManager.dat; auto-detected if omitted.")
    gui_parser.add_argument("--data-dir", type=Path, default=_default_data_dir())
    gui_parser.add_argument("--limit", type=int, default=5, choices=range(1, 21), metavar="1..20")
    gui_parser.set_defaults(func=command_gui)

    telemetry_parser = subparsers.add_parser(
        "telemetry", help="Import and inspect local Geode / Practice Coach attempt history."
    )
    telemetry_actions = telemetry_parser.add_subparsers(dest="telemetry_action", required=True)
    telemetry_import = telemetry_actions.add_parser(
        "import", help="Import a Practice Coach v1 saved.json export into the local archive."
    )
    telemetry_import.add_argument("file", type=Path, help="Local Practice Coach saved.json export.")
    telemetry_import.add_argument("--data-dir", type=Path, default=_default_data_dir())
    telemetry_import.set_defaults(func=command_telemetry_import)

    telemetry_summary = telemetry_actions.add_parser(
        "summary", help="Show local attempt totals and death hotspots."
    )
    telemetry_summary.add_argument("--level-id", type=int, help="Filter to one numeric level ID.")
    telemetry_summary.add_argument("--data-dir", type=Path, default=_default_data_dir())
    telemetry_summary.add_argument("--json", action="store_true", help="Print structured telemetry JSON for desktop clients.")
    telemetry_summary.set_defaults(func=command_telemetry_summary)

    feedback_parser = subparsers.add_parser(
        "feedback", help="Store and manage local per-level player feedback."
    )
    feedback_actions = feedback_parser.add_subparsers(dest="feedback_action", required=True)

    feedback_set = feedback_actions.add_parser("set", help="Add or update one level's feedback.")
    feedback_set.add_argument("level_id", type=int)
    feedback_set.add_argument("--data-dir", type=Path, default=_default_data_dir())
    feedback_set.add_argument("--status", choices=("played", "completed", "clear"))
    feedback_set.add_argument("--difficulty", choices=("too-easy", "about-right", "too-hard", "clear"))
    feedback_set.add_argument("--preference", choices=("liked", "disliked", "clear"))
    feedback_set.add_argument("--adjustment", type=int, choices=range(-25, 26), metavar="-25..25")
    feedback_set.add_argument("--note", help="Optional private note, up to 500 characters.")
    feedback_set.add_argument("--clear-note", action="store_true", help="Remove the stored note.")
    feedback_set.set_defaults(func=command_feedback_set)

    feedback_show = feedback_actions.add_parser("show", help="Show feedback for one level.")
    feedback_show.add_argument("level_id", type=int)
    feedback_show.add_argument("--data-dir", type=Path, default=_default_data_dir())
    feedback_show.add_argument("--json", action="store_true", help="Print the feedback record as JSON.")
    feedback_show.set_defaults(func=command_feedback_show)

    feedback_list = feedback_actions.add_parser("list", help="List recent feedback records.")
    feedback_list.add_argument("--data-dir", type=Path, default=_default_data_dir())
    feedback_list.add_argument("--limit", type=int, default=50)
    feedback_list.add_argument("--json", action="store_true", help="Print feedback records as JSON.")
    feedback_list.set_defaults(func=command_feedback_list)

    feedback_clear = feedback_actions.add_parser("clear", help="Delete all feedback for one level.")
    feedback_clear.add_argument("level_id", type=int)
    feedback_clear.add_argument("--data-dir", type=Path, default=_default_data_dir())
    feedback_clear.set_defaults(func=command_feedback_clear)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
