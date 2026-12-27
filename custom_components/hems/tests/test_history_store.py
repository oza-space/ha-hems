"""Unit tests for HemsHistoryStore rolling 24-hour persistence."""

from __future__ import annotations

import asyncio
from pathlib import Path
import sys
import types
import unittest

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg


def _install_storage_stubs() -> None:
    ha_mod = sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))
    ha_core = sys.modules.setdefault("homeassistant.core", types.ModuleType("homeassistant.core"))
    if not hasattr(ha_core, "HomeAssistant"):
        ha_core.HomeAssistant = object
    ha_helpers = sys.modules.setdefault(
        "homeassistant.helpers", types.ModuleType("homeassistant.helpers")
    )
    ha_storage = types.ModuleType("homeassistant.helpers.storage")

    class _FakeStore:
        def __init__(self, hass, version, key) -> None:
            self.hass = hass
            self.version = version
            self.key = key
            self.saved = None
            self.delay_saved = None
            self.load_error = None

        async def async_load(self):
            if self.load_error is not None:
                raise self.load_error
            return self.saved

        async def async_save(self, data) -> None:
            self.saved = data

        def async_delay_save(self, data_func, delay) -> None:
            self.delay_saved = (data_func, delay)

    ha_storage.Store = _FakeStore
    sys.modules["homeassistant.helpers.storage"] = ha_storage
    _ = (ha_mod, ha_helpers)


_install_storage_stubs()

from hems.history_store import (
    SAMPLE_INTERVAL_SECONDS,
    WINDOW_SECONDS,
    HemsHistoryStore,
    build_samples_from_state_history,
    merge_samples,
)


class _TestFakeStore:
    def __init__(self, saved=None) -> None:
        self.saved = saved
        self.delay_saved = None
        self.load_error = None

    async def async_load(self):
        if self.load_error is not None:
            raise self.load_error
        return self.saved

    async def async_save(self, data) -> None:
        self.saved = data

    def async_delay_save(self, data_func, delay) -> None:
        self.delay_saved = (data_func, delay)


def _make_store(saved=None) -> HemsHistoryStore:
    store = HemsHistoryStore(object(), "entry-1")
    store._store = _TestFakeStore(saved=saved)
    return store


class TestHemsHistoryStore(unittest.TestCase):
    def test_load_empty_and_corrupt_recovers_gracefully(self) -> None:
        store = _make_store()
        asyncio.run(store.async_load())
        self.assertEqual(store.samples, [])
        self.assertEqual(store.intervals, {})
        self.assertEqual(store.coverage, [])

        store._store.saved = "not-a-dict"
        asyncio.run(store.async_load())
        self.assertEqual(store.samples, [])

        store._store.saved = None
        store._store.load_error = RuntimeError("corrupt json")
        asyncio.run(store.async_load())
        self.assertEqual(store.samples, [])

    def test_startup_closes_open_segments_at_last_known_timestamp(self) -> None:
        store = _make_store(
            {
                "samples": [{"t": 1000, "p": 1.0, "d": 0.5, "i": 0.0, "e": 0.5, "c": 0.0, "x": 0.0}],
                "intervals": {"car_1": [{"start": 900, "end": None}]},
                "coverage": [{"start": 900, "end": None, "status": "ok"}],
            }
        )
        asyncio.run(store.async_load())
        self.assertEqual(store.intervals["car_1"][0]["end"], 1000)
        self.assertEqual(store.coverage[0]["end"], 1000)
        self.assertIsNotNone(store._store.delay_saved)

    def test_interval_transitions_and_coverage_status_changes(self) -> None:
        store = _make_store()
        t0 = 100_000

        store.record_state(
            t0,
            ["car_1"],
            "ok",
            sample_values={
                "solar_production_kw": 4.2,
                "weighted_debit_kw": 2.1,
                "import_from_grid_kw": 0.0,
                "export_to_grid_kw": 1.5,
                "battery_charging_kw": 1.2,
                "battery_discharging_kw": 0.0,
            },
        )
        # Same minute -> no duplicate sample, same coverage status
        store.record_state(
            t0 + 30,
            ["car_1", "boiler_on"],
            "ok",
            sample_values={"weighted_debit_kw": 2.5},
        )
        self.assertEqual(len(store.samples), 1)
        self.assertEqual(len(store.coverage), 1)
        self.assertIsNone(store.intervals["car_1"][0]["end"])
        self.assertEqual(store.intervals["boiler_on"][0]["start"], t0 + 30)

        # Unhealthy transition closes "ok" and opens "unhealthy"; new sample after 60s
        store.record_state(
            t0 + SAMPLE_INTERVAL_SECONDS,
            ["boiler_on"],
            "unhealthy",
            sample_values={"solar_production_kw": 3.0, "weighted_debit_kw": None},
        )
        self.assertEqual(len(store.samples), 2)
        self.assertIsNone(store.samples[-1]["d"])
        self.assertEqual(store.intervals["car_1"][0]["end"], t0 + SAMPLE_INTERVAL_SECONDS)
        self.assertEqual(store.coverage[0], {"start": t0, "end": t0 + 60, "status": "ok"})
        self.assertEqual(store.coverage[1], {"start": t0 + 60, "end": None, "status": "unhealthy"})

        # Automation disabled closes open coverage and intervals and skips sampling
        store.record_state(t0 + 180, ["boiler_on"], None)
        self.assertEqual(len(store.samples), 2)
        self.assertEqual(store.intervals["boiler_on"][0]["end"], t0 + 180)
        self.assertEqual(store.coverage[1]["end"], t0 + 180)

    def test_pruning_and_clipping_keep_rolling_24h_window(self) -> None:
        store = HemsHistoryStore(object(), "entry-1")
        now = 200_000
        cutoff = now - WINDOW_SECONDS

        # Old anchor sample + very old sample + in-window sample
        store.samples = [
            {"t": cutoff - 500, "p": 1.0, "d": 1.0, "i": 0.0, "e": 0.0, "c": 0.0, "x": 0.0},
            {"t": cutoff - 10, "p": 2.0, "d": 2.0, "i": 0.0, "e": 0.0, "c": 0.0, "x": 0.0},
            {"t": now - 60, "p": 3.0, "d": 3.0, "i": 0.0, "e": 0.0, "c": 0.0, "x": 0.0},
        ]
        store.intervals = {
            "old_only": [{"start": cutoff - 1000, "end": cutoff - 100}],
            "spanning": [{"start": cutoff - 100, "end": None}],
        }
        store.coverage = [
            {"start": cutoff - 1000, "end": cutoff - 50, "status": "ok"},
            {"start": cutoff - 50, "end": None, "status": "ok"},
        ]

        store.prune(now)
        self.assertEqual([s["t"] for s in store.samples], [cutoff - 10, now - 60])
        self.assertNotIn("old_only", store.intervals)
        self.assertIn("spanning", store.intervals)
        self.assertEqual(len(store.coverage), 1)

        snap = store.get_snapshot(now)
        self.assertEqual(snap["window_start"], cutoff)
        self.assertEqual(snap["window_end"], now)
        self.assertEqual(snap["intervals"]["spanning"], [{"start": cutoff, "end": now}])
        self.assertEqual(snap["coverage"], [{"start": cutoff, "end": now, "status": "ok"}])

    def test_rename_profile_ids_migrates_interval_keys(self) -> None:
        store = HemsHistoryStore(object(), "entry-1")
        store.intervals = {
            "car_1": [{"start": 100, "end": 200}],
            "car_2": [{"start": 300, "end": 400}],
            "boiler_on": [{"start": 100, "end": 500}],
        }
        changed = store.rename_profile_ids({"car_1": "ev_1", "car_2": "ev_2"})
        self.assertTrue(changed)
        self.assertEqual(
            set(store.intervals.keys()),
            {"ev_1", "ev_2", "boiler_on"},
        )
        self.assertEqual(store.intervals["ev_1"], [{"start": 100, "end": 200}])


class _FakeHAState:
    def __init__(self, state: str, ts: int, unit: str | None = None) -> None:
        from datetime import UTC, datetime

        self.state = state
        self.last_updated = datetime.fromtimestamp(ts, tz=UTC)
        self.last_changed = self.last_updated
        self.attributes = {"unit_of_measurement": unit} if unit else {}


class TestRecorderHistoryHelpers(unittest.TestCase):
    def test_build_samples_resamples_and_converts_units(self) -> None:
        t0 = 100_020  # 100020 // 60 * 60 == 100020
        states = {
            "sensor.pv": [
                _FakeHAState("4000", t0, "W"),
                _FakeHAState("unavailable", t0 + 120, "W"),
            ],
            "sensor.export": [
                _FakeHAState("1.5", t0 + 60, "kW"),
            ],
        }
        specs = [
            ("sensor.pv", "p", "auto"),
            ("sensor.export", "e", "kW"),
        ]
        samples = build_samples_from_state_history(states, specs, t0, t0 + 180)
        self.assertEqual(len(samples), 4)
        self.assertEqual(samples[0]["p"], 4.0)
        self.assertIsNone(samples[0]["e"])
        # Step-hold carries 4.0 into t0+60
        self.assertEqual(samples[1]["p"], 4.0)
        self.assertEqual(samples[1]["e"], 1.5)
        # unavailable clears p to None while e remains held
        self.assertIsNone(samples[2]["p"])
        self.assertEqual(samples[2]["e"], 1.5)

    def test_merge_samples_prefers_recorder_and_keeps_debit(self) -> None:
        t0 = 100_020
        recorder = [
            {"t": t0, "p": 3.5, "d": None, "i": 0.0, "e": 1.2, "c": 0.5, "x": 0.0},
            {"t": t0 + 60, "p": 4.0, "d": None, "i": 0.0, "e": 1.8, "c": 0.5, "x": 0.0},
        ]
        stored = [
            {"t": t0 + 60, "p": 1.0, "d": 2.25, "i": None, "e": None, "c": None, "x": None},
        ]
        merged = merge_samples(recorder, stored)
        self.assertEqual(len(merged), 2)
        self.assertEqual(merged[0]["p"], 3.5)
        self.assertIsNone(merged[0]["d"])
        # Minute t0+60 gets Recorder p and stored d
        self.assertEqual(merged[1]["p"], 4.0)
        self.assertEqual(merged[1]["d"], 2.25)


if __name__ == "__main__":
    unittest.main()
