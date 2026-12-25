"""Support for Home Energy Management System sensors."""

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

from . import HemsConfigEntry
from .const import DOMAIN
from .coordinator import HemsCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    configEntry: HemsConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Home Energy Management System sensors based on a config entry."""
    coordinator: HemsCoordinator = configEntry.runtime_data.coordinator
    entities = [
        HemsSensor(coordinator, description, configEntry.entry_id)
        for description in SENSOR_TYPES.values()
    ]
    async_add_entities(entities)


@dataclass(frozen=True, kw_only=True)
class HemsSensorEntityDescription(SensorEntityDescription):
    """Describes Home Energy Management System sensor entities."""

    value_fn: Callable[[Any], StateType | datetime]
    none_is_unavailable: bool = False


SENSOR_TYPES: dict[str, HemsSensorEntityDescription] = {}


class HemsSensor(CoordinatorEntity, SensorEntity):
    """Implementation of a Home Energy Management System diagnostic sensor."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_description: HemsSensorEntityDescription

    def __init__(
        self,
        coordinator: HemsCoordinator,
        sensor_description: HemsSensorEntityDescription,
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
            manufacturer="Home Energy Management System",
            name="Home Energy Management System",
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
