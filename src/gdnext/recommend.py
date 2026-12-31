"""Transparent baseline progression recommendations."""

from __future__ import annotations

from typing import Any


def get_current_tier_index(profile: dict[str, Any], tiers: list[dict[str, Any]]) -> int:
    """Return the first GDDP tier whose completion requirement is not met."""
    if not tiers:
        return -1
    completed = {int(value) for value in profile.get("online_completed_ids", [])}
    for index, tier in enumerate(tiers):
        completed_count = sum(
            1 for raw_id in tier.get("level_ids", []) if int(raw_id) in completed
        )
        if completed_count < int(tier.get("required_levels", 0)):
            return index
    return len(tiers) - 1


def get_progression_priority_ids(
    profile: dict[str, Any], tiers: list[dict[str, Any]], lookahead: int = 2
) -> list[int]:
    """Return level IDs from the current GDDP tier and the following tiers."""
    current_index = get_current_tier_index(profile, tiers)
    if current_index < 0:
        return []
    stop_index = min(len(tiers), current_index + max(0, lookahead) + 1)
    ordered_ids: list[int] = []
    seen: set[int] = set()
    for tier in tiers[current_index:stop_index]:
        for raw_id in tier.get("level_ids", []):
            level_id = int(raw_id)
            if level_id > 0 and level_id not in seen:
                ordered_ids.append(level_id)
                seen.add(level_id)
    return ordered_ids


def build_recommendations(
    profile: dict[str, Any],
    tiers: list[dict[str, Any]],
    limit: int = 5,
    feedback: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Create finish/comfort/stretch/reach suggestions from local save data.

    This baseline uses GDDP tier membership only. Personalized skill ranking
    is applied separately when a local GDDL cache and enough completion evidence exist.
    """
    completed = set(profile.get("online_completed_ids", []))
    played = set(profile.get("played_online_ids", [])) | completed
    progress = profile.get("best_progress", {})
    progress = {int(key): int(value) for key, value in progress.items()}
    feedback = feedback or {}
    disliked = {
        int(level_id)
        for level_id, record in feedback.items()
        if isinstance(record, dict) and record.get("preference") == "disliked"
    }

    def rank_adjustment(level_id: int) -> int:
        record = feedback.get(level_id, {})
        if not isinstance(record, dict):
            return 0
        try:
            manual = int(record.get("adjustment") or 0)
        except (TypeError, ValueError, OverflowError):
            manual = 0
        manual = max(-25, min(25, manual))
        return manual + (2 if record.get("preference") == "liked" else 0)

    tier_counts = [
        sum(1 for level_id in tier["level_ids"] if level_id in completed)
        for tier in tiers
    ]
    current_index = get_current_tier_index(profile, tiers)

    def level_record(level_id: int, tier: dict[str, Any], reason: str) -> dict[str, Any]:
        return {
            "level_id": level_id,
            "tier": tier["name"],
            "best_progress": progress.get(level_id, 0),
            "feedback_adjustment": rank_adjustment(level_id),
            "reason": reason,
            "game_search_hint": f"Search this Level ID in Geometry Dash: {level_id}",
        }

    finish_candidates: list[dict[str, Any]] = []
    for tier in tiers:
        for level_id in tier["level_ids"]:
            percent = progress.get(level_id, 0)
            if level_id not in completed and level_id not in disliked and 35 <= percent < 100:
                finish_candidates.append(level_record(
                    level_id, tier, "You have already made progress here; consider finishing it first."
                ))
    finish_candidates.sort(key=lambda item: (
        -item["best_progress"], -item["feedback_adjustment"], item["level_id"],
    ))

    def fresh_from_tier(index: int, reason: str) -> list[dict[str, Any]]:
        if index < 0 or index >= len(tiers):
            return []
        tier = tiers[index]
        candidates = [
            level_record(level_id, tier, reason)
            for level_id in tier["level_ids"]
            if level_id not in played
            and level_id not in disliked
            and progress.get(level_id, 0) < 35
        ]
        candidates.sort(key=lambda item: -item["feedback_adjustment"])
        return candidates[:limit]

    comfort = fresh_from_tier(current_index, "An unbeaten level from your current GDDP tier.")
    stretch = fresh_from_tier(current_index + 1, "A next-tier level to test a small increase in difficulty.")
    reach = fresh_from_tier(current_index + 2, "A longer-term challenge from two tiers above your current position.")

    return {
        "player_name": profile.get("player_name", ""),
        "completed_online_count": len(completed),
        "played_online_count": len(played),
        "current_tier": tiers[current_index]["name"],
        "current_tier_completed": tier_counts[current_index],
        "current_tier_requirement": tiers[current_index]["required_levels"],
        "tier_progress": [
            {"tier": tier["name"], "completed": tier_counts[index], "required": tier["required_levels"]}
            for index, tier in enumerate(tiers)
        ],
        "recommendations": {
            "finish_first": finish_candidates[:limit],
            "comfort": comfort,
            "stretch": stretch,
            "reach": reach,
        },
        "method": "GDDP tier baseline; GDDL skill personalization needs more cached completed-level evidence.",
    }
