"""Unit tests for integration setup in __init__.py."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
import importlib.util
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if "hems" not in sys.modules:
    pkg = types.ModuleType("hems")
    pkg.__path__ = [str(ROOT)]
    sys.modules["hems"] = pkg


def _load_hems_init():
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

    ha_const = sys.modules.setdefault(
        "homeassistant.const", types.ModuleType("homeassistant.const")
    )
    if not hasattr(ha_const, "EVENT_HOMEASSISTANT_STOP"):
        ha_const.EVENT_HOMEASSISTANT_STOP = "homeassistant_stop"
    if not hasattr(ha_const, "EVENT_CORE_CONFIG_UPDATE"):
        ha_const.EVENT_CORE_CONFIG_UPDATE = "core_config_updated"
    if not hasattr(ha_const, "Platform"):
        ha_const.Platform = object

    ha_ce = sys.modules.setdefault(
        "homeassistant.config_entries", types.ModuleType("homeassistant.config_entries")
    )
    orig_config_entry = getattr(ha_ce, "ConfigEntry", None)
    if orig_config_entry is None or orig_config_entry is object:
        class _ConfigEntry:
            def __class_getitem__(cls, item):
                return cls

        ha_ce.ConfigEntry = _ConfigEntry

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
    ha_dr = sys.modules.setdefault(
        "homeassistant.helpers.device_registry",
        types.ModuleType("homeassistant.helpers.device_registry"),
    )
    if not hasattr(ha_dr, "DeviceEntry"):
        ha_dr.DeviceEntry = object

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

    if "probatio" not in sys.modules:
        probatio_mod = types.ModuleType("probatio")
        probatio_mod.Required = lambda key: key
        probatio_mod.Optional = lambda key, default=None: key
        probatio_mod.Any = lambda *args: args
        sys.modules["probatio"] = probatio_mod

    spec = importlib.util.spec_from_file_location("hems_init_under_test", ROOT / "__init__.py")
    module = importlib.util.module_from_spec(spec)
    module.__package__ = "hems"
    sys.modules["hems_init_under_test"] = module
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


hems_init = _load_hems_init()
from hems.settings import default_settings  # noqa: E402


class _FakeConfig:
    def __init__(self, latitude: float | None, longitude: float | None, time_zone: str) -> None:
        self.latitude = latitude
        self.longitude = longitude
        self.time_zone = time_zone

    def path(self, filename: str) -> str:
        return filename


class _FakeBus:
    def __init__(self) -> None:
        self.listeners: dict[str, list[object]] = {}

    def async_listen_once(self, event_type, callback):
        return lambda: None

    def async_listen(self, event_type, callback):
        self.listeners.setdefault(event_type, []).append(callback)
        return lambda: None


class _FakeConfigEntries:
    async def async_forward_entry_setups(self, entry, platforms) -> None:
        pass


class _FakeHass:
    def __init__(self, latitude: float | None, longitude: float | None, time_zone: str = "Etc/UTC") -> None:
        self.config = _FakeConfig(latitude, longitude, time_zone)
        self.bus = _FakeBus()
        self.config_entries = _FakeConfigEntries()
        self.data = {}
        self.executor_calls: list[tuple[object, tuple[object, ...]]] = []

    async def async_add_executor_job(self, target, *args):
        self.executor_calls.append((target, args))
        return target(*args)


class _FakeEntry:
    def __init__(self) -> None:
        self.entry_id = "entry-1"
        self.options = {}
        self.runtime_data = None
        self.unload_callbacks = []

    def async_on_unload(self, cb) -> None:
        self.unload_callbacks.append(cb)

    def add_update_listener(self, listener):
        return lambda: None


class TestAsyncSetupEntryCoordinates(unittest.TestCase):
    def _run_setup(self, latitude: float | None, longitude: float | None):
        hass = _FakeHass(latitude, longitude)
        entry = _FakeEntry()
        fake_history_store = MagicMock()
        fake_history_store.async_load = AsyncMock()
        fake_coordinator = MagicMock()
        fake_coordinator.async_config_entry_first_refresh = AsyncMock()

        with (
            patch.object(
                hems_init,
                "async_load_or_migrate_device_config",
                AsyncMock(return_value=(default_settings(), [], [], [], [])),
            ),
            patch.object(hems_init, "HemsHistoryStore", return_value=fake_history_store),
            patch.object(hems_init, "HemsCoordinator", return_value=fake_coordinator) as mock_coord_cls,
            patch.object(hems_init, "async_register_panel", AsyncMock()),
        ):
            result = asyncio.run(hems_init.async_setup_entry(hass, entry))

        self.assertTrue(result)
        return hass, mock_coord_cls

    def test_resolves_ha_coordinates_in_executor_without_default_flag(self) -> None:
        hass, mock_coord_cls = self._run_setup(48.85, 2.35)
        self.assertEqual(
            hass.executor_calls,
            [(hems_init.resolve_coordinates, (48.85, 2.35, UTC, "Etc/UTC"))],
        )
        kwargs = mock_coord_cls.call_args.kwargs
        self.assertEqual(kwargs["coordinates"], (48.85, 2.35))
        self.assertFalse(kwargs["using_default_coordinates"])

    def test_resolves_timezone_default_coordinates_in_executor_with_default_flag(self) -> None:
        hass, mock_coord_cls = self._run_setup(0.0, 0.0)
        self.assertEqual(
            hass.executor_calls,
            [(hems_init.resolve_coordinates, (0.0, 0.0, UTC, "Etc/UTC"))],
        )
        kwargs = mock_coord_cls.call_args.kwargs
        lat, lon = kwargs["coordinates"]
        self.assertTrue(-90 <= lat <= 90)
        self.assertTrue(-180 <= lon <= 180)
        self.assertTrue(kwargs["using_default_coordinates"])

    def test_core_config_update_listener_refreshes_coordinates(self) -> None:
        hass = _FakeHass(0.0, 0.0)
        entry = _FakeEntry()
        fake_history_store = MagicMock()
        fake_history_store.async_load = AsyncMock()
        fake_coordinator = MagicMock()
        fake_coordinator.async_config_entry_first_refresh = AsyncMock()
        fake_coordinator.async_refresh_coordinates = AsyncMock()

        with (
            patch.object(
                hems_init,
                "async_load_or_migrate_device_config",
                AsyncMock(return_value=(default_settings(), [], [], [], [])),
            ),
            patch.object(hems_init, "HemsHistoryStore", return_value=fake_history_store),
            patch.object(hems_init, "HemsCoordinator", return_value=fake_coordinator),
            patch.object(hems_init, "async_register_panel", AsyncMock()),
        ):
            asyncio.run(hems_init.async_setup_entry(hass, entry))

        listeners = hass.bus.listeners.get("core_config_updated", [])
        self.assertEqual(len(listeners), 1)
        asyncio.run(listeners[0](object()))
        fake_coordinator.async_refresh_coordinates.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
