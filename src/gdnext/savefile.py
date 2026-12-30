"""Read-only parser for Windows Geometry Dash CCGameManager.dat saves.

The game file is never modified. The Windows save encoding is XOR(0x0B),
URL-safe Base64, then GZip. Its payload is Cocos2d-style XML.
"""

from __future__ import annotations

import base64
import binascii
import gzip
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


class SaveFileError(ValueError):
    """Raised when a Geometry Dash save cannot be decoded or parsed."""


def decrypt_windows_save(raw: bytes) -> bytes:
    """Return the uncompressed XML bytes from a Windows GD save file."""
    if not raw:
        raise SaveFileError("The save file is empty.")

    # Accept an already-decoded XML payload for diagnostics and test fixtures.
    if raw.lstrip().startswith(b"<"):
        return raw

    try:
        xored = bytes(byte ^ 0x0B for byte in raw)
        decoded = base64.urlsafe_b64decode(xored)
        xml_bytes = gzip.decompress(decoded)
    except (ValueError, binascii.Error, OSError, EOFError) as exc:
        raise SaveFileError(
            "Could not decode this file as a Windows Geometry Dash save. "
            "Check that you selected CCGameManager.dat and that the file is intact."
        ) from exc

    if not xml_bytes.lstrip().startswith(b"<"):
        raise SaveFileError("The decoded save does not look like XML.")
    return xml_bytes


def _tag(node: ET.Element) -> str:
    return node.tag.rsplit("}", 1)[-1].lower()


def _parse_node(node: ET.Element) -> Any:
    """Decode the compact Cocos2d XML value format used by GD saves."""
    tag = _tag(node)
    children = list(node)

    if tag in {"plist", "root"}:
        if len(children) != 1:
            raise SaveFileError("Unexpected XML root structure.")
        return _parse_node(children[0])

    if tag in {"d", "dict"}:
        result: dict[str, Any] = {}
        index = 0
        while index < len(children):
            key_node = children[index]
            if _tag(key_node) not in {"k", "key"}:
                raise SaveFileError("Malformed save dictionary: expected a key node.")
            if index + 1 >= len(children):
                raise SaveFileError("Malformed save dictionary: key has no value.")
            key = key_node.text or ""
            result[key] = _parse_node(children[index + 1])
            index += 2
        return result

    if tag in {"a", "array"}:
        return [_parse_node(child) for child in children]

    text = node.text or ""
    if tag in {"k", "key", "s", "string"}:
        return text
    if tag in {"i", "integer", "integer64"}:
        try:
            return int(text.strip() or "0")
        except ValueError:
            return 0
    if tag in {"r", "real", "float"}:
        try:
            return float(text.strip() or "0")
        except ValueError:
            return 0.0
    if tag in {"t", "true"}:
        return True
    if tag in {"f", "u", "false"}:
        return False
    if tag in {"null", "none"}:
        return None

    # Be tolerant of new scalar tags: retain their text rather than silently
    # losing unknown save fields. Unknown container tags are not guessed.
    if not children:
        return text
    raise SaveFileError(f"Unsupported XML element in save file: <{node.tag}>")


def parse_save_xml(xml_bytes: bytes) -> dict[str, Any]:
    """Parse decoded XML and return the top-level save dictionary."""
    try:
        root = ET.fromstring(xml_bytes)
        payload = _parse_node(root)
    except ET.ParseError as exc:
        raise SaveFileError(f"The save XML is malformed: {exc}") from exc

    if not isinstance(payload, dict):
        raise SaveFileError("The decoded save root is not a dictionary.")
    if not any(key in payload for key in ("GS_completed", "GS_7", "playerName")):
        raise SaveFileError("This XML does not contain recognizable Geometry Dash save fields.")
    return payload


def load_save(path: str | Path) -> dict[str, Any]:
    """Load and parse a save file without changing it."""
    save_path = Path(path).expanduser()
    try:
        raw = save_path.read_bytes()
    except OSError as exc:
        raise SaveFileError(f"Could not read save file: {save_path}: {exc}") from exc
    return parse_save_xml(decrypt_windows_save(raw))


def _integer_map(value: Any) -> dict[str, int]:
    if not isinstance(value, dict):
        return {}
    result: dict[str, int] = {}
    for key, raw_value in value.items():
        try:
            numeric = int(float(str(raw_value).strip()))
        except (TypeError, ValueError, OverflowError):
            continue
        result[str(key)] = numeric
    return result


def extract_profile(save: dict[str, Any]) -> dict[str, Any]:
    """Extract the profile fields useful to the recommender."""
    completed_raw = save.get("GS_completed", {})
    completed_raw = completed_raw if isinstance(completed_raw, dict) else {}

    online_completed: set[int] = set()
    official_completed: set[int] = set()
    for key in completed_raw:
        prefix, separator, raw_id = str(key).partition("_")
        if not separator:
            continue
        try:
            level_id = int(raw_id)
        except ValueError:
            continue
        if prefix == "c":
            online_completed.add(level_id)
        elif prefix == "n":
            official_completed.add(level_id)

    best_progress_raw = _integer_map(save.get("GS_7", {}))
    best_progress: dict[int, int] = {}
    for raw_id, percent in best_progress_raw.items():
        try:
            level_id = int(raw_id)
        except ValueError:
            continue
        if 0 <= percent <= 100:
            best_progress[level_id] = percent

    # GLM_03 stores full online Level objects for levels the player has played.
    # The current client data map uses k1=level ID, k18=attempts,
    # k19=normal-mode best %, k20=practice-mode best %.
    played_levels: dict[int, dict[str, int]] = {}

    def collect_level_objects(value: Any) -> None:
        if isinstance(value, dict):
            raw_level_id = value.get("k1")
            try:
                level_id = int(raw_level_id)
            except (TypeError, ValueError, OverflowError):
                level_id = 0
            if level_id > 0:
                record: dict[str, int] = {}
                for field, output_name in (("k18", "attempts"), ("k19", "normal_percent"), ("k20", "practice_percent")):
                    try:
                        number = int(float(value.get(field, 0)))
                    except (TypeError, ValueError, OverflowError):
                        continue
                    if output_name.endswith("percent"):
                        number = max(0, min(100, number))
                    record[output_name] = number
                played_levels[level_id] = record
                if "normal_percent" in record:
                    best_progress[level_id] = max(best_progress.get(level_id, 0), record["normal_percent"])
            for nested in value.values():
                collect_level_objects(nested)
        elif isinstance(value, list):
            for nested in value:
                collect_level_objects(nested)

    collect_level_objects(save.get("GLM_03", {}))

    # GS_value keys are documented numeric stat IDs. Preserve the full mapping
    # while exposing a few common metrics with descriptive names.
    stats_raw = _integer_map(save.get("GS_value", {}))
    stats = {
        "jumps": stats_raw.get("1"),
        "attempts": stats_raw.get("2"),
        "completed_official_levels": stats_raw.get("3"),
        "completed_online_levels": stats_raw.get("4"),
        "completed_demons": stats_raw.get("5"),
        "stars": stats_raw.get("6"),
        "raw": stats_raw,
    }

    return {
        "player_name": str(save.get("playerName", "")),
        "player_user_id": str(save.get("playerUserID", "")),
        "online_completed_ids": sorted(online_completed),
        "official_completed_ids": sorted(official_completed),
        "played_online_ids": sorted(played_levels),
        "played_online_levels": dict(sorted(played_levels.items())),
        "best_progress": dict(sorted(best_progress.items())),
        "stats": stats,
    }


def default_save_path() -> Path:
    """Return the usual Windows save path (may not exist on this machine)."""
    import os

    local_app_data = os.environ.get("LOCALAPPDATA")
    if not local_app_data:
        raise SaveFileError("LOCALAPPDATA is not set; pass the save path explicitly.")
    return Path(local_app_data) / "GeometryDash" / "CCGameManager.dat"
