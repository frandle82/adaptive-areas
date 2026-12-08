"""Failed writes and changed Areas during the energy repair, and the index order.

Home Assistant only logs a failed Store write, so nothing may be taken as saved that
has not been read back.
"""

import asyncio
from contextlib import contextmanager
from copy import deepcopy
from typing import Any
from unittest.mock import patch

from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util.file import WriteError

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_delete_area,
)
from custom_components.adaptive_areas.const import DOMAIN
from tests.test_area_data_generations import _with_trackers
from tests.test_energy_data_loss import (
    INDEX,
    _counted,
    _issue,
    _repair,
    _restart,
    _state,
    auto_enable_custom_integrations,  # noqa: F401
)
from tests.test_energy_generation_statistics import TOTAL, _read, _setup


@contextmanager
def _failing_writes(*prefixes: str):
    """Let writes of matching keys fail the way Home Assistant handles it: logged."""
    write = Store._async_write_data

    async def _write(store: Store, *args: Any) -> None:
        if store.key.startswith(prefixes):
            raise WriteError("disk full")
        await write(store, *args)

    with patch.object(Store, "_async_write_data", _write):
        yield


async def _lost(hass, hass_storage, freezer, generation=False):
    recording, entry, area_id, key = await _counted(hass, freezer, generation)
    await _restart(hass, entry, lambda: hass_storage.pop(key))
    await recording.close(expect_row=None)
    return recording, entry, area_id, key


async def test_a_failed_repair_write_changes_nothing_and_can_be_repeated(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """No success, no reset, issue and index unchanged; a later attempt works."""
    recording, _entry, _area_id, key = await _lost(hass, hass_storage, freezer)
    index = deepcopy(hass_storage[INDEX])

    with _failing_writes(key):
        result = await _repair(hass, key)

    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "write_failed")
    assert _state(hass) == "unavailable"
    assert key not in hass_storage
    assert hass_storage[INDEX] == index
    assert _issue(hass, key) is not None
    await recording.close(expect_row=None)
    assert {row["sum"] for row in await recording.rows()} == {700}

    assert (await _repair(hass, key))["type"] == FlowResultType.CREATE_ENTRY
    assert float(_state(hass)) == 0
    assert (await recording.close())["sum"] == 700


async def test_damaged_content_survives_a_failed_backup_write(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Without a verified copy the original is not overwritten."""
    _recording, entry, _area_id, key = await _counted(hass, freezer, False)
    content = {"total": "broken", "sources": {}}
    await _restart(
        hass, entry, lambda: hass_storage[key].__setitem__("data", deepcopy(content))
    )

    with _failing_writes(f"{key}.damaged."):
        result = await _repair(hass, key)

    assert result["reason"] == "write_failed"
    assert hass_storage[key]["data"] == content
    assert _issue(hass, key) is not None


async def test_a_first_count_that_cannot_be_written_is_not_marked(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Unavailable and unmarked; after a restart nothing is claimed to be lost."""
    recording, entry, area_id = await _setup(hass, freezer)
    key = f"energy_aggregate.{area_id}"

    with _failing_writes(key):
        await _with_trackers(hass, area_id, 600)

    assert _state(hass) == "unavailable"
    assert key not in hass_storage
    assert key not in hass_storage.get(INDEX, {}).get("data", {})
    assert _issue(hass, key).translation_key == "energy_data_unclear"

    await _restart(hass, entry)
    assert _issue(hass, key).translation_key == "energy_data_unclear"
    assert (await _repair(hass, key))["type"] == FlowResultType.CREATE_ENTRY
    await _read(hass, 603)
    assert float(_state(hass)) == 3


async def test_data_written_before_the_index_is_kept(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Interrupted between data and index: the data counts and is marked then."""
    _recording, entry, _area_id, key = await _counted(hass, freezer, False)

    await _restart(hass, entry, lambda: hass_storage.pop(INDEX))

    assert float(_state(hass)) == 700
    assert key in hass_storage[INDEX]["data"]


async def test_an_unreadable_index_does_not_discard_data(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Valid data is used; an unreadable index is not overwritten."""
    _recording, entry, _area_id, _key = await _counted(hass, freezer, False)
    index = deepcopy(hass_storage[INDEX])
    load = Store.async_load

    async def _fail(store: Store) -> Any:
        if store.key == INDEX:
            raise HomeAssistantError("unreadable")
        return await load(store)

    with patch.object(Store, "async_load", _fail):
        await _restart(hass, entry)

    assert float(_state(hass)) == 700
    assert hass_storage[INDEX] == index


async def test_a_corrupt_index_makes_missing_data_unclear(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Home Assistant set the index aside: nothing proves a first count."""
    _recording, entry, _area_id, key = await _counted(hass, freezer, True)

    def _corrupt() -> None:
        hass_storage.pop(key)
        hass_storage.pop(INDEX)
        ir.async_create_issue(
            hass,
            "homeassistant",
            f"storage_corruption_{INDEX}_2026-12-08T00:00:00+00:00",
            is_fixable=False,
            severity=ir.IssueSeverity.CRITICAL,
            translation_key="storage_corruption",
        )

    await _restart(hass, entry, _corrupt)

    assert _state(hass) == "unavailable"
    assert _issue(hass, key).translation_key == "energy_data_unclear"


async def _open_form(hass: HomeAssistant, key: str):
    assert await async_setup_component(hass, "repairs", {})
    manager = repairs_flow_manager(hass)
    form = await manager.async_init(DOMAIN, data={"issue_id": f"energy_data_{key}"})
    return manager, form["flow_id"]


async def test_a_deleted_area_is_not_repaired(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Deleted while the dialog was open: abort, nothing written."""
    _recording, _entry, area_id, key = await _lost(hass, hass_storage, freezer)
    manager, flow_id = await _open_form(hass, key)

    assert not await async_delete_area(hass, area_id)
    await hass.async_block_till_done()
    result = await manager.async_configure(flow_id, {"confirm": True})

    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "area_changed")
    assert key not in hass_storage


async def test_a_new_generation_is_not_touched_by_an_old_repair(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Added again while the dialog was open: the new total and cycle stay."""
    recording, _entry, area_id, key = await _lost(hass, hass_storage, freezer, True)
    manager, flow_id = await _open_form(hass, key)

    assert not await async_delete_area(hass, area_id)
    assert (await async_create_area(hass, area_id, {}))[0]
    await _with_trackers(hass, area_id, 100)
    await _read(hass, 104)
    started = hass.states.get(TOTAL).attributes["last_reset"]
    result = await manager.async_configure(flow_id, {"confirm": True})
    await hass.async_block_till_done()

    assert result["reason"] == "area_changed"
    assert key not in hass_storage
    assert float(_state(hass)) == 4
    assert (await recording.close())["sum"] == 704
    assert hass.states.get(TOTAL).attributes["last_reset"] == started


async def test_an_area_deleted_between_check_and_write_is_not_written(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """The Area disappears while the repair reads the file."""
    _recording, _entry, area_id, key = await _lost(hass, hass_storage, freezer)
    manager, flow_id = await _open_form(hass, key)
    load = Store.async_load
    deleted = False

    async def _delete_while_reading(store: Store) -> Any:
        nonlocal deleted
        data = await load(store)
        if store.key == key and not deleted:
            deleted = True
            assert not await async_delete_area(hass, area_id)
        return data

    with patch.object(Store, "async_load", _delete_while_reading):
        result = await manager.async_configure(flow_id, {"confirm": True})
    await hass.async_block_till_done()

    assert result["reason"] == "area_changed"
    assert key not in hass_storage


async def test_two_confirmations_start_one_cycle(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Two open dialogs submitted together write once."""
    _recording, _entry, _area_id, key = await _lost(hass, hass_storage, freezer)
    manager, first = await _open_form(hass, key)
    second = (
        await manager.async_init(DOMAIN, data={"issue_id": f"energy_data_{key}"})
    )["flow_id"]
    write = Store._async_write_data
    writes = []

    async def _count(store: Store, *args: Any) -> None:
        if store.key == key:
            writes.append(1)
            await asyncio.sleep(0)
        await write(store, *args)

    with patch.object(Store, "_async_write_data", _count):
        results = await asyncio.gather(
            manager.async_configure(first, {"confirm": True}),
            manager.async_configure(second, {"confirm": True}),
        )
        await hass.async_block_till_done()

    assert sorted(r["type"] for r in results) == sorted(
        [FlowResultType.CREATE_ENTRY, FlowResultType.ABORT]
    )
    assert hass_storage[key]["data"]["total"] == 0
    assert float(_state(hass)) == 0
