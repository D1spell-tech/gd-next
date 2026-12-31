import json

import pytest

from gdnext.application import build_analysis
from gdnext.telemetry import (
    TelemetryError,
    import_practice_coach_export,
    load_telemetry_map,
    merge_telemetry_into_profile,
    summarize_telemetry,
)


def _export():
    return {
        "v": 1,
        "levels": {
            "online:123456": {
                "id": 123456, "type": "online", "name": "Telemetry Test",
                "nai": 4, "tot": 4, "comp": 1, "full": 3,
                "best": 100.0, "lp": 3000,
                "att": [
                    {"i": 1, "s": 0.0, "d": 35.0, "c": False, "p": True, "ab": False, "t": 1000},
                    {"i": 2, "s": 0.0, "d": 65.0, "c": False, "p": False, "ab": True, "t": 2000},
                    {"i": 3, "s": 0.0, "d": 100.0, "c": True, "p": False, "ab": False, "t": 3000},
                ],
            }
        },
    }


def test_practice_coach_import_is_local_idempotent_and_summarizes_attempts(tmp_path):
    source = tmp_path / "saved.json"
    database = tmp_path / "data" / "telemetry.sqlite3"
    source.write_text(json.dumps(_export()), encoding="utf-8")

    first = import_practice_coach_export(source, database)
    assert first["levels_seen"] == 1
    assert first["attempts_seen"] == 3
    assert first["attempts_added"] == 3
    assert first["already_imported"] is False

    second = import_practice_coach_export(source, database)
    assert second["attempts_added"] == 0
    assert second["already_imported"] is True

    telemetry = load_telemetry_map(database)
    record = telemetry["practice-coach:online:123456"]
    assert record["total_attempts"] == 4
    assert record["recorded_attempts"] == 3
    assert record["deaths"] == 1
    assert record["abandons"] == 1
    assert record["completions"] == 1
    assert record["normal_completions"] == 1
    assert record["practice_attempts"] == 1
    assert record["best_percent"] == 100.0
    assert record["normal_best_percent"] == 100.0
    assert any(item["start_percent"] == 30 for item in record["hotspots"])
    assert summarize_telemetry(telemetry)["lifetime_attempts"] == 4


def test_geode_saved_json_stats_wrapper_is_supported(tmp_path):
    source = tmp_path / "saved.json"
    database = tmp_path / "telemetry.sqlite3"
    source.write_text(json.dumps({"stats": _export()}), encoding="utf-8")

    result = import_practice_coach_export(source, database)
    assert result["levels_seen"] == 1
    assert result["attempts_added"] == 3
    assert "practice-coach:online:123456" in load_telemetry_map(database)


def test_telemetry_marks_online_levels_played_and_only_normal_clears_completed(tmp_path):
    source = tmp_path / "saved.json"
    database = tmp_path / "telemetry.sqlite3"
    source.write_text(json.dumps(_export()), encoding="utf-8")
    import_practice_coach_export(source, database)
    telemetry = load_telemetry_map(database)
    original = {"online_completed_ids": [99], "played_online_ids": [99], "best_progress": {}}
    merged = merge_telemetry_into_profile(original, telemetry)
    assert original["online_completed_ids"] == [99]
    assert merged["played_online_ids"] == [99, 123456]
    assert merged["online_completed_ids"] == [99, 123456]


def test_practice_only_completion_does_not_count_as_normal_level_clear():
    profile = {"online_completed_ids": [], "played_online_ids": []}
    telemetry = {
        "practice-coach:online:77": {
            "level_id": 77, "level_type": "online", "total_attempts": 5,
            "normal_completions": 0,
        }
    }
    merged = merge_telemetry_into_profile(profile, telemetry)
    assert merged["played_online_ids"] == [77]
    assert merged["online_completed_ids"] == []


def test_invalid_or_unsupported_practice_coach_export_is_rejected(tmp_path):
    source = tmp_path / "bad.json"
    database = tmp_path / "telemetry.sqlite3"
    source.write_text(json.dumps({"v": 2, "levels": {}}), encoding="utf-8")
    with pytest.raises(TelemetryError):
        import_practice_coach_export(source, database)
    invalid = _export()
    invalid["levels"]["online:123456"]["att"][0]["d"] = 150
    source.write_text(json.dumps(invalid), encoding="utf-8")
    with pytest.raises(TelemetryError):
        import_practice_coach_export(source, database)


def test_application_analysis_includes_telemetry_without_mutating_save_profile():
    raw = {
        "player_name": "Test", "online_completed_ids": [1],
        "played_online_ids": [1], "best_progress": {},
    }
    tiers = [
        {"name": "Beginner", "required_levels": 1, "level_ids": [1, 2]},
        {"name": "Bronze", "required_levels": 1, "level_ids": [3]},
        {"name": "Silver", "required_levels": 1, "level_ids": [4]},
    ]
    telemetry = {
        "practice-coach:online:3": {
            "level_id": 3, "level_type": "online", "total_attempts": 8,
            "recorded_attempts": 8, "deaths": 7, "completions": 1,
            "normal_completions": 0, "abandons": 0, "practice_attempts": 8,
            "hotspots": [], "last_played_ms": 100, "best_percent": 100.0,
        }
    }
    report = build_analysis(raw, tiers, {}, telemetry=telemetry)
    assert raw["played_online_ids"] == [1]
    assert report["played_online_count"] == 2
    assert report["completed_online_count"] == 1
    assert report["telemetry_summary"]["levels"] == 1
    assert report["telemetry_summary"]["lifetime_attempts"] == 8
    assert len(report["telemetry_levels"]) == 1



def test_practice_only_progress_does_not_advance_finish_first_best_progress(tmp_path):
    source = tmp_path / "saved.json"
    database = tmp_path / "telemetry.sqlite3"
    export = {
        "v": 1,
        "levels": {
            "online:987654": {
                "id": 987654,
                "type": "online",
                "name": "Practice-only improvement",
                "tot": 2,
                "comp": 0,
                "full": 2,
                "best": 99,
                "att": [
                    {"i": 1, "s": 0, "d": 65, "c": False, "p": False, "ab": False, "t": 1},
                    {"i": 2, "s": 0, "d": 99, "c": False, "p": True, "ab": False, "t": 2},
                ],
            }
        },
    }
    source.write_text(json.dumps(export), encoding="utf-8")
    import_practice_coach_export(source, database)
    telemetry = load_telemetry_map(database)
    record = telemetry["practice-coach:online:987654"]
    assert record["best_percent"] == 99
    assert record["normal_best_percent"] == 65

    merged = merge_telemetry_into_profile(
        {"online_completed_ids": [], "played_online_ids": [], "best_progress": {}},
        telemetry,
    )
    assert merged["best_progress"][987654] == 65
    assert merged["played_online_ids"] == [987654]
    assert merged["online_completed_ids"] == []



def test_normal_run_consistency_excludes_practice_abandons_and_checkpoint_starts(tmp_path):
    from gdnext.telemetry import build_telemetry_consistency

    source = tmp_path / "saved.json"
    database = tmp_path / "telemetry.sqlite3"
    attempts = [
        {"i": 1, "s": 0, "d": 20, "c": False, "p": False, "ab": False, "t": 1},
        {"i": 2, "s": 0, "d": 30, "c": False, "p": False, "ab": False, "t": 2},
        {"i": 3, "s": 0, "d": 40, "c": False, "p": False, "ab": False, "t": 3},
        {"i": 4, "s": 0, "d": 50, "c": False, "p": False, "ab": False, "t": 4},
        {"i": 5, "s": 0, "d": 60, "c": False, "p": False, "ab": False, "t": 5},
        {"i": 6, "s": 0, "d": 70, "c": False, "p": False, "ab": False, "t": 6},
        {"i": 7, "s": 0, "d": 100, "c": True, "p": True, "ab": False, "t": 7},
        {"i": 8, "s": 40, "d": 95, "c": False, "p": False, "ab": False, "t": 8},
        {"i": 9, "s": 0, "d": 80, "c": False, "p": False, "ab": True, "t": 9},
    ]
    export = {
        "v": 1,
        "levels": {
            "online:987654": {
                "id": 987654, "type": "online", "name": "Consistency sample",
                "tot": len(attempts), "att": attempts,
            },
        },
    }
    source.write_text(json.dumps(export), encoding="utf-8")
    import_practice_coach_export(source, database)
    telemetry = load_telemetry_map(database)
    record = telemetry["practice-coach:online:987654"]

    assert record["normal_full_run_attempts"] == 6
    assert record["normal_full_run_sample_size"] == 6
    assert record["normal_full_run_median_reach_percent"] == 45.0
    assert record["normal_full_run_iqr"] == 25.0
    assert record["normal_run_consistency_score"] == 75.0

    summary = build_telemetry_consistency(telemetry)
    assert summary["eligible_levels"] == 1
    assert summary["normal_full_run_attempts"] == 6
    assert summary["median_consistency_score"] == 75.0
    assert summary["median_reach_percent"] == 45.0


def test_normal_run_consistency_waits_for_five_retained_full_runs():
    from gdnext.telemetry import build_telemetry_consistency

    sparse = {
        "practice-coach:online:123": {
            "level_id": 123,
            "level_type": "online",
            "normal_run_consistency_score": None,
            "normal_full_run_median_reach_percent": None,
            "normal_full_run_iqr": None,
            "normal_full_run_sample_size": 4,
        },
    }
    summary = build_telemetry_consistency(sparse)
    assert summary["eligible_levels"] == 0
    assert summary["median_consistency_score"] is None


def test_training_themes_require_three_distinct_levels_with_same_dominant_tag():
    from gdnext.telemetry import build_telemetry_training_goals

    telemetry = {
        f"practice-coach:online:{level_id}": {
            "level_id": level_id,
            "level_type": "online",
            "name": f"Wave level {level_id}",
            "normal_hotspots": [{
                "start_percent": 20,
                "end_percent": 25,
                "deaths": 2,
                "reached": 4,
                "death_rate": 0.5,
            }],
        }
        for level_id in (101, 102, 103)
    }
    catalog = {
        str(level_id): {"tags": {"wave": 0.6, "ship": 0.4}}
        for level_id in (101, 102, 103)
    }
    goals = build_telemetry_training_goals(telemetry, catalog)

    assert len(goals) == 1
    assert goals[0]["tag"] == "wave"
    assert goals[0]["supporting_levels"] == 3
    assert goals[0]["deaths"] == 6
    assert goals[0]["reaches"] == 12
    assert len(goals[0]["segments"]) == 3

    sparse = {
        key: value for key, value in telemetry.items()
        if value["level_id"] in (101, 102)
    }
    assert build_telemetry_training_goals(sparse, catalog) == []

def test_repeated_normal_mode_death_zones_require_three_reaches_and_two_deaths(tmp_path):
    from gdnext.telemetry import build_telemetry_focus

    source = tmp_path / "saved.json"
    database = tmp_path / "telemetry.sqlite3"
    export = {
        "v": 1,
        "levels": {
            "online:456789": {
                "id": 456789,
                "type": "online",
                "name": "Repeated section",
                "tot": 4,
                "comp": 1,
                "full": 4,
                "att": [
                    {"i": 1, "s": 0, "d": 21, "c": False, "p": False, "ab": False, "t": 1},
                    {"i": 2, "s": 0, "d": 22, "c": False, "p": False, "ab": False, "t": 2},
                    {"i": 3, "s": 0, "d": 23, "c": False, "p": False, "ab": False, "t": 3},
                    {"i": 4, "s": 0, "d": 100, "c": True, "p": False, "ab": False, "t": 4},
                ],
            }
        },
    }
    source.write_text(json.dumps(export), encoding="utf-8")
    import_practice_coach_export(source, database)
    telemetry = load_telemetry_map(database)

    record = telemetry["practice-coach:online:456789"]
    assert record["normal_hotspots"][0]["start_percent"] == 20
    assert record["normal_hotspots"][0]["deaths"] == 3
    assert record["normal_hotspots"][0]["reached"] == 4

    focus = build_telemetry_focus(telemetry)
    assert len(focus) == 1
    assert focus[0]["level_id"] == 456789
    assert focus[0]["attempt_scope"] == "normal"
    assert focus[0]["death_rate"] == 0.75
