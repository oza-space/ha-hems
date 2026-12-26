"""Unit tests for simulation input parsing and weather profiles."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg

from hems.simulation import (
    _weather_multiplier,
    parse_simulation_datetime,
)


class TestParseSimulationDatetime(unittest.TestCase):
    def test_parses_valid_date_and_fractional_hours(self) -> None:
        result = parse_simulation_datetime("2026-06-21", 13.5, UTC)
        self.assertEqual(result, datetime(2026, 6, 21, 13, 30, tzinfo=UTC))

    def test_rolls_24_hours_to_next_day_midnight(self) -> None:
        result = parse_simulation_datetime("2026-06-21", 24, UTC)
        self.assertEqual(result, datetime(2026, 6, 22, 0, 0, tzinfo=UTC))

    def test_rejects_invalid_inputs(self) -> None:
        with self.assertRaises(ValueError):
            parse_simulation_datetime("2026/06/21", 12, UTC)
        with self.assertRaises(ValueError):
            parse_simulation_datetime("2026-06-21", 25, UTC)
        with self.assertRaises(ValueError):
            parse_simulation_datetime("2026-06-21", True, UTC)


class TestWeatherMultiplier(unittest.TestCase):
    def test_clear_is_always_one(self) -> None:
        self.assertEqual(_weather_multiplier("clear", 720, 0.0), 1.0)

    def test_all_profiles_clamped_to_valid_range(self) -> None:
        for profile in ("cloudy", "partly_cloudy", "slightly_cloudy", "clear"):
            value = _weather_multiplier(profile, 720, 0.5)
            self.assertGreaterEqual(value, 0.08)
            self.assertLessEqual(value, 1.0)

    def test_unknown_profile_raises(self) -> None:
        with self.assertRaises(ValueError):
            _weather_multiplier("foggy", 720, 0.5)


if __name__ == "__main__":
    unittest.main()
