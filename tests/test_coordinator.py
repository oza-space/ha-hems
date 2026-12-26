"""Unit tests for HemsCoordinator sensor availability handling and recovery."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg


def _install_ha_stubs() -> None:
    ha_mod = types.ModuleType("homeassistant")
    ha_util = types.ModuleType("homeassistant.util")
    ha_dt = types.ModuleType("homeassistant.util.dt")
    ha_dt.now = lambda: datetime.now(UTC)
    ha_dt.get_default_time_zone = lambda: UTC

    ha_ce = types.ModuleType("homeassistant.config_entries")
    ha_ce.ConfigEntry = object

    ha_core = types.ModuleType("homeassistant.core")
    ha_core.Event = object
    ha_core.HomeAssistant = object
    ha_core.callback = lambda fn: fn

    ha_helpers = types.ModuleType("homeassistant.helpers")
    ha_debounce = types.ModuleType("homeassistant.helpers.debounce")

    class _FakeDebouncer:
        def __init__(self, *args, **kwargs) -> None:
            pass

    ha_debounce.Debouncer = _FakeDebouncer

    ha_event = types.ModuleType("homeassistant.helpers.event")
    ha_event.async_track_state_change_event = lambda *args, **kwargs: (lambda: None)

    ha_uc = types.ModuleType("homeassistant.helpers.update_coordinator")

    class _FakeCoordinator:
        def __init__(self, hass, logger, **kwargs) -> None:
            self.hass = hass
            self.logger = logger
            self.config_entry = kwargs.get("config_entry")
            self.data = None

        def __class_getitem__(cls, item):
            return cls

    ha_uc.TimestampDataUpdateCoordinator = _FakeCoordinator

    sys.modules.setdefault("homeassistant", ha_mod)
    sys.modules.setdefault("homeassistant.util", ha_util)
    sys.modules.setdefault("homeassistant.util.dt", ha_dt)
    sys.modules.setdefault("homeassistant.config_entries", ha_ce)
    sys.modules.setdefault("homeassistant.core", ha_core)
    sys.modules.setdefault("homeassistant.helpers", ha_helpers)
    sys.modules.setdefault("homeassistant.helpers.debounce", ha_debounce)
    sys.modules.setdefault("homeassistant.helpers.event", ha_event)
    sys.modules.setdefault("homeassistant.helpers.update_coordinator", ha_uc)


_install_ha_stubs()

from hems.api import SensorData
from hems.coordinator import HemsCoordinator
from hems.settings import default_settings


@dataclass
class FakeState:
    state: str
    attributes: dict | None = None

    def __post_init__(self) -> None:
        if self.attributes is None:
            self.attributes = {}


class FakeStates:
    def __init__(self, initial: dict[str, FakeState] | None = None) -> None:
        self._states = dict(initial or {})

    def get(self, entity_id: str) -> FakeState | None:
        return self._states.get(entity_id)

    def set(self, entity_id: str, value: str, unit: str | None = None) -> None:
        attrs = {"unit_of_measurement": unit} if unit else {}
        self._states[entity_id] = FakeState(value, attrs)


class FakeBus:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    def async_fire(self, event_type: str, event_data: dict) -> None:
        self.events.append((event_type, dict(event_data)))


class FakeConfig:
    latitude = 55.6
    longitude = 12.5
    time_zone = "UTC"


class FakeHass:
    def __init__(self, states: dict[str, FakeState] | None = None) -> None:
        self.states = FakeStates(states)
        self.bus = FakeBus()
        self.config = FakeConfig()


class FakeConfigEntry:
    def __init__(self, entry_id: str = "entry-1", options: dict | None = None) -> None:
        self.entry_id = entry_id
        self.options = dict(options or {})


class FakeActuator:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], list[str]]] = []

    async def apply(
        self, profiles, enabled_profile_ids, previous_enabled_profile_ids, variable_groups=None
    ):
        enabled = list(enabled_profile_ids)
        prev = list(previous_enabled_profile_ids)
        self.calls.append((enabled, prev))
        return {
            p["profile_id"]: {"enabled": p["profile_id"] in enabled, "simulated": True}
            for p in profiles
        }


def _make_healthy_states(settings: dict) -> dict[str, FakeState]:
    entities = settings["sensor_entities"]
    return {
        entities["import_from_grid_power"]: FakeState("0", {"unit_of_measurement": "W"}),
        entities["export_to_grid_power"]: FakeState("2000", {"unit_of_measurement": "W"}),
        entities["battery_charging_power"]: FakeState("0", {"unit_of_measurement": "W"}),
        entities["battery_discharging_power"]: FakeState("0", {"unit_of_measurement": "W"}),
        entities["state_of_charge"]: FakeState("80"),
    }


class TestCoordinatorSensorAvailability(unittest.TestCase):
    def _build_coordinator(
        self, timeout_seconds: float = 60.0
    ) -> tuple[HemsCoordinator, FakeHass, FakeActuator, dict]:
        settings = default_settings()
        settings["sensor_unavailable_timeout_seconds"] = timeout_seconds
        settings["dry_run_mode"] = True
        hass = FakeHass(_make_healthy_states(settings))
        entry = FakeConfigEntry()
        profiles = [{"profile_id": "car_1", "device_group_id": "car"}]
        groups = [
            {
                "deviceId": "car",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "1", "max_power_kw": 1.4, "actions": []},
                ],
            }
        ]
        coordinator = HemsCoordinator(
            hass,
            entry,
            settings=settings,
            profiles=profiles,
            variable_groups=groups,
            device_overrides=[],
        )
        actuator = FakeActuator()
        coordinator.actuator = actuator
        coordinator.data = SensorData(
            prevSolarDebitKw=2.0,
            battery_set_for_charging=False,
            solar_production_time=True,
            enabled_profile_ids=["car_1"],
            enabled_device_power_kw=1.4,
        )
        coordinator.api.calculateSensors = MagicMock(
            return_value=SensorData(
                prevSolarDebitKw=2.0,
                battery_set_for_charging=False,
                solar_production_time=True,
                enabled_profile_ids=["car_1"],
                enabled_device_power_kw=1.4,
            )
        )
        return coordinator, hass, actuator, settings

    def test_sensor_readers_return_none_for_unavailable_or_invalid(self) -> None:
        coordinator, hass, _actuator, settings = self._build_coordinator()
        soc_entity = settings["sensor_entities"]["state_of_charge"]
        export_entity = settings["sensor_entities"]["export_to_grid_power"]

        hass.states.set(soc_entity, "unavailable")
        hass.states.set(export_entity, "not-a-number")

        self.assertIsNone(coordinator.getSensorValue(soc_entity, 1.0))
        self.assertIsNone(coordinator.getPowerSensorValueKw(export_entity, "auto"))
        self.assertIsNone(coordinator.getSensorValue("sensor.does_not_exist", 1.0))

    def test_transient_outage_skips_calculation_and_holds_state(self) -> None:
        coordinator, hass, actuator, settings = self._build_coordinator(timeout_seconds=60.0)
        soc_entity = settings["sensor_entities"]["state_of_charge"]
        hass.states.set(soc_entity, "unavailable")

        t0 = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
        t1 = t0 + timedelta(seconds=30)

        with patch("hems.coordinator.dt_util.now", side_effect=[t0, t1]):
            asyncio.run(coordinator._async_update_data())
            asyncio.run(coordinator._async_update_data())

        self.assertEqual(coordinator.data.enabled_profile_ids, ["car_1"])
        self.assertEqual(actuator.calls, [])
        coordinator.api.calculateSensors.assert_not_called()
        self.assertTrue(len(coordinator.sensor_warnings) >= 1)
        self.assertIn(soc_entity, coordinator.sensor_warnings[0])
        self.assertEqual(
            hass.bus.events[-1][1]["sensor_warnings"], coordinator.sensor_warnings
        )

    def test_persistent_outage_sheds_all_once_and_recovers(self) -> None:
        coordinator, hass, actuator, settings = self._build_coordinator(timeout_seconds=60.0)
        soc_entity = settings["sensor_entities"]["state_of_charge"]
        hass.states.set(soc_entity, "unknown")

        t0 = datetime(2026, 12, 26, 12, 0, 0, tzinfo=UTC)
        t_shed = t0 + timedelta(seconds=60)
        t_probe = t0 + timedelta(seconds=90)
        t_recover = t0 + timedelta(seconds=120)

        with patch("hems.coordinator.dt_util.now", return_value=t0):
            asyncio.run(coordinator._async_update_data())
        self.assertEqual(actuator.calls, [])

        with patch("hems.coordinator.dt_util.now", return_value=t_shed):
            asyncio.run(coordinator._async_update_data())
        self.assertEqual(actuator.calls, [([], ["car_1"])])
        self.assertEqual(coordinator.data.enabled_profile_ids, [])
        self.assertEqual(coordinator.data.enabled_device_power_kw, 0.0)
        self.assertTrue(
            any("shed off" in msg for msg in coordinator.sensor_warnings)
        )

        # Continued probing while still unavailable does not re-shed redundantly.
        with patch("hems.coordinator.dt_util.now", return_value=t_probe):
            asyncio.run(coordinator._async_update_data())
        self.assertEqual(len(actuator.calls), 1)
        self.assertTrue(len(coordinator.sensor_warnings) >= 1)

        # Recovery clears warnings and resumes calculation.
        hass.states.set(soc_entity, "80")
        with patch("hems.coordinator.dt_util.now", return_value=t_recover):
            asyncio.run(coordinator._async_update_data())
        self.assertEqual(coordinator.sensor_warnings, [])
        self.assertEqual(coordinator.data.enabled_profile_ids, ["car_1"])
        coordinator.api.calculateSensors.assert_called_once()
        self.assertEqual(len(actuator.calls), 2)
        self.assertEqual(actuator.calls[-1], (["car_1"], []))
        self.assertEqual(hass.bus.events[-1][1]["sensor_warnings"], [])


if __name__ == "__main__":
    unittest.main()
