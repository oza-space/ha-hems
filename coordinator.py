"""Integration Home Energy Management System  DataUpdateCoordinator."""

from datetime import datetime, timedelta
import logging

from homeassistant.util import dt as dt_util
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import TimestampDataUpdateCoordinator

from .engine import AlgorithmConfig

from .actuator import Actuator, HomeAssistantActuator, SimulatedActuator
from .api import API, SensorData, SolInputData
from .const import (
    FALLBACK_UPDATE_SECONDS,
    STATUS_UPDATE_EVENT,
    UPDATE_COOLDOWN_SECONDS,
)
from .device_config import (
    DeviceOverride,
    filter_valid_device_overrides,
    get_device_profiles,
    get_variable_groups,
)
from .settings import (
    AUTO_POWER_UNIT,
    POWER_UNIT_SCALES,
    detect_power_scale,
    get_settings,
    resolve_coordinates,
)

_LOGGER = logging.getLogger(__name__)


class HemsCoordinator(TimestampDataUpdateCoordinator[SensorData]):
    """Coordinator for Home Energy Management System updates."""

    data: SensorData

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        *,
        settings: dict | None = None,
        profiles: list[dict] | None = None,
        variable_groups: list[dict] | None = None,
        device_overrides: list[DeviceOverride] | None = None,
    ) -> None:
        """Initialize the coordinator."""
        settings = (
            dict(settings) if settings is not None else get_settings(config_entry.options)
        )
        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name="Solar excess update coordinator",
            update_interval=timedelta(seconds=FALLBACK_UPDATE_SECONDS),
            request_refresh_debouncer=Debouncer(
                hass,
                _LOGGER,
                cooldown=UPDATE_COOLDOWN_SECONDS,
                immediate=False,
            ),
            always_update=True,
        )

        self.settings = settings
        self.latitude, self.longitude = resolve_coordinates(
            settings,
            hass.config.latitude,
            hass.config.longitude,
            dt_util.get_default_time_zone(),
            hass.config.time_zone,
        )
        self.data = SensorData(
            prevSolarDebitKw=0.0,
            battery_set_for_charging=True,
            solar_production_time=False,
            enabled_profile_ids=[],
            enabled_device_power_kw=0.0,
        )
        self.entry_id = config_entry.entry_id
        self.last_successful_update: datetime | None = None
        self._warned_power_units: set[tuple[str, object]] = set()

        # Initialise logic here
        options = dict(config_entry.options)
        self.profiles = (
            list(profiles) if profiles is not None else get_device_profiles(options)
        )
        self.variable_groups = (
            list(variable_groups)
            if variable_groups is not None
            else get_variable_groups(options)
        )
        self.enabled: bool = bool(self.settings.get("enabled", True))
        self.dry_run_mode: bool = bool(self.settings.get("dry_run_mode", False))
        self.actuator: Actuator = (
            SimulatedActuator() if self.dry_run_mode else HomeAssistantActuator(hass)
        )
        self.device_states: dict[str, dict] = {}
        raw_overrides = (
            device_overrides
            if device_overrides is not None
            else options.get("device_overrides", [])
        )
        valid_overrides, override_warnings = filter_valid_device_overrides(
            raw_overrides, self.profiles
        )
        for warning in override_warnings:
            _LOGGER.warning("Override warning on startup: %s", warning["message"])
        self.device_overrides: list[DeviceOverride] = valid_overrides
        self.api = API(
            self.profiles,
            self.device_overrides,
            AlgorithmConfig(**self.settings["algorithm"]),
            variable_groups=self.variable_groups,
        )

    def update_overrides(self, overrides: list[DeviceOverride]) -> None:
        """Update active overrides on the existing engine without resetting PID state."""
        valid_overrides, override_warnings = filter_valid_device_overrides(
            overrides, self.profiles
        )
        for warning in override_warnings:
            _LOGGER.warning("Override warning on update: %s", warning["message"])
        self.device_overrides = valid_overrides
        self.api.update_overrides(self.device_overrides)

    def update_profiles(
        self,
        profiles: list[dict],
        variable_groups: list[dict] | None = None,
        device_overrides: list[DeviceOverride] | None = None,
    ) -> None:
        """Update profiles (and optionally groups/overrides) and rebuild the engine."""
        self.profiles = list(profiles)
        if variable_groups is not None:
            self.variable_groups = list(variable_groups)
        raw_overrides = (
            device_overrides
            if device_overrides is not None
            else self.device_overrides
        )
        valid_overrides, override_warnings = filter_valid_device_overrides(
            raw_overrides, self.profiles
        )
        for warning in override_warnings:
            _LOGGER.warning("Override warning on profile update: %s", warning["message"])
        self.device_overrides = valid_overrides
        self.api = API(
            self.profiles,
            self.device_overrides,
            AlgorithmConfig(**self.settings["algorithm"]),
            variable_groups=self.variable_groups,
        )

    _TRACKED_SENSOR_KEYS = (
        "import_from_grid_power",
        "export_to_grid_power",
        "battery_charging_power",
        "battery_discharging_power",
        "state_of_charge",
    )

    @callback
    def async_track_sources(self) -> None:
        """Recalculate whenever a source sensor changes."""

        async def _source_changed(event: Event) -> None:
            await self.async_request_refresh()

        entities = self.settings["sensor_entities"]
        tracked_entities = [entities[key] for key in self._TRACKED_SENSOR_KEYS]
        self.config_entry.async_on_unload(
            async_track_state_change_event(
                self.hass,
                tracked_entities,
                _source_changed,
            )
        )

    def getSensorValue(self, sensorId, scale):
        """Get Sensor Value."""
        sensor = self.hass.states.get(sensorId)
        if sensor is None or sensor.state in ("unknown", "unavailable"):
            return 0.0
        try:
            value = float(sensor.state)
        except (TypeError, ValueError):
            return 0.0
        return value * scale

    def getPowerSensorValueKw(self, sensorId: str, configured_unit: str) -> float:
        """Read a power sensor and convert it to kW."""
        sensor = self.hass.states.get(sensorId)
        if sensor is None or sensor.state in ("unknown", "unavailable"):
            return 0.0
        try:
            value = float(sensor.state)
        except (TypeError, ValueError):
            return 0.0
        if configured_unit == AUTO_POWER_UNIT:
            detected_unit = sensor.attributes.get("unit_of_measurement")
            scale = detect_power_scale(detected_unit)
            if scale is None:
                warning_key = (sensorId, detected_unit)
                if warning_key not in self._warned_power_units:
                    self._warned_power_units.add(warning_key)
                    _LOGGER.warning(
                        "Unrecognized power unit %r for %s; assuming W (0.001 scale to kW)",
                        detected_unit,
                        sensorId,
                    )
                scale = POWER_UNIT_SCALES["W"]
        else:
            scale = POWER_UNIT_SCALES[configured_unit]
        return value * scale

    async def _async_update_data(self) -> SensorData:
        """Recalculate device allocation from current sensor readings and apply actions."""

        if not self.enabled:
            last_updated = dt_util.now()
            self.last_successful_update = last_updated
            self.hass.bus.async_fire(
                STATUS_UPDATE_EVENT,
                {
                    "entry_id": self.entry_id,
                    "enabled": self.enabled,
                    "enabled_profile_ids": self.data.enabled_profile_ids,
                    "enabled_device_power_kw": self.data.enabled_device_power_kw,
                    "dry_run_mode": self.dry_run_mode,
                    "device_states": self.device_states,
                    "last_updated": last_updated.isoformat(),
                },
            )
            return self.data

        entities = self.settings["sensor_entities"]
        power_units = self.settings["power_units"]
        pImportingKw = self.getPowerSensorValueKw(
            entities["import_from_grid_power"],
            power_units["import_from_grid_power"],
        )
        pExportingKw = self.getPowerSensorValueKw(
            entities["export_to_grid_power"],
            power_units["export_to_grid_power"],
        )
        battery_charging = self.getPowerSensorValueKw(
            entities["battery_charging_power"],
            power_units["battery_charging_power"],
        )
        battery_discharging = self.getPowerSensorValueKw(
            entities["battery_discharging_power"],
            power_units["battery_discharging_power"],
        )
        battery_state_percents = self.getSensorValue(
            entities["state_of_charge"], self.settings["state_of_charge_scale"]
        )
        now = dt_util.now()
        inputData = SolInputData(
            latitude=self.latitude,
            longitude=self.longitude,
            panel_tilt_degrees=self.settings["panel_tilt_degrees"],
            now=now,
            enabled_profile_ids=tuple(self.data.enabled_profile_ids),
            pImportingKw=pImportingKw,
            pExportingKw=pExportingKw,
            pBattery_charging=battery_charging,
            pBattery_discharging=battery_discharging,
            battery_state_percents=battery_state_percents,
            prevSolarDebitKw=self.data.prevSolarDebitKw,
        )

        previous_enabled_profile_ids = list(self.data.enabled_profile_ids)
        self.data = self.api.calculateSensors(inputData)
        self.device_states = await self.actuator.apply(
            self.profiles,
            self.data.enabled_profile_ids,
            previous_enabled_profile_ids,
            variable_groups=self.variable_groups,
        )
        last_updated = dt_util.now()
        self.last_successful_update = last_updated
        self.hass.bus.async_fire(
            STATUS_UPDATE_EVENT,
            {
                "entry_id": self.entry_id,
                "enabled": self.enabled,
                "enabled_profile_ids": self.data.enabled_profile_ids,
                "enabled_device_power_kw": self.data.enabled_device_power_kw,
                "dry_run_mode": self.dry_run_mode,
                "device_states": self.device_states,
                "last_updated": last_updated.isoformat(),
            },
        )

        # What is returned here is stored in self.data by the DataUpdateCoordinator
        return self.data
