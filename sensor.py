"""Support for Sol Assistant 2 system."""

from __future__ import annotations

from collections.abc import Callable
import contextlib
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
import ipaddress
import logging
import socket
import sys
import time
from typing import Any, Literal

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory, UnitOfPower
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.typing import StateType
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from . import SolAssistant2ConfigEntry
from .const import DOMAIN
from .coordinator import SolAssistant2Coordinator

_LOGGER = logging.getLogger(__name__)

CONF_ARG = "arg"

SIGNAL_SOLEXCESSASSISTANT_UPDATE = "sol_assistant_2_update"


async def async_setup_entry(
    hass: HomeAssistant,
    configEntry: SolAssistant2ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up System Monitor sensors based on a config entry."""

    coordinator: SolAssistant2Coordinator = configEntry.runtime_data.coordinator
    sensor_data = coordinator.data.as_dict()
    entities: list[SolAssistant2Sensor] = []

    def get_arguments(self) -> dict[str, Any]:
        """Return startup information."""
        return self.sensor_data

    # startup_arguments = await hass.async_add_executor_job(get_arguments)

    _LOGGER.debug("Setup from options %s", configEntry.options)

    entities.append(
        SolAssistant2Sensor(
            coordinator,
            SENSOR_TYPES["weighted_debit_kwt"],
            configEntry.entry_id,
            int,
            True,
        )
    )

    entities.append(
        SolAssistant2Sensor(
            coordinator,
            SENSOR_TYPES["enabled_devices"],
            configEntry.entry_id,
            str,
            True,
        )
    )

    entities.append(
        SolAssistant2Sensor(
            coordinator,
            SENSOR_TYPES["battery_set_for_charging"],
            configEntry.entry_id,
            str,
            True,
        )
    )

    entities.append(
        SolAssistant2Sensor(
            coordinator,
            SENSOR_TYPES["solar_production_time"],
            configEntry.entry_id,
            str,
            True,
        )
    )

    # @callback
    # def clean_obsolete_entities() -> None:
    #     """Remove entities which are disabled and not supported from setup."""
    #     entity_registry = er.async_get(hass)
    #     entities = entity_registry.entities.get_entries_for_config_entry_id(
    #         entry.entry_id
    #     )
    #     for entity in entities:
    #         if (
    #             entity.unique_id not in loaded_resources
    #             and entity.disabled is True
    #             and (
    #                 entity_id := entity_registry.async_get_entity_id(
    #                     SENSOR_DOMAIN, DOMAIN, entity.unique_id
    #                 )
    #             )
    #         ):
    #             entity_registry.async_remove(entity_id)

    # clean_obsolete_entities()
    async_add_entities(entities)


@dataclass(frozen=True, kw_only=True)
class SolAssistant2SensorEntityDescription(SensorEntityDescription):
    """Describes System Monitor sensor entities."""

    value_fn: Callable[[SolAssistant2Sensor], StateType | datetime]
    add_to_update: Callable[[SolAssistant2Sensor], tuple[str, str]]
    none_is_unavailable: bool = False
    mandatory_arg: bool = False
    placeholder: str | None = None


SENSOR_TYPES: dict[str, SolAssistant2SensorEntityDescription] = {
    "weighted_debit_kwt": SolAssistant2SensorEntityDescription(
        key="weighted_debit_kwt",
        translation_key="weighted_debit_kwt",
        placeholder="mount_point",
        native_unit_of_measurement=UnitOfPower.KILO_WATT,
        device_class=SensorDeviceClass.POWER,
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda data: round(data.prevSolarDebitKw, 3),
        none_is_unavailable=True,
        add_to_update=lambda entity: ("weighted_debit_kwt", entity.argument),
    ),
    # Legacy sensor kept temporarily for observability and existing automations.
    # Prefer direct entity bindings on consumer profiles going forward.
    "enabled_devices": SolAssistant2SensorEntityDescription(
        key="enabled_devices",
        translation_key="enabled_devices",
        placeholder="mount_point",
        value_fn=lambda data: data.enabled_devices,
        none_is_unavailable=True,
        add_to_update=lambda entity: ("enabled_devices", entity.argument),
    ),
    "solar_production_time": SolAssistant2SensorEntityDescription(
        key="solar_production_time",
        translation_key="solar_production_time",
        placeholder="mount_point",
        value_fn=lambda data: data.solar_production_time,
        none_is_unavailable=True,
        add_to_update=lambda entity: ("solar_production_time", entity.argument),
    ),
    "battery_set_for_charging": SolAssistant2SensorEntityDescription(
        key="battery_set_for_charging",
        translation_key="battery_set_for_charging",
        placeholder="mount_point",
        value_fn=lambda data: data.battery_set_for_charging,
        none_is_unavailable=True,
        add_to_update=lambda entity: ("battery_set_for_charging", entity.argument),
    ),
}


class SolAssistant2Sensor(CoordinatorEntity, SensorEntity):
    """Implementation of a system monitor sensor."""

    _attr_has_entity_name = True
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    entity_description: SolAssistant2SensorEntityDescription
    argument: str

    def __init__(
        self,
        coordinator: SolAssistant2Coordinator,
        sensor_description: SolAssistant2SensorEntityDescription,
        entry_id: str,
        value_type: type,
        legacy_enabled: bool = False,
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self.entity_description = sensor_description
        self._attr_name = sensor_description.key
        self._attr_unique_id = sensor_description.key
        self._attr_entity_registry_enabled_default = legacy_enabled
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, entry_id)},
            manufacturer="Sol Assistant 2",
            name="Sol Assistant 2",
        )
        self.value: value_type
        self.update_time: float | None = None
        self._attr_native_value = self.entity_description.value_fn(
            self.coordinator.data
        )

    # async def async_added_to_hass(self) -> None:
    #     """When added to hass."""
    #     self.coordinator.update_subscribers[
    #         self.entity_description.add_to_update(self)
    #     ].add(self.entity_id)
    #     return await super().async_added_to_hass()

    # async def async_will_remove_from_hass(self) -> None:
    #     """When removed from hass."""
    #     self.coordinator.update_subscribers[
    #         self.entity_description.add_to_update(self)
    #     ].remove(self.entity_id)
    #     return await super().async_will_remove_from_hass()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator."""
        # Set the native value here so we can use it in available property
        # without having to recalculate it
        _LOGGER.info("!!!!!!! %s", self.coordinator.data)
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
