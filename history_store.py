"""Rolling 24-hour history persistence for the HEMS Priorities panel."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .settings import AUTO_POWER_UNIT, POWER_UNIT_SCALES, detect_power_scale

_LOGGER = logging.getLogger(__name__)

HISTORY_STORAGE_VERSION = 1
WINDOW_SECONDS = 86400
SAMPLE_INTERVAL_SECONDS = 60
SAVE_DELAY_SECONDS = 60

_VALID_COVERAGE_STATUSES = ("ok", "unhealthy")


def _round_opt(value: float | None) -> float | None:
    if value is None:
        return None
    return round(float(value), 4)


def _normalize_interval(raw: Any) -> dict[str, int | None] | None:
    if not isinstance(raw, Mapping):
        return None
    start = raw.get("start")
    end = raw.get("end")
    if isinstance(start, bool) or not isinstance(start, (int, float)):
        return None
    start_i = int(start)
    if end is None:
        return {"start": start_i, "end": None}
    if isinstance(end, bool) or not isinstance(end, (int, float)):
        return None
    end_i = int(end)
    if end_i < start_i:
        return None
    return {"start": start_i, "end": end_i}


def _normalize_coverage(raw: Any) -> dict[str, Any] | None:
    interval = _normalize_interval(raw)
    if interval is None:
        return None
    status = raw.get("status", "ok")
    if status not in _VALID_COVERAGE_STATUSES:
        status = "ok"
    return {
        "start": interval["start"],
        "end": interval["end"],
        "status": status,
    }


def _normalize_sample(raw: Any) -> dict[str, int | float | None] | None:
    if not isinstance(raw, Mapping):
        return None
    t = raw.get("t")
    if isinstance(t, bool) or not isinstance(t, (int, float)):
        return None
    sample: dict[str, int | float | None] = {"t": int(t)}
    for key in ("p", "d", "i", "e", "c", "x"):
        val = raw.get(key)
        if val is None or isinstance(val, bool) or not isinstance(val, (int, float)):
            sample[key] = None
        else:
            sample[key] = round(float(val), 4)
    return sample


class HemsHistoryStore:
    """Stores rolling 24h sensor samples, preset intervals, and coverage gaps."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._hass = hass
        self._entry_id = entry_id
        self._store: Store[dict[str, Any]] = Store(
            hass,
            HISTORY_STORAGE_VERSION,
            f"{DOMAIN}.history.{entry_id}",
        )
        self.samples: list[dict[str, int | float | None]] = []
        self.intervals: dict[str, list[dict[str, int | None]]] = {}
        self.coverage: list[dict[str, Any]] = []
        self._dirty = False

    def _serialize(self) -> dict[str, Any]:
        return {
            "samples": self.samples,
            "intervals": self.intervals,
            "coverage": self.coverage,
        }

    def _schedule_save(self) -> None:
        self._dirty = True
        self._store.async_delay_save(self._serialize, SAVE_DELAY_SECONDS)

    def _last_known_timestamp(self) -> int | None:
        candidates: list[int] = []
        if self.samples:
            candidates.append(int(self.samples[-1]["t"]))
        for seg_list in self.intervals.values():
            for seg in seg_list:
                start = seg.get("start")
                end = seg.get("end")
                if isinstance(start, int):
                    candidates.append(start)
                if isinstance(end, int):
                    candidates.append(end)
        for seg in self.coverage:
            start = seg.get("start")
            end = seg.get("end")
            if isinstance(start, int):
                candidates.append(start)
            if isinstance(end, int):
                candidates.append(end)
        return max(candidates) if candidates else None

    async def async_load(self) -> None:
        """Load persisted history and close any segments left open by a crash."""
        try:
            data = await self._store.async_load()
        except Exception as err:  # pragma: no cover - defensive recovery
            _LOGGER.warning(
                "Failed to load HEMS history store for %s; starting empty: %s",
                self._entry_id,
                err,
            )
            data = None

        if not isinstance(data, Mapping):
            self.samples = []
            self.intervals = {}
            self.coverage = []
            return

        samples = []
        for raw_sample in data.get("samples", []) if isinstance(data.get("samples"), list) else []:
            normalized = _normalize_sample(raw_sample)
            if normalized is not None:
                samples.append(normalized)
        samples.sort(key=lambda item: int(item["t"]))
        self.samples = samples

        raw_intervals = data.get("intervals", {})
        intervals: dict[str, list[dict[str, int | None]]] = {}
        if isinstance(raw_intervals, Mapping):
            for pid, raw_list in raw_intervals.items():
                if not isinstance(pid, str) or not isinstance(raw_list, list):
                    continue
                cleaned = [
                    norm
                    for item in raw_list
                    if (norm := _normalize_interval(item)) is not None
                ]
                if cleaned:
                    cleaned.sort(key=lambda item: int(item["start"]))
                    intervals[pid] = cleaned
        self.intervals = intervals

        raw_coverage = data.get("coverage", [])
        coverage = []
        if isinstance(raw_coverage, list):
            for raw_seg in raw_coverage:
                normalized = _normalize_coverage(raw_seg)
                if normalized is not None:
                    coverage.append(normalized)
        coverage.sort(key=lambda item: int(item["start"]))
        self.coverage = coverage

        last_ts = self._last_known_timestamp()
        if last_ts is not None:
            closed = self.close_open(last_ts, schedule_save=False)
            if closed:
                self._schedule_save()

    async def async_save(self) -> None:
        """Persist history immediately to disk."""
        await self._store.async_save(self._serialize())
        self._dirty = False

    def close_open(self, now_ts: int, *, schedule_save: bool = True) -> bool:
        """Close all open coverage and interval segments at now_ts."""
        changed = False
        now_i = int(now_ts)

        for seg in self.coverage:
            if seg["end"] is None:
                seg["end"] = max(int(seg["start"]), now_i)
                changed = True

        for seg_list in self.intervals.values():
            for seg in seg_list:
                if seg["end"] is None:
                    seg["end"] = max(int(seg["start"]), now_i)
                    changed = True

        if changed and schedule_save:
            self._schedule_save()
        return changed

    def _open_profile_ids(self) -> set[str]:
        return {
            pid
            for pid, seg_list in self.intervals.items()
            if seg_list and seg_list[-1]["end"] is None
        }

    def sync_intervals(
        self,
        now_ts: int,
        enabled_profile_ids: Iterable[str],
        *,
        schedule_save: bool = True,
    ) -> bool:
        """Open newly enabled intervals and close newly disabled ones."""
        now_i = int(now_ts)
        target_ids = set(enabled_profile_ids)
        open_ids = self._open_profile_ids()
        changed = False

        for pid in open_ids - target_ids:
            seg = self.intervals[pid][-1]
            if seg["end"] is None:
                seg["end"] = max(int(seg["start"]), now_i)
                changed = True

        for pid in target_ids - open_ids:
            seg_list = self.intervals.setdefault(pid, [])
            seg_list.append({"start": now_i, "end": None})
            changed = True

        if changed and schedule_save:
            self._schedule_save()
        return changed

    def _update_coverage(self, now_ts: int, status: str) -> bool:
        now_i = int(now_ts)
        if not self.coverage or self.coverage[-1]["end"] is not None:
            self.coverage.append({"start": now_i, "end": None, "status": status})
            return True

        last = self.coverage[-1]
        if last["status"] == status:
            return False

        if int(last["start"]) >= now_i:
            last["status"] = status
            return True

        last["end"] = now_i
        self.coverage.append({"start": now_i, "end": None, "status": status})
        return True

    def record_state(
        self,
        now_ts: int,
        enabled_profile_ids: Iterable[str],
        coverage_status: str | None,
        sample_values: Mapping[str, float | None] | None = None,
        *,
        force_sample: bool = False,
    ) -> bool:
        """Record coverage, preset enablement transitions, and optional 1-min sample."""
        now_i = int(now_ts)
        changed = False

        if coverage_status is None:
            changed = self.close_open(now_i, schedule_save=False) or changed
        else:
            if coverage_status not in _VALID_COVERAGE_STATUSES:
                coverage_status = "ok"
            changed = self._update_coverage(now_i, coverage_status) or changed
            changed = (
                self.sync_intervals(now_i, enabled_profile_ids, schedule_save=False)
                or changed
            )
            if sample_values is not None:
                last_sample_ts = (
                    int(self.samples[-1]["t"]) if self.samples else None
                )
                if (
                    force_sample
                    or last_sample_ts is None
                    or now_i - last_sample_ts >= SAMPLE_INTERVAL_SECONDS
                ):
                    self.samples.append(
                        {
                            "t": now_i,
                            "p": _round_opt(sample_values.get("solar_production_kw")),
                            "d": _round_opt(sample_values.get("weighted_debit_kw")),
                            "i": _round_opt(sample_values.get("import_from_grid_kw")),
                            "e": _round_opt(sample_values.get("export_to_grid_kw")),
                            "c": _round_opt(sample_values.get("battery_charging_kw")),
                            "x": _round_opt(
                                sample_values.get("battery_discharging_kw")
                            ),
                        }
                    )
                    changed = True

        pruned = self.prune(now_i, schedule_save=False)
        changed = changed or pruned
        if changed:
            self._schedule_save()
        return changed

    def prune(self, now_ts: int, *, schedule_save: bool = False) -> bool:
        """Prune samples, intervals, and coverage outside the rolling 24h window."""
        cutoff = int(now_ts) - WINDOW_SECONDS
        changed = False

        if self.samples:
            first_in_window = 0
            while (
                first_in_window < len(self.samples)
                and int(self.samples[first_in_window]["t"]) < cutoff
            ):
                first_in_window += 1
            # Keep 1 anchor sample immediately before cutoff for smooth left-edge clipping.
            keep_from = max(0, first_in_window - 1)
            if keep_from > 0:
                self.samples = self.samples[keep_from:]
                changed = True

        empty_keys: list[str] = []
        for pid, seg_list in self.intervals.items():
            kept = [
                seg
                for seg in seg_list
                if seg["end"] is None or int(seg["end"]) > cutoff
            ]
            if len(kept) != len(seg_list):
                changed = True
            if kept:
                self.intervals[pid] = kept
            else:
                empty_keys.append(pid)
        for pid in empty_keys:
            del self.intervals[pid]
            changed = True

        if self.coverage:
            kept_cov = [
                seg
                for seg in self.coverage
                if seg["end"] is None or int(seg["end"]) > cutoff
            ]
            if len(kept_cov) != len(self.coverage):
                self.coverage = kept_cov
                changed = True

        if changed and schedule_save:
            self._schedule_save()
        return changed

    def rename_group_prefixes(self, renamed_groups: Mapping[str, str]) -> bool:
        """Migrate interval keys when variable device groups are renamed."""
        if not renamed_groups:
            return False

        changed = False
        new_intervals: dict[str, list[dict[str, int | None]]] = {}
        for pid, seg_list in self.intervals.items():
            target_pid = pid
            for old_id, new_id in renamed_groups.items():
                if not old_id or not new_id or old_id == new_id:
                    continue
                if pid == old_id:
                    target_pid = new_id
                    changed = True
                    break
                if pid.startswith(f"{old_id}_"):
                    target_pid = f"{new_id}_{pid[len(old_id) + 1:]}"
                    changed = True
                    break
            existing = new_intervals.setdefault(target_pid, [])
            existing.extend(seg_list)

        if changed:
            for seg_list in new_intervals.values():
                seg_list.sort(key=lambda item: int(item["start"]))
            self.intervals = new_intervals
            self._schedule_save()
        return changed

    def get_snapshot(self, window_end: int) -> dict[str, Any]:
        """Return history clipped to [window_end - 86400, window_end]."""
        end_i = int(window_end)
        start_i = end_i - WINDOW_SECONDS

        clipped_intervals: dict[str, list[dict[str, int]]] = {}
        for pid, seg_list in self.intervals.items():
            out: list[dict[str, int]] = []
            for seg in seg_list:
                s = int(seg["start"])
                e = end_i if seg["end"] is None else int(seg["end"])
                cs = max(start_i, s)
                ce = min(end_i, e)
                if ce > cs:
                    out.append({"start": cs, "end": ce})
            if out:
                clipped_intervals[pid] = out

        clipped_coverage: list[dict[str, Any]] = []
        for seg in self.coverage:
            s = int(seg["start"])
            e = end_i if seg["end"] is None else int(seg["end"])
            cs = max(start_i, s)
            ce = min(end_i, e)
            if ce > cs:
                clipped_coverage.append(
                    {"start": cs, "end": ce, "status": seg["status"]}
                )

        # Include up to 1 anchor sample immediately before window_start.
        samples_out = []
        anchor = None
        for sample in self.samples:
            t = int(sample["t"])
            if t < start_i:
                anchor = sample
            elif t <= end_i:
                if anchor is not None:
                    samples_out.append(anchor)
                    anchor = None
                samples_out.append(sample)
        if not samples_out and anchor is not None:
            samples_out.append(anchor)

        return {
            "window_start": start_i,
            "window_end": end_i,
            "samples": samples_out,
            "intervals": clipped_intervals,
            "coverage": clipped_coverage,
        }


RECORDER_POWER_FIELD_MAP: tuple[tuple[str, str], ...] = (
    ("solar_production_power", "p"),
    ("import_from_grid_power", "i"),
    ("export_to_grid_power", "e"),
    ("battery_charging_power", "c"),
    ("battery_discharging_power", "x"),
)


def _state_to_kw(state: Any, configured_unit: str) -> float | None:
    """Convert a Home Assistant State object to kW, or None if unavailable/invalid."""
    raw_state = getattr(state, "state", None)
    if raw_state is None or raw_state in ("unknown", "unavailable"):
        return None
    try:
        value = float(raw_state)
    except (TypeError, ValueError):
        return None
    if configured_unit == AUTO_POWER_UNIT:
        attrs = getattr(state, "attributes", None) or {}
        scale = detect_power_scale(attrs.get("unit_of_measurement"))
        if scale is None:
            scale = POWER_UNIT_SCALES["W"]
    else:
        scale = POWER_UNIT_SCALES.get(configured_unit, POWER_UNIT_SCALES["W"])
    return round(value * scale, 4)


def _state_timestamp(state: Any) -> float | None:
    """Extract UTC epoch timestamp from a Home Assistant State object."""
    last_updated = getattr(state, "last_updated", None)
    if last_updated is not None:
        return float(last_updated.timestamp())
    last_changed = getattr(state, "last_changed", None)
    if last_changed is not None:
        return float(last_changed.timestamp())
    return None


def build_samples_from_state_history(
    states_by_entity: Mapping[str, list[Any]],
    field_specs: Iterable[tuple[str, str, str]],
    window_start: int,
    window_end: int,
    *,
    step_seconds: int = SAMPLE_INTERVAL_SECONDS,
) -> list[dict[str, int | float | None]]:
    """Resample HA Recorder state history onto a fixed minute grid.

    field_specs yields (entity_id, sample_key, configured_unit).
    Uses step-hold (last known state at or before each bucket) and returns None
    for buckets before the first sample or while the sensor was unknown/unavailable.
    """
    start_i = (int(window_start) // step_seconds) * step_seconds
    end_i = int(window_end)
    if end_i < start_i:
        return []

    parsed_series: list[tuple[str, list[tuple[float, float | None]]]] = []
    for entity_id, sample_key, configured_unit in field_specs:
        raw_states = states_by_entity.get(entity_id) or []
        points: list[tuple[float, float | None]] = []
        for state in raw_states:
            ts = _state_timestamp(state)
            if ts is None:
                continue
            points.append((ts, _state_to_kw(state, configured_unit)))
        if points:
            points.sort(key=lambda item: item[0])
            parsed_series.append((sample_key, points))

    if not parsed_series:
        return []

    cursors = [0] * len(parsed_series)
    current_vals: list[float | None] = [None] * len(parsed_series)
    samples: list[dict[str, int | float | None]] = []

    bucket_ts = start_i
    while bucket_ts <= end_i:
        has_any = False
        row: dict[str, int | float | None] = {
            "t": bucket_ts,
            "p": None,
            "d": None,
            "i": None,
            "e": None,
            "c": None,
            "x": None,
        }
        for idx, (sample_key, points) in enumerate(parsed_series):
            cursor = cursors[idx]
            while cursor < len(points) and points[cursor][0] <= bucket_ts:
                current_vals[idx] = points[cursor][1]
                cursor += 1
            cursors[idx] = cursor
            val = current_vals[idx]
            row[sample_key] = val
            if val is not None:
                has_any = True
        if has_any:
            samples.append(row)
        bucket_ts += step_seconds

    return samples


def merge_samples(
    recorder_samples: Iterable[Mapping[str, int | float | None]],
    stored_samples: Iterable[Mapping[str, int | float | None]],
    *,
    bucket_seconds: int = SAMPLE_INTERVAL_SECONDS,
) -> list[dict[str, int | float | None]]:
    """Merge Recorder sensor samples with stored HEMS debit samples.

    Recorder values take priority for sensor fields (p, i, e, c, x); stored
    values supply weighted_debit_kw (d) and fill any missing sensor values.
    """
    buckets: dict[int, dict[str, int | float | None]] = {}

    for sample in stored_samples:
        t = int(sample["t"])
        bucket = (t // bucket_seconds) * bucket_seconds
        buckets[bucket] = {
            "t": bucket,
            "p": sample.get("p"),
            "d": sample.get("d"),
            "i": sample.get("i"),
            "e": sample.get("e"),
            "c": sample.get("c"),
            "x": sample.get("x"),
        }

    for sample in recorder_samples:
        t = int(sample["t"])
        bucket = (t // bucket_seconds) * bucket_seconds
        existing = buckets.get(bucket)
        if existing is None:
            buckets[bucket] = {
                "t": bucket,
                "p": sample.get("p"),
                "d": None,
                "i": sample.get("i"),
                "e": sample.get("e"),
                "c": sample.get("c"),
                "x": sample.get("x"),
            }
        else:
            for key in ("p", "i", "e", "c", "x"):
                val = sample.get(key)
                if val is not None:
                    existing[key] = val

    return [buckets[key] for key in sorted(buckets)]


async def async_fetch_recorder_samples(
    hass: HomeAssistant,
    settings: Mapping[str, Any],
    window_start: int,
    window_end: int,
) -> list[dict[str, int | float | None]]:
    """Read the last 24h of configured power sensor states from HA Recorder."""
    entities = settings.get("sensor_entities") or {}
    power_units = settings.get("power_units") or {}
    field_specs: list[tuple[str, str, str]] = []
    entity_ids: list[str] = []
    for setting_key, sample_key in RECORDER_POWER_FIELD_MAP:
        entity_id = entities.get(setting_key)
        if not entity_id:
            continue
        unit = power_units.get(setting_key, AUTO_POWER_UNIT)
        field_specs.append((entity_id, sample_key, unit))
        if entity_id not in entity_ids:
            entity_ids.append(entity_id)

    if not entity_ids:
        return []

    try:
        from homeassistant.components.recorder import get_instance
        from homeassistant.components.recorder.history import get_significant_states
    except ImportError:
        return []

    try:
        recorder = get_instance(hass)
    except Exception:
        return []

    start_dt = datetime.fromtimestamp(window_start, tz=UTC)
    end_dt = datetime.fromtimestamp(window_end, tz=UTC)
    try:
        states_by_entity = await recorder.async_add_executor_job(
            get_significant_states,
            hass,
            start_dt,
            end_dt,
            entity_ids,
            None,
            True,
            False,
            False,
            False,
        )
    except Exception as err:
        _LOGGER.warning("Failed to fetch HEMS sensor history from Recorder: %s", err)
        return []

    if not isinstance(states_by_entity, Mapping):
        return []
    return build_samples_from_state_history(
        states_by_entity, field_specs, window_start, window_end
    )
