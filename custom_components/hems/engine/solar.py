"""Solar position and panel-facing direct-beam factor."""

from datetime import UTC, datetime, timedelta, tzinfo
import math


def refine_horizon_crossing(
    start: datetime,
    end: datetime,
    latitude: float,
    longitude: float,
    time_zone: tzinfo,
    *,
    rising: bool,
) -> datetime:
    """Binary-search a horizon crossing interval to one-second precision."""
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


def panel_direct_sun_factor(
    latitude: float,
    longitude: float,
    panel_tilt_degrees: float,
    at: datetime,
) -> float:
    """Return direct sunlight projected onto an equator-facing panel, from 0 to 1."""
    elevation, azimuth = _solar_position(latitude, longitude, at)
    if elevation <= 0:
        return 0.0

    panel_azimuth = 180 if latitude >= 0 else 0
    elevation_radians = math.radians(elevation)
    azimuth_difference = math.radians(azimuth - panel_azimuth)
    tilt_radians = math.radians(panel_tilt_degrees)
    factor = (
        math.sin(elevation_radians) * math.cos(tilt_radians)
        + math.cos(elevation_radians)
        * math.sin(tilt_radians)
        * math.cos(azimuth_difference)
    )
    return max(0.0, min(1.0, factor))


def is_before_sunset_cutoff(
    latitude: float,
    longitude: float,
    at: datetime,
    hours_before_sunset: float,
) -> bool:
    """Return True when the sun is up and at least hours_before_sunset before sunset."""
    current = at.astimezone(UTC)
    if solar_elevation_degrees(latitude, longitude, current) <= 0:
        return False
    if hours_before_sunset <= 0:
        return True

    target = current + timedelta(hours=hours_before_sunset)
    step = timedelta(minutes=30)
    check_time = min(current + step, target)
    while check_time <= target:
        if solar_elevation_degrees(latitude, longitude, check_time) <= 0:
            return False
        if check_time == target:
            break
        check_time = min(check_time + step, target)
    return True


def solar_elevation_degrees(
    latitude: float, longitude: float, at: datetime
) -> float:
    """Return the sun's elevation above the horizon in degrees."""
    return _solar_position(latitude, longitude, at)[0]


def _solar_position(
    latitude: float, longitude: float, at: datetime
) -> tuple[float, float]:
    """Calculate solar elevation and azimuth using NOAA solar-position equations."""
    utc_time = at.astimezone(UTC)
    julian_day = utc_time.timestamp() / 86400 + 2440587.5
    century = (julian_day - 2451545.0) / 36525
    mean_longitude = (
        280.46646 + century * (36000.76983 + 0.0003032 * century)
    ) % 360
    mean_anomaly = math.radians(
        (357.52911 + century * (35999.05029 - 0.0001537 * century)) % 360
    )
    eccentricity = 0.016708634 - century * (
        0.000042037 + 0.0000001267 * century
    )
    equation_of_center = (
        math.sin(mean_anomaly)
        * (1.914602 - century * (0.004817 + 0.000014 * century))
        + math.sin(2 * mean_anomaly) * (0.019993 - 0.000101 * century)
        + math.sin(3 * mean_anomaly) * 0.000289
    )
    true_longitude = mean_longitude + equation_of_center
    omega = math.radians(125.04 - 1934.136 * century)
    apparent_longitude = math.radians(
        true_longitude - 0.00569 - 0.00478 * math.sin(omega)
    )
    mean_obliquity_seconds = (
        21.448
        - century * (46.815 + century * (0.00059 - century * 0.001813))
    )
    mean_obliquity = 23 + (26 + mean_obliquity_seconds / 60) / 60
    corrected_obliquity = math.radians(
        mean_obliquity + 0.00256 * math.cos(omega)
    )
    declination = math.asin(
        math.sin(corrected_obliquity) * math.sin(apparent_longitude)
    )

    y = math.tan(corrected_obliquity / 2) ** 2
    mean_longitude_radians = math.radians(mean_longitude)
    equation_of_time = 4 * math.degrees(
        y * math.sin(2 * mean_longitude_radians)
        - 2 * eccentricity * math.sin(mean_anomaly)
        + 4
        * eccentricity
        * y
        * math.sin(mean_anomaly)
        * math.cos(2 * mean_longitude_radians)
        - 0.5 * y**2 * math.sin(4 * mean_longitude_radians)
        - 1.25 * eccentricity**2 * math.sin(2 * mean_anomaly)
    )
    utc_minutes = (
        utc_time.hour * 60
        + utc_time.minute
        + utc_time.second / 60
        + utc_time.microsecond / 60_000_000
    )
    solar_minutes = (utc_minutes + equation_of_time + 4 * longitude) % 1440
    hour_angle = math.radians(solar_minutes / 4 - 180)
    latitude_radians = math.radians(latitude)
    cosine_zenith = (
        math.sin(latitude_radians) * math.sin(declination)
        + math.cos(latitude_radians)
        * math.cos(declination)
        * math.cos(hour_angle)
    )
    zenith = math.acos(max(-1.0, min(1.0, cosine_zenith)))
    elevation = 90 - math.degrees(zenith)
    azimuth = (
        math.degrees(
            math.atan2(
                math.sin(hour_angle),
                math.cos(hour_angle) * math.sin(latitude_radians)
                - math.tan(declination) * math.cos(latitude_radians),
            )
        )
        + 180
    ) % 360
    return elevation, azimuth
