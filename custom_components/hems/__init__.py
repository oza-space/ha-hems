"""The Home Energy Management System (HEMS) integration."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    EVENT_CORE_CONFIG_UPDATE,
    EVENT_HOMEASSISTANT_STOP,
    Platform,
)
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .coordinator import HemsCoordinator
from .device_storage import async_load_or_migrate_device_config
from .history_store import HemsHistoryStore
from .panel import async_register_panel, async_remove_panel
from .settings import resolve_coordinates

PLATFORMS: list[Platform] = []

type HemsConfigEntry = ConfigEntry[HemsRuntimeData]


@dataclass
class HemsRuntimeData:
    """Class to hold your data."""

    coordinator: HemsCoordinator


async def async_setup_entry(
    hass: HomeAssistant, configEntry: HemsConfigEntry
) -> bool:
    """Set up Home Energy Management System Integration from a config entry."""

    (
        settings,
        devices,
        variable_groups,
        device_overrides,
        _warnings,
    ) = await async_load_or_migrate_device_config(hass, configEntry)

    history_store = HemsHistoryStore(hass, configEntry.entry_id)
    await history_store.async_load()

    latitude, longitude, using_default_coordinates = (
        await hass.async_add_executor_job(
            resolve_coordinates,
            hass.config.latitude,
            hass.config.longitude,
            dt_util.get_default_time_zone(),
            hass.config.time_zone,
        )
    )

    coordinator = HemsCoordinator(
        hass,
        configEntry,
        settings=settings,
        profiles=devices,
        variable_groups=variable_groups,
        device_overrides=device_overrides,
        history_store=history_store,
        coordinates=(latitude, longitude),
        using_default_coordinates=using_default_coordinates,
    )

    async def _async_save_history_on_stop(_event: Event) -> None:
        await coordinator.async_shutdown()

    async def _async_core_config_updated(_event: Event) -> None:
        await coordinator.async_refresh_coordinates()

    configEntry.async_on_unload(
        hass.bus.async_listen_once(
            EVENT_HOMEASSISTANT_STOP, _async_save_history_on_stop
        )
    )
    configEntry.async_on_unload(
        hass.bus.async_listen(
            EVENT_CORE_CONFIG_UPDATE, _async_core_config_updated
        )
    )

    await coordinator.async_config_entry_first_refresh()
    coordinator.async_track_sources()

    configEntry.runtime_data = HemsRuntimeData(coordinator)
    configEntry.async_on_unload(
        configEntry.add_update_listener(_async_update_listener)
    )

    domain_data = hass.data.setdefault(DOMAIN, {"coordinators": {}})
    domain_data["coordinators"][configEntry.entry_id] = coordinator
    await async_register_panel(hass)

    await hass.config_entries.async_forward_entry_setups(configEntry, PLATFORMS)

    return True


async def _async_update_listener(
    hass: HomeAssistant, config_entry: HemsConfigEntry
) -> None:
    """Handle config options update."""
    await hass.config_entries.async_reload(config_entry.entry_id)


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Allow deleting the device from the UI."""
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: HemsConfigEntry
) -> bool:
    """Unload Home Energy Management System config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.coordinator.async_shutdown()
        domain_data = hass.data.get(DOMAIN, {})
        coordinators = domain_data.get("coordinators", {})
        coordinators.pop(entry.entry_id, None)
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: HemsConfigEntry) -> None:
    """Remove the sidebar panel when the last config entry is deleted."""
    domain_data = hass.data.get(DOMAIN, {})
    if not domain_data.get("coordinators"):
        async_remove_panel(hass)
