"""Constants for integration."""

DOMAIN = "sol_assistant_2"

# Updates follow source sensor changes; a short delay groups simultaneous ones.
UPDATE_COOLDOWN_SECONDS = 10
# Recalculate when sensors are quiet, so overrides and timers still expire.
FALLBACK_UPDATE_SECONDS = 30

STATUS_UPDATE_EVENT = f"{DOMAIN}_status_updated"
PANEL_URL_PATH = DOMAIN
PANEL_WEB_COMPONENT = "sol-assistant-2-panel"
PANEL_STATIC_URL = f"/{DOMAIN}_static"

INTEGRATION_CONFIG_FILENAME = "hems_integration_config.yaml"
INTEGRATION_CONFIG_VERSION = 1
