"""Compatibility adapter from Home Assistant data to the domain library."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .engine import (
    AlgorithmConfig,
    DeviceOverride as DomainDeviceOverride,
    DeviceProfile as DomainDeviceProfile,
    HemsEngine,
    SolarInput,
)

from .device_config import (
    DeviceOverride,
    DeviceProfile,
    build_preset_power_map,
)


@dataclass
class SolInputData:
    """Home Assistant measurements and previous sensor values."""

    latitude: float
    longitude: float
    panel_tilt_degrees: float
    now: datetime
    prevSolarDebitKw: float
    enabled_profile_ids: tuple[str, ...]
    pImportingKw: float
    pExportingKw: float
    pBattery_charging: float
    pBattery_discharging: float
    battery_state_percents: float


@dataclass
class SensorData:
    """Values produced by the coordinator for sensors and panel state."""

    prevSolarDebitKw: float
    battery_set_for_charging: bool
    solar_production_time: bool
    enabled_profile_ids: list[str]
    enabled_device_power_kw: float


class API:
    """Adapt legacy integration models to the standalone domain library."""

    def __init__(
        self,
        profiles: list[DeviceProfile],
        overrides: list[DeviceOverride] | None = None,
        config: AlgorithmConfig | None = None,
        variable_groups: Iterable[Mapping[str, Any]] | None = None,
    ) -> None:
        preset_power = build_preset_power_map(variable_groups or ())
        active_profiles = [
            profile for profile in profiles if profile.get("enabled", True)
        ]
        domain_profiles = [
            DomainDeviceProfile(
                profile_id=profile["profile_id"],
                device_group_id=profile["device_group_id"],
                max_power_kw=preset_power.get(profile["profile_id"], 0.0),
            )
            for profile in active_profiles
        ]
        domain_overrides = [
            DomainDeviceOverride(
                device_group_id=override["device_group_id"],
                enabled=override["enabled"],
                profile_id=override["profile_id"],
                expires_at=datetime.fromisoformat(override["expires_at"]),
            )
            for override in overrides or []
        ]
        self._engine = HemsEngine(domain_profiles, domain_overrides, config)
        self._profile_power_by_id = {
            profile["profile_id"]: preset_power.get(profile["profile_id"], 0.0)
            for profile in profiles
        }

    def update_overrides(self, overrides: list[DeviceOverride] | None = None) -> None:
        """Update active overrides without resetting engine or PID state."""
        self._engine.overrides = tuple(
            DomainDeviceOverride(
                device_group_id=override["device_group_id"],
                enabled=override["enabled"],
                profile_id=override["profile_id"],
                expires_at=datetime.fromisoformat(override["expires_at"]),
            )
            for override in overrides or []
        )

    def calculateSensors(self, input_data: SolInputData) -> SensorData:
        """Calculate sensor values through the standalone domain library."""
        result = self._engine.calculate(
            SolarInput(
                latitude=input_data.latitude,
                longitude=input_data.longitude,
                panel_tilt_degrees=input_data.panel_tilt_degrees,
                export_to_grid_kw=input_data.pExportingKw,
                import_from_grid_kw=input_data.pImportingKw,
                battery_charging_kw=input_data.pBattery_charging,
                battery_discharging_kw=input_data.pBattery_discharging,
                battery_soc_percent=input_data.battery_state_percents,
                previous_weighted_debit_kw=input_data.prevSolarDebitKw,
                enabled_profile_ids=tuple(input_data.enabled_profile_ids),
                now=input_data.now,
            )
        )
        enabled_profile_ids = list(result.enabled_profile_ids)
        enabled_device_power_kw = sum(
            (
                self._profile_power_by_id[profile_id]
                for profile_id in enabled_profile_ids
            ),
            0.0,
        )
        return SensorData(
            prevSolarDebitKw=result.weighted_debit_kw,
            battery_set_for_charging=result.battery_set_for_charging,
            solar_production_time=result.solar_production_time,
            enabled_profile_ids=enabled_profile_ids,
            enabled_device_power_kw=enabled_device_power_kw,
        )
