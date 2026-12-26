"""Unit tests for simulation input parsing and scenario execution."""

from __future__ import annotations

from dataclasses import asdict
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

from hems.engine import AlgorithmConfig
from hems.simulation import (
    _weather_multiplier,
    parse_simulation_datetime,
    simulate_scenario,
    simulate_scenario_until_stable,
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


class TestSimulateScenario(unittest.TestCase):
    def setUp(self) -> None:
        self.variable_groups = [
            {
                "deviceId": "boiler",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "on", "max_power_kw": 2.2, "actions": []},
                ],
            },
            {
                "deviceId": "pump",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "on", "max_power_kw": 1.5, "actions": []},
                ],
            },
        ]
        self.profiles = [
            {"profile_id": "boiler_on", "device_group_id": "boiler"},
            {"profile_id": "pump_on", "device_group_id": "pump"},
        ]
        self.config = asdict(
            AlgorithmConfig(minimum_panel_production_percent=0)
        )
        self.now = datetime(2026, 6, 21, 12, 0, tzinfo=UTC)

    def test_returns_expected_keys_and_enables_load_with_surplus(self) -> None:
        result = simulate_scenario(
            self.profiles,
            self.config,
            variable_groups=self.variable_groups,
            latitude=50.0,
            longitude=0.0,
            panel_tilt_degrees=32.0,
            solar_production_kw=8.0,
            extra_load_kw=0.0,
            battery_soc_percent=100.0,
            now=self.now,
        )
        self.assertEqual(result["battery_charging_kw"], 0.0)
        self.assertEqual(result["export_to_grid_kw"], 8.0)
        self.assertIn("boiler_on", result["enabled_profile_ids"])

    def test_rejects_naive_datetime_and_unknown_profile(self) -> None:
        with self.assertRaises(ValueError):
            simulate_scenario(
                self.profiles,
                self.config,
                latitude=50.0,
                longitude=0.0,
                panel_tilt_degrees=32.0,
                solar_production_kw=5.0,
                extra_load_kw=0.0,
                battery_soc_percent=80.0,
                now=datetime(2026, 6, 21, 12, 0),
            )
        with self.assertRaises(ValueError):
            simulate_scenario(
                self.profiles,
                self.config,
                previous_enabled_profile_ids=["does_not_exist"],
                latitude=50.0,
                longitude=0.0,
                panel_tilt_degrees=32.0,
                solar_production_kw=5.0,
                extra_load_kw=0.0,
                battery_soc_percent=80.0,
                now=self.now,
            )

    def test_simulate_scenario_until_stable_settles(self) -> None:
        result = simulate_scenario_until_stable(
            self.profiles,
            self.config,
            variable_groups=self.variable_groups,
            latitude=50.0,
            longitude=0.0,
            panel_tilt_degrees=32.0,
            solar_production_kw=10.0,
            extra_load_kw=0.0,
            battery_soc_percent=100.0,
            now=self.now,
        )
        self.assertIn("enabled_profile_ids", result)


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
