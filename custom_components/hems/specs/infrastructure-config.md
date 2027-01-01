# HEMS Infrastructure & Configuration Specification

## Purpose

The infrastructure layer connects the standalone HEMS domain engine to Home Assistant. It manages integration startup, configuration storage, sensor reading, device actuation, manual overrides, and the authenticated WebSocket API used by the sidebar panel.

## Integration Overview

- **Domain:** `hems` (single config entry, created through a minimal UI config flow with no form fields).
- **Dependencies:** `http`, `panel_custom`, `websocket_api`.
- **Execution Model:** Reacts to source sensor state changes (debounced with a short cooldown) plus a periodic fallback refresh so timers and overrides expire even when sensors are quiet.

## Configuration Storage

All main configuration lives in a single YAML file in the Home Assistant config directory: `hems_config.yaml`.

It contains:
- **Version** — Schema version (`1`).
- **Settings** — Automation enabled flag, dry-run mode, sensor entity mappings and power units, sensor unavailable timeout before shedding all devices, location/panel tilt, and algorithm parameters (with debit controllers grouped under `weighted` and `pid`).
- **Devices** — Reusable **Variable Device Groups** and ordered **Priorities** (see [variable-device-group.md](./variable-device-group.md)).
- **Device Overrides** — Active time-limited manual overrides (`device_overrides`), kept consistent when groups or presets are renamed or deleted.

If `hems_config.yaml` does not yet exist on startup, HEMS migrates any legacy `config_entry.options` (including `device_overrides`) into it. Startup never fails due to invalid YAML or missing Home Assistant entities; issues are returned as non-fatal health warnings.

## Runtime Flow

1. On startup, load `hems_config.yaml` (or migrate legacy options), create the coordinator, run an initial refresh (in live mode, reconciling already-active presets from Home Assistant entity states once before the first calculation so active devices can be turned off cleanly after a restart or reload), start tracking source sensors, and register the sidebar panel, static assets, and WebSocket commands.
2. On each refresh, read live grid power sensors (converting `W`/`kW` or auto-detected units to `kW`), plus battery power and SOC sensors when battery mode is enabled (default: disabled), pass them directly to the `HemsEngine`, and hand the resulting enabled profile IDs to the actuator.
3. Broadcast a `hems_status_updated` event on the Home Assistant event bus.

## Actuation & Dry-Run Mode

- **Live mode (`HomeAssistantActuator`):** Applies preset transitions idempotently via Home Assistant service calls.
- **Dry-run mode (`SimulatedActuator`):** Records intended actions and states in memory without calling Home Assistant services.

See [variable-device-group.md](./variable-device-group.md) for transition order and error-handling rules.

## WebSocket API

All commands are admin-only under the `hems/` namespace:

- Load configuration and live status
- Trigger an immediate refresh
- Save priorities (`devices`)
- Save variable device groups (handling renames and deletions across priorities)
- Save settings (triggers entry reload)
- Set a timed manual override (persists to `hems_config.yaml` first, then updates overrides and actuates the target group through the coordinator under a shared update lock, syncing enabled profiles, power, and device states immediately without resetting PID state)
- Execute an immediate on/off device action (runs through the coordinator update lock and updates live coordinator state without creating an override, so the next scheduled tick may revert it)
- Run a full-day replay

---

For exact schemas, validation rules, API payloads, migration behavior, and code quirks, see [infrastructure-config-ai.md](./infrastructure-config-ai.md).
