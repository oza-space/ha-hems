"""Validation and defaults for managed consumer profiles."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict

_LOGGER = logging.getLogger(__name__)

_ENTITY_ID_RE = re.compile(r"^([a-z_]+)\.([a-z0-9_]+)$")


class DeviceActionTarget(TypedDict):
    """Target object for a Home Assistant DeviceAction."""

    entity_id: str


class DeviceAction(TypedDict):
    """A Home Assistant service/action call executed for a preset."""

    action: str
    target: DeviceActionTarget
    data: NotRequired[dict[str, Any]]


class GroupPreset(TypedDict):
    """A named preset belonging to a variable device group."""

    name: str
    actions: list[DeviceAction]
    max_power_kw: NotRequired[float]


class VariableDeviceGroup(TypedDict):
    """Reusable Variable Device Group configuration object."""

    deviceId: str
    presets: list[GroupPreset]


class DeviceProfile(TypedDict):
    """A configurable consumer priority entry referencing a group preset."""

    profile_id: str
    device_group_id: str


class DeviceOverride(TypedDict):
    """A time-limited manual override for a device group."""

    device_group_id: str
    enabled: bool
    profile_id: str | None
    expires_at: str


_DEFAULT_DEVICE_PROFILES: tuple[DeviceProfile, ...] = ()


class DeviceConfigurationError(ValueError):
    """Raised when managed device profiles are invalid."""


def default_device_profiles() -> list[DeviceProfile]:
    """Return a fresh ordered copy of the original active profile set."""
    return [profile.copy() for profile in _DEFAULT_DEVICE_PROFILES]


def get_device_profiles(options: Mapping[str, Any]) -> list[DeviceProfile]:
    """Get configured profiles, using legacy defaults when not yet migrated."""
    if "devices" not in options:
        return default_device_profiles()
    return validate_device_profiles(options["devices"])


def get_device_overrides(
    options: Mapping[str, Any], profiles: list[DeviceProfile]
) -> list[DeviceOverride]:
    """Return saved time-limited overrides after validating their shape."""
    if "device_overrides" not in options:
        return []
    return validate_device_overrides(options["device_overrides"], profiles)


def filter_valid_device_overrides(
    value: object, profiles: list[DeviceProfile]
) -> tuple[list[DeviceOverride], list[dict[str, Any]]]:
    """Validate overrides entry-by-entry, dropping only invalid items with warnings."""
    if not isinstance(value, list):
        return [], [
            {
                "scope": "file",
                "code": "invalid_overrides_list",
                "message": "Device overrides must be a list.",
            }
        ]

    profiles_by_id = {profile["profile_id"]: profile for profile in profiles}
    group_ids = {profile["device_group_id"] for profile in profiles}
    overrides: list[DeviceOverride] = []
    warnings: list[dict[str, Any]] = []
    seen_groups: set[str] = set()

    for index, item in enumerate(value):
        if not isinstance(item, dict):
            warnings.append(
                {
                    "scope": "override",
                    "code": "invalid_override",
                    "message": f"Device override {index + 1} must be an object.",
                }
            )
            continue

        group_id = item.get("device_group_id")
        enabled = item.get("enabled")
        profile_id = item.get("profile_id")
        expires_at = item.get("expires_at")
        if not isinstance(group_id, str) or not group_id.strip():
            warnings.append(
                {
                    "scope": "override",
                    "code": "invalid_override",
                    "message": f"Device override {index + 1} needs a device group ID.",
                }
            )
            continue
        group_id = group_id.strip()
        if group_id not in group_ids:
            warnings.append(
                {
                    "scope": "override",
                    "group_id": group_id,
                    "code": "unknown_override_group",
                    "message": f"Device group {group_id} is not configured; dropping override.",
                }
            )
            continue
        if group_id in seen_groups:
            warnings.append(
                {
                    "scope": "override",
                    "group_id": group_id,
                    "code": "duplicate_override",
                    "message": f"Device group {group_id} has multiple overrides; keeping the first.",
                }
            )
            continue
        if not isinstance(enabled, bool):
            warnings.append(
                {
                    "scope": "override",
                    "group_id": group_id,
                    "code": "invalid_override",
                    "message": f"Device group {group_id} override must be enabled or disabled.",
                }
            )
            continue
        if enabled and (
            not isinstance(profile_id, str)
            or profile_id not in profiles_by_id
            or profiles_by_id[profile_id]["device_group_id"] != group_id
        ):
            warnings.append(
                {
                    "scope": "override",
                    "group_id": group_id,
                    "profile_id": profile_id if isinstance(profile_id, str) else None,
                    "code": "unknown_override_profile",
                    "message": f"Device group {group_id} override needs a configured profile; dropping override.",
                }
            )
            continue
        if not enabled:
            profile_id = None
        if not isinstance(expires_at, str):
            warnings.append(
                {
                    "scope": "override",
                    "group_id": group_id,
                    "code": "invalid_override_expiry",
                    "message": f"Device group {group_id} override needs an expiry time.",
                }
            )
            continue
        try:
            expiry = datetime.fromisoformat(expires_at)
        except ValueError:
            warnings.append(
                {
                    "scope": "override",
                    "group_id": group_id,
                    "code": "invalid_override_expiry",
                    "message": f"Device group {group_id} override has an invalid expiry time.",
                }
            )
            continue
        if expiry.tzinfo is None:
            warnings.append(
                {
                    "scope": "override",
                    "group_id": group_id,
                    "code": "invalid_override_expiry",
                    "message": f"Device group {group_id} override expiry must include a timezone.",
                }
            )
            continue

        seen_groups.add(group_id)
        overrides.append(
            {
                "device_group_id": group_id,
                "enabled": enabled,
                "profile_id": profile_id,
                "expires_at": expiry.astimezone(UTC).isoformat(),
            }
        )

    return overrides, warnings


def set_device_override(
    overrides: Iterable[DeviceOverride],
    profiles: list[DeviceProfile],
    profile_id: str,
    enabled: bool,
    duration_hours: object,
    *,
    now: datetime | None = None,
) -> list[DeviceOverride]:
    """Return an updated override list with a timed group override set."""
    profile = next(
        (item for item in profiles if item["profile_id"] == profile_id), None
    )
    if profile is None:
        raise DeviceConfigurationError(f"Profile {profile_id} is not configured.")
    if not isinstance(enabled, bool):
        raise DeviceConfigurationError("Override must be enabled or disabled.")
    if isinstance(duration_hours, bool) or not isinstance(
        duration_hours, (int, float)
    ):
        raise DeviceConfigurationError("Duration must be a number greater than zero.")
    try:
        duration = float(duration_hours)
    except OverflowError as err:
        raise DeviceConfigurationError("Duration is too large.") from err
    if not math.isfinite(duration) or duration <= 0:
        raise DeviceConfigurationError("Duration must be a number greater than zero.")

    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None:
        raise DeviceConfigurationError("Current time must include a timezone.")
    try:
        expires_at = current_time + timedelta(hours=duration)
    except OverflowError as err:
        raise DeviceConfigurationError("Duration is too large.") from err

    valid_overrides, _warnings = filter_valid_device_overrides(
        list(overrides), profiles
    )
    group_id = profile["device_group_id"]
    updated = [
        override
        for override in valid_overrides
        if override["device_group_id"] != group_id
        and datetime.fromisoformat(override["expires_at"]) > current_time
    ]
    updated.append(
        {
            "device_group_id": group_id,
            "enabled": enabled,
            "profile_id": profile_id if enabled else None,
            "expires_at": expires_at.isoformat(),
        }
    )
    return updated


def update_overrides_for_group_changes(
    overrides: Iterable[DeviceOverride],
    profiles: list[DeviceProfile],
    *,
    deleted_group_ids: set[str],
    deleted_preset_ids: set[str],
    renamed_groups: dict[str, str],
) -> list[DeviceOverride]:
    """Rename or prune overrides to stay consistent with group/preset edits."""
    rewritten: list[dict[str, Any]] = []
    for override in overrides:
        group_id = str(override.get("device_group_id") or "")
        profile_id = override.get("profile_id")
        if group_id in deleted_group_ids:
            continue
        if isinstance(profile_id, str) and (
            profile_id in deleted_preset_ids
            or any(profile_id.startswith(f"{gid}_") for gid in deleted_group_ids)
        ):
            continue

        new_override = dict(override)
        for old_id, new_id in renamed_groups.items():
            if group_id == old_id:
                new_override["device_group_id"] = new_id
            elif group_id.startswith(f"{old_id}_"):
                new_override["device_group_id"] = (
                    f"{new_id}_{group_id[len(old_id) + 1:]}"
                )
            if isinstance(profile_id, str):
                if profile_id == old_id:
                    new_override["profile_id"] = new_id
                elif profile_id.startswith(f"{old_id}_"):
                    new_override["profile_id"] = (
                        f"{new_id}_{profile_id[len(old_id) + 1:]}"
                    )
        rewritten.append(new_override)

    valid_overrides, _warnings = filter_valid_device_overrides(rewritten, profiles)
    return valid_overrides


def validate_device_overrides(
    value: object, profiles: list[DeviceProfile]
) -> list[DeviceOverride]:
    """Validate persisted group overrides."""
    if not isinstance(value, list):
        raise DeviceConfigurationError("Device overrides must be a list.")

    profiles_by_id = {profile["profile_id"]: profile for profile in profiles}
    group_ids = {profile["device_group_id"] for profile in profiles}
    overrides: list[DeviceOverride] = []
    seen_groups: set[str] = set()

    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise DeviceConfigurationError(
                f"Device override {index + 1} must be an object."
            )

        group_id = item.get("device_group_id")
        enabled = item.get("enabled")
        profile_id = item.get("profile_id")
        expires_at = item.get("expires_at")
        if not isinstance(group_id, str) or not group_id.strip():
            raise DeviceConfigurationError(
                f"Device override {index + 1} needs a device group ID."
            )
        group_id = group_id.strip()
        if group_id not in group_ids:
            raise DeviceConfigurationError(
                f"Device group {group_id} is not configured."
            )
        if group_id in seen_groups:
            raise DeviceConfigurationError(
                f"Device group {group_id} has multiple overrides."
            )
        seen_groups.add(group_id)
        if not isinstance(enabled, bool):
            raise DeviceConfigurationError(
                f"Device group {group_id} override must be enabled or disabled."
            )
        if enabled and (
            not isinstance(profile_id, str)
            or profile_id not in profiles_by_id
            or profiles_by_id[profile_id]["device_group_id"] != group_id
        ):
            raise DeviceConfigurationError(
                f"Device group {group_id} override needs a configured profile."
            )
        if not enabled:
            profile_id = None
        if not isinstance(expires_at, str):
            raise DeviceConfigurationError(
                f"Device group {group_id} override needs an expiry time."
            )
        try:
            expiry = datetime.fromisoformat(expires_at)
        except ValueError as err:
            raise DeviceConfigurationError(
                f"Device group {group_id} override has an invalid expiry time."
            ) from err
        if expiry.tzinfo is None:
            raise DeviceConfigurationError(
                f"Device group {group_id} override expiry must include a timezone."
            )
        overrides.append(
            {
                "device_group_id": group_id,
                "enabled": enabled,
                "profile_id": profile_id,
                "expires_at": expiry.astimezone(UTC).isoformat(),
            }
        )

    return overrides


def options_with_device_override(
    options: Mapping[str, Any],
    profile_id: str,
    enabled: bool,
    duration_hours: object,
    *,
    now: datetime | None = None,
    profiles: list[DeviceProfile] | None = None,
) -> dict[str, Any]:
    """Set a timed group override while retaining other config-entry options."""
    if profiles is None:
        profiles = get_device_profiles(options)
    profile = next(
        (item for item in profiles if item["profile_id"] == profile_id), None
    )
    if profile is None:
        raise DeviceConfigurationError(f"Profile {profile_id} is not configured.")
    if not isinstance(enabled, bool):
        raise DeviceConfigurationError("Override must be enabled or disabled.")
    if isinstance(duration_hours, bool) or not isinstance(
        duration_hours, (int, float)
    ):
        raise DeviceConfigurationError("Duration must be a number greater than zero.")
    try:
        duration = float(duration_hours)
    except OverflowError as err:
        raise DeviceConfigurationError("Duration is too large.") from err
    if not math.isfinite(duration) or duration <= 0:
        raise DeviceConfigurationError("Duration must be a number greater than zero.")

    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None:
        raise DeviceConfigurationError("Current time must include a timezone.")
    try:
        expires_at = current_time + timedelta(hours=duration)
    except OverflowError as err:
        raise DeviceConfigurationError("Duration is too large.") from err

    try:
        overrides = get_device_overrides(options, profiles)
    except DeviceConfigurationError:
        overrides = []
    group_id = profile["device_group_id"]
    updated = [
        override
        for override in overrides
        if override["device_group_id"] != group_id
        and datetime.fromisoformat(override["expires_at"]) > current_time
    ]
    updated.append(
        {
            "device_group_id": group_id,
            "enabled": enabled,
            "profile_id": profile_id if enabled else None,
            "expires_at": expires_at.isoformat(),
        }
    )
    return {**options, "device_overrides": updated}


def validate_device_profiles(value: object) -> list[DeviceProfile]:
    """Validate and normalize profile data received from the UI or options."""
    if not isinstance(value, list):
        raise DeviceConfigurationError("Devices must be a list.")

    profiles: list[DeviceProfile] = []
    seen_ids: set[str] = set()

    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise DeviceConfigurationError(f"Device {index + 1} must be an object.")

        profile_id = item.get("profile_id")
        device_group_id = item.get("device_group_id")

        if not isinstance(profile_id, str) or not profile_id.strip():
            raise DeviceConfigurationError(f"Device {index + 1} needs a profile ID.")
        if not isinstance(device_group_id, str) or not device_group_id.strip():
            raise DeviceConfigurationError(
                f"Device {profile_id.strip()} needs a device group ID."
            )

        profile_id = profile_id.strip()
        device_group_id = device_group_id.strip()
        if profile_id in seen_ids:
            raise DeviceConfigurationError(f"Profile ID {profile_id} is duplicated.")
        seen_ids.add(profile_id)

        profiles.append(
            {
                "profile_id": profile_id,
                "device_group_id": device_group_id,
            }
        )

    return profiles


_ACTION_NAME_RE = re.compile(r"^([a-z_]+)\.([a-z0-9_]+)$")
RESERVED_OFF_PRESET_NAME = "off"


def get_group_id(group: Mapping[str, Any]) -> str:
    """Return the normalized group identifier from a group mapping."""
    return str(group.get("deviceId") or group.get("id") or "").strip()


def format_preset_id(device_id: str, preset_name: str) -> str:
    """Format a preset ID as `<deviceId>_<name>`."""
    return f"{device_id}_{preset_name}"


def build_preset_power_map(
    variable_groups: Iterable[Mapping[str, Any]],
) -> dict[str, float]:
    """Return a mapping from `<deviceId>_<preset>` to its positive `max_power_kw`."""
    power_by_id: dict[str, float] = {}
    for group in variable_groups:
        group_id = get_group_id(group)
        if not group_id:
            continue
        for preset in group.get("presets", []):
            if not isinstance(preset, Mapping):
                continue
            preset_name = str(preset.get("name") or "").strip()
            if not preset_name or preset_name == RESERVED_OFF_PRESET_NAME:
                continue
            raw_power = preset.get("max_power_kw")
            if isinstance(raw_power, bool) or not isinstance(raw_power, (int, float)):
                continue
            value = float(raw_power)
            if math.isfinite(value) and value >= 0:
                power_by_id[format_preset_id(group_id, preset_name)] = value
    return power_by_id


def parse_preset_id(
    preset_id: str, variable_groups: Iterable[Mapping[str, Any]]
) -> tuple[str, str] | None:
    """Parse `<deviceId>_<name>` against configured groups, returning `(deviceId, name)` or None."""
    for group in variable_groups:
        group_id = get_group_id(group)
        if not group_id:
            continue
        presets = group.get("presets", [])
        if not isinstance(presets, Iterable) or isinstance(presets, (str, bytes)):
            continue
        for preset in presets:
            if not isinstance(preset, Mapping):
                continue
            preset_name = str(preset.get("name") or "").strip()
            if preset_name and format_preset_id(group_id, preset_name) == preset_id:
                return group_id, preset_name
    return None


def parse_group_profile_id(
    profile_id: str, variable_groups: Iterable[Mapping[str, Any]]
) -> tuple[str, str] | None:
    """Parse a profile ID using configured variable device groups."""
    return parse_preset_id(profile_id, variable_groups)


def get_variable_groups(options: Mapping[str, Any]) -> list[VariableDeviceGroup]:
    """Return configured Variable Device Groups, or an empty list for legacy configs."""
    if "variable_groups" not in options:
        return []
    return validate_variable_groups(options["variable_groups"])


def _validate_device_action(
    item: object, group_id: str, preset_name: str, index: int
) -> DeviceAction:
    if not isinstance(item, dict):
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' action {index + 1} must be an object."
        )
    action_name = item.get("action")
    action_name = action_name.strip() if isinstance(action_name, str) else ""
    if action_name and _ACTION_NAME_RE.match(action_name) is None:
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' action '{action_name}' is not a valid HA action."
        )
    target = item.get("target")
    entity_id = ""
    if isinstance(target, dict):
        raw_entity = target.get("entity_id")
        entity_id = raw_entity.strip() if isinstance(raw_entity, str) else ""
    if entity_id and _ENTITY_ID_RE.match(entity_id) is None:
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' entity_id '{entity_id}' is not a valid entity ID."
        )
    action_obj: DeviceAction = {
        "action": action_name,
        "target": {"entity_id": entity_id},
    }
    raw_data = item.get("data")
    if raw_data is not None:
        if not isinstance(raw_data, dict):
            raise DeviceConfigurationError(
                f"Group '{group_id}' preset '{preset_name}' action '{action_name}' data must be an object."
            )
        action_obj["data"] = dict(raw_data)
    return action_obj


def validate_variable_groups(value: object) -> list[VariableDeviceGroup]:
    """Validate and normalize Variable Device Group definitions per spec."""
    if not isinstance(value, list):
        raise DeviceConfigurationError("Variable device groups must be a list.")

    groups: list[VariableDeviceGroup] = []
    seen_group_ids: set[str] = set()

    for index, item in enumerate(value):
        if not isinstance(item, dict):
            raise DeviceConfigurationError(
                f"Variable device group {index + 1} must be an object."
            )

        raw_device_id = item.get("deviceId")
        if raw_device_id is None:
            raw_device_id = item.get("id")
        if not isinstance(raw_device_id, str) or not raw_device_id.strip():
            raise DeviceConfigurationError(
                f"Variable device group {index + 1} needs a valid deviceId."
            )
        device_id = raw_device_id.strip()
        if device_id in seen_group_ids:
            raise DeviceConfigurationError(
                f"Variable device group deviceId '{device_id}' is duplicated."
            )
        seen_group_ids.add(device_id)

        raw_presets = item.get("presets")
        if not isinstance(raw_presets, list) or len(raw_presets) < 2:
            raise DeviceConfigurationError(
                f"Variable device group '{device_id}' must define presets[0] ('off') and at least one enabled preset."
            )

        presets: list[GroupPreset] = []
        seen_preset_names: set[str] = set()
        for p_index, preset_item in enumerate(raw_presets):
            if not isinstance(preset_item, dict):
                raise DeviceConfigurationError(
                    f"Group '{device_id}' preset {p_index + 1} must be an object."
                )
            raw_name = preset_item.get("name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise DeviceConfigurationError(
                    f"Group '{device_id}' preset {p_index + 1} needs a non-empty name."
                )
            p_name = raw_name.strip()

            if p_index == 0:
                if p_name != RESERVED_OFF_PRESET_NAME:
                    raise DeviceConfigurationError(
                        f"Group '{device_id}' presets[0] must have reserved name '{RESERVED_OFF_PRESET_NAME}'."
                    )
            else:
                if p_name == RESERVED_OFF_PRESET_NAME:
                    raise DeviceConfigurationError(
                        f"Group '{device_id}' cannot use reserved name '{RESERVED_OFF_PRESET_NAME}' for an enabled preset."
                    )

            if p_name in seen_preset_names:
                raise DeviceConfigurationError(
                    f"Group '{device_id}' has duplicate preset name '{p_name}'."
                )
            seen_preset_names.add(p_name)

            raw_actions = preset_item.get("actions")
            if raw_actions is None:
                raw_actions = []
            if not isinstance(raw_actions, list):
                raise DeviceConfigurationError(
                    f"Group '{device_id}' preset '{p_name}' actions must be a list."
                )
            actions = [
                _validate_device_action(act, device_id, p_name, a_index)
                for a_index, act in enumerate(raw_actions)
            ]

            preset_entry: GroupPreset = {
                "name": p_name,
                "actions": actions,
            }
            if p_index > 0:
                raw_power = preset_item.get("max_power_kw", 0)
                if raw_power is None:
                    raw_power = 0
                if isinstance(raw_power, bool) or not isinstance(raw_power, (int, float)):
                    raise DeviceConfigurationError(
                        f"Group '{device_id}' preset '{p_name}' max_power_kw must be a number."
                    )
                power_val = float(raw_power)
                if not math.isfinite(power_val) or power_val < 0:
                    raise DeviceConfigurationError(
                        f"Group '{device_id}' preset '{p_name}' max_power_kw must be finite and non-negative."
                    )
                preset_entry["max_power_kw"] = power_val

            presets.append(preset_entry)

        groups.append(
            {
                "deviceId": device_id,
                "presets": presets,
            }
        )

    return groups


def validate_device_profiles_against_groups(
    profiles: list[DeviceProfile],
    variable_groups: list[VariableDeviceGroup],
) -> None:
    """Validate priority-list references against configured Variable Device Groups.

    - Logs a warning (does not raise) if a `<deviceId>_<name>` reference does not exist.
    - Rejects selecting the reserved `off` preset in priorities.
    """
    if not variable_groups:
        return

    groups_by_id = {group["deviceId"]: group for group in variable_groups}
    for profile in profiles:
        pid = profile["profile_id"]
        parsed = parse_group_profile_id(pid, variable_groups)
        if parsed is None:
            _LOGGER.warning(
                "Priority list references unknown preset '%s'.",
                pid,
            )
            continue
        group_id, preset_name = parsed
        if preset_name == RESERVED_OFF_PRESET_NAME:
            raise DeviceConfigurationError(
                f"Priority list cannot select reserved '{RESERVED_OFF_PRESET_NAME}' preset '{pid}'."
            )
        group = groups_by_id.get(group_id)
        if group is None:
            _LOGGER.warning(
                "Priority list references unknown variable device group '%s' (%s).",
                group_id,
                pid,
            )
            continue
        preset = next(
            (item for item in group["presets"] if item["name"] == preset_name),
            None,
        )
        if preset is None:
            _LOGGER.warning(
                "Priority list references unknown preset '%s' in group '%s' (%s).",
                preset_name,
                group_id,
                pid,
            )
            continue
