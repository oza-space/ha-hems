"""Consistency tests for backend and frontend translations."""

from __future__ import annotations

import json
from pathlib import Path
import re
import unittest

HEMS_DIR = Path(__file__).resolve().parent.parent
TRANSLATIONS_DIR = HEMS_DIR / "translations"
LOCALES_DIR = HEMS_DIR / "www" / "locales"
EXPECTED_BACKEND_LOCALES = {
    "en",
    "da",
    "de",
    "fr",
    "es",
    "it",
    "nl",
    "pt",
    "pl",
    "uk",
    "ru",
    "zh-Hans",
    "ja",
    "ko",
    "sv",
}
EXPECTED_FRONTEND_LOCALES = EXPECTED_BACKEND_LOCALES - {"ru"}

ENTRY_RE = re.compile(r'^\s*"([^"]+)":\s*"((?:\\.|[^"\\])*)"\s*,?\s*$', re.MULTILINE)
PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z0-9_]+)\}")


def _flatten_keys(data: dict, prefix: str = "") -> dict[str, str]:
    result: dict[str, str] = {}
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.update(_flatten_keys(value, full_key))
        else:
            result[full_key] = value
    return result


def _parse_locale_js(path: Path) -> dict[str, str]:
    text = path.read_text(encoding="utf-8")
    return {match.group(1): match.group(2) for match in ENTRY_RE.finditer(text)}


class TestTranslations(unittest.TestCase):
    """Validate backend JSON and frontend JS translation completeness."""

    def test_backend_translations_match_strings_json(self) -> None:
        strings_data = json.loads((HEMS_DIR / "strings.json").read_text(encoding="utf-8"))
        expected_keys = set(_flatten_keys(strings_data).keys())

        actual_locales = {p.stem for p in TRANSLATIONS_DIR.glob("*.json")}
        self.assertEqual(actual_locales, EXPECTED_BACKEND_LOCALES)

        for locale in sorted(EXPECTED_BACKEND_LOCALES):
            path = TRANSLATIONS_DIR / f"{locale}.json"
            data = json.loads(path.read_text(encoding="utf-8"))
            flat = _flatten_keys(data)
            self.assertEqual(
                set(flat.keys()),
                expected_keys,
                f"Key mismatch in {path.name}",
            )
            for key, value in flat.items():
                self.assertIsInstance(value, str, f"Non-string value for {key} in {path.name}")
                self.assertTrue(value.strip(), f"Empty translation for {key} in {path.name}")

    def test_frontend_locales_match_en_keys_and_placeholders(self) -> None:
        actual_locales = {p.stem for p in LOCALES_DIR.glob("*.js")}
        self.assertEqual(actual_locales, EXPECTED_FRONTEND_LOCALES)

        en_dict = _parse_locale_js(LOCALES_DIR / "en.js")
        self.assertGreater(len(en_dict), 100)
        en_keys = set(en_dict.keys())
        en_placeholders = {k: set(PLACEHOLDER_RE.findall(v)) for k, v in en_dict.items()}

        for locale in sorted(EXPECTED_FRONTEND_LOCALES):
            path = LOCALES_DIR / f"{locale}.js"
            loc_dict = _parse_locale_js(path)
            self.assertEqual(
                set(loc_dict.keys()),
                en_keys,
                f"Key mismatch in {path.name}",
            )
            for key, value in loc_dict.items():
                self.assertTrue(value.strip(), f"Empty translation for {key} in {path.name}")
                self.assertEqual(
                    set(PLACEHOLDER_RE.findall(value)),
                    en_placeholders[key],
                    f"Placeholder mismatch for {key} in {path.name}",
                )


if __name__ == "__main__":
    unittest.main()
