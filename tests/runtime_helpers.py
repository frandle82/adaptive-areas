"""Central helpers for the per-entry runtime state of Adaptive Areas in tests.

Tests read and prepare the runtime through these helpers instead of indexing
``hass.data[MODULE_DATA]`` themselves. The storage layout is therefore known in two
places only: the production accessors (``runtime_data.py``) and ``install_runtime`` and
``clear_runtimes`` below, which write fake runtimes. When the runtime moves to
``ConfigEntry.runtime_data`` only those writers change.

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

from custom_components.adaptive_areas.const import (
    DATA_AREA_OBJECT,
    DATA_AREAS,
    DATA_TRACKED_LISTENERS,
    MODULE_DATA,
)
from custom_components.adaptive_areas.runtime_data import (
    get_runtime,
    iter_runtime_areas,
    require_legacy_area,
)


def runtime_area(hass: HomeAssistant, entry: ConfigEntry) -> Any:
    """Return the Area of a loaded legacy entry; ``KeyError`` when it is not loaded."""
    return require_legacy_area(hass, entry)


def runtime_areas(hass: HomeAssistant, entry: ConfigEntry | None = None) -> list[Any]:
    """Return the loaded Areas of one entry, or of every entry when none is given."""
    if entry is None:
        return list(iter_runtime_areas(hass))
    runtime = get_runtime(hass, entry)
    if runtime is None:
        return []
    return list(runtime.areas.values()) or (
        [runtime.legacy_area] if runtime.legacy_area is not None else []
    )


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
    legacy_area: Any = None,
    areas: dict[str, Any] | None = None,
    tracked_listeners: list[Callable[[], None]] | None = None,
    in_progress: bool = False,
) -> str:
    """Write a fake runtime for an entry (or a plain key) and return the key.

    ``legacy_area`` is the single Area of a legacy entry, ``areas`` the Areas of a
    container. ``in_progress=True`` reproduces the early map a setup writes before the
    listeners exist (Areas only, no listener list). Nothing else is created.
    """
    key = entry if isinstance(entry, str) else entry.entry_id
    runtime: dict[str, Any] = {}
    if areas is not None:
        runtime[DATA_AREAS] = dict(areas)
    if legacy_area is not None:
        runtime[DATA_AREA_OBJECT] = legacy_area
    if not in_progress:
        runtime[DATA_TRACKED_LISTENERS] = list(tracked_listeners or [])
    hass.data.setdefault(MODULE_DATA, {})[key] = runtime
    return key


def clear_runtimes(hass: HomeAssistant) -> None:
    """Remove every runtime so no Area is loaded (the empty state after a full unload)."""
    hass.data[MODULE_DATA] = {}


def mark_failed_unload(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Put the entry into ``FAILED_UNLOAD``; Home Assistant keeps its runtime then."""
    entry.mock_state(hass, ConfigEntryState.FAILED_UNLOAD)
