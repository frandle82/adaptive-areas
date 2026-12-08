"""Lifecycle identity of the Areas of a GlobalEntry.

`options["lifecycles"][area_id]` holds `id` and, for an Area that was explicitly added,
`created_at`. The record lives beside the Area configuration, not inside it: older
versions drop unknown keys of an Area when they save it, but keep other options.
"""

from collections.abc import Iterable, Mapping
from typing import Any
from uuid import uuid4

from homeassistant.util import dt as dt_util

CONF_LIFECYCLES = "lifecycles"
LIFECYCLE_ID = "id"
LIFECYCLE_CREATED_AT = "created_at"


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
        },
    }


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
