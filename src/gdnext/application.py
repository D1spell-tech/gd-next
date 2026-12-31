"""Structured application service shared by the CLI and desktop UI."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .audit import build_catalog_audit
from .catalog import load_main_tiers
from .feedback import load_feedback_map, merge_feedback_into_profile
from .gddl import load_gddl_catalog, load_gddl_discovery_ids
from .recommend import build_recommendations
from .savefile import default_save_path, extract_profile, load_save
from .skill import build_skill_profile, build_skill_recommendations
from .telemetry import (
    build_telemetry_consistency,
    build_telemetry_focus,
    build_telemetry_training_goals,
    load_telemetry_map,
    merge_telemetry_into_profile,
    summarize_telemetry,
)


def build_analysis(
    raw_profile: dict[str, Any],
    tiers: list[dict[str, Any]],
    gddl_levels: dict[str, dict[str, Any]],
    *,
    discovery_ids: list[int] | None = None,
    feedback: dict[int, dict[str, Any]] | None = None,
    telemetry: dict[str, dict[str, Any]] | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Build a structured report without filesystem access or console output."""
    feedback = feedback or {}
    discovery_ids = discovery_ids or []
    telemetry = telemetry or {}
    profile = merge_feedback_into_profile(raw_profile, feedback)
    profile = merge_telemetry_into_profile(profile, telemetry)
    baseline = build_recommendations(profile, tiers, limit=limit, feedback=feedback)
    skill_profile = build_skill_profile(profile, gddl_levels) if gddl_levels else None
    personalized = (
        build_skill_recommendations(
            profile,
            tiers,
            gddl_levels,
            skill_profile,
            limit=limit,
            discovery_level_ids=discovery_ids,
            feedback=feedback,
        )
        if skill_profile
        else {"comfort": [], "stretch": [], "reach": []}
    )
    ranked_for_audit = (
        personalized
        if skill_profile and skill_profile.get("personalization_ready")
        else {"comfort": [], "stretch": [], "reach": []}
    )
    catalog_audit = build_catalog_audit(
        profile,
        tiers,
        gddl_levels,
        discovery_level_ids=discovery_ids,
        personalized_recommendations=ranked_for_audit,
    )
    personalized_ready = bool(
        skill_profile
        and skill_profile.get("personalization_ready")
        and any(personalized.values())
    )

    result = dict(baseline)
    result["skill_profile"] = skill_profile
    result["skill_catalog_coverage"] = {
        "gddp_level_ids": len({
            int(level_id) for tier in tiers for level_id in tier["level_ids"]
        }),
        "cached_gddl_levels": len(gddl_levels),
        "discovery_level_ids": len(discovery_ids),
        "completed_levels_with_gddl_data": skill_profile["rated_completed_levels"] if skill_profile else 0,
        "completed_levels_with_skill_tags": skill_profile["tagged_completed_levels"] if skill_profile else 0,
        "completed_online_levels": len(profile["online_completed_ids"]),
        "completed_ids_in_cache": sum(
            1 for level_id in profile["online_completed_ids"] if str(level_id) in gddl_levels
        ),
    }
    result["personalized_recommendations"] = personalized
    result["catalog_audit"] = catalog_audit
    result["feedback_summary"] = {
        "records": len(feedback),
        "played": sum(1 for item in feedback.values() if item.get("status") == "played"),
        "completed": sum(1 for item in feedback.values() if item.get("status") == "completed"),
        "disliked": sum(1 for item in feedback.values() if item.get("preference") == "disliked"),
        "difficulty_rated": sum(1 for item in feedback.values() if item.get("difficulty")),
    }
    result["telemetry_levels"] = telemetry
    result["telemetry_summary"] = summarize_telemetry(telemetry)
    result["telemetry_consistency"] = build_telemetry_consistency(telemetry)
    result["telemetry_focus"] = build_telemetry_focus(telemetry)
    result["telemetry_training_goals"] = build_telemetry_training_goals(
        telemetry, gddl_levels
    )
    result["personalized"] = personalized_ready

    if personalized_ready:
        merged = {"finish_first": baseline["recommendations"]["finish_first"]}
        modes = {"finish_first": "gddp_progress"}
        for lane in ("comfort", "stretch", "reach"):
            if personalized[lane]:
                merged[lane] = personalized[lane]
                modes[lane] = "gddl_skill_fit"
            else:
                merged[lane] = baseline["recommendations"][lane]
                modes[lane] = "gddp_fallback"
        result["recommendations"] = merged
        result["recommendation_modes"] = modes
        result["method"] = (
            "Personalized GDDL skill fit where cached data is available; other lanes use the "
            "GDDP tier baseline. Skill estimates use completed-level ratings and community tag "
            "shares, with sparse observations shrunk toward the overall completed-level rating."
        )
    else:
        result["recommendation_modes"] = {
            key: "gddp_baseline" for key in baseline["recommendations"]
        }
        result["method"] = baseline["method"]
    return result


def analyze_profile(
    raw_profile: dict[str, Any],
    data_dir: str | Path = "data",
    *,
    limit: int = 5,
) -> dict[str, Any]:
    """Load cached catalogs and feedback, then analyze an already-parsed save profile."""
    root = Path(data_dir)
    tiers = load_main_tiers(root / "main-list.json")
    gddl_path = root / "gddl-levels.json"
    gddl_levels = load_gddl_catalog(gddl_path) if gddl_path.exists() else {}
    discovery_ids = load_gddl_discovery_ids(root / "gddl-discovery.json")
    feedback = load_feedback_map(root / "feedback.sqlite3")
    telemetry = load_telemetry_map(root / "telemetry.sqlite3")
    result = build_analysis(
        raw_profile,
        tiers,
        gddl_levels,
        discovery_ids=discovery_ids,
        feedback=feedback,
        telemetry=telemetry,
        limit=limit,
    )
    result["data_dir"] = str(root)
    return result


def analyze_save(
    save_path: str | Path | None = None,
    data_dir: str | Path = "data",
    *,
    limit: int = 5,
) -> dict[str, Any]:
    """Read a Geometry Dash save and return a structured report for any frontend."""
    path = Path(save_path).expanduser() if save_path else default_save_path()
    profile = extract_profile(load_save(path))
    result = analyze_profile(profile, data_dir, limit=limit)
    result["save_path"] = str(path)
    return result
