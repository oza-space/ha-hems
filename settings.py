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



POWER_SENSOR_KEYS = (
    "import_from_grid_power",
    "export_to_grid_power",
    "battery_charging_power",
    "battery_discharging_power",
)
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

DEFAULT_SENSOR_ENTITIES = {
    "import_from_grid_power": "sensor.tpj2bm207x_import_from_grid_power",
    "export_to_grid_power": "sensor.tpj2bm207x_export_to_grid_power",
    "battery_charging_power": "sensor.tpj2bm207x_battery_charging_power",
    "battery_discharging_power": "sensor.tpj2bm207x_battery_discharging_power",
    "state_of_charge": "sensor.tpj2bm207x_state_of_charge",
    "solar_production_power": None,
}
REQUIRED_SENSOR_ENTITIES = tuple(
    key for key in DEFAULT_SENSOR_ENTITIES if key not in OPTIONAL_POWER_SENSOR_KEYS
)

DEFAULT_SENSOR_UNAVAILABLE_TIMEOUT_SECONDS = 300.0

DEFAULT_SETTINGS = {
    "enabled": True,
    "power_units": DEFAULT_POWER_UNITS,
    "state_of_charge_scale": 1.0,
    "override_duration_hours": 0.5,
    "sensor_unavailable_timeout_seconds": DEFAULT_SENSOR_UNAVAILABLE_TIMEOUT_SECONDS,
    "dry_run_mode": False,
    "latitude": None,
    "longitude": None,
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
    settings: Mapping[str, Any],
    home_latitude: float | None,
    home_longitude: float | None,
    time_zone: tzinfo,
    time_zone_id: str,
) -> tuple[float, float]:
    """Resolve explicit coordinates, HA location, or a coarse timezone estimate."""
    latitude = settings["latitude"]
    longitude = settings["longitude"]
    if latitude is not None and longitude is not None:
        return latitude, longitude

    if (
        home_latitude is not None
        and home_longitude is not None
        and -90 <= home_latitude <= 90
        and -180 <= home_longitude <= 180
        and (home_latitude != 0 or home_longitude != 0)
    ):
        return home_latitude, home_longitude

    if coordinates := _timezone_representative_coordinates(time_zone_id):
        return coordinates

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
    return 0.0, (longitude + 180) % 360 - 180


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

    missing_sensor_fields = set(REQUIRED_SENSOR_ENTITIES) - set(sensor_entities)
    missing_algorithm_fields = {
        item.name for item in fields(AlgorithmConfig)
    } - set(algorithm)
    if not partial and (missing_sensor_fields or missing_algorithm_fields):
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
        if not isinstance(entity_id, str) or not entity_id.strip():
            raise SettingsConfigurationError(
                f"Sensor entity {key} must be a non-empty entity ID."
            )
        normalized_entities[key] = entity_id.strip()

    normalized_algorithm = defaults["algorithm"].copy()
    valid_algorithm_keys = set(normalized_algorithm)
    optional_algorithm_keys = {"solar_peak_power_kw", "battery_capacity_kwh"}
    for key, number in algorithm.items():
        if key not in valid_algorithm_keys:
            if partial:
                continue
            raise SettingsConfigurationError(f"Unknown algorithm setting: {key}.")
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
        normalized_number = _finite_number(number, f"Algorithm setting {key}")
        if key == "debit_precision_digits":
            if not normalized_number.is_integer():
                raise SettingsConfigurationError(
                    "Debit precision must be a whole number from 0 to 12."
                )
            normalized_algorithm[key] = int(normalized_number)
        else:
            normalized_algorithm[key] = normalized_number

    if "power_units" in value:
        power_units = value["power_units"]
    elif partial:
        power_units = {key: DEFAULT_POWER_UNIT for key in ALL_POWER_SENSOR_KEYS}
    else:
        raise SettingsConfigurationError("Settings are missing required fields.")

    if not isinstance(power_units, Mapping):
        raise SettingsConfigurationError("Power units must be an object.")

    missing_power_unit_fields = set(POWER_SENSOR_KEYS) - set(power_units)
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

    state_of_charge_scale = _finite_number(
        value.get(
            "state_of_charge_scale", defaults["state_of_charge_scale"]
        ),
        "State-of-charge scale",
    )
    if state_of_charge_scale <= 0:
        raise SettingsConfigurationError(
            "State-of-charge scale must be greater than zero."
        )

    override_duration = _finite_number(
        value.get(
            "override_duration_hours", defaults["override_duration_hours"]
        ),
        "Override duration",
    )
    if override_duration <= 0:
        raise SettingsConfigurationError(
            "Override duration must be greater than zero."
        )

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

    dry_run_mode = value.get("dry_run_mode", defaults["dry_run_mode"])
    if not isinstance(dry_run_mode, bool):
        raise SettingsConfigurationError("Dry-run mode must be a boolean.")

    panel_tilt = _finite_number(
        value.get("panel_tilt_degrees", defaults["panel_tilt_degrees"]),
        "Panel tilt",
    )
    if not 0 <= panel_tilt <= 90:
        raise SettingsConfigurationError("Panel tilt must be between 0 and 90 degrees.")

    latitude = _optional_coordinate(
        value.get("latitude", defaults["latitude"]), "Latitude", -90, 90
    )
    longitude = _optional_coordinate(
        value.get("longitude", defaults["longitude"]), "Longitude", -180, 180
    )
    if (latitude is None) != (longitude is None):
        raise SettingsConfigurationError(
            "Latitude and longitude must both be set or both be blank."
        )

    try:
        AlgorithmConfig(**normalized_algorithm)
    except (TypeError, ValueError) as err:
        raise SettingsConfigurationError(str(err)) from err

    return {
        "enabled": enabled,
        "power_units": normalized_power_units,
        "state_of_charge_scale": state_of_charge_scale,
        "override_duration_hours": override_duration,
        "sensor_unavailable_timeout_seconds": sensor_unavailable_timeout_seconds,
        "dry_run_mode": dry_run_mode,
        "latitude": latitude,
        "longitude": longitude,
        "panel_tilt_degrees": panel_tilt,
        "sensor_entities": normalized_entities,
        "algorithm": normalized_algorithm,
    }


def _optional_coordinate(
    value: object, label: str, minimum: float, maximum: float
) -> float | None:
    if value is None or value == "":
        return None
    coordinate = _finite_number(value, label)
    if not minimum <= coordinate <= maximum:
        raise SettingsConfigurationError(
            f"{label} must be between {minimum} and {maximum}."
        )
    return coordinate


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
