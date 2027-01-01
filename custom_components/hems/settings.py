"""Persisted integration settings and validation."""

from __future__ import annotations

from dataclasses import asdict, fields
from datetime import datetime, tzinfo
import math
from collections.abc import Mapping
from pathlib import Path
import re
from typing import Any
from zoneinfo import TZPATH

from .engine import AlgorithmConfig



GRID_POWER_SENSOR_KEYS = (
    "import_from_grid_power",
    "export_to_grid_power",
)
BATTERY_POWER_SENSOR_KEYS = (
    "battery_charging_power",
    "battery_discharging_power",
)
BATTERY_SENSOR_KEYS = BATTERY_POWER_SENSOR_KEYS + ("state_of_charge",)
POWER_SENSOR_KEYS = GRID_POWER_SENSOR_KEYS + BATTERY_POWER_SENSOR_KEYS
OPTIONAL_POWER_SENSOR_KEYS = ("solar_production_power",)
ALL_POWER_SENSOR_KEYS = POWER_SENSOR_KEYS + OPTIONAL_POWER_SENSOR_KEYS
POWER_UNIT_SCALES = {
    "W": 0.001,
    "kW": 1.0,
}
AUTO_POWER_UNIT = "auto"
VALID_POWER_UNITS = (AUTO_POWER_UNIT, "W", "kW")
DEFAULT_POWER_UNIT = AUTO_POWER_UNIT
DEFAULT_POWER_UNITS = {key: DEFAULT_POWER_UNIT for key in ALL_POWER_SENSOR_KEYS}
_DETECTED_POWER_UNIT_SCALES = {
    "mW": 0.000001,
    "W": 0.001,
    "w": 0.001,
    "kW": 1.0,
    "kw": 1.0,
    "KW": 1.0,
    "MW": 1000.0,
}


def detect_power_scale(unit_of_measurement: object) -> float | None:
    """Return the multiplier to convert a sensor unit to kW, if recognized."""
    if not isinstance(unit_of_measurement, str):
        return None
    return _DETECTED_POWER_UNIT_SCALES.get(unit_of_measurement.strip())


def detect_soc_scale(
    unit_of_measurement: object, value: float | None = None
) -> float | None:
    """Return the multiplier to convert a battery SoC reading to percent (0-100)."""
    if isinstance(unit_of_measurement, str) and unit_of_measurement.strip() == "%":
        return 1.0
    if value is None:
        return None
    if 0 < value <= 1.0:
        return 100.0
    return 1.0

DEFAULT_SENSOR_ENTITIES: dict[str, str | None] = {
    "import_from_grid_power": None,
    "export_to_grid_power": None,
    "battery_charging_power": None,
    "battery_discharging_power": None,
    "state_of_charge": None,
    "solar_production_power": None,
}
REQUIRED_SENSOR_ENTITIES = GRID_POWER_SENSOR_KEYS

DEFAULT_SENSOR_UNAVAILABLE_TIMEOUT_SECONDS = 300.0

DEFAULT_SETTINGS = {
    "enabled": True,
    "power_units": DEFAULT_POWER_UNITS,
    "sensor_unavailable_timeout_seconds": DEFAULT_SENSOR_UNAVAILABLE_TIMEOUT_SECONDS,
    "panel_tilt_degrees": 32.0,
    "sensor_entities": DEFAULT_SENSOR_ENTITIES,
    "algorithm": asdict(AlgorithmConfig()),
}


class SettingsConfigurationError(ValueError):
    """Raised when persisted or dashboard settings are invalid."""


def default_settings() -> dict[str, Any]:
    """Return a fresh copy of the active default settings."""
    return {
        **DEFAULT_SETTINGS,
        "power_units": DEFAULT_POWER_UNITS.copy(),
        "sensor_entities": DEFAULT_SENSOR_ENTITIES.copy(),
        "algorithm": asdict(AlgorithmConfig()),
    }


def get_settings(options: Mapping[str, Any]) -> dict[str, Any]:
    """Load saved settings, filling newly introduced fields with defaults."""
    value = options.get("settings")
    if value is None:
        return validate_settings(default_settings())
    return validate_settings(value, partial=True)


def options_with_settings(
    options: Mapping[str, Any], value: object
) -> dict[str, Any]:
    """Replace settings while preserving unrelated config-entry options."""
    if not isinstance(value, Mapping):
        return {**options, "settings": validate_settings(value)}

    current_settings = get_settings(options)
    merged_settings = current_settings.copy()
    for key, setting in value.items():
        if key in ("sensor_entities", "algorithm", "power_units") and isinstance(
            setting, Mapping
        ):
            merged_settings[key] = {**current_settings[key], **setting}
        else:
            merged_settings[key] = setting
    return {**options, "settings": validate_settings(merged_settings)}


def resolve_coordinates(
    home_latitude: float | None,
    home_longitude: float | None,
    time_zone: tzinfo,
    time_zone_id: str,
) -> tuple[float, float, bool]:
    """Resolve HA coordinates or fall back to a coarse timezone estimate.

    Returns ``(latitude, longitude, used_default)`` where ``used_default`` is
    ``True`` when Home Assistant coordinates are not set and default coordinates
    based on the time zone are used.
    """
    if (
        home_latitude is not None
        and home_longitude is not None
        and not isinstance(home_latitude, bool)
        and not isinstance(home_longitude, bool)
        and math.isfinite(home_latitude)
        and math.isfinite(home_longitude)
        and -90 <= home_latitude <= 90
        and -180 <= home_longitude <= 180
        and (home_latitude != 0 or home_longitude != 0)
    ):
        return float(home_latitude), float(home_longitude), False

    if coordinates := _timezone_representative_coordinates(time_zone_id):
        return coordinates[0], coordinates[1], True

    offsets = [
        datetime(datetime.now().year, month, 15, tzinfo=time_zone).utcoffset()
        for month in (1, 7)
    ]
    standard_offset = min(
        (offset for offset in offsets if offset is not None),
        key=lambda offset: offset.total_seconds(),
        default=None,
    )
    if standard_offset is None:
        raise SettingsConfigurationError("Cannot estimate coordinates from timezone.")
    longitude = standard_offset.total_seconds() / 240
    return 0.0, (longitude + 180) % 360 - 180, True


def _timezone_representative_coordinates(
    time_zone_id: str,
) -> tuple[float, float] | None:
    for zoneinfo_path in TZPATH:
        for table_name in ("zone.tab", "zone1970.tab"):
            table_path = Path(zoneinfo_path) / table_name
            if not table_path.is_file():
                continue
            for line in table_path.read_text(encoding="utf-8").splitlines():
                if not line or line.startswith("#"):
                    continue
                fields = line.split("\t")
                if len(fields) >= 3 and time_zone_id in fields[2].split():
                    return _parse_timezone_coordinates(fields[1])
    return None


def _parse_timezone_coordinates(value: str) -> tuple[float, float] | None:
    longitude_start = max(value.find("+", 1), value.find("-", 1))
    if longitude_start < 0:
        return None
    latitude = _parse_coordinate_part(value[:longitude_start], 2, 90)
    longitude = _parse_coordinate_part(value[longitude_start:], 3, 180)
    if latitude is None or longitude is None:
        return None
    return latitude, longitude


def _parse_coordinate_part(
    value: str, degree_digits: int, maximum: int
) -> float | None:
    match = re.fullmatch(r"([+-])(\d+)", value)
    if match is None:
        return None
    digits = match.group(2)
    if len(digits) not in (degree_digits + 2, degree_digits + 4):
        return None
    degrees = int(digits[:degree_digits])
    minutes = int(digits[degree_digits : degree_digits + 2])
    seconds = (
        int(digits[degree_digits + 2 :])
        if len(digits) == degree_digits + 4
        else 0
    )
    if (
        degrees > maximum
        or minutes >= 60
        or seconds >= 60
        or (degrees == maximum and (minutes or seconds))
    ):
        return None
    coordinate = degrees + minutes / 60 + seconds / 3600
    return coordinate if match.group(1) == "+" else -coordinate


def validate_settings(value: object, *, partial: bool = False) -> dict[str, Any]:
    """Validate and normalize dashboard settings."""
    if not isinstance(value, Mapping):
        raise SettingsConfigurationError("Settings must be an object.")

    defaults = default_settings()
    sensor_entities = value.get("sensor_entities", defaults["sensor_entities"])
    algorithm = value.get("algorithm", defaults["algorithm"])
    if not isinstance(sensor_entities, Mapping):
        raise SettingsConfigurationError("Sensor entities must be an object.")
    if not isinstance(algorithm, Mapping):
        raise SettingsConfigurationError("Algorithm settings must be an object.")

    normalized_algorithm = defaults["algorithm"].copy()
    valid_algorithm_keys = set(normalized_algorithm)
    optional_algorithm_keys = {"solar_peak_power_kw", "battery_capacity_kwh"}
    missing_algorithm_fields = {
        item.name for item in fields(AlgorithmConfig)
    } - set(algorithm)
    if not partial and missing_algorithm_fields:
        raise SettingsConfigurationError("Settings are missing required fields.")

    for key, number in algorithm.items():
        if key not in valid_algorithm_keys:
            if partial:
                continue
            raise SettingsConfigurationError(f"Unknown algorithm setting: {key}.")
        if key == "battery_enabled":
            if not isinstance(number, bool):
                raise SettingsConfigurationError(
                    "Algorithm setting battery_enabled must be a boolean."
                )
            normalized_algorithm[key] = number
            continue
        if key == "debit_strategy":
            if number not in ("weighted", "pid"):
                raise SettingsConfigurationError(
                    "Debit strategy must be 'weighted' or 'pid'."
                )
            normalized_algorithm[key] = number
            continue
        if number is None and key in optional_algorithm_keys:
            normalized_algorithm[key] = None
            continue
        normalized_algorithm[key] = _finite_number(number, f"Algorithm setting {key}")

    battery_enabled = normalized_algorithm["battery_enabled"]
    if battery_enabled and normalized_algorithm["battery_capacity_kwh"] is None:
        raise SettingsConfigurationError(
            "Battery capacity is required when battery is enabled."
        )

    required_sensor_entities = (
        GRID_POWER_SENSOR_KEYS + BATTERY_SENSOR_KEYS
        if battery_enabled
        else GRID_POWER_SENSOR_KEYS
    )
    missing_sensor_fields = set(required_sensor_entities) - set(sensor_entities)
    if not partial and missing_sensor_fields:
        raise SettingsConfigurationError("Settings are missing required fields.")

    normalized_entities = defaults["sensor_entities"].copy()
    for key, entity_id in sensor_entities.items():
        if key not in normalized_entities:
            if partial:
                continue
            raise SettingsConfigurationError(f"Unknown sensor entity setting: {key}.")
        if key in OPTIONAL_POWER_SENSOR_KEYS:
            if entity_id is None or (isinstance(entity_id, str) and not entity_id.strip()):
                normalized_entities[key] = None
                continue
            if not isinstance(entity_id, str):
                raise SettingsConfigurationError(
                    f"Sensor entity {key} must be an entity ID or null."
                )
            normalized_entities[key] = entity_id.strip()
            continue
        if key in BATTERY_SENSOR_KEYS:
            if battery_enabled:
                if (
                    entity_id is None
                    or not isinstance(entity_id, str)
                    or not entity_id.strip()
                ):
                    raise SettingsConfigurationError(
                        f"Sensor entity {key} is required when battery is enabled."
                    )
                normalized_entities[key] = entity_id.strip()
                continue
            if entity_id is None or (isinstance(entity_id, str) and not entity_id.strip()):
                normalized_entities[key] = None
                continue
            if not isinstance(entity_id, str):
                raise SettingsConfigurationError(
                    f"Sensor entity {key} must be an entity ID or null."
                )
            normalized_entities[key] = entity_id.strip()
            continue
        if entity_id is None:
            normalized_entities[key] = None
            continue
        if not isinstance(entity_id, str) or not entity_id.strip():
            raise SettingsConfigurationError(
                f"Sensor entity {key} must be a non-empty entity ID."
            )
        normalized_entities[key] = entity_id.strip()

    if battery_enabled:
        for key in BATTERY_SENSOR_KEYS:
            if not normalized_entities.get(key):
                raise SettingsConfigurationError(
                    f"Sensor entity {key} is required when battery is enabled."
                )

    if "power_units" in value:
        power_units = value["power_units"]
    elif partial:
        power_units = {key: DEFAULT_POWER_UNIT for key in ALL_POWER_SENSOR_KEYS}
    else:
        raise SettingsConfigurationError("Settings are missing required fields.")

    if not isinstance(power_units, Mapping):
        raise SettingsConfigurationError("Power units must be an object.")

    required_power_units = (
        POWER_SENSOR_KEYS if battery_enabled else GRID_POWER_SENSOR_KEYS
    )
    missing_power_unit_fields = set(required_power_units) - set(power_units)
    if not partial and missing_power_unit_fields:
        raise SettingsConfigurationError("Settings are missing required fields.")

    normalized_power_units = {key: DEFAULT_POWER_UNIT for key in ALL_POWER_SENSOR_KEYS}
    for key, unit in power_units.items():
        if key not in normalized_power_units:
            if partial:
                continue
            raise SettingsConfigurationError(f"Unknown power unit setting: {key}.")
        if unit not in VALID_POWER_UNITS:
            raise SettingsConfigurationError(
                f"Power unit for {key} must be 'auto', 'W', or 'kW'."
            )
        normalized_power_units[key] = unit

    sensor_unavailable_timeout_seconds = _finite_number(
        value.get(
            "sensor_unavailable_timeout_seconds",
            defaults["sensor_unavailable_timeout_seconds"],
        ),
        "Sensor unavailable timeout",
    )
    if sensor_unavailable_timeout_seconds < 0:
        raise SettingsConfigurationError(
            "Sensor unavailable timeout must be zero or greater."
        )

    enabled = value.get("enabled", defaults["enabled"])
    if not isinstance(enabled, bool):
        raise SettingsConfigurationError("Enabled must be a boolean.")

    panel_tilt = _finite_number(
        value.get("panel_tilt_degrees", defaults["panel_tilt_degrees"]),
        "Panel tilt",
    )
    if not 0 <= panel_tilt <= 90:
        raise SettingsConfigurationError("Panel tilt must be between 0 and 90 degrees.")

    try:
        AlgorithmConfig(**normalized_algorithm)
    except (TypeError, ValueError) as err:
        raise SettingsConfigurationError(str(err)) from err

    return {
        "enabled": enabled,
        "power_units": normalized_power_units,
        "sensor_unavailable_timeout_seconds": sensor_unavailable_timeout_seconds,
        "panel_tilt_degrees": panel_tilt,
        "sensor_entities": normalized_entities,
        "algorithm": normalized_algorithm,
    }


def _finite_number(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise SettingsConfigurationError(f"{label} must be a number.")
    try:
        normalized = float(value)
    except OverflowError as err:
        raise SettingsConfigurationError(f"{label} must be finite.") from err
    if not math.isfinite(normalized):
        raise SettingsConfigurationError(f"{label} must be finite.")
    return normalized
