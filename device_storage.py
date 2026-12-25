"""YAML persistence, migration, and entity health checks for device config."""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

import yaml

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .const import INTEGRATION_CONFIG_FILENAME, INTEGRATION_CONFIG_VERSION
from .device_config import (
    _ACTION_NAME_RE,
    _ENTITY_ID_RE,
    RESERVED_OFF_PRESET_NAME,
    DeviceProfile,
    VariableDeviceGroup,
    default_device_profiles,
    match_unbound_profiles,
    parse_composite_device_id,
    parse_preset_id,
)
from .settings import SettingsConfigurationError, get_settings, validate_settings

_LOGGER = logging.getLogger(__name__)


def get_devices_yaml_path(hass: HomeAssistant) -> Path:
    """Return the path to the standalone integration configuration YAML file."""
    return Path(hass.config.path(INTEGRATION_CONFIG_FILENAME))


def _load_yaml_sync(
    path: Path,
) -> tuple[
    dict[str, Any] | None,
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]],
]:
    """Read and leniently parse the YAML file. Never raises on content errors."""
    warnings: list[dict[str, Any]] = []
    try:
        raw_text = path.read_text(encoding="utf-8")
        data = yaml.safe_load(raw_text)
    except Exception as err:  # noqa: BLE001 - startup must not be blocked by YAML errors
        _LOGGER.warning("Failed to read %s: %s", path, err)
        warnings.append(
            {
                "scope": "file",
                "code": "yaml_read_error",
                "message": f"Failed to read {path.name}: {err}",
            }
        )
        return None, [], [], warnings

    if not isinstance(data, dict):
        warnings.append(
            {
                "scope": "file",
                "code": "invalid_yaml_root",
                "message": f"{path.name} must contain a YAML mapping.",
            }
        )
        return None, [], [], warnings

    raw_settings = data.get("settings")
    settings: dict[str, Any] | None = None
    if isinstance(raw_settings, dict):
        settings = raw_settings
    elif raw_settings is not None:
        warnings.append(
            {
                "scope": "file",
                "code": "invalid_settings",
                "message": "'settings' in YAML must be a mapping.",
            }
        )

    devices_section = data.get("devices")
    if isinstance(devices_section, dict):
        raw_devices = devices_section.get("priorities", [])
        raw_groups = devices_section.get("variable_groups", [])
    else:
        raw_devices = data.get("priorities", devices_section if isinstance(devices_section, list) else [])
        raw_groups = data.get("variable_groups", [])

    devices = [item for item in raw_devices if isinstance(item, dict)] if isinstance(raw_devices, list) else []
    variable_groups = [item for item in raw_groups if isinstance(item, dict)] if isinstance(raw_groups, list) else []

    if not isinstance(raw_devices, list):
        warnings.append(
            {
                "scope": "file",
                "code": "invalid_devices_list",
                "message": "'priorities' in YAML must be a list.",
            }
        )
    if not isinstance(raw_groups, list):
        warnings.append(
            {
                "scope": "file",
                "code": "invalid_groups_list",
                "message": "'variable_groups' in YAML must be a list.",
            }
        )

    return settings, devices, variable_groups, warnings


def _flatten_debit_controllers(settings: dict[str, Any]) -> dict[str, Any]:
    """Flatten algorithm.debit_controllers into the internal flat algorithm dict."""
    algorithm = settings.get("algorithm")
    if not isinstance(algorithm, dict):
        return settings
    debit_controllers = algorithm.get("debit_controllers")
    if not isinstance(debit_controllers, dict):
        return settings

    flat_algorithm = {k: v for k, v in algorithm.items() if k != "debit_controllers"}
    if "debit_strategy" in debit_controllers:
        flat_algorithm["debit_strategy"] = debit_controllers["debit_strategy"]
    if "debit_precision_digits" in debit_controllers:
        flat_algorithm["debit_precision_digits"] = debit_controllers[
            "debit_precision_digits"
        ]
    weighted = debit_controllers.get("weighted")
    if isinstance(weighted, dict):
        flat_algorithm.update(weighted)
    pid = debit_controllers.get("pid")
    if isinstance(pid, dict):
        flat_algorithm.update(pid)

    return {**settings, "algorithm": flat_algorithm}


def _nest_debit_controllers(settings: dict[str, Any]) -> dict[str, Any]:
    """Group debit controller keys under algorithm.debit_controllers for YAML output."""
    algorithm = settings.get("algorithm")
    if not isinstance(algorithm, dict):
        return settings

    weighted_keys = {"debit_mean_weight"}
    pid_keys = {k for k in algorithm if k.startswith("pid_")}
    debit_strategy = algorithm.get("debit_strategy", "weighted")
    controller_top_keys = {"debit_strategy", "debit_precision_digits"}

    new_algorithm = {
        k: v
        for k, v in algorithm.items()
        if k not in controller_top_keys and k not in weighted_keys and k not in pid_keys
    }
    debit_controllers_block: dict[str, Any] = {
        "debit_strategy": debit_strategy,
    }
    if "debit_precision_digits" in algorithm:
        debit_controllers_block["debit_precision_digits"] = algorithm[
            "debit_precision_digits"
        ]
    debit_controllers_block["weighted"] = {
        k: algorithm[k] for k in weighted_keys if k in algorithm
    }
    debit_controllers_block["pid"] = {k: algorithm[k] for k in sorted(pid_keys)}
    new_algorithm["debit_controllers"] = debit_controllers_block
    return {**settings, "algorithm": new_algorithm}


def _save_yaml_sync(
    path: Path,
    devices: list[DeviceProfile] | list[dict[str, Any]],
    variable_groups: list[VariableDeviceGroup] | list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
) -> None:
    """Atomically write settings and device configuration to the standalone YAML file."""
    payload: dict[str, Any] = {
        "version": INTEGRATION_CONFIG_VERSION,
    }
    if settings is not None:
        payload["settings"] = _nest_debit_controllers(settings)
    payload["devices"] = {
        "variable_groups": variable_groups,
        "priorities": devices,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    content = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def _resolve_preset_max_power_kw(
    profile_id: str,
    variable_groups: list[dict[str, Any]] | None,
) -> float | None:
    """Look up max_power_kw from the matching preset in variable_groups."""
    if not variable_groups:
        return None
    parsed = parse_preset_id(profile_id, variable_groups)
    if parsed is None:
        parsed = parse_composite_device_id(profile_id)
    if parsed is None:
        return None
    group_id, preset_name = parsed
    for group in variable_groups:
        gid = str(group.get("deviceId") or group.get("id") or "").strip()
        if gid != group_id:
            continue
        for preset in group.get("presets", []):
            if str(preset.get("name") or "").strip() == preset_name:
                raw_power = preset.get("max_power_kw")
                if raw_power is None:
                    return None
                try:
                    value = float(raw_power)
                    return value if value > 0 else None
                except (TypeError, ValueError):
                    return None
    return None


def _normalize_device_lenient(
    item: dict[str, Any],
    index: int,
    variable_groups: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize a device profile entry without dropping or crashing on bad entities."""
    profile_id = str(item.get("profile_id") or f"unknown_{index + 1}").strip()
    raw_group_id = item.get("device_group_id")
    if isinstance(raw_group_id, str) and raw_group_id.strip():
        group_id = raw_group_id.strip()
    else:
        parsed = parse_composite_device_id(profile_id)
        group_id = parsed[0] if parsed is not None else profile_id
    preset_power_kw = _resolve_preset_max_power_kw(profile_id, variable_groups)
    if preset_power_kw is not None:
        max_power_kw = preset_power_kw
    else:
        raw_power = item.get("max_power_kw", 1.0)
        try:
            max_power_kw = float(raw_power)
            if max_power_kw <= 0:
                max_power_kw = 1.0
        except (TypeError, ValueError):
            max_power_kw = 1.0

    entity_id = item.get("entity_id")
    if isinstance(entity_id, str):
        entity_id = entity_id.strip() or None
    elif entity_id is not None:
        entity_id = str(entity_id)

    enabled = item.get("enabled", True)
    if not isinstance(enabled, bool):
        enabled = True

    return {
        "profile_id": profile_id,
        "device_group_id": group_id,
        "max_power_kw": max_power_kw,
        "entity_id": entity_id,
        "mode_value": item.get("mode_value"),
        "enabled": enabled,
    }


def _normalize_action_lenient(action_item: Any) -> dict[str, Any] | None:
    """Normalize a DeviceAction object without crashing on malformed fields."""
    if not isinstance(action_item, dict):
        return None
    action_name = str(action_item.get("action") or "").strip()
    raw_target = action_item.get("target")
    entity_id = ""
    if isinstance(raw_target, dict):
        entity_id = str(raw_target.get("entity_id") or "").strip()
    normalized: dict[str, Any] = {
        "action": action_name,
        "target": {"entity_id": entity_id},
    }
    raw_data = action_item.get("data")
    if isinstance(raw_data, dict):
        normalized["data"] = dict(raw_data)
    return normalized


def _normalize_group_lenient(item: dict[str, Any], index: int) -> dict[str, Any]:
    """Normalize a variable device group entry per spec without crashing on bad entities."""
    device_id = str(item.get("deviceId") or item.get("id") or f"group_{index + 1}").strip()

    raw_presets = item.get("presets", [])
    presets: list[dict[str, Any]] = []
    if isinstance(raw_presets, list):
        for p_index, preset_item in enumerate(raw_presets):
            if not isinstance(preset_item, dict):
                continue
            raw_preset_name = preset_item.get("name")
            if raw_preset_name is None:
                preset_name = f"{p_index + 1}"
            else:
                preset_name = str(raw_preset_name).strip()

            raw_actions = preset_item.get("actions", [])
            actions: list[dict[str, Any]] = []
            if isinstance(raw_actions, list):
                for action_item in raw_actions:
                    normalized_action = _normalize_action_lenient(action_item)
                    if normalized_action is not None:
                        actions.append(normalized_action)

            preset_entry: dict[str, Any] = {
                "name": preset_name,
                "actions": actions,
            }
            if preset_name != RESERVED_OFF_PRESET_NAME and "max_power_kw" in preset_item:
                try:
                    preset_entry["max_power_kw"] = float(preset_item["max_power_kw"])
                except (TypeError, ValueError):
                    preset_entry["max_power_kw"] = 0.0
            presets.append(preset_entry)

    return {
        "deviceId": device_id,
        "presets": presets,
    }


async def async_load_or_migrate_device_config(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Load settings and device config from YAML, or migrate from legacy entry.options.

    If `hems_config.yaml` already exists, it always takes precedence
    (preserving configuration across integration reinstalls).
    Never raises on invalid or missing Home Assistant entities.
    """
    path = get_devices_yaml_path(hass)

    if await hass.async_add_executor_job(path.exists):
        raw_settings, raw_devices, raw_groups, file_warnings = await hass.async_add_executor_job(
            _load_yaml_sync, path
        )
        variable_groups = [
            _normalize_group_lenient(g, i) for i, g in enumerate(raw_groups)
        ]
        devices = [
            _normalize_device_lenient(d, i, variable_groups=variable_groups)
            for i, d in enumerate(raw_devices)
        ]
        if raw_settings is not None:
            try:
                settings = validate_settings(
                    _flatten_debit_controllers(raw_settings), partial=True
                )
            except SettingsConfigurationError as err:
                file_warnings.append(
                    {
                        "scope": "file",
                        "code": "invalid_settings",
                        "message": f"Invalid settings in {path.name}: {err}",
                    }
                )
                settings = get_settings(config_entry.options)
        else:
            settings = get_settings(config_entry.options)
        entity_warnings = check_entity_health(hass, devices, variable_groups)
        return settings, devices, variable_groups, [*file_warnings, *entity_warnings]

    # Legacy migration path: YAML does not exist yet
    options = dict(config_entry.options)
    settings = get_settings(options)
    if "devices" in options and isinstance(options["devices"], list):
        devices = [
            _normalize_device_lenient(d, i)
            for i, d in enumerate(options["devices"])
            if isinstance(d, dict)
        ]
    else:
        devices = [dict(p) for p in default_device_profiles()]

    if "variable_groups" in options and isinstance(options["variable_groups"], list):
        variable_groups = [
            _normalize_group_lenient(g, i)
            for i, g in enumerate(options["variable_groups"])
            if isinstance(g, dict)
        ]
    else:
        variable_groups = []

    try:
        devices, _ = match_unbound_profiles(devices, hass.states.async_entity_ids())
    except Exception:  # noqa: BLE001 - migration matching must be non-fatal
        pass

    try:
        await hass.async_add_executor_job(_save_yaml_sync, path, devices, variable_groups, settings)
        _LOGGER.info("Migrated Home Energy Management System configuration to %s", path)
    except Exception as err:  # noqa: BLE001 - do not block startup on write failure
        _LOGGER.warning("Could not write migrated config to %s: %s", path, err)

    entity_warnings = check_entity_health(hass, devices, variable_groups)
    return settings, devices, variable_groups, entity_warnings


async def async_save_device_config(
    hass: HomeAssistant,
    devices: list[DeviceProfile] | list[dict[str, Any]],
    variable_groups: list[VariableDeviceGroup] | list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
) -> None:
    """Persist validated settings, devices, and variable groups to the YAML file."""
    path = get_devices_yaml_path(hass)
    await hass.async_add_executor_job(_save_yaml_sync, path, devices, variable_groups, settings)


def check_entity_health(
    hass: HomeAssistant,
    devices: list[dict[str, Any]],
    variable_groups: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Inspect configured entities and preset references and return non-fatal warnings."""
    warnings: list[dict[str, Any]] = []
    groups_by_id: dict[str, dict[str, Any]] = {}

    for group in variable_groups:
        group_id = str(group.get("deviceId") or group.get("id") or "")
        groups_by_id[group_id] = group

        presets = group.get("presets", [])
        if not isinstance(presets, list) or len(presets) < 2:
            warnings.append(
                {
                    "scope": "group",
                    "group_id": group_id,
                    "code": "missing_presets",
                    "message": f"Group '{group_id}' must define presets[0] ('off') and at least one enabled preset.",
                }
            )
            continue

        for p_index, preset in enumerate(presets):
            p_name = str(preset.get("name") or "")
            if p_index == 0 and p_name != RESERVED_OFF_PRESET_NAME:
                warnings.append(
                    {
                        "scope": "preset",
                        "group_id": group_id,
                        "preset_name": p_name,
                        "code": "invalid_off_preset",
                        "message": f"Group '{group_id}' presets[0] must be named '{RESERVED_OFF_PRESET_NAME}'.",
                    }
                )
            actions = preset.get("actions", [])
            if not isinstance(actions, list) or not actions:
                warnings.append(
                    {
                        "scope": "preset",
                        "group_id": group_id,
                        "preset_name": p_name,
                        "code": "empty_actions",
                        "message": f"Group '{group_id}' preset '{p_name}' has no actions.",
                    }
                )
                continue
            for a_index, action_item in enumerate(actions):
                if not isinstance(action_item, dict):
                    continue
                action_name = str(action_item.get("action") or "").strip()
                if not action_name or _ACTION_NAME_RE.match(action_name) is None:
                    warnings.append(
                        {
                            "scope": "action",
                            "group_id": group_id,
                            "preset_name": p_name,
                            "action_index": a_index,
                            "code": "invalid_action",
                            "message": f"Action '{action_name}' in '{group_id}' preset '{p_name}' is not a valid HA action.",
                        }
                    )
                target = action_item.get("target")
                e_id = str(target.get("entity_id") or "").strip() if isinstance(target, dict) else ""
                if not e_id or _ENTITY_ID_RE.match(e_id) is None:
                    warnings.append(
                        {
                            "scope": "action",
                            "group_id": group_id,
                            "preset_name": p_name,
                            "action_index": a_index,
                            "entity_id": e_id,
                            "code": "invalid_entity_id",
                            "message": f"Entity '{e_id}' in '{group_id}' preset '{p_name}' is not a valid entity ID.",
                        }
                    )
                elif hass.states.get(e_id) is None:
                    warnings.append(
                        {
                            "scope": "action",
                            "group_id": group_id,
                            "preset_name": p_name,
                            "action_index": a_index,
                            "entity_id": e_id,
                            "code": "missing_entity",
                            "message": f"Entity '{e_id}' in '{group_id}' preset '{p_name}' does not exist in Home Assistant.",
                        }
                    )

    for profile in devices:
        profile_id = str(profile.get("profile_id") or "")
        entity_id = profile.get("entity_id")
        if entity_id:
            e_id = str(entity_id).strip()
            if _ENTITY_ID_RE.match(e_id) is None:
                warnings.append(
                    {
                        "scope": "device",
                        "profile_id": profile_id,
                        "entity_id": e_id,
                        "code": "invalid_entity_id",
                        "message": f"Entity '{e_id}' is not a valid entity ID.",
                    }
                )
            elif hass.states.get(e_id) is None:
                warnings.append(
                    {
                        "scope": "device",
                        "profile_id": profile_id,
                        "entity_id": e_id,
                        "code": "missing_entity",
                        "message": f"Entity '{e_id}' does not exist in Home Assistant.",
                    }
                )

        if variable_groups:
            parsed = parse_preset_id(profile_id, variable_groups)
            if parsed is None:
                parsed = parse_composite_device_id(profile_id)
            if parsed is None:
                warnings.append(
                    {
                        "scope": "device",
                        "profile_id": profile_id,
                        "code": "unknown_preset",
                        "message": f"Preset '{profile_id}' does not match any configured group preset.",
                    }
                )
                continue
            g_id, p_name = parsed
            group = groups_by_id.get(g_id)
            if p_name == RESERVED_OFF_PRESET_NAME:
                warnings.append(
                    {
                        "scope": "device",
                        "profile_id": profile_id,
                        "group_id": g_id,
                        "code": "reserved_off_preset",
                        "message": f"Priority list cannot select reserved '{RESERVED_OFF_PRESET_NAME}' preset '{profile_id}'.",
                    }
                )
            elif group is None:
                warnings.append(
                    {
                        "scope": "device",
                        "profile_id": profile_id,
                        "group_id": g_id,
                        "code": "unknown_group",
                        "message": f"Group '{g_id}' is not defined.",
                    }
                )
            elif not any(p.get("name") == p_name for p in group.get("presets", [])):
                warnings.append(
                    {
                        "scope": "device",
                        "profile_id": profile_id,
                        "group_id": g_id,
                        "code": "unknown_preset",
                        "message": f"Preset '{p_name}' does not exist in group '{g_id}'.",
                    }
                )

    return warnings
