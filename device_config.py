"""Validation and defaults for managed consumer profiles."""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict

_LOGGER = logging.getLogger(__name__)

SUPPORTED_ENTITY_DOMAINS: tuple[str, ...] = (
    "switch",
    "input_boolean",
    "automation",
    "input_select",
    "input_number",
    "climate",
)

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
    """A configurable consumer power profile."""

    profile_id: str
    device_group_id: str
    max_power_kw: float
    entity_id: NotRequired[str | None]
    mode_value: NotRequired[str | int | float | None]
    enabled: NotRequired[bool]


class ConsumerConfig(TypedDict):
    """Profile shape consumed by the allocation algorithm."""

    deviceId: str
    MaxPowerKw: float


class DeviceOverride(TypedDict):
    """A time-limited manual override for a device group."""

    device_group_id: str
    enabled: bool
    profile_id: str | None
    expires_at: str


_DEFAULT_DEVICE_PROFILES: tuple[DeviceProfile, ...] = (
    {"profile_id": "car1", "device_group_id": "car", "max_power_kw": 1.4},
    {"profile_id": "car2", "device_group_id": "car", "max_power_kw": 1.62},
    {"profile_id": "car3", "device_group_id": "car", "max_power_kw": 1.86},
    {"profile_id": "car4", "device_group_id": "car", "max_power_kw": 2.09},
    {"profile_id": "car5", "device_group_id": "car", "max_power_kw": 2.3},
    {"profile_id": "boiler", "device_group_id": "boiler", "max_power_kw": 2.2},
    {"profile_id": "heatingPump", "device_group_id": "heatingPump", "max_power_kw": 1.5},
    {"profile_id": "car6", "device_group_id": "car", "max_power_kw": 2.53},
    {"profile_id": "waterPureficator", "device_group_id": "waterPureficator", "max_power_kw": 1.1},
    {"profile_id": "heatingFloorMasterBathroom", "device_group_id": "heatingFloorMasterBathroom", "max_power_kw": 0.35},
    {"profile_id": "heatingFloorGuestBathroom", "device_group_id": "heatingFloorGuestBathroom", "max_power_kw": 0.15},
    {"profile_id": "car12", "device_group_id": "car", "max_power_kw": 4.2},
    {"profile_id": "car13", "device_group_id": "car", "max_power_kw": 4.9},
    {"profile_id": "car14", "device_group_id": "car", "max_power_kw": 5.59},
    {"profile_id": "car15", "device_group_id": "car", "max_power_kw": 6.27},
    {"profile_id": "car16", "device_group_id": "car", "max_power_kw": 6.97},
    {"profile_id": "car17", "device_group_id": "car", "max_power_kw": 7.66},
    {"profile_id": "car18", "device_group_id": "car", "max_power_kw": 8.34},
    {"profile_id": "car19", "device_group_id": "car", "max_power_kw": 9.05},
)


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


def options_with_device_profiles(
    options: Mapping[str, Any], value: object
) -> dict[str, Any]:
    """Replace profiles while retaining unrelated config-entry options."""
    profiles = validate_device_profiles(value)
    updated_options = {**options, "devices": profiles}
    if "device_overrides" in options:
        profile_groups = {
            profile["profile_id"]: profile["device_group_id"] for profile in profiles
        }
        group_ids = {profile["device_group_id"] for profile in profiles}
        updated_options["device_overrides"] = [
            override
            for override in validate_device_overrides(
                options["device_overrides"], get_device_profiles(options)
            )
            if override["device_group_id"] in group_ids
            and (
                not override["enabled"]
                or profile_groups.get(override["profile_id"])
                == override["device_group_id"]
            )
        ]
    return updated_options


def get_device_overrides(
    options: Mapping[str, Any], profiles: list[DeviceProfile]
) -> list[DeviceOverride]:
    """Return saved time-limited overrides after validating their shape."""
    if "device_overrides" not in options:
        return []
    return validate_device_overrides(options["device_overrides"], profiles)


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
) -> dict[str, Any]:
    """Set a timed group override while retaining other config-entry options."""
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

    overrides = get_device_overrides(options, profiles)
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
        max_power_kw = item.get("max_power_kw")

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

        if isinstance(max_power_kw, bool) or not isinstance(
            max_power_kw, (int, float)
        ):
            raise DeviceConfigurationError(
                f"Device {profile_id} maximum power must be a number greater than zero."
            )
        try:
            normalized_power = float(max_power_kw)
        except OverflowError as err:
            raise DeviceConfigurationError(
                f"Device {profile_id} maximum power must be finite."
            ) from err
        if not math.isfinite(normalized_power) or normalized_power <= 0:
            raise DeviceConfigurationError(
                f"Device {profile_id} maximum power must be a number greater than zero."
            )

        entity_id = item.get("entity_id")
        if entity_id is not None:
            if not isinstance(entity_id, str):
                raise DeviceConfigurationError(
                    f"Device {profile_id} entity_id must be a string or null."
                )
            entity_id = entity_id.strip()
            if not entity_id:
                entity_id = None
            else:
                match = _ENTITY_ID_RE.match(entity_id)
                if match is None:
                    raise DeviceConfigurationError(
                        f"Device {profile_id} entity_id '{entity_id}' is not a valid entity ID."
                    )
                domain = match.group(1)
                if domain not in SUPPORTED_ENTITY_DOMAINS:
                    raise DeviceConfigurationError(
                        f"Device {profile_id} domain '{domain}' is not supported. "
                        f"Supported domains: {', '.join(SUPPORTED_ENTITY_DOMAINS)}."
                    )

        mode_value = item.get("mode_value")
        if isinstance(mode_value, str):
            mode_value = mode_value.strip()
            if not mode_value:
                mode_value = None
        if mode_value is not None and isinstance(mode_value, bool):
            raise DeviceConfigurationError(
                f"Device {profile_id} mode_value must be a string or number."
            )
        if entity_id is not None:
            domain = entity_id.split(".", 1)[0]
            if domain == "input_number":
                if mode_value is None:
                    raise DeviceConfigurationError(
                        f"Device {profile_id} bound to input_number requires a numeric mode_value."
                    )
                try:
                    numeric_mode = float(mode_value)
                except (TypeError, ValueError) as err:
                    raise DeviceConfigurationError(
                        f"Device {profile_id} mode_value for input_number must be numeric."
                    ) from err
                if not math.isfinite(numeric_mode):
                    raise DeviceConfigurationError(
                        f"Device {profile_id} mode_value must be finite."
                    )
                mode_value = numeric_mode
            elif domain == "input_select":
                if mode_value is None or not isinstance(mode_value, str) or not mode_value:
                    raise DeviceConfigurationError(
                        f"Device {profile_id} bound to input_select requires a non-empty option mode_value."
                    )

        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise DeviceConfigurationError(
                f"Device {profile_id} enabled must be a boolean."
            )

        profiles.append(
            {
                "profile_id": profile_id,
                "device_group_id": device_group_id,
                "max_power_kw": normalized_power,
                "entity_id": entity_id,
                "mode_value": mode_value,
                "enabled": enabled,
            }
        )

    return profiles


def match_unbound_profiles(
    profiles: list[DeviceProfile],
    existing_entity_ids: Iterable[str],
) -> tuple[list[DeviceProfile], bool]:
    """Best-effort migration matching for unbound profiles.

    Never overwrites an explicitly configured entity_id. If a match is ambiguous
    or missing, leaves entity_id as None.
    """
    candidates_by_object_id: dict[str, list[str]] = {}
    for eid in existing_entity_ids:
        match = _ENTITY_ID_RE.match(eid)
        if match and match.group(1) in SUPPORTED_ENTITY_DOMAINS:
            obj_id = match.group(2)
            candidates_by_object_id.setdefault(obj_id, []).append(eid)

    updated = False
    result: list[DeviceProfile] = []
    for profile in profiles:
        if profile.get("entity_id"):
            result.append(profile)
            continue

        pid_key = profile["profile_id"].lower()
        group_key = profile["device_group_id"].lower()

        matches = candidates_by_object_id.get(pid_key, [])
        if not matches and group_key != pid_key:
            matches = candidates_by_object_id.get(group_key, [])

        if len(matches) == 1:
            result.append({**profile, "entity_id": matches[0]})
            updated = True
        else:
            result.append(profile)

    return result, updated


def profiles_to_consumer_config(
    profiles: list[DeviceProfile],
) -> dict[str, ConsumerConfig]:
    """Convert saved UI profiles to the shape used by the allocation algorithm."""
    return {
        profile["profile_id"]: {
            "deviceId": profile["device_group_id"],
            "MaxPowerKw": profile["max_power_kw"],
        }
        for profile in profiles
    }


_ACTION_NAME_RE = re.compile(r"^([a-z_]+)\.([a-z0-9_]+)$")
RESERVED_OFF_PRESET_NAME = "off"


def format_preset_id(device_id: str, preset_name: str) -> str:
    """Format a preset ID as `<deviceId>_<name>`."""
    return f"{device_id}_{preset_name}"


def parse_preset_id(
    preset_id: str, variable_groups: Iterable[Mapping[str, Any]]
) -> tuple[str, str] | None:
    """Parse `<deviceId>_<name>` against configured groups, returning `(deviceId, name)` or None."""
    for group in variable_groups:
        group_id = str(group.get("deviceId") or group.get("id") or "").strip()
        if not group_id:
            continue
        prefix = f"{group_id}_"
        if preset_id.startswith(prefix):
            preset_name = preset_id[len(prefix):]
            if preset_name:
                return group_id, preset_name
    return None


def format_composite_device_id(group_id: str, preset_name: str) -> str:
    """Format a composite priority-list identifier `<deviceId>_<preset_name>`."""
    return format_preset_id(group_id, preset_name)


def parse_composite_device_id(device_id: str) -> tuple[str, str] | None:
    """Parse legacy `<group_id>:<preset_name>` into `(group_id, preset_name)`, or None."""
    if ":" not in device_id:
        return None
    group_id, preset_name = device_id.split(":", 1)
    group_id = group_id.strip()
    preset_name = preset_name.strip()
    if not group_id or not preset_name:
        return None
    return group_id, preset_name


def get_variable_groups(options: Mapping[str, Any]) -> list[VariableDeviceGroup]:
    """Return configured Variable Device Groups, or an empty list for legacy configs."""
    if "variable_groups" not in options:
        return []
    return validate_variable_groups(options["variable_groups"])


def options_with_variable_groups(
    options: Mapping[str, Any], value: object
) -> dict[str, Any]:
    """Replace variable_groups while retaining unrelated config-entry options."""
    groups = validate_variable_groups(value)
    return {**options, "variable_groups": groups}


def _validate_device_action(
    item: object, group_id: str, preset_name: str, index: int
) -> DeviceAction:
    if not isinstance(item, dict):
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' action {index + 1} must be an object."
        )
    action_name = item.get("action")
    if not isinstance(action_name, str) or not action_name.strip():
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' action {index + 1} needs an action name."
        )
    action_name = action_name.strip()
    if _ACTION_NAME_RE.match(action_name) is None:
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' action '{action_name}' is not a valid HA action."
        )
    target = item.get("target")
    if not isinstance(target, dict):
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' action '{action_name}' needs a target object."
        )
    entity_id = target.get("entity_id")
    if not isinstance(entity_id, str) or not entity_id.strip():
        raise DeviceConfigurationError(
            f"Group '{group_id}' preset '{preset_name}' action '{action_name}' needs target.entity_id."
        )
    entity_id = entity_id.strip()
    if _ENTITY_ID_RE.match(entity_id) is None:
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
            if not isinstance(raw_actions, list) or not raw_actions:
                raise DeviceConfigurationError(
                    f"Group '{device_id}' preset '{p_name}' must have a non-empty actions list."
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
        parsed = parse_preset_id(pid, variable_groups)
        if parsed is None:
            parsed = parse_composite_device_id(pid)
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
