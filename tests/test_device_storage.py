"""Unit tests for YAML device storage, normalization, and entity health checks."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import sys
import tempfile
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg

if "homeassistant" not in sys.modules:
    ha_mod = types.ModuleType("homeassistant")
    ha_ce = types.ModuleType("homeassistant.config_entries")
    ha_core = types.ModuleType("homeassistant.core")
    ha_ce.ConfigEntry = object
    ha_core.HomeAssistant = object
    sys.modules["homeassistant"] = ha_mod
    sys.modules["homeassistant.config_entries"] = ha_ce
    sys.modules["homeassistant.core"] = ha_core

from hems.device_storage import (
    _flatten_debit_controllers,
    _load_yaml_sync,
    _nest_debit_controllers,
    _normalize_device_lenient,
    _normalize_group_lenient,
    _save_yaml_sync,
    check_entity_health,
)


@dataclass
class FakeState:
    state: str


class FakeStates:
    def __init__(self, entity_ids: list[str] | None = None) -> None:
        self._states = {eid: FakeState("off") for eid in (entity_ids or [])}

    def get(self, entity_id: str) -> FakeState | None:
        return self._states.get(entity_id)

    def async_entity_ids(self) -> list[str]:
        return list(self._states.keys())


class FakeHass:
    def __init__(self, entity_ids: list[str] | None = None) -> None:
        self.states = FakeStates(entity_ids)


class TestDebitControllerNesting(unittest.TestCase):
    def test_nest_and_flatten_roundtrip(self) -> None:
        settings = {
            "enabled": True,
            "algorithm": {
                "debit_strategy": "pid",
                "debit_precision_digits": 3,
                "debit_mean_weight": 0.8,
                "pid_kp": 0.5,
                "pid_ki": 0.1,
                "minimum_panel_production_percent": 10.0,
            },
        }
        nested = _nest_debit_controllers(settings)
        self.assertIn("debit_controllers", nested["algorithm"])
        self.assertEqual(
            nested["algorithm"]["debit_controllers"]["debit_strategy"], "pid"
        )
        self.assertEqual(
            nested["algorithm"]["debit_controllers"]["pid"]["pid_kp"], 0.5
        )
        self.assertEqual(
            nested["algorithm"]["debit_controllers"]["weighted"]["debit_mean_weight"],
            0.8,
        )

        flattened = _flatten_debit_controllers(nested)
        self.assertEqual(flattened["algorithm"], settings["algorithm"])


class TestYamlRoundTrip(unittest.TestCase):
    def test_save_and_load_yaml_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "hems_config.yaml"
            devices = [
                {
                    "profile_id": "boiler",
                    "device_group_id": "boiler",
                    "max_power_kw": 2.2,
                    "entity_id": "switch.boiler",
                    "mode_value": None,
                    "enabled": True,
                }
            ]
            groups = [
                {
                    "deviceId": "car",
                    "presets": [
                        {
                            "name": "off",
                            "actions": [
                                {
                                    "action": "switch.turn_off",
                                    "target": {"entity_id": "switch.car"},
                                }
                            ],
                        },
                        {
                            "name": "low",
                            "max_power_kw": 1.4,
                            "actions": [
                                {
                                    "action": "switch.turn_on",
                                    "target": {"entity_id": "switch.car"},
                                }
                            ],
                        },
                    ],
                }
            ]
            _save_yaml_sync(path, devices, groups)
            loaded_settings, loaded_devices, loaded_groups, warnings = _load_yaml_sync(
                path
            )
            self.assertIsNone(loaded_settings)
            self.assertEqual(warnings, [])
            self.assertEqual(loaded_devices, devices)
            self.assertEqual(loaded_groups, groups)

    def test_load_missing_file_returns_warning_without_raising(self) -> None:
        path = Path("C:/nonexistent_dir_for_test/missing.yaml")
        settings, devices, groups, warnings = _load_yaml_sync(path)
        self.assertIsNone(settings)
        self.assertEqual(devices, [])
        self.assertEqual(groups, [])
        self.assertEqual(warnings[0]["code"], "yaml_read_error")


class TestLenientNormalization(unittest.TestCase):
    def test_normalize_device_lenient_handles_bad_values(self) -> None:
        normalized = _normalize_device_lenient(
            {"profile_id": "", "max_power_kw": -5, "enabled": "yes"},
            0,
        )
        self.assertEqual(normalized["profile_id"], "unknown_1")
        self.assertEqual(normalized["max_power_kw"], 1.0)
        self.assertTrue(normalized["enabled"])

    def test_normalize_group_lenient_skips_non_dict_entries(self) -> None:
        normalized = _normalize_group_lenient(
            {
                "deviceId": "car",
                "presets": [
                    "not-a-dict",
                    {
                        "name": "off",
                        "actions": [{"action": "switch.turn_off", "target": {"entity_id": "switch.car"}}],
                    },
                ],
            },
            0,
        )
        self.assertEqual(normalized["deviceId"], "car")
        self.assertEqual(len(normalized["presets"]), 1)
        self.assertEqual(normalized["presets"][0]["name"], "off")


class TestCheckEntityHealth(unittest.TestCase):
    def test_reports_missing_entity_and_invalid_off_preset(self) -> None:
        hass = FakeHass(entity_ids=["switch.existing"])
        devices = [
            {
                "profile_id": "boiler",
                "device_group_id": "boiler",
                "max_power_kw": 2.2,
                "entity_id": "switch.missing",
            }
        ]
        groups = [
            {
                "deviceId": "car",
                "presets": [
                    {
                        "name": "wrong_off",
                        "actions": [
                            {
                                "action": "switch.turn_off",
                                "target": {"entity_id": "switch.existing"},
                            }
                        ],
                    },
                    {
                        "name": "low",
                        "max_power_kw": 1.4,
                        "actions": [],
                    },
                ],
            }
        ]
        warnings = check_entity_health(hass, devices, groups)
        codes = {w["code"] for w in warnings}
        self.assertIn("invalid_off_preset", codes)
        self.assertIn("empty_actions", codes)
        self.assertIn("missing_entity", codes)

    def test_normalize_device_resolves_power_from_preset(self) -> None:
        groups = [
            {
                "deviceId": "car",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "1", "max_power_kw": 1.4, "actions": []},
                    {"name": "2", "max_power_kw": 1.62, "actions": []},
                ],
            }
        ]
        # Missing max_power_kw in priority should resolve from preset
        dev1 = _normalize_device_lenient(
            {"profile_id": "car_1", "device_group_id": "car"},
            0,
            variable_groups=groups,
        )
        self.assertEqual(dev1["max_power_kw"], 1.4)

        # Stale default max_power_kw (1.0) in priority should use preset value (1.62)
        dev2 = _normalize_device_lenient(
            {"profile_id": "car_2", "device_group_id": "car", "max_power_kw": 1.0},
            1,
            variable_groups=groups,
        )
        self.assertEqual(dev2["max_power_kw"], 1.62)


if __name__ == "__main__":
    unittest.main()
