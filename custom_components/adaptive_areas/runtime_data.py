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

from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import CONF_ID, DOMAIN

if TYPE_CHECKING:
    from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
    from custom_components.adaptive_areas.switch.group_control import (
        SwitchGroupCoordinator,
    )


@dataclass
class AdaptiveAreasRuntime:
    """Per-entry runtime state of a loaded Adaptive Areas config entry."""

    areas: dict[str, AdaptiveArea] = field(default_factory=dict)
    """Loaded Areas of the GlobalEntry, keyed by Area ID."""

    tracked_listeners: list[Callable[[], None]] = field(default_factory=list)
    """Listeners and timer cancellations that unload must release."""

    switch_coordinator: SwitchGroupCoordinator | None = None
    """The one decision point of every switch group of the entry; created with the first group."""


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


def get_runtime_area(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    area_config: dict[str, Any],
) -> AdaptiveArea | None:
    """Return the loaded Area object that belongs to one Area configuration, or None."""
    runtime = get_runtime(hass, config_entry)
    if runtime is None:
        return None
    area_id = area_config.get(CONF_ID)
    return runtime.areas.get(area_id) if isinstance(area_id, str) else None


def get_runtime_areas_for_entry(
    hass: HomeAssistant, config_entry: AdaptiveAreasConfigEntry
) -> list[AdaptiveArea]:
    """Return the loaded Areas of an entry."""
    runtime = get_runtime(hass, config_entry)
    return _areas_of(runtime) if runtime is not None else []


def iter_runtime_areas(hass: HomeAssistant) -> Iterator[AdaptiveArea]:
    """Yield every loaded Adaptive Area.

    Order: the entries in registry order, then the Areas of each entry. There is no state
    filter on purpose: an entry in ``SETUP_IN_PROGRESS`` (Meta Areas resolve their
    children while a setup is running) or ``FAILED_UNLOAD`` (its entities still run)
    stays visible, which ``async_loaded_entries`` would hide.
    """
    for entry in list(hass.config_entries.async_entries(DOMAIN)):
        stored = getattr(entry, "runtime_data", None)
        if stored is not None:
            yield from _areas_of(_snapshot_of(stored))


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
    )


def _areas_of(runtime: AdaptiveAreasRuntime) -> list[AdaptiveArea]:
    return list(runtime.areas.values())
