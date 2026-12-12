"""Plain input and output models for solar allocation."""

from dataclasses import dataclass
from datetime import datetime
import math


@dataclass(frozen=True, slots=True)
class AlgorithmConfig:
    """Tunable thresholds and smoothing parameters for solar allocation."""

    importing_power_threshold_kw: float = 0.1
    battery_charging_limit_kw: float = 1.5
    battery_state_threshold_percent: float = 30
    debit_mean_weight: float = 0.07
    exporting_power_threshold_kw: float = 0.5
    battery_charging_upper_percent: float = 80
    battery_charging_lower_percent: float = 60
    minimum_panel_production_percent: float = 30
    solar_peak_power_kw: float | None = None
    battery_capacity_kwh: float | None = None
    battery_charge_safety_coefficient: float = 2
    power_fit_tolerance_kw: float = 0.01
    debit_precision_digits: int = 3
    debit_strategy: str = "weighted"
    pid_kp: float = 0.07
    pid_ki: float = 0.002
    pid_kd: float = 0.0
    pid_prediction_horizon_minutes: float = 2.0
    pid_integral_limit_kw: float = 10.0
    pid_max_decrease_kw_per_minute: float = 0.15
    pid_max_increase_kw_per_minute: float = 0.15
    pid_enable_stability_minutes: float = 5.0
    pid_deficit_persistence_minutes: float = 5.0
    pid_enable_power_margin_kw: float = 0.2

    def __post_init__(self) -> None:
        """Reject invalid configuration before it reaches the allocator."""
        numeric_values = (
            self.importing_power_threshold_kw,
            self.battery_charging_limit_kw,
            self.battery_state_threshold_percent,
            self.debit_mean_weight,
            self.exporting_power_threshold_kw,
            self.battery_charging_upper_percent,
            self.battery_charging_lower_percent,
            self.minimum_panel_production_percent,
            self.battery_charge_safety_coefficient,
            self.power_fit_tolerance_kw,
            self.pid_kp,
            self.pid_ki,
            self.pid_kd,
            self.pid_prediction_horizon_minutes,
            self.pid_integral_limit_kw,
            self.pid_max_decrease_kw_per_minute,
            self.pid_max_increase_kw_per_minute,
            self.pid_enable_stability_minutes,
            self.pid_deficit_persistence_minutes,
            self.pid_enable_power_margin_kw,
        )
        if any(
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(value)
            for value in numeric_values
        ):
            raise ValueError("Algorithm settings must be finite numbers.")
        non_negative = (
            self.importing_power_threshold_kw,
            self.battery_charging_limit_kw,
            self.exporting_power_threshold_kw,
            self.power_fit_tolerance_kw,
            self.pid_kp,
            self.pid_ki,
            self.pid_kd,
            self.pid_prediction_horizon_minutes,
            self.pid_integral_limit_kw,
            self.pid_max_decrease_kw_per_minute,
            self.pid_max_increase_kw_per_minute,
            self.pid_enable_stability_minutes,
            self.pid_deficit_persistence_minutes,
            self.pid_enable_power_margin_kw,
        )
        if any(value < 0 for value in non_negative):
            raise ValueError(
                "Power thresholds must be finite and non-negative."
            )
        if not 0 <= self.debit_mean_weight <= 1:
            raise ValueError("Debit mean weight must be between 0 and 1.")
        if self.debit_strategy not in ("weighted", "pid"):
            raise ValueError("Debit strategy must be 'weighted' or 'pid'.")
        if not 0 <= self.battery_state_threshold_percent <= 100:
            raise ValueError("Battery state threshold must be between 0 and 100.")
        if not 0 <= self.battery_charging_lower_percent <= 100:
            raise ValueError("Lower charging threshold must be between 0 and 100.")
        if not 0 <= self.battery_charging_upper_percent <= 100:
            raise ValueError("Upper charging threshold must be between 0 and 100.")
        if not 0 <= self.minimum_panel_production_percent <= 100:
            raise ValueError("Panel production threshold must be between 0 and 100.")
        for value, label in (
            (self.solar_peak_power_kw, "Solar peak power"),
            (self.battery_capacity_kwh, "Battery capacity"),
        ):
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{label} must be a finite positive number.")
        if self.battery_charge_safety_coefficient < 1:
            raise ValueError("Battery charge safety coefficient must be at least 1.")
        if self.battery_charging_lower_percent > self.battery_charging_upper_percent:
            raise ValueError(
                "Lower charging threshold cannot exceed the upper threshold."
            )
        if (
            isinstance(self.debit_precision_digits, bool)
            or not isinstance(self.debit_precision_digits, int)
            or not 0 <= self.debit_precision_digits <= 12
        ):
            raise ValueError("Debit precision must be a whole number from 0 to 12.")


@dataclass(frozen=True, slots=True)
class DeviceProfile:
    """Power requirements for one consumer mode."""

    profile_id: str
    device_group_id: str
    max_power_kw: float


@dataclass(frozen=True, slots=True)
class DeviceOverride:
    """A temporary manual choice for a device group."""

    device_group_id: str
    enabled: bool
    profile_id: str | None
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class SolarInput:
    """Current measurements, location, panel geometry, and previous state."""

    latitude: float
    longitude: float
    panel_tilt_degrees: float
    export_to_grid_kw: float
    import_from_grid_kw: float
    battery_charging_kw: float
    battery_discharging_kw: float
    battery_soc_percent: float
    previous_weighted_debit_kw: float
    enabled_profile_ids: tuple[str, ...]
    now: datetime

    def __post_init__(self) -> None:
        """Validate location and time required for solar-position calculations."""
        for value, label, lower, upper in (
            (self.latitude, "Latitude", -90, 90),
            (self.longitude, "Longitude", -180, 180),
            (self.panel_tilt_degrees, "Panel tilt", 0, 90),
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
        if self.now.tzinfo is None or self.now.utcoffset() is None:
            raise ValueError("Current time must be timezone-aware.")


@dataclass(frozen=True, slots=True)
class SolarOutput:
    """Calculated energy balance and selected device profiles."""

    weighted_debit_kw: float
    enabled_profile_ids: tuple[str, ...]
    battery_set_for_charging: bool
    solar_production_time: bool
    predicted_output_kwh: float | None = None
