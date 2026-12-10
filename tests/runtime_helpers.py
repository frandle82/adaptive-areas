"""Central helpers for the per-entry runtime state of Adaptive Areas in tests.

Tests read and prepare the runtime through these helpers instead of indexing
``entry.runtime_data`` themselves. The storage layout is therefore known in two places
only: the production accessors (``runtime_data.py``) and ``install_runtime`` and
``clear_runtimes`` below, which write fake runtimes. A runtime lives on a config entry
that Home Assistant knows, because the production iterator walks
``hass.config_entries``.

Helpers never create runtime data when reading and have no hidden side effects.
Tests that verify the storage layout or the accessors themselves
(``tests/test_runtime_accessors.py``) keep direct access on purpose.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import DOMAIN
from custom_components.adaptive_areas.runtime_data import (
    AdaptiveAreasRuntime,
    clear_runtime,
    get_runtime,
    iter_runtime_areas,
)


def runtime_area(hass: HomeAssistant, entry: ConfigEntry) -> Any:
    """Return the only Area of a loaded entry; ``KeyError`` unless there is exactly one."""
    areas = runtime_areas(hass, entry)
    if len(areas) != 1:
        raise KeyError(entry.entry_id)
    return areas[0]


def runtime_areas(hass: HomeAssistant, entry: ConfigEntry | None = None) -> list[Any]:
    """Return the loaded Areas of one entry, or of every entry when none is given."""
    if entry is None:
        return list(iter_runtime_areas(hass))
    runtime = get_runtime(hass, entry)
    if runtime is None:
        return []
    return list(runtime.areas.values())


def by_id(area: Any) -> dict[str, Any]:
    """Return the ``areas`` mapping of a runtime that holds this one Area."""
    return {area.id: area}


def areas_by_id(hass: HomeAssistant) -> dict[str, Any]:
    """Return every loaded runtime Area keyed by its stable Area id."""
    return {area.id: area for area in iter_runtime_areas(hass)}


def runtime_area_by_id(hass: HomeAssistant, area_id: Any) -> Any:
    """Return the loaded Area with this id; ``LookupError`` when none is loaded."""
    for area in iter_runtime_areas(hass):
        if area.id == area_id:
            return area
    raise LookupError(f"no loaded runtime Area with id {area_id!r}")


def has_runtime(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Return whether the entry currently has runtime data."""
    return get_runtime(hass, entry) is not None


def install_runtime(
    hass: HomeAssistant,
    entry: ConfigEntry | str,
    *,
    areas: dict[str, Any] | None = None,
    tracked_listeners: list[Callable[[], None]] | None = None,
) -> ConfigEntry:
    """Write a fake runtime to an entry and return that entry.

    ``areas`` are the loaded Areas of the GlobalEntry. A string is the entry id of an entry that is created and added to ``hass``
    when it does not exist yet (only the entries of ``hass`` are iterated). The entry is
    not set up; nothing else is created.
    """
    if isinstance(entry, str):
        existing = hass.config_entries.async_get_entry(entry)
        if existing is None:
            existing = MockConfigEntry(domain=DOMAIN, entry_id=entry, data={})
            existing.add_to_hass(hass)
        entry = existing
    entry.runtime_data = AdaptiveAreasRuntime(
        areas=dict(areas or {}),
        tracked_listeners=list(tracked_listeners or []),
    )
    return entry


def clear_runtimes(hass: HomeAssistant) -> None:
    """Remove every runtime so no Area is loaded (the empty state after a full unload)."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        clear_runtime(entry)


def mark_failed_unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Put the entry into ``FAILED_UNLOAD``; Home Assistant keeps its runtime then."""
    entry.mock_state(hass, ConfigEntryState.FAILED_UNLOAD)
