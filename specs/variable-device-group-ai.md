# Variable Device Group Specification — Detailed (`-ai`)

> Single source of truth for Variable Device Groups, presets, actions, priority entries, entity health checks, and actuator transitions.
> Code: `custom_components/hems/{device_config,device_storage,actuator}.py`, `panel.py` (`hems/save_devices`, `hems/save_variable_groups`), `www/{devices_tab,priorities_tab}.js`.
> For integration lifecycle, `settings`, `hems_config.yaml` loading/migration, `device_overrides`, and the full WebSocket API, see [infrastructure-config-ai.md](./infrastructure-config-ai.md). For pure-Python allocation rules, see [domain-ai.md](./domain-ai.md).

## 1. Data Model (`device_config.py`)

### 1.1 TypedDict Schemas

| Type | Fields | Notes |
| --- | --- | --- |
| `VariableDeviceGroup` | `deviceId: str`, `presets: list[GroupPreset]` | No group-level `enabled` flag. Accepts legacy `id` key on read (`get_group_id`). |
| `GroupPreset` | `name: str`, `actions: list[DeviceAction]`, `max_power_kw?: float` | `presets[0].name` must be `"off"` (`RESERVED_OFF_PRESET_NAME`). `max_power_kw` is omitted on `"off"` and defaults to `0` on save if omitted/`None`. |
| `DeviceAction` | `action: str`, `target: { entity_id: str }`, `data?: dict[str, Any]` | `data` must be a `dict` when present. |
| `DeviceProfile` (`priorities[]`) | `profile_id: str`, `device_group_id: str` | No `enabled` field. Presence in `priorities` means scheduled. |

### 1.2 Preset ID Format & Helpers

- Format: `format_preset_id(device_id, preset_name)` → `<deviceId>_<name>`.
- Power lookup: `build_preset_power_map(variable_groups)` maps `<deviceId>_<name>` → `float(max_power_kw)` for finite values `>= 0`, skipping `"off"`.
- Parsing: `parse_preset_id` / `parse_group_profile_id` iterates `variable_groups` in list order and returns the first `(group_id, preset_name)` where `preset_id.startswith(f"{group_id}_")`.
- **Quirk:** Cross-group concatenated ID collisions (e.g., `a` + `b_c` vs. `a_b` + `c`) are not checked on save, and prefix ordering matters.

### 1.3 YAML Shape (`devices:` section of `hems_config.yaml`)

```yaml
devices:
  variable_groups:
    - deviceId: car
      presets:
        - name: "off"
          actions:
            - action: switch.turn_off
              target:
                entity_id: switch.ev_charger
        - name: "1"
          max_power_kw: 1.4
          actions:
            - action: number.set_value
              target:
                entity_id: number.ev_charger_current
              data:
                value: 6
            - action: switch.turn_on
              target:
                entity_id: switch.ev_charger
  priorities:
    - profile_id: car_1
      device_group_id: car
```

## 2. Save-Time Validation (`device_config.py`)

Regexes: `_ACTION_NAME_RE = _ENTITY_ID_RE = ^([a-z_]+)\.([a-z0-9_]+)$`.

- **`validate_variable_groups(value)`:**
  - Must be a `list` of `dict`s.
  - Unique, non-empty `deviceId` (accepts legacy `id`).
  - `len(presets) >= 2`; `presets[0].name == "off"`; no preset at `index > 0` may use `"off"`; unique non-empty `name` per group.
  - Enabled presets (`index > 0`): `max_power_kw` must be finite, non-negative, non-`bool` (defaults to `0` if missing/`None`).
  - `actions` defaults to `[]` if `None` (empty lists are **allowed** on save).
  - When non-empty, `action` and `target.entity_id` must match the regex above; `data` must be a `dict` if provided.
- **`validate_device_profiles(value)`:**
  - Must be a `list` of `dict`s with unique non-empty `profile_id` and non-empty `device_group_id`.
- **`validate_device_profiles_against_groups(profiles, variable_groups)`:**
  - Rejects selecting reserved `"off"` preset (`DeviceConfigurationError`).
  - Logs warnings (does **not** raise) for unknown groups or presets.

## 3. Rename & Delete Semantics (`panel.py`)

In `hems/save_variable_groups`:
- **Group rename:** Detected positionally only when `len(old_groups) == len(groups)` and `old_id != new_id`. Rewrites matching `device_group_id` and `profile_id` prefixes (`old_id` or `old_id_*`) in `priorities`.
- **Group deletion:** Drops priority entries whose `device_group_id` matches or whose `profile_id` starts with `<deleted_id>_`.
- **Preset removal / rename:** Any preset name in `old_preset_names - new_preset_names` is added to `deleted_preset_ids` (`f"{old_id}_{removed_name}"`) and its priority entry is **removed**. Renaming a preset does **not** automatically rewrite `priorities[].profile_id`.

## 4. Non-Fatal Health Checks (`device_storage.py`)

`check_entity_health(hass, devices, variable_groups)` returns warning dicts (`scope`, `code`, `message`, plus contextual IDs):

| Scope | Code | Condition |
| --- | --- | --- |
| `group` | `missing_presets` | `len(presets) < 2` |
| `preset` | `invalid_off_preset` | `presets[0].name != "off"` |
| `preset` | `empty_actions` | `actions` missing or empty |
| `action` | `invalid_action` | Empty or fails `_ACTION_NAME_RE` |
| `action` | `invalid_entity_id` | Empty or fails `_ENTITY_ID_RE` |
| `action` | `missing_entity` | `hass.states.get(entity_id) is None` |
| `device` | `unknown_preset` | Doesn't match any configured group preset |
| `device` | `reserved_off_preset` | Priority references `"off"` preset |
| `device` | `unknown_group` | Group not defined |

File-level warnings (`scope: "file"`) are documented in [infrastructure-config-ai.md](./infrastructure-config-ai.md#43-lenient-loading--legacy-migration).

## 5. Actuation Transition & Idempotency Rules (`actuator.py`)

### 5.1 `_resolve_group_transitions`

Parses `previous_enabled_profile_ids` and `enabled_profile_ids` via `parse_group_profile_id`. Emits `(group, prev_preset, active_preset)` **only** for groups where at least one of `prev_preset` or `active_preset` is non-`None`.

### 5.2 `HomeAssistantActuator`

- `active_preset is not None` (turning ON or switching preset): executes **only** `active_preset["actions"]` in order.
- `active_preset is None` and `prev_preset is not None` (turning OFF): executes `group["presets"][0]["actions"]` in order.
- Idempotency (checked **only** when `hass.states.get(entity_id)` exists and state is not `"unknown"`/`"unavailable"`):
  - `turn_on` → skip if `state == "on"` (or `state != "off"` for `climate` domain)
  - `turn_off` → skip if `state == "off"`
  - `set_value` → skip if float-equal (fallback string-equal) to `data["value"]`
  - `select_option` → skip if `state == str(data["option"])`
  - `set_hvac_mode` → skip if `state == str(data["hvac_mode"])`
- When an entity is missing, `"unknown"`, or `"unavailable"`, the service call is still attempted (no skip/warning).
- Calls `hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=False)`; exceptions are caught and logged via `_LOGGER.exception`, continuing with remaining actions and recording the error message on affected profiles (`enabled_set | prev_set`) in that group.
- Returns `{profile_id: {"enabled": bool, "simulated": False, "applied": bool, ...}}` (no group-level keys; adds `"error": str` when `applied` is `False`).

### 5.3 `SimulatedActuator`

- Records intended actions into `self.actions` without calling HA services.
- Returns `{profile_id: {"enabled": bool, "simulated": True, "applied": True}}` (no group-level keys, matching `HomeAssistantActuator`).

## 6. UI Defaults & Known Divergences

- **New device creation (`devices_tab.js`):** Entity picker is optional (`allowCustomEntity = true`). Creates `presets[0]` (`"off"`) and `presets[1]` (`"on"`, `max_power_kw: 1`). If entity is chosen, uses `<domain>.turn_off` / `<domain>.turn_on` (fallback `homeassistant.turn_off` / `turn_on`); else `actions: []`.
- **Add preset (`devices_tab.js`):** Appends `{ name: "preset_<n>", max_power_kw: 0, actions: [] }` and saves immediately.
- **`presets[0]` UI protection:** Currently renders the same editable `name`, `max_power_kw`, and `Remove preset` controls for all presets including `"off"`; backend validation rejects invalid saves.
- **Warning badges:** `devices_tab.js` shows `⚠️` on the collapsed group summary and a group-level notice (not per action row). `priorities_tab.js` matches exact `w.profile_id` or `w.group_id === profile.device_group_id` (matching group-level, `"off"` preset, and matching `<group_id>_<preset_name>` warnings).
