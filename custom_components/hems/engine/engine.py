"""Solar surplus smoothing and battery-aware consumer allocation."""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime
import math

from .models import (
    AlgorithmConfig,
    BATTERY_CHARGE_SAFETY_COEFFICIENT,
    DeviceOverride,
    DeviceProfile,
    StateInput,
    StateOutput,
)
from .prediction import ClearSkyPredictedOutput, PredictedOutput
from .solar import is_before_sunset_cutoff
from .strategies import DebitStrategy, create_debit_strategy


class HemsEngine:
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
        profiles_by_group: dict[str, list[DeviceProfile]] = defaultdict(list)
        for profile in self.profiles:
            profiles_by_group[profile.device_group_id].append(profile)
        self._profiles_by_group = {
            group_id: tuple(group_profiles)
            for group_id, group_profiles in profiles_by_group.items()
        }
        self._battery_set_for_charging = self.config.battery_enabled

    def calculate(self, input_data: StateInput) -> StateOutput:
        """Return the next allocation state for the supplied measurements."""
        active_overrides = [
            override
            for override in self.overrides
            if override.expires_at is None or override.expires_at > input_data.now
        ]
        if not active_overrides:
            result = self._calculate_automatically(input_data)
            self._battery_set_for_charging = result.battery_set_for_charging
            return result

        locked_groups = frozenset(
            override.device_group_id for override in active_overrides
        )
        automatic_ids = tuple(
            profile_id
            for profile_id in input_data.enabled_profile_ids
            if (
                self._profile_by_id.get(profile_id) is not None
                and self._profile_by_id[profile_id].device_group_id
                not in locked_groups
            )
        )
        automatic_result = self._calculate_automatically(
            replace(input_data, enabled_profile_ids=automatic_ids),
            locked_groups=locked_groups,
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
        return StateOutput(
            weighted_debit_kw=automatic_result.weighted_debit_kw,
            enabled_profile_ids=ordered_ids,
            solar_production_time=automatic_result.solar_production_time,
            battery_set_for_charging=automatic_result.battery_set_for_charging,
            predicted_output_kwh=automatic_result.predicted_output_kwh,
        )

    def _calculate_automatically(
        self,
        input_data: StateInput,
        locked_groups: frozenset[str] = frozenset(),
    ) -> StateOutput:
        candidate_profiles = (
            self.profiles
            if not locked_groups
            else tuple(
                profile
                for profile in self.profiles
                if profile.device_group_id not in locked_groups
            )
        )
        solar_production_time = self._is_solar_production_time(
            input_data.latitude,
            input_data.longitude,
            input_data.now,
        )
        predicted_output_kwh = self._predict_output(input_data)
        if self.config.battery_enabled:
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
        else:
            battery_charge_shortfall = False
            battery_set_for_charging = False
        weighted_debit_kw = self.debit_strategy.calculate(
            input_data, self.config, battery_set_for_charging
        )
        enabled_ids = self._normalize_enabled_profile_ids(
            input_data.enabled_profile_ids
        )
        holds_on_transient_deficit = (
            self.debit_strategy.holds_on_transient_deficit
        )
        if holds_on_transient_deficit:
            active_groups = {
                self._profile_by_id[profile_id].device_group_id
                for profile_id in enabled_ids
            }
            self.debit_strategy.update_deficit_state(
                active_groups, self.config, input_data.now
            )

        if battery_charge_shortfall:
            self._shed_one_profile(candidate_profiles, enabled_ids)
            return StateOutput(
                weighted_debit_kw=weighted_debit_kw,
                enabled_profile_ids=tuple(enabled_ids),
                battery_set_for_charging=battery_set_for_charging,
                solar_production_time=solar_production_time,
                predicted_output_kwh=predicted_output_kwh,
            )

        battery_state_low = self.config.battery_enabled and (
            input_data.battery_soc_percent
            <= self.config.battery_charging_lower_percent
        )
        if battery_state_low or weighted_debit_kw < 0:
            if holds_on_transient_deficit and not battery_state_low:
                if self._adjust_variable_power_mode(
                    candidate_profiles, enabled_ids, weighted_debit_kw
                ):
                    return StateOutput(
                        weighted_debit_kw=weighted_debit_kw,
                        enabled_profile_ids=tuple(enabled_ids),
                        battery_set_for_charging=battery_set_for_charging,
                        solar_production_time=solar_production_time,
                        predicted_output_kwh=predicted_output_kwh,
                    )
            for profile in reversed(candidate_profiles):
                profile_id = profile.profile_id
                if profile_id not in enabled_ids:
                    continue
                available_power_kw = weighted_debit_kw + profile.max_power_kw
                lower_mode_id = self._get_lower_power_mode(
                    profile, available_power_kw
                )
                if lower_mode_id is not None:
                    enabled_ids[enabled_ids.index(profile_id)] = lower_mode_id
                    break
                should_shed = (
                    weighted_debit_kw < 0 or battery_set_for_charging
                )
                if (
                    holds_on_transient_deficit
                    and not battery_state_low
                    and not self.debit_strategy.can_shed_group(
                        profile.device_group_id, self.config, input_data.now
                    )
                ):
                    should_shed = False
                if should_shed:
                    enabled_ids.remove(profile_id)
                    break
            return StateOutput(
                weighted_debit_kw=weighted_debit_kw,
                enabled_profile_ids=tuple(enabled_ids),
                battery_set_for_charging=battery_set_for_charging,
                solar_production_time=solar_production_time,
                predicted_output_kwh=predicted_output_kwh,
            )

        devices_to_enable: list[str] = []
        device_to_add_found = False
        for profile in candidate_profiles:
            profile_id = profile.profile_id
            if profile_id in enabled_ids:
                devices_to_enable.append(profile_id)
                continue
            if device_to_add_found:
                continue

            if self._get_current_mode(profile, enabled_ids) is not None:
                continue

            if weighted_debit_kw >= profile.max_power_kw:
                devices_to_enable.append(profile_id)
                device_to_add_found = True
                continue

            required_difference_kw = profile.max_power_kw - weighted_debit_kw
            profiles_to_switch_off = self._switch_off_unprioritized_to_fit(
                candidate_profiles,
                profile_id,
                enabled_ids,
                required_difference_kw,
            )
            if profiles_to_switch_off:
                for profile_id_to_switch_off in profiles_to_switch_off:
                    enabled_ids.remove(profile_id_to_switch_off)
                devices_to_enable.append(profile_id)
                device_to_add_found = True

        if not device_to_add_found:
            self._adjust_variable_power_mode(
                candidate_profiles, devices_to_enable, weighted_debit_kw
            )

        return StateOutput(
            weighted_debit_kw=weighted_debit_kw,
            enabled_profile_ids=tuple(devices_to_enable),
            battery_set_for_charging=battery_set_for_charging,
            solar_production_time=solar_production_time,
            predicted_output_kwh=predicted_output_kwh,
        )

    def _adjust_variable_power_mode(
        self,
        candidate_profiles: tuple[DeviceProfile, ...],
        enabled_ids: list[str],
        debit_kw: float,
    ) -> bool:
        """Select a fitting mode for one currently active variable device."""
        for profile in reversed(candidate_profiles):
            if profile.profile_id not in enabled_ids:
                continue
            group_profiles = self._profiles_by_group[profile.device_group_id]
            if len(group_profiles) < 2:
                continue

            available_power_kw = debit_kw + profile.max_power_kw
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
            return True
        return False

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

    def _predict_output(self, input_data: StateInput) -> float | None:
        if (
            not self.config.battery_enabled
            or self.config.solar_peak_power_kw is None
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
        self, input_data: StateInput, predicted_output_kwh: float | None
    ) -> bool:
        capacity_kwh = self.config.battery_capacity_kwh
        if predicted_output_kwh is None or capacity_kwh is None:
            return False
        required_kwh = (
            capacity_kwh
            * max(0.0, 100 - input_data.battery_soc_percent)
            / 100
            * BATTERY_CHARGE_SAFETY_COEFFICIENT
        )
        return predicted_output_kwh < required_kwh

    def _shed_one_profile(
        self,
        candidate_profiles: tuple[DeviceProfile, ...],
        enabled_ids: list[str],
    ) -> None:
        for profile in reversed(candidate_profiles):
            profile_id = profile.profile_id
            if profile_id not in enabled_ids:
                continue
            lower_mode_id = self._get_lower_power_mode(profile)
            if lower_mode_id is not None:
                enabled_ids[enabled_ids.index(profile_id)] = lower_mode_id
            else:
                enabled_ids.remove(profile_id)
            return

    def _reassure_battery_charging_state(
        self,
        input_data: StateInput,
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
        now: datetime,
    ) -> bool:
        return is_before_sunset_cutoff(
            latitude, longitude, now, self.config.cutOffTimeBeforeSunset
        )

    def _get_lower_power_mode(
        self,
        concerned_profile: DeviceProfile,
        available_power_kw: float | None = None,
    ) -> str | None:
        max_allowed_kw = (
            None
            if available_power_kw is None
            else available_power_kw + self.config.power_fit_tolerance_kw
        )
        lower_modes = [
            profile
            for profile in self._profiles_by_group[
                concerned_profile.device_group_id
            ]
            if profile.profile_id != concerned_profile.profile_id
            and profile.max_power_kw < concerned_profile.max_power_kw
            and (
                max_allowed_kw is None or profile.max_power_kw <= max_allowed_kw
            )
        ]
        if not lower_modes:
            return None
        return max(lower_modes, key=lambda mode: mode.max_power_kw).profile_id

    def _switch_off_unprioritized_to_fit(
        self,
        candidate_profiles: tuple[DeviceProfile, ...],
        concerned_profile_id: str,
        enabled_ids: list[str],
        required_difference_kw: float,
    ) -> list[str]:
        profiles_to_switch_off: list[str] = []
        for profile in reversed(candidate_profiles):
            profile_id = profile.profile_id
            if profile_id == concerned_profile_id:
                break
            if profile_id in enabled_ids:
                profiles_to_switch_off.append(profile_id)
                required_difference_kw -= profile.max_power_kw
            if required_difference_kw <= self.config.power_fit_tolerance_kw:
                return profiles_to_switch_off
        return []

    def _get_current_mode(
        self, concerned_profile: DeviceProfile, enabled_ids: list[str]
    ) -> tuple[str, DeviceProfile] | None:
        for profile in self._profiles_by_group[
            concerned_profile.device_group_id
        ]:
            if profile.profile_id in enabled_ids:
                return profile.profile_id, profile
        return None
