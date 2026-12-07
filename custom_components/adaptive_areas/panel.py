"""Sidebar registration for the read-only Adaptive Areas dashboard."""

from pathlib import Path

from homeassistant.components import panel_custom
from homeassistant.components.frontend import async_panel_exists, async_remove_panel
from homeassistant.components.http.server import StaticPathConfig
from homeassistant.config_entries import (
    SIGNAL_CONFIG_ENTRY_CHANGED,
    ConfigEntry,
    ConfigEntryChange,
    ConfigEntryState,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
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


def _has_active_entry(hass: HomeAssistant) -> bool:
    """Return True while an enabled entry is loaded, loading or failed."""
    return any(
        entry.state is not ConfigEntryState.NOT_LOADED
        for entry in hass.config_entries.async_entries(
            DOMAIN, include_ignore=False, include_disabled=False
        )
    )


async def _async_remove_panel_when_settled(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Remove the panel if the change did not just belong to a reload.

    A reload holds the setup lock from its unload to the end of its setup.
    """
    async with entry.setup_lock:
        pass
    if not _has_active_entry(hass):
        async_remove_panel(hass, _PANEL_PATH, warn_if_unknown=False)


@callback
def async_track_panel_entries(hass: HomeAssistant) -> None:
    """Remove the panel whenever no entry of the integration is active any more.

    This covers removing, disabling and unloading the last entry; a setup registers
    the panel again. A failed unload keeps it. WebSocket commands cannot be
    unregistered; without a loaded entry they answer with an error or empty data.
    """

    @callback
    def _entry_changed(_change: ConfigEntryChange, entry: ConfigEntry) -> None:
        if entry.domain == DOMAIN and not _has_active_entry(hass):
            hass.async_create_task(
                _async_remove_panel_when_settled(hass, entry),
                "adaptive_areas remove unused panel",
            )

    async_dispatcher_connect(hass, SIGNAL_CONFIG_ENTRY_CHANGED, _entry_changed)
