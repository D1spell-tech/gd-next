from gdnext.feedback import (
    FeedbackError,
    delete_feedback,
    get_feedback,
    list_feedback,
    merge_feedback_into_profile,
    set_feedback,
)


def test_feedback_patch_preserves_fields_and_stores_locally(tmp_path):
    path = tmp_path / "data" / "feedback.sqlite3"
    first = set_feedback(
        path, 123, {"status": "played", "difficulty": "too_hard", "note": "hard ending"}
    )
    assert first["status"] == "played"
    assert first["difficulty"] == "too_hard"
    assert first["note"] == "hard ending"

    updated = set_feedback(path, 123, {"preference": "disliked", "adjustment": -4})
    assert updated["status"] == "played"
    assert updated["difficulty"] == "too_hard"
    assert updated["preference"] == "disliked"
    assert updated["adjustment"] == -4
    assert updated["note"] == "hard ending"
    assert get_feedback(path, 123) == updated
    assert len(list_feedback(path)) == 1


def test_feedback_can_clear_one_field_or_delete_the_full_record(tmp_path):
    path = tmp_path / "feedback.sqlite3"
    set_feedback(path, 555, {"status": "completed", "preference": "liked"})
    updated = set_feedback(path, 555, {"preference": None})
    assert updated["status"] == "completed"
    assert updated["preference"] is None
    assert delete_feedback(path, 555) is True
    assert get_feedback(path, 555) is None
    assert delete_feedback(path, 555) is False


def test_clearing_every_field_removes_the_empty_record(tmp_path):
    path = tmp_path / "feedback.sqlite3"
    set_feedback(path, 777, {"status": "played"})
    assert set_feedback(path, 777, {"status": None}) is None
    assert list_feedback(path) == []


def test_feedback_validation_rejects_bad_ids_values_and_adjustments(tmp_path):
    path = tmp_path / "feedback.sqlite3"
    for level_id, fields in [
        (0, {"status": "played"}),
        (12, {"status": "unknown"}),
        (12, {"difficulty": "impossible"}),
        (12, {"adjustment": 26}),
    ]:
        try:
            set_feedback(path, level_id, fields)
        except FeedbackError:
            pass
        else:
            raise AssertionError("Invalid feedback should be rejected")


def test_manual_played_and_completed_marks_merge_without_mutating_save_profile():
    original = {
        "online_completed_ids": [10],
        "played_online_ids": [10, 20],
        "best_progress": {30: 84},
    }
    feedback = {
        20: {"status": "played"},
        30: {"status": "completed"},
        40: {"status": "disliked"},
    }
    merged = merge_feedback_into_profile(original, feedback)

    assert original["online_completed_ids"] == [10]
    assert merged["online_completed_ids"] == [10, 30]
    assert merged["played_online_ids"] == [10, 20, 30]
    assert merged["best_progress"] == {30: 84}
