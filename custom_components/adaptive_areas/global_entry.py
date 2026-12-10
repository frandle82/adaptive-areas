"""Identification of the GlobalEntry, the only supported config entry."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_GLOBAL_ENTRY,
    DOMAIN,
    GLOBAL_ENTRY_UNIQUE_ID,
)


def is_global_entry(entry: ConfigEntry) -> bool:
    """Identify the GlobalEntry through its dedicated persisted marker."""
    return (
        entry.unique_id == GLOBAL_ENTRY_UNIQUE_ID
        or bool(entry.data.get(CONF_GLOBAL_ENTRY))
        or bool(entry.options.get(CONF_GLOBAL_ENTRY))
    )


def get_global_entries(hass: HomeAssistant) -> list[ConfigEntry]:
    """Return the GlobalEntries of this integration (exactly one is supported)."""
    return [
        entry
        for entry in hass.config_entries.async_entries(DOMAIN)
        if is_global_entry(entry)
    ]
