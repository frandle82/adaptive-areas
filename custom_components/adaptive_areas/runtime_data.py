"""Typed runtime data of an Adaptive Areas config entry.

These definitions describe what a loaded config entry owns at runtime. Today the data
still lives in ``hass.data[MODULE_DATA][entry_id]``; ``helpers/area.py`` exposes it
through typed, read-only accessors so that the storage can move to
``ConfigEntry.runtime_data`` later without touching every reader.

Process-wide state is not part of this type: the shared lamp priority, the reload and
occupancy carry, the logbook texts and the panel and websocket flags must survive an
unload and therefore stay in ``hass.data``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_ID,
    DATA_AREA_OBJECT,
    DATA_AREAS,
    DATA_TRACKED_LISTENERS,
    MODULE_DATA,
)

if TYPE_CHECKING:
    from custom_components.adaptive_areas.base.adaptive import AdaptiveArea


@dataclass
class AdaptiveAreasRuntime:
    """Per-entry runtime state of a loaded Adaptive Areas config entry."""

    areas: dict[str, AdaptiveArea] = field(default_factory=dict)
    """Loaded Areas of a GlobalEntry (or of a legacy entry), keyed by Area ID."""

    tracked_listeners: list[Callable[[], None]] = field(default_factory=list)
    """Listeners and timer cancellations that unload must release."""

    legacy_area: AdaptiveArea | None = None
    """The single Area of a legacy entry that has no ``areas`` configuration."""


type AdaptiveAreasConfigEntry = ConfigEntry[AdaptiveAreasRuntime]


def get_runtime(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> AdaptiveAreasRuntime | None:
    """Return the runtime state of one config entry, or None when it has none.

    The result is a snapshot of the containers only: the ``areas`` dict and the
    ``tracked_listeners`` list are copies, so adding, removing or clearing entries does
    not change the stored runtime. The Area objects and listener callables inside are
    the same instances as in the stored runtime; changing an Area object is visible
    everywhere, which is intended. Reading has no side effect: nothing is created,
    registered or cleaned up (``MODULE_DATA`` is not created either). A runtime that is
    still being built (Areas known, listeners not yet registered) yields what exists.
    """
    stored = hass.data.get(MODULE_DATA, {}).get(config_entry.entry_id)
    if stored is None:
        return None
    return _runtime_of(stored)


def get_legacy_area(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> AdaptiveArea | None:
    """Return the single Area of a legacy entry, or None."""
    runtime = get_runtime(hass, config_entry)
    return runtime.legacy_area if runtime is not None else None


def require_legacy_area(hass: HomeAssistant, config_entry: ConfigEntry) -> AdaptiveArea:
    """Return the single Area of a loaded legacy entry or raise ``KeyError``.

    The options flow of a legacy entry needs its loaded Area. An entry that is not
    loaded raises ``KeyError`` with the entry ID, as the direct lookup did before.
    """
    area = get_legacy_area(hass, config_entry)
    if area is None:
        raise KeyError(config_entry.entry_id)
    return area


def get_runtime_area(
    hass: HomeAssistant, config_entry: ConfigEntry, area_config: dict
) -> AdaptiveArea | None:
    """Return the loaded Area object that belongs to one Area configuration, or None."""
    runtime = get_runtime(hass, config_entry)
    if runtime is None:
        return None
    if runtime.legacy_area is not None:
        return runtime.legacy_area
    return runtime.areas.get(area_config.get(CONF_ID))


def get_runtime_areas_for_entry(
    hass: HomeAssistant, config_entry: ConfigEntry
) -> list[AdaptiveArea]:
    """Return loaded Areas for an entry, including legacy single-Area entries."""
    runtime = get_runtime(hass, config_entry)
    return _areas_of(runtime) if runtime is not None else []


def iter_runtime_areas(hass: HomeAssistant):
    """Yield every loaded Adaptive Area across legacy and container runtimes."""
    for entry_id in list(hass.data.get(MODULE_DATA, {})):
        stored = hass.data[MODULE_DATA].get(entry_id)
        if stored is None:
            continue
        yield from _areas_of(_runtime_of(stored))


def iter_legacy_areas(hass: HomeAssistant):
    """Yield the single Area of every loaded legacy entry."""
    for stored in list(hass.data.get(MODULE_DATA, {}).values()):
        if (area := stored.get(DATA_AREA_OBJECT)) is not None:
            yield area


def _runtime_of(stored: dict[str, Any]) -> AdaptiveAreasRuntime:
    return AdaptiveAreasRuntime(
        areas=dict(stored.get(DATA_AREAS) or {}),
        tracked_listeners=list(stored.get(DATA_TRACKED_LISTENERS) or []),
        legacy_area=stored.get(DATA_AREA_OBJECT),
    )


def _areas_of(runtime: AdaptiveAreasRuntime) -> list[AdaptiveArea]:
    """Container Areas win; a legacy entry has only its single Area."""
    if runtime.areas:
        return list(runtime.areas.values())
    if runtime.legacy_area is not None:
        return [runtime.legacy_area]
    return []
