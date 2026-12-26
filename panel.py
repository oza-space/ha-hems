"""Dashboard panel registration and authenticated panel commands."""

from __future__ import annotations

from hashlib import sha256
import logging
from pathlib import Path
from typing import Any

import probatio
import voluptuous as vol

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    PANEL_STATIC_URL,
    PANEL_URL_PATH,
    PANEL_WEB_COMPONENT,
)
from .coordinator import HemsCoordinator
from .device_config import (
    DeviceConfigurationError,
    get_device_overrides,
    get_group_id,
    options_with_device_override,
    validate_device_profiles,
    validate_device_profiles_against_groups,
    validate_variable_groups,
)
from .device_storage import (
    async_save_device_config,
    check_entity_health,
    get_devices_yaml_path,
)
from .simulation import (
    WEATHER_PROFILES,
    parse_simulation_datetime,
    simulate_day,
    simulate_scenario_until_stable,
)
from .settings import (
    SettingsConfigurationError,
    options_with_settings,
)

_LOGGER = logging.getLogger(__name__)

WS_GET_CONFIG = f"{DOMAIN}/get_config"
WS_REFRESH_STATUS = f"{DOMAIN}/refresh_status"
WS_SAVE_DEVICES = f"{DOMAIN}/save_devices"
WS_SAVE_VARIABLE_GROUPS = f"{DOMAIN}/save_variable_groups"
WS_SAVE_SETTINGS = f"{DOMAIN}/save_settings"
WS_SET_OVERRIDE = f"{DOMAIN}/set_device_override"
WS_APPLY_ACTION = f"{DOMAIN}/apply_device_action"
WS_SIMULATE = f"{DOMAIN}/simulate"
WS_SIMULATE_DAY = f"{DOMAIN}/simulate_day"


async def async_register_panel(hass: HomeAssistant) -> None:
    """Register static resources, authenticated commands, and the sidebar panel."""
    domain_data = hass.data.setdefault(DOMAIN, {"coordinators": {}})

    if not domain_data.get("static_registered"):
        panel_path = Path(__file__).parent / "www"
        await hass.http.async_register_static_paths(
            [StaticPathConfig(PANEL_STATIC_URL, str(panel_path), cache_headers=False)]
        )
        domain_data["static_registered"] = True

    if not domain_data.get("commands_registered"):
        websocket_api.async_register_command(hass, websocket_get_config)
        websocket_api.async_register_command(hass, websocket_refresh_status)
        websocket_api.async_register_command(hass, websocket_save_devices)
        websocket_api.async_register_command(hass, websocket_save_variable_groups)
        websocket_api.async_register_command(hass, websocket_save_settings)
        websocket_api.async_register_command(hass, websocket_set_device_override)
        websocket_api.async_register_command(hass, websocket_apply_device_action)
        websocket_api.async_register_command(hass, websocket_simulate)
        websocket_api.async_register_command(hass, websocket_simulate_day)
        domain_data["commands_registered"] = True

    if not domain_data.get("panel_registered"):
        panel_file = Path(__file__).parent / "www" / "panel.js"
        panel_bytes = await hass.async_add_executor_job(panel_file.read_bytes)
        panel_asset_hash = sha256(panel_bytes).hexdigest()[:12]
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name=PANEL_WEB_COMPONENT,
            sidebar_title="Home Energy Management System",
            sidebar_icon="mdi:solar-power",
            module_url=f"{PANEL_STATIC_URL}/panel.js?v={panel_asset_hash}",
            config_panel_domain=DOMAIN,
            require_admin=True,
        )
        domain_data["panel_registered"] = True


@callback
def async_remove_panel(hass: HomeAssistant) -> None:
    """Remove the sidebar panel when no config entries are loaded."""
    domain_data = hass.data.get(DOMAIN, {})
    if domain_data.get("panel_registered"):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
        domain_data["panel_registered"] = False


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_GET_CONFIG,
    }
)
@websocket_api.require_admin
@callback
def websocket_get_config(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return configured profiles and the latest coordinator status."""
    entries = []
    for entry_id, coordinator in _get_coordinators(hass).items():
        config_entry = hass.config_entries.async_get_entry(entry_id)
        if config_entry is None:
            continue
        devices = list(coordinator.profiles)
        variable_groups = list(coordinator.variable_groups)
        try:
            overrides = get_device_overrides(dict(config_entry.options), devices)
        except DeviceConfigurationError:
            overrides = []
        settings = dict(coordinator.settings)
        entity_warnings = check_entity_health(hass, devices, variable_groups)

        entries.append(
            {
                "entry_id": entry_id,
                "title": config_entry.title,
                "devices": devices,
                "variable_groups": variable_groups,
                "entity_warnings": entity_warnings,
                "devices_yaml_path": str(get_devices_yaml_path(hass)),
                "settings": settings,
                "effective_coordinates": {
                    "latitude": coordinator.latitude,
                    "longitude": coordinator.longitude,
                },
                "device_overrides": overrides,
                "enabled_profile_ids": coordinator.data.enabled_profile_ids,
                "enabled_device_power_kw": coordinator.data.enabled_device_power_kw,
                "enabled": coordinator.enabled,
                "dry_run_mode": coordinator.dry_run_mode,
                "device_states": coordinator.device_states,
                "available": coordinator.last_update_success,
                "last_updated": (
                    coordinator.last_successful_update.isoformat()
                    if coordinator.last_successful_update
                    else None
                ),
            }
        )

    connection.send_result(msg["id"], {"entries": entries})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_REFRESH_STATUS,
        probatio.Required("entry_id"): str,
    }
)
@websocket_api.require_admin
@callback
def websocket_refresh_status(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Request an immediate coordinator update for the selected entry."""
    coordinator = _get_coordinators(hass).get(msg["entry_id"])
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    hass.async_create_task(coordinator.async_request_refresh())
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SAVE_DEVICES,
        probatio.Required("entry_id"): str,
        probatio.Required("devices"): list,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_save_devices(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate and save profile changes to the standalone YAML file."""
    entry_id = msg.get("entry_id")
    raw_devices = msg.get("devices")
    if not isinstance(entry_id, str) or not isinstance(raw_devices, list):
        connection.send_error(
            msg["id"], "invalid_format", "An entry ID and device list are required."
        )
        return

    coordinator = _get_coordinators(hass).get(entry_id)
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    config_entry = hass.config_entries.async_get_entry(entry_id)
    if config_entry is None:
        connection.send_error(msg["id"], "entry_not_found", "Config entry not found.")
        return

    try:
        profiles = validate_device_profiles(raw_devices)
        variable_groups = list(coordinator.variable_groups)
        validate_device_profiles_against_groups(profiles, variable_groups)
    except DeviceConfigurationError as err:
        connection.send_error(msg["id"], "invalid_config", str(err))
        return

    await async_save_device_config(hass, profiles, variable_groups, coordinator.settings)
    coordinator.update_profiles(profiles)
    hass.async_create_task(coordinator.async_request_refresh())
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SAVE_VARIABLE_GROUPS,
        probatio.Required("entry_id"): str,
        probatio.Required("variable_groups"): list,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_save_variable_groups(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate and save Variable Device Group changes to the standalone YAML file."""
    entry_id = msg.get("entry_id")
    raw_groups = msg.get("variable_groups")
    if not isinstance(entry_id, str) or not isinstance(raw_groups, list):
        connection.send_error(
            msg["id"],
            "invalid_format",
            "An entry ID and variable_groups list are required.",
        )
        return

    coordinator = _get_coordinators(hass).get(entry_id)
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    config_entry = hass.config_entries.async_get_entry(entry_id)
    if config_entry is None:
        connection.send_error(msg["id"], "entry_not_found", "Config entry not found.")
        return

    try:
        groups = validate_variable_groups(raw_groups)
    except DeviceConfigurationError as err:
        connection.send_error(msg["id"], "invalid_config", str(err))
        return

    old_groups = list(coordinator.variable_groups)
    renamed_groups: dict[str, str] = {}
    if len(old_groups) == len(groups):
        for old_g, new_g in zip(old_groups, groups):
            old_id = get_group_id(old_g)
            new_id = get_group_id(new_g)
            if old_id and new_id and old_id != new_id:
                renamed_groups[old_id] = new_id

    new_group_ids = {get_group_id(g) for g in groups if get_group_id(g)}
    deleted_group_ids = {
        get_group_id(g)
        for g in old_groups
        if get_group_id(g)
        and get_group_id(g) not in new_group_ids
        and get_group_id(g) not in renamed_groups
    }

    deleted_preset_ids: set[str] = set()
    new_groups_by_id = {get_group_id(g): g for g in groups if get_group_id(g)}
    for old_g in old_groups:
        old_id = get_group_id(old_g)
        if not old_id or old_id in deleted_group_ids:
            continue
        target_id = renamed_groups.get(old_id, old_id)
        new_g = new_groups_by_id.get(target_id)
        if new_g is None:
            continue
        old_preset_names = {
            str(p.get("name") or "").strip() for p in old_g.get("presets", [])
        }
        new_preset_names = {
            str(p.get("name") or "").strip() for p in new_g.get("presets", [])
        }
        for removed_name in old_preset_names - new_preset_names:
            if removed_name:
                deleted_preset_ids.add(f"{old_id}_{removed_name}")

    profiles = list(coordinator.profiles)
    if deleted_group_ids or deleted_preset_ids:
        profiles = [
            profile
            for profile in profiles
            if str(profile.get("device_group_id") or "") not in deleted_group_ids
            and not any(
                str(profile.get("profile_id") or "").startswith(f"{gid}_")
                for gid in deleted_group_ids
            )
            and str(profile.get("profile_id") or "") not in deleted_preset_ids
        ]

    if renamed_groups:
        updated_profiles = []
        for profile in profiles:
            group_id = str(profile.get("device_group_id") or "")
            profile_id = str(profile.get("profile_id") or "")
            new_profile = dict(profile)
            changed = False
            for old_id, new_id in renamed_groups.items():
                if group_id == old_id:
                    new_profile["device_group_id"] = new_id
                    changed = True
                elif group_id.startswith(f"{old_id}_"):
                    new_profile["device_group_id"] = (
                        f"{new_id}_{group_id[len(old_id) + 1:]}"
                    )
                    changed = True
                if profile_id == old_id:
                    new_profile["profile_id"] = new_id
                    changed = True
                elif profile_id.startswith(f"{old_id}_"):
                    new_profile["profile_id"] = (
                        f"{new_id}_{profile_id[len(old_id) + 1:]}"
                    )
                    changed = True
                if changed:
                    break
            updated_profiles.append(new_profile if changed else profile)
        profiles = updated_profiles

    await async_save_device_config(hass, profiles, groups, coordinator.settings)
    coordinator.update_profiles(profiles, groups)
    hass.async_create_task(coordinator.async_request_refresh())
    entity_warnings = check_entity_health(hass, profiles, groups)
    connection.send_result(
        msg["id"],
        {"entity_warnings": entity_warnings, "devices": profiles},
    )


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SAVE_SETTINGS,
        probatio.Required("entry_id"): str,
        probatio.Required("settings"): dict,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_save_settings(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Validate and save integration settings to the standalone YAML file."""
    entry_id = msg.get("entry_id")
    raw_settings = msg.get("settings")
    if not isinstance(entry_id, str) or not isinstance(raw_settings, dict):
        connection.send_error(
            msg["id"], "invalid_format", "An entry ID and settings are required."
        )
        return

    coordinator = _get_coordinators(hass).get(entry_id)
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    config_entry = hass.config_entries.async_get_entry(entry_id)
    if config_entry is None:
        connection.send_error(msg["id"], "entry_not_found", "Config entry not found.")
        return

    try:
        merged_options = options_with_settings(
            {"settings": coordinator.settings}, raw_settings
        )
        new_settings = merged_options["settings"]
    except SettingsConfigurationError as err:
        connection.send_error(msg["id"], "invalid_config", str(err))
        return

    await async_save_device_config(
        hass,
        list(coordinator.profiles),
        list(coordinator.variable_groups),
        new_settings,
    )
    coordinator.settings = new_settings

    domain_data = hass.data.setdefault(DOMAIN, {})
    domain_data["reloading"] = True
    try:
        await hass.config_entries.async_reload(entry_id)
    finally:
        domain_data["reloading"] = False

    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SET_OVERRIDE,
        probatio.Required("entry_id"): str,
        probatio.Required("profile_id"): str,
        probatio.Required("enabled"): bool,
        probatio.Required("hours"): vol.Any(int, float),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_set_device_override(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Set a time-limited manual override for a device group and execute its action."""
    entry_id = msg.get("entry_id")
    profile_id = msg.get("profile_id")
    enabled = msg.get("enabled")
    hours = msg.get("hours")
    if (
        not isinstance(entry_id, str)
        or not isinstance(profile_id, str)
        or not isinstance(enabled, bool)
        or isinstance(hours, bool)
        or not isinstance(hours, (int, float))
    ):
        connection.send_error(
            msg["id"],
            "invalid_format",
            "An entry, profile, state, and duration are required.",
        )
        return

    coordinator = _get_coordinators(hass).get(entry_id)
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    config_entry = hass.config_entries.async_get_entry(entry_id)
    if config_entry is None:
        connection.send_error(msg["id"], "entry_not_found", "Config entry not found.")
        return

    try:
        options = options_with_device_override(
            config_entry.options,
            profile_id,
            enabled,
            hours,
            profiles=list(coordinator.profiles),
        )
    except DeviceConfigurationError as err:
        connection.send_error(msg["id"], "invalid_override", str(err))
        return

    profile = next(
        (p for p in coordinator.profiles if p["profile_id"] == profile_id), None
    )
    if profile is not None:
        await coordinator.actuator.apply(
            [profile],
            [profile_id] if enabled else [],
            [] if enabled else [profile_id],
            variable_groups=coordinator.variable_groups,
        )

    domain_data = hass.data.setdefault(DOMAIN, {"coordinators": {}})
    domain_data["skip_next_reload"] = True
    hass.config_entries.async_update_entry(config_entry, options=options)
    coordinator.update_overrides(options)
    hass.async_create_task(coordinator.async_request_refresh())
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_APPLY_ACTION,
        probatio.Required("entry_id"): str,
        probatio.Required("profile_id"): str,
        probatio.Required("enabled"): bool,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_apply_device_action(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Execute the On or Off action for a device profile immediately."""
    entry_id = msg.get("entry_id")
    profile_id = msg.get("profile_id")
    enabled = msg.get("enabled")
    if (
        not isinstance(entry_id, str)
        or not isinstance(profile_id, str)
        or not isinstance(enabled, bool)
    ):
        connection.send_error(
            msg["id"],
            "invalid_format",
            "An entry, profile, and state are required.",
        )
        return

    coordinator = _get_coordinators(hass).get(entry_id)
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    profile = next(
        (p for p in coordinator.profiles if p["profile_id"] == profile_id), None
    )
    if profile is None:
        connection.send_error(
            msg["id"], "profile_not_found", f"Profile '{profile_id}' not found."
        )
        return

    _LOGGER.info(
        "Manual action for %s: enabled=%s",
        profile_id,
        enabled,
    )
    await coordinator.actuator.apply(
        [profile],
        [profile_id] if enabled else [],
        [] if enabled else [profile_id],
        variable_groups=coordinator.variable_groups,
    )
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SIMULATE,
        probatio.Required("entry_id"): str,
        probatio.Required("enabled_profile_ids"): list,
        probatio.Required("solar_production_kw"): vol.Any(int, float),
        probatio.Optional("extra_load_kw", default=0.0): vol.Any(int, float),
        probatio.Required("battery_soc_percent"): vol.Any(int, float),
        probatio.Required("test_date"): str,
        probatio.Required("test_time_hours"): vol.Any(int, float),
    }
)
@websocket_api.require_admin
@callback
def websocket_simulate(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Calculate a read-only scenario using configured device overrides."""
    entry_id = msg.get("entry_id")
    if not isinstance(entry_id, str):
        connection.send_error(msg["id"], "invalid_format", "An entry ID is required.")
        return

    coordinator = _get_coordinators(hass).get(entry_id)
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    config_entry = hass.config_entries.async_get_entry(entry_id)
    if config_entry is None:
        connection.send_error(msg["id"], "entry_not_found", "Config entry not found.")
        return

    try:
        profiles = list(coordinator.profiles)
        try:
            overrides = get_device_overrides(dict(config_entry.options), profiles)
        except DeviceConfigurationError:
            overrides = []
        enabled_profile_ids = msg["enabled_profile_ids"]
        now = parse_simulation_datetime(
            msg["test_date"],
            msg["test_time_hours"],
            dt_util.get_default_time_zone(),
        )
        simulation = simulate_scenario_until_stable(
            profiles,
            coordinator.settings["algorithm"],
            variable_groups=coordinator.variable_groups,
            overrides=overrides,
            previous_enabled_profile_ids=enabled_profile_ids,
            latitude=coordinator.latitude,
            longitude=coordinator.longitude,
            panel_tilt_degrees=coordinator.settings["panel_tilt_degrees"],
            solar_production_kw=msg["solar_production_kw"],
            extra_load_kw=msg["extra_load_kw"],
            battery_soc_percent=msg["battery_soc_percent"],
            now=now,
        )
    except (DeviceConfigurationError, ValueError, OverflowError) as err:
        connection.send_error(msg["id"], "invalid_simulation", str(err))
        return

    connection.send_result(msg["id"], simulation)


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SIMULATE_DAY,
        probatio.Required("entry_id"): str,
        probatio.Required("test_date"): str,
        probatio.Required("weather_profile"): str,
        probatio.Required("battery_soc_percent"): vol.Any(int, float),
        probatio.Optional("extra_load_kw", default=0.0): vol.Any(int, float),
    }
)
@websocket_api.require_admin
@callback
def websocket_simulate_day(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Replay a selected weather day without controlling live devices."""
    entry_id = msg.get("entry_id")
    if not isinstance(entry_id, str):
        connection.send_error(msg["id"], "invalid_format", "An entry ID is required.")
        return
    coordinator = _get_coordinators(hass).get(entry_id)
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    try:
        profiles = list(coordinator.profiles)
        simulation_day = parse_simulation_datetime(
            msg["test_date"], 12, dt_util.get_default_time_zone()
        ).date()
        if msg["weather_profile"] not in WEATHER_PROFILES:
            raise ValueError(
                f"Weather profile must be one of: {', '.join(WEATHER_PROFILES)}."
            )
        simulation = simulate_day(
            profiles,
            coordinator.settings["algorithm"],
            variable_groups=coordinator.variable_groups,
            latitude=coordinator.latitude,
            longitude=coordinator.longitude,
            panel_tilt_degrees=coordinator.settings["panel_tilt_degrees"],
            battery_soc_percent=msg["battery_soc_percent"],
            extra_load_kw=msg["extra_load_kw"],
            test_date=simulation_day,
            time_zone=dt_util.get_default_time_zone(),
            weather_profile=msg["weather_profile"],
        )
    except (DeviceConfigurationError, ValueError, OverflowError) as err:
        connection.send_error(msg["id"], "invalid_simulation", str(err))
        return

    connection.send_result(msg["id"], simulation)


def _get_coordinators(
    hass: HomeAssistant,
) -> dict[str, HemsCoordinator]:
    """Return coordinators for currently loaded entries."""
    return hass.data.get(DOMAIN, {}).get("coordinators", {})
