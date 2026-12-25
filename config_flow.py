"""Config flow for Sol Assistant 2 integration."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult

from .const import DOMAIN


class SolAssistant2ConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Sol Assistant 2."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the entry; all settings are managed in the panel."""
        return self.async_create_entry(title="Sol Assistant 2", data={})