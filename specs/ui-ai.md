# HEMS UI Specification — Detailed (`-ai`)

> Source of truth: `custom_components/hems/www/{constants,panel,priorities_tab,devices_tab,settings_tab,simulator_tab}.js`.
> Plain ES modules, vanilla Web Component with Shadow DOM (no build step, no external framework).

## 1. File Map

| File | Responsibility |
| --- | --- |
| `www/constants.js` | Shared constants (`DOMAIN`, `STATUS_EVENT`, `DAY_SIMULATION_STEP_MS`), settings field definitions, power unit maps, and inline `PANEL_STYLES` CSS |
| `www/panel.js` | `HemsPanel` custom element (`hems-panel`): lifecycle, WS calls, event subscription, tab routing, status card, loading/notice state |
| `www/priorities_tab.js` | `renderPriorities`: priority table, reorder, override submenu, add/remove preset |
| `www/devices_tab.js` | `renderDevices` → `renderVariableGroups`: group/preset/action editor + inline health warnings |
| `www/settings_tab.js` | `renderSettings`: form for global settings, location, sensor pickers, units, battery, and strategy-conditional algorithm fields |
| `www/simulator_tab.js` | `renderDryRun`: full-day simulation replay, SVG chart with playback cursor, replay scrubber, metrics, and device preview table |

## 2. Shell & State (`panel.js`)

- Registered as `customElements.define("hems-panel", HemsPanel)`.
- Loads config via `hems/get_config` on connect/when `hass` is set (guarded by `_started`).
- Subscribes to `hems_status_updated` via `hass.connection.subscribeEvents`. Updates matching entry fields (`enabled_profile_ids`, `enabled_device_power_kw`, `enabled`, `dry_run_mode`, `device_states`, `sensor_warnings`, `available = true`, `last_updated`). Calls `_render()` only when `entry.entry_id === this._selectedEntryId` and `_activeTab === "priorities"` (skipping re-render on `"devices"` so in-progress DOM edits are preserved; live state is still cached in memory on `this._entries`).
- Active tab persisted in `window.sessionStorage["hems_active_tab"]`; defaults to `"devices"` if unset. Switching entry resets `_activeTab` to `"priorities"`.
- Stops day simulation playback when leaving the `"dry-run"` tab, switching entries, or disconnecting.
- Full Shadow DOM re-render (`root.innerHTML = ...`) on `_render()` — state is kept on `panel` instance properties (`_settingsDraft`, `_expandedGroups`, `_expandedPresets`, `_openOverrideId`, `_overrideDurations`, `_dryRunInputs`, `_daySimulationResult`, etc.).
- `_statusCard()` (shown on Priorities & Devices tabs): checkbox `#main-automation-switch` toggles `settings.enabled` immediately via `hems/save_settings` (which reloads the entry) + formatted `last_updated` timestamp.
- Top toolbar: contains `#entry-selector` only (hidden when `< 2` entries). There are no **Refresh status** or **Add profile** buttons; live status updates arrive automatically via the `hems_status_updated` event whenever a tracked source sensor changes (or on the coordinator fallback interval).
- Notices: error banner when `enabled === false`, success banner when `dry_run_mode === true`, and error banner when `sensor_warnings.length > 0` (unavailable or invalid required source sensors).

## 3. Priorities Tab (`priorities_tab.js`)

- Columns: `Priority` (1-based index), `Preset` (`profile_id`), `Actions` (`Edit`, `Up`, `Down`).
- Active overrides filtered client-side (`expires_at > Date.now()`). Schedules a single `setTimeout` (`_overrideExpiryTimer`) to re-render when the earliest active override expires (capped at `2147483647` ms).
- Row styling:
  - Active override ON → `override-on-row` (green tint)
  - Active override OFF → `override-off-row` (red tint)
  - Enabled by automation (`enabled_profile_ids`, no active override) → `enabled-device-row` (green tint)
- Edit submenu (toggled per row via `_openOverrideId`):
  - Duration `<select>`: `1/5/10/20/30/40/50 min`, `1h..24h`. Default `"30"` (30 min). Stored per `profile_id` in `_overrideDurations`.
  - **On / Off buttons:** calls `hems/set_device_override` with `hours = Number(val) / 60`.
  - **Remove button:** removes entry from `devices` via `hems/save_devices`.
- Add preset bar: lists `<deviceId>_<preset>` from `variable_groups` (skipping `presets[0]`) not yet in `devices`. Appends `{ profile_id, device_group_id }` and calls `hems/save_devices`.
- **Up / Down:** swaps adjacent items in `_entry.devices` and calls `hems/save_devices`.

## 4. Devices Tab (`devices_tab.js`)

For the underlying group/preset/action schema, validation, and rename semantics, see [variable-device-group-ai.md](./variable-device-group-ai.md).

- Calls `renderVariableGroups(panel, content)`.
- Displays top-level error banner if `entity_warnings.length > 0`, appending unmatched warning messages (those without a matching `group_id` in `variable_groups`).
- **Add device form** (toggled by `_addingGroup`):
  - Auto-generates unique default `device_<n>`.
  - Optional `ha-entity-picker` (`allowCustomEntity = true`). If chosen, auto-populates `off` (`<domain>.turn_off` or `homeassistant.turn_off`) and `on` (`<domain>.turn_on` or `homeassistant.turn_on`, `max_power_kw: 1`).
- Each group renders as `<details>` (open state tracked in `_expandedGroups`), showing `⚠️ ` badge when warnings match `group_id`, preset count (excluding `"off"`), inline warning banner, and `Edit` (rename ID) / `Delete device` (with `window.confirm`) controls.
- Each preset renders as nested `<details>` (keyed as `${groupId}:${preset.name}` in `_expandedPresets`):
  - Fields: `Preset name`, `Max power (kW)`, dynamic list of action rows.
  - Each action row: `ha-entity-picker` (`allowCustomEntity = true`), service `<select>` populated dynamically from `hass.services[domain]` (retaining unknown existing value so edits don't lose it), optional JSON `Data` input (validated with `JSON.parse`; rejects non-objects/arrays), and `Remove action`.
  - Buttons: `Add action`, `Save preset`, `Remove preset`.
- Group-level `Add preset` appends `{ name: "preset_<n>", max_power_kw: 0, actions: [] }` and saves immediately.
- All saves call `hems/save_variable_groups`, then update local `_entries` with returned `devices` and `entity_warnings` without needing a separate reload.

## 5. Settings Tab (`settings_tab.js`)

- Form preserves in-progress edits across re-renders in `panel._settingsDraft`.
- Sections / fields:
  - Top-level: `override_duration_hours` (`min: 0`), `sensor_unavailable_timeout_seconds` (`min: 0`, `step: 1`), `dry_run_mode` checkbox.
  - **Location and panel tilt:** `latitude` (`-90..90`, optional), `longitude` (`-180..180`, optional), `panel_tilt_degrees` (`0..90`), `minimum_panel_production_percent`, `solar_peak_power_kw` (optional). Pre-fills `effective_coordinates` when blank; only sends non-`null` coordinates if edited or already explicitly set.
  - **Debit control strategy:** `<select>` for `weighted` / `pid`. Dynamically hides and un-requires inputs belonging to the inactive strategy.
    - `weighted`: `debit_mean_weight`.
    - `pid`: `pid_kp`, `pid_ki`, `pid_kd`, `pid_prediction_horizon_minutes`, `pid_integral_limit_kw`, `pid_max_decrease_kw_per_minute`, `pid_max_increase_kw_per_minute`, `pid_deficit_persistence_minutes`.
  - **Sensor entities** (each in its own fieldset with `ha-entity-picker` restricted to `domain: "sensor"`): `load_consumption_power`, `import_from_grid_power`, `export_to_grid_power`, `battery_charging_power`, `battery_discharging_power` (each with unit `<select>`: `auto`, `W`, `kW`; `auto` label updates live via `_detectPowerUnit`), and `state_of_charge` (with `state_of_charge_scale`).
  - **Battery:** `battery_charging_limit_kw`, `battery_state_threshold_percent`, `battery_charging_upper_percent`, `battery_charging_lower_percent`, `battery_capacity_kwh` (optional), `battery_charge_safety_coefficient`.
  - Remaining algorithm fields at top grid: `importing_power_threshold_kw`, `power_fit_tolerance_kw`, `debit_precision_digits` (`0..12`, step `1`).
- Submit converts numeric fields (`null` for blank optional fields) and calls `hems/save_settings`.

## 6. Simulator Tab (`simulator_tab.js`)

- Initializes `_dryRunInputs` once per `entry_id` with `extra_load_kw = 0`, `battery_soc_percent` from live HA SOC (fallback `50`), current local date, and `test_time_hours = 0`.
- Resets day simulation results when `entry_id` or `JSON.stringify({ devices, settings })` changes.
- **Two-column layout** (collapses to 1 column at `max-width: 960px`):
  - Left column: `#dry-run-devices` table (`Priority`, `Device profile`, `Group`, `Power (kW)`, `Preview`), power looked up from `variable_groups` presets; active rows use `.simulated-enabled-row`.
  - Right column:
    - Full-day weather selector (`clear`, `slightly_cloudy`, `cloudy`, `partly_cloudy`) + **Simulate full day** button (`hems/simulate_day`).
    - `#day-simulation-results`: sunset cutoff text + inline SVG chart (`viewBox="0 0 900 220"`, solar production polyline in `--primary-color`, debit controller polyline in `--warning-color`, vertical cursor line `[data-role="cursor"]` in `--error-color`).
    - Replay controls: `test_time_hours` cursor scrubber slider (`0..24`, 1-minute step, disabled until simulation results exist) and **Play full-day replay / Pause** button (`DAY_SIMULATION_STEP_MS = 1000 ms` per minute sample).
    - `#dry-run-results`: `<dl class="simulation-values">` with 10 metrics populated from the active day simulation sample.

## 7. Known Implementation Quirks (Do Not Assume Otherwise)

- **UI defaults & divergences:** See [variable-device-group-ai.md](./variable-device-group-ai.md#6-ui-defaults--known-divergences) for new-device/`Add preset` defaults and unguarded `presets[0]` UI controls.
- **Preserve dry-run signature (`panel.js`):** `_load({ preserveDryRun: true })` compares `{ devices, settings }` without `variable_groups`, though `simulator_tab.js` re-checks on render.
- **Live status on `devices` vs. `priorities`:** `hems_status_updated` does not re-render the **Devices** tab, so its status card timestamp and live banners (`enabled`, `dry_run_mode`, `sensor_warnings`) refresh only on the next save, tab switch, or reload. The **Priorities** tab still performs a full `_render()` on live ticks, which can reset focus inside its open override submenu.
- **Session state:** `hems_active_tab` is stored in `sessionStorage`; `_expandedGroups` and `_expandedPresets` live only in memory on the element instance.
