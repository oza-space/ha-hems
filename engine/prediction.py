"""Extension point and clear-sky forecast for remaining daily solar output."""

from datetime import UTC, datetime, time, timedelta
from typing import Protocol

from .models import SolarInput
from .solar import panel_direct_sun_factor, solar_elevation_degrees


class PredictedOutput(Protocol):
    """Predict remaining daylight energy in kWh."""

    def predict_kwh(self, input_data: SolarInput, peak_power_kw: float) -> float:
        """Return expected solar energy from now through the end of today."""


class ClearSkyPredictedOutput:
    """Estimate remaining daily energy by integrating the panel sun factor."""

    _INTERVAL = timedelta(minutes=5)

    def predict_kwh(self, input_data: SolarInput, peak_power_kw: float) -> float:
        local_now = input_data.now
        day_end = datetime.combine(
            local_now.date() + timedelta(days=1),
            time.min,
            tzinfo=local_now.tzinfo,
        )
        current = local_now.astimezone(UTC)
        day_end_utc = day_end.astimezone(UTC)
        current_elevation = solar_elevation_degrees(
            input_data.latitude, input_data.longitude, local_now
        )
        if current_elevation <= 0:
            return 0.0

        current_factor = panel_direct_sun_factor(
            input_data.latitude,
            input_data.longitude,
            input_data.panel_tilt_degrees,
            local_now,
        )
        predicted_kwh = 0.0

        while current < day_end_utc and current_elevation > 0:
            next_time = min(current + self._INTERVAL, day_end_utc)
            next_elevation = solar_elevation_degrees(
                input_data.latitude,
                input_data.longitude,
                next_time.astimezone(local_now.tzinfo),
            )
            if next_elevation <= 0:
                sunset_start = current
                sunset_end = next_time
                while (sunset_end - sunset_start).total_seconds() > 1:
                    midpoint = sunset_start + (sunset_end - sunset_start) / 2
                    if solar_elevation_degrees(
                        input_data.latitude,
                        input_data.longitude,
                        midpoint.astimezone(local_now.tzinfo),
                    ) > 0:
                        sunset_start = midpoint
                    else:
                        sunset_end = midpoint
                next_time = sunset_end
                next_factor = 0.0
            else:
                next_factor = panel_direct_sun_factor(
                    input_data.latitude,
                    input_data.longitude,
                    input_data.panel_tilt_degrees,
                    next_time.astimezone(local_now.tzinfo),
                )
            elapsed_hours = (
                next_time.timestamp() - current.timestamp()
            ) / 3600
            predicted_kwh += (
                (current_factor + next_factor)
                / 2
                * peak_power_kw
                * elapsed_hours
            )
            current = next_time
            current_factor = next_factor
            current_elevation = next_elevation

        return predicted_kwh
