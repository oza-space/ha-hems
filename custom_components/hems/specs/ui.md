# HEMS UI Specification

## Purpose

The HEMS UI is a single admin-only Home Assistant sidebar panel (`hems-panel`) for configuring managed devices, ordering priorities, tuning algorithm settings, applying manual overrides, and previewing behavior in a simulator.

## Navigation & Layout

The panel displays a header, configuration selector (when multiple entries exist), a notice banner for errors/success messages, and four tabs:

1. **Priorities** — Enable/disable automation, view the ordered preset priority list, reorder entries up/down, add unused presets, remove entries, and apply timed manual on/off overrides.
2. **Devices** — Manage Variable Device Groups (see [variable-device-group.md](./variable-device-group.md)): add or delete devices, rename device IDs, manage presets and Home Assistant service actions, and view broken/missing entity warnings inline.
3. **Settings** — Configure sensor unavailable timeout before shedding all devices, location/panel tilt, grid and optional solar sensor entities and power units (with auto-detection), an optional **Battery installed** toggle (disabled by default; when enabled, battery sensors, charging thresholds, and usable capacity are all required), and debit strategy (`Weighted debit` or `PID controller`, showing only the relevant parameters).
4. **Simulator** — Preview how the allocation engine behaves without affecting real devices via full-day weather replay (`Clear sunny day`, `Slightly cloudy day`, `Cloudy overcast day`, `Cloud cover from mid-morning`) with an SVG chart of solar production vs. debit controller output, cursor scrubbing, and play/pause replay. Battery metrics are shown only when battery mode is enabled.

## Live Updates

The panel subscribes to `hems_status_updated` events and automatically refreshes the **Priorities** tab when live status changes. On the **Devices** tab, live status is cached in memory without re-rendering so unsaved edits are preserved; the updated status is displayed on the next save, tab switch, or reload. The active tab is remembered in browser `sessionStorage`.

---

For exact WebSocket calls, state handling, component structure, styling, and current UI quirks, see [ui-ai.md](./ui-ai.md).
