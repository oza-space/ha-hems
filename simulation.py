"""Simulated inputs for the live allocation engine."""

from collections.abc import Mapping, Sequence
from datetime import UTC, date, datetime, time, timedelta, tzinfo
import math
import random
from typing import Any

from .api import API, SolInputData
from .engine import AlgorithmConfig
from .engine.solar import (
    panel_direct_sun_factor,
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


def simulate_scenario(
    profiles: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    overrides: Sequence[Mapping[str, Any]] = (),
    previous_enabled_profile_ids: Sequence[str] = (),
    previous_weighted_debit_kw: float = 0.0,
    latitude: float,
    longitude: float,
    panel_tilt_degrees: float,
    solar_production_kw: float,
    extra_load_kw: float,
    battery_soc_percent: float,
    now: datetime,
) -> dict[str, Any]:
    """Calculate one allocation step without live Home Assistant state."""
    algorithm_config = AlgorithmConfig(**config)
    profile_by_id = {profile["profile_id"]: profile for profile in profiles}
    if isinstance(previous_enabled_profile_ids, (str, bytes)) or not isinstance(
        previous_enabled_profile_ids, Sequence
    ):
        raise ValueError("Enabled profile IDs must be a list.")
    if any(
        not isinstance(profile_id, str) or profile_id not in profile_by_id
        for profile_id in previous_enabled_profile_ids
    ):
        raise ValueError("Enabled profile IDs must refer to configured profiles.")
    normalized_profile_ids: list[str] = []
    enabled_groups: set[str] = set()
    for profile_id in previous_enabled_profile_ids:
        device_group_id = profile_by_id[profile_id]["device_group_id"]
        if device_group_id in enabled_groups:
            continue
        enabled_groups.add(device_group_id)
        normalized_profile_ids.append(profile_id)
    previous_enabled_profile_ids = normalized_profile_ids

    if (
        isinstance(solar_production_kw, bool)
        or not isinstance(solar_production_kw, (int, float))
        or not math.isfinite(solar_production_kw)
        or solar_production_kw < 0
    ):
        raise ValueError("Solar production must be a finite non-negative number.")
    if (
        isinstance(extra_load_kw, bool)
        or not isinstance(extra_load_kw, (int, float))
        or not math.isfinite(extra_load_kw)
        or not 0 <= extra_load_kw <= MAX_EXTRA_LOAD_KW
    ):
        raise ValueError(
            f"Extra load must be from 0 to {MAX_EXTRA_LOAD_KW:g} kW."
        )
    enabled_device_load_kw = sum(
        (
            profile_by_id[profile_id]["max_power_kw"]
            for profile_id in previous_enabled_profile_ids
        ),
        0.0,
    )
    load_consumption_kw = enabled_device_load_kw + extra_load_kw
    if (
        isinstance(battery_soc_percent, bool)
        or not isinstance(battery_soc_percent, (int, float))
        or not math.isfinite(battery_soc_percent)
        or not 0 <= battery_soc_percent <= 100
    ):
        raise ValueError("Battery state of charge must be from 0 to 100.")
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
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("Simulation time must be timezone-aware.")

    # A standalone preview starts with the controller in charging mode.
    solar_surplus_kw = max(solar_production_kw - load_consumption_kw, 0)
    if battery_soc_percent >= 100:
        battery_charging_kw = 0.0
    else:
        battery_charging_kw = solar_surplus_kw
    battery_charging_kw = min(battery_charging_kw, MAX_BATTERY_CHARGING_KW)
    export_to_grid_kw = max(solar_surplus_kw - battery_charging_kw, 0)
    import_from_grid_kw = max(load_consumption_kw - solar_production_kw, 0)

    api = API(
        list(profiles),
        list(overrides),
        algorithm_config,
    )
    result = api.calculateSensors(
        SolInputData(
            latitude=latitude,
            longitude=longitude,
            panel_tilt_degrees=panel_tilt_degrees,
            now=now,
            prevSolarDebitKw=previous_weighted_debit_kw,
            enabled_devices=str(list(previous_enabled_profile_ids)),
            pLoadKw=load_consumption_kw,
            pImportingKw=import_from_grid_kw,
            pExportingKw=export_to_grid_kw,
            pBattery_charging=battery_charging_kw,
            pBattery_discharging=0.0,
            battery_state_percents=float(battery_soc_percent),
        )
    )
    weighted_debit_kw = result.prevSolarDebitKw
    enabled_profile_ids = result.enabled_profile_ids
    return {
        "simulation_time": now.isoformat(),
        "solar_production_kw": solar_production_kw,
        "extra_load_kw": extra_load_kw,
        "load_consumption_kw": load_consumption_kw,
        "battery_soc_percent": battery_soc_percent,
        "battery_charging_kw": battery_charging_kw,
        "battery_discharging_kw": 0.0,
        "import_from_grid_kw": import_from_grid_kw,
        "export_to_grid_kw": export_to_grid_kw,
        "estimated_solar_surplus_kw": export_to_grid_kw,
        "weighted_debit_kw": weighted_debit_kw,
        "battery_set_for_charging": result.battery_set_for_charging,
        "solar_production_time": result.solar_production_time,
        "enabled_profile_ids": enabled_profile_ids,
    }


def simulate_scenario_until_stable(
    profiles: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    overrides: Sequence[Mapping[str, Any]] = (),
    previous_enabled_profile_ids: Sequence[str] = (),
    latitude: float,
    longitude: float,
    panel_tilt_degrees: float,
    solar_production_kw: float,
    extra_load_kw: float,
    battery_soc_percent: float,
    now: datetime,
) -> dict[str, Any]:
    """Repeat allocation steps until the enabled profile set stops changing."""
    enabled_profile_ids = list(previous_enabled_profile_ids)
    weighted_debit_kw = 0.0
    seen_profile_sets: set[tuple[str, ...]] = {
        tuple(enabled_profile_ids)
    }
    for _ in range(100):
        result = simulate_scenario(
            profiles,
            config,
            overrides=overrides,
            previous_enabled_profile_ids=enabled_profile_ids,
            previous_weighted_debit_kw=weighted_debit_kw,
            latitude=latitude,
            longitude=longitude,
            panel_tilt_degrees=panel_tilt_degrees,
            solar_production_kw=solar_production_kw,
            extra_load_kw=extra_load_kw,
            battery_soc_percent=battery_soc_percent,
            now=now,
        )
        next_enabled_profile_ids = result["enabled_profile_ids"]
        weighted_debit_kw = result["weighted_debit_kw"]
        next_profile_set = tuple(next_enabled_profile_ids)
        if next_profile_set == tuple(enabled_profile_ids):
            return result
        if next_profile_set in seen_profile_sets:
            return result
        seen_profile_sets.add(next_profile_set)
        enabled_profile_ids = next_enabled_profile_ids

    raise ValueError("Dry-run allocation did not settle.")


def simulate_day(
    profiles: Sequence[Mapping[str, Any]],
    config: Mapping[str, Any],
    *,
    overrides: Sequence[Mapping[str, Any]] = (),
    latitude: float,
    longitude: float,
    panel_tilt_degrees: float,
    battery_soc_percent: float,
    extra_load_kw: float,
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
    if (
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

    algorithm_config = AlgorithmConfig(**config)
    peak_power_kw = (
        algorithm_config.solar_peak_power_kw or DEFAULT_PV_PEAK_POWER_KW
    )
    battery_capacity_kwh = algorithm_config.battery_capacity_kwh or 10.0
    api = API(list(profiles), list(overrides), algorithm_config)
    state_of_charge = float(battery_soc_percent)
    enabled_profile_ids: tuple[str, ...] = ()
    weighted_debit_kw = 0.0
    battery_set_for_charging = True
    samples: list[dict[str, Any]] = []
    import_kwh = 0.0
    export_kwh = 0.0
    charging_kwh = 0.0
    discharging_kwh = 0.0
    profile_transitions = 0
    profile_by_id = {profile["profile_id"]: profile for profile in profiles}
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
            profile_by_id[profile_id]["max_power_kw"]
            for profile_id in enabled_profile_ids
        )
        load_kw = device_load_kw + additional_load_kw

        if solar_production_kw >= load_kw:
            surplus_kw = solar_production_kw - load_kw
            charge_limit_kw = (
                MAX_BATTERY_CHARGING_KW
                if battery_set_for_charging
                else min(
                    MAX_BATTERY_CHARGING_KW,
                    algorithm_config.battery_charging_limit_kw,
                )
            )
            remaining_capacity_kw = (
                (100 - state_of_charge)
                * battery_capacity_kwh
                / 100
                * 60
            )
            battery_charging_kw = min(
                surplus_kw, charge_limit_kw, remaining_capacity_kw
            )
            battery_discharging_kw = 0.0
            export_to_grid_kw = surplus_kw - battery_charging_kw
            import_from_grid_kw = 0.0
        else:
            deficit_kw = load_kw - solar_production_kw
            available_energy_kw = (
                state_of_charge * battery_capacity_kwh / 100 * 60
            )
            battery_discharging_kw = min(
                deficit_kw, available_energy_kw
            )
            battery_charging_kw = 0.0
            import_from_grid_kw = deficit_kw - battery_discharging_kw
            export_to_grid_kw = 0.0

        result = api.calculateSensors(
            SolInputData(
                latitude=latitude,
                longitude=longitude,
                panel_tilt_degrees=panel_tilt_degrees,
                now=now,
                prevSolarDebitKw=weighted_debit_kw,
                enabled_devices=str(list(enabled_profile_ids)),
                pLoadKw=load_kw,
                pImportingKw=import_from_grid_kw,
                pExportingKw=export_to_grid_kw,
                pBattery_charging=battery_charging_kw,
                pBattery_discharging=battery_discharging_kw,
                battery_state_percents=state_of_charge,
            )
        )
        next_ids = tuple(result.enabled_profile_ids)
        profile_transitions += len(set(enabled_profile_ids) ^ set(next_ids))
        enabled_profile_ids = next_ids
        weighted_debit_kw = result.prevSolarDebitKw
        battery_set_for_charging = result.battery_set_for_charging
        samples.append(
            {
                "time": now.isoformat(),
                "solar_production_kw": round(solar_production_kw, 3),
                "load_consumption_kw": round(load_kw, 3),
                "extra_load_kw": round(additional_load_kw, 3),
                "battery_soc_percent": round(state_of_charge, 3),
                "battery_charging_kw": round(battery_charging_kw, 3),
                "battery_discharging_kw": round(battery_discharging_kw, 3),
                "import_from_grid_kw": round(import_from_grid_kw, 3),
                "export_to_grid_kw": round(export_to_grid_kw, 3),
                "weighted_debit_kw": weighted_debit_kw,
                "enabled_profile_ids": list(enabled_profile_ids),
            }
        )
        import_kwh += import_from_grid_kw / 60
        export_kwh += export_to_grid_kw / 60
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
        "samples": samples,
        "summary": {
            "peak_solar_production_kw": round(
                max(sample["solar_production_kw"] for sample in samples), 3
            ),
            "imported_energy_kwh": round(import_kwh, 3),
            "exported_energy_kwh": round(export_kwh, 3),
            "battery_charged_kwh": round(charging_kwh, 3),
            "battery_discharged_kwh": round(discharging_kwh, 3),
            "starting_battery_soc_percent": battery_soc_percent,
            "ending_battery_soc_percent": round(state_of_charge, 3),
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
            sunrise = _refine_horizon_crossing(
                previous_time,
                current_time,
                latitude,
                longitude,
                time_zone,
                rising=True,
            )
        elif previous_elevation > 0 >= current_elevation and sunset is None:
            sunset = _refine_horizon_crossing(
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


def _refine_horizon_crossing(
    start: datetime,
    end: datetime,
    latitude: float,
    longitude: float,
    time_zone: tzinfo,
    *,
    rising: bool,
) -> datetime:
    """Binary-search a minute-scale horizon crossing to one-second precision."""
    while (end - start).total_seconds() > 1:
        midpoint = start + (end - start) / 2
        elevation = solar_elevation_degrees(
            latitude, longitude, midpoint.astimezone(time_zone)
        )
        if (elevation > 0) == rising:
            end = midpoint
        else:
            start = midpoint
    return end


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
        multiplier = (
            0.4
            - cloud(9.0, 0.8, 0.25)
            - cloud(12.8, 1.1, 0.3)
            - cloud(16.0, 0.75, 0.2)
        )
    return max(0.08, min(1.0, multiplier))


