# Sol Assistant 2 entity control refactoring spec

## Purpose

Refactor Sol Assistant 2 so consumer profiles can be bound directly to existing Home Assistant entities instead of requiring users to maintain separate automations that watch the `enabled_devices` string-list sensor. The allocation `Engine` must remain completely abstracted from Home Assistant, and simulation/dry-run runs must never enable or modify real Home Assistant entities.

## Architectural boundary

- **`engine/` stays HA-agnostic:**
  - Do not import `homeassistant`, reference `entity_id`, or perform service calls inside `engine/`.
  - The engine continues to accept abstract consumer profiles and return abstract allocation decisions (enabled profile IDs).
- **HA actuator adapter layer (new):**
  - Introduce a dedicated actuator abstraction outside `engine/` (e.g., `actuator.py`) with two implementations:
    - `HomeAssistantActuator`: reads current entity state from `hass.states` and calls Home Assistant services only when the desired state differs from the actual state (idempotent).
    - `SimulatedActuator`: records desired enabled/disabled states and mode values in memory only, logging intended actions without calling any Home Assistant services.
- **Coordinator wiring:**
  - The coordinator selects `SimulatedActuator` when live dry-run/simulation mode is active, and `HomeAssistantActuator` otherwise.
  - `simulation.py` always uses `SimulatedActuator` and must never instantiate or invoke `HomeAssistantActuator`.

## Entity binding model

Each profile in the config entry's `options["devices"]` list gains optional binding fields:

| Field | Type | Required | Meaning |
| --- | --- | --- | --- |
| `entity_id` | `string \| null` | No | Existing Home Assistant entity to control when this profile is enabled/disabled. |
| `mode_value` | `string \| number \| null` | No | Optional target option/value for grouped variable-power profiles (e.g., `car1`–`car6`). Ignored for simple on/off domains. |

- Profiles without `entity_id` remain valid (unbound profiles) and are still evaluated by the engine and included in `enabled_devices`.
- Existing config entries without `entity_id` / `mode_value` continue to load unchanged with both fields defaulting to `null`.
- The UI profile form should let the user select an existing Home Assistant entity (filtered to supported domains) and optionally enter `mode_value` when applicable.

## Supported Home Assistant domains

The `HomeAssistantActuator` supports:

| Domain | Enable action | Disable action | Idempotency check |
| --- | --- | --- | --- |
| `switch` | `switch.turn_on` | `switch.turn_off` | Compare `state` against `"on"` / `"off"` |
| `input_boolean` | `input_boolean.turn_on` | `input_boolean.turn_off` | Compare `state` against `"on"` / `"off"` |
| `automation` | `automation.trigger` (Run Actions) | No-op | Invoke only on the disabled → enabled transition (not on every cycle). |
| `input_select` | `input_select.select_option` (with `mode_value`) | No-op or optional off value if configured | Compare `state` against `mode_value` |
| `input_number` | `input_number.set_value` (with `mode_value`) | `input_number.set_value` to `0` (or configured off value) | Compare numeric `state` against target value |
| `climate` | `climate.set_hvac_mode` (`hvac_mode` = `mode_value` or `"heat"`) | `climate.set_hvac_mode` (`hvac_mode: "off"`) | Compare `state` (HVAC mode) against target `hvac_mode` |

- Floor thermostat profiles (e.g., Guest and Master bathroom: `heatingFloorGuestBathroom`, `heatingFloorMasterBathroom`) bind to `climate` entities. `mode_value` is optional for `climate` and defaults to `"heat"` when enabling.

- If an entity is unavailable/unknown or its domain is unsupported, log a warning and skip the service call without failing the coordinator update.
- Service call failures for one profile must be logged and isolated so other profiles continue to update.

## Grouped profile handling (e.g. `car1`–`car6`)

- Each profile keeps its own `entity_id` (optional) and optional `mode_value`.
- When one mode in a `device_group_id` is enabled and another mode in the same group is disabled:
  - Apply the **disable** actions only for entities not targeted by the newly active mode.
  - Apply the **enable** action (including `mode_value` if set) for the active mode.
  - Avoid turning a shared entity off and immediately back on within the same update cycle.

## Simulation and live dry-run isolation

- Add a live **dry-run / simulation mode** toggle in the integration settings/panel (persisted in config entry options).
- When dry-run mode is enabled:
  - The coordinator runs the normal allocation algorithm against real sensor inputs.
  - All outputs—including timed manual overrides triggered from the UI (**Enable** / **Disable**)—are routed through `SimulatedActuator`, behaving identically to real mode except that no real Home Assistant services are called.
  - The UI clearly indicates when dry-run mode is active and displays simulated device states.
- `simulation.py` (offline replay/backtest) unconditionally uses `SimulatedActuator` and never touches real Home Assistant entities.

## Backward compatibility and migration

- Keep the existing `enabled_devices` sensor temporarily for observability and legacy automations.
- Document and mark `enabled_devices` as legacy in `sensor.py` / `README.md`.
- Preserve existing profile IDs, list-order priority, and `device_group_id` semantics from [DEVICE_MANAGEMENT_SPEC.md](DEVICE_MANAGEMENT_SPEC.md).
- **Best-effort migration matching:** During migration from legacy configs without `entity_id` bindings, attempt to match each unbound profile (by `profile_id` / `device_group_id`) against existing supported Home Assistant entities (`switch`, `input_boolean`, `input_select`, `input_number`, `automation`, `climate`).
  - Only suggest or populate matches for unbound profiles; never overwrite an explicitly configured `entity_id`.
  - If a match is ambiguous or missing, leave `entity_id` as `null` and let the user bind it manually in the UI.
  - Keep migration non-fatal so missing entities never prevent the integration from loading.

## Validation and error handling

- Reject invalid `entity_id` formats or unsupported domains when saving profiles.
- Validate `mode_value` when required by the selected entity domain (e.g., numeric value for `input_number`, non-empty option for `input_select`).
- Do not break or silently drop existing profiles that have no `entity_id` bound.

## Acceptance criteria

1. `engine/` contains zero Home Assistant imports, entity IDs, or service calls.
2. Users can bind an existing supported HA entity (`switch`, `input_boolean`, `input_select`, `input_number`, `automation`, `climate`) to a profile from the Sol Assistant 2 UI.
3. For grouped profiles (e.g., `car1`–`car6`), switching modes sets the active mode's `mode_value` without flickering a shared entity off and back on.
4. `HomeAssistantActuator` checks actual HA state first and skips redundant service calls.
5. With live dry-run mode enabled, automatic allocation **and** UI timed manual overrides route through `SimulatedActuator` and never call real HA services.
6. `simulation.py` never calls real HA services regardless of config entry settings.
7. The `enabled_devices` sensor continues to emit the legacy state format and is marked as legacy.
8. Existing config entries without `entity_id` / `mode_value` load cleanly with no migration errors, and best-effort migration attempts to match unbound profiles to existing supported entities without overwriting explicit bindings. Check HA automations to fing corresponding entities. 
9. Unit tests cover idempotency, domain dispatch (`switch`, `input_*`, `automation`, `climate`), grouped mode transitions, dry-run/simulation isolation, manual override behavior in dry-run mode, and validation.

## Out of scope

- Removing the `enabled_devices` sensor in this refactoring (deferred to a future cleanup).
- Supporting domains outside `switch`, `input_*`, `automation`, and `climate`.
- Automatic entity discovery or modifying existing user automations.
