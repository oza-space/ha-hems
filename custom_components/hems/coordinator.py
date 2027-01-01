"""Integration Home Energy Management System  DataUpdateCoordinator."""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

from homeassistant.util import dt as dt_util
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers.debounce import Debouncer
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.update_coordinator import TimestampDataUpdateCoordinator

from .engine import (
    AlgorithmConfig,
    DeviceOverride as DomainDeviceOverride,
    DeviceProfile as DomainDeviceProfile,
    HemsEngine,
    StateInput,
)

from .actuator import (
    Actuator,
    HomeAssistantActuator,
    reconcile_group_states,
)
from .const import (
    FALLBACK_UPDATE_SECONDS,
    STATUS_UPDATE_EVENT,
    UPDATE_COOLDOWN_SECONDS,
)
from .device_config import (
    DeviceConfigurationError,
    DeviceOverride,
    build_preset_power_map,
    filter_valid_device_overrides,
    get_device_profiles,
    get_group_id,
    get_variable_groups,
    set_device_override,
)
from .history_store import HemsHistoryStore
from .settings import (
    AUTO_POWER_UNIT,
    BATTERY_SENSOR_KEYS,
    DEFAULT_SENSOR_UNAVAILABLE_TIMEOUT_SECONDS,
    GRID_POWER_SENSOR_KEYS,
    POWER_UNIT_SCALES,
    detect_power_scale,
    detect_soc_scale,
    get_settings,
    resolve_coordinates,
)

_LOGGER = logging.getLogger(__name__)


@dataclass
class CoordinatorState:
    """Latest coordinator snapshot exposed to Home Assistant and the panel."""

    weighted_debit_kw: float
    battery_set_for_charging: bool
    solar_production_time: bool
    enabled_profile_ids: list[str]
    enabled_device_power_kw: float


def _to_domain_overrides(
    overrides: list[DeviceOverride] | None,
) -> list[DomainDeviceOverride]:
    """Convert integration override dicts into domain override models."""
    return [
        DomainDeviceOverride(
            device_group_id=override["device_group_id"],
            enabled=override["enabled"],
            profile_id=override["profile_id"],
            expires_at=(
                datetime.fromisoformat(override["expires_at"])
                if override["expires_at"] is not None
                else None
            ),
        )
        for override in overrides or []
    ]


class HemsCoordinator(TimestampDataUpdateCoordinator[CoordinatorState]):
    """Coordinator for Home Energy Management System updates."""

    data: CoordinatorState

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: ConfigEntry,
        *,
        settings: dict | None = None,
        profiles: list[dict] | None = None,
        variable_groups: list[dict] | None = None,
        device_overrides: list[DeviceOverride] | None = None,
        history_store: HemsHistoryStore | None = None,
        coordinates: tuple[float, float] | None = None,
        using_default_coordinates: bool | None = None,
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
        if coordinates is not None:
            self.latitude, self.longitude = coordinates
            self.using_default_coordinates = bool(using_default_coordinates)
        else:
            self.latitude, self.longitude, default_used = resolve_coordinates(
                hass.config.latitude,
                hass.config.longitude,
                dt_util.get_default_time_zone(),
                hass.config.time_zone,
            )
            self.using_default_coordinates = (
                default_used
                if using_default_coordinates is None
                else bool(using_default_coordinates)
            )
        if self.using_default_coordinates:
            _LOGGER.warning(
                "Home Assistant location coordinates are not set; using default coordinates (%.4f, %.4f) based on time zone %s.",
                self.latitude,
                self.longitude,
                hass.config.time_zone,
            )
        self.data = CoordinatorState(
            weighted_debit_kw=0.0,
            battery_set_for_charging=self.battery_enabled,
            solar_production_time=False,
            enabled_profile_ids=[],
            enabled_device_power_kw=0.0,
        )
        self.entry_id = config_entry.entry_id
        self.history_store = history_store
        self.last_successful_update: datetime | None = None
        self.latest_readings: dict[str, float | None] = {
            "solar_production_kw": None,
            "weighted_debit_kw": None,
            "import_from_grid_kw": None,
            "export_to_grid_kw": None,
            "battery_charging_kw": None,
            "battery_discharging_kw": None,
        }
        self._warned_power_units: set[tuple[str, object]] = set()
        self.sensor_warnings: list[str] = []
        self._sensors_unavailable_since: datetime | None = None
        self._sensors_shed_triggered: bool = False
        self._pending_reconcile_group_ids: set[str] | None = None
        self._update_lock = asyncio.Lock()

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
        self.actuator: Actuator = HomeAssistantActuator(hass)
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
        self._preset_power: dict[str, float] = {}
        self._engine: HemsEngine = self._build_engine()

    def _build_engine(self) -> HemsEngine:
        """Build a HemsEngine and refresh the cached preset power map."""
        self._preset_power = build_preset_power_map(self.variable_groups)
        domain_profiles = [
            DomainDeviceProfile(
                profile_id=profile["profile_id"],
                device_group_id=profile["device_group_id"],
                max_power_kw=self._preset_power.get(profile["profile_id"], 0.0),
            )
            for profile in self.profiles
        ]
        return HemsEngine(
            domain_profiles,
            _to_domain_overrides(self.device_overrides),
            AlgorithmConfig(**self.settings["algorithm"]),
        )

    def _sum_enabled_power(self, enabled_profile_ids: list[str]) -> float:
        """Return total kW for the given enabled profile IDs."""
        return sum(self._preset_power.get(pid, 0.0) for pid in enabled_profile_ids)

    def update_overrides(self, overrides: list[DeviceOverride]) -> None:
        """Update active overrides on the existing engine without resetting PID state."""
        valid_overrides, override_warnings = filter_valid_device_overrides(
            overrides, self.profiles
        )
        for warning in override_warnings:
            _LOGGER.warning("Override warning on update: %s", warning["message"])
        self.device_overrides = valid_overrides
        self._engine.overrides = tuple(_to_domain_overrides(self.device_overrides))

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
        self._engine = self._build_engine()

    @property
    def battery_enabled(self) -> bool:
        """Return whether a home battery is enabled in settings."""
        return bool(self.settings["algorithm"].get("battery_enabled", False))

    @callback
    def async_track_sources(self) -> None:
        """Recalculate whenever a source sensor changes."""

        async def _source_changed(event: Event) -> None:
            await self.async_request_refresh()

        entities = self.settings["sensor_entities"]
        tracked_keys = (
            GRID_POWER_SENSOR_KEYS + BATTERY_SENSOR_KEYS
            if self.battery_enabled
            else GRID_POWER_SENSOR_KEYS
        )
        tracked_entities = [
            entities[key] for key in tracked_keys if entities.get(key)
        ]
        solar_entity = entities.get("solar_production_power")
        if solar_entity:
            tracked_entities.append(solar_entity)
        if not tracked_entities:
            return
        self.config_entry.async_on_unload(
            async_track_state_change_event(
                self.hass,
                tracked_entities,
                _source_changed,
            )
        )

    def getSocSensorPercent(self, sensorId: str | None) -> float | None:
        """Read a battery state-of-charge sensor and auto-detect its scale to percent."""
        if not sensorId:
            return None
        sensor = self.hass.states.get(sensorId)
        if sensor is None or sensor.state in ("unknown", "unavailable"):
            return None
        try:
            value = float(sensor.state)
        except (TypeError, ValueError):
            return None
        scale = detect_soc_scale(sensor.attributes.get("unit_of_measurement"), value)
        if scale is None:
            scale = 1.0
        return value * scale

    def getPowerSensorValueKw(
        self, sensorId: str | None, configured_unit: str
    ) -> float | None:
        """Read a power sensor and convert it to kW, or return None if unavailable."""
        if not sensorId:
            return None
        sensor = self.hass.states.get(sensorId)
        if sensor is None or sensor.state in ("unknown", "unavailable"):
            return None
        try:
            value = float(sensor.state)
        except (TypeError, ValueError):
            return None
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

    def _read_optional_solar_power(self) -> float | None:
        """Read the optional solar production sensor in kW without warnings or shedding."""
        entity_id = self.settings["sensor_entities"].get("solar_production_power")
        if not entity_id:
            return None
        unit = self.settings["power_units"].get(
            "solar_production_power", AUTO_POWER_UNIT
        )
        return self.getPowerSensorValueKw(entity_id, unit)

    def get_instant_values(self) -> dict[str, float | None]:
        """Return the latest instant power and debit readings."""
        return {
            "solar_production_kw": self.latest_readings["solar_production_kw"],
            "weighted_debit_kw": self.latest_readings["weighted_debit_kw"],
            "import_from_grid_kw": self.latest_readings["import_from_grid_kw"],
            "export_to_grid_kw": self.latest_readings["export_to_grid_kw"],
            "battery_charging_kw": self.latest_readings["battery_charging_kw"],
            "battery_discharging_kw": self.latest_readings["battery_discharging_kw"],
        }

    def _read_all_sensors(
        self,
    ) -> tuple[dict[str, float] | None, dict[str, float | None], list[str]]:
        """Read required sensors and optional solar power.

        Returns (required_values_or_none, partial_readings, missing_entity_ids).
        """
        entities = self.settings["sensor_entities"]
        power_units = self.settings["power_units"]
        readings: dict[str, float | None] = {
            "import_from_grid_power": self.getPowerSensorValueKw(
                entities["import_from_grid_power"],
                power_units["import_from_grid_power"],
            ),
            "export_to_grid_power": self.getPowerSensorValueKw(
                entities["export_to_grid_power"],
                power_units["export_to_grid_power"],
            ),
        }
        if self.battery_enabled:
            readings["battery_charging_power"] = self.getPowerSensorValueKw(
                entities["battery_charging_power"],
                power_units["battery_charging_power"],
            )
            readings["battery_discharging_power"] = self.getPowerSensorValueKw(
                entities["battery_discharging_power"],
                power_units["battery_discharging_power"],
            )
            readings["state_of_charge"] = self.getSocSensorPercent(
                entities["state_of_charge"],
            )
        missing = [
            entities[key] or key for key, value in readings.items() if value is None
        ]
        partial: dict[str, float | None] = {
            "solar_production_kw": self._read_optional_solar_power(),
            "import_from_grid_kw": readings["import_from_grid_power"],
            "export_to_grid_kw": readings["export_to_grid_power"],
            "battery_charging_kw": readings.get("battery_charging_power"),
            "battery_discharging_kw": readings.get("battery_discharging_power"),
        }
        if missing:
            return None, partial, missing
        return {k: v for k, v in readings.items() if v is not None}, partial, []

    def _fire_status_event(self, last_updated: datetime) -> None:
        """Broadcast current coordinator state on the Home Assistant event bus."""
        self.hass.bus.async_fire(
            STATUS_UPDATE_EVENT,
            {
                "entry_id": self.entry_id,
                "enabled": self.enabled,
                "enabled_profile_ids": self.data.enabled_profile_ids,
                "enabled_device_power_kw": self.data.enabled_device_power_kw,
                "device_states": self.device_states,
                "sensor_warnings": list(self.sensor_warnings),
                "effective_coordinates": {
                    "latitude": self.latitude,
                    "longitude": self.longitude,
                },
                "using_default_coordinates": self.using_default_coordinates,
                "instant_values": self.get_instant_values(),
                "timestamp": int(last_updated.timestamp()),
                "last_updated": last_updated.isoformat(),
            },
        )

    async def async_refresh_coordinates(self) -> None:
        """Re-resolve coordinates asynchronously when Home Assistant config updates."""
        latitude, longitude, using_default = await self.hass.async_add_executor_job(
            resolve_coordinates,
            self.hass.config.latitude,
            self.hass.config.longitude,
            dt_util.get_default_time_zone(),
            self.hass.config.time_zone,
        )
        if (
            latitude == self.latitude
            and longitude == self.longitude
            and using_default == self.using_default_coordinates
        ):
            return
        self.latitude = latitude
        self.longitude = longitude
        self.using_default_coordinates = using_default
        if using_default:
            _LOGGER.warning(
                "Home Assistant location coordinates are not set; using default coordinates (%.4f, %.4f) based on time zone %s.",
                self.latitude,
                self.longitude,
                self.hass.config.time_zone,
            )
        self._fire_status_event(self.last_successful_update or dt_util.now())
        await self.async_request_refresh()

    async def async_shutdown(self) -> None:
        """Flush history store cleanly on unload or Home Assistant stop."""
        if self.history_store is not None:
            self.history_store.close_open(int(dt_util.now().timestamp()))
            await self.history_store.async_save()
        if hasattr(TimestampDataUpdateCoordinator, "async_shutdown"):
            await super().async_shutdown()

    async def _apply_group_action_unlocked(
        self, profile_id: str, enabled: bool
    ) -> None:
        """Actuate one device group and sync coordinator state. Caller must hold _update_lock."""
        profile = next(
            (p for p in self.profiles if p["profile_id"] == profile_id), None
        )
        if profile is None:
            raise DeviceConfigurationError(f"Profile '{profile_id}' not found.")

        target_group_id = profile["device_group_id"]
        group_profiles = [
            p for p in self.profiles if p["device_group_id"] == target_group_id
        ]
        group_profile_ids = {p["profile_id"] for p in group_profiles}
        target_groups = [
            g for g in self.variable_groups if get_group_id(g) == target_group_id
        ]

        current_enabled = list(self.data.enabled_profile_ids)
        group_prev_ids = [pid for pid in current_enabled if pid in group_profile_ids]
        group_next_ids = [profile_id] if enabled else []
        # On manual OFF, ensure a non-empty previous list so off actions run even if
        # the coordinator did not consider this group active (e.g., after restart).
        actuator_prev_ids = (
            group_prev_ids or ([profile_id] if not enabled else [])
        )

        updated_states = await self.actuator.apply(
            group_profiles,
            group_next_ids,
            actuator_prev_ids,
            variable_groups=target_groups,
        )
        self.device_states = {**self.device_states, **updated_states}

        next_enabled_ids = [
            pid for pid in current_enabled if pid not in group_profile_ids
        ]
        if enabled:
            next_enabled_ids.append(profile_id)
        self.data = CoordinatorState(
            weighted_debit_kw=self.data.weighted_debit_kw,
            battery_set_for_charging=self.data.battery_set_for_charging,
            solar_production_time=self.data.solar_production_time,
            enabled_profile_ids=next_enabled_ids,
            enabled_device_power_kw=self._sum_enabled_power(next_enabled_ids),
        )
        now = dt_util.now()
        if self.history_store is not None and self.enabled:
            self.history_store.sync_intervals(int(now.timestamp()), next_enabled_ids)
        self._fire_status_event(self.last_successful_update or now)

    async def async_apply_manual_override(
        self,
        profile_id: str,
        enabled: bool,
        hours: object,
    ) -> list[DeviceOverride]:
        """Compute and apply a manual override for a group under the update lock."""
        async with self._update_lock:
            updated_overrides = set_device_override(
                self.device_overrides,
                self.profiles,
                profile_id,
                enabled,
                hours,
            )
            self.update_overrides(updated_overrides)
            await self._apply_group_action_unlocked(profile_id, enabled)
            return list(self.device_overrides)

    def _reconcile_startup_state(self) -> None:
        """Infer active presets from live HA entity states, retrying unavailable groups."""
        if self._pending_reconcile_group_ids is None:
            self._pending_reconcile_group_ids = {
                get_group_id(group)
                for group in self.variable_groups
                if get_group_id(group)
            }
        if not self._pending_reconcile_group_ids:
            return
        reconciled_ids, still_pending = reconcile_group_states(
            self.hass,
            self.profiles,
            self.variable_groups,
            group_ids=self._pending_reconcile_group_ids,
        )
        self._pending_reconcile_group_ids = still_pending
        if not reconciled_ids:
            return
        next_enabled_ids = list(self.data.enabled_profile_ids)
        for pid in reconciled_ids:
            if pid not in next_enabled_ids:
                next_enabled_ids.append(pid)
        self.data = CoordinatorState(
            weighted_debit_kw=self.data.weighted_debit_kw,
            battery_set_for_charging=self.data.battery_set_for_charging,
            solar_production_time=self.data.solar_production_time,
            enabled_profile_ids=next_enabled_ids,
            enabled_device_power_kw=self._sum_enabled_power(next_enabled_ids),
        )
        _LOGGER.info(
            "Reconciled active profiles from Home Assistant state on startup: %s",
            ", ".join(reconciled_ids),
        )

    async def _async_update_data(self) -> CoordinatorState:
        """Recalculate device allocation from current sensor readings and apply actions."""
        async with self._update_lock:
            now = dt_util.now()
            now_ts = int(now.timestamp())
            if not self.enabled:
                if self.history_store is not None:
                    self.history_store.record_state(now_ts, (), None)
                self.last_successful_update = now
                self._fire_status_event(now)
                return self.data

            readings, partial_readings, missing_sensors = self._read_all_sensors()
            if missing_sensors or readings is None:
                self.latest_readings = {
                    **partial_readings,
                    "weighted_debit_kw": None,
                }
                if self._sensors_unavailable_since is None:
                    self._sensors_unavailable_since = now
                self.sensor_warnings = [
                    f"Required sensor unavailable or invalid: {entity_id}"
                    for entity_id in missing_sensors
                ]
                elapsed_seconds = (
                    now - self._sensors_unavailable_since
                ).total_seconds()
                timeout_seconds = float(
                    self.settings.get(
                        "sensor_unavailable_timeout_seconds",
                        DEFAULT_SENSOR_UNAVAILABLE_TIMEOUT_SECONDS,
                    )
                )
                if elapsed_seconds >= timeout_seconds:
                    if not self._sensors_shed_triggered:
                        self._reconcile_startup_state()
                        _LOGGER.warning(
                            "Required sensors unavailable for %.0fs (timeout %.0fs): %s. Shedding all devices and continuing to probe.",
                            elapsed_seconds,
                            timeout_seconds,
                            ", ".join(missing_sensors),
                        )
                        previous_enabled_profile_ids = list(
                            self.data.enabled_profile_ids
                        )
                        self.device_states = await self.actuator.apply(
                            self.profiles,
                            [],
                            previous_enabled_profile_ids,
                            variable_groups=self.variable_groups,
                        )
                        self.data = CoordinatorState(
                            weighted_debit_kw=self.data.weighted_debit_kw,
                            battery_set_for_charging=self.data.battery_set_for_charging,
                            solar_production_time=self.data.solar_production_time,
                            enabled_profile_ids=[],
                            enabled_device_power_kw=0.0,
                        )
                        self._sensors_shed_triggered = True
                    self.sensor_warnings.append(
                        "All managed devices were shed off after the sensor timeout; continuing to probe until recovery."
                    )
                else:
                    _LOGGER.warning(
                        "Skipping HEMS calculation; required sensors unavailable (%.0fs / %.0fs): %s",
                        elapsed_seconds,
                        timeout_seconds,
                        ", ".join(missing_sensors),
                    )
                if self.history_store is not None:
                    self.history_store.record_state(
                        now_ts,
                        self.data.enabled_profile_ids,
                        "unhealthy",
                        sample_values=self.get_instant_values(),
                    )
                self._fire_status_event(now)
                return self.data

            self._reconcile_startup_state()

            if self._sensors_unavailable_since is not None:
                _LOGGER.info(
                    "All required sensors recovered; resuming HEMS calculation."
                )
                self._sensors_unavailable_since = None
                self._sensors_shed_triggered = False
                self.sensor_warnings = []

            state_input = StateInput(
                latitude=self.latitude,
                longitude=self.longitude,
                panel_tilt_degrees=self.settings["panel_tilt_degrees"],
                export_to_grid_kw=readings["export_to_grid_power"],
                import_from_grid_kw=readings["import_from_grid_power"],
                battery_charging_kw=(
                    readings["battery_charging_power"] if self.battery_enabled else 0.0
                ),
                battery_discharging_kw=(
                    readings["battery_discharging_power"]
                    if self.battery_enabled
                    else 0.0
                ),
                battery_soc_percent=(
                    readings["state_of_charge"] if self.battery_enabled else 0.0
                ),
                previous_weighted_debit_kw=self.data.weighted_debit_kw,
                enabled_profile_ids=tuple(self.data.enabled_profile_ids),
                now=now,
            )

            previous_enabled_profile_ids = list(self.data.enabled_profile_ids)
            result = self._engine.calculate(state_input)
            enabled_profile_ids = list(result.enabled_profile_ids)
            self.data = CoordinatorState(
                weighted_debit_kw=result.weighted_debit_kw,
                battery_set_for_charging=result.battery_set_for_charging,
                solar_production_time=result.solar_production_time,
                enabled_profile_ids=enabled_profile_ids,
                enabled_device_power_kw=self._sum_enabled_power(enabled_profile_ids),
            )
            self.latest_readings = {
                **partial_readings,
                "weighted_debit_kw": result.weighted_debit_kw,
            }
            self.device_states = await self.actuator.apply(
                self.profiles,
                self.data.enabled_profile_ids,
                previous_enabled_profile_ids,
                variable_groups=self.variable_groups,
            )
            last_updated = dt_util.now()
            if self.history_store is not None:
                self.history_store.record_state(
                    int(last_updated.timestamp()),
                    enabled_profile_ids,
                    "ok",
                    sample_values=self.get_instant_values(),
                )
            self.last_successful_update = last_updated
            self._fire_status_event(last_updated)

            # What is returned here is stored in self.data by the DataUpdateCoordinator
            return self.data
