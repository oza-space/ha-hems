"""Unit tests for clear-sky remaining daily solar output prediction."""

from datetime import UTC, datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.models import StateInput
from engine.prediction import ClearSkyPredictedOutput


def _make_input(
    now: datetime,
    *,
    latitude: float = 50.0,
    longitude: float = 0.0,
    panel_tilt_degrees: float = 32.0,
) -> StateInput:
    return StateInput(
        latitude=latitude,
        longitude=longitude,
        panel_tilt_degrees=panel_tilt_degrees,
        export_to_grid_kw=0.0,
        import_from_grid_kw=0.0,
        battery_charging_kw=0.0,
        battery_discharging_kw=0.0,
        battery_soc_percent=50.0,
        previous_weighted_debit_kw=0.0,
        enabled_profile_ids=(),
        now=now,
    )


class ClearSkyPredictionTests(unittest.TestCase):
    def test_returns_zero_at_night(self) -> None:
        predictor = ClearSkyPredictedOutput()
        result = predictor.predict_kwh(
            _make_input(datetime(2026, 3, 20, 23, 0, tzinfo=UTC)),
            peak_power_kw=5.0,
        )
        self.assertEqual(result, 0.0)

    def test_returns_positive_energy_during_day_and_decreases_over_time(self) -> None:
        predictor = ClearSkyPredictedOutput()
        morning = predictor.predict_kwh(
            _make_input(datetime(2026, 6, 21, 8, 0, tzinfo=UTC)),
            peak_power_kw=5.0,
        )
        afternoon = predictor.predict_kwh(
            _make_input(datetime(2026, 6, 21, 15, 0, tzinfo=UTC)),
            peak_power_kw=5.0,
        )
        self.assertGreater(morning, afternoon)
        self.assertGreater(afternoon, 0.0)

    def test_scales_linearly_with_peak_power(self) -> None:
        predictor = ClearSkyPredictedOutput()
        input_data = _make_input(datetime(2026, 6, 21, 10, 0, tzinfo=UTC))
        base = predictor.predict_kwh(input_data, peak_power_kw=3.0)
        doubled = predictor.predict_kwh(input_data, peak_power_kw=6.0)
        self.assertAlmostEqual(doubled, base * 2, places=6)


if __name__ == "__main__":
    unittest.main()
