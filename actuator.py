"""Home Assistant actuator adapter layer for Home Energy Management System."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
import logging
from typing import Any

from .device_config import (
    DeviceAction,
    DeviceProfile,
    GroupPreset,
    VariableDeviceGroup,
    get_group_id,
    parse_group_profile_id,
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
        """Apply desired enabled/disabled states for all configured groups.

        Returns a snapshot mapping profile_id / group_id -> applied state dict.
        """


def _resolve_group_transitions(
    variable_groups: list[VariableDeviceGroup],
    enabled_profile_ids: set[str],
    previous_enabled_profile_ids: set[str],
) -> list[tuple[VariableDeviceGroup, GroupPreset | None, GroupPreset | None]]:
    """For each group, return (group, previous_preset, active_preset)."""
    groups_by_id = {get_group_id(g): g for g in variable_groups}
    active_by_group: dict[str, GroupPreset] = {}
    prev_by_group: dict[str, GroupPreset] = {}

    for pid in previous_enabled_profile_ids:
        parsed = parse_group_profile_id(pid, variable_groups)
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
        parsed = parse_group_profile_id(pid, variable_groups)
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
        gid = get_group_id(group)
        prev_preset = prev_by_group.get(gid)
        active_preset = active_by_group.get(gid)
        if prev_preset is not None or active_preset is not None:
            transitions.append((group, prev_preset, active_preset))
    return transitions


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

        transitions = (
            _resolve_group_transitions(variable_groups, enabled_set, prev_set)
            if variable_groups
            else []
        )
        for group, prev_preset, active_preset in transitions:
            gid = get_group_id(group)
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

        self.states = {
            profile["profile_id"]: {
                "enabled": profile["profile_id"] in enabled_set,
                "simulated": True,
            }
            for profile in profiles
        }
        for group, _prev_preset, active_preset in transitions:
            gid = get_group_id(group)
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

        if variable_groups:
            for group, prev_preset, active_preset in _resolve_group_transitions(
                variable_groups, enabled_set, prev_set
            ):
                await self._apply_group_transition(group, prev_preset, active_preset)

        return {
            profile["profile_id"]: {
                "enabled": profile["profile_id"] in enabled_set,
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
        group_id = get_group_id(group)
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
