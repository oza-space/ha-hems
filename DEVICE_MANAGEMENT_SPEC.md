# Sol Assistant 2 device management UI spec

## Purpose

Replace the `consumers_config` hardcoding in `api.py` with profiles managed from
the Home Assistant integration UI. A user should be able to add, edit, remove,
and prioritize the profiles used by the solar-excess allocation algorithm,
without editing Python code.

## Existing behavior and compatibility

- Each `consumers_config` entry is a consumer profile, not a Home Assistant
  entity. The entry key is emitted in the `enabled_devices` sensor state.
- `deviceId` groups profiles for the same variable-power appliance. For example,
  the `car1`–`car6` profiles represent different power modes of the same
  appliance and the algorithm can switch between those modes.
- Dictionary insertion order determines allocation priority. The reverse order
  is used when shedding lower-priority consumers. Reordering profiles therefore
  changes runtime behavior.
- Existing automations consume stable profile IDs such as `boiler`,
  `heatingPump`, `heatingFloorMasterBathroom`, and car profile IDs. Renaming an
  ID can break automations; IDs must be immutable after creation.
- The standalone `scripts/sol_el_manager.py` has its own hardcoded configuration
  and is outside this integration UI's scope.

## User experience

Add a dedicated **Sol Assistant 2** panel to the Home Assistant dashboard
(available from the sidebar). The panel is the primary place to inspect and
manage consumer profiles and allocation settings. Keep the existing integration
options flow available as a fallback if practical, but do not require users to
navigate there for routine configuration.

The dashboard settings view must allow configuring the sensor source entities,
power and state-of-charge conversion scales, coordinator update interval,
default manual-override duration, and all `AlgorithmConfig` parameters. Defaults must preserve the
current runtime behavior, and changes must be validated and applied by reloading
the config entry.

Combine device configuration and live status in one **Devices** view. Show each
configured profile in allocation order, with its profile ID, device group,
power/battery settings, and current enabled state together. For
profiles in the same group, identify the specific enabled mode.

Each profile row should include an **Edit** action on the same line as the
profile label. Selecting it opens an editor for that profile while keeping the
form associated with that row. A separate **Add profile** button opens a form
for creating a new profile. The view should also let the user:

1. View configured profiles in allocation order.
2. Edit a profile's settings without changing its ID.
3. Remove a profile after a confirmation step.
4. Move a profile earlier or later in the priority order.

Refresh enabled state whenever coordinator data updates and show when it was
last updated. Distinguish an empty enabled list from unavailable or stale status
in the same view as the profile list and controls.

Provide timed **Enable** and **Disable** actions on profile rows. These actions
apply to the entire device group: enabling pins the selected profile mode and
disabling locks out all profiles in the group. The duration is entered in hours
and defaults to 0.5. Persist each override with an expiry timestamp; when it
expires, return the group to automatic management.

Each profile form contains:

| Field | Meaning |
| --- | --- |
| Profile ID | Stable key used in the enabled-devices sensor and existing automations. Required and unique; set on creation, read-only on edit. |
| Device group ID | Groups mutually exclusive power modes for the same appliance. Profiles with the same group ID are treated as modes of one device. |
| Maximum power (kW) | Power required by this profile. Must be greater than zero. |
Use the profile ID as its visible label for now; a separate friendly-name field
is not required because the current algorithm and automations do not use one.

## Persistence and defaults

- Store profiles in the config entry's `options`, in a dedicated `devices` list.
- Keep list order as the canonical priority order; do not rely on arbitrary
  mapping order or introduce a second priority field.
- The dashboard panel must read and write the active config entry's options
  through an authenticated Home Assistant integration interface. The backend
  remains authoritative and performs the same validation for panel edits as for
  options-flow edits.
- Saving panel edits must persist the options and reload/apply the updated
  configuration. Show success only after the backend confirms the save; display
  failures without discarding the user's unsaved form values.
- Use a stable, documented serialized schema with normalized field names, for
  example `profile_id`, `device_group_id`, and `max_power_kw`.
- On entries without `devices`, initialize from the currently active
  `consumers_config` entries, preserving their current order and values. Do not
  include commented-out profiles as defaults.
- Preserve unrelated existing options when saving device changes, including the
  legacy `test` option. Do not silently reset or repurpose it as part of this
  work.
- New installations should receive the same active profile defaults, so initial
  behavior matches the current algorithm.

## Runtime behavior

- The algorithm must read its profile list from the active config entry's
  options rather than a module-level hardcoded dictionary.
- The coordinator/API must receive the configured profiles for each update.
- Active manual overrides exclude their entire device group from automatic
  allocation until their persisted expiry. Enabling pins the selected profile
  mode; disabling removes every profile in the group.
- Add/edit/remove/reorder changes take effect after the panel save is accepted
  and the config entry reloads.
- The `enabled_devices` sensor keeps its current state format and uses the
  configured profile IDs. Existing consumers of that sensor must not need
  changes for the default configuration.
- The panel's enabled status must come from the latest coordinator result, not
  from a separate or duplicated allocation calculation. Prefer a structured
  list of enabled profile IDs for the panel while preserving the existing sensor
  state format for automations.
- Removing a profile may stop an existing automation from activating that
  appliance. The UI must show the profile ID in its removal confirmation. Do
  not silently rewrite automations.
- If all profiles are removed, the integration remains valid and reports no
  enabled devices; it must not fall back silently to the old hardcoded list.

## Validation and error handling

- Reject blank IDs and device group IDs.
- Reject duplicate profile IDs.
- Reject non-positive power and battery percentages outside 0–100.
- Ignore the removed legacy `essential` field when loading saved profiles.
- Allow repeated device group IDs; this is how multiple power modes are
  represented.
- Report invalid user input in the panel (and options flow, if retained) and
  leave the saved configuration unchanged.

## Acceptance criteria

1. A user can open a dedicated dashboard panel to view and manage profiles
   without editing files or restarting Home Assistant manually.
2. The default profile list and ordering match the active entries of the
   existing `consumers_config`.
3. Adding, editing, removing, and reordering profiles is reflected in the next
   coordinator calculation after reload.
4. Each profile's current enabled status appears alongside its configuration;
   grouped profiles identify the active mode.
5. Edit is available on the same row as the profile label, and Add profile
   opens a creation form.
6. Empty, stale, and unavailable enabled status are distinguishable in the
   combined view.
7. Profiles in the same device group remain mutually substitutable modes; a
   profile is not treated as an unrelated appliance merely because its ID
   differs.
8. Duplicate IDs and invalid numeric values are rejected with visible form
   errors.
9. Existing config entries retain unrelated options and continue to load with
   default profiles when no managed profile list has yet been saved.
10. Panel save failures are visible and do not silently discard unsaved edits.
11. Tests cover legacy-entry defaults, option persistence/reload, validation,
    ordering, same-group mode switching, and enabled-status presentation.
12. Timed group overrides support forced enable/disable, replace previous
    overrides for the group, and return expired groups to automatic management.
13. All allocator thresholds and parameters, sensor source entities, power and
    state-of-charge scaling, polling interval, and default override duration
    are configurable from the dashboard, with current values retained as defaults.

## Out of scope

- Creating or controlling Home Assistant entities directly from this UI.
- Changing sensor names/state formats or existing automations.
- Managing the separate configuration in `scripts/sol_el_manager.py`.
- Adding per-profile entity selectors or device discovery.
