"""Compatibility adapter from Home Assistant data to the domain library."""

import ast
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from .engine import (
    AlgorithmConfig,
    DeviceOverride as DomainDeviceOverride,
    DeviceProfile as DomainDeviceProfile,
    SolAssistant,
    SolarInput,
)

from .device_config import DeviceOverride, DeviceProfile


@dataclass
class SolInputData:
    """Home Assistant measurements and previous sensor values."""

    latitude: float
    longitude: float
    panel_tilt_degrees: float
    now: datetime
    prevSolarDebitKw: float
    enabled_devices: str
    pLoadKw: float
    pImportingKw: float
    pExportingKw: float
    pBattery_charging: float
    pBattery_discharging: float
    battery_state_percents: float


@dataclass
class SensorData:
    """Values produced by the coordinator for sensors and panel state."""

    prevSolarDebitKw: float
    enabled_devices: str
    battery_set_for_charging: bool
    solar_production_time: bool
    enabled_profile_ids: list[str]
    enabled_device_power_kw: float

    def as_dict(self) -> dict[str, Any]:
        """Return the sensor values as a dictionary."""
        return {
            "weighted_debit_kwt": self.prevSolarDebitKw,
            "enabled_devices": self.enabled_devices,
            "enabled_profile_ids": self.enabled_profile_ids,
            "battery_set_for_charging": self.battery_set_for_charging,
            "solar_production_time": self.solar_production_time,
        }


class API:
    """Adapt legacy integration models to the standalone domain library."""

    def __init__(
        self,
        profiles: list[DeviceProfile],
        overrides: list[DeviceOverride] | None = None,
        config: AlgorithmConfig | None = None,
    ) -> None:
        active_profiles = [
            profile for profile in profiles if profile.get("enabled", True)
        ]
        domain_profiles = [
            DomainDeviceProfile(
                profile_id=profile["profile_id"],
                device_group_id=profile["device_group_id"],
                max_power_kw=profile["max_power_kw"],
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
        self._assistant = SolAssistant(domain_profiles, domain_overrides, config)
        self._profile_power_by_id = {
            profile["profile_id"]: profile["max_power_kw"] for profile in profiles
        }

    def calculateSensors(self, input_data: SolInputData) -> SensorData:
        """Calculate sensor values through the standalone domain library."""
        result = self._assistant.calculate(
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
                enabled_profile_ids=tuple(
                    self.getEnabledConsumers(input_data.enabled_devices)
                ),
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
            enabled_devices=str(enabled_profile_ids),
            battery_set_for_charging=result.battery_set_for_charging,
            solar_production_time=result.solar_production_time,
            enabled_profile_ids=enabled_profile_ids,
            enabled_device_power_kw=enabled_device_power_kw,
        )

    @staticmethod
    def getEnabledConsumers(enabled_devices_value: str) -> list[str]:
        """Parse the integration's serialized profile-ID sensor state."""
        try:
            enabled_devices = ast.literal_eval(enabled_devices_value)
        except (SyntaxError, ValueError) as err:
            raise ValueError("Enabled devices must be a serialized list.") from err
        if not isinstance(enabled_devices, list) or not all(
            isinstance(device_id, str) for device_id in enabled_devices
        ):
            raise ValueError("Enabled devices must contain only profile IDs.")
        return enabled_devices
