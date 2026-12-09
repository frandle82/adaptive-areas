"""Recorder sums when a counted energy source only becomes readable late.

The aggregate stored 10 kWh with the sources at 5 kWh each. One source is readable at
start; the other publishes 8 kWh only after several save cycles. Its 3 kWh count, the
recorder sum follows and no change is ever negative.
"""

from datetime import timedelta

from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.adaptive_areas.area_config import (
    async_create_meta_area,
    async_update_area,
)
from tests.test_area_data_generations import FEATURES
from tests.test_meta_energy_late_source import FEATURES as META_FEATURES
from tests.test_energy_generation_statistics import (
    TOTAL,
    _save,
    _setup,
    _total,
    auto_enable_custom_integrations,  # noqa: F401
)


def _source(hass: HomeAssistant, area_id: str, name: str) -> str:
    entry = er.async_get(hass).async_get_or_create(
        "sensor",
        "test",
        name,
        suggested_object_id=name,
        original_device_class=SensorDeviceClass.ENERGY,
    )
    er.async_get(hass).async_update_entity(entry.entity_id, area_id=area_id)
    return entry.entity_id


def _reading(hass: HomeAssistant, entity_id: str, value: float) -> None:
    hass.states.async_set(
        entity_id,
        str(value),
        {
            "device_class": "energy",
            "unit_of_measurement": "kWh",
            "state_class": "total_increasing",
        },
    )


async def test_a_late_source_adds_what_it_consumed_to_the_recorder_sum(
    hass: HomeAssistant, freezer
) -> None:
    """10 kWh stored, the source returns at 8 after three save cycles: 13 kWh."""
    recording, _entry, area_id = await _setup(hass, freezer)
    early = _source(hass, area_id, "meter_early")
    late = _source(hass, area_id, "meter_late")
    await Store(hass, 1, f"energy_aggregate.{area_id}").async_save(
        {
            "total": 10.0,
            "sources": {
                early: {"last_value_kwh": 5.0},
                late: {"last_value_kwh": 5.0},
            },
        }
    )
    _reading(hass, early, 5)
    assert not await async_update_area(hass, area_id, {"features": FEATURES})
    await hass.async_block_till_done()
    assert _total(hass) == 10
    # The first row is the zero point of the statistic: sums count from here.
    assert (await recording.close())["sum"] == 0

    for _cycle in range(3):  # saves before the source is readable
        await _save(hass, freezer)
        freezer.tick(timedelta(seconds=1))
    assert (await recording.close())["sum"] == 0

    _reading(hass, late, 8)
    await hass.async_block_till_done()
    assert _total(hass) == 13
    assert (await recording.close())["sum"] == 3
    await _save(hass, freezer)

    _reading(hass, early, 6)
    _reading(hass, late, 9)
    await hass.async_block_till_done()
    assert (await recording.close())["sum"] == 5
    rows = await recording.rows(TOTAL)
    assert [row["sum"] for row in rows] == [0, 0, 3, 5]
    assert all(row["change"] >= 0 for row in rows[1:])
    await _save(hass, freezer)
    stored = await Store(hass, 1, f"energy_aggregate.{area_id}").async_load()
    assert stored["total"] == 15
    assert set(stored["sources"]) == {early, late}


GLOBAL = "sensor.adaptive_areas_aggregates_global_aggregate_energy"


async def _two_sources(
    hass, freezer, *, late_id: str | None = "own", late_reading: float = 5
):
    """Area with two sources stored at 5 kWh (total 10) plus a Global Meta Area."""
    recording, entry, area_id = await _setup(hass, freezer)
    early = _source(hass, area_id, "meter_early")
    late = _source(hass, area_id, "meter_late")
    registry = er.async_get(hass)
    identity = registry.async_get(late).id if late_id == "own" else late_id
    stored_late = {"last_value_kwh": 5.0}
    if identity:
        stored_late["registry_id"] = identity
    await Store(hass, 1, f"energy_aggregate.{area_id}").async_save(
        {
            "total": 10.0,
            "sources": {
                early: {
                    "last_value_kwh": 5.0,
                    "registry_id": registry.async_get(early).id,
                },
                late: stored_late,
            },
        }
    )
    _reading(hass, early, 5)
    _reading(hass, late, late_reading)
    assert not await async_update_area(hass, area_id, {"features": FEATURES})
    assert (await async_create_meta_area(hass, "global"))[0]
    assert not await async_update_area(hass, "global", {"features": META_FEATURES})
    await hass.async_block_till_done()
    assert (await recording.close())["sum"] == 0
    return recording, early, late, registry


async def _sums(recording, statistic_id: str) -> list[float]:
    rows = await recording.rows(statistic_id)
    assert all(row["change"] >= 0 for row in rows[1:])
    return [row["sum"] for row in rows]


async def test_a_renamed_source_adds_only_its_consumption(
    hass: HomeAssistant, freezer
) -> None:
    """Rename: no gap and no jump, in the Area and in the Meta Area."""
    recording, _early, late, registry = await _two_sources(hass, freezer)
    registry.async_update_entity(late, new_entity_id="sensor.meter_renamed")
    hass.states.async_remove(late)
    _reading(hass, "sensor.meter_renamed", 6)  # 1 kWh while it was renamed
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 1
    _reading(hass, "sensor.meter_renamed", 8)
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 3
    assert await _sums(recording, TOTAL) == [0, 1, 3]
    assert await _sums(recording, GLOBAL) == [0, 1, 3]


async def test_a_reused_entity_id_causes_no_jump_in_the_statistics(
    hass: HomeAssistant, freezer
) -> None:
    """Another source under a known entity ID starts at its own reading."""
    recording, _early, late, _registry = await _two_sources(
        hass, freezer, late_id="a-different-source", late_reading=500
    )
    _reading(hass, late, 501)
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 1
    assert (await _sums(recording, TOTAL))[-1] == 1
    assert _total(hass) == 11


async def test_removed_re_added_and_reset_sources_in_the_statistics(
    hass: HomeAssistant, freezer
) -> None:
    """Removal keeps the sum, a re-added meter is a baseline, a reset counts anew."""
    recording, early, late, registry = await _two_sources(hass, freezer)
    _reading(hass, late, 8)
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 3
    registry.async_remove(late)
    hass.states.async_remove(late)
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 3
    again = _source(hass, _area_of(hass, early), "meter_late")
    _reading(hass, again, 500)
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 3
    _reading(hass, again, 501)
    _reading(hass, early, 2)  # reset of the other meter: counts from 0
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 6
    assert (await _sums(recording, TOTAL))[-1] == 6
    assert _total(hass) == 16


def _area_of(hass: HomeAssistant, entity_id: str) -> str:
    return er.async_get(hass).async_get(entity_id).area_id


async def test_a_member_source_that_returns_late_counts_in_the_meta_statistics(
    hass: HomeAssistant, freezer
) -> None:
    """Restart with one member source missing: its consumption arrives once."""
    from custom_components.adaptive_areas.const import DOMAIN
    from tests.test_global_entry_lifecycle import _reload

    recording, early, late, _registry = await _two_sources(hass, freezer)
    (entry,) = hass.config_entries.async_entries(DOMAIN)
    _reading(hass, early, 6)
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 1

    # Restart: the integration of `late` is not up yet.
    await _save(hass, freezer)
    hass.states.async_remove(late)
    await _reload(hass, entry)
    assert (_total(hass), _total(hass, GLOBAL)) == (11, 1)
    _reading(hass, early, 7)
    await hass.async_block_till_done()
    assert (await recording.close(GLOBAL))["sum"] == 2
    assert (await recording.close(GLOBAL))["sum"] == 2

    # It returns at 9: 4 kWh since its stored 5, counted once, nothing negative.
    _reading(hass, late, 9)
    await hass.async_block_till_done()
    assert (_total(hass), _total(hass, GLOBAL)) == (16, 6)
    assert (await recording.close(GLOBAL))["sum"] == 6
    assert await _sums(recording, TOTAL) == [0, 1, 2, 2, 6]
    assert await _sums(recording, GLOBAL) == [0, 1, 2, 2, 6]
