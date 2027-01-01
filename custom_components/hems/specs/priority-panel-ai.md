# HEMS Priority Panel Refactoring Specification — Detailed (`-ai`)

> Companions: [priority-panel.md](./priority-panel.md), [ui-ai.md](./ui-ai.md), [infrastructure-config-ai.md](./infrastructure-config-ai.md).
> Plain ES modules, vanilla Web Component with Shadow DOM (no build step, no external charting library).

## 1. Visual Layout & Wireframe

```text
+------------------------------------------------------------------------------+
| [x] Automation enabled                    Last updated: 2026-12-27 13:30:12  |
+------------------------------------------------------------------------------+
| Notices (optional: disabled / sensor_warnings)                                |
+-------------------------------------------------------+----------------------+
| LEFT (wide, minmax(0, 1fr))                           | RIGHT (narrow, ~240) |
| Priority Table (compact, no Priority # column)        | Instant Values       |
| +-------------------------------------------+-------+ | +------------------+ |
| | Preset / 24h Timeline (now-24h -> now)    | Act.  | | | Produced         | |
| +-------------------------------------------+-------+ | | 4.82 kW          | |
| | [car_1]  #####[  yellow  ]###[yellow]     | ⚙ ▲ ▼ | | +------------------+ |
| | [boiler] #############[ yellow ]######### | ⚙ ▲ ▼ | | | Debit            | |
| | [socket] ################################ | ⚙ ▲ ▼ | | | 2.15 kW          | |
| +-------------------------------------------+-------+ | +------------------+ |
| | (optional expanded override submenu row)          | | | Imported         | |
| +---------------------------------------------------+ | | 0.00 kW          | |
| | 14:00   18:00   22:00   02:00   06:00   10:00 now | | +------------------+ |
| +---------------------------------------------------+ | | Exported         | |
| [ select preset v ] [ Add preset ]                    | | 1.34 kW          | |
|                                                       | +------------------+ |
|                                                       | | Charging         | |
|                                                       | | 1.50 kW          | |
|                                                       | +------------------+ |
|                                                       | | Discharging      | |
|                                                       | | 0.00 kW          | |
|                                                       | +------------------+ |
+-------------------------------------------------------+----------------------+
| BOTTOM (full width, spanning both columns)                                   |
| +--------------------------------------------------------------------------+ |
| | Produced & Debit (kW) — rolling 24h (now - 24h -> now)                   | |
| +--------------------------------------------------------------------------+ |
| | Net Grid (kW): + exporting / - importing — rolling 24h                   | |
| +--------------------------------------------------------------------------+ |
| | Net Battery (kW): + charging / - discharging — rolling 24h               | |
| +--------------------------------------------------------------------------+ |
+------------------------------------------------------------------------------+
```

### CSS Grid & Responsiveness (`www/constants.js`)

- Widen panel container on Priorities tab (or raise `main { max-width: 1400px; }` so the 2-column grid and 24h timeline have adequate horizontal room).
- `.priorities-status-bar`: compact single-line flex bar (`display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 10px 14px;`).
- `.priorities-top-grid`:
  - Desktop (`> 960px`): `display: grid; grid-template-columns: minmax(0, 1fr) 240px; gap: 16px; align-items: start;`.
  - Mobile/narrow (`<= 960px`): collapse to single column (`grid-template-columns: 1fr;`), keeping priority table above instant values (or instant values as a compact auto-fit row on narrow screens).
- `.priorities-charts-section`: `margin-top: 16px; display: grid; gap: 16px;` spanning full width below `.priorities-top-grid`.
- `.instant-values-list`: `display: flex; flex-direction: column; gap: 8px;` — 1 item per row (label + bold right-aligned or stacked value in kW).

## 2. Optional Solar Production Sensor (`settings.py`, `settings_tab.js`, `coordinator.py`)

### Settings Schema

Add `solar_production_power` as an **optional** sensor key:

- `settings.py`:
  - Add `OPTIONAL_POWER_SENSOR_KEYS = ("solar_production_power",)` and keep required checks scoped to `REQUIRED_SENSOR_ENTITIES` / `POWER_SENSOR_KEYS` so existing `hems_config.yaml` files without `solar_production_power` remain 100% valid even when `partial=False`.
  - Include `"solar_production_power": None` in `DEFAULT_SENSOR_ENTITIES` and `"solar_production_power": "auto"` in `DEFAULT_POWER_UNITS` so `default_settings()` and normalized `validate_settings()` output always contain both keys (blank/empty string normalized to `None`), keeping existing `test_settings.py` assertions (`result["sensor_entities"] == DEFAULT_SENSOR_ENTITIES`) green.
- `coordinator.py`:
  - Track `sensor_entities["solar_production_power"]` in `async_track_sources()` **only when non-None**.
  - Read it via `getPowerSensorValueKw(entity_id, unit)` when configured; if `None` or unavailable/unknown, store `solar_production_kw = None` **without** adding a blocking `sensor_warnings` error and **without** triggering the unavailable-sensor shedding timeout (it is monitoring-only and not used by `HemsEngine`).
  - Expose latest readings on `CoordinatorState` (or a sibling `latest_readings` dict on `HemsCoordinator`):
    - `solar_production_kw: float | None`
    - `import_from_grid_kw: float | None`
    - `export_to_grid_kw: float | None`
    - `battery_charging_kw: float | None`
    - `battery_discharging_kw: float | None`
    - `weighted_debit_kw: float`
- `www/settings_tab.js` & `www/constants.js`:
  - Add an optional **Solar production power (optional)** `ha-entity-picker` (`domain: "sensor"`, allow clearing to empty) + unit `<select>` (`auto`, `W`, `kW`) inside the Sensor entities section.
  - Submit converts empty entity ID to `null`.

## 3. Rolling 24-Hour History Persistence (`history_store.py`)

New backend module: `custom_components/hems/history_store.py`.

### Storage Location & Format

Use Home Assistant's `homeassistant.helpers.storage.Store` (version `1`, key `f"{DOMAIN}.history.{entry_id}"`), keeping `hems_config.yaml` strictly configuration-only.

```json
{
  "version": 1,
  "data": {
    "samples": [
      {
        "t": 1798372800,
        "p": 4.82,
        "d": 2.15,
        "i": 0.0,
        "e": 1.34,
        "c": 1.5,
        "x": 0.0
      }
    ],
    "intervals": {
      "car_1": [
        { "start": 1798340000, "end": 1798347200 },
        { "start": 1798371000, "end": null }
      ]
    },
    "coverage": [
      { "start": 1798286400, "end": 1798290000, "status": "unhealthy" },
      { "start": 1798290000, "end": null, "status": "ok" }
    ]
  }
}
```

Field legend (compact keys minimize file size):
- `t`: Unix epoch seconds (int, UTC).
- `p`: `solar_production_kw` (`float | null`).
- `d`: `weighted_debit_kw` (`float | null`, `null` when engine calculation is skipped).
- `i`: `import_from_grid_kw` (`float | null`).
- `e`: `export_to_grid_kw` (`float | null`).
- `c`: `battery_charging_kw` (`float | null`).
- `x`: `battery_discharging_kw` (`float | null`).
- `intervals[profile_id]`: ordered list of enabled intervals `[start, end)` in UTC epoch seconds. `end: null` means currently enabled.
- `coverage`: ordered, non-overlapping list of UTC epoch ranges `[start, end)` with `"status": "ok" | "unhealthy"` when HEMS was actively running and automation was enabled. `"ok"` renders as **light grey** (healthy inactive); `"unhealthy"` (missing required sensor(s)) renders as **dark grey**. Any time outside `coverage` (offline, before first sample, or automation disabled) renders as a **no-data gap** (darker/transparent background).

### Recording Rules

1. **Startup (`async_load`):**
   - Load existing `.storage` file (gracefully recover to empty state on missing/corrupt file, logging a warning).
   - If any `coverage` segment or `intervals[profile_id]` is still open (unclean crash / power loss), close it at the last recorded timestamp (sample `t` or interval boundary, whichever is latest) so downtime during restart appears as a gap.
   - Open a new `coverage` segment starting at `now` once the first reconciliation/update runs.
2. **Preset intervals (exact transitions):**
   - On every coordinator update (and manual override/action via `_apply_group_action_unlocked`), compare the new `enabled_profile_ids` set against the store's currently open profile IDs:
     - Newly enabled `pid`: append `{ "start": now_ts, "end": null }`.
     - Newly disabled `pid`: set `end = now_ts` on its open interval.
   - When automation is turned off (`enabled == False`), close active `coverage` and any open `intervals` at disable time (rendering as a no-data gap until re-enabled), and skip chart sampling while automation is off.
   - When automation is enabled but one or more **required sensors are unavailable** (`sensor_warnings` active): transition `coverage` to `"status": "unhealthy"` (rendered **dark grey**); transition back to `"status": "ok"` (light grey) when all required sensors recover. Keep `intervals` synced with `enabled_profile_ids` (including timeout shedding turning devices off). Record partial sensor readings in `samples` and `instant_values` (`null` / `—` for missing sensors and `d: null` while engine calculation is skipped).
3. **Sensor & debit samples (~1-minute cadence):**
   - Record a sample when `now_ts - last_sample_ts >= 60` (at most `1440` samples per rolling 24h window).
   - Also keep the latest instantaneous values updated in memory on every tick (not throttled to 60s) so the instant values column is always live.
4. **Retention & Pruning:**
   - Window is `[cutoff, now]` where `cutoff = now - 86400`.
   - `samples`: drop entries with `t < cutoff` (optionally keep 1 anchor sample immediately before `cutoff` for smooth left-edge chart clipping).
   - `intervals[pid]`: drop intervals with `end !== null && end <= cutoff`; clamp `start < cutoff` visually to `cutoff` on read (keep true `start` in storage or clamp to `cutoff` during pruning). Drop empty profile keys that are no longer in `devices` and have no intervals within the last 24h.
   - `coverage`: same pruning logic as `intervals`.
5. **Throttled Disk Writes:**
   - Use `Store.async_delay_save(self._serialize, delay=60)` (standard HA helper) so frequent ticks never thrash disk.
   - On `async_unload_entry` / HA shutdown (`EVENT_HOMEASSISTANT_STOP`), close any open `coverage` and `intervals` at `now` and call `await history_store.async_save()` explicitly so clean restarts and `hems/save_settings` reloads do not carve false ~60s gaps.
6. **Rename / Delete Sync:**
   - When a variable group is renamed in `websocket_save_variable_groups`, rename matching `intervals` keys (`old_id_*` → `new_id_*`) so history is preserved across device ID renames.

## 4. WebSocket & Event Contracts

### `hems/get_history` (new WS command, admin-only)

Request:
```json
{
  "id": 1,
  "type": "hems/get_history",
  "entry_id": "<entry_id>"
}
```

Response:
```json
{
  "window_start": 1798286400,
  "window_end": 1798372800,
  "samples": [
    { "t": 1798372800, "p": 4.82, "d": 2.15, "i": 0.0, "e": 1.34, "c": 1.5, "x": 0.0 }
  ],
  "intervals": {
    "car_1": [{ "start": 1798340000, "end": 1798347200 }]
  },
  "coverage": [{ "start": 1798286400, "end": 1798372800, "status": "ok" }]
}
```

- Always clips all intervals and coverage segments to `[window_start, window_end]` server-side, filling `end: null` with `window_end`.
- `window_end = int(dt_util.utcnow().timestamp())`, `window_start = window_end - 86400`.

### `hems/get_config` (extended)

Add `instant_values` object to each entry:
```json
"instant_values": {
  "solar_production_kw": 4.82,
  "weighted_debit_kw": 2.15,
  "import_from_grid_kw": 0.0,
  "export_to_grid_kw": 1.34,
  "battery_charging_kw": 1.5,
  "battery_discharging_kw": 0.0
}
```
Any unavailable or unconfigured reading is `null` (rendered as `—`).

### `hems_status_updated` event (extended)

Include `instant_values` (same shape as above) and `timestamp` (UTC epoch int) in event payload so the frontend can:
- Update instant values immediately on every live event.
- Append new chart samples (deduped by >= 60s) and extend/close timeline bars live without re-fetching full history on every tick (still re-fetching `hems/get_history` on initial tab load, reconnect, entry switch, and periodically every 5 minutes or on tab focus to stay aligned after background throttling).

## 5. Priority Table & Timeline Bar (`www/priorities_tab.js`)

### Columns

Remove the `Priority` number column. Table has **2 columns**:

1. **Preset / 24h Activity** (flexes to fill remaining width):
   - Uses a compact vertical stack (`.timeline-row-content`: `display: flex; flex-direction: column; gap: 3px; min-width: 0;`) inside the cell so the preset label sits directly on top of the narrow timeline bar without overlaying it:
     - **Preset label row** (`.timeline-label`): status dot (`7px × 7px`), preset name (`font-size: .8rem; font-weight: 600; line-height: 1.15; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;`), and optional inline `⚠️` warning badge + tooltip when `rowWarnings.length > 0`.
       - Default text color: `var(--primary-text-color)`.
       - Currently enabled (auto OR active override ON): `var(--success-color, #2e7d32)` (green).
       - Temporarily disabled (active override OFF): `var(--error-color, #b3261e)` (red).
     - **Narrow horizontal timeline bar** (`.timeline-bar`: `position: relative; height: 8px; border-radius: 3px; overflow: hidden; background: var(--timeline-gap-bg, rgba(128, 128, 128, 0.18));`):
       - Layer 1 (coverage): rectangles for each `[start, end, status]` in `coverage`, positioned as:
         - `left = ((clampedStart - windowStart) / 86400) * 100%`
         - `width = ((clampedEnd - clampedStart) / 86400) * 100%`
         - `status === "ok"` (healthy inactive): light grey (`var(--hems-timeline-off, rgba(168,168,168,0.62))`).
         - `status === "unhealthy"` (missing required sensors): dark grey (`var(--hems-timeline-unhealthy, rgba(96,96,96,0.78))`).
         - Areas outside `coverage` (offline / automation disabled / before first sample) remain darker/transparent (no-data gap).
       - Layer 2 (enabled intervals): yellow/amber (`var(--hems-timeline-on, #f5b400)`) rectangles for each `[start, end]` in `intervals[profile_id]`.
   - Optional thin tooltip (`title`) on the bar summarizing total enabled duration in the last 24h (e.g. `Active: 3h 25m in last 24h`).
   - Shared **time axis** row below the table body aligned strictly with the timeline column (labels every 4 hours plus `now` on the right edge, e.g. `-24h` timestamp → `HH:MM` ticks → `now`, rendered in local browser time).
   - Keep `<tr>` padding tight (`padding: 4px 8px;`) so total row height stays minimal.
2. **Actions** (`white-space: nowrap; width: 1%;`):
   - Three compact icon-only buttons (`28px × 28px`, `padding: 0`, `display: inline-flex; align-items: center; justify-content: center;`) with inline SVG icons (`16×16`) and explicit `aria-label` + `title`:
     - **Gear icon** (`Edit` / override toggle; `.active` highlight when submenu open).
     - **Up arrow icon** (`Move up`, disabled on index 0).
     - **Down arrow icon** (`Move down`, disabled on last index).
   - Remove visible button text (`"Edit"`, `"Up"`, `"Down"`).

### Override Submenu

- Same behavior as today: `subCell.colSpan = 2` (updated from `3` since the Priority column is removed).
- Duration `<select>` (`1/5/10/20/30/40/50 min`, `1h..24h`, default `"30"`), **On**, **Off**, **Remove**.
- **Fix existing quirk:** On `hems_status_updated`, if `panel._openOverrideId !== null`, do **not** wipe and recreate the submenu DOM — update only the instant values, timeline bar segments/label colors, status timestamp, and charts in place so focus and dropdown selections are preserved.

### Add Preset Bar

- Kept directly below the priority table in the left column card (compact layout, existing logic unchanged).

## 6. Instant Values Column

Rendered inside a compact card on the right column (`.instant-values-list`), 1 metric per row in this order:

| Label | Source Field | Format | Missing / Unset |
| --- | --- | --- | --- |
| Produced | `solar_production_kw` | `X.XX kW` | `—` (`title="Not configured"` or unavailable) |
| Debit | `weighted_debit_kw` | `X.XX kW` | `—` |
| Imported | `import_from_grid_kw` | `X.XX kW` | `—` |
| Exported | `export_to_grid_kw` | `X.XX kW` | `—` |
| Charging | `battery_charging_kw` | `X.XX kW` | `—` |
| Discharging | `battery_discharging_kw` | `X.XX kW` | `—` |

When `algorithm.battery_enabled` is `false`, `Charging` and `Discharging` rows are hidden from the instant values list.

Values update live on every `hems_status_updated` event without full page re-render.

## 7. Rolling 24-Hour SVG Charts (Bottom Section)

All 3 charts share the same **inline SVG** approach as `simulator_tab.js` (no external libraries), spanning full width below both columns.

Common rules:
- X-axis fixed to `[window_start, window_end]` (`now - 24h` → `now`), local time labels every 4 hours (`HH:MM`) matching the priority timeline axis.
- Horizontal grid lines (4–5 ticks) with kW labels on the left axis.
- Gaps where consecutive samples are more than `180s` apart (or value is `null`) break the SVG path (`M` instead of `L`) rather than drawing misleading diagonal lines across downtime.
- Zero baseline (`y = 0 kW`) rendered slightly bolder on bipolar charts (Net Grid, Net Battery, and Produced + Debit when debit < 0).
- Responsive `viewBox="0 0 1100 180"` (`width: 100%; height: auto; max-height: 200px;`).
- Interactive hover tooltip showing local timestamp and exact kW value(s) is nice-to-have (optional; keep minimal if omitted).

Chart definitions:

1. **Produced & Debit (kW)**
   - Series 1: `solar_production_kw` (`p`) in `var(--primary-color)` (same as Simulator). Omitted from legend/line if no non-null values exist in window (or legend notes `not configured`).
   - Series 2: `weighted_debit_kw` (`d`) in `var(--warning-color, #ff9800)` (same as Simulator).
   - Y-axis: `[min(0, min(d)), max(1, max(p, d))]`.

2. **Net Grid Power (kW) — Export (+) / Import (-)**
   - Formula per sample: `net_grid = (e ?? 0) - (i ?? 0)` (or `null` if both `e` and `i` are `null`).
   - Positive (`> 0`): exporting to grid (green/success color fill/stroke or positive-area shading).
   - Negative (`< 0`): importing from grid (red/error color fill/stroke or negative-area shading).
   - Symmetric or data-fitted Y-axis always including `0` (min range `-1..+1 kW` when all values near zero).
   - Subtle inline labels / legend: `+ Export`, `- Import`.

3. **Net Battery Power (kW) — Charging (+) / Discharging (-)** *(shown only when `algorithm.battery_enabled` is `true`)*
   - Formula per sample: `net_battery = (c ?? 0) - (x ?? 0)` (or `null` if both `c` and `x` are `null`).
   - Positive (`> 0`): charging (teal/blue/primary color).
   - Negative (`< 0`): discharging (amber/orange/error color).
   - Y-axis always including `0` (min range `-1..+1 kW` when all values near zero).
   - Subtle inline labels / legend: `+ Charging`, `- Discharging`.

## 8. File Impact Map

| File | Change |
| --- | --- |
| `custom_components/hems/history_store.py` | **New** — rolling 24h `.storage` history manager (samples, intervals, coverage, pruning, rename sync) |
| `custom_components/hems/settings.py` | Add optional `solar_production_power` sensor entity & unit validation |
| `custom_components/hems/coordinator.py` | Track optional solar sensor, capture latest readings & history store hooks (samples, intervals, coverage, unload flush) |
| `custom_components/hems/panel.py` | Register `hems/get_history` WS command; include `instant_values` in `get_config`; sync history keys on group rename |
| `custom_components/hems/__init__.py` | Initialize & load `history_store`, save on unload/stop |
| `custom_components/hems/www/constants.js` | Add optional solar sensor entry, widen `main`, add CSS for 2-column top grid, instant values, compact timeline bar, icon buttons, bipolar charts |
| `custom_components/hems/www/panel.js` | Fetch/cache history, extend `hems_status_updated` handler for `instant_values` + live sample/interval append, avoid destructive re-render when override submenu is open |
| `custom_components/hems/www/priorities_tab.js` | Refactor to 2-column top + full-width bottom charts, combined preset/timeline cell, icon-only gear/arrow buttons, shared 24h axis, inline live DOM updates |
| `custom_components/hems/www/settings_tab.js` | Add optional `solar_production_power` picker + unit selector (allow blank) |
| `custom_components/hems/tests/test_history_store.py` | **New** — unit tests for interval open/close, coverage gaps, restart recovery, 24h pruning, clipping, rename sync |
| `custom_components/hems/tests/test_settings.py` | Extend with optional `solar_production_power` validation tests |
| `custom_components/hems/tests/test_coordinator.py` | Extend with optional solar sensor handling (missing doesn't shed/warn) and history recording tests |

## 9. Edge Cases & Verification Plan

1. **First run / empty history:** Timeline bars show no-data gap background with clean preset label; charts render empty axes cleanly with `No data yet` hint.
2. **HA restart / downtime gap:** Previous open intervals & coverage close cleanly at last known timestamp; gap renders darker/transparent rather than falsely grey or yellow.
3. **Solar production sensor unset:** `Produced` instant value shows `—`; chart 1 plots Debit curve only; no sensor warning banner and no shedding timeout.
4. **Solar production sensor temporarily unavailable:** `Produced` instant value shows `—`; sample stores `p: null` (breaks line cleanly); HEMS continues regulating devices normally.
5. **Simultaneous import & export or charge & discharge (noisy sensor ticks):** Net formulas (`e - i`, `c - x`) remain deterministic and well-defined.
6. **Active override expires:** Existing `_overrideExpiryTimer` re-renders row color from red/green back to actual state without losing data.
7. **Live event while override submenu open:** Open duration `<select>` and focus stay intact; instant values, timeline right edge, and charts still update.
8. **All devices removed or none configured:** Empty table state and charts still render cleanly without JS errors.
9. **Preset renamed via device group rename:** `intervals` keys migrate automatically so timeline history is not lost.
10. **Deleted preset / removed from priority list:** History data prunes naturally after 24h; no errors.
11. **Tests:** Run full HEMS test suite (`python -m unittest discover -s custom_components/hems/tests` and `python -m unittest discover -s custom_components/hems/engine/tests`) and verify all existing + new tests pass. Update `specs/ui.md` and `specs/ui-ai.md` once implementation lands.
