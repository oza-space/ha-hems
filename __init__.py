"""The Solar excess energy assistant."""

from __future__ import annotations

from dataclasses import dataclass

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntry

from .const import DOMAIN
from .coordinator import SolAssistant2Coordinator
from .device_storage import async_load_or_migrate_device_config
from .panel import async_register_panel, async_remove_panel

PLATFORMS: list[Platform] = [Platform.SENSOR]

type SolAssistant2ConfigEntry = ConfigEntry[SolAssistant2RuntimeData]


@dataclass
class SolAssistant2RuntimeData:
    """Class to hold your data."""

    coordinator: SolAssistant2Coordinator


async def async_setup_entry(
    hass: HomeAssistant, configEntry: SolAssistant2ConfigEntry
) -> bool:
    """Set up Sol Assistant 2 Integration from a config entry."""

    settings, devices, variable_groups, _warnings = await async_load_or_migrate_device_config(
        hass, configEntry
    )

    coordinator = SolAssistant2Coordinator(
        hass,
        configEntry,
        settings=settings,
        profiles=devices,
        variable_groups=variable_groups,
    )

    await coordinator.async_config_entry_first_refresh()
    coordinator.async_track_sources()

    configEntry.runtime_data = SolAssistant2RuntimeData(coordinator)
    configEntry.async_on_unload(
        configEntry.add_update_listener(_async_update_listener)
    )

    domain_data = hass.data.setdefault(DOMAIN, {"coordinators": {}})
    domain_data["coordinators"][configEntry.entry_id] = coordinator
    await async_register_panel(hass)

    await hass.config_entries.async_forward_entry_setups(configEntry, PLATFORMS)

    return True


async def _async_update_listener(
    hass: HomeAssistant, config_entry: SolAssistant2ConfigEntry
) -> None:
    """Handle config options update."""
    domain_data = hass.data.setdefault(DOMAIN, {"coordinators": {}})
    domain_data["reloading"] = True
    try:
        await hass.config_entries.async_reload(config_entry.entry_id)
    finally:
        domain_data["reloading"] = False


async def async_remove_config_entry_device(
    hass: HomeAssistant, config_entry: ConfigEntry, device_entry: DeviceEntry
) -> bool:
    """Allow deleting the device from the UI."""
    return True


async def async_unload_entry(
    hass: HomeAssistant, entry: SolAssistant2ConfigEntry
) -> bool:
    """Unload Sol Assistant 2 config entry."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.coordinator.async_shutdown()
        domain_data = hass.data.get(DOMAIN, {})
        coordinators = domain_data.get("coordinators", {})
        coordinators.pop(entry.entry_id, None)
        if not coordinators and not domain_data.get("reloading"):
            async_remove_panel(hass)
    return unloaded
