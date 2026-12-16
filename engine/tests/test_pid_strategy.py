"""PID strategy behavior tests."""

from datetime import UTC, datetime, timedelta
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from engine import (
    AlgorithmConfig,
    DeviceProfile,
    SolAssistant,
    SolarInput,
)


class PIDStrategyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.now = datetime(2026, 3, 20, 12, tzinfo=UTC)

    def make_input(
        self,
        *,
        export_to_grid_kw: float = 0,
        import_from_grid_kw: float = 0,
        previous_weighted_debit_kw: float = 0,
        enabled_profile_ids: tuple[str, ...] = (),
        now: datetime | None = None,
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
            previous_weighted_debit_kw=previous_weighted_debit_kw,
            enabled_profile_ids=enabled_profile_ids,
            now=now or self.now,
        )

    def test_pid_slew_limits_both_directions_during_cloud_fluctuations(self) -> None:
        assistant = SolAssistant(
            [],
            config=AlgorithmConfig(
                debit_strategy="pid",
                pid_kp=1,
                pid_ki=0,
                pid_kd=0,
                pid_prediction_horizon_minutes=0,
                pid_max_decrease_kw_per_minute=0.2,
                pid_max_increase_kw_per_minute=0.15,
            ),
        )
        previous = 4.0
        for minute, export_kw in enumerate((0, 8, 0, 8), start=1):
            result = assistant.calculate(
                self.make_input(
                    export_to_grid_kw=export_kw,
                    previous_weighted_debit_kw=previous,
                    now=self.now + timedelta(minutes=minute - 1),
                )
            )
            change = result.weighted_debit_kw - previous
            self.assertLessEqual(change, 0.15 + 1e-9)
            self.assertGreaterEqual(change, -0.2 - 1e-9)
            previous = result.weighted_debit_kw

    def test_pid_ramps_up_from_negative_debit_instead_of_jumping_to_export(self) -> None:
        assistant = SolAssistant(
            [],
            config=AlgorithmConfig(debit_strategy="pid"),
        )

        result = assistant.calculate(
            self.make_input(
                export_to_grid_kw=5,
                previous_weighted_debit_kw=-1,
            )
        )

        self.assertEqual(result.weighted_debit_kw, 0.15)

    def test_pid_waits_for_stable_surplus_before_enabling_device(self) -> None:
        assistant = SolAssistant(
            [DeviceProfile("heater", "heater", 0.25)],
            config=AlgorithmConfig(
                debit_strategy="pid",
                pid_kp=1,
                pid_ki=0,
                pid_kd=0,
                pid_prediction_horizon_minutes=0,
                pid_enable_stability_minutes=2,
                pid_enable_power_margin_kw=0,
            ),
        )
        enabled_states = []
        previous_debit = 0.0
        enabled_ids: tuple[str, ...] = ()

        for minute in range(4):
            result = assistant.calculate(
                self.make_input(
                    export_to_grid_kw=1,
                    previous_weighted_debit_kw=previous_debit,
                    enabled_profile_ids=enabled_ids,
                    now=self.now + timedelta(minutes=minute),
                )
            )
            enabled_states.append(result.enabled_profile_ids)
            previous_debit = result.weighted_debit_kw
            enabled_ids = result.enabled_profile_ids

        self.assertEqual(enabled_states, [(), (), (), ("heater",)])

    def test_pid_holds_during_brief_import_and_sheds_after_persistent_deficit(
        self,
    ) -> None:
        assistant = SolAssistant(
            [DeviceProfile("heater", "heater", 1)],
            config=AlgorithmConfig(
                debit_strategy="pid",
                pid_kp=1,
                pid_ki=0,
                pid_kd=0,
                pid_prediction_horizon_minutes=0,
                pid_deficit_persistence_minutes=2,
            ),
        )
        first = assistant.calculate(
            self.make_input(
                import_from_grid_kw=0.5,
                previous_weighted_debit_kw=0.1,
                enabled_profile_ids=("heater",),
            )
        )
        self.assertEqual(first.enabled_profile_ids, ("heater",))

        after_persistence = assistant.calculate(
            self.make_input(
                import_from_grid_kw=0.5,
                previous_weighted_debit_kw=first.weighted_debit_kw,
                enabled_profile_ids=first.enabled_profile_ids,
                now=self.now + timedelta(minutes=2),
            )
        )
        self.assertEqual(after_persistence.enabled_profile_ids, ())

    def test_variable_device_mode_follows_weighted_debit(self) -> None:
        profiles = [
            DeviceProfile("low", "variable", 0.5),
            DeviceProfile("medium", "variable", 1.4),
            DeviceProfile("high", "variable", 2.5),
        ]
        assistant = SolAssistant(
            profiles,
            config=AlgorithmConfig(debit_strategy="pid"),
        )

        transient_deficit = assistant.calculate(
            self.make_input(
                import_from_grid_kw=0.5,
                previous_weighted_debit_kw=1.0,
                enabled_profile_ids=("high",),
            )
        )
        self.assertEqual(transient_deficit.enabled_profile_ids, ("high",))
        self.assertGreater(transient_deficit.weighted_debit_kw, 0)

        upgraded = assistant.calculate(
            self.make_input(
                export_to_grid_kw=1.5,
                previous_weighted_debit_kw=transient_deficit.weighted_debit_kw,
                enabled_profile_ids=transient_deficit.enabled_profile_ids,
                now=self.now + timedelta(minutes=1),
            )
        )
        self.assertEqual(upgraded.enabled_profile_ids, ("high",))

    def test_weighted_strategy_does_not_downshift_on_transient_current_deficit(
        self,
    ) -> None:
        assistant = SolAssistant(
            [
                DeviceProfile("low", "variable", 0.5),
                DeviceProfile("medium", "variable", 1.4),
                DeviceProfile("high", "variable", 2.5),
            ]
        )

        result = assistant.calculate(
            self.make_input(
                import_from_grid_kw=0.5,
                previous_weighted_debit_kw=1.0,
                enabled_profile_ids=("high",),
            )
        )

        self.assertGreater(result.weighted_debit_kw, 0)
        self.assertEqual(result.enabled_profile_ids, ("high",))


if __name__ == "__main__":
    unittest.main()
