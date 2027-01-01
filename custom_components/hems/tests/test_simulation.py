"""Unit tests for simulation input parsing and weather profiles."""

from __future__ import annotations

from datetime import UTC, date, datetime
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
    simulate_day,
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


class TestSimulateDayOptionalBattery(unittest.TestCase):
    def test_simulate_day_without_battery(self) -> None:
        result = simulate_day(
            [],
            {"battery_enabled": False},
            latitude=48.85,
            longitude=2.35,
            panel_tilt_degrees=32.0,
            battery_soc_percent=None,
            test_date=date(2026, 6, 21),
            time_zone=UTC,
            weather_profile="clear",
        )
        self.assertFalse(result["battery_enabled"])
        self.assertIsNone(result["summary"]["battery_charged_kwh"])
        self.assertIsNone(result["summary"]["battery_discharged_kwh"])
        self.assertIsNone(result["summary"]["starting_battery_soc_percent"])
        self.assertIsNone(result["summary"]["ending_battery_soc_percent"])
        self.assertTrue(
            all(
                sample["battery_soc_percent"] is None
                and sample["battery_charging_kw"] is None
                and sample["battery_discharging_kw"] is None
                for sample in result["samples"]
            )
        )
        self.assertGreater(result["summary"]["exported_energy_kwh"], 0.0)
        self.assertGreater(result["summary"]["imported_energy_kwh"], 0.0)

    def test_simulate_day_with_battery_charges_and_requires_capacity_and_soc(self) -> None:
        with self.assertRaises(ValueError):
            simulate_day(
                [],
                {"battery_enabled": True},
                latitude=48.85,
                longitude=2.35,
                panel_tilt_degrees=32.0,
                battery_soc_percent=50.0,
                test_date=date(2026, 6, 21),
                time_zone=UTC,
                weather_profile="clear",
            )
        with self.assertRaises(ValueError):
            simulate_day(
                [],
                {"battery_enabled": True, "battery_capacity_kwh": 10.0},
                latitude=48.85,
                longitude=2.35,
                panel_tilt_degrees=32.0,
                battery_soc_percent=None,
                test_date=date(2026, 6, 21),
                time_zone=UTC,
                weather_profile="clear",
            )

        result = simulate_day(
            [],
            {"battery_enabled": True, "battery_capacity_kwh": 10.0},
            latitude=48.85,
            longitude=2.35,
            panel_tilt_degrees=32.0,
            battery_soc_percent=50.0,
            test_date=date(2026, 6, 21),
            time_zone=UTC,
            weather_profile="clear",
        )
        self.assertTrue(result["battery_enabled"])
        self.assertGreater(result["summary"]["battery_charged_kwh"], 0.0)
        self.assertGreater(result["summary"]["battery_discharged_kwh"], 0.0)
        self.assertEqual(result["summary"]["starting_battery_soc_percent"], 50.0)
        self.assertIsNotNone(result["summary"]["ending_battery_soc_percent"])


if __name__ == "__main__":
    unittest.main()
