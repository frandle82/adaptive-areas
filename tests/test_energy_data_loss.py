"""A lost or damaged energy total is never replaced silently.

Measured with the recorder: while the data is unclear the sensor is unavailable and
books nothing. Only the confirmed repair starts a new count at 0.
"""

from copy import deepcopy
from typing import Any
from unittest.mock import patch

from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
import pytest

from custom_components.adaptive_areas.const import DOMAIN
from tests.test_area_data_generations import _area, _with_trackers
from tests.test_area_lifecycle import _record
from tests.test_energy_generation_statistics import (
    TOTAL,
    _add_again,
    _read,
    _save,
    _setup,
    auto_enable_custom_integrations,  # noqa: F401
)
from tests.test_global_entry_lifecycle import _reload

INDEX = "adaptive_areas.energy_index"
CLEANING = "adaptive_areas.cleaning_tracker"


def _issue(hass: HomeAssistant, key: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, f"energy_data_{key}")


def _state(hass: HomeAssistant) -> str:
    return hass.states.get(TOTAL).state


async def _key(entry, area_id: str, generation: bool) -> str:
    key = f"energy_aggregate.{area_id}"
    return f"{key}.{_record(entry, area_id)['id']}" if generation else key


async def _restart(hass: HomeAssistant, entry, change=None) -> None:
    assert await hass.config_entries.async_unload(entry.entry_id)
    if change:
        change()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _counted(hass: HomeAssistant, freezer, generation: bool):
    """Set up an Area that has recorded 700 kWh."""
    recording, entry, area_id = await _setup(hass, freezer)
    await _with_trackers(hass, area_id, 0)
    if generation:
        await _add_again(hass, area_id, 0)
    key = await _key(entry, area_id, generation)
    await _area(hass, area_id).room_usage.async_set_score(50)
    await _read(hass, 600)
    await _read(hass, 100)
    assert (await recording.close())["sum"] == 700
    await _save(hass, freezer)
    return recording, entry, area_id, key


async def _repair(hass: HomeAssistant, key: str, confirm: bool = True):
    assert await async_setup_component(hass, "repairs", {})
    manager = repairs_flow_manager(hass)
    form = await manager.async_init(DOMAIN, data={"issue_id": f"energy_data_{key}"})
    assert (form["type"], form["step_id"]) == (FlowResultType.FORM, "confirm")
    result = await manager.async_configure(form["flow_id"], {"confirm": confirm})
    await hass.async_block_till_done()
    return result


@pytest.mark.parametrize("generation", [False, True])
async def test_a_missing_file_books_nothing(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer, generation: bool
) -> None:
    """Unavailable, reported, nothing written; the file brings the count back."""
    recording, entry, area_id, key = await _counted(hass, freezer, generation)
    kept = deepcopy(hass_storage[key])
    cleaning = deepcopy(hass_storage[key.replace("energy_aggregate", CLEANING)])

    await _restart(hass, entry, lambda: hass_storage.pop(key))
    assert _state(hass) == "unavailable"
    await _read(hass, 150)
    await recording.close(expect_row=None)
    await _reload(hass, entry)
    await _restart(hass, entry)
    await _save(hass, freezer)

    assert _state(hass) == "unavailable"
    assert key not in hass_storage
    assert _issue(hass, key).translation_key == "energy_data_missing"
    assert _issue(hass, key).is_fixable
    assert hass_storage[key.replace("energy_aggregate", CLEANING)] == cleaning
    assert {row["sum"] for row in await recording.rows()} == {700}

    # Restoring the file continues the former count.
    await _restart(hass, entry, lambda: hass_storage.__setitem__(key, kept))
    assert float(_state(hass)) == 750
    assert (await recording.close())["sum"] == 750
    assert _issue(hass, key) is None


@pytest.mark.parametrize(
    "content", [{}, {"total": "broken"}, {"total": -1}, {"total": None}, ["total"]]
)
async def test_damaged_content_is_kept_and_books_nothing(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer, content: Any
) -> None:
    """A file without a usable total is not read as 0."""
    recording, entry, _area_id, key = await _counted(hass, freezer, False)

    await _restart(
        hass, entry, lambda: hass_storage[key].__setitem__("data", deepcopy(content))
    )
    await recording.close(expect_row=None)
    await _save(hass, freezer)

    assert _state(hass) == "unavailable"
    assert hass_storage[key]["data"] == content
    assert _issue(hass, key).translation_key == "energy_data_damaged"
    assert {row["sum"] for row in await recording.rows()} == {700}


async def test_the_repair_keeps_the_damaged_content(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Starting anew sets the unusable content aside instead of dropping it."""
    _recording, entry, _area_id, key = await _counted(hass, freezer, False)
    content = {"total": "broken", "sources": {}}
    await _restart(
        hass, entry, lambda: hass_storage[key].__setitem__("data", deepcopy(content))
    )

    assert (await _repair(hass, key))["type"] == FlowResultType.CREATE_ENTRY

    (aside,) = [k for k in hass_storage if k.startswith(f"{key}.damaged.")]
    assert hass_storage[aside]["data"] == content
    assert hass_storage[key]["data"]["total"] == 0


async def test_an_unreadable_file_is_damaged_and_not_overwritten(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """A read error stops the count; the repair does not write over the file."""
    _recording, entry, _area_id, key = await _counted(hass, freezer, False)
    load = Store.async_load
    kept = deepcopy(hass_storage[key])

    async def _fail(store: Store) -> Any:
        if store.key == key:
            raise HomeAssistantError("unreadable")
        return await load(store)

    with patch.object(Store, "async_load", _fail):
        await _restart(hass, entry)
        assert _state(hass) == "unavailable"
        result = await _repair(hass, key)

    assert (result["type"], result["reason"]) == (FlowResultType.ABORT, "unreadable")
    assert hass_storage[key] == kept


@pytest.mark.parametrize("generation", [False, True])
async def test_the_confirmed_repair_starts_one_new_cycle(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer, generation: bool
) -> None:
    """0 kWh with a new `last_reset`; no drop, no jump, no second reset."""
    recording, entry, _area_id, key = await _counted(hass, freezer, generation)
    await _restart(hass, entry, lambda: hass_storage.pop(key))
    await recording.close(expect_row=None)

    refused = await _repair(hass, key, confirm=False)
    assert refused["errors"] == {"base": "confirm_required"}
    assert key not in hass_storage

    assert (await _repair(hass, key))["type"] == FlowResultType.CREATE_ENTRY
    state = hass.states.get(TOTAL)
    started = state.attributes["last_reset"]
    assert (float(state.state), state.attributes["state_class"]) == (0, "total")
    assert _issue(hass, key) is None
    assert (await recording.close())["sum"] == 700

    await _read(hass, 105)
    assert (await recording.close())["sum"] == 705
    await _save(hass, freezer)
    await _reload(hass, entry)
    await _restart(hass, entry)
    assert (await recording.close())["sum"] == 705
    assert float(_state(hass)) == 5
    assert hass.states.get(TOTAL).attributes["last_reset"] == started
    assert all(row["change"] >= 0 for row in await recording.rows())


async def test_a_stale_repair_overwrites_no_data(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """The file came back before the confirmation: it wins."""
    _recording, entry, _area_id, key = await _counted(hass, freezer, False)
    kept = deepcopy(hass_storage[key])
    await _restart(hass, entry, lambda: hass_storage.pop(key))
    hass_storage[key] = deepcopy(kept)

    result = await _repair(hass, key)

    assert result["reason"] == "data_available"
    assert hass_storage[key] == kept
    assert float(_state(hass)) == 700


async def test_first_activation_counts_from_zero(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """An existing Area that never counted energy takes the readings as baseline."""
    recording, entry, area_id = await _setup(hass, freezer)
    await _with_trackers(hass, area_id, "unavailable")
    key = f"energy_aggregate.{area_id}"
    assert _issue(hass, key) is None
    assert float(_state(hass)) == 0
    assert hass.states.get(TOTAL).attributes["last_reset"]

    await _read(hass, 600)
    assert (await recording.close())["sum"] == 0
    await _read(hass, 603)
    await _read(hass, 2)
    assert (await recording.close())["sum"] == 5
    await _save(hass, freezer)
    await _restart(hass, entry)
    assert float(_state(hass)) == 5
    assert key in hass_storage[INDEX]["data"]


async def test_an_upgrade_with_data_keeps_total_and_cycle(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Data written by an earlier release: same total, no `last_reset`, marked once."""
    recording, entry, area_id = await _setup(hass, freezer)
    key = f"energy_aggregate.{area_id}"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"total": 600.0, "sources": {}},
    }
    await _with_trackers(hass, area_id, 10)
    assert float(_state(hass)) == 600
    assert "last_reset" not in hass.states.get(TOTAL).attributes
    assert (await recording.close())["sum"] == 0
    await _save(hass, freezer)
    assert "cycle_started" not in hass_storage[key]["data"]
    assert key in hass_storage[INDEX]["data"]


async def test_a_registered_sensor_without_data_is_unclear(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """Upgrade from a release without own storage: ask, then continue the statistic."""
    recording, entry, area_id = await _setup(hass, freezer)
    key = f"energy_aggregate.{area_id}"
    # What 1.6.8 left behind: the registry entry and its statistics, no file.
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"adaptive_areas_aggregates_sensor_{area_id}_aggregate_energy",
        suggested_object_id=TOTAL.removeprefix("sensor."),
        config_entry=entry,
    )
    attributes = {
        "state_class": "total",
        "device_class": "energy",
        "unit_of_measurement": "kWh",
    }
    hass.states.async_set(TOTAL, "100", attributes)
    await hass.async_block_till_done()
    hass.states.async_set(TOTAL, "700", attributes)
    assert (await recording.close())["sum"] == 600
    hass.states.async_remove(TOTAL)  # The old release is no longer running.
    await hass.async_block_till_done()

    await _with_trackers(hass, area_id, 100)
    assert _state(hass) == "unavailable"
    assert _issue(hass, key).translation_key == "energy_data_unclear"
    await recording.close(expect_row=None)
    assert key not in hass_storage

    assert (await _repair(hass, key))["type"] == FlowResultType.CREATE_ENTRY
    assert (await recording.close())["sum"] == 600
    await _read(hass, 104)
    assert (await recording.close())["sum"] == 604


async def test_a_new_generation_after_a_loss_is_independent(
    hass: HomeAssistant, hass_storage: dict[str, Any], freezer
) -> None:
    """The same Area ID added again counts from 0 and has no open problem."""
    recording, entry, area_id, former = await _counted(hass, freezer, False)
    await _restart(hass, entry, lambda: hass_storage.pop(former))
    await recording.close(expect_row=None)

    await _add_again(hass, area_id, 100)
    key = await _key(entry, area_id, True)

    assert float(_state(hass)) == 0
    assert _issue(hass, key) is None
    assert _issue(hass, former) is None
    assert (await recording.close())["sum"] == 700
    assert former not in hass_storage
