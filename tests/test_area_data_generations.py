"""Cleaning and energy data belong to one generation of an Area.

An existing Area keeps `<base>.<area_id>`. An explicitly added Area writes
`<base>.<area_id>.<lifecycle_id>` and never reads what a predecessor left behind.
"""

from copy import deepcopy
from typing import Any

from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_delete_area,
    async_update_area,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from tests.test_area_lifecycle import _house, _record
from tests.test_global_entry_lifecycle import _record_calls, _reload

ENERGY = "energy_aggregate"
CLEANING = "adaptive_areas.cleaning_tracker"
METER = "sensor.meter_hall"
FEATURES = {
    "room_usage": {},
    "aggregates": {
        "aggregates_min_entities": 1,
        "aggregates_sensor_device_classes": ["energy"],
    },
}


def _meter(hass: HomeAssistant, value: float | str) -> None:
    hass.states.async_set(
        METER,
        str(value),
        {
            "device_class": "energy",
            "unit_of_measurement": "kWh",
            "state_class": "total_increasing",
        },
    )


def _seed(hass_storage: dict[str, Any], area_id: str) -> dict[str, Any]:
    """Write data of an Area under the former keys."""
    stored = {
        f"{ENERGY}.{area_id}": {"total": 500.0, "sources": {}},
        f"{CLEANING}.{area_id}": {
            "cumulative_presence_seconds": 7200.0,
            "last_cleaned": None,
        },
    }
    for key, data in stored.items():
        hass_storage[key] = {
            "version": 1,
            "minor_version": 1,
            "key": key,
            "data": deepcopy(data),
        }
    return stored


async def _with_trackers(
    hass: HomeAssistant, area_id: str, reading: float | str = 10
) -> None:
    _meter(hass, reading)
    assert not await async_update_area(
        hass, area_id, {"include_entities": [METER], "features": FEATURES}
    )
    await hass.async_block_till_done()


async def _flush(hass: HomeAssistant) -> None:
    """Write every delayed save, as Home Assistant does before it stops."""
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()


def _area(hass: HomeAssistant, area_id: str):
    return next(area for area in iter_runtime_areas(hass) if area.id == area_id)


async def _load(hass: HomeAssistant, key: str):
    return await Store(hass, 1, key).async_load()


async def _use(hass: HomeAssistant, area_id: str) -> None:
    """Make both trackers write."""
    await _area(hass, area_id).room_usage.async_set_score(50)
    _meter(hass, 12)
    await hass.async_block_till_done()
    _meter(hass, 15)
    await hass.async_block_till_done()
    await _flush(hass)


def _own_keys(area_id: str, lifecycle_id: str) -> list[str]:
    return [f"{base}.{area_id}.{lifecycle_id}" for base in (ENERGY, CLEANING)]


def _cleaning_seconds(hass: HomeAssistant, area_id: str) -> float:
    return _area(hass, area_id).room_usage._cumulative_presence_seconds


async def _recreate(hass: HomeAssistant, area_id: str) -> str:
    assert not await async_delete_area(hass, area_id)
    assert (await async_create_area(hass, area_id, {}))[0]
    await hass.async_block_till_done()
    await _with_trackers(hass, area_id)
    return area_id


async def test_an_existing_area_keeps_its_storage(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Upgrade, edit and reload read and write the former keys."""
    entry, area_id, _lamp = await _house(hass)
    _seed(hass_storage, area_id)
    calls = _record_calls(hass)
    await _with_trackers(hass, area_id)

    assert _cleaning_seconds(hass, area_id) == 7200
    await _use(hass, area_id)
    await _reload(hass, entry)

    energy = await _load(hass, f"{ENERGY}.{area_id}")
    assert energy["total"] > 500
    assert (await _load(hass, f"{CLEANING}.{area_id}"))[
        "cumulative_presence_seconds"
    ] != 7200
    assert "storage" not in _record(entry, area_id)
    assert not [
        key for key in hass_storage if key.endswith(f".{_record(entry, area_id)['id']}")
    ]
    assert not [call for call in calls if call[0].startswith("light.")]


async def test_an_area_added_again_starts_its_own_generation(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The predecessor's data is neither read nor changed, also after a reload."""
    entry, area_id, _lamp = await _house(hass)
    former = _seed(hass_storage, area_id)
    await _recreate(hass, area_id)

    assert _record(entry, area_id)["storage"] == "generation"
    assert _cleaning_seconds(hass, area_id) == 0
    await _use(hass, area_id)
    await _reload(hass, entry)

    energy_key, cleaning_key = _own_keys(area_id, _record(entry, area_id)["id"])
    assert (await _load(hass, energy_key))["total"] < 500
    assert _cleaning_seconds(hass, area_id) > 0
    assert await _load(hass, cleaning_key)
    for key, data in former.items():
        assert await _load(hass, key) == data


async def test_a_restart_returns_to_the_same_generation(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Unload and a new setup read the generation again."""
    entry, area_id, _lamp = await _house(hass)
    await _recreate(hass, area_id)
    await _use(hass, area_id)
    record = dict(_record(entry, area_id))
    seconds = _cleaning_seconds(hass, area_id)

    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _record(entry, area_id) == record
    assert _cleaning_seconds(hass, area_id) == seconds > 0


async def test_generations_stay_side_by_side(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Every reuse of an Area ID keeps the earlier data and remembers it."""
    entry, area_id, _lamp = await _house(hass)
    former = _seed(hass_storage, area_id)
    await _with_trackers(hass, area_id)
    first = _record(entry, area_id)["id"]
    identities = []
    for _ in range(2):
        await _recreate(hass, area_id)
        await _use(hass, area_id)
        identities.append(_record(entry, area_id)["id"])
    second, third = identities
    await _flush(hass)
    kept = {key: await _load(hass, key) for key in _own_keys(area_id, second)}
    assert all(kept.values())

    assert not await async_delete_area(hass, area_id)
    await _flush(hass)

    for key, data in kept.items():
        assert await _load(hass, key) == data
    assert all([await _load(hass, key) for key in _own_keys(area_id, third)])
    for key in former:
        assert await _load(hass, key)
    retained = entry.options["retained_generations"]
    assert set(retained) == {first, second, third}
    assert {record["area_id"] for record in retained.values()} == {area_id}
    assert "storage" not in retained[first]
    assert retained[second]["storage"] == "generation"
    assert all("removed_at" in record for record in retained.values())
