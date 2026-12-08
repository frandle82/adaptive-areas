"""Deleting an Area with kept data writes a verified copy of its generation.

Originals stay where they are. A copy has its own id, is never overwritten and counts
only after it has been read back and compared.
"""

from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_delete_area,
)
from custom_components.adaptive_areas.helpers import retained_data
from tests.test_area_data_generations import (
    CLEANING,
    ENERGY,
    _area,
    _load,
    _meter,
    _with_trackers,
)
from tests.test_area_lifecycle import _house, _record
from tests.test_energy_repair_failures import _failing_writes

INDEX = "adaptive_areas.archive_index"


async def _used(hass: HomeAssistant):
    """One Area with cleaning and energy data, the energy save still pending."""
    entry, area_id, _lamp = await _house(hass)
    await _with_trackers(hass, area_id)
    await _area(hass, area_id).room_usage.async_set_score(50)
    _meter(hass, 25)
    await hass.async_block_till_done()
    return entry, area_id, _record(entry, area_id)["id"]


async def _copies(hass: HomeAssistant, lifecycle_id: str) -> list[dict[str, Any]]:
    index = await _load(hass, INDEX) or {}
    return index.get(lifecycle_id, [])


def _archive_keys(hass_storage: dict[str, Any]) -> list[str]:
    return sorted(k for k in hass_storage if k.startswith("adaptive_areas.archive."))


def _copy_key(archive_id: str, kind: str) -> str:
    return f"adaptive_areas.archive.{archive_id}.{kind}"


async def test_the_copy_is_complete_and_the_originals_stay(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The copy holds the latest values, including a save that was still pending."""
    _entry, area_id, lifecycle_id = await _used(hass)

    assert not await async_delete_area(hass, area_id)
    await hass.async_block_till_done()

    (archive,) = await _copies(hass, lifecycle_id)
    assert sorted(archive["checksums"]) == ["cleaning", "energy"]
    for kind, base in (("energy", ENERGY), ("cleaning", CLEANING)):
        original = await _load(hass, f"{base}.{area_id}")
        copy = await _load(hass, _copy_key(archive["archive_id"], kind))
        assert copy["data"] == original
        assert copy["source_key"] == f"{base}.{area_id}"
        assert (copy["area_id"], copy["lifecycle_id"]) == (area_id, lifecycle_id)
        assert copy["sha256"] == archive["checksums"][kind]
        assert copy["sha256"] == retained_data.checksum(original)
    assert (await _load(hass, f"{ENERGY}.{area_id}"))["total"] == 15


async def test_generations_get_separate_copies_and_nothing_is_adopted(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A later generation reads neither the former data nor its copy."""
    entry, area_id, first = await _used(hass)
    assert not await async_delete_area(hass, area_id)
    (first_copy,) = await _copies(hass, first)
    kept = await _load(hass, _copy_key(first_copy["archive_id"], "energy"))

    assert (await async_create_area(hass, area_id, {}))[0]
    await hass.async_block_till_done()
    await _with_trackers(hass, area_id, 40)
    assert _area(hass, area_id).room_usage._cumulative_presence_seconds == 0
    second = _record(entry, area_id)["id"]
    assert not await async_delete_area(hass, area_id)

    (second_copy,) = await _copies(hass, second)
    assert second_copy["archive_id"] != first_copy["archive_id"]
    assert await _copies(hass, first) == [first_copy]
    assert await _load(hass, _copy_key(first_copy["archive_id"], "energy")) == kept


async def test_an_existing_copy_is_never_overwritten(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A repeated attempt adds a copy; a clashing id is refused."""
    entry, area_id, lifecycle_id = await _used(hass)
    record = dict(_record(entry, area_id))
    # A reload writes the pending energy save, as a deletion does.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    first = await retained_data.async_copy_generation(hass, area_id, record)
    before = await _load(hass, _copy_key(first, "energy"))
    _meter(hass, 30)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    second = await retained_data.async_copy_generation(hass, area_id, record)
    with patch.object(retained_data, "_new_archive_id", return_value=first):
        assert await retained_data.async_copy_generation(hass, area_id, record) is None

    assert first != second
    assert await _load(hass, _copy_key(first, "energy")) == before
    assert [item["archive_id"] for item in await _copies(hass, lifecycle_id)] == [
        first,
        second,
    ]


async def test_a_copy_that_cannot_be_written_changes_no_original(
    hass: HomeAssistant, hass_storage: dict[str, Any], caplog
) -> None:
    """The Area is still removed; the failure is logged and not recorded as a copy."""
    _entry, area_id, lifecycle_id = await _used(hass)
    save = Store.async_save

    async def _lose_copies(store: Store, data: Any) -> None:
        # Home Assistant only logs a failed write: nothing arrives.
        if not store.key.startswith("adaptive_areas.archive."):
            await save(store, data)

    with patch.object(Store, "async_save", _lose_copies):
        assert not await async_delete_area(hass, area_id)

    assert await _copies(hass, lifecycle_id) == []
    assert (await _load(hass, f"{ENERGY}.{area_id}"))["total"] == 15
    assert await _load(hass, f"{CLEANING}.{area_id}")
    assert "could not be verified" in caplog.text


async def test_a_damaged_copy_does_not_count(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A copy that reads back differently is not recorded."""
    _entry, area_id, lifecycle_id = await _used(hass)
    save = Store.async_save

    async def _damage_copies(store: Store, data: Any) -> None:
        if store.key.startswith("adaptive_areas.archive."):
            data = {**data, "data": {"total": 0}}
        await save(store, data)

    with patch.object(Store, "async_save", _damage_copies):
        assert not await async_delete_area(hass, area_id)

    assert await _copies(hass, lifecycle_id) == []
    assert (await _load(hass, f"{ENERGY}.{area_id}"))["total"] == 15


async def test_an_area_without_data_gets_no_copy(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Nothing is written when there is nothing to copy."""
    entry, area_id, _lamp = await _house(hass)
    lifecycle_id = _record(entry, area_id)["id"]

    assert not await async_delete_area(hass, area_id)

    assert await _copies(hass, lifecycle_id) == []
    assert not [key for key in hass_storage if key.startswith("adaptive_areas.archive")]


async def test_reload_and_restart_write_no_copy(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Only a deletion copies."""
    entry, _area_id, _lifecycle_id = await _used(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert not [key for key in hass_storage if key.startswith("adaptive_areas.archive")]


async def test_a_used_id_takes_no_further_kind(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """Data of two moments is never mixed under one id."""
    entry, area_id, _lifecycle_id = await _used(hass)
    record = dict(_record(entry, area_id))
    # No energy file at the time of the first copy; the reload below writes it.
    await Store(hass, 1, f"{ENERGY}.{area_id}").async_remove()
    first = await retained_data.async_copy_generation(hass, area_id, record)
    written = _archive_keys(hass_storage)
    assert written == [_copy_key(first, "cleaning")]
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert await _load(hass, f"{ENERGY}.{area_id}")

    with patch.object(retained_data, "_new_archive_id", return_value=first):
        assert await retained_data.async_copy_generation(hass, area_id, record) is None

    assert _archive_keys(hass_storage) == written


async def test_a_copy_missing_from_the_index_is_no_success(
    hass: HomeAssistant, hass_storage: dict[str, Any], caplog
) -> None:
    """The index write fails: no id is returned and the originals stay."""
    entry, area_id, lifecycle_id = await _used(hass)
    record = dict(_record(entry, area_id))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    original = await _load(hass, f"{ENERGY}.{area_id}")

    with _failing_writes(INDEX):
        assert await retained_data.async_copy_generation(hass, area_id, record) is None

    assert await _copies(hass, lifecycle_id) == []
    assert await _load(hass, f"{ENERGY}.{area_id}") == original
    assert "could not be listed" in caplog.text
