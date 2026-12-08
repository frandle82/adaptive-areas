"""Tell a first energy count from a lost one.

`adaptive_areas.energy_index` names every Store key that has held an energy total. It
is its own file, so losing a data file does not lose the knowledge that it existed.
Data is only ever started at 0 when nothing shows that there was a total before.
"""

import asyncio
from enum import StrEnum
import logging
import math
from typing import Any

from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from custom_components.adaptive_areas.const import DOMAIN

_LOGGER = logging.getLogger(__name__)

ENERGY_STORAGE_KEY = "energy_aggregate"
ENERGY_STORAGE_VERSION = 1
CYCLE_STARTED = "cycle_started"
_INDEX_KEY = f"{DOMAIN}.energy_index"
_LOCK: HassKey[asyncio.Lock] = HassKey(f"{DOMAIN}_energy_index_lock")


class EnergyData(StrEnum):
    """What is known about the stored total of one generation."""

    VALID = "valid"
    FIRST = "first"
    MISSING = "missing"
    DAMAGED = "damaged"
    UNCLEAR = "unclear"


def is_valid(stored: Any) -> bool:
    """Return whether stored data holds a usable total."""
    if not isinstance(stored, dict) or isinstance(stored.get("total"), bool):
        return False
    try:
        total = float(stored["total"])
    except KeyError, TypeError, ValueError:
        return False
    return math.isfinite(total) and total >= 0


def was_registered(hass: HomeAssistant, unique_id: str) -> bool:
    """Return whether the sensor is or was in the entity registry.

    Ask before the entity is added. This is no proof that a total was ever stored.
    """
    registry = er.async_get(hass)
    return (
        registry.async_get_entity_id(SENSOR_DOMAIN, DOMAIN, unique_id) is not None
        or (SENSOR_DOMAIN, DOMAIN, unique_id) in registry.deleted_entities
    )


def _was_corrupt(hass: HomeAssistant, key: str) -> bool:
    """Return whether Home Assistant set a corrupt file of this key aside."""
    prefix = f"storage_corruption_{key}_"
    return any(
        domain == "homeassistant" and issue_id.startswith(prefix)
        for domain, issue_id in ir.async_get(hass).issues
    )


def _index_store(hass: HomeAssistant) -> Store[dict[str, Any]]:
    return Store(hass, 1, _INDEX_KEY, atomic_writes=True)


async def async_write(
    hass: HomeAssistant, store: Store[Any], data: dict[str, Any]
) -> bool:
    """Write and read back. Home Assistant only logs a failed write."""
    await store.async_save(data)
    reader: Store[Any] = Store(hass, store.version, store.key)
    try:
        return bool(await reader.async_load() == data)
    except HomeAssistantError, NotImplementedError:
        return False


async def _async_index(hass: HomeAssistant) -> dict[str, Any] | None:
    """Return the index, or None if it cannot be read."""
    try:
        index = await _index_store(hass).async_load()
    except HomeAssistantError, NotImplementedError:
        return None
    if index is None:
        return {}
    return index if isinstance(index, dict) else None


async def async_mark(hass: HomeAssistant, key: str) -> None:
    """Remember that this key holds a total. Call only for data known to be stored."""
    async with hass.data.setdefault(_LOCK, asyncio.Lock()):
        index = await _async_index(hass)
        if index is None:
            # Left as it is: writing would drop what it knows about other keys.
            _LOGGER.error("%s cannot be read; %s is not recorded", _INDEX_KEY, key)
            return
        if key not in index:
            await _index_store(hass).async_save(
                {**index, key: dt_util.utcnow().isoformat()}
            )


async def async_assess(
    hass: HomeAssistant,
    store: Store[dict[str, Any]],
    *,
    own_storage: bool,
    registered_before: bool,
) -> tuple[EnergyData, dict[str, Any] | None]:
    """Read the data of one generation and classify it. Nothing is written."""
    try:
        stored = await store.async_load()
    except HomeAssistantError, NotImplementedError:
        return EnergyData.DAMAGED, None
    if stored is not None:
        if is_valid(stored):
            return EnergyData.VALID, stored
        return EnergyData.DAMAGED, None
    if _was_corrupt(hass, store.key):
        return EnergyData.DAMAGED, None
    index = await _async_index(hass)
    if index is None:
        return EnergyData.UNCLEAR, None
    if store.key in index:
        return EnergyData.MISSING, None
    if _was_corrupt(hass, _INDEX_KEY):
        # What the index knew is gone: nothing proves that this is a first count.
        return EnergyData.UNCLEAR, None
    # A generation with storage of its own marks its first write; the registry entry
    # of its entity ID may be a predecessor's.
    if registered_before and not own_storage:
        return EnergyData.UNCLEAR, None
    return EnergyData.FIRST, None
