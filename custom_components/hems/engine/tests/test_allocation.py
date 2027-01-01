"""Device allocation behavior tests."""

from datetime import UTC, datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine import AlgorithmConfig, DeviceOverride, DeviceProfile, HemsEngine, StateInput


class AllocationTests(unittest.TestCase):
    def make_input(
        self,
        export_to_grid_kw: float,
        enabled_profile_ids: tuple[str, ...] = ("car1",),
        *,
        import_from_grid_kw: float = 0,
        previous_weighted_debit_kw: float | None = None,
    ) -> StateInput:
        return StateInput(
            latitude=0,
            longitude=0,
            panel_tilt_degrees=32,
            export_to_grid_kw=export_to_grid_kw,
            import_from_grid_kw=import_from_grid_kw,
            battery_charging_kw=0,
            battery_discharging_kw=0,
            battery_soc_percent=90,
            previous_weighted_debit_kw=(
                export_to_grid_kw
                if previous_weighted_debit_kw is None
                else previous_weighted_debit_kw
            ),
            enabled_profile_ids=enabled_profile_ids,
            now=datetime(2026, 3, 20, 12, tzinfo=UTC),
        )

    def make_engine(self, boiler_power_kw: float = 2.2) -> HemsEngine:
        return HemsEngine(
            [
                DeviceProfile("car1", "car", 1.4),
                DeviceProfile("car19", "car", 9.05),
                DeviceProfile("boiler", "boiler", boiler_power_kw),
            ],
            config=AlgorithmConfig(cutOffTimeBeforeSunset=0),
        )

    def test_other_device_is_enabled_before_upgrading_variable_mode(
        self,
    ) -> None:
        result = self.make_engine().calculate(self.make_input(7.65))

        self.assertEqual(result.enabled_profile_ids, ("car1", "boiler"))

    def test_variable_mode_upgrades_when_no_other_device_can_use_surplus(
        self,
    ) -> None:
        result = self.make_engine(boiler_power_kw=8).calculate(
            self.make_input(7.65)
        )

        self.assertEqual(result.enabled_profile_ids, ("car19",))

    def test_variable_mode_uses_surplus_left_after_enabling_another_device(
        self,
    ) -> None:
        engine = self.make_engine()
        first = engine.calculate(self.make_input(10.0))
        second = engine.calculate(
            self.make_input(7.8, first.enabled_profile_ids)
        )

        self.assertEqual(first.enabled_profile_ids, ("car1", "boiler"))
        self.assertEqual(second.enabled_profile_ids, ("car19", "boiler"))

    def test_higher_priority_profile_sheds_only_lowest_priority_device_needed(
        self,
    ) -> None:
        engine = HemsEngine(
            [
                DeviceProfile("boiler", "boiler", 2.2),
                DeviceProfile("pump", "pump", 1.5),
                DeviceProfile("car", "car", 2.0),
            ],
            config=AlgorithmConfig(cutOffTimeBeforeSunset=0),
        )

        result = engine.calculate(
            self.make_input(0.5, ("pump", "car"))
        )

        self.assertEqual(result.enabled_profile_ids, ("boiler", "pump"))

    def test_pid_priority_replacement_sheds_lower_priority_loads(
        self,
    ) -> None:
        engine = HemsEngine(
            [
                DeviceProfile("boiler", "boiler", 2.2),
                DeviceProfile("pump", "pump", 1.5),
                DeviceProfile("car", "car", 1.0),
            ],
            config=AlgorithmConfig(
                debit_strategy="pid",
                cutOffTimeBeforeSunset=0,
            ),
        )

        result = engine.calculate(
            self.make_input(0.5, ("pump", "car"))
        )

        self.assertEqual(result.enabled_profile_ids, ("boiler",))

    def test_variable_mode_switch_uses_weighted_debit(self) -> None:
        engine = HemsEngine(
            [
                DeviceProfile("car1", "car", 0.5),
                DeviceProfile("car2", "car", 1.4),
                DeviceProfile("car3", "car", 2.5),
            ],
            config=AlgorithmConfig(cutOffTimeBeforeSunset=0),
        )

        result = engine.calculate(
            self.make_input(
                0,
                import_from_grid_kw=0.5,
                previous_weighted_debit_kw=3,
            )
        )

        self.assertEqual(result.enabled_profile_ids, ("car3",))

    def test_battery_disabled_by_default_ignores_low_soc_and_sunset_cutoff(
        self,
    ) -> None:
        config = AlgorithmConfig(cutOffTimeBeforeSunset=24)
        self.assertFalse(config.battery_enabled)
        engine = HemsEngine(
            [DeviceProfile("heater", "heater", 1.5)],
            config=config,
        )
        result = engine.calculate(
            StateInput(
                latitude=0,
                longitude=0,
                panel_tilt_degrees=32,
                export_to_grid_kw=2.0,
                import_from_grid_kw=0.0,
                battery_charging_kw=5.0,
                battery_discharging_kw=3.0,
                battery_soc_percent=0.0,
                previous_weighted_debit_kw=2.0,
                enabled_profile_ids=(),
                now=datetime(2026, 3, 20, 23, tzinfo=UTC),
            )
        )
        self.assertFalse(result.battery_set_for_charging)
        self.assertEqual(result.weighted_debit_kw, 2.0)
        self.assertEqual(result.enabled_profile_ids, ("heater",))

    def test_battery_enabled_requires_capacity_and_honors_low_soc(self) -> None:
        with self.assertRaises(ValueError):
            AlgorithmConfig(battery_enabled=True)

        engine = HemsEngine(
            [DeviceProfile("heater", "heater", 1.5)],
            config=AlgorithmConfig(
                battery_enabled=True,
                battery_capacity_kwh=10.0,
                battery_charging_lower_percent=60,
                battery_charging_upper_percent=80,
                cutOffTimeBeforeSunset=0,
            ),
        )
        result = engine.calculate(
            StateInput(
                latitude=0,
                longitude=0,
                panel_tilt_degrees=32,
                export_to_grid_kw=2.0,
                import_from_grid_kw=0.0,
                battery_charging_kw=0.0,
                battery_discharging_kw=0.0,
                battery_soc_percent=50.0,
                previous_weighted_debit_kw=2.0,
                enabled_profile_ids=("heater",),
                now=datetime(2026, 3, 20, 12, tzinfo=UTC),
            )
        )
        self.assertTrue(result.battery_set_for_charging)
        self.assertEqual(result.enabled_profile_ids, ())

    def test_permanent_override_stays_active_without_expiry(self) -> None:
        engine = HemsEngine(
            [
                DeviceProfile("boiler", "boiler", 2.0),
                DeviceProfile("pump", "pump", 1.0),
            ],
            overrides=[
                DeviceOverride(
                    device_group_id="boiler",
                    enabled=False,
                    profile_id=None,
                    expires_at=None,
                )
            ],
            config=AlgorithmConfig(cutOffTimeBeforeSunset=0),
        )
        result = engine.calculate(self.make_input(5.0, ()))
        self.assertEqual(result.enabled_profile_ids, ("pump",))


if __name__ == "__main__":
    unittest.main()
