import json
import re
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
I18N = ROOT / "desktop" / "i18n"


def _load_locale(code: str) -> dict[str, str]:
    payload = json.loads((I18N / f"{code}.json").read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    assert all(isinstance(key, str) and isinstance(value, str) for key, value in payload.items())
    return payload


def test_english_and_russian_have_matching_complete_keys() -> None:
    english = _load_locale("en")
    russian = _load_locale("ru")

    assert english
    assert english.keys() == russian.keys()
    assert all(key == value for key, value in english.items())
    assert all(value.strip() for value in russian.values())


def test_all_runtime_locales_are_valid_json_objects() -> None:
    for locale in ("en", "ru", "es", "fr", "de", "ja", "ko", "pl"):
        _load_locale(locale)


def test_every_rust_translation_reference_exists_in_source_dictionary() -> None:
    source = (ROOT / "desktop" / "src" / "main.rs").read_text(encoding="utf-8")
    keys = set(
        re.findall(r'tr(?:_format)?\(&(?:\w+\.)?language,\s*"([^"]+)"', source)
    )
    english = _load_locale("en")
    russian = _load_locale("ru")

    assert keys <= english.keys()
    assert keys <= russian.keys()


def test_desktop_and_python_package_versions_stay_in_sync() -> None:
    import tomllib

    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    cargo = tomllib.loads((ROOT / "desktop" / "Cargo.toml").read_text(encoding="utf-8"))

    assert pyproject["project"]["version"] == cargo["package"]["version"]
