# HEMS Domain (Engine) Specification — Detailed (`-ai`)

> Source of truth: `custom_components/hems/engine/*` and `custom_components/hems/simulation.py`.
> The `engine` package has zero Home Assistant imports.

## 1. Module Map

| File | Responsibility |
| --- | --- |
| `engine/__init__.py` | Re-exports public models, engine, prediction classes, and strategy classes/factory |
| `engine/models.py` | Frozen slotted dataclasses: `AlgorithmConfig`, `DeviceProfile`, `DeviceOverride`, `StateInput`, `StateOutput` |
| `engine/engine.py` | `HemsEngine` stateful allocator (holds `_battery_set_for_charging` and `debit_strategy`) |
| `engine/strategies.py` | `DebitStrategy` protocol, `calculate_current_debit_kw`, `WeightedDebitStrategy`, `PIDControllerStrategy`, `create_debit_strategy` |
| `engine/solar.py` | NOAA-based solar position (`elevation`, `azimuth`), equator-facing panel direct-sun factor, binary-search horizon crossing refinement |
| `engine/prediction.py` | `PredictedOutput` protocol and `ClearSkyPredictedOutput` (5-minute trapezoidal integration to local midnight) |
| `simulation.py` | Full-day replay (`parse_simulation_datetime`, `simulate_day`) directly via `HemsEngine` |

## 2. Data Models & Validation (`engine/models.py`)

### 2.1 `AlgorithmConfig`

All numeric fields (except optional `solar_peak_power_kw` and `battery_capacity_kwh`) reject `bool`, non-numeric, and non-finite values.

| Field | Default | Constraint |
| --- | --- | --- |
| `debit_mean_weight` | `0.07` | `0..1` |
| `battery_enabled` | `False` | `bool` |
| `battery_charging_upper_percent` | `80` | `0..100`, `>= lower` |
| `battery_charging_lower_percent` | `60` | `0..100`, `<= upper` |
| `cutOffTimeBeforeSunset` | `2.0` | `0..24` |
| `solar_peak_power_kw` | `None` | `None` or finite `> 0` |
| `battery_capacity_kwh` | `None` | `None` or finite `> 0`; **required (non-`None`) when `battery_enabled=True`** |
| `power_fit_tolerance_kw` | `0.01` | `>= 0` |
| `debit_strategy` | `"pid"` | `"weighted"` or `"pid"` |
| `pid_kp` | `0.07` | `>= 0` |
| `pid_ki` | `0.002` | `>= 0` |
| `pid_kd` | `0.0` | `>= 0` |
| `pid_prediction_horizon_minutes` | `2.0` | `>= 0` |
| `pid_integral_limit_kw` | `10.0` | `>= 0` |
| `pid_max_decrease_kw_per_minute` | `0.15` | `>= 0` |
| `pid_max_increase_kw_per_minute` | `0.15` | `>= 0` |
| `pid_deficit_persistence_minutes` | `5.0` | `>= 0` |

### 2.2 `DeviceProfile`

- `profile_id: str`
- `device_group_id: str`
- `max_power_kw: float`

Profiles are ordered highest-to-lowest priority in the sequence passed to `HemsEngine`.

### 2.3 `DeviceOverride`

- `device_group_id: str`
- `enabled: bool`
- `profile_id: str | None`
- `expires_at: datetime` (compared via `override.expires_at > input_data.now`)

### 2.4 `StateInput`

Validates:
- `latitude` in `[-90, 90]`, finite, not `bool`
- `longitude` in `[-180, 180]`, finite, not `bool`
- `panel_tilt_degrees` in `[0, 90]`, finite, not `bool`
- `now` must be timezone-aware (`tzinfo is not None` and `utcoffset() is not None`)

Other fields: `export_to_grid_kw`, `import_from_grid_kw`, `battery_charging_kw`, `battery_discharging_kw`, `battery_soc_percent`, `previous_weighted_debit_kw`, `enabled_profile_ids: tuple[str, ...]`.

### 2.5 `StateOutput`

- `weighted_debit_kw: float`
- `enabled_profile_ids: tuple[str, ...]`
- `battery_set_for_charging: bool`
- `solar_production_time: bool`
- `predicted_output_kwh: float | None = None`

## 3. Solar Geometry & Clear-Sky Prediction

### 3.1 `engine/solar.py`

- `_solar_position(latitude, longitude, at)` converts `at` to UTC, computes Julian day / century, mean longitude, mean anomaly, eccentricity, equation of center, apparent longitude, corrected obliquity, declination, equation of time, solar minutes, hour angle, zenith, elevation (`90 - zenith`), and azimuth (`0..360`).
- `panel_direct_sun_factor(latitude, longitude, panel_tilt_degrees, at)`:
  - Returns `0.0` when `elevation <= 0`.
  - Assumes equator-facing panel: `panel_azimuth = 180` if `latitude >= 0` else `0`.
  - `factor = sin(el) * cos(tilt) + cos(el) * sin(tilt) * cos(az - panel_az)`, clamped to `[0.0, 1.0]`.
- `refine_horizon_crossing(start, end, latitude, longitude, time_zone, *, rising)`: binary search to `<= 1` second precision.

### 3.2 `engine/prediction.py`

- `ClearSkyPredictedOutput.predict_kwh(input_data, peak_power_kw)`:
  - If current solar elevation `<= 0`, returns `0.0`.
  - Integrates from `input_data.now` (in UTC) to next local midnight (`date + 1 day, time.min`, converted to UTC) in 5-minute steps using the trapezoidal rule:
    - `((current_factor + next_factor) / 2) * peak_power_kw * elapsed_hours`.
  - When `next_elevation <= 0`, refines the sunset crossing with `refine_horizon_crossing(..., rising=False)` and sets `next_factor = 0.0`.
- `HemsEngine._predict_output` skips prediction (returns `None`) unless `config.battery_enabled` is `True` and both `config.solar_peak_power_kw` and `config.battery_capacity_kwh` are non-`None`. Rejects non-finite, `bool`, or negative predicted values.

## 4. Debit Calculation & Strategies (`engine/strategies.py`)

### 4.1 Instantaneous Debit Formula

```python
def calculate_current_debit_kw(
    input_data: StateInput,
    battery_set_for_charging: bool,
    *,
    battery_enabled: bool = True,
) -> float:
    if not battery_enabled:
        return input_data.export_to_grid_kw - input_data.import_from_grid_kw
    battery_charging_diff = (
        input_data.battery_charging_kw
        if not battery_set_for_charging
        else 0
    )
    battery_charging_diff = max(battery_charging_diff, 0)
    return (
        input_data.export_to_grid_kw
        - input_data.import_from_grid_kw
        + battery_charging_diff
        - input_data.battery_discharging_kw
    )
```

Both `WeightedDebitStrategy.calculate` and `PIDControllerStrategy.calculate` pass `battery_enabled=config.battery_enabled`.

### 4.2 `WeightedDebitStrategy` (`debit_strategy = "weighted"`)

- `holds_on_transient_deficit = False`
- `delta = config.debit_mean_weight * (current_debit_kw - previous_debit_kw)`
- If `previous_debit_kw < 0`: `delta = current_debit_kw - previous_debit_kw` (immediate jump).
- `weighted = previous_debit_kw + delta`
- If `previous_debit_kw < 0 and weighted > 0`: `weighted = 0`.
- Round to `DEBIT_PRECISION_DIGITS` (`3`).
- Export floor (`_not_below_export`): if `input_data.export_to_grid_kw > 0`, returns `max(weighted, input_data.export_to_grid_kw)`.
- `update_deficit_state` is a no-op; `can_shed_group` always returns `True`.

### 4.3 `PIDControllerStrategy` (`debit_strategy = "pid"`)

- `holds_on_transient_deficit = True`
- Stateful fields: `_integral`, `_previous_error`, `_previous_measurement_kw`, `_last_current_debit_kw`, `_last_updated`, `_deficit_since: dict[str, datetime]`.
- If `previous_weighted_debit_kw < 0`: resets `_integral = 0.0`, `_previous_error = None`, `_previous_measurement_kw = None`, and treats `previous_debit_kw = 0.0`.
- `elapsed_minutes = 1.0` on first call; thereafter `max(1/60, (now - _last_updated).total_seconds() / 60)`.
- Trend prediction: if `_previous_measurement_kw is not None`:
  - `predicted = current + ((current - prev_measurement) / elapsed_minutes) * pid_prediction_horizon_minutes`
- `error = predicted - previous_debit_kw`
- `_integral = clamp(_integral + error * elapsed_minutes, -pid_integral_limit_kw, +pid_integral_limit_kw)`
- `derivative = 0.0` if `_previous_error is None` else `(error - _previous_error) / elapsed_minutes`
- `proposed = previous_debit_kw + kp * error + ki * _integral + kd * derivative`
- Slew clamp: `[previous_debit_kw - pid_max_decrease_kw_per_minute * elapsed_minutes, previous_debit_kw + pid_max_increase_kw_per_minute * elapsed_minutes]`.
- Rounds to `DEBIT_PRECISION_DIGITS` (`3`). Does **not** apply `_not_below_export`.
- Deficit persistence tracking:
  - `update_deficit_state(active_groups, config, now)`: drops inactive groups from `_deficit_since`. If `_last_current_debit_kw < 0`, sets `_deficit_since.setdefault(group_id, now)` for each active group. Else clears `_deficit_since`.
  - `can_shed_group(group_id, config, now)`: `True` iff group is in `_deficit_since` and `now - since >= timedelta(minutes=config.pid_deficit_persistence_minutes)`.

## 5. Allocation Algorithm (`engine/engine.py`)

`HemsEngine.__init__` initializes `_battery_set_for_charging = self.config.battery_enabled`, indexes `_profile_by_id` and `_profiles_by_group`, and creates the strategy via `create_debit_strategy` if none is injected.

### 5.1 Override Handling (`calculate`)

1. `active_overrides = [o for o in self.overrides if o.expires_at > input_data.now]`.
2. If none, calls `_calculate_automatically(input_data)` directly and stores `_battery_set_for_charging`.
3. Otherwise:
   - `locked_groups = frozenset(o.device_group_id for o in active_overrides)`.
   - Removes profiles belonging to `locked_groups` from both `candidate_profiles` and `enabled_profile_ids` before automatic calculation.
   - Re-adds `override.profile_id` for every active override with `override.enabled and override.profile_id is not None`.
   - Orders final `enabled_profile_ids` to match the order of `self.profiles`.
   - **Important:** `weighted_debit_kw`, `battery_set_for_charging`, `solar_production_time`, and `predicted_output_kwh` come solely from the automatic pass.

### 5.2 Automatic Pass (`_calculate_automatically`)

1. `solar_production_time`: `is_before_sunset_cutoff(latitude, longitude, now, config.cutOffTimeBeforeSunset)`.
2. `predicted_output_kwh`: optional clear-sky forecast (always `None` when `not config.battery_enabled`).
3. When `config.battery_enabled` is `False`:
   - `battery_charge_shortfall = False`
   - `battery_set_for_charging = False`
   - `battery_state_low = False`
4. When `config.battery_enabled` is `True`:
   - `battery_charge_shortfall`:
     - `False` if `predicted_output_kwh is None` or `battery_capacity_kwh is None`.
     - `required_kwh = battery_capacity_kwh * max(0.0, 100 - battery_soc_percent) / 100 * BATTERY_CHARGE_SAFETY_COEFFICIENT`.
     - `True` when `predicted_output_kwh < required_kwh`.
   - `battery_set_for_charging` hysteresis:
     - Outside `solar_production_time`: always `True`.
     - If previously `True`: stays `True` while `battery_soc_percent <= battery_charging_upper_percent`.
     - If previously `False`: switches to `True` when `battery_soc_percent < battery_charging_lower_percent`.
     - If `battery_charge_shortfall`: forced `True`.
   - `battery_state_low`: `battery_soc_percent <= battery_charging_lower_percent`.
5. Compute `weighted_debit_kw = debit_strategy.calculate(input_data, config, battery_set_for_charging)`.
6. Normalize `enabled_ids` via `_normalize_enabled_profile_ids`: drops unknown IDs and keeps at most one profile per `device_group_id` (first seen wins).
7. If `debit_strategy.holds_on_transient_deficit`, call `debit_strategy.update_deficit_state(active_groups, config, input_data.now)`.
8. **Branch A — `battery_charge_shortfall`:**
   - Calls `_shed_one_profile`: walks `candidate_profiles` in reverse, finds the first enabled profile, steps it down to its highest lower-power mode (ignoring `available_power_kw`) if one exists, otherwise removes it. Returns immediately.
9. **Branch B — `battery_state_low` (`soc <= battery_charging_lower_percent`) OR `weighted_debit_kw < 0`:**
   - If `holds_on_transient_deficit and not battery_state_low`: first calls `_adjust_variable_power_mode(candidate_profiles, enabled_ids, weighted_debit_kw)`; if it changes a mode, returns immediately.
   - Walks `candidate_profiles` in reverse. For the first enabled profile:
     - `available_power_kw = weighted_debit_kw + profile.max_power_kw`.
     - Looks for highest lower-power mode in the same group with `max_power_kw <= available_power_kw + power_fit_tolerance_kw`. If found, replaces in-place and breaks.
     - Else `should_shed = (weighted_debit_kw < 0 or battery_set_for_charging)`.
     - If `holds_on_transient_deficit and not battery_state_low and not can_shed_group(...)`, sets `should_shed = False`.
     - If `should_shed`, removes profile and breaks.
   - Returns after handling at most one profile.
10. **Branch C — Surplus (`not battery_state_low and weighted_debit_kw >= 0`):**
    - Walks `candidate_profiles` in priority order with `device_to_add_found = False`:
      - If `profile_id` is already in `enabled_ids`: keep it in `devices_to_enable`.
      - Else if `device_to_add_found`: skip (at most one profile added per step).
      - Else if the profile's group already has another enabled mode in `enabled_ids`: skip.
      - Else if `weighted_debit_kw >= profile.max_power_kw`: add it and set `device_to_add_found = True`.
      - Else compute `required_difference_kw = profile.max_power_kw - weighted_debit_kw` and call `_switch_off_unprioritized_to_fit`:
        - Walks `candidate_profiles` in reverse stopping before `concerned_profile_id`.
        - Accumulates enabled profiles' `max_power_kw` until `required_difference_kw <= power_fit_tolerance_kw`.
        - If sufficient, removes those lower-priority profiles from `enabled_ids`, adds `profile_id`, and sets `device_to_add_found = True`.
    - **Subtlety:** Because `devices_to_enable` only appends already-enabled profiles visited *before* `device_to_add_found`, note that profiles removed in `_switch_off_unprioritized_to_fit` are removed from `enabled_ids` (not `devices_to_enable`), and the loop skips everything after `device_to_add_found` is set (so already-enabled profiles *after* the newly added one are not appended to `devices_to_enable`).
    - If `not device_to_add_found and weighted_debit_kw >= 0`: runs `_adjust_variable_power_mode` (walks `candidate_profiles` in reverse; for the first enabled group with `>= 2` profiles, picks the highest-power mode `<= debit_kw + profile.max_power_kw + power_fit_tolerance_kw`; ties favor keeping the current profile).

## 6. Simulation (`simulation.py`)

Constants:
- `MAX_BATTERY_CHARGING_KW = 4.0`
- `DEFAULT_PV_PEAK_POWER_KW = 10.0`
- `MAX_EXTRA_LOAD_KW = 15.0`
- `WEATHER_PROFILES = ("cloudy", "partly_cloudy", "slightly_cloudy", "clear")`

### 6.1 `parse_simulation_datetime`

- `parse_simulation_datetime(test_date, test_time_hours, time_zone)`: strict `YYYY-MM-DD`, `0..24` hours (`24.0` maps to `00:00` of next day), rounds to nearest minute.

### 6.2 `simulate_day`

- Replays local midnight-to-midnight in 1-minute UTC increments.
- Uses `peak_power_kw = config.solar_peak_power_kw or 10.0`.
- When `config.battery_enabled` is `True`:
  - Requires `battery_capacity_kwh` (enforced by `AlgorithmConfig`) and a finite `battery_soc_percent` in `[0, 100]`.
  - Updates battery SOC every minute using energy balance (`kW / 60 / capacity * 100`), clamped to `[0, 100]`.
  - Populates `battery_soc_percent`, `battery_charging_kw`, and `battery_discharging_kw` in each sample, and `battery_charged_kwh`, `battery_discharged_kwh`, `starting_battery_soc_percent`, and `ending_battery_soc_percent` in `summary`.
- When `config.battery_enabled` is `False`:
  - `battery_soc_percent` is optional (`None` allowed; if provided, still validated to `[0, 100]`).
  - Surplus flows directly to `export_to_grid_kw` and deficit directly to `import_from_grid_kw` (`battery_charging_kw = 0`, `battery_discharging_kw = 0`).
  - Sample fields `battery_soc_percent`, `battery_charging_kw`, `battery_discharging_kw` and summary fields `battery_charged_kwh`, `battery_discharged_kwh`, `starting_battery_soc_percent`, `ending_battery_soc_percent` are set to `None`.
- Deterministic cloud RNG seeded with `test_date.toordinal()`.
- `_weather_multiplier` (clamped to `[0.08, 1.0]`):
  - `clear`: `1.0`
  - `slightly_cloudy`: `0.92 - 0.34 * exp(-((hour - 12.0) / 0.8)^2)`
  - `partly_cloudy`: `1.0` (`< 10.5`), `0.08 + 0.92 * r` (`10.5..13.5`), `0.5 + 0.3 * r` (`13.5..15`), `0.8` (`>= 15`)
  - `cloudy`: `0.05 + 0.55 * r^2`
- Synthetic load bumps added to `extra_load_kw`: `+1.5 kW` for `07 <= hour < 9`, `+2.5 kW` for `17 <= hour < 21`.
- Returns `date`, `weather_profile`, `battery_enabled`, `samples` (list of per-minute dicts), and `summary` (peak solar, imported/exported/charged/discharged kWh, start/end SOC, `profile_transitions`, `sunrise_time`, `sunset_cutoff_time`).
