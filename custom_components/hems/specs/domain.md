# HEMS Domain (Engine) Specification

## Purpose

The HEMS domain engine decides which managed consumer device profiles should be active at any moment, based on live solar surplus, grid power flow, battery state, and configured priorities. It is pure Python with no Home Assistant dependency.

## Core Concepts

- **Device Profile** — A prioritized consumer mode with a `profile_id`, a `device_group_id`, and a `max_power_kw` requirement. Multiple profiles can share a group (for example, EV charging steps), and at most one profile per group is active at a time.
- **Priority Order** — Profiles are ordered from highest priority (first) to lowest priority (last). Higher-priority profiles are enabled first and lower-priority ones are shed first.
- **Device Override** — A temporary manual pin for a device group (forced on to a specific profile or forced off) until an expiry timestamp.
- **Solar Window** — Determined from location, panel tilt, and current time. Outside the configured minimum direct-sun threshold, the battery stays in charging mode.
- **Battery Charging Mode** — Uses upper and lower state-of-charge hysteresis so the battery charges first when low and releases surplus for devices once charged.
- **Remaining Solar Forecast** — Optional clear-sky energy estimate for the rest of the day. If solar peak power and battery capacity are both configured and the forecast cannot refill the battery with the safety margin, the engine protects the battery by staying in charging mode and shedding one profile at time to maintain charging.

## Debit Strategies

The engine calculates a usable power budget ("debit") from grid export, grid import (above a threshold), battery discharging, and battery charging above the allowed limit. Two strategies are supported:

- **Weighted Debit** (default) — Smooths changes toward the current debit using an exponential weight, reacting immediately when debit drops negative.
- **PID Controller** — Adjusts debit using trend prediction, PID gains, and upward/downward slew-rate limits, and waits for a persistent deficit before shedding active devices (unless battery SOC is low).

## Allocation Cycle

On each calculation:

1. Filter out expired overrides and lock any overridden device groups out of automatic selection.
2. Evaluate the solar production window and optional remaining-day forecast.
3. Update battery charging mode (forced on if outside solar window or forecast shortfall exists).
4. Compute the new debit using the active strategy.
5. **Shortfall or low battery / negative debit:** Step down or shed one lowest-priority active profile.
6. **Available surplus:** Keep already-active profiles where possible, enable the first eligible higher-priority profile that fits (optionally turning off lower-priority active profiles to make room), or adjust one active variable-power group to the best fitting mode.
7. Merge forced-on overrides back into the result while preserving profile order.

## Simulation

The integration builds a read-only **full-day replay** simulation on top of the same engine, stepping through a local day minute by minute using a synthetic weather profile, a simple battery energy model, and optional extra household load.

---

For exact formulas, validation constraints, state transitions, and edge cases, see [domain-ai.md](./domain-ai.md).
