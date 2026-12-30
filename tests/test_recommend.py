from gdnext.recommend import build_recommendations


def test_recommender_uses_completed_progress_and_next_tiers():
    profile = {
        "player_name": "Tester",
        "online_completed_ids": [10],
        "played_online_ids": [10, 30],
        "best_progress": {20: 81, 30: 22},
    }
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [10, 20, 30]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [40, 50]},
        {"name": "Silver", "required_levels": 1, "level_ids": [60, 70]},
    ]

    result = build_recommendations(profile, tiers, limit=5)

    assert result["current_tier"] == "Beginner"
    assert result["current_tier_completed"] == 1
    assert [x["level_id"] for x in result["recommendations"]["finish_first"]] == [20]
    assert result["played_online_count"] == 2
    assert [x["level_id"] for x in result["recommendations"]["comfort"]] == []
    assert [x["level_id"] for x in result["recommendations"]["stretch"]] == [40, 50]
    assert [x["level_id"] for x in result["recommendations"]["reach"]] == [60, 70]
