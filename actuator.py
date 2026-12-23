"""Home Assistant actuator adapter layer for Sol Assistant 2."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
import logging
from typing import Any

from .device_config import SUPPORTED_ENTITY_DOMAINS, DeviceProfile

_LOGGER = logging.getLogger(__name__)


class Actuator(ABC):
    """Abstract base class for applying profile allocation decisions."""

    @abstractmethod
    async def apply(
        self,
        profiles: list[DeviceProfile],
        enabled_profile_ids: Iterable[str],
        previous_enabled_profile_ids: Iterable[str],
    ) -> dict[str, dict[str, Any]]:
        """Apply desired enabled/disabled states for all bound profiles.

        Returns a snapshot mapping profile_id -> simulated or applied state dict.
        """


def _build_transition_plan(
    profiles: list[DeviceProfile],
    enabled_profile_ids: Iterable[str],
    previous_enabled_profile_ids: Iterable[str],
) -> tuple[list[DeviceProfile], list[DeviceProfile]]:
    """Compute (to_disable, to_enable) profiles without flickering shared entities.

    When one mode in a device_group_id is enabled and another is disabled:
    - Apply disable actions only for entities NOT targeted by the newly active mode.
    - Apply enable action (including mode_value if set) for the active mode.
    """
    enabled_set = set(enabled_profile_ids)
    prev_set = set(previous_enabled_profile_ids)

    active_entities: set[str] = {
        p["entity_id"]
        for p in profiles
        if p["profile_id"] in enabled_set and p.get("entity_id")
    }

    to_disable: list[DeviceProfile] = []
    to_enable: list[DeviceProfile] = []

    for profile in profiles:
        entity_id = profile.get("entity_id")
        if not entity_id:
            continue
        pid = profile["profile_id"]
        if pid in enabled_set:
            to_enable.append(profile)
        elif pid in prev_set and entity_id not in active_entities:
            to_disable.append(profile)

    return to_disable, to_enable


class SimulatedActuator(Actuator):
    """In-memory actuator that records intended states without calling HA services."""

    def __init__(self) -> None:
        self.states: dict[str, dict[str, Any]] = {}
        self.actions: list[dict[str, Any]] = []

    async def apply(
        self,
        profiles: list[DeviceProfile],
        enabled_profile_ids: Iterable[str],
        previous_enabled_profile_ids: Iterable[str],
    ) -> dict[str, dict[str, Any]]:
        enabled_set = set(enabled_profile_ids)
        prev_set = set(previous_enabled_profile_ids)
        to_disable, to_enable = _build_transition_plan(
            profiles, enabled_set, prev_set
        )

        self.actions.clear()
        for profile in to_disable:
            entity_id = profile["entity_id"]
            if not entity_id:
                continue
            action = {
                "profile_id": profile["profile_id"],
                "entity_id": entity_id,
                "action": "disable",
                "mode_value": None,
            }
            self.actions.append(action)
            _LOGGER.debug(
                "[DRY-RUN] Would disable %s (%s)",
                profile["profile_id"],
                entity_id,
            )

        for profile in to_enable:
            entity_id = profile["entity_id"]
            if not entity_id:
                continue
            mode_value = profile.get("mode_value")
            action = {
                "profile_id": profile["profile_id"],
                "entity_id": entity_id,
                "action": "enable",
                "mode_value": mode_value,
            }
            self.actions.append(action)
            _LOGGER.debug(
                "[DRY-RUN] Would enable %s (%s, mode_value=%r)",
                profile["profile_id"],
                entity_id,
                mode_value,
            )

        self.states = {
            profile["profile_id"]: {
                "entity_id": profile.get("entity_id"),
                "enabled": profile["profile_id"] in enabled_set,
                "mode_value": profile.get("mode_value")
                if profile["profile_id"] in enabled_set
                else None,
                "simulated": True,
            }
            for profile in profiles
        }
        return self.states


class HomeAssistantActuator(Actuator):
    """Actuator that reads HA states and calls services idempotently."""

    def __init__(self, hass: Any) -> None:
        self._hass = hass

    async def apply(
        self,
        profiles: list[DeviceProfile],
        enabled_profile_ids: Iterable[str],
        previous_enabled_profile_ids: Iterable[str],
    ) -> dict[str, dict[str, Any]]:
        enabled_set = set(enabled_profile_ids)
        prev_set = set(previous_enabled_profile_ids)
        to_disable, to_enable = _build_transition_plan(
            profiles, enabled_set, prev_set
        )

        # Apply disables first (only for entities not targeted by any active profile).
        for profile in to_disable:
            await self._disable_profile(profile)

        # Apply enables (including mode_value for input_select / input_number).
        for profile in to_enable:
            was_enabled = profile["profile_id"] in prev_set
            await self._enable_profile(profile, was_enabled=was_enabled)

        return {
            profile["profile_id"]: {
                "entity_id": profile.get("entity_id"),
                "enabled": profile["profile_id"] in enabled_set,
                "mode_value": profile.get("mode_value")
                if profile["profile_id"] in enabled_set
                else None,
                "simulated": False,
            }
            for profile in profiles
        }

    def _get_state(self, entity_id: str) -> Any | None:
        state_obj = self._hass.states.get(entity_id)
        if state_obj is None or state_obj.state in ("unknown", "unavailable"):
            _LOGGER.warning(
                "Entity %s is missing or %s; skipping service call.",
                entity_id,
                "missing" if state_obj is None else state_obj.state,
            )
            return None
        return state_obj

    async def _call_service(
        self, domain: str, service: str, data: Mapping[str, Any], profile_id: str
    ) -> None:
        try:
            await self._hass.services.async_call(
                domain, service, dict(data), blocking=False
            )
        except Exception:  # noqa: BLE001 - isolate failures per profile
            _LOGGER.exception(
                "Failed to call %s.%s for profile %s (%s)",
                domain,
                service,
                profile_id,
                data.get("entity_id"),
            )

    async def _enable_profile(
        self, profile: DeviceProfile, *, was_enabled: bool
    ) -> None:
        entity_id = profile.get("entity_id")
        if not entity_id:
            return
        domain = entity_id.split(".", 1)[0]
        if domain not in SUPPORTED_ENTITY_DOMAINS:
            _LOGGER.warning(
                "Unsupported domain '%s' for entity %s (profile %s); skipping.",
                domain,
                entity_id,
                profile["profile_id"],
            )
            return

        state_obj = self._get_state(entity_id)
        if state_obj is None:
            return

        mode_value = profile.get("mode_value")
        if domain in ("switch", "input_boolean"):
            if state_obj.state == "on":
                return
            await self._call_service(
                domain,
                "turn_on",
                {"entity_id": entity_id},
                profile["profile_id"],
            )
        elif domain == "automation":
            # Only invoke on disabled -> enabled transition.
            if was_enabled:
                return
            await self._call_service(
                "automation",
                "trigger",
                {"entity_id": entity_id},
                profile["profile_id"],
            )
        elif domain == "input_select":
            if mode_value is None:
                _LOGGER.warning(
                    "Profile %s bound to input_select %s has no mode_value; skipping.",
                    profile["profile_id"],
                    entity_id,
                )
                return
            if state_obj.state == str(mode_value):
                return
            await self._call_service(
                "input_select",
                "select_option",
                {"entity_id": entity_id, "option": str(mode_value)},
                profile["profile_id"],
            )
        elif domain == "input_number":
            if mode_value is None:
                _LOGGER.warning(
                    "Profile %s bound to input_number %s has no mode_value; skipping.",
                    profile["profile_id"],
                    entity_id,
                )
                return
            target = float(mode_value)
            try:
                current = float(state_obj.state)
            except (TypeError, ValueError):
                current = None
            if current is not None and current == target:
                return
            await self._call_service(
                "input_number",
                "set_value",
                {"entity_id": entity_id, "value": target},
                profile["profile_id"],
            )
        elif domain == "climate":
            target_mode = str(mode_value) if mode_value is not None else "heat"
            if state_obj.state == target_mode:
                return
            await self._call_service(
                "climate",
                "set_hvac_mode",
                {"entity_id": entity_id, "hvac_mode": target_mode},
                profile["profile_id"],
            )

    async def _disable_profile(self, profile: DeviceProfile) -> None:
        entity_id = profile.get("entity_id")
        if not entity_id:
            return
        domain = entity_id.split(".", 1)[0]
        if domain not in SUPPORTED_ENTITY_DOMAINS:
            _LOGGER.warning(
                "Unsupported domain '%s' for entity %s (profile %s); skipping.",
                domain,
                entity_id,
                profile["profile_id"],
            )
            return

        state_obj = self._get_state(entity_id)
        if state_obj is None:
            return

        if domain in ("switch", "input_boolean"):
            if state_obj.state == "off":
                return
            await self._call_service(
                domain,
                "turn_off",
                {"entity_id": entity_id},
                profile["profile_id"],
            )
        elif domain == "automation":
            # No-op on disable
            return
        elif domain == "input_select":
            # No-op on disable (no off value configured)
            return
        elif domain == "input_number":
            target = 0.0
            try:
                current = float(state_obj.state)
            except (TypeError, ValueError):
                current = None
            if current is not None and current == target:
                return
            await self._call_service(
                "input_number",
                "set_value",
                {"entity_id": entity_id, "value": target},
                profile["profile_id"],
            )
        elif domain == "climate":
            if state_obj.state == "off":
                return
            await self._call_service(
                "climate",
                "set_hvac_mode",
                {"entity_id": entity_id, "hvac_mode": "off"},
                profile["profile_id"],
            )
