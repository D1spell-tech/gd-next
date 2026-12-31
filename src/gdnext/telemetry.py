"""Local importer and analytics for Practice Coach / Geode attempt telemetry."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from statistics import median, quantiles
from typing import Any

from .gddl import TAG_LABELS


class TelemetryError(ValueError):
    """Raised when a telemetry export is invalid or its local archive is unavailable."""


SOURCE_ID = "practice-coach"
SUPPORTED_SCHEMA_VERSION = 1
MAX_EXPORT_BYTES = 50 * 1024 * 1024
MAX_LEVELS = 20_000
MAX_ATTEMPTS = 500_000
LEVEL_TYPES = {"main", "online", "local"}


def _integer(value: Any, label: str, minimum: int = 0) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TelemetryError(f"{label} must be an integer.") from exc
    if result < minimum:
        raise TelemetryError(f"{label} must be at least {minimum}.")
    return result


def _percent(value: Any, label: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TelemetryError(f"{label} must be a percentage from 0 to 100.") from exc
    if not math.isfinite(result) or not 0 <= result <= 100:
        raise TelemetryError(f"{label} must be a finite percentage from 0 to 100.")
    return result


def _parse_export(payload: Any) -> list[dict[str, Any]]:
    if not isinstance(payload, dict):
        raise TelemetryError("Telemetry export root must be a JSON object.")

    # Geode's Mod::setSavedValue stores custom values under their named key
    # inside saved.json. Practice Coach uses the key "stats". Also accept the
    # extracted stats object directly for users who exported only that value.
    if "v" not in payload and isinstance(payload.get("stats"), dict):
        payload = payload["stats"]

    if payload.get("v") != SUPPORTED_SCHEMA_VERSION:
        version = payload.get("v")
        raise TelemetryError(f"Unsupported Practice Coach export version {version!r}; expected v=1.")
    raw_levels = payload.get("levels")
    if not isinstance(raw_levels, dict):
        raise TelemetryError("Practice Coach export must contain a 'levels' object.")
    if len(raw_levels) > MAX_LEVELS:
        raise TelemetryError(f"Export contains more than {MAX_LEVELS} levels.")

    parsed: list[dict[str, Any]] = []
    attempt_total = 0
    for raw_key, raw_level in raw_levels.items():
        level_key = str(raw_key).strip()
        if not level_key or len(level_key) > 160 or not isinstance(raw_level, dict):
            raise TelemetryError("Each level must have a valid key and JSON object.")
        level_type = str(raw_level.get("type") or level_key.split(":", 1)[0]).lower()
        if level_type not in LEVEL_TYPES:
            raise TelemetryError(f"Level {level_key!r} has unsupported type {level_type!r}.")
        level_id = _integer(raw_level.get("id", 0), f"{level_key}.id")
        if level_type in {"main", "online"} and level_id <= 0:
            raise TelemetryError(f"{level_key} needs a positive level ID.")
        raw_attempts = raw_level.get("att", [])
        if not isinstance(raw_attempts, list):
            raise TelemetryError(f"{level_key}.att must be an array.")
        attempt_total += len(raw_attempts)
        if attempt_total > MAX_ATTEMPTS:
            raise TelemetryError(f"Export contains more than {MAX_ATTEMPTS} attempt records.")

        attempts: list[dict[str, Any]] = []
        seen: set[int] = set()
        for position, raw in enumerate(raw_attempts, start=1):
            if not isinstance(raw, dict):
                raise TelemetryError(f"{level_key}.att[{position - 1}] must be an object.")
            index = _integer(raw.get("i"), f"{level_key}.att[{position - 1}].i", 1)
            if index in seen:
                raise TelemetryError(f"{level_key} contains duplicate attempt index {index}.")
            seen.add(index)
            start = _percent(raw.get("s", 0), f"{level_key} attempt {index} start")
            end = _percent(raw.get("d", 0), f"{level_key} attempt {index} end")
            completed = bool(raw.get("c", False))
            abandoned = bool(raw.get("ab", False))
            if completed and abandoned:
                raise TelemetryError(f"{level_key} attempt {index} cannot be complete and abandoned.")
            outcome = "completed" if completed else "abandoned" if abandoned else "death"
            if completed:
                end = 100.0
            attempts.append({
                "attempt_index": index,
                "start_percent": start,
                "end_percent": end,
                "outcome": outcome,
                "practice_mode": bool(raw.get("p", False)),
                "timestamp_ms": _integer(raw.get("t", 0), f"{level_key} attempt {index} timestamp"),
            })

        declared_attempts = _integer(raw_level.get("tot", len(attempts)), f"{level_key}.tot")
        declared_completions = _integer(raw_level.get("comp", 0), f"{level_key}.comp")
        declared_full = _integer(raw_level.get("full", 0), f"{level_key}.full")
        parsed.append({
            "level_key": level_key,
            "level_id": level_id,
            "level_type": level_type,
            "name": str(raw_level.get("name") or "")[:256],
            "total_attempts": max(declared_attempts, len(attempts)),
            "total_completions": max(
                declared_completions,
                sum(1 for item in attempts if item["outcome"] == "completed"),
            ),
            "full_run_attempts": max(
                declared_full,
                sum(1 for item in attempts if item["start_percent"] <= 0.5),
            ),
            "best_percent": max(
                _percent(raw_level.get("best", 0), f"{level_key}.best"),
                max((item["end_percent"] for item in attempts), default=0.0),
            ),
            "last_played_ms": max(
                _integer(raw_level.get("lp", 0), f"{level_key}.lp"),
                max((item["timestamp_ms"] for item in attempts), default=0),
            ),
            "attempts": attempts,
        })
    return parsed


def _open_database(path: str | Path) -> sqlite3.Connection:
    database_path = Path(path)
    try:
        database_path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(database_path, timeout=15.0)
        connection.row_factory = sqlite3.Row
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS telemetry_imports (
                source_id TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                imported_at TEXT NOT NULL,
                schema_version INTEGER NOT NULL,
                level_count INTEGER NOT NULL,
                attempt_count INTEGER NOT NULL,
                PRIMARY KEY (source_id, content_sha256)
            );
            CREATE TABLE IF NOT EXISTS telemetry_levels (
                source_id TEXT NOT NULL,
                level_key TEXT NOT NULL,
                level_id INTEGER NOT NULL,
                level_type TEXT NOT NULL,
                name TEXT NOT NULL,
                total_attempts INTEGER NOT NULL,
                total_completions INTEGER NOT NULL,
                full_run_attempts INTEGER NOT NULL,
                best_percent REAL NOT NULL,
                last_played_ms INTEGER NOT NULL,
                PRIMARY KEY (source_id, level_key)
            );
            CREATE TABLE IF NOT EXISTS telemetry_attempts (
                source_id TEXT NOT NULL,
                level_key TEXT NOT NULL,
                attempt_index INTEGER NOT NULL,
                start_percent REAL NOT NULL,
                end_percent REAL NOT NULL,
                outcome TEXT NOT NULL CHECK (outcome IN ('death', 'completed', 'abandoned')),
                practice_mode INTEGER NOT NULL,
                timestamp_ms INTEGER NOT NULL,
                PRIMARY KEY (source_id, level_key, attempt_index)
            );
            CREATE INDEX IF NOT EXISTS idx_telemetry_attempts_time
                ON telemetry_attempts(source_id, level_key, timestamp_ms);
            """
        )
        return connection
    except (OSError, sqlite3.Error) as exc:
        raise TelemetryError(f"Could not open local telemetry database {database_path}: {exc}") from exc


def import_practice_coach_export(export_path: str | Path, database_path: str | Path) -> dict[str, Any]:
    """Import a Practice Coach v1 saved.json export into the local SQLite archive."""
    path = Path(export_path).expanduser()
    try:
        if path.stat().st_size > MAX_EXPORT_BYTES:
            raise TelemetryError("Telemetry export exceeds the 50 MB safety limit.")
        raw_bytes = path.read_bytes()
    except TelemetryError:
        raise
    except OSError as exc:
        raise TelemetryError(f"Could not read telemetry export {path}: {exc}") from exc
    digest = hashlib.sha256(raw_bytes).hexdigest()
    try:
        payload = json.loads(raw_bytes.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TelemetryError(f"Telemetry export {path} is not valid UTF-8 JSON: {exc}") from exc
    levels = _parse_export(payload)
    incoming_attempts = sum(len(item["attempts"]) for item in levels)

    connection = _open_database(database_path)
    try:
        existing = connection.execute(
            "SELECT 1 FROM telemetry_imports WHERE source_id=? AND content_sha256=?",
            (SOURCE_ID, digest),
        ).fetchone()
        if existing:
            return {
                "source": SOURCE_ID, "schema_version": 1, "levels_seen": len(levels),
                "attempts_seen": incoming_attempts, "attempts_added": 0,
                "attempts_already_present": incoming_attempts, "already_imported": True,
                "sha256": digest,
            }

        attempts_added = 0
        imported_at = datetime.now(timezone.utc).isoformat()
        with connection:
            for level in levels:
                connection.execute(
                    """
                    INSERT INTO telemetry_levels (
                        source_id, level_key, level_id, level_type, name,
                        total_attempts, total_completions, full_run_attempts,
                        best_percent, last_played_ms
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(source_id, level_key) DO UPDATE SET
                        level_id=excluded.level_id,
                        level_type=excluded.level_type,
                        name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE telemetry_levels.name END,
                        total_attempts=MAX(telemetry_levels.total_attempts, excluded.total_attempts),
                        total_completions=MAX(telemetry_levels.total_completions, excluded.total_completions),
                        full_run_attempts=MAX(telemetry_levels.full_run_attempts, excluded.full_run_attempts),
                        best_percent=MAX(telemetry_levels.best_percent, excluded.best_percent),
                        last_played_ms=MAX(telemetry_levels.last_played_ms, excluded.last_played_ms)
                    """,
                    (
                        SOURCE_ID, level["level_key"], level["level_id"], level["level_type"],
                        level["name"], level["total_attempts"], level["total_completions"],
                        level["full_run_attempts"], level["best_percent"], level["last_played_ms"],
                    ),
                )
                for item in level["attempts"]:
                    cursor = connection.execute(
                        """
                        INSERT OR IGNORE INTO telemetry_attempts (
                            source_id, level_key, attempt_index, start_percent, end_percent,
                            outcome, practice_mode, timestamp_ms
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            SOURCE_ID, level["level_key"], item["attempt_index"],
                            item["start_percent"], item["end_percent"], item["outcome"],
                            int(item["practice_mode"]), item["timestamp_ms"],
                        ),
                    )
                    attempts_added += max(0, cursor.rowcount)
            connection.execute(
                """
                INSERT INTO telemetry_imports (
                    source_id, content_sha256, imported_at, schema_version, level_count, attempt_count
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (SOURCE_ID, digest, imported_at, 1, len(levels), incoming_attempts),
            )
    except sqlite3.Error as exc:
        connection.rollback()
        raise TelemetryError(f"Could not import telemetry into the local archive: {exc}") from exc
    finally:
        connection.close()

    return {
        "source": SOURCE_ID, "schema_version": 1, "levels_seen": len(levels),
        "attempts_seen": incoming_attempts, "attempts_added": attempts_added,
        "attempts_already_present": incoming_attempts - attempts_added,
        "already_imported": False, "sha256": digest,
    }


def _normal_run_consistency(normal_attempts: list[dict[str, Any]]) -> dict[str, Any]:
    """Summarize repeatability from recent retained normal-mode full runs.

    Practice attempts, abandoned runs, and checkpoint starts are excluded. The
    score is 100 minus the interquartile range of end progress, in percentage
    points; it describes repeatability, not skill, difficulty, or success rate.
    """
    full_runs = sorted(
        (
            item for item in normal_attempts
            if item["start_percent"] <= 0.5
            and item["outcome"] in {"death", "completed"}
        ),
        key=lambda item: (item["timestamp_ms"], item["attempt_index"]),
    )
    sample = full_runs[-20:]
    result: dict[str, Any] = {
        "normal_full_run_attempts": len(full_runs),
        "normal_full_run_sample_size": len(sample),
        "normal_full_run_median_reach_percent": None,
        "normal_full_run_iqr": None,
        "normal_run_consistency_score": None,
    }
    if len(sample) < 5:
        return result

    reaches = [float(item["end_percent"]) for item in sample]
    quartiles = quantiles(reaches, n=4, method="inclusive")
    interquartile_range = max(0.0, quartiles[2] - quartiles[0])
    result.update({
        "normal_full_run_median_reach_percent": round(median(reaches), 1),
        "normal_full_run_iqr": round(interquartile_range, 1),
        "normal_run_consistency_score": round(max(0.0, 100.0 - interquartile_range), 1),
    })
    return result


def _summarize_level(row: sqlite3.Row, attempts: list[dict[str, Any]]) -> dict[str, Any]:
    all_deaths = [item for item in attempts if item["outcome"] == "death"]
    completions = [item for item in attempts if item["outcome"] == "completed"]
    abandons = [item for item in attempts if item["outcome"] == "abandoned"]
    normal_attempts = [item for item in attempts if not item["practice_mode"]]
    practice_attempts = [item for item in attempts if item["practice_mode"]]
    cold_attempts = [item for item in attempts if item["start_percent"] <= 0.5]

    def calculate_hotspots(
        source_attempts: list[dict[str, Any]],
        *,
        min_deaths: int,
    ) -> list[dict[str, Any]]:
        reached = [0] * 20
        death_bins = [0] * 20
        for attempt in source_attempts:
            start = attempt["start_percent"]
            end = attempt["end_percent"]
            for index in range(20):
                lower = float(index * 5)
                if start <= lower and end >= lower:
                    reached[index] += 1
            if attempt["outcome"] == "death":
                index = min(19, max(0, math.ceil(end / 5.0) - 1))
                death_bins[index] += 1

        hotspots = []
        for index, death_count in enumerate(death_bins):
            reached_count = reached[index]
            if death_count < min_deaths or reached_count < 3:
                continue
            hotspots.append({
                "start_percent": index * 5,
                "end_percent": (index + 1) * 5,
                "deaths": death_count,
                "reached": reached_count,
                "death_rate": round(death_count / reached_count, 3),
            })
        hotspots.sort(
            key=lambda item: (-item["death_rate"], -item["deaths"], item["start_percent"])
        )
        return hotspots[:5]

    normal_completions = [
        item for item in completions if not item["practice_mode"]
    ]
    consistency = _normal_run_consistency(normal_attempts)
    recent = sorted(
        attempts,
        key=lambda item: (item["timestamp_ms"], item["attempt_index"]),
        reverse=True,
    )[:10]
    return {
        "source": row["source_id"],
        "level_key": row["level_key"],
        "level_id": int(row["level_id"]),
        "level_type": row["level_type"],
        "name": row["name"],
        "total_attempts": int(row["total_attempts"]),
        "total_completions": int(row["total_completions"]),
        "full_run_attempts": int(row["full_run_attempts"]),
        "best_percent": float(row["best_percent"]),
        "normal_best_percent": max(
            (item["end_percent"] for item in normal_attempts),
            default=0.0,
        ),
        "last_played_ms": int(row["last_played_ms"]),
        "recorded_attempts": len(attempts),
        "deaths": len(all_deaths),
        "normal_deaths": sum(1 for item in normal_attempts if item["outcome"] == "death"),
        "completions": len(completions),
        "normal_completions": len(normal_completions),
        "abandons": len(abandons),
        "practice_attempts": len(practice_attempts),
        "normal_attempts": len(normal_attempts),
        **consistency,
        "cold_attempts": len(cold_attempts),
        "cold_best_reach": max(
            (item["end_percent"] for item in cold_attempts),
            default=0.0,
        ),
        "hotspots": calculate_hotspots(attempts, min_deaths=1),
        "normal_hotspots": calculate_hotspots(normal_attempts, min_deaths=2),
        "recent_attempts": recent,
    }


def load_telemetry_map(database_path: str | Path) -> dict[str, dict[str, Any]]:
    """Read the local telemetry archive and compute per-level attempt summaries."""
    connection = _open_database(database_path)
    try:
        level_rows = connection.execute(
            "SELECT * FROM telemetry_levels ORDER BY last_played_ms DESC, level_key"
        ).fetchall()
        attempt_rows = connection.execute(
            """
            SELECT source_id, level_key, attempt_index, start_percent, end_percent,
                   outcome, practice_mode, timestamp_ms
            FROM telemetry_attempts
            ORDER BY source_id, level_key, timestamp_ms, attempt_index
            """
        ).fetchall()
    except sqlite3.Error as exc:
        raise TelemetryError(f"Could not read local telemetry archive: {exc}") from exc
    finally:
        connection.close()

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in attempt_rows:
        key = (row["source_id"], row["level_key"])
        grouped.setdefault(key, []).append({
            "attempt_index": int(row["attempt_index"]),
            "start_percent": float(row["start_percent"]),
            "end_percent": float(row["end_percent"]),
            "outcome": row["outcome"],
            "practice_mode": bool(row["practice_mode"]),
            "timestamp_ms": int(row["timestamp_ms"]),
        })
    result = {}
    for row in level_rows:
        key = (row["source_id"], row["level_key"])
        result[f"{key[0]}:{key[1]}"] = _summarize_level(row, grouped.get(key, []))
    return result


def summarize_telemetry(telemetry: dict[str, dict[str, Any]]) -> dict[str, int]:
    return {
        "levels": len(telemetry),
        "lifetime_attempts": sum(int(item["total_attempts"]) for item in telemetry.values()),
        "recorded_attempts": sum(int(item["recorded_attempts"]) for item in telemetry.values()),
        "deaths": sum(int(item["deaths"]) for item in telemetry.values()),
        "completions": sum(int(item["completions"]) for item in telemetry.values()),
        "abandons": sum(int(item["abandons"]) for item in telemetry.values()),
        "practice_attempts": sum(int(item["practice_attempts"]) for item in telemetry.values()),
    }


def build_telemetry_consistency(
    telemetry: dict[str, dict[str, Any]],
    limit: int = 10,
) -> dict[str, Any]:
    """Aggregate descriptive run-repeatability statistics from online levels.

    Only levels with at least five retained normal-mode full-run outcomes qualify.
    Each level contributes one score to the aggregate median, regardless of how
    many attempts it has, so heavily played levels cannot dominate the summary.
    """
    if limit < 1:
        limit = 0

    per_level: list[dict[str, Any]] = []
    for record in telemetry.values():
        if record.get("level_type") != "online":
            continue
        try:
            score = float(record.get("normal_run_consistency_score"))
            median_reach = float(record.get("normal_full_run_median_reach_percent"))
            iqr = float(record.get("normal_full_run_iqr"))
            sample_size = int(record.get("normal_full_run_sample_size") or 0)
            level_id = int(record.get("level_id") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if (
            level_id <= 0
            or sample_size < 5
            or not all(math.isfinite(value) for value in (score, median_reach, iqr))
        ):
            continue
        per_level.append({
            "level_id": level_id,
            "name": str(record.get("name") or f"Level {level_id}"),
            "sample_size": sample_size,
            "consistency_score": round(max(0.0, min(100.0, score)), 1),
            "median_reach_percent": round(max(0.0, min(100.0, median_reach)), 1),
            "reach_iqr": round(max(0.0, min(100.0, iqr)), 1),
        })

    per_level.sort(
        key=lambda item: (
            item["consistency_score"],
            -item["sample_size"],
            item["level_id"],
        )
    )
    if not per_level:
        return {
            "eligible_levels": 0,
            "normal_full_run_attempts": 0,
            "median_consistency_score": None,
            "median_reach_percent": None,
            "per_level": [],
            "minimum_sample_size": 5,
            "sample_window": 20,
        }

    return {
        "eligible_levels": len(per_level),
        "normal_full_run_attempts": sum(item["sample_size"] for item in per_level),
        "median_consistency_score": round(
            median(item["consistency_score"] for item in per_level), 1
        ),
        "median_reach_percent": round(
            median(item["median_reach_percent"] for item in per_level), 1
        ),
        "per_level": per_level[:limit],
        "minimum_sample_size": 5,
        "sample_window": 20,
    }


def build_telemetry_training_goals(
    telemetry: dict[str, dict[str, Any]],
    gddl_levels: dict[str, dict[str, Any]],
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Find cross-level practice patterns supported by repeated normal-mode hotspots.

    A community tag is only used as broad context for the whole level. A goal is
    emitted only when the same dominant tag appears on at least three distinct
    online levels that each have a repeated 5%-wide normal-mode death interval.
    The tag does not identify the mechanic responsible for deaths in that interval.
    """
    if limit < 1:
        return []

    best_by_level: dict[int, dict[str, Any]] = {}
    for record in telemetry.values():
        if record.get("level_type") != "online":
            continue
        try:
            level_id = int(record.get("level_id") or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id <= 0:
            continue

        level_metadata = gddl_levels.get(str(level_id))
        raw_tags = level_metadata.get("tags") if isinstance(level_metadata, dict) else None
        if not isinstance(raw_tags, dict):
            continue
        clean_tags: dict[str, float] = {}
        for tag, raw_weight in raw_tags.items():
            if tag not in TAG_LABELS:
                continue
            try:
                weight = float(raw_weight)
            except (TypeError, ValueError, OverflowError):
                continue
            if math.isfinite(weight) and weight > 0:
                clean_tags[str(tag)] = weight
        tag_total = sum(clean_tags.values())
        if tag_total <= 0:
            continue
        dominant_tag, dominant_share = min(
            ((tag, weight / tag_total) for tag, weight in clean_tags.items()),
            key=lambda item: (-item[1], item[0]),
        )
        if dominant_share < 0.35:
            continue

        hotspots: list[dict[str, Any]] = []
        for hotspot in record.get("normal_hotspots", []):
            try:
                reached = int(hotspot["reached"])
                deaths = int(hotspot["deaths"])
                death_rate = float(hotspot["death_rate"])
                start_percent = int(hotspot["start_percent"])
                end_percent = int(hotspot["end_percent"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if (
                reached >= 3
                and deaths >= 2
                and math.isfinite(death_rate)
                and 0 <= start_percent < end_percent <= 100
            ):
                hotspots.append({
                    "start_percent": start_percent,
                    "end_percent": end_percent,
                    "deaths": deaths,
                    "reached": reached,
                    "death_rate": max(0.0, min(1.0, death_rate)),
                })
        if not hotspots:
            continue
        hotspot = max(
            hotspots,
            key=lambda item: (
                item["death_rate"],
                item["deaths"],
                item["reached"],
                -item["start_percent"],
            ),
        )
        candidate = {
            "level_id": level_id,
            "name": str(record.get("name") or f"Level {level_id}"),
            "tag": dominant_tag,
            "label": TAG_LABELS[dominant_tag],
            **hotspot,
        }
        previous = best_by_level.get(level_id)
        if previous is None or (
            candidate["death_rate"], candidate["deaths"], candidate["reached"]
        ) > (
            previous["death_rate"], previous["deaths"], previous["reached"]
        ):
            best_by_level[level_id] = candidate

    grouped: dict[str, list[dict[str, Any]]] = {}
    for item in best_by_level.values():
        grouped.setdefault(item["tag"], []).append(item)

    goals: list[dict[str, Any]] = []
    for tag, segments in grouped.items():
        if len(segments) < 3:
            continue
        deaths = sum(item["deaths"] for item in segments)
        reaches = sum(item["reached"] for item in segments)
        ordered_segments = sorted(
            segments,
            key=lambda item: (
                -item["death_rate"],
                -item["deaths"],
                item["level_id"],
            ),
        )
        label = TAG_LABELS[tag]
        goals.append({
            "tag": tag,
            "label": label,
            "supporting_levels": len(segments),
            "deaths": deaths,
            "reaches": reaches,
            "death_rate": round(deaths / reaches, 3) if reaches else 0.0,
            "segments": ordered_segments[:5],
            "interpretation": (
                f"Review repeated sections in these {label}-tagged levels. "
                "The community tag describes each whole level, not the exact mechanic "
                "or skill used in its death interval."
            ),
        })

    goals.sort(
        key=lambda item: (
            -item["death_rate"],
            -item["deaths"],
            -item["supporting_levels"],
            item["tag"],
        )
    )
    return goals[:limit]


def build_telemetry_focus(
    telemetry: dict[str, dict[str, Any]],
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Rank repeatable normal-mode death intervals for optional practice focus.

    A section is surfaced only after at least three retained normal-mode reaches
    and two deaths in the same 5%-wide interval. These are descriptive signals,
    not a diagnosis of a player's mechanical weakness.
    """
    if limit < 1:
        return []
    focus: list[dict[str, Any]] = []
    for record in telemetry.values():
        if record.get("level_type") != "online":
            continue
        for hotspot in record.get("normal_hotspots", []):
            try:
                reached = int(hotspot["reached"])
                deaths = int(hotspot["deaths"])
                death_rate = float(hotspot["death_rate"])
            except (KeyError, TypeError, ValueError, OverflowError):
                continue
            if reached < 3 or deaths < 2 or not math.isfinite(death_rate):
                continue
            focus.append({
                "level_id": int(record["level_id"]),
                "name": str(record.get("name") or f"Level {record['level_id']}"),
                "start_percent": int(hotspot["start_percent"]),
                "end_percent": int(hotspot["end_percent"]),
                "deaths": deaths,
                "reached": reached,
                "death_rate": round(death_rate, 3),
                "attempt_scope": "normal",
            })
    focus.sort(
        key=lambda item: (
            -item["death_rate"],
            -item["deaths"],
            -item["reached"],
            item["level_id"],
            item["start_percent"],
        )
    )
    return focus[:limit]


def merge_telemetry_into_profile(
    profile: dict[str, Any],
    telemetry: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Merge online attempts and retained normal-mode progress into the in-memory profile.

    Practice-mode percentages never advance Finish First progress. The game save
    remains untouched; all changes are applied to a separate profile copy.
    """
    played = {int(value) for value in profile.get("played_online_ids", [])}
    completed = {int(value) for value in profile.get("online_completed_ids", [])}
    played.update(completed)

    progress: dict[int, int] = {}
    raw_progress = profile.get("best_progress", {})
    if isinstance(raw_progress, dict):
        for raw_id, raw_percent in raw_progress.items():
            try:
                level_id = int(raw_id)
                percent = max(0, min(100, int(raw_percent)))
            except (TypeError, ValueError, OverflowError):
                continue
            if level_id > 0:
                progress[level_id] = percent

    for record in telemetry.values():
        if record.get("level_type") != "online":
            continue
        try:
            level_id = int(record.get("level_id") or 0)
            total_attempts = int(record.get("total_attempts") or 0)
            normal_best = float(record.get("normal_best_percent") or 0.0)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id <= 0 or total_attempts <= 0:
            continue
        played.add(level_id)
        if math.isfinite(normal_best):
            progress[level_id] = max(
                progress.get(level_id, 0),
                max(0, min(100, int(round(normal_best)))),
            )
        if int(record.get("normal_completions") or 0) > 0:
            completed.add(level_id)

    return {
        **profile,
        "played_online_ids": sorted(played),
        "online_completed_ids": sorted(completed),
        "best_progress": progress,
    }
