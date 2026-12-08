"""Verified copies of the data of one Area generation.

A copy lives in its own Store, `adaptive_areas.archive.<archive_id>.<kind>`, and is
listed in `adaptive_areas.archive_index` only after it has been read back and compared.
Nothing here changes or removes an original, and nothing reads a copy as Area data.
Copies are in the same `.storage` folder as the originals: they do not replace a Home
Assistant backup.
"""

import asyncio
from collections.abc import Mapping
import hashlib
import json
import logging
from typing import Any
from uuid import uuid4

from homeassistant.core import CoreState, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from custom_components.adaptive_areas.const import DOMAIN
from custom_components.adaptive_areas.helpers.energy_data import async_write
from custom_components.adaptive_areas.helpers.lifecycle import (
    LIFECYCLE_ID,
    storage_key,
)

_LOGGER = logging.getLogger(__name__)

_VERSION = 1
_INDEX_KEY = f"{DOMAIN}.archive_index"
_LOCK: HassKey[asyncio.Lock] = HassKey(f"{DOMAIN}_archive_lock")
# The Store keys of the two trackers, without the Area part.
SOURCES = {"energy": "energy_aggregate", "cleaning": f"{DOMAIN}.cleaning_tracker"}


def checksum(data: Any) -> str:
    """Return the SHA-256 of the canonical JSON form."""
    canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _new_archive_id() -> str:
    return uuid4().hex


async def _id_in_use(hass: HomeAssistant, archive_id: str) -> bool:
    """Return whether any kind of this id was written before."""
    for kind in SOURCES:
        if await _store(hass, f"{DOMAIN}.archive.{archive_id}.{kind}").async_load():
            return True
    return False


def _store(hass: HomeAssistant, key: str) -> Store[dict[str, Any]]:
    return Store(hass, _VERSION, key, atomic_writes=True)


async def _write_verified(
    hass: HomeAssistant, key: str, payload: dict[str, Any]
) -> bool:
    """Write a new Store and confirm it by reading it again."""
    await _store(hass, key).async_save(payload)
    # A failed write is only logged by Home Assistant, so read with a new instance.
    written = await _store(hass, key).async_load()
    return (
        written is not None
        and written.get("sha256") == payload["sha256"]
        and checksum(written.get("data")) == payload["sha256"]
    )


async def async_copy_generation(
    hass: HomeAssistant, area_id: str, record: Mapping[str, Any]
) -> str | None:
    """Copy the data of one generation and return the archive id.

    Returns None when there is nothing to copy or when a copy could not be verified.
    The trackers of the generation must have written their pending data.
    """
    lifecycle_id = record.get(LIFECYCLE_ID)
    if not lifecycle_id or hass.state is CoreState.stopping:
        # While stopping, Home Assistant defers writes: nothing could be verified.
        return None
    lock = hass.data.setdefault(_LOCK, asyncio.Lock())
    async with lock:
        archive_id = _new_archive_id()
        created_at = dt_util.utcnow().isoformat()
        checksums: dict[str, str] = {}
        try:
            if await _id_in_use(hass, archive_id):
                _LOGGER.error("Copy %s exists already: nothing written", archive_id)
                return None
            for kind, base in SOURCES.items():
                source_key = storage_key(base, area_id, record)
                data = await _store(hass, source_key).async_load()
                if data is None:
                    continue
                payload = {
                    "area_id": area_id,
                    "lifecycle_id": lifecycle_id,
                    "kind": kind,
                    "source_key": source_key,
                    "created_at": created_at,
                    "sha256": checksum(data),
                    "data": data,
                }
                key = f"{DOMAIN}.archive.{archive_id}.{kind}"
                if not await _write_verified(hass, key, payload):
                    _LOGGER.error(
                        "The copy of %s could not be verified; the original is kept",
                        source_key,
                    )
                    return None
                checksums[kind] = payload["sha256"]
            if not checksums:
                return None
            index_store = _store(hass, _INDEX_KEY)
            index = await index_store.async_load() or {}
            entry = {
                "archive_id": archive_id,
                "area_id": area_id,
                "created_at": created_at,
                "checksums": checksums,
            }
            listed = {**index, lifecycle_id: [*index.get(lifecycle_id, []), entry]}
            if not await async_write(hass, index_store, listed):
                _LOGGER.error(
                    "The copy of Area %s could not be listed; the originals are kept",
                    area_id,
                )
                return None
        except HomeAssistantError, OSError, TypeError, ValueError:
            _LOGGER.exception(
                "The data of Area %s could not be copied; the originals are kept",
                area_id,
            )
            return None
    return archive_id
