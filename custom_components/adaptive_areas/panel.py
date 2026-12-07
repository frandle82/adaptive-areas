"""Sidebar registration for the read-only Adaptive Areas dashboard."""

from pathlib import Path

from homeassistant.components import panel_custom
from homeassistant.components.frontend import async_panel_exists, async_remove_panel
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.core import HomeAssistant, callback
from homeassistant.loader import async_get_integration

from custom_components.adaptive_areas.const import DOMAIN
from custom_components.adaptive_areas.websocket import async_register_websocket_commands

_PANEL_PATH = "adaptive-areas"
_STATIC_PATH = "/adaptive_areas_panel"
_PANEL_PENDING = f"{DOMAIN}_panel_registration_pending"
# The HTTP server cannot drop a route, so it outlives the panel until a restart.
_STATIC_REGISTERED = f"{DOMAIN}_panel_static_registered"


async def async_setup_panel(hass: HomeAssistant) -> None:
    """Register static assets, WebSocket commands, and the admin-only panel once."""
    async_register_websocket_commands(hass)
    # Frontend is part of normal HA, but is intentionally absent in backend-only tests.
    if "frontend" not in hass.config.components:
        return
    if async_panel_exists(hass, _PANEL_PATH) or hass.data.get(_PANEL_PENDING):
        return
    # Several entries (for example the single-Area entries of 1.6.x before the migration)
    # start concurrently. Claim the registration before the first await, so a second
    # setup does not register the same panel and fail with "Overwriting panel".
    hass.data[_PANEL_PENDING] = True
    try:
        integration = await async_get_integration(hass, DOMAIN)
        if not hass.data.get(_STATIC_REGISTERED):
            asset_path = Path(__file__).parent / "frontend"
            await hass.http.async_register_static_paths(
                [StaticPathConfig(_STATIC_PATH, str(asset_path), cache_headers=False)]
            )
            hass.data[_STATIC_REGISTERED] = True
        await panel_custom.async_register_panel(
            hass=hass,
            frontend_url_path=_PANEL_PATH,
            webcomponent_name="adaptive-areas-panel",
            sidebar_title="Adaptive Areas",
            sidebar_icon="mdi:floor-plan",
            module_url=f"{_STATIC_PATH}/adaptive-areas-loader.js?v={integration.version}",
            require_admin=False,
        )
    finally:
        hass.data.pop(_PANEL_PENDING, None)


@callback
def async_remove_unused_panel(hass: HomeAssistant) -> None:
    """Remove the panel once no entry of the integration is left to show.

    Unload and reload keep the panel: only removing an entry calls this. WebSocket
    commands cannot be unregistered; without an entry they answer with an error.
    """
    if hass.config_entries.async_entries(
        DOMAIN, include_ignore=False, include_disabled=False
    ):
        return
    async_remove_panel(hass, _PANEL_PATH, warn_if_unknown=False)
