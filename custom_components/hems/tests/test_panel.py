"""Unit tests for panel websocket commands."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from functools import partial
from hashlib import sha256
import inspect
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg


def _install_panel_stubs() -> None:
    if "probatio" not in sys.modules:
        probatio_mod = types.ModuleType("probatio")
        probatio_mod.Required = lambda key: key
        probatio_mod.Optional = lambda key, default=None: key
        probatio_mod.Any = lambda *args: args
        sys.modules["probatio"] = probatio_mod

    sys.modules.setdefault("homeassistant", types.ModuleType("homeassistant"))
    sys.modules.setdefault("homeassistant.util", types.ModuleType("homeassistant.util"))

    ha_dt = sys.modules.setdefault(
        "homeassistant.util.dt", types.ModuleType("homeassistant.util.dt")
    )
    if not hasattr(ha_dt, "now"):
        ha_dt.now = lambda: datetime.now(UTC)
    if not hasattr(ha_dt, "utcnow"):
        ha_dt.utcnow = lambda: datetime.now(UTC)
    if not hasattr(ha_dt, "get_default_time_zone"):
        ha_dt.get_default_time_zone = lambda: UTC

    ha_ce = sys.modules.setdefault(
        "homeassistant.config_entries", types.ModuleType("homeassistant.config_entries")
    )
    if not hasattr(ha_ce, "ConfigEntry"):
        ha_ce.ConfigEntry = object

    ha_core = sys.modules.setdefault(
        "homeassistant.core", types.ModuleType("homeassistant.core")
    )
    if not hasattr(ha_core, "Event"):
        ha_core.Event = object
    if not hasattr(ha_core, "HomeAssistant"):
        ha_core.HomeAssistant = object
    if not hasattr(ha_core, "callback"):
        ha_core.callback = lambda fn: fn

    sys.modules.setdefault(
        "homeassistant.helpers", types.ModuleType("homeassistant.helpers")
    )
    ha_debounce = sys.modules.setdefault(
        "homeassistant.helpers.debounce",
        types.ModuleType("homeassistant.helpers.debounce"),
    )
    if not hasattr(ha_debounce, "Debouncer"):
        class _FakeDebouncer:
            def __init__(self, *args, **kwargs) -> None:
                pass

        ha_debounce.Debouncer = _FakeDebouncer

    ha_event = sys.modules.setdefault(
        "homeassistant.helpers.event",
        types.ModuleType("homeassistant.helpers.event"),
    )
    if not hasattr(ha_event, "async_track_state_change_event"):
        ha_event.async_track_state_change_event = lambda *args, **kwargs: (lambda: None)

    ha_uc = sys.modules.setdefault(
        "homeassistant.helpers.update_coordinator",
        types.ModuleType("homeassistant.helpers.update_coordinator"),
    )
    if not hasattr(ha_uc, "TimestampDataUpdateCoordinator"):
        class _FakeCoordinator:
            def __init__(self, hass, logger, **kwargs) -> None:
                self.hass = hass
                self.logger = logger
                self.config_entry = kwargs.get("config_entry")
                self.data = None

            def __class_getitem__(cls, item):
                return cls

        ha_uc.TimestampDataUpdateCoordinator = _FakeCoordinator

    ha_storage = sys.modules.setdefault(
        "homeassistant.helpers.storage",
        types.ModuleType("homeassistant.helpers.storage"),
    )
    if not hasattr(ha_storage, "Store"):
        class _FakeStore:
            def __init__(self, *args, **kwargs) -> None:
                pass

            async def async_load(self):
                return None

            async def async_save(self, data) -> None:
                pass

            def async_delay_save(self, data_func, delay) -> None:
                pass

        ha_storage.Store = _FakeStore

    sys.modules.setdefault(
        "homeassistant.components", types.ModuleType("homeassistant.components")
    )
    ha_frontend = sys.modules.setdefault(
        "homeassistant.components.frontend",
        types.ModuleType("homeassistant.components.frontend"),
    )
    if not hasattr(ha_frontend, "async_remove_panel"):
        ha_frontend.async_remove_panel = lambda *args, **kwargs: None

    ha_panel_custom = sys.modules.setdefault(
        "homeassistant.components.panel_custom",
        types.ModuleType("homeassistant.components.panel_custom"),
    )
    if not hasattr(ha_panel_custom, "async_register_panel"):
        async def _async_register_panel(*args, **kwargs) -> None:
            pass

        ha_panel_custom.async_register_panel = _async_register_panel

    ha_http = sys.modules.setdefault(
        "homeassistant.components.http",
        types.ModuleType("homeassistant.components.http"),
    )
    if not hasattr(ha_http, "StaticPathConfig"):
        class _StaticPathConfig:
            def __init__(self, *args, **kwargs) -> None:
                pass

        ha_http.StaticPathConfig = _StaticPathConfig

    ha_ws = sys.modules.setdefault(
        "homeassistant.components.websocket_api",
        types.ModuleType("homeassistant.components.websocket_api"),
    )
    if not hasattr(ha_ws, "websocket_command"):
        ha_ws.websocket_command = lambda schema: (lambda fn: fn)
    if not hasattr(ha_ws, "require_admin"):
        ha_ws.require_admin = lambda fn: fn
    if not hasattr(ha_ws, "async_response"):
        def _async_response(fn):
            fn._ws_async_response = True
            return fn

        ha_ws.async_response = _async_response
    if not hasattr(ha_ws, "ActiveConnection"):
        ha_ws.ActiveConnection = object
    if not hasattr(ha_ws, "async_register_command"):
        ha_ws.async_register_command = lambda hass, cmd: None
    if not hasattr(ha_ws, "event_message"):
        ha_ws.event_message = lambda msg_id, data: {
            "id": msg_id,
            "type": "event",
            "event": data,
        }


_install_panel_stubs()

from hems import panel  # noqa: E402
from hems.const import DOMAIN  # noqa: E402


class FakeConnection:
    def __init__(self) -> None:
        self.results: list[tuple[int, object]] = []
        self.errors: list[tuple[int, str, str]] = []

    def send_result(self, msg_id: int, payload: object = None) -> None:
        self.results.append((msg_id, payload))

    def send_error(self, msg_id: int, code: str, message: str) -> None:
        self.errors.append((msg_id, code, message))


class FakeCoordinator:
    def __init__(self) -> None:
        self.profiles = [{"profile_id": "car:car1", "device_group_id": "car"}]
        self.variable_groups = [{"deviceId": "car", "presets": []}]
        self.latitude = 47.37
        self.longitude = 8.54
        self.using_default_coordinates = False
        self.device_overrides = []
        self.enabled = True
        self.device_states = {}
        self.sensor_warnings = []
        self.last_update_success = True
        self.last_successful_update = None
        self.data = types.SimpleNamespace(
            enabled_profile_ids=[],
            enabled_device_power_kw=0.0,
        )
        self.settings = {
            "algorithm": {"debit_strategy": "weighted"},
            "panel_tilt_degrees": 30.0,
        }

    def get_instant_values(self) -> dict[str, object]:
        return {}


class FakeConfigEntries:
    def async_get_entry(self, entry_id: str):
        return types.SimpleNamespace(title="HEMS")


class FakeHttp:
    def __init__(self) -> None:
        self.static_paths: list[object] = []

    async def async_register_static_paths(self, paths) -> None:
        self.static_paths.extend(paths)


class FakeHass:
    def __init__(self, coordinator: FakeCoordinator | None) -> None:
        coordinators = {"entry-1": coordinator} if coordinator is not None else {}
        self.data = {DOMAIN: {"coordinators": coordinators}}
        self.config_entries = FakeConfigEntries()
        self.http = FakeHttp()
        self.executor_calls: list[tuple[object, tuple[object, ...]]] = []

    def path(self, filename: str) -> str:
        return filename

    @property
    def config(self):
        return self

    async def async_add_executor_job(self, target, *args):
        # Match Home Assistant's signature: no keyword arguments accepted.
        self.executor_calls.append((target, args))
        return target(*args)


class TestWebsocketSimulateDay(unittest.TestCase):
    def test_handler_uses_async_response_and_runs_in_executor(self) -> None:
        self.assertTrue(inspect.iscoroutinefunction(panel.websocket_simulate_day))
        self.assertTrue(getattr(panel.websocket_simulate_day, "_ws_async_response", False))

        coordinator = FakeCoordinator()
        hass = FakeHass(coordinator)
        connection = FakeConnection()
        msg = {
            "id": 7,
            "type": panel.WS_SIMULATE_DAY,
            "entry_id": "entry-1",
            "test_date": "2026-06-21",
            "weather_profile": "clear",
            "battery_soc_percent": 50,
            "extra_load_kw": 1.25,
        }
        expected_result = {"samples": [], "summary": {"import_kwh": 0.0}}

        with patch.object(panel, "simulate_day", return_value=expected_result) as mock_sim:
            asyncio.run(panel.websocket_simulate_day(hass, connection, msg))

        self.assertEqual(connection.errors, [])
        self.assertEqual(connection.results, [(7, expected_result)])
        self.assertEqual(len(hass.executor_calls), 1)
        target, args = hass.executor_calls[0]
        self.assertEqual(args, ())
        self.assertIsInstance(target, partial)
        self.assertIs(target.func, mock_sim)
        mock_sim.assert_called_once_with(
            coordinator.profiles,
            coordinator.settings["algorithm"],
            variable_groups=coordinator.variable_groups,
            latitude=47.37,
            longitude=8.54,
            panel_tilt_degrees=30.0,
            battery_soc_percent=50,
            extra_load_kw=1.25,
            test_date=date(2026, 6, 21),
            time_zone=UTC,
            weather_profile="clear",
        )

    def test_entry_not_loaded_returns_error(self) -> None:
        hass = FakeHass(None)
        connection = FakeConnection()
        msg = {
            "id": 1,
            "type": panel.WS_SIMULATE_DAY,
            "entry_id": "missing",
            "test_date": "2026-06-21",
            "weather_profile": "clear",
            "battery_soc_percent": 50,
            "extra_load_kw": 0.0,
        }

        asyncio.run(panel.websocket_simulate_day(hass, connection, msg))

        self.assertEqual(connection.results, [])
        self.assertEqual(
            connection.errors,
            [(1, "entry_not_loaded", "The selected integration entry is not loaded.")],
        )
        self.assertEqual(hass.executor_calls, [])

    def test_invalid_weather_profile_returns_error_before_executor(self) -> None:
        hass = FakeHass(FakeCoordinator())
        connection = FakeConnection()
        msg = {
            "id": 2,
            "type": panel.WS_SIMULATE_DAY,
            "entry_id": "entry-1",
            "test_date": "2026-06-21",
            "weather_profile": "foggy",
            "battery_soc_percent": 50,
            "extra_load_kw": 0.0,
        }

        asyncio.run(panel.websocket_simulate_day(hass, connection, msg))

        self.assertEqual(connection.results, [])
        self.assertEqual(len(connection.errors), 1)
        self.assertEqual(connection.errors[0][0], 2)
        self.assertEqual(connection.errors[0][1], "invalid_simulation")
        self.assertEqual(hass.executor_calls, [])

    def test_simulate_day_allows_omitted_battery_soc_percent(self) -> None:
        coordinator = FakeCoordinator()
        hass = FakeHass(coordinator)
        connection = FakeConnection()
        msg = {
            "id": 8,
            "type": panel.WS_SIMULATE_DAY,
            "entry_id": "entry-1",
            "test_date": "2026-06-21",
            "weather_profile": "clear",
            "extra_load_kw": 0.0,
        }
        expected_result = {"battery_enabled": False, "samples": [], "summary": {}}

        with patch.object(panel, "simulate_day", return_value=expected_result) as mock_sim:
            asyncio.run(panel.websocket_simulate_day(hass, connection, msg))

        self.assertEqual(connection.errors, [])
        self.assertEqual(connection.results, [(8, expected_result)])
        mock_sim.assert_called_once_with(
            coordinator.profiles,
            coordinator.settings["algorithm"],
            variable_groups=coordinator.variable_groups,
            latitude=47.37,
            longitude=8.54,
            panel_tilt_degrees=30.0,
            battery_soc_percent=None,
            extra_load_kw=0.0,
            test_date=date(2026, 6, 21),
            time_zone=UTC,
            weather_profile="clear",
        )


class TestWebsocketGetConfigCoordinates(unittest.TestCase):
    def test_get_config_exposes_using_default_coordinates_flag(self) -> None:
        coordinator = FakeCoordinator()
        coordinator.using_default_coordinates = True
        hass = FakeHass(coordinator)
        connection = FakeConnection()

        with patch.object(panel, "check_entity_health", return_value=[]):
            panel.websocket_get_config(hass, connection, {"id": 5, "type": panel.WS_GET_CONFIG})

        self.assertEqual(connection.errors, [])
        self.assertEqual(len(connection.results), 1)
        entry_payload = connection.results[0][1]["entries"][0]
        self.assertTrue(entry_payload["using_default_coordinates"])
        self.assertEqual(
            entry_payload["effective_coordinates"],
            {"latitude": 47.37, "longitude": 8.54},
        )


class TestPanelAssetHashing(unittest.TestCase):
    def test_compute_panel_asset_hash_hashes_sorted_js_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            (root / "sub").mkdir()
            (root / "b.js").write_bytes(b"console.log('b');")
            (root / "sub" / "a.js").write_bytes(b"console.log('a');")
            (root / "ignored.css").write_bytes(b"body {}")

            expected = sha256(b"console.log('b');console.log('a');").hexdigest()[:12]
            self.assertEqual(panel._compute_panel_asset_hash(root), expected)

    def test_async_register_panel_runs_hash_once_in_executor_and_caches(self) -> None:
        hass = FakeHass(FakeCoordinator())
        expected_www = Path(panel.__file__).parent / "www"

        with patch.object(panel, "_compute_panel_asset_hash", return_value="abc123def456") as mock_hash:
            asyncio.run(panel.async_register_panel(hass))
            asyncio.run(panel.async_register_panel(hass))

        self.assertEqual(
            hass.executor_calls,
            [(mock_hash, (expected_www,))],
        )
        self.assertEqual(hass.data[DOMAIN]["panel_asset_hash"], "abc123def456")
        self.assertTrue(hass.data[DOMAIN]["static_registered"])
        self.assertTrue(hass.data[DOMAIN]["commands_registered"])
        self.assertTrue(hass.data[DOMAIN]["panel_registered"])


if __name__ == "__main__":
    unittest.main()
