"""Download and read the public GDDP progression catalog."""

from __future__ import annotations

import json
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

GDDP_BASE = "https://raw.githubusercontent.com/Minemaker0430/gddp-mod-database/main"
SOURCES = {
    "main-list.json": f"{GDDP_BASE}/main-list.json",
    "skill-badges.json": f"{GDDP_BASE}/skill-badges.json",
}


class CatalogError(ValueError):
    """Raised when the progression catalog is unavailable or malformed."""


def sync_catalog(data_dir: str | Path) -> dict[str, Any]:
    """Download source JSON files into a local cache."""
    root = Path(data_dir)
    root.mkdir(parents=True, exist_ok=True)
    downloaded: dict[str, int] = {}

    for filename, url in SOURCES.items():
        request = urllib.request.Request(
            url,
            headers={"User-Agent": "GD-Next/0.2.0 (local Geometry Dash progression tool)"},
        )
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                payload = response.read()
        except Exception as exc:  # noqa: BLE001 - surface network/TLS errors to CLI
            raise CatalogError(f"Could not download {filename}: {exc}") from exc

        try:
            json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CatalogError(f"The source returned invalid JSON for {filename}.") from exc

        target = root / filename
        temporary = target.with_suffix(target.suffix + ".tmp")
        temporary.write_bytes(payload)
        temporary.replace(target)
        downloaded[filename] = len(payload)

    metadata = {
        "source": "Minemaker0430/gddp-mod-database",
        "synced_at": datetime.now(timezone.utc).isoformat(),
        "files": downloaded,
    }
    (root / "catalog-meta.json").write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return metadata


def load_main_tiers(path: str | Path) -> list[dict[str, Any]]:
    """Load the main GDDP ladder, validating fields needed by GD Next."""
    file_path = Path(path)
    try:
        payload = json.loads(file_path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CatalogError(
            f"Catalog not found: {file_path}. Run `gdnext sync-catalog` first."
        ) from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"Catalog JSON is invalid: {exc}") from exc

    tiers = payload.get("main") if isinstance(payload, dict) else None
    if not isinstance(tiers, list) or not tiers:
        raise CatalogError("GDDP catalog does not contain a non-empty 'main' tier list.")

    clean: list[dict[str, Any]] = []
    for index, tier in enumerate(tiers):
        if not isinstance(tier, dict):
            continue
        level_ids = tier.get("levelIDs", [])
        if not isinstance(level_ids, list):
            continue
        # Preserve the order curated by GDDP while tolerating malformed IDs.
        ids: list[int] = []
        seen: set[int] = set()
        for item in level_ids:
            try:
                level_id = int(item)
            except (TypeError, ValueError, OverflowError):
                continue
            if level_id > 0 and level_id not in seen:
                ids.append(level_id)
                seen.add(level_id)
        try:
            requirement = int(tier.get("reqLevels", 0))
        except (TypeError, ValueError, OverflowError):
            requirement = 0
        clean.append({
            "order": index,
            "name": str(tier.get("name", f"Tier {index + 1}")),
            "save_id": str(tier.get("saveID", "")),
            "required_levels": max(0, requirement),
            "level_ids": ids,
        })

    if not clean:
        raise CatalogError("No valid tiers were found in the GDDP catalog.")
    return clean
