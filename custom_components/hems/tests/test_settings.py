"""Unit tests for integration settings validation, defaults, and merging."""

from __future__ import annotations

from datetime import UTC
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg

from hems.settings import (
    DEFAULT_POWER_UNITS,
    DEFAULT_SENSOR_ENTITIES,
    SettingsConfigurationError,
    default_settings,
    detect_power_scale,
    detect_soc_scale,
    get_settings,
    options_with_settings,
    resolve_coordinates,
    validate_settings,
)


class TestDetectPowerScale(unittest.TestCase):
    def test_recognized_units(self) -> None:
        self.assertEqual(detect_power_scale("mW"), 0.000001)
        self.assertEqual(detect_power_scale("W"), 0.001)
        self.assertEqual(detect_power_scale(" w "), 0.001)
        self.assertEqual(detect_power_scale("kW"), 1.0)
        self.assertEqual(detect_power_scale("kw"), 1.0)
        self.assertEqual(detect_power_scale("MW"), 1000.0)

    def test_unrecognized_or_non_string_returns_none(self) -> None:
        self.assertIsNone(detect_power_scale("VA"))
        self.assertIsNone(detect_power_scale(None))
        self.assertIsNone(detect_power_scale(100))


class TestDetectSocScale(unittest.TestCase):
    def test_percent_unit_always_uses_scale_one(self) -> None:
        self.assertEqual(detect_soc_scale("%", 0.5), 1.0)
        self.assertEqual(detect_soc_scale(" % ", 1.0), 1.0)
        self.assertEqual(detect_soc_scale("%", 80.0), 1.0)
        self.assertEqual(detect_soc_scale("%"), 1.0)

    def test_unitless_fraction_uses_scale_hundred(self) -> None:
        self.assertEqual(detect_soc_scale(None, 0.8), 100.0)
        self.assertEqual(detect_soc_scale("", 1.0), 100.0)
        self.assertEqual(detect_soc_scale(None, 0.01), 100.0)

    def test_unitless_percent_or_zero_uses_scale_one(self) -> None:
        self.assertEqual(detect_soc_scale(None, 0.0), 1.0)
        self.assertEqual(detect_soc_scale(None, 80.0), 1.0)
        self.assertIsNone(detect_soc_scale(None))


class TestSettingsValidation(unittest.TestCase):
    def test_default_settings_returns_fresh_copy(self) -> None:
        first = default_settings()
        second = default_settings()
        first["sensor_entities"]["state_of_charge"] = "sensor.other"
        first["power_units"]["import_from_grid_power"] = "W"
        self.assertEqual(
            second["sensor_entities"]["state_of_charge"],
            DEFAULT_SENSOR_ENTITIES["state_of_charge"],
        )
        self.assertEqual(
            second["power_units"]["import_from_grid_power"],
            DEFAULT_POWER_UNITS["import_from_grid_power"],
        )

    def test_get_settings_fills_defaults_when_missing(self) -> None:
        loaded = get_settings({})
        self.assertEqual(loaded, default_settings())

    def test_validate_settings_rejects_non_mapping(self) -> None:
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(["invalid"])

    def test_validate_settings_rejects_missing_required_fields_when_not_partial(
        self,
    ) -> None:
        with self.assertRaises(SettingsConfigurationError):
            validate_settings({"enabled": True}, partial=False)

    def test_validate_settings_partial_fills_missing_fields(self) -> None:
        result = validate_settings({"enabled": False}, partial=True)
        self.assertFalse(result["enabled"])
        self.assertEqual(result["sensor_entities"], DEFAULT_SENSOR_ENTITIES)

    def test_validate_settings_partial_ignores_legacy_load_consumption_power(
        self,
    ) -> None:
        raw = default_settings()
        raw["sensor_entities"]["load_consumption_power"] = "sensor.legacy_load"
        raw["power_units"]["load_consumption_power"] = "W"
        loaded = validate_settings(raw, partial=True)
        self.assertNotIn("load_consumption_power", loaded["sensor_entities"])
        self.assertNotIn("load_consumption_power", loaded["power_units"])

    def test_validate_settings_rejects_invalid_power_unit(self) -> None:
        settings = default_settings()
        settings["power_units"]["import_from_grid_power"] = "MW"
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(settings)

    def test_validate_settings_ignores_legacy_state_of_charge_scale(self) -> None:
        settings = default_settings()
        settings["state_of_charge_scale"] = 100.0
        validated = validate_settings(settings)
        self.assertNotIn("state_of_charge_scale", validated)

    def test_validate_settings_sensor_unavailable_timeout(self) -> None:
        settings = default_settings()
        self.assertEqual(settings["sensor_unavailable_timeout_seconds"], 300.0)
        settings["sensor_unavailable_timeout_seconds"] = 0
        self.assertEqual(validate_settings(settings)["sensor_unavailable_timeout_seconds"], 0.0)
        settings["sensor_unavailable_timeout_seconds"] = -1
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(settings)
        settings["sensor_unavailable_timeout_seconds"] = True
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(settings)

    def test_validate_settings_rejects_invalid_booleans(self) -> None:
        for key in ("enabled",):
            settings = default_settings()
            settings[key] = "true"
            with self.assertRaises(SettingsConfigurationError):
                validate_settings(settings)

    def test_validate_settings_panel_tilt_bounds(self) -> None:
        settings = default_settings()
        settings["panel_tilt_degrees"] = 91
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(settings)

    def test_validate_settings_ignores_legacy_coordinates(self) -> None:
        settings = default_settings()
        self.assertNotIn("latitude", settings)
        self.assertNotIn("longitude", settings)
        settings["latitude"] = 50.0
        settings["longitude"] = 30.0
        validated = validate_settings(settings)
        self.assertNotIn("latitude", validated)
        self.assertNotIn("longitude", validated)

    def test_validate_settings_strips_entity_ids_and_rejects_blank(self) -> None:
        settings = default_settings()
        settings["sensor_entities"]["import_from_grid_power"] = "  sensor.grid_import  "
        self.assertEqual(
            validate_settings(settings)["sensor_entities"]["import_from_grid_power"],
            "sensor.grid_import",
        )
        settings["sensor_entities"]["import_from_grid_power"] = "   "
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(settings)

    def test_battery_disabled_by_default_and_allows_missing_battery_settings(self) -> None:
        settings = default_settings()
        self.assertFalse(settings["algorithm"]["battery_enabled"])
        self.assertIsNone(settings["algorithm"]["battery_capacity_kwh"])

        # Omitting battery sensors and power units is valid when battery is disabled.
        del settings["sensor_entities"]["battery_charging_power"]
        del settings["sensor_entities"]["battery_discharging_power"]
        del settings["sensor_entities"]["state_of_charge"]
        del settings["power_units"]["battery_charging_power"]
        del settings["power_units"]["battery_discharging_power"]
        validated = validate_settings(settings, partial=False)
        self.assertFalse(validated["algorithm"]["battery_enabled"])
        self.assertIsNone(validated["sensor_entities"]["state_of_charge"])
        self.assertEqual(validated["power_units"]["battery_charging_power"], "auto")

        # Blank battery sensor normalizes to None while battery is disabled.
        settings["sensor_entities"]["state_of_charge"] = "   "
        self.assertIsNone(
            validate_settings(settings)["sensor_entities"]["state_of_charge"]
        )

    def test_battery_enabled_requires_sensors_and_capacity(self) -> None:
        settings = default_settings()
        settings["algorithm"]["battery_enabled"] = True
        settings["algorithm"]["battery_capacity_kwh"] = 10.0
        settings["sensor_entities"].update(
            {
                "import_from_grid_power": "sensor.grid_in",
                "export_to_grid_power": "sensor.grid_out",
                "battery_charging_power": "sensor.bat_charge",
                "battery_discharging_power": "sensor.bat_discharge",
                "state_of_charge": "  sensor.soc  ",
            }
        )
        validated = validate_settings(settings)
        self.assertTrue(validated["algorithm"]["battery_enabled"])
        self.assertEqual(validated["sensor_entities"]["state_of_charge"], "sensor.soc")
        self.assertEqual(validated["algorithm"]["battery_capacity_kwh"], 10.0)

        # Missing battery_capacity_kwh fails.
        no_capacity = {
            **settings,
            "algorithm": {**settings["algorithm"], "battery_capacity_kwh": None},
        }
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(no_capacity)

        # Missing or blank battery sensors fail.
        for key in (
            "battery_charging_power",
            "battery_discharging_power",
            "state_of_charge",
        ):
            missing_sensor = {
                **settings,
                "sensor_entities": {**settings["sensor_entities"], key: None},
            }
            with self.assertRaises(SettingsConfigurationError):
                validate_settings(missing_sensor)
            blank_sensor = {
                **settings,
                "sensor_entities": {**settings["sensor_entities"], key: "   "},
            }
            with self.assertRaises(SettingsConfigurationError):
                validate_settings(blank_sensor)

        # Non-boolean battery_enabled fails.
        bad_bool = {
            **settings,
            "algorithm": {**settings["algorithm"], "battery_enabled": "yes"},
        }
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(bad_bool)

    def test_validate_settings_algorithm_validation(self) -> None:
        settings = default_settings()
        settings["algorithm"]["debit_strategy"] = "unknown"
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(settings)

    def test_options_with_settings_preserves_other_options(self) -> None:
        options = {
            "other_key": "keep-me",
            "settings": {
                "sensor_entities": DEFAULT_SENSOR_ENTITIES,
            },
        }
        updated = options_with_settings(
            options,
            {
                "enabled": False,
                "algorithm": {"debit_strategy": "pid"},
            },
        )
        self.assertEqual(updated["other_key"], "keep-me")
        self.assertFalse(updated["settings"]["enabled"])
        self.assertEqual(updated["settings"]["algorithm"]["debit_strategy"], "pid")

    def test_options_with_settings_rejects_unknown_keys(self) -> None:
        options = {"settings": default_settings()}
        with self.assertRaises(SettingsConfigurationError):
            options_with_settings(
                options,
                {"algorithm": {"solar_window_start_hours": 1.0}},
            )
        with self.assertRaises(SettingsConfigurationError):
            options_with_settings(
                options,
                {"sensor_entities": {"sun": "sun.legacy"}},
            )

    def test_optional_solar_production_power_sensor_validation(self) -> None:
        settings = default_settings()
        self.assertIsNone(settings["sensor_entities"]["solar_production_power"])
        self.assertEqual(settings["power_units"]["solar_production_power"], "auto")

        # Existing configs missing solar_production_power remain valid even with partial=False.
        del settings["sensor_entities"]["solar_production_power"]
        del settings["power_units"]["solar_production_power"]
        loaded = validate_settings(settings, partial=False)
        self.assertIsNone(loaded["sensor_entities"]["solar_production_power"])
        self.assertEqual(loaded["power_units"]["solar_production_power"], "auto")

        # Blank string normalizes to None; valid entity ID is stripped.
        settings["sensor_entities"]["solar_production_power"] = "   "
        self.assertIsNone(
            validate_settings(settings)["sensor_entities"]["solar_production_power"]
        )
        settings["sensor_entities"]["solar_production_power"] = "  sensor.pv_power  "
        settings["power_units"]["solar_production_power"] = "kW"
        validated = validate_settings(settings)
        self.assertEqual(
            validated["sensor_entities"]["solar_production_power"], "sensor.pv_power"
        )
        self.assertEqual(validated["power_units"]["solar_production_power"], "kW")

        # Invalid unit is rejected.
        settings["power_units"]["solar_production_power"] = "MW"
        with self.assertRaises(SettingsConfigurationError):
            validate_settings(settings)


class TestResolveCoordinates(unittest.TestCase):
    def test_uses_home_coordinates_without_default_flag(self) -> None:
        lat, lon, used_default = resolve_coordinates(48.85, 2.35, UTC, "UTC")
        self.assertEqual((lat, lon), (48.85, 2.35))
        self.assertFalse(used_default)

    def test_ignores_zero_zero_home_coordinates_and_estimates_from_tz(self) -> None:
        lat, lon, used_default = resolve_coordinates(0.0, 0.0, UTC, "Etc/UTC")
        self.assertTrue(-90 <= lat <= 90)
        self.assertTrue(-180 <= lon <= 180)
        self.assertTrue(used_default)

    def test_missing_home_coordinates_uses_default_coordinates(self) -> None:
        lat, lon, used_default = resolve_coordinates(None, None, UTC, "Etc/UTC")
        self.assertTrue(-90 <= lat <= 90)
        self.assertTrue(-180 <= lon <= 180)
        self.assertTrue(used_default)


if __name__ == "__main__":
    unittest.main()
