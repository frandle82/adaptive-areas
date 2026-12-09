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

from custom_components.adaptive_areas.area_config import async_update_area
from tests.test_area_data_generations import FEATURES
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
