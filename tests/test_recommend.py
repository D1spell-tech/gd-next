from gdnext.recommend import build_recommendations, get_progression_priority_ids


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


def test_progression_priority_ids_cover_current_and_next_two_tiers():
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [10, 11]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [20, 21]},
        {"name": "Silver", "required_levels": 1, "level_ids": [30, 31]},
        {"name": "Gold", "required_levels": 1, "level_ids": [40, 41]},
    ]

    beginner_profile = {"online_completed_ids": [10]}
    assert get_progression_priority_ids(beginner_profile, tiers) == [
        10, 11, 20, 21, 30, 31,
    ]

    silver_profile = {"online_completed_ids": [10, 11, 20]}
    assert get_progression_priority_ids(silver_profile, tiers) == [
        30, 31, 40, 41,
    ]



def test_baseline_feedback_excludes_disliked_and_prioritizes_manual_adjustments():
    profile = {"online_completed_ids": [], "played_online_ids": []}
    tiers = [
        {"name": "Beginner", "required_levels": 1, "level_ids": [1, 2, 3, 4]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [5]},
        {"name": "Silver", "required_levels": 1, "level_ids": [6]},
    ]
    feedback = {
        1: {"preference": "disliked"},
        2: {"adjustment": 8},
        3: {"preference": "liked"},
    }
    result = build_recommendations(profile, tiers, limit=5, feedback=feedback)

    comfort = result["recommendations"]["comfort"]
    assert [item["level_id"] for item in comfort] == [2, 3, 4]
    assert comfort[0]["feedback_adjustment"] == 8
    assert comfort[1]["feedback_adjustment"] == 2
