"""Debit strategies used by solar-surplus allocation."""

from datetime import datetime
from typing import Protocol

from .models import AlgorithmConfig, SolarInput


class DebitStrategy(Protocol):
    """Calculate usable debit from the current power balance."""

    def calculate(
        self,
        input_data: SolarInput,
        config: AlgorithmConfig,
        battery_set_for_charging: bool,
    ) -> float:
        """Return the adjusted power debit in kW."""


def calculate_current_debit_kw(
    input_data: SolarInput,
    config: AlgorithmConfig,
    battery_set_for_charging: bool,
) -> float:
    battery_charging_diff = (
        input_data.battery_charging_kw
        if not battery_set_for_charging
        else input_data.battery_charging_kw - config.battery_charging_limit_kw
    )
    battery_charging_diff = max(battery_charging_diff, 0)
    importing_power_kw = (
        0.0
        if input_data.import_from_grid_kw <= config.importing_power_threshold_kw
        else input_data.import_from_grid_kw
    )
    return (
        input_data.export_to_grid_kw
        - importing_power_kw
        + battery_charging_diff
        - input_data.battery_discharging_kw
    )


def _not_below_export(debit_kw: float, input_data: SolarInput) -> float:
    if input_data.export_to_grid_kw > 0:
        return max(debit_kw, input_data.export_to_grid_kw)
    return debit_kw


class WeightedDebitStrategy:
    """Exponential smoothing strategy retained as the default."""

    def calculate(
        self,
        input_data: SolarInput,
        config: AlgorithmConfig,
        battery_set_for_charging: bool,
    ) -> float:
        current_debit_kw = calculate_current_debit_kw(
            input_data, config, battery_set_for_charging
        )
        previous_debit_kw = input_data.previous_weighted_debit_kw
        delta = config.debit_mean_weight * (
            current_debit_kw - previous_debit_kw
        )
        if previous_debit_kw < 0:
            delta = current_debit_kw - previous_debit_kw
        weighted_debit_kw = previous_debit_kw + delta
        if previous_debit_kw < 0 and weighted_debit_kw > 0:
            weighted_debit_kw = 0
        weighted_debit_kw = round(
            weighted_debit_kw, config.debit_precision_digits
        )
        return _not_below_export(weighted_debit_kw, input_data)


class PIDControllerStrategy:
    """PID-based debit control with bounded upward and downward slew rates."""

    def __init__(self) -> None:
        self._integral = 0.0
        self._previous_error: float | None = None
        self._previous_measurement_kw: float | None = None
        self._last_updated: datetime | None = None
        self.predicted_debit_kw: float | None = None

    def calculate(
        self,
        input_data: SolarInput,
        config: AlgorithmConfig,
        battery_set_for_charging: bool,
    ) -> float:
        current_debit_kw = calculate_current_debit_kw(
            input_data, config, battery_set_for_charging
        )
        previous_debit_kw = input_data.previous_weighted_debit_kw
        if previous_debit_kw < 0:
            self._integral = 0.0
            self._previous_error = None
            self._previous_measurement_kw = None
            previous_debit_kw = 0.0

        elapsed_minutes = 1.0
        if self._last_updated is not None:
            elapsed_minutes = max(
                1 / 60,
                (input_data.now - self._last_updated).total_seconds() / 60,
            )
        predicted_debit_kw = current_debit_kw
        if self._previous_measurement_kw is not None:
            measured_trend_kw_per_minute = (
                current_debit_kw - self._previous_measurement_kw
            ) / elapsed_minutes
            predicted_debit_kw += (
                measured_trend_kw_per_minute
                * config.pid_prediction_horizon_minutes
            )
        self.predicted_debit_kw = predicted_debit_kw
        error = predicted_debit_kw - previous_debit_kw
        self._integral = max(
            -config.pid_integral_limit_kw,
            min(
                config.pid_integral_limit_kw,
                self._integral + error * elapsed_minutes,
            ),
        )
        derivative = (
            0.0
            if self._previous_error is None
            else (error - self._previous_error) / elapsed_minutes
        )
        adjustment = (
            config.pid_kp * error
            + config.pid_ki * self._integral
            + config.pid_kd * derivative
        )
        proposed_debit_kw = previous_debit_kw + adjustment
        maximum_decrease_kw = (
            config.pid_max_decrease_kw_per_minute * elapsed_minutes
        )
        maximum_increase_kw = (
            config.pid_max_increase_kw_per_minute * elapsed_minutes
        )
        proposed_debit_kw = min(
            max(
                proposed_debit_kw,
                previous_debit_kw - maximum_decrease_kw,
            ),
            previous_debit_kw + maximum_increase_kw,
        )
        self._previous_error = error
        self._previous_measurement_kw = current_debit_kw
        self._last_updated = input_data.now
        return round(proposed_debit_kw, config.debit_precision_digits)


def create_debit_strategy(strategy: str) -> DebitStrategy:
    """Create the configured debit strategy."""
    if strategy == "weighted":
        return WeightedDebitStrategy()
    if strategy == "pid":
        return PIDControllerStrategy()
    raise ValueError(f"Unknown debit strategy: {strategy}.")
