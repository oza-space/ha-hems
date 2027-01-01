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

        async def async_request_refresh(self) -> None:
            pass

    ha_uc.TimestampDataUpdateCoordinator = _FakeCoordinator

    ha_storage = types.ModuleType("homeassistant.helpers.storage")

    class _FakeStore:
        def __init__(self, *args, **kwargs) -> None:
            pass

        async def async_load(self):
            return None

        async def async_save(self, data) -> None:
            pass

        def async_delay_save(self, data_func, delay) -> None:
            pass

    ha_storage.Store = _FakeStore

    sys.modules.setdefault("homeassistant", ha_mod)
    sys.modules.setdefault("homeassistant.util", ha_util)
    sys.modules.setdefault("homeassistant.util.dt", ha_dt)
    sys.modules.setdefault("homeassistant.config_entries", ha_ce)
    sys.modules.setdefault("homeassistant.core", ha_core)
    sys.modules.setdefault("homeassistant.helpers", ha_helpers)
    sys.modules.setdefault("homeassistant.helpers.debounce", ha_debounce)
    sys.modules.setdefault("homeassistant.helpers.event", ha_event)
    sys.modules.setdefault("homeassistant.helpers.storage", ha_storage)
    sys.modules.setdefault("homeassistant.helpers.update_coordinator", ha_uc)


_install_ha_stubs()

from hems.const import STATUS_UPDATE_EVENT
from hems.coordinator import CoordinatorState, HemsCoordinator
from hems.device_config import DeviceConfigurationError
from hems.engine import StateOutput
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
        self.executor_calls: list[tuple[object, tuple[object, ...]]] = []

    async def async_add_executor_job(self, target, *args):
        self.executor_calls.append((target, args))
        return target(*args)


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


def _test_settings(*, battery_enabled: bool = True) -> dict:
    settings = default_settings()
    settings["algorithm"]["battery_enabled"] = battery_enabled
    settings["algorithm"]["battery_capacity_kwh"] = 10.0 if battery_enabled else None
    settings["sensor_entities"] = {
        "import_from_grid_power": "sensor.import_from_grid_power",
        "export_to_grid_power": "sensor.export_to_grid_power",
        "battery_charging_power": "sensor.battery_charging_power" if battery_enabled else None,
        "battery_discharging_power": "sensor.battery_discharging_power" if battery_enabled else None,
        "state_of_charge": "sensor.state_of_charge" if battery_enabled else None,
        "solar_production_power": None,
    }
    return settings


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
        settings = _test_settings()
        settings["sensor_unavailable_timeout_seconds"] = timeout_seconds
        hass = FakeHass(_make_healthy_states(settings))
        entry = FakeConfigEntry()
        profiles = [{"profile_id": "car_1", "device_group_id": "car", "preset_name": "1"}]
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
        coordinator.data = CoordinatorState(
            weighted_debit_kw=2.0,
            battery_set_for_charging=False,
            solar_production_time=True,
            enabled_profile_ids=["car_1"],
            enabled_device_power_kw=1.4,
        )
        coordinator._engine.calculate = MagicMock(
            return_value=StateOutput(
                weighted_debit_kw=2.0,
                battery_set_for_charging=False,
                solar_production_time=True,
                enabled_profile_ids=("car_1",),
            )
        )
        return coordinator, hass, actuator, settings

    def test_sensor_readers_return_none_for_unavailable_or_invalid(self) -> None:
        coordinator, hass, _actuator, settings = self._build_coordinator()
        soc_entity = settings["sensor_entities"]["state_of_charge"]
        export_entity = settings["sensor_entities"]["export_to_grid_power"]

        hass.states.set(soc_entity, "unavailable")
        hass.states.set(export_entity, "not-a-number")

        self.assertIsNone(coordinator.getSocSensorPercent(soc_entity))
        self.assertIsNone(coordinator.getPowerSensorValueKw(export_entity, "auto"))
        self.assertIsNone(coordinator.getSocSensorPercent("sensor.does_not_exist"))

    def test_soc_sensor_scale_auto_detection(self) -> None:
        coordinator, hass, _actuator, settings = self._build_coordinator()
        soc_entity = settings["sensor_entities"]["state_of_charge"]

        hass.states.set(soc_entity, "0.5", "%")
        self.assertEqual(coordinator.getSocSensorPercent(soc_entity), 0.5)

        hass.states.set(soc_entity, "80", "%")
        self.assertEqual(coordinator.getSocSensorPercent(soc_entity), 80.0)

        hass.states.set(soc_entity, "0.8")
        self.assertEqual(coordinator.getSocSensorPercent(soc_entity), 80.0)

        hass.states.set(soc_entity, "75")
        self.assertEqual(coordinator.getSocSensorPercent(soc_entity), 75.0)

        hass.states.set(soc_entity, "0")
        self.assertEqual(coordinator.getSocSensorPercent(soc_entity), 0.0)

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
        coordinator._engine.calculate.assert_not_called()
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
        coordinator._engine.calculate.assert_called_once()
        self.assertEqual(len(actuator.calls), 2)
        self.assertEqual(actuator.calls[-1], (["car_1"], []))
        self.assertEqual(hass.bus.events[-1][1]["sensor_warnings"], [])


class TestCoordinatorManualActuation(unittest.TestCase):
    def _build_multi_group_coordinator(
        self,
    ) -> tuple[HemsCoordinator, FakeHass, FakeActuator]:
        settings = _test_settings()
        hass = FakeHass(_make_healthy_states(settings))
        entry = FakeConfigEntry()
        profiles = [
            {"profile_id": "heater_on", "device_group_id": "heater", "preset_name": "on"},
            {"profile_id": "car_1", "device_group_id": "car", "preset_name": "1"},
            {"profile_id": "car_2", "device_group_id": "car", "preset_name": "2"},
        ]
        groups = [
            {
                "deviceId": "heater",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "on", "max_power_kw": 2.0, "actions": []},
                ],
            },
            {
                "deviceId": "car",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "1", "max_power_kw": 1.4, "actions": []},
                    {"name": "2", "max_power_kw": 3.6, "actions": []},
                ],
            },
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
        coordinator.data = CoordinatorState(
            weighted_debit_kw=2.0,
            battery_set_for_charging=False,
            solar_production_time=True,
            enabled_profile_ids=["heater_on", "car_1"],
            enabled_device_power_kw=3.4,
        )
        coordinator.device_states = {
            "heater_on": {"enabled": True, "simulated": True},
            "car_1": {"enabled": True, "simulated": True},
        }
        return coordinator, hass, actuator

    def test_manual_override_replaces_sibling_preset_and_keeps_other_groups(
        self,
    ) -> None:
        coordinator, hass, actuator = self._build_multi_group_coordinator()

        saved = asyncio.run(coordinator.async_apply_manual_override("car_2", True, 1))

        self.assertEqual(coordinator.data.enabled_profile_ids, ["heater_on", "car_2"])
        self.assertAlmostEqual(coordinator.data.enabled_device_power_kw, 5.6)
        self.assertEqual(actuator.calls, [(["car_2"], ["car_1"])])
        self.assertIn("heater_on", coordinator.device_states)
        self.assertFalse(coordinator.device_states["car_1"]["enabled"])
        self.assertTrue(coordinator.device_states["car_2"]["enabled"])
        self.assertEqual(len(coordinator.device_overrides), 1)
        self.assertEqual(coordinator.device_overrides[0]["profile_id"], "car_2")
        self.assertEqual(saved, coordinator.device_overrides)
        self.assertEqual(hass.bus.events[-1][0], STATUS_UPDATE_EVENT)
        self.assertEqual(
            hass.bus.events[-1][1]["enabled_profile_ids"], ["heater_on", "car_2"]
        )
        self.assertAlmostEqual(
            hass.bus.events[-1][1]["enabled_device_power_kw"], 5.6
        )

    def test_manual_off_uses_active_group_preset_and_fallback_when_inactive(
        self,
    ) -> None:
        coordinator, _hass, actuator = self._build_multi_group_coordinator()

        # car_1 is active; disabling via car_2 should pass car_1 as previous.
        asyncio.run(coordinator.async_apply_manual_override("car_2", False, 1))
        self.assertEqual(actuator.calls, [([], ["car_1"])])
        self.assertEqual(coordinator.data.enabled_profile_ids, ["heater_on"])
        self.assertAlmostEqual(coordinator.data.enabled_device_power_kw, 2.0)

        # No preset in car is active; disabling via car_1 falls back to ["car_1"].
        asyncio.run(coordinator.async_apply_manual_override("car_1", False, 1))
        self.assertEqual(actuator.calls[-1], ([], ["car_1"]))
        self.assertEqual(coordinator.data.enabled_profile_ids, ["heater_on"])

    def test_manual_action_preserves_other_group_states(
        self,
    ) -> None:
        coordinator, _hass, _actuator = self._build_multi_group_coordinator()

        asyncio.run(coordinator.async_apply_manual_override("car_1", True, 1))

        self.assertIn("heater_on", coordinator.device_states)
        self.assertTrue(coordinator.device_states["heater_on"]["enabled"])
        self.assertIn("car_1", coordinator.device_states)
        self.assertTrue(coordinator.device_states["car_1"]["enabled"])
        self.assertNotIn("car", coordinator.device_states)

    def test_manual_override_missing_profile_raises_without_mutating_overrides(
        self,
    ) -> None:
        coordinator, _hass, actuator = self._build_multi_group_coordinator()
        existing_overrides = list(coordinator.device_overrides)

        with self.assertRaises(DeviceConfigurationError):
            asyncio.run(
                coordinator.async_apply_manual_override("missing_1", True, 1)
            )

        self.assertEqual(actuator.calls, [])
        self.assertEqual(coordinator.device_overrides, existing_overrides)

    def test_concurrent_manual_overrides_preserve_both_groups(self) -> None:
        coordinator, _hass, _actuator = self._build_multi_group_coordinator()

        async def _run() -> None:
            await asyncio.gather(
                coordinator.async_apply_manual_override("heater_on", False, 1),
                coordinator.async_apply_manual_override("car_2", True, 1),
            )

        asyncio.run(_run())
        overrides_by_group = {
            o["device_group_id"]: o for o in coordinator.device_overrides
        }
        self.assertEqual(set(overrides_by_group), {"heater", "car"})
        self.assertFalse(overrides_by_group["heater"]["enabled"])
        self.assertTrue(overrides_by_group["car"]["enabled"])
        self.assertEqual(overrides_by_group["car"]["profile_id"], "car_2")

    def test_update_lock_serializes_update_data_and_manual_action(self) -> None:
        coordinator, _hass, _actuator = self._build_multi_group_coordinator()
        coordinator._engine.calculate = MagicMock(
            return_value=StateOutput(
                weighted_debit_kw=coordinator.data.weighted_debit_kw,
                battery_set_for_charging=coordinator.data.battery_set_for_charging,
                solar_production_time=coordinator.data.solar_production_time,
                enabled_profile_ids=tuple(coordinator.data.enabled_profile_ids),
            )
        )

        class GatedActuator:
            def __init__(self) -> None:
                self.in_flight = 0
                self.max_in_flight = 0
                self.first_entered = asyncio.Event()
                self.release = asyncio.Event()
                self._first = True

            async def apply(
                self,
                profiles,
                enabled_profile_ids,
                previous_enabled_profile_ids,
                variable_groups=None,
            ):
                self.in_flight += 1
                self.max_in_flight = max(self.max_in_flight, self.in_flight)
                if self._first:
                    self._first = False
                    self.first_entered.set()
                    await self.release.wait()
                await asyncio.sleep(0)
                self.in_flight -= 1
                enabled = set(enabled_profile_ids)
                return {
                    p["profile_id"]: {
                        "enabled": p["profile_id"] in enabled,
                        "simulated": True,
                    }
                    for p in profiles
                }

        gated = GatedActuator()
        coordinator.actuator = gated

        async def _run() -> None:
            task_update = asyncio.create_task(coordinator._async_update_data())
            await gated.first_entered.wait()
            task_manual = asyncio.create_task(
                coordinator.async_apply_manual_override("car_1", False, 1)
            )
            await asyncio.sleep(0.01)
            gated.release.set()
            await asyncio.gather(task_update, task_manual)

        asyncio.run(_run())
        self.assertEqual(gated.max_in_flight, 1)


class TestCoordinatorStartupReconciliation(unittest.TestCase):
    def _build_coordinator(self) -> tuple[HemsCoordinator, FakeHass, FakeActuator]:
        settings = _test_settings()
        states = _make_healthy_states(settings)
        states["switch.car"] = FakeState("on")
        hass = FakeHass(states)
        entry = FakeConfigEntry()
        profiles = [{"profile_id": "car_1", "device_group_id": "car", "preset_name": "1"}]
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
                        "name": "1",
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
        return coordinator, hass, actuator

    def test_startup_reconciliation_recovers_active_profiles_before_first_tick(
        self,
    ) -> None:
        coordinator, _hass, actuator = self._build_coordinator()
        captured_enabled = []

        def _fake_calc(input_data):
            captured_enabled.append(input_data.enabled_profile_ids)
            return StateOutput(
                weighted_debit_kw=0.0,
                battery_set_for_charging=False,
                solar_production_time=True,
                enabled_profile_ids=(),
            )

        coordinator._engine.calculate = MagicMock(side_effect=_fake_calc)

        asyncio.run(coordinator._async_update_data())

        self.assertEqual(captured_enabled, [("car_1",)])
        # Because car_1 was recovered as previous, turning it off invokes actuator with prev=["car_1"].
        self.assertEqual(actuator.calls, [([], ["car_1"])])

    def test_startup_reconciliation_waits_for_sensors_to_become_available(
        self,
    ) -> None:
        coordinator, hass, actuator = self._build_coordinator()
        soc_entity = coordinator.settings["sensor_entities"]["state_of_charge"]
        hass.states.set(soc_entity, "unavailable")
        hass.states.set("switch.car", "unavailable")

        captured_enabled = []

        def _fake_calc(input_data):
            captured_enabled.append(input_data.enabled_profile_ids)
            return StateOutput(
                weighted_debit_kw=0.0,
                battery_set_for_charging=False,
                solar_production_time=True,
                enabled_profile_ids=tuple(input_data.enabled_profile_ids),
            )

        coordinator._engine.calculate = MagicMock(side_effect=_fake_calc)

        # First tick during HA boot: sensors & switch are unavailable; must not consume flag.
        asyncio.run(coordinator._async_update_data())
        self.assertIsNone(coordinator._pending_reconcile_group_ids)
        coordinator._engine.calculate.assert_not_called()

        # Second tick: sensors are healthy, but switch.car is still unavailable -> stays pending.
        hass.states.set(soc_entity, "80")
        asyncio.run(coordinator._async_update_data())
        self.assertEqual(coordinator._pending_reconcile_group_ids, {"car"})
        self.assertEqual(captured_enabled, [()])

        # Third tick: switch.car finishes loading as "on" -> reconciled into enabled_profile_ids.
        hass.states.set("switch.car", "on")
        asyncio.run(coordinator._async_update_data())
        self.assertEqual(coordinator._pending_reconcile_group_ids, set())
        self.assertEqual(captured_enabled, [(), ("car_1",)])
        self.assertEqual(coordinator.data.enabled_profile_ids, ["car_1"])
        self.assertEqual(actuator.calls[-1], (["car_1"], ["car_1"]))


class TestCoordinatorOptionalSolarAndHistory(unittest.TestCase):
    def test_optional_solar_missing_does_not_warn_or_shed(self) -> None:
        settings = _test_settings()
        settings["sensor_entities"]["solar_production_power"] = "sensor.pv_power"
        settings["power_units"]["solar_production_power"] = "kW"
        settings["sensor_unavailable_timeout_seconds"] = 0.0

        states = _make_healthy_states(settings)
        states["sensor.pv_power"] = FakeState("unavailable")
        hass = FakeHass(states)
        entry = FakeConfigEntry()
        profiles = [{"profile_id": "car_1", "device_group_id": "car", "preset_name": "1"}]
        groups = [
            {
                "deviceId": "car",
                "presets": [
                    {"name": "off", "actions": []},
                    {"name": "1", "max_power_kw": 1.4, "actions": []},
                ],
            }
        ]
        history_store = MagicMock()
        coordinator = HemsCoordinator(
            hass,
            entry,
            settings=settings,
            profiles=profiles,
            variable_groups=groups,
            device_overrides=[],
            history_store=history_store,
        )
        coordinator.actuator = FakeActuator()
        coordinator._engine.calculate = MagicMock(
            return_value=StateOutput(
                weighted_debit_kw=2.0,
                battery_set_for_charging=False,
                solar_production_time=True,
                enabled_profile_ids=("car_1",),
            )
        )

        asyncio.run(coordinator._async_update_data())
        self.assertEqual(coordinator.sensor_warnings, [])
        self.assertEqual(coordinator.data.enabled_profile_ids, ["car_1"])
        self.assertIsNone(coordinator.get_instant_values()["solar_production_kw"])
        self.assertEqual(coordinator.get_instant_values()["weighted_debit_kw"], 2.0)
        history_store.record_state.assert_called_once()
        event_data = hass.bus.events[-1][1]
        self.assertIn("instant_values", event_data)
        self.assertIn("timestamp", event_data)
        self.assertIsNone(event_data["instant_values"]["solar_production_kw"])

        # Setting a valid solar reading populates instant_values without warning.
        hass.states.set("sensor.pv_power", "4.5", "kW")
        asyncio.run(coordinator._async_update_data())
        self.assertEqual(coordinator.get_instant_values()["solar_production_kw"], 4.5)
        self.assertEqual(coordinator.sensor_warnings, [])

    def test_no_battery_ignores_battery_sensors_and_passes_zero_readings(self) -> None:
        settings = _test_settings(battery_enabled=False)
        states = {
            "sensor.import_from_grid_power": FakeState("0", {"unit_of_measurement": "W"}),
            "sensor.export_to_grid_power": FakeState("2000", {"unit_of_measurement": "W"}),
        }
        hass = FakeHass(states)
        entry = FakeConfigEntry()
        coordinator = HemsCoordinator(
            hass,
            entry,
            settings=settings,
            profiles=[],
            variable_groups=[],
            device_overrides=[],
        )
        coordinator.actuator = FakeActuator()
        captured = []

        def _capture_calc(state_input):
            captured.append(state_input)
            return StateOutput(
                weighted_debit_kw=2.0,
                battery_set_for_charging=False,
                solar_production_time=True,
                enabled_profile_ids=(),
            )

        coordinator._engine.calculate = MagicMock(side_effect=_capture_calc)

        tracked: list[str] = []
        with patch(
            "hems.coordinator.async_track_state_change_event",
            side_effect=lambda _hass, entities, _cb: (tracked.extend(entities), lambda: None)[1],
        ):
            entry.async_on_unload = lambda _cb: None
            coordinator.async_track_sources()

        self.assertEqual(
            tracked,
            ["sensor.import_from_grid_power", "sensor.export_to_grid_power"],
        )

        asyncio.run(coordinator._async_update_data())
        self.assertEqual(coordinator.sensor_warnings, [])
        self.assertEqual(len(captured), 1)
        self.assertEqual(captured[0].battery_charging_kw, 0.0)
        self.assertEqual(captured[0].battery_discharging_kw, 0.0)
        self.assertEqual(captured[0].battery_soc_percent, 0.0)
        self.assertIsNone(coordinator.get_instant_values()["battery_charging_kw"])
        self.assertIsNone(coordinator.get_instant_values()["battery_discharging_kw"])


class TestCoordinatorCoordinates(unittest.TestCase):
    def test_accepts_prerendered_coordinates_without_warning(self) -> None:
        settings = _test_settings()
        hass = FakeHass(_make_healthy_states(settings))
        entry = FakeConfigEntry()
        with self.assertNoLogs("hems.coordinator", level="WARNING"):
            coordinator = HemsCoordinator(
                hass,
                entry,
                settings=settings,
                profiles=[],
                variable_groups=[],
                device_overrides=[],
                coordinates=(48.85, 2.35),
                using_default_coordinates=False,
            )
        self.assertEqual((coordinator.latitude, coordinator.longitude), (48.85, 2.35))
        self.assertFalse(coordinator.using_default_coordinates)

    def test_logs_warning_when_default_coordinates_are_used(self) -> None:
        settings = _test_settings()
        hass = FakeHass(_make_healthy_states(settings))
        hass.config = FakeConfig()
        hass.config.latitude = 0.0
        hass.config.longitude = 0.0
        entry = FakeConfigEntry()
        with self.assertLogs("hems.coordinator", level="WARNING") as logs:
            coordinator = HemsCoordinator(
                hass,
                entry,
                settings=settings,
                profiles=[],
                variable_groups=[],
                device_overrides=[],
            )
        self.assertTrue(coordinator.using_default_coordinates)
        self.assertTrue(any("default coordinates" in msg for msg in logs.output))

    def test_refresh_coordinates_clears_default_flag_when_ha_coordinates_set(self) -> None:
        settings = _test_settings()
        hass = FakeHass(_make_healthy_states(settings))
        hass.config = FakeConfig()
        hass.config.latitude = 0.0
        hass.config.longitude = 0.0
        entry = FakeConfigEntry()
        coordinator = HemsCoordinator(
            hass,
            entry,
            settings=settings,
            profiles=[],
            variable_groups=[],
            device_overrides=[],
        )
        self.assertTrue(coordinator.using_default_coordinates)

        hass.config.latitude = 48.85
        hass.config.longitude = 2.35
        asyncio.run(coordinator.async_refresh_coordinates())

        self.assertEqual((coordinator.latitude, coordinator.longitude), (48.85, 2.35))
        self.assertFalse(coordinator.using_default_coordinates)
        self.assertEqual(len(hass.executor_calls), 1)
        last_event = hass.bus.events[-1][1]
        self.assertFalse(last_event["using_default_coordinates"])
        self.assertEqual(
            last_event["effective_coordinates"],
            {"latitude": 48.85, "longitude": 2.35},
        )


if __name__ == "__main__":
    unittest.main()
