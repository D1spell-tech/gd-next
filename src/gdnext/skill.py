"""Explainable skill-profile estimation and personalized GDDP recommendations."""

from __future__ import annotations

import math
from statistics import fmean
from typing import Any

from .gddl import TAG_LABELS
from .recommend import get_current_tier_index


def _usable_rating(record: dict[str, Any]) -> float | None:
    value = record.get("rating")
    if value is None:
        value = record.get("default_rating")
    try:
        rating = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not math.isfinite(rating) or rating <= 0:
        return None
    return rating


def build_skill_profile(
    save_profile: dict[str, Any], gddl_levels: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    """Infer per-skill demonstrated difficulty from completed, GDDL-rated levels.

    Per-level GDDL tag votes are converted to shares. A completed level contributes
    its GDDL rating to each skill in proportion to that skill's share. Sparse skill
    observations are shrunk toward the player's overall completed-level average.
    This is an estimate, not a direct measurement of mechanical ability.
    """
    completed_ids = sorted({int(item) for item in save_profile.get("online_completed_ids", [])})
    rated_levels: list[tuple[int, float, dict[str, float]]] = []
    missing_ids: list[int] = []

    for level_id in completed_ids:
        record = gddl_levels.get(str(level_id))
        if not isinstance(record, dict) or not record.get("available", True):
            missing_ids.append(level_id)
            continue
        rating = _usable_rating(record)
        tags = record.get("tags")
        if rating is None:
            missing_ids.append(level_id)
            continue
        if not isinstance(tags, dict):
            tags = {}
        clean_tags: dict[str, float] = {}
        for name, raw_weight in tags.items():
            try:
                weight = float(raw_weight)
            except (TypeError, ValueError, OverflowError):
                continue
            if name in TAG_LABELS and math.isfinite(weight) and weight > 0:
                clean_tags[str(name)] = weight
        total_weight = sum(clean_tags.values())
        if total_weight > 0:
            clean_tags = {name: weight / total_weight for name, weight in clean_tags.items()}
        rated_levels.append((level_id, rating, clean_tags))

    if rated_levels:
        overall_rating = fmean(rating for _, rating, _ in rated_levels)
    else:
        overall_rating = None

    accumulators: dict[str, dict[str, Any]] = {}
    for level_id, rating, tags in rated_levels:
        for tag, share in tags.items():
            bucket = accumulators.setdefault(tag, {
                "weighted_rating_sum": 0.0,
                "evidence_weight": 0.0,
                "level_ids": set(),
            })
            bucket["weighted_rating_sum"] += rating * share
            bucket["evidence_weight"] += share
            bucket["level_ids"].add(level_id)

    skills: dict[str, Any] = {}
    for tag in TAG_LABELS:
        bucket = accumulators.get(tag)
        if not bucket or overall_rating is None:
            continue
        evidence_weight = float(bucket["evidence_weight"])
        observed_rating = float(bucket["weighted_rating_sum"]) / evidence_weight
        confidence = 1.0 - math.exp(-evidence_weight / 3.0)
        estimated_rating = observed_rating * confidence + overall_rating * (1.0 - confidence)
        skills[tag] = {
            "label": TAG_LABELS[tag],
            "observed_rating": round(observed_rating, 3),
            "estimated_rating": round(estimated_rating, 3),
            "relative_to_overall": round(estimated_rating - overall_rating, 3),
            "evidence_weight": round(evidence_weight, 3),
            "evidence_levels": len(bucket["level_ids"]),
            "confidence": round(confidence, 3),
        }

    tagged_level_count = sum(1 for _, _, tags in rated_levels if tags)
    coverage_confidence = min(1.0, len(rated_levels) / 10.0)
    if len(rated_levels) < 5:
        evidence_quality = "very low"
    elif len(rated_levels) < 8 or tagged_level_count < 6:
        evidence_quality = "low"
    elif len(rated_levels) < 20:
        evidence_quality = "moderate"
    else:
        evidence_quality = "good"
    personalization_ready = (
        len(rated_levels) >= 8 and tagged_level_count >= 6 and len(skills) >= 3
    )
    return {
        "overall_rating": round(overall_rating, 3) if overall_rating is not None else None,
        "rated_completed_levels": len(rated_levels),
        "tagged_completed_levels": tagged_level_count,
        "completed_levels_without_gddl_data": missing_ids,
        "coverage_confidence": round(coverage_confidence, 3),
        "evidence_quality": evidence_quality,
        "personalization_ready": personalization_ready,
        "minimum_personalized_evidence": {"rated_completions": 8, "tagged_completions": 6},
        "skills": skills,
        "interpretation": (
            "Estimated from community GDDL ratings and skill-tag votes on completed levels; "
            "not a direct measure of input accuracy or mechanical ability."
        ),
    }


def build_feedback_skill_adjustments(
    feedback: dict[int, dict[str, Any]],
    gddl_levels: dict[str, dict[str, Any]],
) -> dict[str, float]:
    """Infer conservative per-tag nudges from too-easy/too-hard feedback.

    Each level contributes at most half a GDDL rating point, distributed by
    normalized community tag shares. Evidence is shrunk toward zero, so sparse
    observations cannot dominate the skill profile.
    """
    totals: dict[str, float] = {}
    weights: dict[str, float] = {}
    for raw_id, record in feedback.items():
        if not isinstance(record, dict):
            continue
        difficulty = record.get("difficulty")
        delta = 0.5 if difficulty == "too_easy" else -0.5 if difficulty == "too_hard" else 0.0
        if not delta:
            continue
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        level = gddl_levels.get(str(level_id))
        tags = level.get("tags") if isinstance(level, dict) else None
        if not isinstance(tags, dict):
            continue
        clean: dict[str, float] = {}
        for tag, raw_weight in tags.items():
            if tag not in TAG_LABELS:
                continue
            try:
                weight = float(raw_weight)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(weight) and weight > 0:
                clean[str(tag)] = weight
        total = sum(clean.values())
        if total <= 0:
            continue
        for tag, raw_weight in clean.items():
            share = raw_weight / total
            totals[tag] = totals.get(tag, 0.0) + delta * share
            weights[tag] = weights.get(tag, 0.0) + share

    adjustments: dict[str, float] = {}
    for tag, weight in weights.items():
        observed = totals[tag] / weight
        confidence = 1.0 - math.exp(-weight / 2.0)
        adjustments[tag] = round(max(-0.5, min(0.5, observed * confidence)), 3)
    return adjustments


def build_skill_recommendations(
    save_profile: dict[str, Any],
    tiers: list[dict[str, Any]],
    gddl_levels: dict[str, dict[str, Any]],
    skill_profile: dict[str, Any],
    limit: int = 5,
    discovery_level_ids: list[int] | None = None,
    feedback: dict[int, dict[str, Any]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Rank curated and discovered GDDL candidates by estimated per-tag difficulty fit.

    GDDP continues to define the baseline progression tier for each lane. The
    bounded discovery sample broadens every lane with public rated demon levels
    outside GDDP. A discovery candidate appears in at most one final lane. When
    enough candidates are eligible, each five-item lane keeps at least three
    GDDP recommendations and uses up to two discovery recommendations.
    """
    overall = skill_profile.get("overall_rating")
    skills: dict[str, dict[str, Any]] = skill_profile.get("skills", {})
    feedback = feedback or {}
    disliked = {
        int(level_id)
        for level_id, record in feedback.items()
        if isinstance(record, dict) and record.get("preference") == "disliked"
    }
    feedback_skill_adjustments = build_feedback_skill_adjustments(feedback, gddl_levels)
    if overall is None or not skills:
        return {"comfort": [], "stretch": [], "reach": []}

    completed = {int(value) for value in save_profile.get("online_completed_ids", [])}
    played = {int(value) for value in save_profile.get("played_online_ids", [])} | completed
    progress = {int(key): int(value) for key, value in save_profile.get("best_progress", {}).items()}
    current_index = get_current_tier_index(save_profile, tiers)

    gddp_ids = {
        int(raw_id)
        for tier in tiers
        for raw_id in tier.get("level_ids", [])
    }
    discovery_ids: list[int] = []
    discovery_seen: set[int] = set()
    for raw_id in discovery_level_ids or []:
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id > 3 and level_id not in gddp_ids and level_id not in discovery_seen:
            discovery_ids.append(level_id)
            discovery_seen.add(level_id)

    lane_specs = {
        "comfort": (current_index, -1.25),
        "stretch": (current_index + 1, 0.5),
        "reach": (current_index + 2, 2.5),
    }
    results: dict[str, list[dict[str, Any]]] = {}

    for lane, (tier_index, target_gap) in lane_specs.items():
        tier = tiers[tier_index] if 0 <= tier_index < len(tiers) else None
        candidates: list[dict[str, Any]] = []
        candidate_specs: list[tuple[int, str, str]] = []
        seen_candidates: set[int] = set()

        if tier is not None:
            for raw_id in tier.get("level_ids", []):
                level_id = int(raw_id)
                if level_id not in seen_candidates:
                    candidate_specs.append((level_id, str(tier["name"]), "gddp"))
                    seen_candidates.add(level_id)

        for level_id in discovery_ids:
            if level_id not in seen_candidates:
                candidate_specs.append((level_id, "GDDL discovery", "gddl_discovery"))
                seen_candidates.add(level_id)

        for level_id, tier_name, source in candidate_specs:
            if level_id in played or level_id in disliked:
                continue
            record = gddl_levels.get(str(level_id))
            if not isinstance(record, dict) or not record.get("available", True):
                continue
            level_rating = _usable_rating(record)
            tags = record.get("tags")
            if level_rating is None or not isinstance(tags, dict) or not tags:
                continue

            normalized_tags: dict[str, float] = {}
            for tag, raw_weight in tags.items():
                if tag not in TAG_LABELS:
                    continue
                try:
                    weight = float(raw_weight)
                except (TypeError, ValueError, OverflowError):
                    continue
                if math.isfinite(weight) and weight > 0:
                    normalized_tags[str(tag)] = weight
            total = sum(normalized_tags.values())
            if total <= 0:
                continue
            normalized_tags = {tag: weight / total for tag, weight in normalized_tags.items()}

            capacity = 0.0
            confidence = 0.0
            weak_focus = 0.0
            feedback_offset = 0.0
            for tag, weight in normalized_tags.items():
                observed = skills.get(tag)
                if observed:
                    adjusted_skill_rating = (
                        float(observed["estimated_rating"])
                        + feedback_skill_adjustments.get(tag, 0.0)
                    )
                    capacity += weight * adjusted_skill_rating
                    feedback_offset += weight * feedback_skill_adjustments.get(tag, 0.0)
                    confidence += weight * float(observed["confidence"])
                    weak_focus += (
                        weight
                        * max(0.0, -float(observed["relative_to_overall"]))
                        * float(observed["confidence"])
                    )
                else:
                    adjusted_skill_rating = float(overall) + feedback_skill_adjustments.get(tag, 0.0)
                    capacity += weight * adjusted_skill_rating
                    feedback_offset += weight * feedback_skill_adjustments.get(tag, 0.0)

            gap = level_rating - capacity
            lane_fit_scores = {}
            for candidate_lane, (_, candidate_target_gap) in lane_specs.items():
                candidate_fit = 100.0 - 20.0 * abs(gap - candidate_target_gap)
                if candidate_lane == "stretch":
                    candidate_fit += min(12.0, weak_focus * 4.0)
                candidate_fit += confidence * 5.0
                lane_fit_scores[candidate_lane] = candidate_fit
            best_lane = max(lane_fit_scores, key=lane_fit_scores.get)
            if source == "gddl_discovery" and lane != best_lane:
                continue
            fit = lane_fit_scores[lane]
            feedback_record = feedback.get(level_id, {})
            if not isinstance(feedback_record, dict):
                feedback_record = {}
            try:
                manual_adjustment = int(feedback_record.get("adjustment") or 0)
            except (TypeError, ValueError, OverflowError):
                manual_adjustment = 0
            manual_adjustment = max(-25, min(25, manual_adjustment))
            if feedback_record.get("preference") == "liked":
                manual_adjustment += 2
            fit += manual_adjustment
            try:
                rating_count = max(0, int(record.get("rating_count") or 0))
            except (TypeError, ValueError, OverflowError):
                rating_count = 0

            tag_items = sorted(normalized_tags.items(), key=lambda item: (-item[1], item[0]))
            top_tags = [
                {"tag": tag, "label": TAG_LABELS[tag], "share": round(weight, 3)}
                for tag, weight in tag_items[:4]
            ]
            focus_tags = [
                TAG_LABELS[tag]
                for tag, _ in tag_items
                if tag in skills and float(skills[tag]["relative_to_overall"]) < -0.25
            ]
            confidence_label = "high" if confidence >= 0.7 else "medium" if confidence >= 0.4 else "low"
            if confidence < 0.25:
                confidence_label = "low"

            reason = (
                f"GDDL rating {level_rating:.1f}; estimated difficulty for its tagged skills "
                f"is {capacity:.1f} (gap {gap:+.1f})."
            )
            if lane == "stretch" and focus_tags:
                reason += " Emphasizes comparatively less demonstrated skills: " + ", ".join(focus_tags[:3]) + "."
            if confidence_label == "low":
                reason += " Skill-match confidence is low because these tags have little completion evidence."
            if abs(feedback_offset) >= 0.01:
                reason += f" Your difficulty feedback shifts the estimated skill fit by {feedback_offset:+.2f} GDDL points."
            if manual_adjustment:
                reason += f" Manual ranking adjustment: {manual_adjustment:+d} fit points."

            candidates.append({
                "level_id": level_id,
                "name": record.get("name") or f"Level {level_id}",
                "tier": tier_name,
                "source": source,
                "gddl_rating": round(level_rating, 3),
                "rating_count": rating_count,
                "best_progress": progress.get(level_id, 0),
                "estimated_skill_capacity": round(capacity, 3),
                "difficulty_gap": round(gap, 3),
                "fit_score": round(fit, 2),
                "feedback_adjustment": manual_adjustment,
                "feedback_skill_offset": round(feedback_offset, 3),
                "skill_match_confidence": round(confidence, 3),
                "confidence": confidence_label,
                "tags": top_tags,
                "focus_tags": focus_tags,
                "reason": reason,
                "game_search_hint": f"Search this Level ID in Geometry Dash: {level_id}",
            })

        candidates.sort(key=lambda item: (
            -item["fit_score"],
            -item["rating_count"],
            0 if item["source"] == "gddp" else 1,
            item["level_id"],
        ))

        # Keep curated GDDP progression as the primary source when enough
        # eligible candidates exist. Discovery can use at most two slots in a
        # five-item lane; any unfilled slots are backfilled from the other source.
        discovery_slots = min(2, max(0, limit // 2))
        gddp_candidates = [item for item in candidates if item["source"] == "gddp"]
        discovery_candidates = [item for item in candidates if item["source"] == "gddl_discovery"]
        selected = gddp_candidates[: limit - discovery_slots]
        selected.extend(discovery_candidates[:discovery_slots])

        if len(selected) < limit:
            remaining_gddp = gddp_candidates[len(selected) - min(len(selected), len(gddp_candidates)):]
            selected_ids = {item["level_id"] for item in selected}
            remaining_gddp = [item for item in gddp_candidates if item["level_id"] not in selected_ids]
            selected.extend(remaining_gddp[: limit - len(selected)])

        if len(selected) < limit:
            selected_ids = {item["level_id"] for item in selected}
            remaining_discovery = [
                item for item in discovery_candidates if item["level_id"] not in selected_ids
            ]
            selected.extend(remaining_discovery[: limit - len(selected)])

        selected.sort(key=lambda item: (
            -item["fit_score"],
            -item["rating_count"],
            0 if item["source"] == "gddp" else 1,
            item["level_id"],
        ))
        results[lane] = selected[:limit]

    return results
