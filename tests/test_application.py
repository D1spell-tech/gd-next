from gdnext.application import build_analysis


def test_structured_analysis_uses_manual_completions_and_returns_ui_ready_data():
    raw_profile = {
        "player_name": "Test",
        "online_completed_ids": [1],
        "played_online_ids": [1],
        "best_progress": {},
        "stats": {},
    }
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [1, 2, 3]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [4, 5]},
        {"name": "Silver", "required_levels": 1, "level_ids": [6, 7]},
    ]
    gddl = {
        "1": {"rating": 5.0, "tags": {"wave": 1.0}, "available": True},
        "2": {"name": "Comfort", "rating": 5.5, "rating_count": 40, "tags": {"wave": 1.0}, "available": True},
        "3": {"rating": 6.0, "tags": {"ship": 1.0}, "available": True},
        "4": {"name": "Stretch A", "rating": 7.0, "rating_count": 50, "tags": {"ship": 1.0}, "available": True},
        "5": {"name": "Stretch B", "rating": 7.5, "rating_count": 50, "tags": {"wave": 1.0}, "available": True},
        "6": {"name": "Reach target", "rating": 11.0, "rating_count": 50, "tags": {"wave": 1.0}, "available": True},
    }
    report = build_analysis(
        raw_profile,
        tiers,
        gddl,
        feedback={
            3: {"status": "completed"},
            4: {"preference": "disliked"},
            5: {"adjustment": 7},
        },
        limit=5,
    )

    assert raw_profile["online_completed_ids"] == [1]
    assert report["completed_online_count"] == 2
    assert report["played_online_count"] == 2
    assert report["feedback_summary"]["records"] == 3
    assert report["feedback_summary"]["completed"] == 1
    assert report["recommendations"]["comfort"]
    assert report["recommendation_modes"]["finish_first"] == "gddp_baseline"
    assert {"finish_first", "comfort", "stretch", "reach"}.issubset(report["recommendations"])


def test_analysis_service_handles_empty_public_metadata_and_manual_played_mark():
    raw_profile = {
        "player_name": "Test",
        "online_completed_ids": [10],
        "played_online_ids": [10],
        "best_progress": {},
        "stats": {},
    }
    tiers = [
        {"name": "Beginner", "required_levels": 1, "level_ids": [10, 11]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [12]},
        {"name": "Silver", "required_levels": 1, "level_ids": [13]},
    ]
    report = build_analysis(
        raw_profile,
        tiers,
        {},
        feedback={12: {"status": "played"}},
    )
    assert report["played_online_count"] == 2
    assert report["completed_online_count"] == 1
    assert report["skill_profile"] is None
