"""Read and cache public GDDL level metadata and community skill tags.

GD Next targets GDDL API v4. The upstream Geode integration identifies the
v4 switch as 2026-12-21 and uses /api/levels/{id} plus /tags, with `tagId`.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlencode

GDDL_BASE_URL = "https://gdladder.com/api"
GDDL_API_VERSION = "v4"
REQUEST_INTERVAL_SECONDS = 0.75  # 80 requests/minute, below the published 100/minute limit.
USER_AGENT = "GD-Next/0.4.0 (Geometry Dash progression analyzer)"

# IDs confirmed by the upstream Geode GDDL integration's Skillsets list.
TAG_NAMES: dict[int, str] = {
    1: "cube", 2: "ship", 3: "ball", 4: "ufo", 5: "wave", 6: "robot", 7: "spider",
    8: "nerve_control", 9: "memory", 10: "learny", 11: "duals", 12: "chokepoints",
    13: "high_cps", 14: "timings", 15: "flow", 16: "overall", 17: "gimmicky",
    18: "fast_paced", 19: "slow_paced", 20: "swing",
}
TAG_LABELS = {key: key.replace("_", " ").title() for key in TAG_NAMES.values()}


class GDDLError(ValueError):
    """Raised when GDDL is unavailable or returns an unexpected response."""


class GDDLNotFound(GDDLError):
    """Raised when GDDL has no record for the requested level ID."""


def _first(mapping: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        value = mapping.get(key)
        if value is not None and value != "":
            return value
    return None


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _positive_int(value: Any) -> int | None:
    number = _number(value)
    if number is None:
        return None
    result = int(number)
    return result if result >= 0 else None


def _unwrap_level(payload: Any) -> dict[str, Any]:
    if not isinstance(payload, dict):
        raise GDDLError("GDDL level response must be a JSON object.")
    nested = payload.get("data")
    if isinstance(nested, dict):
        payload = nested
    return payload


def parse_level_payload(payload: Any, requested_level_id: int) -> dict[str, Any]:
    """Normalize a GDDL v4 level response into GD Next's stable cache shape."""
    raw = _unwrap_level(payload)
    meta = _first(raw, "Meta", "meta", "metadata")
    if not isinstance(meta, dict):
        meta = {}

    raw_id = _first(raw, "levelId", "id", "ID", "levelID")
    level_id = _positive_int(raw_id) or requested_level_id
    rating = _number(_first(raw, "rating", "Rating"))
    default_rating = _number(_first(raw, "defaultRating", "DefaultRating"))
    if rating is None or rating <= 0:
        rating = default_rating if default_rating and default_rating > 0 else None

    publisher = _first(raw, "publisherName", "creator", "Publisher")
    if publisher is None:
        publisher = _first(meta, "publisherName", "creator", "Publisher", "publisher")
    if isinstance(publisher, dict):
        publisher = _first(publisher, "name", "Name")

    name = _first(raw, "name", "Name", "levelName")
    if name is None:
        name = _first(meta, "name", "Name", "levelName")

    difficulty = _first(meta, "difficulty", "Difficulty")
    if difficulty is None:
        difficulty = _first(raw, "difficulty", "Difficulty")

    return {
        "level_id": level_id,
        "name": str(name) if name else None,
        "rating": rating,
        "default_rating": default_rating,
        "rating_count": _positive_int(_first(raw, "ratingCount", "RatingCount")),
        "enjoyment": _number(_first(raw, "enjoyment", "Enjoyment")),
        "enjoyment_count": _positive_int(_first(raw, "enjoymentCount", "EnjoymentCount")),
        "deviation": _number(_first(raw, "deviation", "Deviation")),
        "difficulty": str(difficulty) if difficulty else None,
        "creator": str(publisher) if publisher else None,
    }


def parse_tags_payload(payload: Any) -> tuple[dict[str, float], dict[str, int]]:
    """Normalize community skill votes to tag shares that sum to 1.0."""
    if isinstance(payload, dict):
        payload = _first(payload, "data", "tags", "items")
    if not isinstance(payload, list):
        raise GDDLError("GDDL tags response must be a JSON array.")

    counts: dict[str, int] = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        tag_id = _positive_int(_first(item, "tagId", "TagID", "tagID"))
        votes = _positive_int(_first(item, "ReactCount", "reactCount", "react_count"))
        if tag_id is None or votes is None or votes <= 0:
            continue
        name = TAG_NAMES.get(tag_id)
        if name is None:
            continue
        counts[name] = counts.get(name, 0) + votes

    total = sum(counts.values())
    shares = {name: votes / total for name, votes in counts.items()} if total else {}
    return shares, counts


class GDDLClient:
    """Small rate-limited client for public GDDL v4 level endpoints."""

    def __init__(
        self,
        base_url: str = GDDL_BASE_URL,
        min_interval: float = REQUEST_INTERVAL_SECONDS,
        timeout: float = 25.0,
        opener: Callable[..., Any] | None = None,
        sleeper: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        max_retries: int = 4,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.min_interval = max(0.0, min_interval)
        self.timeout = timeout
        self.opener = opener or urllib.request.urlopen
        self.sleeper = sleeper
        self.clock = clock
        self.max_retries = max(0, max_retries)
        self._last_request_started: float | None = None

    def _wait_for_slot(self) -> None:
        now = self.clock()
        if self._last_request_started is not None:
            remaining = self.min_interval - (now - self._last_request_started)
            if remaining > 0:
                self.sleeper(remaining)
        self._last_request_started = self.clock()

    def _get_json(self, path: str) -> Any:
        url = f"{self.base_url}/{path.lstrip('/')}"
        request = urllib.request.Request(
            url, headers={"Accept": "application/json", "User-Agent": USER_AGENT}, method="GET"
        )
        last_error: Exception | None = None

        for attempt in range(self.max_retries + 1):
            self._wait_for_slot()
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    body = response.read()
                return json.loads(body.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 404:
                    raise GDDLNotFound(f"GDDL has no record for {path}.") from exc
                last_error = exc
                if exc.code != 429 and not 500 <= exc.code <= 599:
                    raise GDDLError(f"GDDL request failed ({exc.code}) for {path}.") from exc
                if attempt >= self.max_retries:
                    break
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
                self.sleeper(self._retry_delay(retry_after, attempt))
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = exc
                if attempt >= self.max_retries:
                    break
                self.sleeper(min(2 ** attempt, 30))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise GDDLError(f"GDDL returned invalid JSON for {path}.") from exc

        raise GDDLError(f"GDDL request failed for {path}: {last_error}") from last_error

    @staticmethod
    def _retry_delay(retry_after: str | None, attempt: int) -> float:
        if retry_after:
            try:
                return max(0.0, min(float(retry_after), 120.0))
            except ValueError:
                try:
                    target = parsedate_to_datetime(retry_after)
                    if target.tzinfo is None:
                        target = target.replace(tzinfo=timezone.utc)
                    return max(0.0, min((target - datetime.now(timezone.utc)).total_seconds(), 120.0))
                except (TypeError, ValueError, OverflowError):
                    pass
        return float(min(2 ** attempt, 30))

    def fetch_level(self, level_id: int) -> dict[str, Any]:
        """Fetch one level's public rating metadata and community skill tags."""
        raw_level = self._get_json(f"levels/{level_id}")
        metadata = parse_level_payload(raw_level, level_id)
        raw_tags = self._get_json(f"levels/{level_id}/tags")
        tags, tag_votes = parse_tags_payload(raw_tags)
        metadata.update({
            "tags": tags,
            "tag_votes": tag_votes,
            "available": True,
            "api_version": GDDL_API_VERSION,
            "synced_at": datetime.now(timezone.utc).isoformat(),
        })
        return metadata

    def search_levels(self, page: int = 0, limit: int = 25) -> dict[str, Any]:
        """Search public rated solo demons using GDDL v4 pagination.

        The upstream Geode integration uses /levels?page=...&limit=25 with
        top-level data/total fields and levelId identifiers. Solo mode is the
        API default, so no mode override is sent.
        """
        if page < 0:
            raise ValueError("GDDL search page must be non-negative.")
        page_size = min(25, max(1, int(limit)))
        params = {
            "page": page,
            "limit": page_size,
            "sort": "popularity",
            "sortDirection": "desc",
            "excludeUnrated": "true",
        }
        payload = self._get_json(f"levels?{urlencode(params)}")
        if not isinstance(payload, dict):
            raise GDDLError("GDDL search response must be a JSON object.")
        raw_items = payload.get("data")
        total = _positive_int(payload.get("total"))
        if not isinstance(raw_items, list) or total is None:
            raise GDDLError("GDDL search response must contain a data array and numeric total.")

        level_ids: list[int] = []
        seen: set[int] = set()
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            level_id = _positive_int(_first(item, "levelId", "id"))
            if level_id is not None and level_id > 3 and level_id not in seen:
                level_ids.append(level_id)
                seen.add(level_id)
        return {
            "page": page,
            "page_size": page_size,
            "item_count": len(raw_items),
            "total": total,
            "level_ids": level_ids,
        }


def load_gddl_discovery_ids(path: str | Path) -> list[int]:
    """Load unique IDs from the bounded public GDDL discovery cache."""
    file_path = Path(path)
    if not file_path.exists():
        return []
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GDDLError(f"Could not read the GDDL discovery cache at {file_path}: {exc}") from exc
    raw_ids = payload.get("candidate_ids") if isinstance(payload, dict) else None
    if not isinstance(raw_ids, list):
        raise GDDLError(f"GDDL discovery cache {file_path} has no 'candidate_ids' array.")
    result: list[int] = []
    seen: set[int] = set()
    for raw_id in raw_ids:
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id > 3 and level_id not in seen:
            result.append(level_id)
            seen.add(level_id)
    return result


def sync_gddl_discovery_catalog(
    cache_path: str | Path,
    *,
    max_candidates: int = 250,
    page_size: int = 25,
    client: GDDLClient | Any | None = None,
    force: bool = False,
    progress: Callable[[int, int, int], None] | None = None,
) -> dict[str, Any]:
    """Resume a bounded, popularity-sorted sample of rated GDDL solo demons.

    This collects IDs only. Level metadata and skill tags are fetched separately
    through the normal GDDL level endpoints. No player save or profile is used.
    """
    if max_candidates < 1:
        raise ValueError("max_candidates must be positive.")
    if page_size < 1:
        raise ValueError("page_size must be positive.")
    path = Path(cache_path)
    if path.exists() and not force:
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GDDLError(f"Could not read existing GDDL discovery cache {path}: {exc}") from exc
        if not isinstance(stored, dict) or not isinstance(stored.get("candidate_ids", []), list):
            raise GDDLError(f"Existing GDDL discovery cache {path} has an invalid format.")
    else:
        stored = {}

    candidate_ids = load_gddl_discovery_ids(path) if path.exists() and not force else []
    seen = set(candidate_ids)
    next_page = max(0, int(stored.get("next_page", 0) or 0))
    remote_total = _positive_int(stored.get("remote_total"))
    remote_exhausted = bool(stored.get("remote_exhausted", False))
    active_client = client or GDDLClient()
    pages_fetched = 0
    newly_discovered: list[int] = []

    while len(candidate_ids) < max_candidates and not remote_exhausted:
        result = active_client.search_levels(page=next_page, limit=page_size)
        remote_total = result["total"]
        page_ids = result["level_ids"]
        previous_count = len(candidate_ids)
        for level_id in page_ids:
            if level_id not in seen:
                candidate_ids.append(level_id)
                newly_discovered.append(level_id)
                seen.add(level_id)
        pages_fetched += 1
        next_page += 1
        remote_exhausted = (
            result["item_count"] < result["page_size"]
            or next_page * result["page_size"] >= remote_total
        )
        _atomic_write_json(path, {
            "source": "GDDL API v4 /levels",
            "query": {
                "sort": "popularity",
                "sort_direction": "desc",
                "exclude_unrated": True,
                "mode": "solo (API default)",
            },
            "synced_at": datetime.now(timezone.utc).isoformat(),
            "page_size": result["page_size"],
            "next_page": next_page,
            "remote_total": remote_total,
            "candidate_ids": candidate_ids,
            "remote_exhausted": remote_exhausted,
            "sample_limit_reached": len(candidate_ids) >= max_candidates,
        })
        if progress:
            progress(next_page - 1, result["item_count"], len(candidate_ids) - previous_count)

    if not path.exists():
        _atomic_write_json(path, {
            "source": "GDDL API v4 /levels",
            "query": {
                "sort": "popularity",
                "sort_direction": "desc",
                "exclude_unrated": True,
                "mode": "solo (API default)",
            },
            "synced_at": datetime.now(timezone.utc).isoformat(),
            "page_size": min(25, max(1, int(page_size))),
            "next_page": next_page,
            "remote_total": remote_total,
            "candidate_ids": candidate_ids,
            "remote_exhausted": remote_exhausted,
            "sample_limit_reached": len(candidate_ids) >= max_candidates,
        })

    return {
        "source": "GDDL API v4 /levels",
        "candidate_count": len(candidate_ids),
        "new_candidates": len(newly_discovered),
        "candidate_ids": candidate_ids,
        "pages_fetched": pages_fetched,
        "remote_total": remote_total,
        "remote_exhausted": remote_exhausted,
        "sample_limit_reached": len(candidate_ids) >= max_candidates,
        "complete_remote_catalog": remote_exhausted,
    }


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    temporary.replace(path)


def load_gddl_catalog(path: str | Path) -> dict[str, dict[str, Any]]:
    """Load normalized cached GDDL level records."""
    file_path = Path(path)
    if not file_path.exists():
        return {}
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise GDDLError(f"Could not read the GDDL cache at {file_path}: {exc}") from exc
    levels = payload.get("levels") if isinstance(payload, dict) else None
    if not isinstance(levels, dict):
        raise GDDLError(f"GDDL cache {file_path} has no 'levels' object.")
    return {str(key): value for key, value in levels.items() if isinstance(value, dict)}


def sync_gddl_catalog(
    tiers: list[dict[str, Any]],
    cache_path: str | Path,
    *,
    force: bool = False,
    max_age_days: int = 14,
    limit: int | None = None,
    client: GDDLClient | Any | None = None,
    progress: Callable[[int, int, int], None] | None = None,
    extra_level_ids: list[int] | None = None,
    priority_level_ids: list[int] | None = None,
    discovery_level_ids: list[int] | None = None,
) -> dict[str, Any]:
    """Enrich completed, active-tier, and curated IDs plus optional discovery IDs.

    Completed IDs and active GDDP tiers are fetched first. The remaining
    curated GDDP list is completed before the optional outside-GDDP discovery
    sample. The cache is atomically updated after every level and resumes safely.
    """
    path = Path(cache_path)
    if path.exists():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise GDDLError(f"Could not read existing GDDL cache {path}: {exc}") from exc
        if not isinstance(stored, dict) or not isinstance(stored.get("levels", {}), dict):
            raise GDDLError(f"Existing GDDL cache {path} has an invalid format.")
    else:
        stored = {"source": "GDDL API", "api_version": GDDL_API_VERSION, "levels": {}}

    levels: dict[str, Any] = stored.setdefault("levels", {})
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(days=max(0, max_age_days))
    gddp_ordered_ids: list[int] = []
    gddp_seen: set[int] = set()
    for tier in tiers:
        for raw_id in tier.get("level_ids", []):
            try:
                level_id = int(raw_id)
            except (TypeError, ValueError, OverflowError):
                continue
            if level_id > 0 and level_id not in gddp_seen:
                gddp_ordered_ids.append(level_id)
                gddp_seen.add(level_id)

    completed_ordered_ids: list[int] = []
    completed_seen: set[int] = set()
    for raw_id in extra_level_ids or []:
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id > 0 and level_id not in completed_seen:
            completed_ordered_ids.append(level_id)
            completed_seen.add(level_id)

    priority_ordered_ids: list[int] = []
    priority_seen: set[int] = set()
    for raw_id in priority_level_ids or []:
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id > 0 and level_id not in priority_seen:
            priority_ordered_ids.append(level_id)
            priority_seen.add(level_id)

    discovery_ordered_ids: list[int] = []
    discovery_seen: set[int] = set()
    for raw_id in discovery_level_ids or []:
        try:
            level_id = int(raw_id)
        except (TypeError, ValueError, OverflowError):
            continue
        if level_id > 0 and level_id not in discovery_seen:
            discovery_ordered_ids.append(level_id)
            discovery_seen.add(level_id)

    # Complete the curated GDDP dataset before fetching outside-GDDP discovery.
    ordered_ids: list[int] = []
    seen: set[int] = set()
    for level_id in completed_ordered_ids + priority_ordered_ids + gddp_ordered_ids + discovery_ordered_ids:
        if level_id not in seen:
            ordered_ids.append(level_id)
            seen.add(level_id)

    pending: list[int] = []
    for level_id in ordered_ids:
        current = levels.get(str(level_id))
        stale = True
        if isinstance(current, dict) and not force:
            stamp = current.get("synced_at")
            try:
                parsed = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                stale = parsed < cutoff
            except (TypeError, ValueError):
                stale = True
        if stale:
            pending.append(level_id)

    total_pending = len(pending)
    selected = pending if limit is None else pending[: max(0, limit)]
    active_client = client or GDDLClient()
    updated = 0
    missing = 0

    for index, level_id in enumerate(selected, start=1):
        if progress:
            progress(index, len(selected), level_id)
        try:
            record = active_client.fetch_level(level_id)
        except GDDLNotFound as exc:
            record = {
                "level_id": level_id,
                "available": False,
                "error": str(exc),
                "api_version": GDDL_API_VERSION,
                "synced_at": now.isoformat(),
            }
            missing += 1
        except GDDLError:
            _atomic_write_json(path, {
                "source": "GDDL API v4", "api_version": GDDL_API_VERSION,
                "synced_at": datetime.now(timezone.utc).isoformat(), "levels": levels,
            })
            raise
        levels[str(level_id)] = record
        updated += 1
        _atomic_write_json(path, {
            "source": "GDDL API v4", "api_version": GDDL_API_VERSION,
            "synced_at": datetime.now(timezone.utc).isoformat(), "levels": levels,
        })

    complete = len(selected) == total_pending
    metadata = {
        "source": "GDDL API v4",
        "api_version": GDDL_API_VERSION,
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "gddp_level_ids": len(gddp_ordered_ids),
        "completed_level_ids": len(completed_ordered_ids),
        "additional_completed_level_ids": len(completed_seen - gddp_seen),
        "priority_level_ids": len(priority_ordered_ids),
        "additional_priority_level_ids": len(priority_seen - gddp_seen),
        "discovery_level_ids": len(discovery_ordered_ids),
        "additional_discovery_level_ids": len(discovery_seen - gddp_seen - completed_seen - priority_seen),
        "total_target_level_ids": len(ordered_ids),
        "pending_before_run": total_pending,
        "updated_this_run": updated,
        "not_found": missing,
        "cached_levels": len(levels),
        "remaining_stale": max(0, total_pending - updated),
        "complete": complete,
    }
    _atomic_write_json(path, {**metadata, "levels": levels})
    return metadata
