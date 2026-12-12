"""Solar surplus smoothing and battery-aware consumer allocation."""

from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
import math

from .models import (
    AlgorithmConfig,
    DeviceOverride,
    DeviceProfile,
    SolarInput,
    SolarOutput,
)
from .prediction import ClearSkyPredictedOutput, PredictedOutput
from .solar import panel_direct_sun_factor
from .strategies import (
    DebitStrategy,
    PIDControllerStrategy,
    calculate_current_debit_kw,
    create_debit_strategy,
)


class SolAssistant:
    """Calculate consumer profiles from solar production and battery state."""

    def __init__(
        self,
        profiles: Sequence[DeviceProfile],
        overrides: Sequence[DeviceOverride] = (),
        config: AlgorithmConfig | None = None,
        predicted_output: PredictedOutput | None = None,
        debit_strategy: DebitStrategy | None = None,
    ) -> None:
        self.profiles = tuple(profiles)
        self.overrides = tuple(overrides)
        self.config = config or AlgorithmConfig()
        self.debit_strategy = debit_strategy or create_debit_strategy(
            self.config.debit_strategy
        )
        self.predicted_output = (
            predicted_output
            if predicted_output is not None
            else ClearSkyPredictedOutput()
        )
        self._profile_by_id = {
            profile.profile_id: profile for profile in self.profiles
        }
        self._battery_set_for_charging = True
        self._deficit_since: dict[str, datetime] = {}
        self._surplus_since: dict[str, datetime] = {}

    def calculate(self, input_data: SolarInput) -> SolarOutput:
        """Return the next allocation state for the supplied measurements."""
        active_overrides = [
            override
            for override in self.overrides
            if override.expires_at > input_data.now
        ]
        if not active_overrides:
            result = self._calculate_automatically(input_data)
            self._battery_set_for_charging = result.battery_set_for_charging
            return result

        locked_groups = {
            override.device_group_id for override in active_overrides
        }
        automatic_profiles = [
            profile
            for profile in self.profiles
            if profile.device_group_id not in locked_groups
        ]
        automatic_ids = tuple(
            profile_id
            for profile_id in input_data.enabled_profile_ids
            if (
                self._profile_by_id.get(profile_id) is not None
                and self._profile_by_id[profile_id].device_group_id
                not in locked_groups
            )
        )
        automatic_assistant = SolAssistant(
            automatic_profiles,
            config=self.config,
            predicted_output=self.predicted_output,
            debit_strategy=self.debit_strategy,
        )
        automatic_assistant._battery_set_for_charging = (
            self._battery_set_for_charging
        )
        automatic_assistant._deficit_since = self._deficit_since
        automatic_assistant._surplus_since = self._surplus_since
        automatic_result = automatic_assistant._calculate_automatically(
            replace(input_data, enabled_profile_ids=automatic_ids)
        )
        self._battery_set_for_charging = (
            automatic_result.battery_set_for_charging
        )
        forced_ids = {
            override.profile_id
            for override in active_overrides
            if override.enabled and override.profile_id is not None
        }
        enabled_ids = set(automatic_result.enabled_profile_ids) | forced_ids
        ordered_ids = tuple(
            profile.profile_id
            for profile in self.profiles
            if profile.profile_id in enabled_ids
        )
        return SolarOutput(
            weighted_debit_kw=automatic_result.weighted_debit_kw,
            enabled_profile_ids=ordered_ids,
            solar_production_time=automatic_result.solar_production_time,
            battery_set_for_charging=automatic_result.battery_set_for_charging,
            predicted_output_kwh=automatic_result.predicted_output_kwh,
        )

    def _calculate_automatically(self, input_data: SolarInput) -> SolarOutput:
        solar_production_time = self._is_solar_production_time(
            input_data.latitude,
            input_data.longitude,
            input_data.panel_tilt_degrees,
            input_data.now,
        )
        predicted_output_kwh = self._predict_output(input_data)
        battery_charge_shortfall = self._has_battery_charge_shortfall(
            input_data, predicted_output_kwh
        )
        battery_set_for_charging = self._reassure_battery_charging_state(
            input_data,
            solar_production_time,
            self._battery_set_for_charging,
        )
        if battery_charge_shortfall:
            battery_set_for_charging = True
        weighted_debit_kw = self.debit_strategy.calculate(
            input_data, self.config, battery_set_for_charging
        )
        enabled_ids = self._normalize_enabled_profile_ids(
            input_data.enabled_profile_ids
        )
        is_pid = isinstance(self.debit_strategy, PIDControllerStrategy)
        current_debit_kw = calculate_current_debit_kw(
            input_data, self.config, battery_set_for_charging
        )
        if is_pid:
            self._refresh_deficit_timers(
                enabled_ids, current_debit_kw, input_data.now
            )
            self._refresh_surplus_timers(
                enabled_ids, weighted_debit_kw, input_data.now
            )

        if battery_charge_shortfall:
            self._shed_one_profile(enabled_ids)
            return self._output(
                weighted_debit_kw,
                enabled_ids,
                battery_set_for_charging,
                solar_production_time,
                predicted_output_kwh,
            )

        battery_state_low = (
            input_data.battery_soc_percent
            <= self.config.battery_state_threshold_percent
        )
        if battery_state_low or weighted_debit_kw < 0:
            if is_pid and not battery_state_low:
                adjusted_groups = self._adjust_variable_power_modes(
                    enabled_ids, current_debit_kw
                )
                if adjusted_groups:
                    return self._output(
                        weighted_debit_kw,
                        enabled_ids,
                        battery_set_for_charging,
                        solar_production_time,
                        predicted_output_kwh,
                    )
            for profile_id in reversed(self._profile_by_id):
                if profile_id not in enabled_ids:
                    continue
                profile = self._profile_by_id[profile_id]
                available_power_kw = current_debit_kw + profile.max_power_kw
                lower_mode_id = self._get_lower_power_mode(
                    profile, available_power_kw
                )
                if lower_mode_id is not None:
                    enabled_ids[enabled_ids.index(profile_id)] = lower_mode_id
                    break
                should_shed = (
                    current_debit_kw < 0 or battery_set_for_charging
                )
                if (
                    is_pid
                    and not battery_state_low
                    and not self._has_persistent_deficit(
                        profile.device_group_id, input_data.now
                    )
                ):
                    should_shed = False
                if should_shed:
                    enabled_ids.remove(profile_id)
                    break
            return self._output(
                weighted_debit_kw,
                enabled_ids,
                battery_set_for_charging,
                solar_production_time,
                predicted_output_kwh,
            )

        adjusted_groups = self._adjust_variable_power_modes(
            enabled_ids, current_debit_kw
        )
        variable_groups = {
            profile.device_group_id
            for profile in self.profiles
            if sum(
                candidate.device_group_id == profile.device_group_id
                for candidate in self.profiles
            )
            > 1
        }
        devices_to_enable: list[str] = []
        device_to_add_found = False
        for profile in self.profiles:
            profile_id = profile.profile_id
            if profile_id in enabled_ids:
                devices_to_enable.append(profile_id)
                continue
            if profile.device_group_id in adjusted_groups:
                continue
            if device_to_add_found:
                continue

            required_power_kw = profile.max_power_kw
            current_mode = self._get_current_mode(profile, enabled_ids)
            if current_mode is not None:
                if profile.device_group_id in variable_groups:
                    continue
                current_mode_id, current_mode_profile = current_mode
                if current_mode_profile.max_power_kw > profile.max_power_kw:
                    continue
                required_power_kw -= current_mode_profile.max_power_kw
                if weighted_debit_kw >= required_power_kw:
                    devices_to_enable.append(profile_id)
                    while current_mode_id in enabled_ids:
                        enabled_ids.remove(current_mode_id)
                    while current_mode_id in devices_to_enable:
                        devices_to_enable.remove(current_mode_id)
                    device_to_add_found = True
                    continue

            if (
                is_pid
                and not self._pid_surplus_is_stable(
                    profile_id, input_data.now
                )
            ):
                continue

            if weighted_debit_kw >= required_power_kw:
                devices_to_enable.append(profile_id)
                device_to_add_found = True
                continue

            required_difference_kw = profile.max_power_kw - weighted_debit_kw
            profiles_to_switch_off = self._switch_off_unprioritized_to_fit(
                profile_id, enabled_ids, required_difference_kw
            )
            if profiles_to_switch_off:
                for profile_id_to_switch_off in profiles_to_switch_off:
                    enabled_ids.remove(profile_id_to_switch_off)
                devices_to_enable.append(profile_id)
                device_to_add_found = True

        return self._output(
            weighted_debit_kw,
            devices_to_enable,
            battery_set_for_charging,
            solar_production_time,
            predicted_output_kwh,
        )

    def _refresh_deficit_timers(
        self,
        enabled_ids: list[str],
        current_debit_kw: float,
        now: datetime,
    ) -> None:
        active_groups = {
            self._profile_by_id[profile_id].device_group_id
            for profile_id in enabled_ids
        }
        for group_id in tuple(self._deficit_since):
            if group_id not in active_groups:
                self._deficit_since.pop(group_id)
        if current_debit_kw < 0:
            for group_id in active_groups:
                self._deficit_since.setdefault(group_id, now)
        elif current_debit_kw >= self.config.importing_power_threshold_kw:
            self._deficit_since.clear()

    def _refresh_surplus_timers(
        self,
        enabled_ids: list[str],
        weighted_debit_kw: float,
        now: datetime,
    ) -> None:
        active_groups = {
            self._profile_by_id[profile_id].device_group_id
            for profile_id in enabled_ids
        }
        pid_strategy = self.debit_strategy
        predicted_debit_kw = (
            pid_strategy.predicted_debit_kw
            if isinstance(pid_strategy, PIDControllerStrategy)
            else None
        )
        eligible_profile_ids: set[str] = set()
        for profile in self.profiles:
            if profile.profile_id in enabled_ids:
                continue
            if profile.device_group_id in active_groups:
                continue
            required_power_kw = (
                profile.max_power_kw + self.config.pid_enable_power_margin_kw
            )
            if (
                predicted_debit_kw is not None
                and weighted_debit_kw >= required_power_kw
                and predicted_debit_kw >= required_power_kw
            ):
                eligible_profile_ids.add(profile.profile_id)
                self._surplus_since.setdefault(profile.profile_id, now)
            else:
                self._surplus_since.pop(profile.profile_id, None)
        for profile_id in tuple(self._surplus_since):
            if profile_id not in eligible_profile_ids:
                self._surplus_since.pop(profile_id)

    def _pid_surplus_is_stable(
        self, profile_id: str, now: datetime
    ) -> bool:
        since = self._surplus_since.get(profile_id)
        return since is not None and now - since >= timedelta(
            minutes=self.config.pid_enable_stability_minutes
        )

    def _has_persistent_deficit(self, group_id: str, now: datetime) -> bool:
        since = self._deficit_since.get(group_id)
        return since is not None and now - since >= timedelta(
            minutes=self.config.pid_deficit_persistence_minutes
        )

    def _adjust_variable_power_modes(
        self, enabled_ids: list[str], current_debit_kw: float
    ) -> set[str]:
        """Quickly select a fitting mode for one currently active variable device."""
        for profile in reversed(self.profiles):
            if profile.profile_id not in enabled_ids:
                continue
            group_profiles = [
                candidate
                for candidate in self.profiles
                if candidate.device_group_id == profile.device_group_id
            ]
            if len(group_profiles) < 2:
                continue

            available_power_kw = current_debit_kw + profile.max_power_kw
            fitting_modes = [
                candidate
                for candidate in group_profiles
                if candidate.max_power_kw
                <= available_power_kw + self.config.power_fit_tolerance_kw
            ]
            if not fitting_modes:
                continue
            best_mode = max(
                fitting_modes,
                key=lambda mode: (
                    mode.max_power_kw,
                    mode.profile_id == profile.profile_id,
                ),
            )
            if best_mode.profile_id == profile.profile_id:
                continue

            enabled_ids[enabled_ids.index(profile.profile_id)] = (
                best_mode.profile_id
            )
            return {profile.device_group_id}
        return set()

    def _normalize_enabled_profile_ids(
        self, enabled_profile_ids: Sequence[str]
    ) -> list[str]:
        """Keep at most one mode enabled for each mutually exclusive device group."""
        normalized: list[str] = []
        enabled_groups: set[str] = set()
        for profile_id in enabled_profile_ids:
            profile = self._profile_by_id.get(profile_id)
            if profile is None or profile.device_group_id in enabled_groups:
                continue
            enabled_groups.add(profile.device_group_id)
            normalized.append(profile_id)
        return normalized

    def _predict_output(self, input_data: SolarInput) -> float | None:
        if (
            self.config.solar_peak_power_kw is None
            or self.config.battery_capacity_kwh is None
        ):
            return None
        predicted_kwh = self.predicted_output.predict_kwh(
            input_data, self.config.solar_peak_power_kw
        )
        if (
            isinstance(predicted_kwh, bool)
            or not isinstance(predicted_kwh, (int, float))
            or not math.isfinite(predicted_kwh)
            or predicted_kwh < 0
        ):
            raise ValueError(
                "Predicted solar output must be a finite non-negative number."
            )
        return float(predicted_kwh)

    def _has_battery_charge_shortfall(
        self, input_data: SolarInput, predicted_output_kwh: float | None
    ) -> bool:
        capacity_kwh = self.config.battery_capacity_kwh
        if predicted_output_kwh is None or capacity_kwh is None:
            return False
        required_kwh = (
            capacity_kwh
            * max(0.0, 100 - input_data.battery_soc_percent)
            / 100
            * self.config.battery_charge_safety_coefficient
        )
        return predicted_output_kwh < required_kwh

    def _shed_one_profile(self, enabled_ids: list[str]) -> None:
        for profile_id in reversed(self._profile_by_id):
            if profile_id not in enabled_ids:
                continue
            profile = self._profile_by_id[profile_id]
            lower_modes = [
                candidate
                for candidate in self.profiles
                if candidate.device_group_id == profile.device_group_id
                and candidate.max_power_kw < profile.max_power_kw
                and candidate.profile_id not in enabled_ids
            ]
            if lower_modes:
                next_mode = max(lower_modes, key=lambda mode: mode.max_power_kw)
                enabled_ids[enabled_ids.index(profile_id)] = next_mode.profile_id
            else:
                enabled_ids.remove(profile_id)
            return

    def _reassure_battery_charging_state(
        self,
        input_data: SolarInput,
        solar_production_time: bool,
        was_set_for_charging: bool,
    ) -> bool:
        if not solar_production_time:
            return True
        if was_set_for_charging:
            return (
                input_data.battery_soc_percent
                <= self.config.battery_charging_upper_percent
            )
        return (
            input_data.battery_soc_percent
            < self.config.battery_charging_lower_percent
        )

    def _is_solar_production_time(
        self,
        latitude: float,
        longitude: float,
        panel_tilt_degrees: float,
        now: datetime,
    ) -> bool:
        direct_sun_percent = panel_direct_sun_factor(
            latitude, longitude, panel_tilt_degrees, now
        ) * 100
        return direct_sun_percent >= self.config.minimum_panel_production_percent

    def _get_lower_power_mode(
        self, concerned_profile: DeviceProfile, available_power_kw: float
    ) -> str | None:
        lower_modes: list[DeviceProfile] = []
        for profile in self.profiles:
            if (
                profile.profile_id == concerned_profile.profile_id
                or profile.device_group_id != concerned_profile.device_group_id
                or profile.max_power_kw >= concerned_profile.max_power_kw
                or profile.max_power_kw
                > available_power_kw + self.config.power_fit_tolerance_kw
            ):
                continue
            lower_modes.append(profile)
        if not lower_modes:
            return None
        return max(lower_modes, key=lambda mode: mode.max_power_kw).profile_id

    def _switch_off_unprioritized_to_fit(
        self,
        concerned_profile_id: str,
        enabled_ids: list[str],
        required_difference_kw: float,
    ) -> list[str]:
        profiles_to_switch_off: list[str] = []
        for profile_id in reversed(self._profile_by_id):
            if profile_id == concerned_profile_id:
                break
            if profile_id in enabled_ids:
                profile = self._profile_by_id[profile_id]
                profiles_to_switch_off.append(profile_id)
                required_difference_kw -= profile.max_power_kw
            if required_difference_kw <= self.config.power_fit_tolerance_kw:
                return profiles_to_switch_off
        return []

    def _get_current_mode(
        self, concerned_profile: DeviceProfile, enabled_ids: list[str]
    ) -> tuple[str, DeviceProfile] | None:
        for profile in self.profiles:
            if (
                profile.profile_id in enabled_ids
                and profile.device_group_id == concerned_profile.device_group_id
            ):
                return profile.profile_id, profile
        return None

    @staticmethod
    def _output(
        weighted_debit_kw: float,
        enabled_ids: list[str],
        battery_set_for_charging: bool,
        solar_production_time: bool,
        predicted_output_kwh: float | None = None,
    ) -> SolarOutput:
        return SolarOutput(
            weighted_debit_kw=weighted_debit_kw,
            enabled_profile_ids=tuple(enabled_ids),
            battery_set_for_charging=battery_set_for_charging,
            solar_production_time=solar_production_time,
            predicted_output_kwh=predicted_output_kwh,
        )
