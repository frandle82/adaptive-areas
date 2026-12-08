"""Lifecycle identity of the Areas of a GlobalEntry.

`options["lifecycles"][area_id]` holds `id` and, for an Area that was explicitly added,
`created_at` and `storage`. `storage: generation` means that its cleaning and energy data
use keys of their own; without it the keys carry the Area ID only. The record lives beside the Area configuration, not inside it: older
versions drop unknown keys of an Area when they save it, but keep other options.

`options["retained_generations"][id]` remembers a deleted Area whose data was kept.
"""

from collections.abc import Iterable, Mapping
from typing import Any
from uuid import uuid4

from homeassistant.util import dt as dt_util

CONF_LIFECYCLES = "lifecycles"
LIFECYCLE_ID = "id"
LIFECYCLE_CREATED_AT = "created_at"
LIFECYCLE_STORAGE = "storage"
STORAGE_GENERATION = "generation"
CONF_RETAINED_GENERATIONS = "retained_generations"


def lifecycle_of(options: Mapping[str, Any], area_id: str) -> Mapping[str, Any]:
    """Return the record of one Area, empty when it has none."""
    record = options.get(CONF_LIFECYCLES, {}).get(area_id)
    return record if isinstance(record, Mapping) else {}


def with_added_area(options: Mapping[str, Any], area_id: str) -> dict[str, Any]:
    """Return the records with a new identity for an explicitly added Area."""
    return {
        **options.get(CONF_LIFECYCLES, {}),
        area_id: {
            LIFECYCLE_ID: uuid4().hex,
            LIFECYCLE_CREATED_AT: dt_util.utcnow().isoformat(),
            LIFECYCLE_STORAGE: STORAGE_GENERATION,
        },
    }


def uses_own_storage(record: Mapping[str, Any]) -> bool:
    """Return whether the record marks a generation with storage of its own."""
    return record.get(LIFECYCLE_STORAGE) == STORAGE_GENERATION


def storage_key(base: str, area_id: str, record: Mapping[str, Any]) -> str:
    """Return the Store key of one Area generation.

    Only the stored marker decides: an Area without it has written `<base>.<area_id>`.
    """
    if uses_own_storage(record):
        return f"{base}.{area_id}.{record[LIFECYCLE_ID]}"
    return f"{base}.{area_id}"


def with_retained_generation(
    options: Mapping[str, Any], area_id: str
) -> dict[str, Any]:
    """Return the retained generations including the one of a deleted Area."""
    record = lifecycle_of(options, area_id)
    identity = record.get(LIFECYCLE_ID) or uuid4().hex
    retained = {
        "area_id": area_id,
        "removed_at": dt_util.utcnow().isoformat(),
        **{
            key: record[key]
            for key in (LIFECYCLE_CREATED_AT, LIFECYCLE_STORAGE)
            if key in record
        },
    }
    return {**options.get(CONF_RETAINED_GENERATIONS, {}), identity: retained}


def without_area(options: Mapping[str, Any], area_id: str) -> dict[str, Any]:
    """Return the records without a deleted Area."""
    return {
        key: record
        for key, record in options.get(CONF_LIFECYCLES, {}).items()
        if key != area_id
    }


def with_adopted_areas(
    options: Mapping[str, Any], area_ids: Iterable[str]
) -> dict[str, Any] | None:
    """Return the records completed for existing Areas, or None if none is missing.

    Such an Area gets no `created_at`: everything stored for it stays its own.
    """
    missing = [area_id for area_id in area_ids if not lifecycle_of(options, area_id)]
    if not missing:
        return None
    return {
        **options.get(CONF_LIFECYCLES, {}),
        **{area_id: {LIFECYCLE_ID: uuid4().hex} for area_id in missing},
    }
