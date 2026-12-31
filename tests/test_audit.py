from datetime import datetime, timezone

from gdnext.audit import build_catalog_audit


def test_catalog_audit_counts_unique_ids_and_flags_missing_or_stale_records():
    now = datetime.now(timezone.utc)
    stamp = now.isoformat()
    old_stamp = "2020-01-01T00:00:00+00:00"
    profile = {
        "online_completed_ids": [1],
        "played_online_ids": [1],
    }
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [1, 2, 2]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [3]},
        {"name": "Silver", "required_levels": 1, "level_ids": [4]},
    ]
    levels = {
        "1": {"available": True, "rating": 2.0, "tags": {"wave": 1.0}, "synced_at": stamp},
        "2": {"available": True, "rating": 3.0, "tags": {}, "synced_at": old_stamp},
        "3": {"available": True, "rating": 4.0, "tags": {"ship": 1.0}, "synced_at": stamp},
    }
    audit = build_catalog_audit(
        profile,
        tiers,
        levels,
        discovery_level_ids=[3, 5, 5],
        personalized_recommendations={
            "comfort": [{"source": "gddl_discovery", "level_id": 5}],
            "stretch": [{"source": "gddp", "level_id": 3}],
            "reach": [],
        },
        now=now,
    )

    assert audit["gddp"]["total_unique"] == 4
    assert audit["gddp"]["cached"] == 3
    assert audit["gddp"]["fresh"] == 2
    assert audit["gddp"]["missing"] == 1
    assert audit["gddp"]["stale"] == 1
    assert audit["gddp"]["cache_complete"] is False
    assert audit["discovery"]["sample_ids"] == 1
    assert audit["lanes"]["comfort"]["eligible_gddp_candidates"] == 1
    assert audit["lanes"]["stretch"]["cache"]["rated"] == 1
    assert audit["lanes"]["comfort"]["discovery_recommendations"] == 1


def test_catalog_audit_verifies_a_complete_fresh_gddp_cache():
    now = datetime.now(timezone.utc)
    profile = {"online_completed_ids": [10], "played_online_ids": [10]}
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [10, 11]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [12]},
        {"name": "Silver", "required_levels": 1, "level_ids": [13]},
    ]
    levels = {
        str(level_id): {
            "available": True,
            "rating": float(level_id),
            "tags": {"wave": 1.0},
            "synced_at": now.isoformat(),
        }
        for level_id in [10, 11, 12, 13]
    }
    audit = build_catalog_audit(profile, tiers, levels, now=now)
    assert audit["gddp"]["total_unique"] == 4
    assert audit["gddp"]["cache_complete"] is True
    assert audit["gddp"]["rated"] == 4
    assert audit["gddp"]["tagged"] == 4
