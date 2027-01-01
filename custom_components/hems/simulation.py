"""Simulated inputs for the live allocation engine."""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import math
import random
from typing import Any

from .device_config import build_preset_power_map
from .engine import (
    AlgorithmConfig,
    DeviceOverride as DomainDeviceOverride,
    DeviceProfile as DomainDeviceProfile,
    HemsEngine,
    StateInput,
)
from .engine.solar import (
    panel_direct_sun_factor,
    refine_horizon_crossing,
    solar_elevation_degrees,
)


MAX_BATTERY_CHARGING_KW = 4.0
DEFAULT_PV_PEAK_POWER_KW = 10.0
MAX_EXTRA_LOAD_KW = 15.0
WEATHER_PROFILES = ("cloudy", "partly_cloudy", "slightly_cloudy", "clear")


def parse_simulation_datetime(
    test_date: object, test_time_hours: object, time_zone: tzinfo
) -> datetime:
    """Build the selected local simulation timestamp from the date and slider."""
    if not isinstance(test_date, str):
        raise ValueError("Test day must be a date.")
    try:
        parsed_date = date.fromisoformat(test_date)
    except ValueError as err:
        raise ValueError("Test day must use YYYY-MM-DD format.") from err
    if parsed_date.isoformat() != test_date:
        raise ValueError("Test day must use YYYY-MM-DD format.")

    if isinstance(test_time_hours, bool) or not isinstance(
        test_time_hours, (int, float)
    ):
        raise ValueError("Test time must be from 0 to 24 hours.")
    try:
        hours = float(test_time_hours)
    except OverflowError as err:
        raise ValueError("Test time must be from 0 to 24 hours.") from err
    if not math.isfinite(hours) or not 0 <= hours <= 24:
        raise ValueError("Test time must be from 0 to 24 hours.")

    total_minutes = round(hours * 60)
    if total_minutes == 24 * 60:
        parsed_date += timedelta(days=1)
        total_minutes = 0
    test_hour, test_minute = divmod(total_minutes, 60)
    return datetime.combine(
        parsed_date,
        time(hour=test_hour, minute=test_minute),
        tzinfo=time_zone,
    )


def simulate_day(
    profiles: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    variable_groups: Sequence[Mapping[str, Any]] = (),
    overrides: Sequence[Mapping[str, Any]] = (),
    latitude: float,
    longitude: float,
    panel_tilt_degrees: float,
    battery_soc_percent: float | None = None,
    extra_load_kw: float = 0.0,
    test_date: date,
    time_zone: tzinfo,
    weather_profile: str,
) -> dict[str, Any]:
    """Replay one daylight period at one-minute intervals without live state."""
    if weather_profile not in WEATHER_PROFILES:
        raise ValueError(
            f"Weather profile must be one of: {', '.join(WEATHER_PROFILES)}."
        )
    if isinstance(extra_load_kw, bool) or not isinstance(
        extra_load_kw, (int, float)
    ) or not math.isfinite(extra_load_kw) or not 0 <= extra_load_kw <= MAX_EXTRA_LOAD_KW:
        raise ValueError(
            f"Extra load must be from 0 to {MAX_EXTRA_LOAD_KW:g} kW."
        )
    algorithm_config = AlgorithmConfig(**config)
    battery_enabled = algorithm_config.battery_enabled
    if battery_enabled:
        if (
            battery_soc_percent is None
            or isinstance(battery_soc_percent, bool)
            or not isinstance(battery_soc_percent, (int, float))
            or not math.isfinite(battery_soc_percent)
            or not 0 <= battery_soc_percent <= 100
        ):
            raise ValueError("Battery state of charge must be from 0 to 100.")
    elif battery_soc_percent is not None and (
        isinstance(battery_soc_percent, bool)
        or not isinstance(battery_soc_percent, (int, float))
        or not math.isfinite(battery_soc_percent)
        or not 0 <= battery_soc_percent <= 100
    ):
        raise ValueError("Battery state of charge must be from 0 to 100.")
    if time_zone is None:
        raise ValueError("Simulation timezone is required.")
    for value, label, lower, upper in (
        (latitude, "Latitude", -90, 90),
        (longitude, "Longitude", -180, 180),
        (panel_tilt_degrees, "Panel tilt", 0, 90),
    ):
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            or not lower <= value <= upper
        ):
            raise ValueError(
                f"{label} must be a finite value from {lower} to {upper}."
            )

    peak_power_kw = (
        algorithm_config.solar_peak_power_kw or DEFAULT_PV_PEAK_POWER_KW
    )
    battery_capacity_kwh = (
        algorithm_config.battery_capacity_kwh if battery_enabled else None
    )
    preset_power = build_preset_power_map(variable_groups)
    domain_profiles = [
        DomainDeviceProfile(
            profile_id=profile["profile_id"],
            device_group_id=profile["device_group_id"],
            max_power_kw=preset_power.get(profile["profile_id"], 0.0),
        )
        for profile in profiles
    ]
    domain_overrides = [
        DomainDeviceOverride(
            device_group_id=override["device_group_id"],
            enabled=override["enabled"],
            profile_id=override["profile_id"],
            expires_at=(
                datetime.fromisoformat(override["expires_at"])
                if override["expires_at"] is not None
                else None
            ),
        )
        for override in overrides
    ]
    engine = HemsEngine(domain_profiles, domain_overrides, algorithm_config)
    state_of_charge = (
        float(battery_soc_percent)
        if battery_enabled and battery_soc_percent is not None
        else 0.0
    )
    enabled_profile_ids: tuple[str, ...] = ()
    weighted_debit_kw = 0.0
    samples: list[dict[str, Any]] = []
    import_kwh = 0.0
    export_kwh = 0.0
    charging_kwh = 0.0
    discharging_kwh = 0.0
    profile_transitions = 0
    day_start, day_end = _local_day_bounds(test_date, time_zone)
    sunrise, sunset = _solar_cutoffs(
        day_start, day_end, latitude, longitude, time_zone
    )
    cloud_random = random.Random(test_date.toordinal())
    current_time = day_start

    while current_time <= day_end:
        now = current_time.astimezone(time_zone)
        minute_of_day = now.hour * 60 + now.minute
        hour = now.hour
        sun_factor = panel_direct_sun_factor(
            latitude, longitude, panel_tilt_degrees, now
        )
        solar_production_kw = (
            peak_power_kw
            * sun_factor
            * _weather_multiplier(
                weather_profile, minute_of_day, cloud_random.random()
            )
        )
        additional_load_kw = float(extra_load_kw)
        if 7 <= hour < 9:
            additional_load_kw += 1.5
        elif 17 <= hour < 21:
            additional_load_kw += 2.5
        device_load_kw = sum(
            preset_power.get(profile_id, 0.0)
            for profile_id in enabled_profile_ids
        )
        load_kw = device_load_kw + additional_load_kw

        if solar_production_kw >= load_kw:
            surplus_kw = solar_production_kw - load_kw
            if battery_enabled and battery_capacity_kwh is not None:
                remaining_capacity_kw = (
                    (100 - state_of_charge)
                    * battery_capacity_kwh
                    / 100
                    * 60
                )
                battery_charging_kw = min(
                    surplus_kw, MAX_BATTERY_CHARGING_KW, remaining_capacity_kw
                )
            else:
                battery_charging_kw = 0.0
            battery_discharging_kw = 0.0
            export_to_grid_kw = surplus_kw - battery_charging_kw
            import_from_grid_kw = 0.0
        else:
            deficit_kw = load_kw - solar_production_kw
            if battery_enabled and battery_capacity_kwh is not None:
                available_energy_kw = (
                    state_of_charge * battery_capacity_kwh / 100 * 60
                )
                battery_discharging_kw = min(deficit_kw, available_energy_kw)
            else:
                battery_discharging_kw = 0.0
            battery_charging_kw = 0.0
            import_from_grid_kw = deficit_kw - battery_discharging_kw
            export_to_grid_kw = 0.0

        result = engine.calculate(
            StateInput(
                latitude=latitude,
                longitude=longitude,
                panel_tilt_degrees=panel_tilt_degrees,
                export_to_grid_kw=export_to_grid_kw,
                import_from_grid_kw=import_from_grid_kw,
                battery_charging_kw=battery_charging_kw,
                battery_discharging_kw=battery_discharging_kw,
                battery_soc_percent=state_of_charge,
                previous_weighted_debit_kw=weighted_debit_kw,
                enabled_profile_ids=tuple(enabled_profile_ids),
                now=now,
            )
        )
        next_ids = tuple(result.enabled_profile_ids)
        profile_transitions += len(set(enabled_profile_ids) ^ set(next_ids))
        enabled_profile_ids = next_ids
        weighted_debit_kw = result.weighted_debit_kw
        samples.append(
            {
                "time": now.isoformat(),
                "solar_production_kw": round(solar_production_kw, 3),
                "load_consumption_kw": round(load_kw, 3),
                "extra_load_kw": round(additional_load_kw, 3),
                "battery_soc_percent": (
                    round(state_of_charge, 3) if battery_enabled else None
                ),
                "battery_charging_kw": (
                    round(battery_charging_kw, 3) if battery_enabled else None
                ),
                "battery_discharging_kw": (
                    round(battery_discharging_kw, 3) if battery_enabled else None
                ),
                "import_from_grid_kw": round(import_from_grid_kw, 3),
                "export_to_grid_kw": round(export_to_grid_kw, 3),
                "weighted_debit_kw": weighted_debit_kw,
                "enabled_profile_ids": list(enabled_profile_ids),
            }
        )
        import_kwh += import_from_grid_kw / 60
        export_kwh += export_to_grid_kw / 60
        if battery_enabled and battery_capacity_kwh is not None:
            charging_kwh += battery_charging_kw / 60
            discharging_kwh += battery_discharging_kw / 60
            state_of_charge = min(
                100.0,
                max(
                    0.0,
                    state_of_charge
                    + (battery_charging_kw - battery_discharging_kw)
                    / 60
                    / battery_capacity_kwh
                    * 100,
                ),
            )
        current_time += timedelta(minutes=1)

    return {
        "date": test_date.isoformat(),
        "weather_profile": weather_profile,
        "battery_enabled": battery_enabled,
        "samples": samples,
        "summary": {
            "peak_solar_production_kw": round(
                max(sample["solar_production_kw"] for sample in samples), 3
            ),
            "imported_energy_kwh": round(import_kwh, 3),
            "exported_energy_kwh": round(export_kwh, 3),
            "battery_charged_kwh": (
                round(charging_kwh, 3) if battery_enabled else None
            ),
            "battery_discharged_kwh": (
                round(discharging_kwh, 3) if battery_enabled else None
            ),
            "starting_battery_soc_percent": (
                battery_soc_percent if battery_enabled else None
            ),
            "ending_battery_soc_percent": (
                round(state_of_charge, 3) if battery_enabled else None
            ),
            "profile_transitions": profile_transitions,
            "sunrise_time": (
                sunrise.isoformat() if sunrise is not None else None
            ),
            "sunset_cutoff_time": (
                sunset.isoformat() if sunset is not None else None
            ),
        },
    }


def _local_day_bounds(
    test_date: date, time_zone: tzinfo
) -> tuple[datetime, datetime]:
    """Return midnight boundaries in UTC for the selected local date."""
    local_start = datetime.combine(test_date, time.min, tzinfo=time_zone)
    local_end = datetime.combine(
        test_date + timedelta(days=1), time.min, tzinfo=time_zone
    )
    return local_start.astimezone(UTC), local_end.astimezone(UTC)


def _solar_cutoffs(
    day_start: datetime,
    day_end: datetime,
    latitude: float,
    longitude: float,
    time_zone: tzinfo,
) -> tuple[datetime | None, datetime | None]:
    """Find sunrise and sunset by refining horizon crossings for this location."""
    sunrise: datetime | None = None
    sunset: datetime | None = None
    previous_time = day_start
    previous_elevation = solar_elevation_degrees(
        latitude, longitude, previous_time.astimezone(time_zone)
    )

    current_time = min(previous_time + timedelta(minutes=1), day_end)
    while current_time <= day_end:
        current_elevation = solar_elevation_degrees(
            latitude, longitude, current_time.astimezone(time_zone)
        )
        if previous_elevation <= 0 < current_elevation and sunrise is None:
            sunrise = refine_horizon_crossing(
                previous_time,
                current_time,
                latitude,
                longitude,
                time_zone,
                rising=True,
            )
        elif previous_elevation > 0 >= current_elevation and sunset is None:
            sunset = refine_horizon_crossing(
                previous_time,
                current_time,
                latitude,
                longitude,
                time_zone,
                rising=False,
            )
        if current_time == day_end:
            break
        previous_time = current_time
        previous_elevation = current_elevation
        current_time = min(current_time + timedelta(minutes=1), day_end)

    return (
        sunrise.astimezone(time_zone) if sunrise is not None else None,
        sunset.astimezone(time_zone) if sunset is not None else None,
    )


def _weather_multiplier(
    weather_profile: str, minute_of_day: int, cloud_variation: float
) -> float:
    """Return a cloud attenuation factor for a daylight minute."""
    hour = minute_of_day / 60

    def cloud(center: float, width: float, depth: float) -> float:
        return depth * math.exp(-((hour - center) / width) ** 2)

    if weather_profile == "clear":
        multiplier = 1.0
    elif weather_profile == "slightly_cloudy":
        multiplier = 0.92 - cloud(12.0, 0.8, 0.34)
    elif weather_profile == "partly_cloudy":
        if hour < 10.5:
            multiplier = 1.0
        elif hour < 13.5:
            multiplier = 0.08 + 0.92 * cloud_variation
        elif hour < 15:
            multiplier = 0.5 + 0.3 * cloud_variation
        else:
            multiplier = 0.8
    elif weather_profile == "cloudy":
        multiplier = 0.05 + 0.55 * cloud_variation**2
    else:
        raise ValueError(f"Unsupported weather profile: {weather_profile}.")
    return max(0.08, min(1.0, multiplier))


