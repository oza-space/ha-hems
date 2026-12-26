# HEMS Infrastructure & Configuration Specification — Detailed (`-ai`)

> Source of truth: `custom_components/hems/{__init__,const,config_flow,manifest.json,strings.json,coordinator,actuator,device_config,device_storage,settings,panel}.py` and `hems_config.yaml`.

## 1. Component Metadata & Lifecycle

### 1.1 Constants (`const.py`) & Manifest (`manifest.json`)

- `DOMAIN = "hems"`, `version = "1.0.1"`, `iot_class = "local_push"`, `single_config_entry = true`, `config_flow = true`.
- `dependencies`: `["http", "panel_custom", "websocket_api"]`, `requirements`: `[]`.
- `PLATFORMS = []` (no HA entity platforms created).
- `UPDATE_COOLDOWN_SECONDS = 10` (debouncer cooldown, `immediate=False`).
- `FALLBACK_UPDATE_SECONDS = 30` (coordinator `update_interval`).
- `STATUS_UPDATE_EVENT = "hems_status_updated"`.
- `PANEL_URL_PATH = "hems"`, `PANEL_WEB_COMPONENT = "hems-panel"`, `PANEL_STATIC_URL = "/hems_static"`.
- `INTEGRATION_CONFIG_FILENAME = "hems_config.yaml"`, `INTEGRATION_CONFIG_VERSION = 1`.

### 1.2 Config Flow (`config_flow.py`)

- `HemsConfigFlow(ConfigFlow, domain="hems")`, `VERSION = 1`.
- `async_step_user` immediately creates an entry titled `"Home Energy Management System"` with `data={}`. All configuration is managed in the panel / YAML.

### 1.3 Setup, Reload, Unload, Remove (`__init__.py`)

- `async_setup_entry`:
  1. Calls `async_load_or_migrate_device_config(hass, configEntry)` -> `(settings, devices, variable_groups, device_overrides, _warnings)`.
  2. Instantiates `HemsCoordinator(hass, configEntry, settings=..., profiles=..., variable_groups=..., device_overrides=...)`.
  3. Calls `await coordinator.async_config_entry_first_refresh()` then `coordinator.async_track_sources()`.
  4. Stores `HemsRuntimeData(coordinator)` on `configEntry.runtime_data` and registers `_async_update_listener`.
  5. Registers coordinator in `hass.data["hems"]["coordinators"][entry_id]`.
  6. Calls `await async_register_panel(hass)`.
- `_async_update_listener`: reloads the config entry under `reloading = True`.
- `async_unload_entry`: shuts down coordinator and removes it from `hass.data["hems"]["coordinators"]`.
- `async_remove_entry`: removes the sidebar panel when no coordinators remain loaded.

## 2. Coordinator & Sensor Ingestion (`coordinator.py`)

- Subclasses `TimestampDataUpdateCoordinator[CoordinatorState]` with `always_update=True`.
- Resolves `(latitude, longitude)` once at `__init__` via `resolve_coordinates(...)`.
- Chooses actuator at `__init__`: `SimulatedActuator()` if `dry_run_mode` else `HomeAssistantActuator(hass)`.
- Tracks state changes for `list(settings["sensor_entities"].values())` via `async_track_state_change_event`, requesting a debounced refresh on each change.
- **Sensor reading & degraded-sensor handling:**
  - Missing, `"unknown"`, `"unavailable"`, or non-float states return `None` from `getSensorValue` / `getPowerSensorValueKw`.
  - `_read_required_sensors()` reads all 5 tracked sensors (`import_from_grid_power`, `export_to_grid_power`, `battery_charging_power`, `battery_discharging_power`, `state_of_charge`) and collects any missing/invalid entity IDs.
  - While any required sensor is unavailable:
    - Records `_sensors_unavailable_since` on first failure and populates `sensor_warnings`.
    - **Transient window (`elapsed < sensor_unavailable_timeout_seconds`, default `300` s):** skips engine calculation and actuation, preserving `self.data` and PID state.
    - **Persistent failure (`elapsed >= sensor_unavailable_timeout_seconds`):** sheds all managed devices once (`actuator.apply(profiles, [], previous_enabled_profile_ids, ...)`), clears `enabled_profile_ids` / `enabled_device_power_kw`, and appends a UI warning while continuing to probe on each refresh interval / sensor change until recovery.
  - Once all required sensors return valid values again, `_sensors_unavailable_since`, `_sensors_shed_triggered`, and `sensor_warnings` reset and normal calculation resumes.
  - `getPowerSensorValueKw(entity_id, configured_unit)`:
    - Explicit `"W"` → `* 0.001`, `"kW"` → `* 1.0`.
    - `"auto"` → looks up `sensor.attributes["unit_of_measurement"]` in `_DETECTED_POWER_UNIT_SCALES` (`mW: 1e-6`, `W/w: 1e-3`, `kW/kw/KW: 1.0`, `MW: 1000.0`). Unrecognized unit logs one warning per `(entity_id, unit)` and assumes `W` (`0.001`).
  - `state_of_charge` uses `getSensorValue(entity_id, settings["state_of_charge_scale"])`.
  - **Note:** `load_consumption_power` is tracked in settings validation, but `_async_update_data()` does **not** read or pass it to `StateInput`.
- **Startup state reconciliation (`actuator.py` + `coordinator.py`):**
  - On enabled `_async_update_data()` ticks where required sensors are healthy (or right before shedding all devices after a persistent outage timeout; tracked per group via `_pending_reconcile_group_ids`, skipped in `dry_run_mode`), `reconcile_group_states(hass, profiles, variable_groups, group_ids=...)` inspects live HA entity states using `action_matches_state(hass, action_def)` (the same matching helper reused by `HomeAssistantActuator._execute_device_action`, including `climate.turn_on` matching any non-`off` known state).
  - For each group, configured non-off presets (`presets[1:]`) whose actions all match live HA state are candidates. The single most specific match (highest action count) is restored into `enabled_profile_ids` and `enabled_device_power_kw`; exact ties log a warning and are skipped. Groups whose preset entities are still `unknown`/`unavailable` remain pending and are retried on subsequent ticks.
- **Disabled behavior (`not self.enabled`):** Skips sensor reads, engine calculation, and actuation; still updates `last_successful_update` and fires `hems_status_updated` with existing state.
- **Live update & concurrency control:**
  - `self._update_lock = asyncio.Lock()` serializes `_async_update_data()`, `async_apply_manual_override(...)`, and `async_apply_manual_action(...)` so scheduled/sensor refreshes and manual commands never interleave actuator calls.
  - `update_overrides(overrides)`: replaces `self._engine.overrides` in-place (preserves engine & PID state).
  - `update_profiles(profiles, variable_groups=None, device_overrides=None)`: rebuilds `self._engine` and refreshes the cached `self._preset_power` map (resets engine & PID state).
  - `_apply_group_action_unlocked(profile_id, enabled)`: actuates only the target device group (with fallback `previous_enabled_profile_ids = [profile_id]` on manual OFF so `off` actions still run if the group was inactive), merges returned states into `self.device_states` (preventing `SimulatedActuator` from wiping unrelated groups), updates `enabled_profile_ids` and recomputes `enabled_device_power_kw` via `_sum_enabled_power(...)`, and emits `hems_status_updated` using `self.last_successful_update or dt_util.now()`.
  - `async_apply_manual_override(profile_id, enabled, overrides)`: validates `profile_id` before mutating overrides, updates overrides, and calls `_apply_group_action_unlocked(...)` under `_update_lock`.
  - `async_apply_manual_action(profile_id, enabled)`: calls `_apply_group_action_unlocked(...)` under `_update_lock`.
- **Event payload (`hems_status_updated`):**
  ```json
  {
    "entry_id": "...",
    "enabled": true,
    "enabled_profile_ids": ["..."],
    "enabled_device_power_kw": 0.0,
    "dry_run_mode": false,
    "device_states": {},
    "sensor_warnings": [],
    "last_updated": "ISO-8601"
  }
  ```

## 3. Direct Domain Engine Integration (`coordinator.py` & `simulation.py`)

- `HemsCoordinator` and `simulation.py` call `HemsEngine.calculate(StateInput(...))` directly (the legacy `api.py` adapter was removed).
- `HemsCoordinator._build_engine()` caches `self._preset_power = build_preset_power_map(self.variable_groups)`, maps each configured profile to `DomainDeviceProfile(profile_id, device_group_id, max_power_kw=...)`, and converts overrides via `_to_domain_overrides(...)`.
- `CoordinatorState` holds `weighted_debit_kw`, `battery_set_for_charging`, `solar_production_time`, `enabled_profile_ids`, and `enabled_device_power_kw` (summed via `_sum_enabled_power`).

## 4. Configuration Schema, Validation & Persistence

### 4.1 Standalone YAML File (`device_storage.py`)

Path: `<HA config dir>/hems_config.yaml`. Written atomically via temp file (`hems_config.yaml.tmp`) + `os.replace`.

```yaml
version: 1
settings:
  enabled: true
  power_units:
    load_consumption_power: auto   # auto | W | kW
    import_from_grid_power: auto
    export_to_grid_power: auto
    battery_charging_power: auto
    battery_discharging_power: auto
  state_of_charge_scale: 1.0
  override_duration_hours: 0.5
  sensor_unavailable_timeout_seconds: 300.0
  dry_run_mode: false
  latitude: 50.0                   # null or float (-90..90)
  longitude: 0.0                   # null or float (-180..180)
  panel_tilt_degrees: 32.0
  sensor_entities:
    load_consumption_power: sensor.tpj2bm207x_load_consumption_power
    import_from_grid_power: sensor.tpj2bm207x_import_from_grid_power
    export_to_grid_power: sensor.tpj2bm207x_export_to_grid_power
    battery_charging_power: sensor.tpj2bm207x_battery_charging_power
    battery_discharging_power: sensor.tpj2bm207x_battery_discharging_power
    state_of_charge: sensor.tpj2bm207x_state_of_charge
  algorithm:
    importing_power_threshold_kw: 0.1
    battery_charging_limit_kw: 1.5
    battery_state_threshold_percent: 30.0
    battery_charging_upper_percent: 80.0
    battery_charging_lower_percent: 60.0
    minimum_panel_production_percent: 30.0
    solar_peak_power_kw: 14.0      # null or > 0
    battery_capacity_kwh: 7.5      # null or > 0
    battery_charge_safety_coefficient: 2.0
    power_fit_tolerance_kw: 0.01
    debit_controllers:
      debit_strategy: pid          # weighted | pid
      debit_precision_digits: 3
      weighted:
        debit_mean_weight: 0.07
      pid:
        pid_deficit_persistence_minutes: 5.0
        pid_integral_limit_kw: 10.0
        pid_kd: 0.0
        pid_ki: 0.002
        pid_kp: 0.04
        pid_max_decrease_kw_per_minute: 0.15
        pid_max_increase_kw_per_minute: 0.15
        pid_prediction_horizon_minutes: 2.0
devices:
  # See variable-device-group-ai.md#13-yaml-shape-devices-section-of-hems_configyaml
  variable_groups: [...]
  priorities: [...]
```

### 4.2 Flattening / Nesting of Debit Controllers

- On load: `_flatten_debit_controllers` moves `algorithm.debit_controllers.{debit_strategy, debit_precision_digits}`, `weighted.*`, and `pid.*` into the flat `settings["algorithm"]` dict matching `AlgorithmConfig`.
- On save: `_nest_debit_controllers` moves `debit_strategy`, `debit_precision_digits`, `debit_mean_weight`, and all `pid_*` keys back under `algorithm.debit_controllers`.

### 4.3 Lenient Loading & Legacy Migration

- If `hems_config.yaml` exists, it always takes precedence over `config_entry.options`.
- YAML read/parse errors never raise on startup; they produce `warnings` (`scope: "file"`, codes `yaml_read_error`, `invalid_yaml_root`, `invalid_settings`, `invalid_devices_list`, `invalid_groups_list`).
- Also accepts legacy flat `priorities` / `devices` (list) / `variable_groups` at root level when `devices` is not a dict.
- Normalizers (`_normalize_device_lenient`, `_normalize_group_lenient`, `_normalize_action_lenient`) avoid dropping or crashing on malformed items.
- Invalid `settings` in YAML falls back to `get_settings(config_entry.options)` with a warning.
- If `hems_config.yaml` does not exist, reads legacy `config_entry.options` (`settings`, `devices`, `variable_groups`), writes them to `hems_config.yaml`, and logs failure without blocking startup.

### 4.4 Entity Health Checks (`check_entity_health`)

Non-fatal warning codes for `group`, `preset`, `action`, and `device` scopes are defined in [variable-device-group-ai.md](./variable-device-group-ai.md#4-non-fatal-health-checks-device_storagepy).

### 4.5 Validation (`device_config.py` & `settings.py`)

- **Variable Device Groups, Profiles & Preset IDs:** See [variable-device-group-ai.md](./variable-device-group-ai.md#2-save-time-validation-device_configpy).
- **Overrides (`validate_device_overrides`, `filter_valid_device_overrides`, `set_device_override`, `update_overrides_for_group_changes`):**
  - Stored in `hems_config.yaml` under `device_overrides` (migrated from legacy `config_entry.options["device_overrides"]` if absent).
  - Invalid entries are dropped individually with warnings on load rather than invalidating the whole list.
  - At most one override per `device_group_id`; `group_id` must exist in configured profiles.
  - Enabled overrides require a configured `profile_id` belonging to that group; disabled overrides normalize `profile_id` to `None`.
  - `expires_at` must be timezone-aware ISO-8601 (normalized to UTC on validation).
  - `set_device_override` prunes expired overrides and replaces any existing override for the same group.
  - `update_overrides_for_group_changes` renames or prunes overrides atomically when groups or presets change.
- **Settings (`validate_settings`, `resolve_coordinates`):**
  - Enforces all `AlgorithmConfig` constraints, finite positive `state_of_charge_scale` and `override_duration_hours`, finite non-negative `sensor_unavailable_timeout_seconds`, `panel_tilt_degrees` in `[0, 90]`, and `latitude`/`longitude` both set or both `None`.
  - `resolve_coordinates` priority: explicit `(lat, lon)` in settings → HA `(hass.config.latitude, hass.config.longitude)` if valid and not `(0, 0)` → zoneinfo `zone.tab` / `zone1970.tab` lookup by `time_zone_id` → `(0.0, standard_offset_lon)`.

## 5. Actuation Layer (`actuator.py`)

Transition resolution, `HomeAssistantActuator` idempotency/per-profile error reporting, and the uniform `profile_id`-only return contract shared by both `HomeAssistantActuator` and `SimulatedActuator` are defined in [variable-device-group-ai.md](./variable-device-group-ai.md#5-actuation-transition--idempotency-rules-actuatorpy). `action_matches_state(hass, action_def)` is shared between idempotent service skipping and `reconcile_enabled_profile_ids(...)` on startup.

## 6. Panel Registration & WebSocket API (`panel.py`)

- Serves `custom_components/hems/www` at `/hems_static` with `cache_headers=False`.
- Registers custom panel at `/hems` (`webcomponent_name="hems-panel"`, `require_admin=True`, `module_url="/hems_static/panel.js?v=<sha256[:12]>"`).
- All commands use `probatio` for schema keys and require `@websocket_api.require_admin`.

| Command Type | Key Request Fields | Behavior & Response |
| --- | --- | --- |
| `hems/get_config` | — | Returns `{"entries": [...]}` with `entry_id`, `title`, `devices`, `variable_groups`, `entity_warnings`, `sensor_warnings`, `devices_yaml_path`, `settings`, `effective_coordinates`, `device_overrides`, `enabled_profile_ids`, `enabled_device_power_kw`, `enabled`, `dry_run_mode`, `device_states`, `available`, `last_updated`. |
| `hems/refresh_status` | `entry_id` | Schedules `coordinator.async_request_refresh()`. Returns `{}`. |
| `hems/save_devices` | `entry_id`, `devices` | Strict validates profiles & group refs (warns on unknown, rejects `off`), writes YAML, calls `coordinator.update_profiles(profiles)`, schedules refresh. Returns `{}`. |
| `hems/save_variable_groups` | `entry_id`, `variable_groups` | Strict validates groups, handles group renames/deletions and removed presets (see [variable-device-group-ai.md](./variable-device-group-ai.md#3-rename--delete-semantics-panelpy)), writes YAML, calls `coordinator.update_profiles(profiles, groups)`, schedules refresh. Returns `{"entity_warnings": ..., "devices": ...}`. |
| `hems/save_settings` | `entry_id`, `settings` | Merges into `coordinator.settings`, validates, writes YAML, **reloads the config entry** (resets PID state). Returns `{}`. |
| `hems/set_device_override` | `entry_id`, `profile_id`, `enabled`, `hours` | Validates override, writes YAML first, calls `coordinator.async_apply_manual_override(...)` under the update lock (updates overrides and syncs target group state without resetting PID state), schedules refresh. Returns `{}`. |
| `hems/apply_device_action` | `entry_id`, `profile_id`, `enabled` | Calls `coordinator.async_apply_manual_action(...)` under the coordinator update lock (updates live state without creating an override or changing priorities; the next scheduled tick may revert it). Returns `{}`. |
| `hems/simulate_day` | `entry_id`, `test_date`, `weather_profile`, `battery_soc_percent`, `extra_load_kw?` | Runs `simulate_day` **without** overrides. Returns `date`, `weather_profile`, `samples`, `summary`. |

Error codes returned: `entry_not_loaded`, `entry_not_found`, `invalid_format`, `invalid_config`, `invalid_override`, `profile_not_found`, `invalid_simulation`.
