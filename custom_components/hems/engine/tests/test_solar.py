"""Unit tests for solar position and panel direct-sun factor calculations."""

from datetime import UTC, datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine.solar import (
    is_before_sunset_cutoff,
    panel_direct_sun_factor,
    solar_elevation_degrees,
)


class SolarTests(unittest.TestCase):
    def test_equinox_solar_noon_at_equator_is_near_zenith(self) -> None:
        noon = datetime(2026, 3, 20, 12, 7, tzinfo=UTC)
        elevation = solar_elevation_degrees(0.0, 0.0, noon)
        self.assertGreater(elevation, 85.0)

    def test_midnight_elevation_is_negative_and_factor_is_zero(self) -> None:
        midnight = datetime(2026, 3, 20, 0, 0, tzinfo=UTC)
        self.assertLess(solar_elevation_degrees(50.0, 0.0, midnight), 0.0)
        self.assertEqual(
            panel_direct_sun_factor(50.0, 0.0, 32.0, midnight),
            0.0,
        )

    def test_panel_direct_sun_factor_clamped_between_zero_and_one(self) -> None:
        for hour in (6, 9, 12, 15, 18):
            at = datetime(2026, 6, 21, hour, 0, tzinfo=UTC)
            factor = panel_direct_sun_factor(45.0, 0.0, 30.0, at)
            self.assertGreaterEqual(factor, 0.0)
            self.assertLessEqual(factor, 1.0)

    def test_southern_hemisphere_panel_faces_north(self) -> None:
        noon = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
        factor = panel_direct_sun_factor(-33.8, 0.0, 30.0, noon)
        self.assertGreater(factor, 0.8)

    def test_is_before_sunset_cutoff(self) -> None:
        # Equinox at equator: sunrise ~06:04 UTC, solar noon ~12:07 UTC, sunset ~18:10 UTC.
        self.assertFalse(
            is_before_sunset_cutoff(
                0.0, 0.0, datetime(2026, 3, 20, 5, 0, tzinfo=UTC), 2.0
            )
        )
        self.assertTrue(
            is_before_sunset_cutoff(
                0.0, 0.0, datetime(2026, 3, 20, 12, 0, tzinfo=UTC), 2.0
            )
        )
        self.assertTrue(
            is_before_sunset_cutoff(
                0.0, 0.0, datetime(2026, 3, 20, 16, 0, tzinfo=UTC), 2.0
            )
        )
        self.assertFalse(
            is_before_sunset_cutoff(
                0.0, 0.0, datetime(2026, 3, 20, 16, 30, tzinfo=UTC), 2.0
            )
        )
        self.assertTrue(
            is_before_sunset_cutoff(
                0.0, 0.0, datetime(2026, 3, 20, 18, 0, tzinfo=UTC), 0.0
            )
        )
        self.assertFalse(
            is_before_sunset_cutoff(
                0.0, 0.0, datetime(2026, 3, 20, 19, 0, tzinfo=UTC), 0.0
            )
        )
        self.assertFalse(
            is_before_sunset_cutoff(
                0.0, 0.0, datetime(2026, 3, 20, 7, 0, tzinfo=UTC), 24.0
            )
        )


if __name__ == "__main__":
    unittest.main()
