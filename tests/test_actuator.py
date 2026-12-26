"""Unit tests for actuator adapter, entity binding validation, and migration matching."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import sys
import types
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg

from hems.actuator import (
    HomeAssistantActuator,
    SimulatedActuator,
    reconcile_enabled_profile_ids,
)
from hems.device_config import (
    DeviceConfigurationError,
    format_preset_id,
    get_variable_groups,
    parse_preset_id,
    validate_device_profiles,
    validate_device_profiles_against_groups,
    validate_variable_groups,
)
from hems.settings import validate_settings, default_settings


@dataclass
class FakeState:
    state: str
    attributes: dict | None = None


class FakeStates:
    def __init__(self, initial: dict[str, str] | None = None) -> None:
        self._states = {k: FakeState(v) for k, v in (initial or {}).items()}

    def get(self, entity_id: str) -> FakeState | None:
        return self._states.get(entity_id)

    def set(self, entity_id: str, value: str) -> None:
        self._states[entity_id] = FakeState(value)


class FakeServices:
    def __init__(self, fail_for: set[str] | None = None) -> None:
        self.calls: list[tuple[str, str, dict]] = []
        self._fail_for = fail_for or set()

    async def async_call(
        self, domain: str, service: str, data: dict, blocking: bool = False
    ) -> None:
        entity_id = data.get("entity_id", "")
        if entity_id in self._fail_for:
            raise RuntimeError(f"Service call failed for {entity_id}")
        self.calls.append((domain, service, dict(data)))


class FakeHass:
    def __init__(
        self,
        states: dict[str, str] | None = None,
        fail_for: set[str] | None = None,
    ) -> None:
        self.states = FakeStates(states)
        self.services = FakeServices(fail_for)


class TestActuator(unittest.TestCase):
    def test_dry_run_mode_setting_validation(self) -> None:
        settings = default_settings()
        self.assertFalse(settings["dry_run_mode"])
        settings["dry_run_mode"] = True
        validated = validate_settings(settings)
        self.assertTrue(validated["dry_run_mode"])


def _ev_charger_group() -> dict:
    return {
        "deviceId": "car",
        "presets": [
            {
                "name": "off",
                "actions": [
                    {
                        "action": "switch.turn_off",
                        "target": {"entity_id": "switch.ev_charger"},
                    }
                ],
            },
            {
                "name": "car1",
                "max_power_kw": 1.4,
                "actions": [
                    {
                        "action": "number.set_value",
                        "target": {"entity_id": "number.ev_charger_current"},
                        "data": {"value": 6},
                    },
                    {
                        "action": "number.set_value",
                        "target": {"entity_id": "number.ev_charger_charge_limit"},
                        "data": {"value": 80},
                    },
                    {
                        "action": "switch.turn_on",
                        "target": {"entity_id": "switch.ev_charger_single_phase"},
                    },
                    {
                        "action": "switch.turn_on",
                        "target": {"entity_id": "switch.ev_charger"},
                    },
                ],
            },
            {
                "name": "car2",
                "max_power_kw": 11.0,
                "actions": [
                    {
                        "action": "number.set_value",
                        "target": {"entity_id": "number.ev_charger_current"},
                        "data": {"value": 16},
                    },
                    {
                        "action": "switch.turn_off",
                        "target": {"entity_id": "switch.ev_charger_single_phase"},
                    },
                    {
                        "action": "switch.turn_on",
                        "target": {"entity_id": "switch.ev_charger"},
                    },
                ],
            },
        ],
    }


class TestVariableDeviceGroups(unittest.TestCase):
    def test_composite_id_roundtrip(self) -> None:
        cid = format_preset_id("car", "car1")
        self.assertEqual(cid, "car_car1")

    def test_parse_preset_id_exact_pair_lookup_with_prefix_collision(self) -> None:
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
        self.assertEqual(parse_preset_id("ev_6a", groups), ("ev", "6a"))
        self.assertEqual(
            parse_preset_id("ev_charger_10a", groups), ("ev_charger", "10a")
        )
        self.assertEqual(
            parse_preset_id("ev_charger_off", groups), ("ev_charger", "off")
        )
        self.assertIsNone(parse_preset_id("ev_unknown", groups))

    def test_legacy_config_returns_empty_groups(self) -> None:
        self.assertEqual(get_variable_groups({}), [])

    def test_validate_ev_charger_group(self) -> None:
        groups = validate_variable_groups([_ev_charger_group()])
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["deviceId"], "car")
        self.assertEqual(len(groups[0]["presets"]), 3)
        self.assertEqual(groups[0]["presets"][0]["name"], "off")

    def test_validate_single_preset_group_without_presets_list(self) -> None:
        groups = validate_variable_groups(
            [
                {
                    "deviceId": "boiler",
                    "presets": [
                        {
                            "name": "off",
                            "actions": [
                                {
                                    "action": "switch.turn_off",
                                    "target": {"entity_id": "switch.boiler"},
                                }
                            ],
                        },
                        {
                            "name": "on",
                            "max_power_kw": 2.2,
                            "actions": [
                                {
                                    "action": "switch.turn_on",
                                    "target": {"entity_id": "switch.boiler"},
                                }
                            ],
                        },
                    ],
                }
            ]
        )
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["deviceId"], "boiler")
        self.assertEqual(len(groups[0]["presets"]), 2)
        self.assertEqual(groups[0]["presets"][1]["name"], "on")
        self.assertEqual(groups[0]["presets"][1]["max_power_kw"], 2.2)

    def test_reject_duplicate_group_id(self) -> None:
        with self.assertRaises(DeviceConfigurationError):
            validate_variable_groups([_ev_charger_group(), _ev_charger_group()])

    def test_allow_empty_switch_entity_id(self) -> None:
        group = _ev_charger_group()
        group["presets"][0]["actions"][0]["target"]["entity_id"] = ""
        groups = validate_variable_groups([group])
        self.assertEqual(groups[0]["presets"][0]["actions"][0]["target"]["entity_id"], "")

    def test_reject_duplicate_entity_or_preset_name(self) -> None:
        group = _ev_charger_group()
        group["presets"].append({"name": "car1", "actions": []})
        with self.assertRaises(DeviceConfigurationError):
            validate_variable_groups([group])

    def test_missing_group_or_preset_warns_without_raising(self) -> None:
        groups = validate_variable_groups([_ev_charger_group()])
        profiles = validate_device_profiles(
            [
                {"profile_id": "car_missing", "device_group_id": "car"},
                {"profile_id": "unknown_on", "device_group_id": "unknown"},
            ]
        )
        with self.assertLogs("hems.device_config", level="WARNING"):
            validate_device_profiles_against_groups(profiles, groups)

    def test_ha_actuator_variable_group_on_switch_off_order(self) -> None:
        groups = validate_variable_groups([_ev_charger_group()])
        profiles = validate_device_profiles(
            [
                {"profile_id": "car_car1", "device_group_id": "car"},
                {"profile_id": "car_car2", "device_group_id": "car"},
            ]
        )
        hass = FakeHass(
            {
                "switch.ev_charger": "off",
                "number.ev_charger_current": "0",
                "number.ev_charger_charge_limit": "50",
                "switch.ev_charger_single_phase": "off",
            }
        )
        actuator = HomeAssistantActuator(hass)

        # 1. Turn ON: execute car1 actions in order.
        asyncio.run(actuator.apply(profiles, ["car_car1"], [], variable_groups=groups))
        self.assertEqual(
            hass.services.calls,
            [
                ("number", "set_value", {"entity_id": "number.ev_charger_current", "value": 6}),
                ("number", "set_value", {"entity_id": "number.ev_charger_charge_limit", "value": 80}),
                ("switch", "turn_on", {"entity_id": "switch.ev_charger_single_phase"}),
                ("switch", "turn_on", {"entity_id": "switch.ev_charger"}),
            ],
        )

        # Update fake states to reflect car1 being active.
        hass.states.set("switch.ev_charger", "on")
        hass.states.set("number.ev_charger_current", "6")
        hass.states.set("number.ev_charger_charge_limit", "80")
        hass.states.set("switch.ev_charger_single_phase", "on")
        hass.services.calls.clear()

        # 2. Switch active presets: execute car2 actions.
        asyncio.run(
            actuator.apply(profiles, ["car_car2"], ["car_car1"], variable_groups=groups)
        )
        self.assertEqual(
            hass.services.calls,
            [
                ("number", "set_value", {"entity_id": "number.ev_charger_current", "value": 16}),
                ("switch", "turn_off", {"entity_id": "switch.ev_charger_single_phase"}),
            ],
        )

        # Update fake states to reflect car2 being active.
        hass.states.set("number.ev_charger_current", "16")
        hass.states.set("switch.ev_charger_single_phase", "off")
        hass.services.calls.clear()

        # 3. Turn OFF: execute off preset actions.
        asyncio.run(actuator.apply(profiles, [], ["car_car2"], variable_groups=groups))
        self.assertEqual(
            hass.services.calls,
            [
                ("switch", "turn_off", {"entity_id": "switch.ev_charger"}),
            ],
        )

    def test_simulated_actuator_tracks_variable_group_entities(self) -> None:
        groups = validate_variable_groups([_ev_charger_group()])
        profiles = validate_device_profiles(
            [{"profile_id": "car_car1", "device_group_id": "car"}]
        )
        actuator = SimulatedActuator()
        states = asyncio.run(
            actuator.apply(profiles, ["car_car1"], [], variable_groups=groups)
        )
        self.assertTrue(states["car_car1"]["enabled"])
        self.assertTrue(states["car_car1"]["simulated"])
        self.assertTrue(states["car_car1"]["applied"])
        self.assertNotIn("car", states)
        self.assertEqual(len(actuator.actions), 4)
        self.assertEqual(actuator.actions[-1]["action"], "switch.turn_on")

    def test_ha_actuator_reports_service_call_error(self) -> None:
        groups = validate_variable_groups([_ev_charger_group()])
        profiles = validate_device_profiles(
            [
                {"profile_id": "car_car1", "device_group_id": "car"},
                {"profile_id": "car_car2", "device_group_id": "car"},
            ]
        )
        hass = FakeHass(
            {
                "switch.ev_charger": "off",
                "number.ev_charger_current": "0",
                "number.ev_charger_charge_limit": "50",
                "switch.ev_charger_single_phase": "off",
            },
            fail_for={"switch.ev_charger"},
        )
        actuator = HomeAssistantActuator(hass)
        states = asyncio.run(
            actuator.apply(profiles, ["car_car1"], [], variable_groups=groups)
        )
        self.assertFalse(states["car_car1"]["applied"])
        self.assertIn("switch.ev_charger", states["car_car1"]["error"])
        self.assertFalse(states["car_car1"]["simulated"])
        self.assertTrue(states["car_car2"]["applied"])
        self.assertNotIn("error", states["car_car2"])
        self.assertNotIn("car", states)


class TestStartupReconciliation(unittest.TestCase):
    def test_reconcile_detects_active_ev_preset(self) -> None:
        groups = validate_variable_groups([_ev_charger_group()])
        profiles = validate_device_profiles(
            [
                {"profile_id": "car_car1", "device_group_id": "car"},
                {"profile_id": "car_car2", "device_group_id": "car"},
            ]
        )
        hass = FakeHass(
            {
                "switch.ev_charger": "on",
                "number.ev_charger_current": "16",
                "switch.ev_charger_single_phase": "off",
            }
        )
        self.assertEqual(
            reconcile_enabled_profile_ids(hass, profiles, groups),
            ["car_car2"],
        )

    def test_reconcile_ignores_off_or_unavailable_entities(self) -> None:
        groups = validate_variable_groups([_ev_charger_group()])
        profiles = validate_device_profiles(
            [{"profile_id": "car_car1", "device_group_id": "car"}]
        )
        hass = FakeHass(
            {
                "switch.ev_charger": "on",
                "number.ev_charger_current": "unavailable",
                "number.ev_charger_charge_limit": "80",
                "switch.ev_charger_single_phase": "on",
            }
        )
        self.assertEqual(reconcile_enabled_profile_ids(hass, profiles, groups), [])

    def test_reconcile_prefers_most_specific_preset_and_skips_ties(self) -> None:
        groups = validate_variable_groups(
            [
                {
                    "deviceId": "pump",
                    "presets": [
                        {"name": "off", "actions": []},
                        {
                            "name": "low",
                            "max_power_kw": 0.5,
                            "actions": [
                                {
                                    "action": "switch.turn_on",
                                    "target": {"entity_id": "switch.pump"},
                                }
                            ],
                        },
                        {
                            "name": "high",
                            "max_power_kw": 1.5,
                            "actions": [
                                {
                                    "action": "switch.turn_on",
                                    "target": {"entity_id": "switch.pump"},
                                },
                                {
                                    "action": "switch.turn_on",
                                    "target": {"entity_id": "switch.pump_boost"},
                                },
                            ],
                        },
                    ],
                },
                {
                    "deviceId": "dup",
                    "presets": [
                        {"name": "off", "actions": []},
                        {
                            "name": "a",
                            "max_power_kw": 1.0,
                            "actions": [
                                {
                                    "action": "switch.turn_on",
                                    "target": {"entity_id": "switch.dup"},
                                }
                            ],
                        },
                        {
                            "name": "b",
                            "max_power_kw": 1.0,
                            "actions": [
                                {
                                    "action": "switch.turn_on",
                                    "target": {"entity_id": "switch.dup"},
                                }
                            ],
                        },
                    ],
                },
            ]
        )
        profiles = validate_device_profiles(
            [
                {"profile_id": "pump_low", "device_group_id": "pump"},
                {"profile_id": "pump_high", "device_group_id": "pump"},
                {"profile_id": "dup_a", "device_group_id": "dup"},
                {"profile_id": "dup_b", "device_group_id": "dup"},
            ]
        )
        hass = FakeHass(
            {
                "switch.pump": "on",
                "switch.pump_boost": "on",
                "switch.dup": "on",
            }
        )
        with self.assertLogs("hems.actuator", level="WARNING"):
            result = reconcile_enabled_profile_ids(hass, profiles, groups)
        self.assertEqual(result, ["pump_high"])

    def test_reconcile_detects_active_climate_turn_on(self) -> None:
        groups = validate_variable_groups(
            [
                {
                    "deviceId": "floor",
                    "presets": [
                        {
                            "name": "off",
                            "actions": [
                                {
                                    "action": "climate.turn_off",
                                    "target": {"entity_id": "climate.bath"},
                                }
                            ],
                        },
                        {
                            "name": "on",
                            "max_power_kw": 0.35,
                            "actions": [
                                {
                                    "action": "climate.turn_on",
                                    "target": {"entity_id": "climate.bath"},
                                }
                            ],
                        },
                    ],
                }
            ]
        )
        profiles = validate_device_profiles(
            [{"profile_id": "floor_on", "device_group_id": "floor"}]
        )
        hass = FakeHass({"climate.bath": "heat"})
        self.assertEqual(reconcile_enabled_profile_ids(hass, profiles, groups), ["floor_on"])
        hass.states.set("climate.bath", "off")
        self.assertEqual(reconcile_enabled_profile_ids(hass, profiles, groups), [])


if __name__ == "__main__":
    unittest.main()
