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

from datetime import UTC, datetime

from hems.device_config import (
    filter_valid_device_overrides,
    set_device_override,
    update_overrides_for_group_changes,
)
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
                "debit_mean_weight": 0.8,
                "pid_kp": 0.5,
                "pid_ki": 0.1,
                "cutOffTimeBeforeSunset": 2.0,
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
                    "preset_name": "",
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
            overrides = [
                {
                    "device_group_id": "boiler",
                    "enabled": True,
                    "profile_id": "boiler",
                    "expires_at": "2026-12-26T20:00:00+00:00",
                }
            ]
            _save_yaml_sync(path, devices, groups, device_overrides=overrides)
            (
                loaded_settings,
                loaded_devices,
                loaded_groups,
                loaded_overrides,
                warnings,
            ) = _load_yaml_sync(path)
            self.assertIsNone(loaded_settings)
            self.assertEqual(warnings, [])
            self.assertEqual(loaded_devices, devices)
            self.assertEqual(loaded_groups, groups)
            self.assertEqual(loaded_overrides, overrides)

    def test_load_missing_file_returns_warning_without_raising(self) -> None:
        path = Path("C:/nonexistent_dir_for_test/missing.yaml")
        settings, devices, groups, overrides, warnings = _load_yaml_sync(path)
        self.assertIsNone(settings)
        self.assertEqual(devices, [])
        self.assertEqual(groups, [])
        self.assertEqual(overrides, [])
        self.assertEqual(warnings[0]["code"], "yaml_read_error")

    def test_load_distinguishes_absent_and_empty_device_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "hems_config.yaml"
            _save_yaml_sync(path, [], [], device_overrides=None)
            _s, _d, _g, overrides_absent, warnings = _load_yaml_sync(path)
            self.assertEqual(warnings, [])
            self.assertIsNone(overrides_absent)

            _save_yaml_sync(path, [], [], device_overrides=[])
            _s, _d, _g, overrides_empty, warnings = _load_yaml_sync(path)
            self.assertEqual(warnings, [])
            self.assertEqual(overrides_empty, [])


class TestLenientNormalization(unittest.TestCase):
    def test_normalize_device_lenient_handles_bad_values(self) -> None:
        normalized = _normalize_device_lenient(
            {"profile_id": "", "enabled": "yes"},
            0,
        )
        self.assertEqual(normalized["profile_id"], "unknown_1")
        self.assertNotIn("max_power_kw", normalized)
        self.assertNotIn("enabled", normalized)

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

    def test_normalize_group_lenient_rejects_bool_and_non_finite_power(self) -> None:
        normalized = _normalize_group_lenient(
            {
                "deviceId": "car",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "bool_val", "max_power_kw": True, "actions": []},
                    {"name": "nan_val", "max_power_kw": float("nan"), "actions": []},
                    {"name": "inf_val", "max_power_kw": float("inf"), "actions": []},
                    {"name": "neg_val", "max_power_kw": -2.5, "actions": []},
                    {"name": "ok_val", "max_power_kw": 3.5, "actions": []},
                ],
            },
            0,
        )
        powers = {p["name"]: p["max_power_kw"] for p in normalized["presets"][1:]}
        self.assertEqual(
            powers,
            {
                "bool_val": 0.0,
                "nan_val": 0.0,
                "inf_val": 0.0,
                "neg_val": 0.0,
                "ok_val": 3.5,
            },
        )


class TestCheckEntityHealth(unittest.TestCase):
    def test_reports_missing_entity_and_invalid_off_preset(self) -> None:
        hass = FakeHass(entity_ids=["switch.existing"])
        devices = [
            {
                "profile_id": "boiler",
                "device_group_id": "boiler",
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
                                "target": {"entity_id": "switch.missing"},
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

    def test_normalize_device_drops_legacy_max_power_kw(self) -> None:
        groups = [
            {
                "deviceId": "car",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "1", "max_power_kw": 1.4, "actions": []},
                ],
            }
        ]
        dev = _normalize_device_lenient(
            {
                "profile_id": "car_1",
                "device_group_id": "car",
                "preset_name": "1",
                "max_power_kw": 9.9,
            },
            0,
            variable_groups=groups,
        )
        self.assertNotIn("max_power_kw", dev)
        self.assertEqual(dev["profile_id"], "car_1")
        self.assertEqual(dev["device_group_id"], "car")
        self.assertEqual(dev["preset_name"], "1")

    def test_normalize_device_infers_missing_preset_name_from_groups(self) -> None:
        groups = [
            {
                "deviceId": "ev",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "6a", "max_power_kw": 1.4, "actions": []},
                ],
            },
            {
                "deviceId": "ev_charger",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "10a", "max_power_kw": 2.3, "actions": []},
                ],
            },
        ]
        dev_ev = _normalize_device_lenient(
            {"profile_id": "ev_6a", "device_group_id": "ev"},
            0,
            variable_groups=groups,
        )
        self.assertEqual(dev_ev["device_group_id"], "ev")
        self.assertEqual(dev_ev["preset_name"], "6a")

        dev_ev_charger = _normalize_device_lenient(
            {"profile_id": "ev_charger_10a"},
            1,
            variable_groups=groups,
        )
        self.assertEqual(dev_ev_charger["device_group_id"], "ev_charger")
        self.assertEqual(dev_ev_charger["preset_name"], "10a")

    def test_save_yaml_omits_redundant_preset_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "hems_config.yaml"
            devices = [
                {
                    "profile_id": "car_1",
                    "device_group_id": "car",
                    "preset_name": "1",
                },
                {
                    "profile_id": "custom_alias",
                    "device_group_id": "car",
                    "preset_name": "2",
                },
            ]
            _save_yaml_sync(path, devices, [])
            _settings, loaded_devices, _groups, _overrides, warnings = _load_yaml_sync(path)
            self.assertEqual(warnings, [])
            self.assertNotIn("preset_name", loaded_devices[0])
            self.assertEqual(loaded_devices[1].get("preset_name"), "2")


class TestDeviceOverrides(unittest.TestCase):
    def test_filter_valid_device_overrides_drops_only_invalid_entries(self) -> None:
        profiles = [
            {"profile_id": "car_1", "device_group_id": "car", "preset_name": "1"},
            {"profile_id": "boiler_on", "device_group_id": "boiler", "preset_name": "on"},
        ]
        raw = [
            {
                "device_group_id": "deleted_group",
                "enabled": True,
                "profile_id": "deleted_group_on",
                "expires_at": "2026-12-26T20:00:00+00:00",
            },
            {
                "device_group_id": "car",
                "enabled": True,
                "profile_id": "car_1",
                "expires_at": "2026-12-26T20:00:00+00:00",
            },
        ]
        valid, warnings = filter_valid_device_overrides(raw, profiles)
        self.assertEqual(len(valid), 1)
        self.assertEqual(valid[0]["device_group_id"], "car")
        self.assertEqual(len(warnings), 1)
        self.assertEqual(warnings[0]["code"], "unknown_override_group")

    def test_set_device_override_prunes_expired_and_replaces_same_group(self) -> None:
        profiles = [
            {"profile_id": "car_1", "device_group_id": "car", "preset_name": "1"},
            {"profile_id": "boiler_on", "device_group_id": "boiler", "preset_name": "on"},
        ]
        now = datetime(2026, 12, 26, 18, 0, tzinfo=UTC)
        existing = [
            {
                "device_group_id": "boiler",
                "enabled": True,
                "profile_id": "boiler_on",
                "expires_at": "2026-12-26T17:00:00+00:00",
            },
            {
                "device_group_id": "car",
                "enabled": True,
                "profile_id": "car_1",
                "expires_at": "2026-12-26T19:00:00+00:00",
            },
        ]
        updated = set_device_override(existing, profiles, "car_1", False, 1.0, now=now)
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["device_group_id"], "car")
        self.assertFalse(updated[0]["enabled"])
        self.assertIsNone(updated[0]["profile_id"])
        self.assertEqual(updated[0]["expires_at"], "2026-12-26T19:00:00+00:00")

    def test_set_and_filter_permanent_device_override(self) -> None:
        profiles = [
            {"profile_id": "car_1", "device_group_id": "car", "preset_name": "1"},
            {"profile_id": "boiler_on", "device_group_id": "boiler", "preset_name": "on"},
        ]
        now = datetime(2026, 12, 26, 18, 0, tzinfo=UTC)
        permanent = set_device_override([], profiles, "boiler_on", False, None, now=now)
        self.assertEqual(len(permanent), 1)
        self.assertEqual(permanent[0]["device_group_id"], "boiler")
        self.assertFalse(permanent[0]["enabled"])
        self.assertIsNone(permanent[0]["profile_id"])
        self.assertIsNone(permanent[0]["expires_at"])

        # Setting a timed override on another group preserves permanent overrides
        combined = set_device_override(permanent, profiles, "car_1", True, 1.0, now=now)
        self.assertEqual(len(combined), 2)
        self.assertIsNone(combined[0]["expires_at"])

        # Loading/filtering accepts expires_at=None with no warnings
        valid, warnings = filter_valid_device_overrides(combined, profiles)
        self.assertEqual(warnings, [])
        self.assertEqual(len(valid), 2)
        self.assertIsNone(valid[0]["expires_at"])

    def test_update_overrides_for_group_changes_renames_and_prunes(self) -> None:
        profiles = [
            {"profile_id": "ev_1", "device_group_id": "ev", "preset_name": "1"},
        ]
        existing = [
            {
                "device_group_id": "car",
                "enabled": True,
                "profile_id": "car_1",
                "expires_at": "2026-12-26T20:00:00+00:00",
            },
            {
                "device_group_id": "boiler",
                "enabled": True,
                "profile_id": "boiler_on",
                "expires_at": "2026-12-26T20:00:00+00:00",
            },
        ]
        updated = update_overrides_for_group_changes(
            existing,
            profiles,
            deleted_group_ids={"boiler"},
            deleted_preset_ids=set(),
            renamed_groups={"car": "ev"},
            renamed_profile_ids={"car_1": "ev_1"},
        )
        self.assertEqual(len(updated), 1)
        self.assertEqual(updated[0]["device_group_id"], "ev")
        self.assertEqual(updated[0]["profile_id"], "ev_1")


if __name__ == "__main__":
    unittest.main()
