"""Typed runtime data of an Adaptive Areas config entry.

These definitions describe what a loaded config entry owns at runtime. The data lives in
``ConfigEntry.runtime_data``; ``helpers/area.py`` exposes it through typed, read-only
accessors, which are the single read access for every other module. Only
``async_setup_entry`` assigns the runtime and only its rollback and unload clear it.

Process-wide state is not part of this type: the shared lamp priority, the reload and
occupancy carry, the logbook texts and the panel and websocket flags must survive an
unload and therefore stay in ``hass.data``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import CONF_ID, DOMAIN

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

    settled_options: Mapping[str, Any] | None = None
    """Options the setup wrote itself: that change must not reload the entry."""


type AdaptiveAreasConfigEntry = ConfigEntry[AdaptiveAreasRuntime]


def get_runtime(
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> AdaptiveAreasRuntime | None:
    """Return the runtime state of one config entry, or None when it has none.

    The result is a snapshot of the containers only: the ``areas`` dict and the
    ``tracked_listeners`` list are copies, so adding, removing or clearing entries does
    not change the stored runtime. The Area objects and listener callables inside are
    the same instances as in the stored runtime; changing an Area object is visible
    everywhere, which is intended. Reading has no side effect: nothing is created,
    registered or cleaned up. A runtime that is still being built (Areas known,
    listeners not yet registered) yields what exists. ``config_entry`` must be the live
    object of ``hass.config_entries``, because only it carries the ``runtime_data``.
    """
    stored = getattr(config_entry, "runtime_data", None)
    if stored is None:
        return None
    return _snapshot_of(stored)


def get_legacy_area(
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> AdaptiveArea | None:
    """Return the single Area of a legacy entry, or None."""
    runtime = get_runtime(hass, config_entry)
    return runtime.legacy_area if runtime is not None else None


def require_legacy_area(
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> AdaptiveArea:
    """Return the single Area of a loaded legacy entry or raise ``KeyError``.

    The options flow of a legacy entry needs its loaded Area. An entry that is not
    loaded raises ``KeyError`` with the entry ID, as the direct lookup did before.
    """
    area = get_legacy_area(hass, config_entry)
    if area is None:
        raise KeyError(config_entry.entry_id)
    return area


def get_runtime_area(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    area_config: dict[str, Any],
) -> AdaptiveArea | None:
    """Return the loaded Area object that belongs to one Area configuration, or None."""
    runtime = get_runtime(hass, config_entry)
    if runtime is None:
        return None
    if runtime.legacy_area is not None:
        return runtime.legacy_area
    area_id = area_config.get(CONF_ID)
    return runtime.areas.get(area_id) if isinstance(area_id, str) else None


def get_runtime_areas_for_entry(
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> list[AdaptiveArea]:
    """Return loaded Areas for an entry, including legacy single-Area entries."""
    runtime = get_runtime(hass, config_entry)
    return _areas_of(runtime) if runtime is not None else []


def iter_runtime_areas(hass: HomeAssistant) -> Iterator[AdaptiveArea]:
    """Yield every loaded Adaptive Area across legacy and container runtimes.

    Order: the entries in registry order, then the Areas of each entry. There is no state
    filter on purpose: an entry in ``SETUP_IN_PROGRESS`` (Meta Areas resolve their
    children while a setup is running) or ``FAILED_UNLOAD`` (its entities still run)
    stays visible, which ``async_loaded_entries`` would hide.
    """
    for entry in list(hass.config_entries.async_entries(DOMAIN)):
        stored = getattr(entry, "runtime_data", None)
        if stored is not None:
            yield from _areas_of(_snapshot_of(stored))


def iter_legacy_areas(hass: HomeAssistant) -> Iterator[AdaptiveArea]:
    """Yield the single Area of every legacy entry that has a runtime."""
    for entry in list(hass.config_entries.async_entries(DOMAIN)):
        stored = getattr(entry, "runtime_data", None)
        if stored is not None and stored.legacy_area is not None:
            yield stored.legacy_area


def clear_runtime(config_entry: AdaptiveAreasConfigEntry) -> None:
    """Remove the runtime of an entry; idempotent.

    This is what Home Assistant does itself after a successful unload (guarded by
    ``hasattr``), so a second removal by Home Assistant is harmless. Setup rollback and
    unload call it before ``SIGNAL_AREAS_CHANGED``, because the handlers of that signal
    must not see Areas that have just been unloaded.
    """
    if hasattr(config_entry, "runtime_data"):
        object.__delattr__(config_entry, "runtime_data")


def _snapshot_of(stored: AdaptiveAreasRuntime) -> AdaptiveAreasRuntime:
    return AdaptiveAreasRuntime(
        areas=dict(stored.areas),
        tracked_listeners=list(stored.tracked_listeners),
        legacy_area=stored.legacy_area,
    )


def _areas_of(runtime: AdaptiveAreasRuntime) -> list[AdaptiveArea]:
    """Container Areas win; a legacy entry has only its single Area."""
    if runtime.areas:
        return list(runtime.areas.values())
    if runtime.legacy_area is not None:
        return [runtime.legacy_area]
    return []
