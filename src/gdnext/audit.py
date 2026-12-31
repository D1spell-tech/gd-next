"""Catalog and recommendation coverage diagnostics."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone
from typing import Any


def _has_rating(record: dict[str, Any]) -> bool:
    value = record.get("rating")
    if value is None:
        value = record.get("default_rating")
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def _has_tags(record: dict[str, Any]) -> bool:
    tags = record.get("tags")
    if not isinstance(tags, dict):
        return False
    for value in tags.values():
        try:
            weight = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(weight) and weight > 0:
            return True
    return False


def _coverage(level_ids: list[int], levels: dict[str, dict[str, Any]], cutoff: datetime) -> dict[str, Any]:
    unique_ids = list(dict.fromkeys(int(value) for value in level_ids if int(value) > 0))
    cached = fresh = available = not_found = rated = tagged = 0
    missing_ids: list[int] = []
    stale_ids: list[int] = []

    for level_id in unique_ids:
        record = levels.get(str(level_id))
        if not isinstance(record, dict):
            missing_ids.append(level_id)
            continue
        cached += 1
        stamp = record.get("synced_at")
        try:
            synced_at = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            if synced_at.tzinfo is None:
                synced_at = synced_at.replace(tzinfo=timezone.utc)
            is_fresh = synced_at >= cutoff
        except (TypeError, ValueError, OverflowError):
            is_fresh = False
        if is_fresh:
            fresh += 1
        else:
            stale_ids.append(level_id)

        if record.get("available", True):
            available += 1
            if _has_rating(record):
                rated += 1
            if _has_tags(record):
                tagged += 1
        else:
            not_found += 1

    return {
        "total_unique": len(unique_ids),
        "cached": cached,
        "fresh": fresh,
        "missing": len(missing_ids),
        "stale": len(stale_ids),
        "available": available,
        "not_found": not_found,
        "rated": rated,
        "tagged": tagged,
        "missing_ids": missing_ids,
        "stale_ids": stale_ids,
        "cache_complete": not missing_ids and not stale_ids,
    }


def build_catalog_audit(
    profile: dict[str, Any],
    tiers: list[dict[str, Any]],
    gddl_levels: dict[str, dict[str, Any]],
    *,
    discovery_level_ids: list[int] | None = None,
    personalized_recommendations: dict[str, list[dict[str, Any]]] | None = None,
    max_age_days: int = 14,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Summarize unique GDDP cache completeness and all recommendation lanes."""
    current_time = now or datetime.now(timezone.utc)
    cutoff = current_time - timedelta(days=max(0, max_age_days))

    gddp_ids = list(dict.fromkeys(
        int(raw_id)
        for tier in tiers
        for raw_id in tier.get("level_ids", [])
        if int(raw_id) > 0
    ))
    gddp_id_set = set(gddp_ids)
    completed = {int(value) for value in profile.get("online_completed_ids", [])}
    played = {int(value) for value in profile.get("played_online_ids", [])} | completed

    discovery_ids: list[int] = []
    discovery_seen: set[int] = set()
    for raw_id in discovery_level_ids or []:
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id > 3 and level_id not in gddp_id_set and level_id not in discovery_seen:
            discovery_ids.append(level_id)
            discovery_seen.add(level_id)

    from .recommend import get_current_tier_index

    current_index = get_current_tier_index(profile, tiers)
    lane_audit: dict[str, Any] = {}
    personal = personalized_recommendations or {}

    for lane, offset in (("comfort", 0), ("stretch", 1), ("reach", 2)):
        tier_index = current_index + offset
        tier = tiers[tier_index] if 0 <= tier_index < len(tiers) else None
        lane_ids = []
        if tier is not None:
            lane_ids = list(dict.fromkeys(
                int(raw_id)
                for raw_id in tier.get("level_ids", [])
                if int(raw_id) > 0 and int(raw_id) not in played
            ))
        lane_coverage = _coverage(lane_ids, gddl_levels, cutoff)
        recommendations = personal.get(lane, [])
        lane_audit[lane] = {
            "tier": tier.get("name") if tier else None,
            "eligible_gddp_candidates": len(lane_ids),
            "cache": lane_coverage,
            "personalized_recommendations": len(recommendations),
            "discovery_recommendations": sum(
                1 for item in recommendations if item.get("source") == "gddl_discovery"
            ),
        }

    return {
        "max_age_days": max_age_days,
        "gddp": _coverage(gddp_ids, gddl_levels, cutoff),
        "discovery": {
            "sample_ids": len(discovery_ids),
            "outside_gddp_ids": len(discovery_ids),
            "cache": _coverage(discovery_ids, gddl_levels, cutoff),
        },
        "lanes": lane_audit,
    }
