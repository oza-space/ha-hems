# Variable Device Group Specification

## Purpose

Defines the unified **Variable Device Group** model used to configure both simple on/off appliances and multi-level devices (such as an EV charger with several power steps) while keeping the allocation `engine/` completely Home Assistant-agnostic.

## Core Concepts

- **Variable Device Group** — A reusable device definition with a unique `deviceId` and an ordered list of presets.
- **Presets** — Each group always has at least two presets:
  - `presets[0]` (name `"off"`): reserved off state defining the actions run when the device is disabled. Cannot be renamed, removed, or added to priorities.
  - Enabled presets (`presets[1..]`): named states with an optional `max_power_kw` and an ordered list of Home Assistant service actions.
- **Device Action** — A single Home Assistant service call (`action`, `target.entity_id`, and optional `data` object).
- **Preset ID & Priorities** — Presets are referenced in `devices.priorities` as `<deviceId>_<name>` alongside `device_group_id`. Only enabled presets (never `"off"`) belong in the priority list; presets omitted from priorities are ignored by the scheduler.
- **Timed Overrides** — Manual on/off overrides for a group expire automatically and are stored outside `hems_config.yaml`.

## Execution Rules

- **Turning ON or switching presets** — Executes only the new active preset's actions in order.
- **Turning OFF** — Executes `presets[0]` (`"off"`) actions in order.
- **Idempotency & errors** — Skips redundant calls for common services when the entity state already matches; logs and isolates failed calls so other actions continue.
- **Dry-run** — Records intended actions in memory without calling Home Assistant services.

## Persistence & Resilience

- Stored under `devices.variable_groups` and `devices.priorities` in `hems_config.yaml` (see [infrastructure-config.md](./infrastructure-config.md)).
- Invalid or missing Home Assistant entities never block startup; they surface as non-fatal health warnings so they can be repaired in the **Devices** tab (see [ui.md](./ui.md)).
- Renaming a `deviceId` updates matching priority references; renaming a preset currently drops its old priority entry.

---

For exact schemas, validation regexes, health warning codes, idempotency rules, and known quirks, see [variable-device-group-ai.md](./variable-device-group-ai.md).
