"""Validation and defaults for managed consumer profiles."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, NotRequired, TypedDict

SUPPORTED_ENTITY_DOMAINS: tuple[str, ...] = (
    "switch",
    "input_boolean",
    "automation",
    "input_select",
    "input_number",
    "climate",
)

_ENTITY_ID_RE = re.compile(r"^([a-z_]+)\.([a-z0-9_]+)$")


class DeviceProfile(TypedDict):
    """A configurable consumer power profile."""

    profile_id: str
    device_group_id: str
    max_power_kw: float
    entity_id: NotRequired[str | None]
    mode_value: NotRequired[str | int | float | None]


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

        profiles.append(
            {
                "profile_id": profile_id,
                "device_group_id": device_group_id,
                "max_power_kw": normalized_power,
                "entity_id": entity_id,
                "mode_value": mode_value,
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
