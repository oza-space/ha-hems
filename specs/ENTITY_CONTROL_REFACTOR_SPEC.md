# Home Energy Management System entity control refactoring spec

## Purpose

Define the actuator adapter layer, supported Home Assistant domains, and
simulation/dry-run isolation so Home Energy Management System can control HA entities
directly without calling real services during simulation or dry-run runs.

> [!IMPORTANT]
> Device groups, presets, `DeviceAction` schema, `hems_devices.yaml` storage, execution order, error handling, and save/startup validation are defined in [VARIABLE_DEVICE_GROUP_SPEC.md](VARIABLE_DEVICE_GROUP_SPEC.md) (source of truth) and are not duplicated here.

## Architectural boundary

- **HA actuator adapter layer (`actuator.py`):**
  - `HomeAssistantActuator`: reads current entity state from `hass.states` and calls Home Assistant services only when the desired state differs from the actual state (idempotent).
  - `SimulatedActuator`: records desired enabled/disabled states and active presets in memory only, logging intended actions without calling any Home Assistant services.
- **Coordinator wiring:**
  - The coordinator selects `SimulatedActuator` when live dry-run/simulation mode is active, and `HomeAssistantActuator` otherwise.
  - `simulation.py` always uses `SimulatedActuator` and must never instantiate or invoke `HomeAssistantActuator`.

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

## Simulation and live dry-run isolation

- Add a live **dry-run / simulation mode** toggle in the integration settings/panel (persisted in config entry options).
- When dry-run mode is enabled:
  - The coordinator runs the normal allocation algorithm against real sensor inputs.
  - All outputs—including timed manual overrides triggered from the UI (**Enable** / **Disable**)—are routed through `SimulatedActuator`, behaving identically to real mode except that no real Home Assistant services are called.
  - The UI clearly indicates when dry-run mode is active and displays simulated device states.
- `simulation.py` (offline replay/backtest) unconditionally uses `SimulatedActuator` and never touches real Home Assistant entities.

## Backward compatibility and migration

- **Best-effort migration matching:** During migration from legacy configs without `entity_id` bindings, attempt to match each unbound profile against existing supported Home Assistant entities (`switch`, `input_boolean`, `input_select`, `input_number`, `automation`, `climate`).
  - Only suggest or populate matches for unbound profiles; never overwrite an explicitly configured `entity_id`.
  - If a match is ambiguous or missing, leave `entity_id` as `null` and let the user bind it manually in the UI.

## Acceptance criteria

1. With live dry-run mode enabled, automatic allocation **and** UI timed manual overrides route through `SimulatedActuator` and never call real HA services.
2. `simulation.py` never calls real HA services regardless of config entry settings.
3. Best-effort migration attempts to match unbound profiles to existing supported entities (including checking HA automations) without overwriting explicit bindings.
4. Unit tests cover idempotency, domain dispatch (`switch`, `input_*`, `automation`, `climate`), dry-run/simulation isolation, and manual override behavior in dry-run mode.

## Out of scope

- Supporting domains outside `switch`, `input_*`, `automation`, and `climate`.
- Automatic entity discovery or modifying existing user automations.
