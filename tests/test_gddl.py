import json
from pathlib import Path

from gdnext.gddl import (
    GDDLClient,
    parse_level_payload,
    parse_tags_payload,
    sync_gddl_catalog,
    sync_gddl_discovery_catalog,
)


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self):
        return self.payload


def test_parse_gddl_v4_level_shape():
    parsed = parse_level_payload(
        {
            "levelId": 123,
            "rating": 12.5,
            "defaultRating": 11,
            "ratingCount": 240,
            "enjoyment": 7.3,
            "Meta": {
                "name": "Example Demon",
                "difficulty": "Hard",
                "publisherName": {"name": "Creator"},
            },
        },
        requested_level_id=999,
    )

    assert parsed["level_id"] == 123
    assert parsed["name"] == "Example Demon"
    assert parsed["rating"] == 12.5
    assert parsed["rating_count"] == 240
    assert parsed["creator"] == "Creator"


def test_default_rating_is_used_when_no_community_rating():
    parsed = parse_level_payload(
        {"levelId": 124, "rating": None, "defaultRating": 8},
        requested_level_id=124,
    )
    assert parsed["rating"] == 8


def test_parse_v4_tags_as_normalized_community_shares():
    shares, votes = parse_tags_payload(
        [
            {"tagId": 2, "ReactCount": 30},
            {"tagId": 5, "ReactCount": 10},
            {"tagId": 999, "ReactCount": 100},
            {"tagId": 9, "ReactCount": 0},
        ]
    )
    assert votes == {"ship": 30, "wave": 10}
    assert shares == {"ship": 0.75, "wave": 0.25}


def test_client_uses_current_v4_plural_routes_and_parses_responses():
    requested = []

    def opener(request, timeout):
        requested.append(request.full_url)
        if request.full_url.endswith("/levels/42"):
            return FakeResponse({
                "levelId": 42,
                "rating": 9.5,
                "ratingCount": 20,
                "Meta": {"name": "Level 42"},
            })
        return FakeResponse([
            {"tagId": 2, "ReactCount": 3},
            {"tagId": 14, "ReactCount": 1},
        ])

    client = GDDLClient(min_interval=0, opener=opener, sleeper=lambda _: None)
    record = client.fetch_level(42)

    assert requested == [
        "https://gdladder.com/api/levels/42",
        "https://gdladder.com/api/levels/42/tags",
    ]
    assert record["name"] == "Level 42"
    assert record["tags"] == {"ship": 0.75, "timings": 0.25}
    assert record["api_version"] == "v4"


def test_sync_catalog_persists_each_record_and_skips_fresh_cache(tmp_path: Path):
    class FakeClient:
        calls = []

        def fetch_level(self, level_id):
            self.calls.append(level_id)
            return {
                "level_id": level_id,
                "rating": float(level_id),
                "tags": {"wave": 1.0},
                "available": True,
                "api_version": "v4",
                "synced_at": "2026-12-30T12:00:00+00:00",
            }

    tiers = [{"level_ids": [10, 20, 10]}, {"level_ids": [30]}]
    path = tmp_path / "gddl-levels.json"
    fake = FakeClient()

    first = sync_gddl_catalog(tiers, path, limit=2, client=fake, progress=lambda *_: None)
    assert fake.calls == [10, 20]
    assert first["complete"] is False
    assert first["cached_levels"] == 2
    persisted = json.loads(path.read_text(encoding="utf-8"))
    assert set(persisted["levels"]) == {"10", "20"}

    second = sync_gddl_catalog(tiers, path, client=fake, progress=lambda *_: None)
    assert fake.calls == [10, 20, 30]
    assert second["complete"] is True
    assert second["cached_levels"] == 3

    third = sync_gddl_catalog(tiers, path, client=fake, progress=lambda *_: None)
    assert fake.calls == [10, 20, 30]
    assert third["updated_this_run"] == 0



def test_completed_ids_are_prioritized_and_added_to_the_gddl_sync(tmp_path: Path):
    class FakeClient:
        calls = []

        def fetch_level(self, level_id):
            self.calls.append(level_id)
            return {
                "level_id": level_id,
                "rating": float(level_id),
                "tags": {"wave": 1.0},
                "available": True,
                "api_version": "v4",
                "synced_at": "2026-12-30T12:00:00+00:00",
            }

    tiers = [{"level_ids": [10, 20]}]
    client = FakeClient()
    path = tmp_path / "gddl-levels.json"

    first = sync_gddl_catalog(
        tiers, path, limit=1, extra_level_ids=[20, 99, 20],
        client=client, progress=lambda *_: None,
    )

    # Completed IDs are considered first; a completed GDDP candidate is deduplicated.
    assert client.calls == [20]
    assert first["gddp_level_ids"] == 2
    assert first["completed_level_ids"] == 2
    assert first["additional_completed_level_ids"] == 1
    assert first["total_target_level_ids"] == 3
    assert first["complete"] is False

    sync_gddl_catalog(
        tiers, path, extra_level_ids=[20, 99, 20],
        client=client, progress=lambda *_: None,
    )
    assert client.calls == [20, 99, 10]


def test_sync_prioritizes_current_and_upcoming_gddp_tiers(tmp_path: Path):
    class FakeClient:
        def __init__(self):
            self.calls = []

        def fetch_level(self, level_id):
            self.calls.append(level_id)
            return {
                "level_id": level_id,
                "rating": float(level_id),
                "tags": {"wave": 1.0},
                "available": True,
                "api_version": "v4",
                "synced_at": "2026-12-30T12:00:00+00:00",
            }

    tiers = [
        {"level_ids": [10, 20]},
        {"level_ids": [30, 40]},
        {"level_ids": [50, 60]},
        {"level_ids": [70, 80]},
    ]
    client = FakeClient()
    path = tmp_path / "gddl-levels.json"

    result = sync_gddl_catalog(
        tiers,
        path,
        limit=4,
        extra_level_ids=[99, 20, 99],
        priority_level_ids=[30, 40, 50, 60, 40],
        client=client,
        progress=lambda *_: None,
    )

    # Completed IDs first, then active-tier candidates, then the remaining catalog.
    assert client.calls == [99, 20, 30, 40]
    assert result["completed_level_ids"] == 2
    assert result["additional_completed_level_ids"] == 1
    assert result["priority_level_ids"] == 4
    assert result["additional_priority_level_ids"] == 0
    assert result["total_target_level_ids"] == 9
    assert result["complete"] is False



def test_search_levels_uses_v4_popularity_search_and_parses_level_ids():
    from urllib.parse import parse_qs, urlparse

    requested = []

    def opener(request, timeout):
        requested.append(request.full_url)
        return FakeResponse({
            "total": 42,
            "data": [
                {"levelId": 123, "rating": 6.0},
                {"levelId": 456, "rating": 8.0},
                {"levelId": 2},
            ],
        })

    client = GDDLClient(min_interval=0, opener=opener, sleeper=lambda _: None)
    result = client.search_levels(page=1, limit=25)

    query = parse_qs(urlparse(requested[0]).query)
    assert urlparse(requested[0]).path.endswith("/api/levels")
    assert query["page"] == ["1"]
    assert query["limit"] == ["25"]
    assert query["sort"] == ["popularity"]
    assert query["sortDirection"] == ["desc"]
    assert query["excludeUnrated"] == ["true"]
    assert "mode" not in query
    assert result["total"] == 42
    assert result["level_ids"] == [123, 456]


def test_gddl_discovery_catalog_resumes_pagination_and_deduplicates(tmp_path: Path):
    class FakeClient:
        def __init__(self):
            self.pages = []

        def search_levels(self, page, limit):
            self.pages.append(page)
            return {
                "total": 4,
                "page": page,
                "page_size": limit,
                "item_count": 2,
                "level_ids": {0: [10, 20], 1: [20, 30]}[page],
            }

    path = tmp_path / "gddl-discovery.json"
    client = FakeClient()
    first = sync_gddl_discovery_catalog(path, max_candidates=2, page_size=2, client=client)
    assert first["candidate_ids"] == [10, 20]
    assert first["sample_limit_reached"] is True
    assert first["complete_remote_catalog"] is False
    assert client.pages == [0]

    second = sync_gddl_discovery_catalog(path, max_candidates=3, page_size=2, client=client)
    assert second["candidate_ids"] == [10, 20, 30]
    assert second["complete_remote_catalog"] is True
    assert client.pages == [0, 1]


def test_discovery_ids_are_synced_after_curated_gddp_catalog(tmp_path: Path):
    class FakeClient:
        def __init__(self):
            self.calls = []

        def fetch_level(self, level_id):
            self.calls.append(level_id)
            return {
                "level_id": level_id,
                "rating": float(level_id),
                "tags": {"wave": 1.0},
                "available": True,
                "api_version": "v4",
                "synced_at": "2026-12-30T12:00:00+00:00",
            }

    client = FakeClient()
    result = sync_gddl_catalog(
        [{"level_ids": [10, 20]}, {"level_ids": [30, 40]}],
        tmp_path / "gddl-levels.json",
        limit=6,
        extra_level_ids=[99],
        priority_level_ids=[20, 30],
        discovery_level_ids=[50, 20, 60],
        client=client,
    )
    # Complete the curated GDDP IDs before enrichment of the discovery sample.
    assert client.calls == [99, 20, 30, 10, 40, 50]
    assert result["discovery_level_ids"] == 3
    assert result["additional_discovery_level_ids"] == 2
