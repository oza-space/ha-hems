"""Unit tests for actuator adapter, entity binding validation, and migration matching."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import sys
import types
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]
if "sol_assistant_2" not in sys.modules:
    pkg = types.ModuleType("sol_assistant_2")
    pkg.__path__ = [str(ROOT)]
    sys.modules["sol_assistant_2"] = pkg

from sol_assistant_2.actuator import HomeAssistantActuator, SimulatedActuator
from sol_assistant_2.device_config import (
    DeviceConfigurationError,
    match_unbound_profiles,
    validate_device_profiles,
)
from sol_assistant_2.settings import validate_settings, default_settings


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


class TestDeviceConfigBindingValidation(unittest.TestCase):
    def test_unbound_profile_is_valid_with_null_defaults(self) -> None:
        profiles = validate_device_profiles(
            [{"profile_id": "boiler", "device_group_id": "boiler", "max_power_kw": 2.2}]
        )
        self.assertIsNone(profiles[0]["entity_id"])
        self.assertIsNone(profiles[0]["mode_value"])

    def test_invalid_entity_id_rejected(self) -> None:
        with self.assertRaises(DeviceConfigurationError):
            validate_device_profiles(
                [
                    {
                        "profile_id": "boiler",
                        "device_group_id": "boiler",
                        "max_power_kw": 2.2,
                        "entity_id": "not_an_entity_id",
                    }
                ]
            )

    def test_unsupported_domain_rejected(self) -> None:
        with self.assertRaises(DeviceConfigurationError):
            validate_device_profiles(
                [
                    {
                        "profile_id": "lamp",
                        "device_group_id": "lamp",
                        "max_power_kw": 0.1,
                        "entity_id": "light.living_room",
                    }
                ]
            )

    def test_input_number_requires_numeric_mode_value(self) -> None:
        with self.assertRaises(DeviceConfigurationError):
            validate_device_profiles(
                [
                    {
                        "profile_id": "car1",
                        "device_group_id": "car",
                        "max_power_kw": 1.4,
                        "entity_id": "input_number.ev_amps",
                    }
                ]
            )
        profiles = validate_device_profiles(
            [
                {
                    "profile_id": "car1",
                    "device_group_id": "car",
                    "max_power_kw": 1.4,
                    "entity_id": "input_number.ev_amps",
                    "mode_value": 6,
                }
            ]
        )
        self.assertEqual(profiles[0]["mode_value"], 6.0)

    def test_input_select_requires_non_empty_option(self) -> None:
        with self.assertRaises(DeviceConfigurationError):
            validate_device_profiles(
                [
                    {
                        "profile_id": "car1",
                        "device_group_id": "car",
                        "max_power_kw": 1.4,
                        "entity_id": "input_select.ev_mode",
                        "mode_value": "",
                    }
                ]
            )

    def test_migration_matching_does_not_overwrite_explicit_binding(self) -> None:
        profiles = [
            {
                "profile_id": "boiler",
                "device_group_id": "boiler",
                "max_power_kw": 2.2,
                "entity_id": "switch.my_custom_boiler",
                "mode_value": None,
            },
            {
                "profile_id": "heatingPump",
                "device_group_id": "heatingPump",
                "max_power_kw": 1.5,
                "entity_id": None,
                "mode_value": None,
            },
            {
                "profile_id": "ambiguous",
                "device_group_id": "ambiguous",
                "max_power_kw": 1.0,
                "entity_id": None,
                "mode_value": None,
            },
        ]
        existing = [
            "switch.boiler",
            "switch.heatingpump",
            "switch.ambiguous",
            "input_boolean.ambiguous",
        ]
        matched, changed = match_unbound_profiles(profiles, existing)
        self.assertTrue(changed)
        self.assertEqual(matched[0]["entity_id"], "switch.my_custom_boiler")
        self.assertEqual(matched[1]["entity_id"], "switch.heatingpump")
        self.assertIsNone(matched[2]["entity_id"])


class TestActuator(unittest.TestCase):
    def test_simulated_actuator_records_without_service_calls(self) -> None:
        actuator = SimulatedActuator()
        profiles = [
            {
                "profile_id": "boiler",
                "device_group_id": "boiler",
                "max_power_kw": 2.2,
                "entity_id": "switch.boiler",
                "mode_value": None,
            }
        ]
        states = asyncio.run(actuator.apply(profiles, ["boiler"], []))
        self.assertTrue(states["boiler"]["enabled"])
        self.assertTrue(states["boiler"]["simulated"])
        self.assertEqual(len(actuator.actions), 1)
        self.assertEqual(actuator.actions[0]["action"], "enable")

    def test_ha_actuator_idempotent_switch(self) -> None:
        hass = FakeHass({"switch.boiler": "on"})
        actuator = HomeAssistantActuator(hass)
        profiles = [
            {
                "profile_id": "boiler",
                "device_group_id": "boiler",
                "max_power_kw": 2.2,
                "entity_id": "switch.boiler",
                "mode_value": None,
            }
        ]
        asyncio.run(actuator.apply(profiles, ["boiler"], []))
        self.assertEqual(hass.services.calls, [])

        hass.states.set("switch.boiler", "off")
        asyncio.run(actuator.apply(profiles, ["boiler"], []))
        self.assertEqual(
            hass.services.calls,
            [("switch", "turn_on", {"entity_id": "switch.boiler"})],
        )

    def test_ha_actuator_automation_only_on_transition(self) -> None:
        hass = FakeHass({"automation.start_car": "on"})
        actuator = HomeAssistantActuator(hass)
        profiles = [
            {
                "profile_id": "car1",
                "device_group_id": "car",
                "max_power_kw": 1.4,
                "entity_id": "automation.start_car",
                "mode_value": None,
            }
        ]
        # disabled -> enabled triggers
        asyncio.run(actuator.apply(profiles, ["car1"], []))
        self.assertEqual(len(hass.services.calls), 1)
        self.assertEqual(hass.services.calls[0][1], "trigger")

        # enabled -> enabled does not trigger again
        hass.services.calls.clear()
        asyncio.run(actuator.apply(profiles, ["car1"], ["car1"]))
        self.assertEqual(hass.services.calls, [])

        # disable is a no-op
        asyncio.run(actuator.apply(profiles, [], ["car1"]))
        self.assertEqual(hass.services.calls, [])

    def test_grouped_mode_switch_does_not_flicker_shared_entity(self) -> None:
        hass = FakeHass({"input_number.ev_amps": "6"})
        actuator = HomeAssistantActuator(hass)
        profiles = [
            {
                "profile_id": "car1",
                "device_group_id": "car",
                "max_power_kw": 1.4,
                "entity_id": "input_number.ev_amps",
                "mode_value": 6.0,
            },
            {
                "profile_id": "car2",
                "device_group_id": "car",
                "max_power_kw": 1.62,
                "entity_id": "input_number.ev_amps",
                "mode_value": 8.0,
            },
        ]
        asyncio.run(actuator.apply(profiles, ["car2"], ["car1"]))
        self.assertEqual(
            hass.services.calls,
            [
                (
                    "input_number",
                    "set_value",
                    {"entity_id": "input_number.ev_amps", "value": 8.0},
                )
            ],
        )

    def test_service_failure_is_isolated(self) -> None:
        hass = FakeHass(
            {"switch.boiler": "off", "switch.pump": "off"},
            fail_for={"switch.boiler"},
        )
        actuator = HomeAssistantActuator(hass)
        profiles = [
            {
                "profile_id": "boiler",
                "device_group_id": "boiler",
                "max_power_kw": 2.2,
                "entity_id": "switch.boiler",
                "mode_value": None,
            },
            {
                "profile_id": "pump",
                "device_group_id": "pump",
                "max_power_kw": 1.5,
                "entity_id": "switch.pump",
                "mode_value": None,
            },
        ]
        asyncio.run(actuator.apply(profiles, ["boiler", "pump"], []))
        self.assertEqual(
            hass.services.calls,
            [("switch", "turn_on", {"entity_id": "switch.pump"})],
        )

    def test_dry_run_mode_setting_validation(self) -> None:
        settings = default_settings()
        self.assertFalse(settings["dry_run_mode"])
        settings["dry_run_mode"] = True
        validated = validate_settings(settings)
        self.assertTrue(validated["dry_run_mode"])

    def test_ha_actuator_climate_floor_thermostats(self) -> None:
        hass = FakeHass(
            {
                "climate.master_bathroom_floor": "off",
                "climate.guest_bathroom_floor": "heat",
            }
        )
        actuator = HomeAssistantActuator(hass)
        profiles = validate_device_profiles(
            [
                {
                    "profile_id": "heatingFloorMasterBathroom",
                    "device_group_id": "heatingFloorMasterBathroom",
                    "max_power_kw": 0.35,
                    "entity_id": "climate.master_bathroom_floor",
                },
                {
                    "profile_id": "heatingFloorGuestBathroom",
                    "device_group_id": "heatingFloorGuestBathroom",
                    "max_power_kw": 0.15,
                    "entity_id": "climate.guest_bathroom_floor",
                    "mode_value": "heat",
                },
            ]
        )
        # Enable both: master transitions off -> heat; guest is already heat (idempotent)
        asyncio.run(
            actuator.apply(
                profiles,
                ["heatingFloorMasterBathroom", "heatingFloorGuestBathroom"],
                [],
            )
        )
        self.assertEqual(
            hass.services.calls,
            [
                (
                    "climate",
                    "set_hvac_mode",
                    {
                        "entity_id": "climate.master_bathroom_floor",
                        "hvac_mode": "heat",
                    },
                )
            ],
        )

        # Disable guest: heat -> off; master already off in fake state (idempotent)
        hass.services.calls.clear()
        asyncio.run(
            actuator.apply(
                profiles,
                [],
                ["heatingFloorMasterBathroom", "heatingFloorGuestBathroom"],
            )
        )
        self.assertEqual(
            hass.services.calls,
            [
                (
                    "climate",
                    "set_hvac_mode",
                    {
                        "entity_id": "climate.guest_bathroom_floor",
                        "hvac_mode": "off",
                    },
                )
            ],
        )


if __name__ == "__main__":
    unittest.main()
