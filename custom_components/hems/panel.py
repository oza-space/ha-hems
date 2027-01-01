"""Dashboard panel registration and authenticated panel commands."""

from __future__ import annotations

from functools import partial
from hashlib import sha256
from pathlib import Path
from typing import Any

import probatio

from homeassistant.components import frontend, panel_custom, websocket_api
from homeassistant.components.http import StaticPathConfig
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.util import dt as dt_util

from .const import (
    DOMAIN,
    PANEL_STATIC_URL,
    PANEL_URL_PATH,
    PANEL_WEB_COMPONENT,
    STATUS_UPDATE_EVENT,
)
from .coordinator import HemsCoordinator
from .device_config import (
    DeviceConfigurationError,
    filter_valid_device_overrides,
    format_preset_id,
    get_group_id,
    update_overrides_for_group_changes,
    validate_device_profiles,
    validate_device_profiles_against_groups,
    validate_variable_groups,
)
from .device_storage import (
    async_save_device_config,
    check_entity_health,
    get_devices_yaml_path,
)
from .history_store import async_fetch_recorder_samples, merge_samples
from .simulation import (
    WEATHER_PROFILES,
    parse_simulation_datetime,
    simulate_day,
)
from .settings import (
    SettingsConfigurationError,
    options_with_settings,
)

WS_GET_CONFIG = f"{DOMAIN}/get_config"
WS_GET_HISTORY = f"{DOMAIN}/get_history"
WS_SAVE_DEVICES = f"{DOMAIN}/save_devices"
WS_SAVE_VARIABLE_GROUPS = f"{DOMAIN}/save_variable_groups"
WS_SAVE_SETTINGS = f"{DOMAIN}/save_settings"
WS_SET_OVERRIDE = f"{DOMAIN}/set_device_override"
WS_SIMULATE_DAY = f"{DOMAIN}/simulate_day"
WS_SUBSCRIBE_STATUS = f"{DOMAIN}/subscribe_status"


def _compute_panel_asset_hash(www_dir: Path) -> str:
    """Compute a short content hash across all frontend JavaScript assets."""
    hasher = sha256()
    for js_file in sorted(www_dir.rglob("*.js")):
        hasher.update(js_file.read_bytes())
    return hasher.hexdigest()[:12]


async def async_register_panel(hass: HomeAssistant) -> None:
    """Register static resources, authenticated commands, and the sidebar panel."""
    domain_data = hass.data.setdefault(DOMAIN, {"coordinators": {}})
    www_dir = Path(__file__).parent / "www"
    panel_asset_hash = domain_data.get("panel_asset_hash")
    if not panel_asset_hash and (
        not domain_data.get("static_registered")
        or not domain_data.get("panel_registered")
    ):
        panel_asset_hash = await hass.async_add_executor_job(
            _compute_panel_asset_hash, www_dir
        )
        domain_data["panel_asset_hash"] = panel_asset_hash

    versioned_static_url = f"{PANEL_STATIC_URL}/{panel_asset_hash}"

    if not domain_data.get("static_registered"):
        await hass.http.async_register_static_paths(
            [StaticPathConfig(versioned_static_url, str(www_dir), cache_headers=False)]
        )
        domain_data["static_registered"] = True

    if not domain_data.get("commands_registered"):
        websocket_api.async_register_command(hass, websocket_get_config)
        websocket_api.async_register_command(hass, websocket_get_history)
        websocket_api.async_register_command(hass, websocket_save_devices)
        websocket_api.async_register_command(hass, websocket_save_variable_groups)
        websocket_api.async_register_command(hass, websocket_save_settings)
        websocket_api.async_register_command(hass, websocket_set_device_override)
        websocket_api.async_register_command(hass, websocket_simulate_day)
        websocket_api.async_register_command(hass, websocket_subscribe_status)
        domain_data["commands_registered"] = True

    if not domain_data.get("panel_registered"):
        await panel_custom.async_register_panel(
            hass,
            frontend_url_path=PANEL_URL_PATH,
            webcomponent_name=PANEL_WEB_COMPONENT,
            sidebar_title="Home Energy Management System",
            sidebar_icon="mdi:solar-power",
            module_url=f"{versioned_static_url}/panel.js",
            config_panel_domain=DOMAIN,
            require_admin=False,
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
        overrides = list(coordinator.device_overrides)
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
                "using_default_coordinates": bool(
                    getattr(coordinator, "using_default_coordinates", False)
                ),
                "device_overrides": overrides,
                "enabled_profile_ids": coordinator.data.enabled_profile_ids,
                "enabled_device_power_kw": coordinator.data.enabled_device_power_kw,
                "enabled": coordinator.enabled,
                "device_states": coordinator.device_states,
                "sensor_warnings": list(coordinator.sensor_warnings),
                "instant_values": coordinator.get_instant_values(),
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
        probatio.Required("type"): WS_GET_HISTORY,
        probatio.Required("entry_id"): str,
    }
)
@websocket_api.async_response
async def websocket_get_history(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Return clipped rolling 24-hour history merged with HA Recorder sensor data."""
    coordinator = _get_coordinators(hass).get(msg["entry_id"])
    if coordinator is None:
        connection.send_error(
            msg["id"],
            "entry_not_loaded",
            "The selected integration entry is not loaded.",
        )
        return

    now_ts = int(dt_util.utcnow().timestamp())
    if coordinator.history_store is None:
        snapshot: dict[str, Any] = {
            "window_start": now_ts - 86400,
            "window_end": now_ts,
            "samples": [],
            "intervals": {},
            "coverage": [],
        }
    else:
        snapshot = coordinator.history_store.get_snapshot(now_ts)

    recorder_samples = await async_fetch_recorder_samples(
        hass,
        coordinator.settings,
        snapshot["window_start"],
        snapshot["window_end"],
    )
    if recorder_samples:
        snapshot = {
            **snapshot,
            "samples": merge_samples(recorder_samples, snapshot["samples"]),
        }

    connection.send_result(msg["id"], snapshot)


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

    overrides, _override_warnings = filter_valid_device_overrides(
        coordinator.device_overrides, profiles
    )
    await async_save_device_config(
        hass,
        profiles,
        variable_groups,
        coordinator.settings,
        device_overrides=overrides,
    )
    coordinator.update_profiles(profiles, device_overrides=overrides)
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
    old_group_ids = {get_group_id(g) for g in old_groups if get_group_id(g)}
    new_group_ids = {get_group_id(g) for g in groups if get_group_id(g)}
    renamed_groups: dict[str, str] = {}
    if len(old_groups) == len(groups):
        changed_pairs = [
            (old_id, new_id)
            for old_g, new_g in zip(old_groups, groups)
            if (old_id := get_group_id(old_g))
            and (new_id := get_group_id(new_g))
            and old_id != new_id
        ]
        if len(changed_pairs) == 1:
            old_id, new_id = changed_pairs[0]
            if old_id not in new_group_ids and new_id not in old_group_ids:
                renamed_groups[old_id] = new_id

    deleted_group_ids = {
        get_group_id(g)
        for g in old_groups
        if get_group_id(g)
        and get_group_id(g) not in new_group_ids
        and get_group_id(g) not in renamed_groups
    }

    deleted_preset_ids: set[str] = set()
    deleted_preset_pairs: set[tuple[str, str]] = set()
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
                deleted_preset_ids.add(format_preset_id(old_id, removed_name))
                deleted_preset_pairs.add((old_id, removed_name))

    profiles = list(coordinator.profiles)
    if deleted_group_ids or deleted_preset_pairs:
        profiles = [
            profile
            for profile in profiles
            if str(profile.get("device_group_id") or "") not in deleted_group_ids
            and (
                str(profile.get("device_group_id") or ""),
                str(profile.get("preset_name") or ""),
            )
            not in deleted_preset_pairs
        ]

    renamed_profile_ids: dict[str, str] = {}
    if renamed_groups:
        updated_profiles = []
        for profile in profiles:
            group_id = str(profile.get("device_group_id") or "")
            new_id = renamed_groups.get(group_id)
            if new_id is not None:
                old_profile_id = str(profile.get("profile_id") or "")
                preset_name = str(profile.get("preset_name") or "")
                new_profile_id = (
                    format_preset_id(new_id, preset_name) if preset_name else new_id
                )
                new_profile = dict(profile)
                new_profile["device_group_id"] = new_id
                new_profile["profile_id"] = new_profile_id
                if old_profile_id and old_profile_id != new_profile_id:
                    renamed_profile_ids[old_profile_id] = new_profile_id
                updated_profiles.append(new_profile)
            else:
                updated_profiles.append(profile)
        profiles = updated_profiles

    overrides = update_overrides_for_group_changes(
        coordinator.device_overrides,
        profiles,
        deleted_group_ids=deleted_group_ids,
        deleted_preset_ids=deleted_preset_ids,
        renamed_groups=renamed_groups,
        renamed_profile_ids=renamed_profile_ids,
    )
    await async_save_device_config(
        hass,
        profiles,
        groups,
        coordinator.settings,
        device_overrides=overrides,
    )
    coordinator.update_profiles(profiles, groups, device_overrides=overrides)
    if renamed_profile_ids and coordinator.history_store is not None:
        coordinator.history_store.rename_profile_ids(renamed_profile_ids)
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
        device_overrides=list(coordinator.device_overrides),
    )
    coordinator.settings = new_settings
    await hass.config_entries.async_reload(entry_id)

    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SET_OVERRIDE,
        probatio.Required("entry_id"): str,
        probatio.Required("profile_id"): str,
        probatio.Required("enabled"): bool,
        probatio.Required("hours"): probatio.Any(None, int, float),
    }
)
@websocket_api.async_response
async def websocket_set_device_override(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Set a manual override (timed or permanent when hours is None) and execute its action."""
    entry_id = msg.get("entry_id")
    profile_id = msg.get("profile_id")
    enabled = msg.get("enabled")
    hours = msg.get("hours")
    if (
        not isinstance(entry_id, str)
        or not isinstance(profile_id, str)
        or not isinstance(enabled, bool)
        or (
            hours is not None
            and (isinstance(hours, bool) or not isinstance(hours, (int, float)))
        )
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
        saved_overrides = await coordinator.async_apply_manual_override(
            profile_id, enabled, hours
        )
    except DeviceConfigurationError as err:
        connection.send_error(msg["id"], "invalid_override", str(err))
        return

    await async_save_device_config(
        hass,
        list(coordinator.profiles),
        list(coordinator.variable_groups),
        coordinator.settings,
        device_overrides=saved_overrides,
    )

    hass.async_create_task(coordinator.async_request_refresh())
    connection.send_result(msg["id"], {})


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SIMULATE_DAY,
        probatio.Required("entry_id"): str,
        probatio.Required("test_date"): str,
        probatio.Required("weather_profile"): str,
        probatio.Optional("battery_soc_percent", default=None): probatio.Any(
            None, int, float
        ),
        probatio.Optional("extra_load_kw", default=0.0): probatio.Any(int, float),
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def websocket_simulate_day(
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
        variable_groups = list(coordinator.variable_groups)
        algorithm_config = dict(coordinator.settings["algorithm"])
        panel_tilt_degrees = coordinator.settings["panel_tilt_degrees"]
        time_zone = dt_util.get_default_time_zone()
        simulation_day = parse_simulation_datetime(
            msg["test_date"], 12, time_zone
        ).date()
        if msg["weather_profile"] not in WEATHER_PROFILES:
            raise ValueError(
                f"Weather profile must be one of: {', '.join(WEATHER_PROFILES)}."
            )
        simulation = await hass.async_add_executor_job(
            partial(
                simulate_day,
                profiles,
                algorithm_config,
                variable_groups=variable_groups,
                latitude=coordinator.latitude,
                longitude=coordinator.longitude,
                panel_tilt_degrees=panel_tilt_degrees,
                battery_soc_percent=msg.get("battery_soc_percent"),
                extra_load_kw=msg["extra_load_kw"],
                test_date=simulation_day,
                time_zone=time_zone,
                weather_profile=msg["weather_profile"],
            )
        )
    except (DeviceConfigurationError, ValueError, OverflowError) as err:
        connection.send_error(msg["id"], "invalid_simulation", str(err))
        return

    connection.send_result(msg["id"], simulation)


@websocket_api.websocket_command(
    {
        probatio.Required("type"): WS_SUBSCRIBE_STATUS,
    }
)
@callback
def websocket_subscribe_status(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Subscribe to live HEMS status updates for authenticated users."""

    @callback
    def forward_status(event: Event) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], event.data))

    connection.subscriptions[msg["id"]] = hass.bus.async_listen(
        STATUS_UPDATE_EVENT, forward_status
    )
    connection.send_result(msg["id"])


def _get_coordinators(
    hass: HomeAssistant,
) -> dict[str, HemsCoordinator]:
    """Return coordinators for currently loaded entries."""
    return hass.data.get(DOMAIN, {}).get("coordinators", {})
