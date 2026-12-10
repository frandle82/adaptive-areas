"""Services for the Adaptive Areas Cleaning Tracker."""

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import ATTR_AREA_ID
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ServiceValidationError
import homeassistant.helpers.config_validation as cv

from custom_components.adaptive_areas.const import (
    ATTR_SCORE,
    CONF_AREAS,
    DOMAIN,
    SERVICE_MARK_CLEANED,
    SERVICE_RESET,
    SERVICE_SET_SCORE,
)
from custom_components.adaptive_areas.global_entry import get_global_entries
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas

AREA_SERVICE_SCHEMA = vol.Schema(
    {
        vol.Required(ATTR_AREA_ID): vol.All(
            cv.ensure_list,
            [cv.string],
            vol.Length(min=1),
        )
    }
)
SET_SCORE_SERVICE_SCHEMA = AREA_SERVICE_SCHEMA.extend(
    {
        vol.Required(ATTR_SCORE): vol.All(
            vol.Coerce(float),
            vol.Range(min=0, max=100),
        )
    }
)


def _entry_not_loaded(hass: HomeAssistant, area_id: str) -> bool:
    """Return whether the GlobalEntry that configures the Area is not loaded."""
    return any(
        entry.state is not ConfigEntryState.LOADED
        for entry in get_global_entries(hass)
        if area_id in _configured_area_ids(entry)
    )


def _configured_area_ids(entry: ConfigEntry) -> Mapping[str, Any]:
    """Return the Areas that the GlobalEntry stores."""
    areas = entry.options.get(CONF_AREAS)
    return areas if isinstance(areas, Mapping) else {}


def _trackers_for_call(hass: HomeAssistant, call: ServiceCall) -> list[Any]:
    """Resolve all requested Area trackers before mutating any of them."""
    requested_ids = list(dict.fromkeys(call.data[ATTR_AREA_ID]))
    trackers_by_area = {
        area.id: area.room_usage
        for area in iter_runtime_areas(hass)
        if area.room_usage is not None
    }
    missing = [area_id for area_id in requested_ids if area_id not in trackers_by_area]
    if missing:
        not_loaded = [
            area_id for area_id in missing if _entry_not_loaded(hass, area_id)
        ]
        raise ServiceValidationError(
            translation_domain=DOMAIN,
            translation_key=(
                "area_not_loaded" if not_loaded else "cleaning_tracker_unavailable"
            ),
            translation_placeholders={"areas": ", ".join(not_loaded or missing)},
        )
    return [trackers_by_area[area_id] for area_id in requested_ids]


async def _async_apply(
    hass: HomeAssistant,
    call: ServiceCall,
    operation: Callable[[Any], Awaitable[None]],
) -> None:
    """Apply an operation to all validated target Areas."""
    trackers = _trackers_for_call(hass, call)
    for tracker in trackers:
        await operation(tracker)


def async_setup_services(hass: HomeAssistant) -> None:
    """Register Cleaning Tracker services once, from the integration's async_setup."""
    if hass.services.has_service(DOMAIN, SERVICE_MARK_CLEANED):
        return

    async def async_mark_cleaned(call: ServiceCall) -> None:
        await _async_apply(hass, call, lambda tracker: tracker.async_mark_cleaned())

    async def async_reset(call: ServiceCall) -> None:
        await _async_apply(hass, call, lambda tracker: tracker.async_reset())

    async def async_set_score(call: ServiceCall) -> None:
        score = call.data[ATTR_SCORE]
        await _async_apply(
            hass,
            call,
            lambda tracker: tracker.async_set_score(score),
        )

    hass.services.async_register(
        DOMAIN,
        SERVICE_MARK_CLEANED,
        async_mark_cleaned,
        schema=AREA_SERVICE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_RESET,
        async_reset,
        schema=AREA_SERVICE_SCHEMA,
    )
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_SCORE,
        async_set_score,
        schema=SET_SCORE_SERVICE_SCHEMA,
    )
