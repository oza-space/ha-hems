"""Config flow for Home Energy Management System integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class HemsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Home Energy Management System."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the entry; all settings are managed in the panel."""
        if user_input is None:
            return self.async_show_form(step_id="user")
        return self.async_create_entry(title="Home Energy Management System", data={})