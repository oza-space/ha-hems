# Variable Device Group Specification

## Purpose

Define a unified, configurable **Variable Device Group** model for Home Energy Management System so both simple on/off devices and multi-state variable-power devices (such as an EV charger with charge limit and single-phase switches) are configured consistently in Home Assistant and prioritized cleanly in the allocation list.

The allocation `engine/` remains completely HA-agnostic; all entity IDs and service calls live in the actuator layer.

## Core Model

### 1. Variable Device Group (reusable config object)

A **Variable Device Group** is a standalone configuration object with a globally unique `deviceId`.

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `deviceId` | `string` | Yes | Globally unique device group identifier (e.g., `car`, `boiler`). |
| `presets` | `list[GroupPreset]` | Yes | Non-empty list of presets belonging to this group. |

- When a new device is created, the user **must select an entity to control the device**. The system automatically creates **two presets**:
  - `presets[0]`: the reserved default off preset, with `name: "off"`, containing an action to turn the selected entity **off** (e.g., `switch.turn_off`). Its `name` cannot be changed, it cannot be removed, and it cannot be selected in the priority list.
  - `presets[1]`: the default on preset, with `name: "on"`, `max_power_kw` (defaults to `0` if omitted), and `actions` containing an action to turn the selected entity **on** (e.g., `switch.turn_on`).
- Every device **always has at least these two presets** (`presets[0]` for `off` and at least one enabled preset).
- Preset ID is **always** `<deviceId>_<name>` and must be globally unique across all groups.
- Within a group, each `presets[].name` must be **non-empty and unique** (`name: "off"` is reserved for `presets[0]`). Users can rename any non-`off` preset at any time as long as all preset names remain non-empty and unique within the group; matching `priorities[].profile_id` references are automatically updated when a preset or `deviceId` is renamed.

### 2. Presets

Each group defines at least two presets (`presets[0]` for `off` and at least one enabled preset).

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `name` | `string` | Yes | Non-empty, unique preset name within the group (`"off"` is reserved for `presets[0]`; e.g., `"on"`, `"1"`, `"2"`). |
| `max_power_kw` | `float` | No (default `0`) | Estimated power draw in kW when this preset is active (defaults to `0` if not set; not used on `presets[0]` / `"off"`). |
| `actions` | `list[DeviceAction]` | Yes | Non-empty list of HA action objects applied when this preset is active. |

### 3. Device Action

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `action` | `string` | Yes | Home Assistant service/action name (e.g., `switch.turn_on`, `number.set_value`). |
| `target` | `object` | Yes | Target object containing `entity_id` (e.g., `{ entity_id: switch.ev_charger }`). |
| `data` | `object` | No | Optional service data payload (e.g., `{ value: 6 }`). |

- **Reserved `off` preset (`presets[0]`):** Every device group always has `presets[0]` with `name: "off"`, which defines the exact `actions` executed when the device is disabled. Users can view and edit `presets[0]`'s `actions`; its `name` is locked to `"off"`, it has no `max_power_kw`, and it cannot be removed.
- **Active (enabled) preset:** Each configured action in the selected preset's `actions` is executed in order.

### 4. Preset ID & Priority List

The priority list (`priorities`) references configured presets using the concatenated preset ID:

```
<deviceId>_<name>
```

- For example, `boiler` with preset `name: "on"` has preset ID `boiler_on`; `car` with preset `name: "2"` has preset ID `car_2`.
- Presets from the same group can be freely interleaved with other devices/groups in priority order (e.g., `car_1`, `boiler_on`, `car_2`).
- Only enabled presets (never `presets[0]` / `"off"`) can be added to the priority list. Presets that exist in a group config but are not in the priority list are ignored by the scheduler.
- Each entry in `priorities` has:
  - `profile_id` (`string`, required): The referenced `<deviceId>_<name>` preset ID.
  - `enabled` (`boolean`, required): `false` permanently excludes the preset from priority calculations (remains in the list to preserve order). A whole device can also be permanently disabled in configuration to exclude it from priority calculations.
  - Runtime-only temporary disabling/enabling for `N` amount of time is available in the UI and is not part of the persisted configuration.

## Execution Order & Error Handling

1. **Turning a group ON** (disabled → active preset):
   - Execute the active preset's `actions` in order.
2. **Switching between active presets** (e.g., `car_1` → `car_2`):
   - Always execute only the new active preset's `actions` in order, disregarding previous preset actions.
3. **Turning a group OFF** (active preset → disabled):
   - Always execute `presets[0]` (`name: "off"`) `actions` in order.
4. **Idempotency & Isolation:**
   - Check current entity state before calling a service; skip redundant calls.
   - If an action's target entity is `unavailable`/`unknown` or its service call fails, log a warning and continue processing remaining actions and groups.
5. **Dry-run / Simulation:**
   - `SimulatedActuator` tracks and exposes the active preset for each device group without calling HA services.

## Example: EV Charger Group

```yaml
deviceId: car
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
          entity_id: switch.ev_charger_single_phase
      - action: switch.turn_on
        target:
          entity_id: switch.ev_charger
  - name: "2"
    max_power_kw: 3.7
    actions:
      - action: number.set_value
        target:
          entity_id: number.ev_charger_current
        data:
          value: 16
      - action: switch.turn_on
        target:
          entity_id: switch.ev_charger_single_phase
      - action: switch.turn_on
        target:
          entity_id: switch.ev_charger
```

Priority list can then order: `car_1`, `boiler_on`, `car_2`.

## Storage, Migration & Resilience

### 1. Dedicated YAML Configuration File

Instead of storing device groups and priorities inside `.storage/core.config_entries` (`entry.options`), Home Energy Management System persists device configuration in a standalone YAML file in the Home Assistant configuration directory:

```
<config_dir>/hems_devices.yaml
```

Example structure:

```yaml
version: 1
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
  - deviceId: boiler
    presets:
      - name: "off"
        actions:
          - action: switch.turn_off
            target:
              entity_id: switch.boiler
      - name: "on"
        max_power_kw: 2.2
        actions:
          - action: switch.turn_on
            target:
              entity_id: switch.boiler
priorities:
  - profile_id: "car_1"
    enabled: true
  - profile_id: "boiler_on"
    enabled: true
```

### 2. Migration & Reinstall Behavior

- **Preserve across reinstalls:** Because `hems_devices.yaml` lives outside `.storage/core.config_entries`, removing and reinstalling the integration does **not** delete the user's device configuration.
- **Automatic legacy migration:** On startup, if `hems_devices.yaml` does not exist yet and legacy `entry.options` contains `variable_groups` or `devices`, the integration migrates them into `hems_devices.yaml` automatically.
- **Existing YAML takes precedence:** When reinstalling on a system where `hems_devices.yaml` already exists, the integration loads the existing YAML file directly instead of overwriting it with defaults or empty options.
- **UI writes update YAML:** Saving changes in the **Devices** or **Priorities** tabs writes directly to `hems_devices.yaml` (atomically) rather than modifying `core.config_entries`.

### 3. Non-Fatal Startup & Broken Entity Recovery

- **Never block startup:** Invalid entity IDs, missing/deleted Home Assistant entities, or partial validation errors in `hems_devices.yaml` must **not** prevent the integration from starting or loading.
- **Graceful degradation:** On load, the integration keeps the configuration entries accessible, records per-entity/per-group error metadata, logs warnings, and skips broken entities during actuation while continuing to manage healthy devices.
- **In-UI repair:** Users can open the **Devices** tab to see all errors, fix invalid fields, and select a replacement existing Home Assistant entity via the entity picker without editing files manually or restarting.

## UI Requirements

1. **Devices Tab (Variable Device Groups & Presets setup):**
   - Dedicated **Devices** configuration tab where all Variable Device Groups and their presets are created and edited.
   - **Uniform preset visualization (all groups):**
     - Every device group displays its **Presets** list identically regardless of how many enabled presets it has (1 or many).
     - Creating a new device requires selecting an entity to control it and automatically initializes two presets: `presets[0]` (`name: "off"`, action to turn the entity off) and `presets[1]` (`name: "on"`, `max_power_kw` defaulting to `1`, action to turn the entity on).
     - Device groups are **collapsed by default**; clicking a device group expands it to show all configured presets (including `presets[0]` / `off`), with the ability to **add** or **remove** preset configurations.
     - Each preset configuration is also **collapsed by default**; clicking a preset expands its editing view (for enabled presets: `name`, `max_power_kw` defaulting to `1`, per-preset `actions`, and save/remove actions; for `presets[0]` / `"off"`: locked `name`, no `max_power_kw`, editable `actions`, and no remove action).
     - Users can view and edit `presets[0]` (`off`) in the UI, except its `name` is locked to `"off"` and it cannot be removed.
     - Users can rename any non-`off` preset at any time as long as preset names remain non-empty and unique within the group (`"off"` is reserved for `presets[0]`).
     - Removing `presets[0]` or the very last enabled preset is disallowed.
   - Enforce that `deviceId` is globally unique, each preset includes a non-empty `actions` list, and preset names are non-empty and unique within the group.
   - Allow adding/removing per-preset `actions` and `presets`.
   - **Broken entity warnings:** Any `actions[].target.entity_id` that is malformed or does not currently exist in Home Assistant must display a **warning sign** (e.g., `⚠️` icon/badge) on both the collapsed group header and the expanded action field, with a clear message allowing the user to select a valid replacement entity.
2. **Priorities Tab:**
   - Table format for ordering priority.
   - Each row provides **only**:
     - A **preset selector** referencing already-configured enabled `<deviceId>_<name>` presets (excluding `presets[0]` / `"off"`; no free-form device definitions or preset editing).
     - A **temporary disable/enable** control (runtime-only timed override for `N` amount of time).
     - A **permanent disable** button.
     - A **permanent enable** button.
   - Presets not present in this table are excluded from automation.
   - Permanently disabled presets remain in the priority list (preserving order) but are excluded from active automation until permanently enabled again.
   - **Broken entity warnings:** Priority rows referencing a group/preset with missing or invalid entities (or a missing `<deviceId>_<name>` reference) must show a **warning sign** (`⚠️`) so the user can immediately spot and fix them.

## Validation Rules

- On **save** from the UI:
  - Reject saving a group without a valid `deviceId`.
  - Reject duplicate `deviceId` values across groups.
  - Reject duplicate `presets[].name` within a group.
  - Require `presets[0]` to be present with `name: "off"` and non-empty `actions` (defaulting to an off action for the device entity).
  - Require every enabled preset to have non-empty `actions` (defaulting to an enable action for the device entity).
  - Reject renaming or deleting `presets[0]` (`"off"`), and reject using `"off"` as a name for any other preset.
  - Require at least one enabled preset in addition to `presets[0]`.
  - Reject selecting `presets[0]` (`"off"`) in `priorities`.
- On **startup / YAML load** (non-fatal):
  - Never crash or block integration setup due to invalid entity IDs, missing HA entities, or unknown `<deviceId>_<name>` references.
  - Attach structured validation/health warnings (e.g., `missing_entity`, `invalid_entity_id`, `unknown_preset`) so the UI renders warning signs and lets the user fix or re-select the proper entity.
  - Maintain backward compatibility so legacy configs in `core.config_entries` without `hems_devices.yaml` are migrated automatically.
