"""Device allocation behavior tests."""

from datetime import UTC, datetime
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine import AlgorithmConfig, DeviceProfile, SolAssistant, SolarInput


class AllocationTests(unittest.TestCase):
    def make_input(
        self,
        export_to_grid_kw: float,
        enabled_profile_ids: tuple[str, ...] = ("car1",),
        *,
        import_from_grid_kw: float = 0,
        previous_weighted_debit_kw: float | None = None,
    ) -> SolarInput:
        return SolarInput(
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

    def make_assistant(self, boiler_power_kw: float = 2.2) -> SolAssistant:
        return SolAssistant(
            [
                DeviceProfile("car1", "car", 1.4),
                DeviceProfile("car19", "car", 9.05),
                DeviceProfile("boiler", "boiler", boiler_power_kw),
            ],
            config=AlgorithmConfig(minimum_panel_production_percent=0),
        )

    def test_other_device_is_enabled_before_upgrading_variable_mode(
        self,
    ) -> None:
        result = self.make_assistant().calculate(self.make_input(7.65))

        self.assertEqual(result.enabled_profile_ids, ("car1", "boiler"))

    def test_variable_mode_upgrades_when_no_other_device_can_use_surplus(
        self,
    ) -> None:
        result = self.make_assistant(boiler_power_kw=8).calculate(
            self.make_input(7.65)
        )

        self.assertEqual(result.enabled_profile_ids, ("car19",))

    def test_variable_mode_uses_surplus_left_after_enabling_another_device(
        self,
    ) -> None:
        assistant = self.make_assistant()
        first = assistant.calculate(self.make_input(10.0))
        second = assistant.calculate(
            self.make_input(7.8, first.enabled_profile_ids)
        )

        self.assertEqual(first.enabled_profile_ids, ("car1", "boiler"))
        self.assertEqual(second.enabled_profile_ids, ("car19", "boiler"))

    def test_higher_priority_profile_sheds_only_lowest_priority_device_needed(
        self,
    ) -> None:
        assistant = SolAssistant(
            [
                DeviceProfile("boiler", "boiler", 2.2),
                DeviceProfile("pump", "pump", 1.5),
                DeviceProfile("car", "car", 2.0),
            ],
            config=AlgorithmConfig(minimum_panel_production_percent=0),
        )

        result = assistant.calculate(
            self.make_input(0.5, ("pump", "car"))
        )

        self.assertEqual(result.enabled_profile_ids, ("boiler", "pump"))

    def test_pid_priority_replacement_sheds_lower_priority_loads(
        self,
    ) -> None:
        assistant = SolAssistant(
            [
                DeviceProfile("boiler", "boiler", 2.2),
                DeviceProfile("pump", "pump", 1.5),
                DeviceProfile("car", "car", 1.0),
            ],
            config=AlgorithmConfig(
                debit_strategy="pid",
                minimum_panel_production_percent=0,
            ),
        )

        result = assistant.calculate(
            self.make_input(0.5, ("pump", "car"))
        )

        self.assertEqual(result.enabled_profile_ids, ("boiler",))

    def test_variable_mode_switch_uses_weighted_debit(self) -> None:
        assistant = SolAssistant(
            [
                DeviceProfile("car1", "car", 0.5),
                DeviceProfile("car2", "car", 1.4),
                DeviceProfile("car3", "car", 2.5),
            ],
            config=AlgorithmConfig(minimum_panel_production_percent=0),
        )

        result = assistant.calculate(
            self.make_input(
                0,
                import_from_grid_kw=0.5,
                previous_weighted_debit_kw=3,
            )
        )

        self.assertEqual(result.enabled_profile_ids, ("car3",))


if __name__ == "__main__":
    unittest.main()
