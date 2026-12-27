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

        Returns a snapshot mapping profile_id -> applied state dict.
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
                "applied": True,
            }
            for profile in profiles
        }
        return self.states


def action_matches_state(hass: Any, action_def: DeviceAction) -> bool | None:
    """Return True if HA entity state already matches the action, False if different, or None if unknown."""
    action_name = str(action_def.get("action") or "").strip()
    target = action_def.get("target") or {}
    entity_id = str(target.get("entity_id") or "").strip()
    if "." not in action_name or not entity_id:
        return None

    state_obj = hass.states.get(entity_id)
    if state_obj is None or state_obj.state in ("unknown", "unavailable"):
        return None

    domain, service = action_name.split(".", 1)
    data = dict(action_def.get("data") or {})

    if service == "turn_on":
        if domain == "climate":
            return state_obj.state != "off"
        return state_obj.state == "on"
    if service == "turn_off":
        return state_obj.state == "off"
    if service == "set_value" and "value" in data:
        try:
            return float(state_obj.state) == float(data["value"])
        except (TypeError, ValueError):
            return str(state_obj.state) == str(data["value"])
    if service == "select_option" and "option" in data:
        return state_obj.state == str(data["option"])
    if service == "set_hvac_mode" and "hvac_mode" in data:
        return state_obj.state == str(data["hvac_mode"])
    return None


def reconcile_group_states(
    hass: Any,
    profiles: list[DeviceProfile],
    variable_groups: list[VariableDeviceGroup],
    *,
    group_ids: set[str] | None = None,
) -> tuple[list[str], set[str]]:
    """Infer active profile IDs and identify groups still waiting on unavailable entities.

    Returns (reconciled_profile_ids, pending_group_ids). Groups whose presets
    contain an action targeting an unavailable/unknown entity remain in
    pending_group_ids so they can be retried once Home Assistant finishes loading.
    """
    if not profiles or not variable_groups:
        return [], set()

    profiles_by_group_and_preset: dict[tuple[str, str], str] = {}
    for profile in profiles:
        pid = profile["profile_id"]
        parsed = parse_group_profile_id(pid, variable_groups)
        if parsed is not None:
            profiles_by_group_and_preset[parsed] = pid

    reconciled: list[str] = []
    pending_groups: set[str] = set()
    for group in variable_groups:
        group_id = get_group_id(group)
        if not group_id:
            continue
        if group_ids is not None and group_id not in group_ids:
            continue
        presets = group.get("presets") or []
        matches: list[tuple[int, str]] = []
        has_unknown_state = False
        for preset in presets[1:]:
            preset_name = preset.get("name")
            pid = profiles_by_group_and_preset.get((group_id, str(preset_name)))
            if pid is None:
                continue
            actions = preset.get("actions") or []
            if not actions:
                continue
            results = [action_matches_state(hass, action_def) for action_def in actions]
            if any(result is None for result in results):
                has_unknown_state = True
            if all(result is True for result in results):
                matches.append((len(actions), pid))

        if not matches:
            if has_unknown_state:
                pending_groups.add(group_id)
            continue
        matches.sort(key=lambda item: item[0], reverse=True)
        best_count = matches[0][0]
        top_matches = [pid for count, pid in matches if count == best_count]
        if len(top_matches) == 1:
            reconciled.append(top_matches[0])
        else:
            _LOGGER.warning(
                "Ambiguous startup state for group %s; matching presets %s. Skipping auto-reconciliation.",
                group_id,
                ", ".join(top_matches),
            )

    return reconciled, pending_groups


def reconcile_enabled_profile_ids(
    hass: Any,
    profiles: list[DeviceProfile],
    variable_groups: list[VariableDeviceGroup],
) -> list[str]:
    """Infer currently active profile IDs from live Home Assistant entity states."""
    reconciled, _pending = reconcile_group_states(hass, profiles, variable_groups)
    return reconciled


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
        group_errors: dict[str, str] = {}

        if variable_groups:
            for group, prev_preset, active_preset in _resolve_group_transitions(
                variable_groups, enabled_set, prev_set
            ):
                errors = await self._apply_group_transition(
                    group, prev_preset, active_preset
                )
                if errors:
                    group_errors[get_group_id(group)] = "; ".join(errors)

        result: dict[str, dict[str, Any]] = {}
        for profile in profiles:
            pid = profile["profile_id"]
            gid = profile.get("device_group_id")
            if not gid and variable_groups:
                parsed = parse_group_profile_id(pid, variable_groups)
                if parsed is not None:
                    gid = parsed[0]
            state: dict[str, Any] = {
                "enabled": pid in enabled_set,
                "simulated": False,
                "applied": True,
            }
            if gid and gid in group_errors and (pid in enabled_set or pid in prev_set):
                state["applied"] = False
                state["error"] = group_errors[gid]
            result[pid] = state
        return result

    async def _apply_group_transition(
        self,
        group: VariableDeviceGroup,
        prev_preset: GroupPreset | None,
        active_preset: GroupPreset | None,
    ) -> list[str]:
        group_id = get_group_id(group)
        errors: list[str] = []
        if active_preset is not None:
            # Turning ON or switching active presets: execute only active preset actions in order.
            for action_def in active_preset.get("actions", []):
                err = await self._execute_device_action(action_def, group_id)
                if err is not None:
                    errors.append(err)
        elif prev_preset is not None:
            # Turning OFF: execute presets[0] ("off") actions in order.
            presets = group.get("presets", [])
            if presets:
                for action_def in presets[0].get("actions", []):
                    err = await self._execute_device_action(action_def, group_id)
                    if err is not None:
                        errors.append(err)
        return errors

    async def _execute_device_action(
        self, action_def: DeviceAction, group_id: str
    ) -> str | None:
        action_name = str(action_def.get("action") or "").strip()
        target = action_def.get("target") or {}
        entity_id = str(target.get("entity_id") or "").strip()
        if "." not in action_name or not entity_id:
            _LOGGER.warning(
                "Invalid action definition %r for group %s; skipping.",
                action_def,
                group_id,
            )
            return None

        # Idempotency checks for common HA services when the current state is known.
        if action_matches_state(self._hass, action_def) is True:
            return None

        domain, service = action_name.split(".", 1)
        data = dict(action_def.get("data") or {})
        service_data: dict[str, Any] = {"entity_id": entity_id, **data}
        return await self._call_service(domain, service, service_data, group_id)

    async def _call_service(
        self, domain: str, service: str, data: Mapping[str, Any], profile_id: str
    ) -> str | None:
        try:
            await self._hass.services.async_call(
                domain, service, dict(data), blocking=False
            )
        except Exception as exc:  # noqa: BLE001 - isolate failures per profile
            _LOGGER.exception(
                "Failed to call %s.%s for profile %s (%s)",
                domain,
                service,
                profile_id,
                data.get("entity_id"),
            )
            return str(exc) or f"{domain}.{service} failed for {data.get('entity_id')}"
        return None
