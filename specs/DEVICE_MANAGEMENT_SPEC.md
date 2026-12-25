# Home Energy Management System device management UI spec

## Purpose

Provide a dedicated **Home Energy Management System** panel in Home Assistant for configuring
solar-excess allocation settings, viewing live enabled status, and managing
devices without editing Python code.

> [!IMPORTANT]
> Device groups, presets, priority ordering, `hems_devices.yaml` persistence, Devices/Priorities tab UI, validation, and migration rules are defined in [VARIABLE_DEVICE_GROUP_SPEC.md](VARIABLE_DEVICE_GROUP_SPEC.md) (source of truth) and are not duplicated here.

## User experience

Add a dedicated **Home Energy Management System** panel to the Home Assistant sidebar. Keep
the existing integration options flow available as a fallback if practical, but
do not require users to navigate there for routine configuration.

The settings view must allow configuring:
- Sensor source entities
- Power and state-of-charge conversion scales
- Default manual-override duration
- All `AlgorithmConfig` parameters

Defaults must preserve current runtime behavior, and changes must be validated
and applied by reloading the config entry.

Refresh enabled state whenever coordinator data updates and show when it was
last updated. Distinguish an empty enabled list from unavailable or stale status.

## Persistence and compatibility

- The panel must read and write configuration through an authenticated Home Assistant integration interface. Show success only after the backend confirms the save; display failures without discarding unsaved form values.
- Preserve unrelated existing options in `entry.options`, including the legacy `test` option. Do not silently reset or repurpose it.
- The standalone `scripts/sol_el_manager.py` has its own hardcoded configuration and is outside this scope.

## Runtime behavior

- The coordinator/API must load the configured profiles from the active configuration (see [VARIABLE_DEVICE_GROUP_SPEC.md](VARIABLE_DEVICE_GROUP_SPEC.md)) rather than a module-level hardcoded dictionary.
- The panel's enabled status must come from the latest coordinator result, not from a separate allocation calculation.
- Active manual overrides exclude their entire device group from automatic allocation until their persisted expiry. Enabling pins the selected preset; disabling removes every preset in the group.
- Removing a device/preset must show its ID in the confirmation dialog. Do not silently rewrite automations.
- If all profiles are removed, the integration remains valid and reports no enabled devices; it must not fall back silently to hardcoded defaults.

## Acceptance criteria

1. All allocator thresholds and parameters, sensor source entities, power and state-of-charge scaling, and default override duration are configurable from the dashboard, with current values retained as defaults.
2. Empty, stale, and unavailable enabled status are distinguishable in the panel and come from the latest coordinator result.
3. Existing config entries retain unrelated options (including `test`).
4. Panel save failures are visible and do not silently discard unsaved edits.
5. Timed group overrides support forced enable/disable, replace previous overrides for the group, and return expired groups to automatic management.
6. Tests cover option persistence/reload, enabled-status presentation, and timed override behavior.

## Out of scope

- Managing the separate configuration in `scripts/sol_el_manager.py`.
