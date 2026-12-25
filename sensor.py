"""Support for Sol Assistant 2 sensors."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import SolAssistant2ConfigEntry
from .const import DOMAIN
from .coordinator import SolAssistant2Coordinator


async def async_setup_entry(
    hass: HomeAssistant,
    configEntry: SolAssistant2ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Sol Assistant 2 sensors based on a config entry."""
    coordinator: SolAssistant2Coordinator = configEntry.runtime_data.coordinator
    entities = [
        SolAssistant2Sensor(coordinator, description, configEntry.entry_id)
        for description in SENSOR_TYPES.values()
    ]
    async_add_entities(entities)


@dataclass(frozen=True, kw_only=True)
class SolAssistant2SensorEntityDescription(SensorEntityDescription):
    """Describes Sol Assistant 2 sensor entities."""

    value_fn: Callable[[Any], StateType | datetime]
    none_is_unavailable: bool = False


SENSOR_TYPES: dict[str, SolAssistant2SensorEntityDescription] = {
    "weighted_debit_kwt": SolAssistant2SensorEntityDescription(
        key="weighted_debit_kwt",
        translation_key="weighted_debit_kwt",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: round(data.prevSolarDebitKw, 3),
        none_is_unavailable=True,
    ),
    # Legacy sensor kept temporarily for observability and existing automations.
    # Prefer direct entity bindings on consumer profiles going forward.
    "enabled_devices": SolAssistant2SensorEntityDescription(
        key="enabled_devices",
        translation_key="enabled_devices",
        value_fn=lambda data: data.enabled_devices,
        none_is_unavailable=True,
    ),
    "solar_production_time": SolAssistant2SensorEntityDescription(
        key="solar_production_time",
        translation_key="solar_production_time",
        value_fn=lambda data: data.solar_production_time,
        none_is_unavailable=True,
    ),
    "battery_set_for_charging": SolAssistant2SensorEntityDescription(
        key="battery_set_for_charging",
        translation_key="battery_set_for_charging",
        value_fn=lambda data: data.battery_set_for_charging,
        none_is_unavailable=True,
    ),
}


class SolAssistant2Sensor(CoordinatorEntity, SensorEntity):
    """Implementation of a Sol Assistant 2 diagnostic sensor."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_description: SolAssistant2SensorEntityDescription

    def __init__(
        self,
        coordinator: SolAssistant2Coordinator,
        sensor_description: SolAssistant2SensorEntityDescription,
        entry_id: str,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = sensor_description
        self._attr_name = sensor_description.key
        self._attr_unique_id = sensor_description.key
        self._attr_entity_registry_enabled_default = True
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, entry_id)},
            manufacturer="Sol Assistant 2",
            name="Sol Assistant 2",
        )
        self._attr_native_value = self.entity_description.value_fn(
            self.coordinator.data
        )

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        self._attr_native_value = self.entity_description.value_fn(
            self.coordinator.data
        )
        super()._handle_coordinator_update()
        self._async_write_ha_state()

    @property
    def available(self) -> bool:
        """Return if entity is available."""
        if self.entity_description.none_is_unavailable:
            return (
                self.coordinator.last_update_success is True
                and self.native_value is not None
            )
        return super().available

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Expose enabled profile IDs without changing the existing sensor state."""
        if self.entity_description.key == "enabled_devices":
            return {
                "enabled_profile_ids": self.coordinator.data.enabled_profile_ids,
            }
        return None
