"""Local SQLite storage and profile integration for player level feedback."""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class FeedbackError(ValueError):
    """Raised when feedback is invalid or its local database cannot be used."""


STATUSES = {"played", "completed"}
DIFFICULTIES = {"too_easy", "about_right", "too_hard"}
PREFERENCES = {"liked", "disliked"}
FIELDS = {"status", "difficulty", "preference", "adjustment", "note"}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _open_database(path: str | Path) -> sqlite3.Connection:
    database_path = Path(path)
    try:
        database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(database_path, timeout=10.0)
        connection.row_factory = sqlite3.Row
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS level_feedback (
                level_id INTEGER PRIMARY KEY CHECK (level_id > 0),
                status TEXT CHECK (status IS NULL OR status IN ('played', 'completed')),
                difficulty TEXT CHECK (
                    difficulty IS NULL OR difficulty IN ('too_easy', 'about_right', 'too_hard')
                ),
                preference TEXT CHECK (preference IS NULL OR preference IN ('liked', 'disliked')),
                adjustment INTEGER NOT NULL DEFAULT 0 CHECK (adjustment BETWEEN -25 AND 25),
                note TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        connection.commit()
        return connection
    except (OSError, sqlite3.Error) as exc:
        raise FeedbackError(f"Could not open feedback database {database_path}: {exc}") from exc


def _validate_level_id(level_id: int) -> int:
    try:
        parsed = int(level_id)
    except (TypeError, ValueError, OverflowError) as exc:
        raise FeedbackError("Level ID must be a positive integer.") from exc
    if parsed <= 0:
        raise FeedbackError("Level ID must be a positive integer.")
    return parsed


def _validate_fields(fields: dict[str, Any]) -> dict[str, Any]:
    unknown = set(fields) - FIELDS
    if unknown:
        raise FeedbackError(f"Unknown feedback field(s): {', '.join(sorted(unknown))}.")
    cleaned = dict(fields)
    for field, allowed in (
        ("status", STATUSES),
        ("difficulty", DIFFICULTIES),
        ("preference", PREFERENCES),
    ):
        value = cleaned.get(field)
        if value is not None and value not in allowed:
            raise FeedbackError(f"Invalid {field}: {value!r}. Allowed: {', '.join(sorted(allowed))}.")
    if "adjustment" in cleaned:
        try:
            adjustment = int(cleaned["adjustment"])
        except (TypeError, ValueError, OverflowError) as exc:
            raise FeedbackError("Adjustment must be an integer from -25 to 25.") from exc
        if not -25 <= adjustment <= 25:
            raise FeedbackError("Adjustment must be an integer from -25 to 25.")
        cleaned["adjustment"] = adjustment
    if "note" in cleaned and cleaned["note"] is not None:
        note = str(cleaned["note"]).strip()
        if len(note) > 500:
            raise FeedbackError("Feedback note cannot exceed 500 characters.")
        cleaned["note"] = note or None
    return cleaned


def set_feedback(path: str | Path, level_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    """Patch one level's feedback without erasing unspecified fields.

    Nullable fields are cleared by passing None. An empty record (all fields
    unset and adjustment zero) is removed rather than stored.
    """
    parsed_id = _validate_level_id(level_id)
    cleaned = _validate_fields(fields)
    if not cleaned:
        raise FeedbackError("Specify at least one feedback field to update.")

    connection = _open_database(path)
    try:
        existing = connection.execute(
            "SELECT * FROM level_feedback WHERE level_id = ?", (parsed_id,)
        ).fetchone()
        now = _now()
        values: dict[str, Any] = {
            "status": None,
            "difficulty": None,
            "preference": None,
            "adjustment": 0,
            "note": None,
            "created_at": now,
        }
        if existing:
            values.update(dict(existing))
        values.update(cleaned)
        values["updated_at"] = now

        if (
            values["status"] is None
            and values["difficulty"] is None
            and values["preference"] is None
            and values["adjustment"] == 0
            and values["note"] is None
        ):
            connection.execute("DELETE FROM level_feedback WHERE level_id = ?", (parsed_id,))
            connection.commit()
            return None

        connection.execute(
            """
            INSERT INTO level_feedback
                (level_id, status, difficulty, preference, adjustment, note, created_at, updated_at)
            VALUES
                (:level_id, :status, :difficulty, :preference, :adjustment, :note, :created_at, :updated_at)
            ON CONFLICT(level_id) DO UPDATE SET
                status = excluded.status,
                difficulty = excluded.difficulty,
                preference = excluded.preference,
                adjustment = excluded.adjustment,
                note = excluded.note,
                updated_at = excluded.updated_at
            """,
            {"level_id": parsed_id, **values},
        )
        connection.commit()
        row = connection.execute(
            "SELECT * FROM level_feedback WHERE level_id = ?", (parsed_id,)
        ).fetchone()
        return dict(row) if row else None
    except sqlite3.Error as exc:
        connection.rollback()
        raise FeedbackError(f"Could not save feedback for level {parsed_id}: {exc}") from exc
    finally:
        connection.close()


def get_feedback(path: str | Path, level_id: int) -> dict[str, Any] | None:
    parsed_id = _validate_level_id(level_id)
    connection = _open_database(path)
    try:
        row = connection.execute(
            "SELECT * FROM level_feedback WHERE level_id = ?", (parsed_id,)
        ).fetchone()
        return dict(row) if row else None
    except sqlite3.Error as exc:
        raise FeedbackError(f"Could not read feedback for level {parsed_id}: {exc}") from exc
    finally:
        connection.close()


def list_feedback(path: str | Path, limit: int = 50) -> list[dict[str, Any]]:
    if limit < 1:
        raise FeedbackError("Feedback list limit must be positive.")
    connection = _open_database(path)
    try:
        rows = connection.execute(
            "SELECT * FROM level_feedback ORDER BY updated_at DESC, level_id LIMIT ?",
            (int(limit),),
        ).fetchall()
        return [dict(row) for row in rows]
    except sqlite3.Error as exc:
        raise FeedbackError(f"Could not list feedback: {exc}") from exc
    finally:
        connection.close()


def load_feedback_map(path: str | Path) -> dict[int, dict[str, Any]]:
    connection = _open_database(path)
    try:
        rows = connection.execute(
            "SELECT * FROM level_feedback ORDER BY level_id"
        ).fetchall()
        return {int(row["level_id"]): dict(row) for row in rows}
    except sqlite3.Error as exc:
        raise FeedbackError(f"Could not load feedback records: {exc}") from exc
    finally:
        connection.close()


def delete_feedback(path: str | Path, level_id: int) -> bool:
    parsed_id = _validate_level_id(level_id)
    connection = _open_database(path)
    try:
        cursor = connection.execute(
            "DELETE FROM level_feedback WHERE level_id = ?", (parsed_id,)
        )
        connection.commit()
        return cursor.rowcount > 0
    except sqlite3.Error as exc:
        connection.rollback()
        raise FeedbackError(f"Could not clear feedback for level {parsed_id}: {exc}") from exc
    finally:
        connection.close()


def merge_feedback_into_profile(
    profile: dict[str, Any],
    feedback: dict[int, dict[str, Any]],
) -> dict[str, Any]:
    """Merge explicit local played/completed marks into an in-memory profile.

    The Geometry Dash save is never modified. Manually completed levels also
    count toward progression and skill evidence when GDDL metadata is cached.
    """
    completed = {int(value) for value in profile.get("online_completed_ids", [])}
    played = {int(value) for value in profile.get("played_online_ids", [])} | completed
    for raw_id, record in feedback.items():
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id <= 0 or not isinstance(record, dict):
            continue
        status = record.get("status")
        if status in STATUSES:
            played.add(level_id)
        if status == "completed":
            completed.add(level_id)
    return {
        **profile,
        "online_completed_ids": sorted(completed),
        "played_online_ids": sorted(played),
    }
