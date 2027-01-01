# HEMS Priority Panel Refactoring Specification

## Purpose

Refactor the **Priorities** tab in the Home Energy Management System (`hems-panel`) into a compact live monitoring and control dashboard featuring:

- A compact priority table with **no priority number column**, icon-only row actions, and a **rolling 24-hour enablement timeline** (`now - 24h` to `now`) inside each row.
- A **single-column instant values** panel showing current power and debit readings.
- **Full-width rolling 24-hour charts** underneath both columns covering produced power, debit, net grid power, and net battery power.

## Confirmed Design Decisions

1. **Sensors:** Add an optional **Solar production power** sensor (`solar_production_power`) in the **Settings** tab (with the same `auto` / `W` / `kW` unit selector as existing power sensors). "Consumed sensors" refers to HEMS's input sensors (produced, imported, exported, charging, discharging) plus calculated debit.
2. **Chart grouping:**
   - **Produced + Debit:** Shared chart (matching the Simulator tab). When `solar_production_power` is not configured, plot Debit only.
   - **Net Grid (Import / Export):** Single chart where **negative (`-`) = importing** and **positive (`+`) = exporting**.
   - **Net Battery (Charging / Discharging):** Single chart where **positive (`+`) = charging** and **negative (`-`) = discharging** (shown only when battery mode is enabled).
3. **Time window & storage:**
   - Rolling **24-hour window ending at current time (`now - 24h` → `now`)** for both the priority timeline bars and all charts.
   - Persisted directly inside HEMS via Home Assistant `.storage` JSON (survives restarts; works without HA Recorder).
4. **Layout:**
   - Compact full-width status bar on top (automation toggle + last update timestamp), plus existing disabled / sensor warning banners.
   - **Top row (2 columns):**
     - **Left (wider):** Compact priority table with preset labels stacked directly above narrow 24h timeline bars and icon action buttons, plus the **Add preset** bar directly below.
     - **Right (narrower):** Instant values stacked 1-by-1 in a single column.
   - **Bottom row (full width, spanning under both columns):** Rolling 24-hour charts for Produced + Debit, Net Grid, and Net Battery.
5. **Combined row cell:** Each row stacks the preset name directly above a narrow full-width 24h timeline bar inside a single cell, keeping row height minimal while leaving the entire timeline unobstructed.
6. **Row & timeline styling:**
   - **Enabled intervals:** Yellow/amber fill.
   - **Disabled intervals (healthy):** Light grey fill.
   - **Unhealthy intervals (missing required sensors):** Dark grey fill (distinct from both light grey healthy-inactive and no-data/disabled gaps, matching HA's history timeline style).
   - **No-data / offline / automation-disabled gaps** (before first recorded sample, while HEMS was not running, or while automation is disabled): Darker/transparent background.
   - **Preset name text:** Compact label with status dot placed on top of the narrow timeline bar (not overlaid), using theme-aware colors:
     - **Green text** when currently enabled (by automation or active manual override ON).
     - **Red text** when temporarily disabled (active manual override OFF).
     - **Default primary text color** otherwise.
   - **Row actions:** Icon-only compact buttons — **gear icon** (Edit / override menu), **up arrow**, and **down arrow**.
   - **Warning badge:** Preserve the existing `⚠️` inline entity-warning badge with hover tooltip next to the preset name.

## Preserved Behavior

- Reordering presets up/down saves immediately via `hems/save_devices`.
- Gear button toggles the existing inline override submenu (duration selector `1m..24h`, **On**, **Off**, **Remove**).
- Active override expiry timer automatically refreshes row state when the earliest override expires.
- **Add preset** bar continues to list unused enabled presets (`presets[1..]`) from `variable_groups`.
- Live updates arrive via `hems_status_updated`; existing override submenu focus/state must not be lost during live ticks.

## Non-Goals

- Changing the **Devices** tab or **Simulator** tab behavior.
- Changing the allocation engine algorithm (`engine/`).
- Exposing new Home Assistant sensor/binary_sensor entities.
- Adding a Battery SOC or derived house-load chart in this refactor.

---

For exact `.storage` schema, WebSocket payloads, settings fields, CSS grid layout, SVG chart details, edge cases, and test plan, see [priority-panel-ai.md](./priority-panel-ai.md).
