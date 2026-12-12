"""Integration Sol Assistant 2  DataUpdateCoordinator."""

from datetime import datetime, timedelta
import logging

from homeassistant.util import dt as dt_util
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import TimestampDataUpdateCoordinator

from .engine import AlgorithmConfig

from .api import API, SensorData, SolInputData
from .const import (
    FALLBACK_UPDATE_SECONDS,
    STATUS_UPDATE_EVENT,
    UPDATE_COOLDOWN_SECONDS,
)
from .device_config import get_device_overrides, get_device_profiles
from .settings import get_settings, resolve_coordinates

_LOGGER = logging.getLogger(__name__)


class SolAssistant2Coordinator(TimestampDataUpdateCoordinator[SensorData]):
    """My example coordinator."""

    data: SensorData

    def __init__(self, hass: HomeAssistant, config_entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        settings = get_settings(config_entry.options)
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
            prevSolarDebitKw=config_entry.options.get("test", 0.0),
            enabled_devices="[]",
            battery_set_for_charging=True,
            solar_production_time=False,
            enabled_profile_ids=[],
            enabled_device_power_kw=0.0,
        )
        self.entry_id = config_entry.entry_id
        self.boot_time: datetime | None = None
        self._initial_update: bool = True
        self.last_successful_update: datetime | None = None

        # Initialise logic here
        options = dict(config_entry.options)
        profiles = get_device_profiles(options)
        self.api = API(
            profiles,
            get_device_overrides(options, profiles),
            AlgorithmConfig(**self.settings["algorithm"]),
        )

    @callback
    def async_track_sources(self) -> None:
        """Recalculate whenever a source sensor changes."""

        async def _source_changed(event: Event) -> None:
            await self.async_request_refresh()

        self.config_entry.async_on_unload(
            async_track_state_change_event(
                self.hass,
                list(self.settings["sensor_entities"].values()),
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

    async def _async_update_data(self) -> SensorData:
        """Fetch data from API endpoint.

        This is the place to pre-process the data to lookup tables
        so entities can quickly look up their data.
        """

        entities = self.settings["sensor_entities"]
        power_scale = self.settings["power_scale"]
        pLoadKw = self.getSensorValue(entities["load_consumption_power"], power_scale)
        pImportingKw = self.getSensorValue(
            entities["import_from_grid_power"], power_scale
        )
        pExportingKw = self.getSensorValue(
            entities["export_to_grid_power"], power_scale
        )
        battery_charging = self.getSensorValue(
            entities["battery_charging_power"], power_scale
        )
        battery_discharging = self.getSensorValue(
            entities["battery_discharging_power"], power_scale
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
            enabled_devices=self.data.enabled_devices,
            pLoadKw=pLoadKw,
            pImportingKw=pImportingKw,
            pExportingKw=pExportingKw,
            pBattery_charging=battery_charging,
            pBattery_discharging=battery_discharging,
            battery_state_percents=battery_state_percents,
            prevSolarDebitKw=self.data.prevSolarDebitKw,
        )

        self.data = self.api.calculateSensors(inputData)
        last_updated = dt_util.now()
        self.last_successful_update = last_updated
        self.hass.bus.async_fire(
            STATUS_UPDATE_EVENT,
            {
                "entry_id": self.entry_id,
                "enabled_profile_ids": self.data.enabled_profile_ids,
                "enabled_device_power_kw": self.data.enabled_device_power_kw,
                "last_updated": last_updated.isoformat(),
            },
        )

        # What is returned here is stored in self.data by the DataUpdateCoordinator
        return self.data
