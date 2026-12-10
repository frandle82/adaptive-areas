"""Config flow of Adaptive Areas.

There is exactly one config entry, the GlobalEntry. It holds every Area and is configured
in the Adaptive Areas panel, so the flow has a single step and no options flow.
"""

from typing import Any

from homeassistant import config_entries
from homeassistant.config_entries import ConfigFlowResult

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
    GLOBAL_ENTRY_UNIQUE_ID,
    AdaptiveConfigEntryVersion,
)


class ConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):
    """Create the GlobalEntry."""

    VERSION = AdaptiveConfigEntryVersion.MAJOR
    MINOR_VERSION = AdaptiveConfigEntryVersion.MINOR

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Create the GlobalEntry, unless an entry of any format already exists.

        An entry of an earlier format is neither converted nor replaced: it must be
        removed deliberately before a new installation.
        """
        if self.hass.config_entries.async_entries(DOMAIN):
            return self.async_abort(reason="already_configured")
        await self.async_set_unique_id(GLOBAL_ENTRY_UNIQUE_ID)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Adaptive Areas",
            data={CONF_GLOBAL_ENTRY: True},
            options={CONF_GLOBAL_OPTIONS: {}, CONF_AREAS: {}},
        )
