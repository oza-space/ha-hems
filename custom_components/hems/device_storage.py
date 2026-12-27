"""YAML persistence, migration, and entity health checks for device config."""

from __future__ import annotations

import logging
import math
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
    DeviceOverride,
    DeviceProfile,
    VariableDeviceGroup,
    filter_valid_device_overrides,
    format_preset_id,
    get_group_id,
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
    list[dict[str, Any]] | None,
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
        return None, [], [], [], warnings

    if not isinstance(data, dict):
        warnings.append(
            {
                "scope": "file",
                "code": "invalid_yaml_root",
                "message": f"{path.name} must contain a YAML mapping.",
            }
        )
        return None, [], [], [], warnings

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

    if "device_overrides" not in data:
        overrides: list[dict[str, Any]] | None = None
    else:
        raw_overrides = data.get("device_overrides")
        if isinstance(raw_overrides, list):
            overrides = [item for item in raw_overrides if isinstance(item, dict)]
        else:
            overrides = []
            warnings.append(
                {
                    "scope": "file",
                    "code": "invalid_overrides_list",
                    "message": "'device_overrides' in YAML must be a list.",
                }
            )

    return settings, devices, variable_groups, overrides, warnings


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
    debit_strategy = algorithm.get("debit_strategy", "pid")
    controller_top_keys = {"debit_strategy"}

    new_algorithm = {
        k: v
        for k, v in algorithm.items()
        if k not in controller_top_keys and k not in weighted_keys and k not in pid_keys
    }
    debit_controllers_block: dict[str, Any] = {
        "debit_strategy": debit_strategy,
    }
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
    device_overrides: list[DeviceOverride] | list[dict[str, Any]] | None = None,
) -> None:
    """Atomically write settings, device configuration, and overrides to YAML."""
    payload: dict[str, Any] = {
        "version": INTEGRATION_CONFIG_VERSION,
    }
    if settings is not None:
        payload["settings"] = _nest_debit_controllers(settings)
    serialized_devices: list[dict[str, Any]] = []
    for device in devices:
        entry = dict(device)
        p_id = str(entry.get("profile_id") or "").strip()
        g_id = str(entry.get("device_group_id") or "").strip()
        p_name = str(entry.get("preset_name") or "").strip()
        if p_id and g_id and p_name and format_preset_id(g_id, p_name) == p_id:
            entry.pop("preset_name", None)
        serialized_devices.append(entry)
    payload["devices"] = {
        "variable_groups": variable_groups,
        "priorities": serialized_devices,
    }
    if device_overrides is not None:
        payload["device_overrides"] = list(device_overrides)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(f"{path.suffix}.tmp")
    content = yaml.safe_dump(payload, sort_keys=False, allow_unicode=True)
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, path)


def _infer_preset_from_groups(
    profile_id: str,
    group_id: str,
    variable_groups: list[dict[str, Any]],
) -> tuple[str, str] | None:
    """Resolve (device_group_id, preset_name) from configured groups using exact composite ID matching."""
    candidate_groups = variable_groups
    if group_id:
        matching_groups = [g for g in variable_groups if get_group_id(g) == group_id]
        if matching_groups:
            candidate_groups = matching_groups
    for group in candidate_groups:
        g_id = get_group_id(group)
        if not g_id:
            continue
        presets = group.get("presets", [])
        if not isinstance(presets, list):
            continue
        for preset in presets:
            if not isinstance(preset, dict):
                continue
            p_name = str(preset.get("name") or "").strip()
            if p_name and format_preset_id(g_id, p_name) == profile_id:
                return g_id, p_name
    return None


def _normalize_device_lenient(
    item: dict[str, Any],
    index: int,
    variable_groups: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Normalize a device profile entry without dropping or crashing on bad entities."""
    profile_id = str(item.get("profile_id") or f"unknown_{index + 1}").strip()
    raw_group_id = item.get("device_group_id")
    raw_preset_name = item.get("preset_name")
    explicit_group_id = (
        raw_group_id.strip()
        if isinstance(raw_group_id, str) and raw_group_id.strip()
        else ""
    )
    explicit_preset_name = (
        raw_preset_name.strip()
        if isinstance(raw_preset_name, str) and raw_preset_name.strip()
        else ""
    )

    inferred = (
        _infer_preset_from_groups(profile_id, explicit_group_id, variable_groups)
        if variable_groups and (not explicit_group_id or not explicit_preset_name)
        else None
    )

    group_id = explicit_group_id or (inferred[0] if inferred is not None else profile_id)
    preset_name = explicit_preset_name or (inferred[1] if inferred is not None else "")

    return {
        "profile_id": profile_id,
        "device_group_id": group_id,
        "preset_name": preset_name,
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
    device_id = get_group_id(item) or f"group_{index + 1}"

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
                raw_power = preset_item["max_power_kw"]
                if isinstance(raw_power, bool):
                    preset_entry["max_power_kw"] = 0.0
                else:
                    try:
                        parsed_power = float(raw_power)
                        preset_entry["max_power_kw"] = (
                            parsed_power
                            if math.isfinite(parsed_power) and parsed_power >= 0
                            else 0.0
                        )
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
) -> tuple[
    dict[str, Any],
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[DeviceOverride],
    list[dict[str, Any]],
]:
    """Load settings, device config, and overrides from YAML, or migrate legacy options.

    If `hems_config.yaml` already exists, it always takes precedence
    (preserving configuration across integration reinstalls).
    Never raises on invalid or missing Home Assistant entities.
    """
    path = get_devices_yaml_path(hass)

    if await hass.async_add_executor_job(path.exists):
        (
            raw_settings,
            raw_devices,
            raw_groups,
            raw_overrides,
            file_warnings,
        ) = await hass.async_add_executor_job(_load_yaml_sync, path)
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

        override_source = (
            raw_overrides
            if raw_overrides is not None
            else config_entry.options.get("device_overrides", [])
        )
        device_overrides, override_warnings = filter_valid_device_overrides(
            override_source, devices
        )
        entity_warnings = check_entity_health(hass, devices, variable_groups)
        return (
            settings,
            devices,
            variable_groups,
            device_overrides,
            [*file_warnings, *override_warnings, *entity_warnings],
        )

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
        devices = []

    if "variable_groups" in options and isinstance(options["variable_groups"], list):
        variable_groups = [
            _normalize_group_lenient(g, i)
            for i, g in enumerate(options["variable_groups"])
            if isinstance(g, dict)
        ]
    else:
        variable_groups = []

    device_overrides, override_warnings = filter_valid_device_overrides(
        options.get("device_overrides", []), devices
    )

    try:
        await hass.async_add_executor_job(
            _save_yaml_sync,
            path,
            devices,
            variable_groups,
            settings,
            device_overrides,
        )
        _LOGGER.info("Migrated Home Energy Management System configuration to %s", path)
    except Exception as err:  # noqa: BLE001 - do not block startup on write failure
        _LOGGER.warning("Could not write migrated config to %s: %s", path, err)

    entity_warnings = check_entity_health(hass, devices, variable_groups)
    return (
        settings,
        devices,
        variable_groups,
        device_overrides,
        [*override_warnings, *entity_warnings],
    )


async def async_save_device_config(
    hass: HomeAssistant,
    devices: list[DeviceProfile] | list[dict[str, Any]],
    variable_groups: list[VariableDeviceGroup] | list[dict[str, Any]],
    settings: dict[str, Any] | None = None,
    device_overrides: list[DeviceOverride] | list[dict[str, Any]] | None = None,
) -> None:
    """Persist validated settings, devices, variable groups, and overrides to YAML."""
    path = get_devices_yaml_path(hass)
    await hass.async_add_executor_job(
        _save_yaml_sync,
        path,
        devices,
        variable_groups,
        settings,
        device_overrides,
    )


def check_entity_health(
    hass: HomeAssistant,
    devices: list[dict[str, Any]],
    variable_groups: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Inspect configured entities and preset references and return non-fatal warnings."""
    warnings: list[dict[str, Any]] = []

    for group in variable_groups:
        group_id = get_group_id(group)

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

    groups_by_id = {get_group_id(g): g for g in variable_groups}
    for profile in devices:
        profile_id = str(profile.get("profile_id") or "")
        g_id = str(profile.get("device_group_id") or "")
        p_name = str(profile.get("preset_name") or "")
        if variable_groups:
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
            elif group is None or not any(
                str(preset.get("name") or "").strip() == p_name
                for preset in group.get("presets", [])
            ):
                warnings.append(
                    {
                        "scope": "device",
                        "profile_id": profile_id,
                        "code": "unknown_preset",
                        "message": f"Preset '{profile_id}' does not match any configured group preset.",
                    }
                )

    return warnings
