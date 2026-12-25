"""Home Assistant actuator adapter layer for Sol Assistant 2."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
import logging
from typing import Any

from .device_config import (
    SUPPORTED_ENTITY_DOMAINS,
    DeviceAction,
    DeviceProfile,
    GroupPreset,
    VariableDeviceGroup,
    parse_composite_device_id,
    parse_preset_id,
)

_LOGGER = logging.getLogger(__name__)


class Actuator(ABC):
    """Abstract base class for applying profile allocation decisions."""

    @abstractmethod
    async def apply(
        self,
        profiles: list[DeviceProfile],
        enabled_profile_ids: Iterable[str],
        previous_enabled_profile_ids: Iterable[str],
        variable_groups: list[VariableDeviceGroup] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Apply desired enabled/disabled states for all bound profiles.

        Returns a snapshot mapping profile_id -> simulated or applied state dict.
        """


def _get_group_id(group: Mapping[str, Any]) -> str:
    return str(group.get("deviceId") or group.get("id") or "")


def _parse_group_profile_id(
    pid: str, variable_groups: list[VariableDeviceGroup]
) -> tuple[str, str] | None:
    parsed = parse_preset_id(pid, variable_groups)
    if parsed is not None:
        return parsed
    return parse_composite_device_id(pid)


def _resolve_group_transitions(
    variable_groups: list[VariableDeviceGroup],
    enabled_profile_ids: set[str],
    previous_enabled_profile_ids: set[str],
) -> list[tuple[VariableDeviceGroup, GroupPreset | None, GroupPreset | None]]:
    """For each group, return (group, previous_preset, active_preset)."""
    groups_by_id = {_get_group_id(g): g for g in variable_groups}
    active_by_group: dict[str, GroupPreset] = {}
    prev_by_group: dict[str, GroupPreset] = {}

    for pid in previous_enabled_profile_ids:
        parsed = _parse_group_profile_id(pid, variable_groups)
        if parsed is None:
            continue
        group_id, preset_name = parsed
        group = groups_by_id.get(group_id)
        if group is None:
            continue
        preset = next(
            (p for p in group["presets"] if p["name"] == preset_name),
            None,
        )
        if preset is not None:
            prev_by_group[group_id] = preset

    for pid in enabled_profile_ids:
        parsed = _parse_group_profile_id(pid, variable_groups)
        if parsed is None:
            continue
        group_id, preset_name = parsed
        group = groups_by_id.get(group_id)
        if group is None:
            continue
        preset = next(
            (p for p in group["presets"] if p["name"] == preset_name),
            None,
        )
        if preset is not None:
            active_by_group[group_id] = preset

    transitions: list[tuple[VariableDeviceGroup, GroupPreset | None, GroupPreset | None]] = []
    for group in variable_groups:
        gid = _get_group_id(group)
        prev_preset = prev_by_group.get(gid)
        active_preset = active_by_group.get(gid)
        if prev_preset is not None or active_preset is not None:
            transitions.append((group, prev_preset, active_preset))
    return transitions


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
        variable_groups: list[VariableDeviceGroup] | None = None,
    ) -> dict[str, dict[str, Any]]:
        enabled_set = set(enabled_profile_ids)
        prev_set = set(previous_enabled_profile_ids)
        self.actions.clear()

        group_ids = {_get_group_id(g) for g in variable_groups} if variable_groups else set()
        if variable_groups:
            for group, prev_preset, active_preset in _resolve_group_transitions(
                variable_groups, enabled_set, prev_set
            ):
                gid = _get_group_id(group)
                target_preset = active_preset if active_preset is not None else (
                    group["presets"][0] if prev_preset is not None and group.get("presets") else None
                )
                if target_preset is not None:
                    for action_def in target_preset.get("actions", []):
                        entity_id = action_def.get("target", {}).get("entity_id", "")
                        self.actions.append(
                            {
                                "group_id": gid,
                                "preset": target_preset["name"],
                                "action": action_def.get("action", ""),
                                "entity_id": entity_id,
                                "data": dict(action_def.get("data", {})) if action_def.get("data") else {},
                            }
                        )

        legacy_profiles = [
            p
            for p in profiles
            if not (
                variable_groups
                and (parsed := _parse_group_profile_id(p["profile_id"], variable_groups)) is not None
                and parsed[0] in group_ids
            )
        ]
        to_disable, to_enable = _build_transition_plan(
            legacy_profiles, enabled_set, prev_set
        )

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
        if variable_groups:
            for group, _prev_preset, active_preset in _resolve_group_transitions(
                variable_groups, enabled_set, prev_set
            ):
                gid = _get_group_id(group)
                self.states[gid] = {
                    "enabled": active_preset is not None,
                    "preset": active_preset["name"] if active_preset is not None else "off",
                    "simulated": True,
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
        variable_groups: list[VariableDeviceGroup] | None = None,
    ) -> dict[str, dict[str, Any]]:
        enabled_set = set(enabled_profile_ids)
        prev_set = set(previous_enabled_profile_ids)
        group_ids = {_get_group_id(g) for g in variable_groups} if variable_groups else set()

        if variable_groups:
            for group, prev_preset, active_preset in _resolve_group_transitions(
                variable_groups, enabled_set, prev_set
            ):
                await self._apply_group_transition(group, prev_preset, active_preset)

        legacy_profiles = [
            p
            for p in profiles
            if not (
                variable_groups
                and (parsed := _parse_group_profile_id(p["profile_id"], variable_groups)) is not None
                and parsed[0] in group_ids
            )
        ]
        to_disable, to_enable = _build_transition_plan(
            legacy_profiles, enabled_set, prev_set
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

    async def _apply_group_transition(
        self,
        group: VariableDeviceGroup,
        prev_preset: GroupPreset | None,
        active_preset: GroupPreset | None,
    ) -> None:
        group_id = _get_group_id(group)
        if active_preset is not None:
            # Turning ON or switching active presets: execute only active preset actions in order.
            for action_def in active_preset.get("actions", []):
                await self._execute_device_action(action_def, group_id)
        elif prev_preset is not None:
            # Turning OFF: execute presets[0] ("off") actions in order.
            presets = group.get("presets", [])
            if presets:
                for action_def in presets[0].get("actions", []):
                    await self._execute_device_action(action_def, group_id)

    async def _execute_device_action(
        self, action_def: DeviceAction, group_id: str
    ) -> None:
        action_name = str(action_def.get("action") or "").strip()
        target = action_def.get("target") or {}
        entity_id = str(target.get("entity_id") or "").strip()
        if "." not in action_name or not entity_id:
            _LOGGER.warning(
                "Invalid action definition %r for group %s; skipping.",
                action_def,
                group_id,
            )
            return

        state_obj = self._hass.states.get(entity_id)
        domain, service = action_name.split(".", 1)
        data = dict(action_def.get("data") or {})

        # Idempotency checks for common HA services when the current state is known.
        if state_obj is not None and state_obj.state not in ("unknown", "unavailable"):
            if service == "turn_on" and state_obj.state == "on":
                return
            if service == "turn_off" and state_obj.state == "off":
                return
            if service == "set_value" and "value" in data:
                try:
                    if float(state_obj.state) == float(data["value"]):
                        return
                except (TypeError, ValueError):
                    if str(state_obj.state) == str(data["value"]):
                        return
            if service == "select_option" and "option" in data:
                if state_obj.state == str(data["option"]):
                    return
            if service == "set_hvac_mode" and "hvac_mode" in data:
                if state_obj.state == str(data["hvac_mode"]):
                    return

        service_data: dict[str, Any] = {"entity_id": entity_id, **data}
        await self._call_service(domain, service, service_data, group_id)

    async def _set_switch_state(
        self, entity_id: str, turn_on: bool, group_id: str
    ) -> None:
        domain = entity_id.split(".", 1)[0]
        state_obj = self._get_state(entity_id)
        if state_obj is None:
            return
        desired = "on" if turn_on else "off"
        if state_obj.state == desired:
            return
        service = "turn_on" if turn_on else "turn_off"
        await self._call_service(domain, service, {"entity_id": entity_id}, group_id)

    async def _set_entity_value(
        self, entity_id: str, value: Any, group_id: str
    ) -> None:
        domain = entity_id.split(".", 1)[0]
        state_obj = self._get_state(entity_id)
        if state_obj is None:
            return

        if domain in ("switch", "input_boolean"):
            if isinstance(value, bool):
                desired = "on" if value else "off"
            else:
                desired = "on" if str(value).lower() in ("on", "true", "1") else "off"
            if state_obj.state == desired:
                return
            await self._call_service(
                domain,
                "turn_on" if desired == "on" else "turn_off",
                {"entity_id": entity_id},
                group_id,
            )
        elif domain in ("number", "input_number"):
            try:
                target = float(value)
            except (TypeError, ValueError):
                _LOGGER.warning(
                    "Invalid numeric value %r for %s (group %s); skipping.",
                    value,
                    entity_id,
                    group_id,
                )
                return
            try:
                current = float(state_obj.state)
            except (TypeError, ValueError):
                current = None
            if current is not None and current == target:
                return
            await self._call_service(
                domain,
                "set_value",
                {"entity_id": entity_id, "value": target},
                group_id,
            )
        elif domain in ("select", "input_select"):
            option = str(value)
            if state_obj.state == option:
                return
            await self._call_service(
                domain,
                "select_option",
                {"entity_id": entity_id, "option": option},
                group_id,
            )
        elif domain == "climate":
            target_mode = str(value)
            if state_obj.state == target_mode:
                return
            await self._call_service(
                "climate",
                "set_hvac_mode",
                {"entity_id": entity_id, "hvac_mode": target_mode},
                group_id,
            )
        elif domain in ("text", "input_text"):
            text_val = str(value)
            if state_obj.state == text_val:
                return
            await self._call_service(
                domain,
                "set_value",
                {"entity_id": entity_id, "value": text_val},
                group_id,
            )
        elif domain == "automation":
            await self._call_service(
                "automation",
                "trigger",
                {"entity_id": entity_id},
                group_id,
            )
        else:
            _LOGGER.warning(
                "Unsupported dynamic entity domain '%s' for %s (group %s); skipping.",
                domain,
                entity_id,
                group_id,
            )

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
