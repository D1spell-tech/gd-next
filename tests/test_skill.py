from gdnext.skill import build_skill_profile, build_skill_recommendations


def test_skill_profile_uses_completed_level_ratings_and_tag_shares():
    save = {"online_completed_ids": [100, 200], "played_online_ids": [100, 200]}
    catalog = {
        "100": {"rating": 10, "tags": {"wave": 0.75, "ship": 0.25}},
        "200": {"rating": 20, "tags": {"ship": 1.0}},
    }

    profile = build_skill_profile(save, catalog)

    assert profile["overall_rating"] == 15.0
    assert profile["rated_completed_levels"] == 2
    assert profile["tagged_completed_levels"] == 2
    assert profile["skills"]["wave"]["observed_rating"] == 10.0
    assert profile["skills"]["ship"]["observed_rating"] == 18.0
    assert profile["skills"]["ship"]["evidence_levels"] == 2
    assert profile["skills"]["wave"]["confidence"] < 1.0


def test_skill_profile_reports_missing_or_unrated_completed_levels():
    save = {"online_completed_ids": [100, 200, 300]}
    catalog = {
        "100": {"rating": 5, "tags": {"timings": 1.0}},
        "200": {"rating": None, "default_rating": None, "tags": {}},
    }
    profile = build_skill_profile(save, catalog)
    assert profile["completed_levels_without_gddl_data"] == [200, 300]
    assert profile["rated_completed_levels"] == 1
    assert "timings" in profile["skills"]


def test_personalized_recommendations_exclude_played_levels_and_show_skill_fit():
    save = {
        "online_completed_ids": [1],
        "played_online_ids": [1, 2],
        "best_progress": {2: 90},
    }
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [1, 2, 3]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [4, 5]},
        {"name": "Silver", "required_levels": 1, "level_ids": [6, 7]},
    ]
    catalog = {
        "1": {"rating": 6.0, "tags": {"ship": 0.6, "wave": 0.4}},
        "2": {"rating": 5.0, "tags": {"ship": 1.0}},
        "3": {"name": "Wave Practice", "rating": 6.0, "rating_count": 100, "tags": {"wave": 1.0}},
        "4": {"name": "Balanced Stretch", "rating": 7.0, "rating_count": 90, "tags": {"ship": 0.5, "timings": 0.5}},
        "5": {"name": "Wave Stretch", "rating": 8.0, "rating_count": 30, "tags": {"wave": 0.8, "timings": 0.2}},
        "6": {"name": "Reach One", "rating": 11.0, "rating_count": 80, "tags": {"wave": 0.5, "timings": 0.5}},
    }
    skill_profile = build_skill_profile(save, catalog)
    recommendations = build_skill_recommendations(save, tiers, catalog, skill_profile, limit=5)

    assert [item["level_id"] for item in recommendations["comfort"]] == [3]
    # Level 4 is closer to the target stretch gap (+0.5) than level 5.
    assert [item["level_id"] for item in recommendations["stretch"]] == [4, 5]
    assert recommendations["stretch"][0]["fit_score"] > recommendations["stretch"][1]["fit_score"]
    assert [item["level_id"] for item in recommendations["reach"]] == [6]
    assert recommendations["stretch"][0]["reason"]
    assert recommendations["stretch"][0]["confidence"] in {"low", "medium", "high"}


def test_no_personalized_recommendations_without_skill_evidence():
    result = build_skill_recommendations(
        {"online_completed_ids": []},
        [{"name": "Beginner", "required_levels": 1, "level_ids": [10]}],
        {"10": {"rating": 2, "tags": {"wave": 1.0}}},
        {"overall_rating": None, "skills": {}},
    )
    assert result == {"comfort": [], "stretch": [], "reach": []}



def test_personalization_requires_a_minimum_amount_of_profile_evidence():
    four_levels = {
        str(level_id): {"rating": 5 + level_id, "tags": {"wave": 1.0}}
        for level_id in range(1, 5)
    }
    small_profile = build_skill_profile(
        {"online_completed_ids": [1, 2, 3, 4]}, four_levels
    )
    assert small_profile["evidence_quality"] == "very low"
    assert small_profile["personalization_ready"] is False

    tag_cycle = [{"wave": 1.0}, {"ship": 1.0}, {"timings": 1.0}]
    eight_levels = {
        str(level_id): {
            "rating": 5 + level_id,
            "tags": tag_cycle[(level_id - 1) % 3],
        }
        for level_id in range(1, 9)
    }
    sufficient_profile = build_skill_profile(
        {"online_completed_ids": list(range(1, 9))}, eight_levels
    )
    assert sufficient_profile["rated_completed_levels"] == 8
    assert sufficient_profile["tagged_completed_levels"] == 8
    assert sufficient_profile["evidence_quality"] == "moderate"
    assert sufficient_profile["personalization_ready"] is True



def test_discovery_candidates_can_fill_all_three_lanes_without_duplicates():
    save = {
        "online_completed_ids": [1],
        "played_online_ids": [1],
    }
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [1, 2]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [3]},
        {"name": "Silver", "required_levels": 1, "level_ids": [4]},
    ]
    catalog = {
        "1": {"rating": 10.0, "tags": {"wave": 1.0}},
        "90": {"name": "Comfort discovery", "rating": 8.75, "rating_count": 10, "tags": {"wave": 1.0}},
        "91": {"name": "Stretch discovery", "rating": 10.5, "rating_count": 10, "tags": {"wave": 1.0}},
        "92": {"name": "Reach discovery", "rating": 12.5, "rating_count": 10, "tags": {"wave": 1.0}},
    }
    profile = build_skill_profile(save, catalog)
    result = build_skill_recommendations(
        save, tiers, catalog, profile, discovery_level_ids=[90, 91, 92]
    )

    assert result["comfort"][0]["level_id"] == 90
    assert result["stretch"][0]["level_id"] == 91
    assert result["reach"][0]["level_id"] == 92
    assert {
        item["source"]
        for lane in result.values()
        for item in lane
    } == {"gddl_discovery"}



def test_gddp_remains_primary_while_discovery_supplements_each_lane():
    save = {
        "online_completed_ids": [1],
        "played_online_ids": [1],
    }
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [1, 2, 3, 4, 5]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [10, 11, 12, 13, 14]},
        {"name": "Silver", "required_levels": 1, "level_ids": [20, 21, 22, 23, 24]},
    ]
    catalog = {
        "1": {"rating": 10.0, "tags": {"wave": 1.0}},
    }
    for level_id in [2, 3, 4, 5, 10, 11, 12, 13, 14, 20, 21, 22, 23, 24]:
        catalog[str(level_id)] = {
            "name": f"GDDP {level_id}",
            "rating": 10.0,
            "rating_count": 50,
            "tags": {"wave": 1.0},
        }

    discovery_ids = []
    for first_id, rating in ((100, 8.75), (110, 10.5), (120, 12.5)):
        for level_id in range(first_id, first_id + 5):
            discovery_ids.append(level_id)
            catalog[str(level_id)] = {
                "name": f"Discovery {level_id}",
                "rating": rating,
                "rating_count": 50,
                "tags": {"wave": 1.0},
            }

    skill_profile = {
        "overall_rating": 10.0,
        "skills": {
            "wave": {
                "estimated_rating": 10.0,
                "relative_to_overall": 0.0,
                "confidence": 0.5,
            },
        },
    }
    result = build_skill_recommendations(
        save,
        tiers,
        catalog,
        skill_profile,
        discovery_level_ids=discovery_ids,
    )

    for lane in ("comfort", "stretch", "reach"):
        recommendations = result[lane]
        assert len(recommendations) == 5
        assert sum(item["source"] == "gddp" for item in recommendations) == 3
        assert sum(item["source"] == "gddl_discovery" for item in recommendations) == 2
        assert [item["fit_score"] for item in recommendations] == sorted(
            (item["fit_score"] for item in recommendations), reverse=True
        )


def test_difficulty_feedback_calibrates_skill_tags_and_manual_feedback_reranks():
    from gdnext.skill import build_feedback_skill_adjustments

    feedback = {
        100: {"difficulty": "too_easy"},
        200: {"difficulty": "too_hard"},
    }
    catalog = {
        "100": {"tags": {"wave": 1.0}},
        "200": {"tags": {"ship": 1.0}},
    }
    adjustments = build_feedback_skill_adjustments(feedback, catalog)
    assert adjustments["wave"] > 0
    assert adjustments["ship"] < 0
    assert abs(adjustments["wave"]) <= 0.5
    assert abs(adjustments["ship"]) <= 0.5

    save = {"online_completed_ids": [1], "played_online_ids": [1]}
    tiers = [
        {"name": "Beginner", "required_levels": 2, "level_ids": [1, 2]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [3, 4, 5]},
        {"name": "Silver", "required_levels": 1, "level_ids": [6]},
    ]
    records = {
        "1": {"rating": 10.0, "tags": {"wave": 1.0}},
        "2": {"rating": 10.0, "tags": {"wave": 1.0}},
        "3": {"name": "Excluded", "rating": 10.5, "rating_count": 10, "tags": {"wave": 1.0}},
        "4": {"name": "Manual boost", "rating": 10.5, "rating_count": 10, "tags": {"wave": 1.0}},
        "5": {"name": "Ordinary", "rating": 10.5, "rating_count": 10, "tags": {"wave": 1.0}},
    }
    skill_profile = {
        "overall_rating": 10.0,
        "skills": {
            "wave": {"estimated_rating": 10.0, "relative_to_overall": 0.0, "confidence": 0.5},
        },
    }
    result = build_skill_recommendations(
        save,
        tiers,
        records,
        skill_profile,
        feedback={
            3: {"preference": "disliked"},
            4: {"adjustment": 12},
        },
    )
    stretch = result["stretch"]
    assert [item["level_id"] for item in stretch] == [4, 5]
    assert stretch[0]["feedback_adjustment"] == 12
    assert stretch[0]["fit_score"] > stretch[1]["fit_score"]
