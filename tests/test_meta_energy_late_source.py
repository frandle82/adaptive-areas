"""A Meta Area counts a member's energy sensor that only becomes readable later.

A re-added Area writes its first energy total before its sensor publishes a state.
The Meta Area must pick the sensor up when that state appears, without a reload.
"""

import asyncio
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.storage import Store
import pytest

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_create_meta_area,
    async_delete_area,
    async_update_area,
)
from tests.test_area_lifecycle import _house
from tests.test_global_entry_lifecycle import _reload

FEATURES = {
    "aggregates": {
        "aggregates_min_entities": 1,
        "aggregates_sensor_device_classes": ["energy"],
    },
}
META = "sensor.adaptive_areas_aggregates_global_aggregate_energy"


def _meter(hass: HomeAssistant, entity_id: str, value: float) -> None:
    hass.states.async_set(
        entity_id,
        str(value),
        {
            "device_class": "energy",
            "unit_of_measurement": "kWh",
            "state_class": "total_increasing",
        },
    )


async def _enable(hass: HomeAssistant, area_id: str, meter: str) -> None:
    _meter(hass, meter, 0)
    assert not await async_update_area(
        hass, area_id, {"include_entities": [meter], "features": FEATURES}
    )
    await hass.async_block_till_done()


def _slow_first_save(monkeypatch: pytest.MonkeyPatch, delay: float, gate=None) -> None:
    """Delay the immediate write of every energy Store."""
    original = Store.async_save

    async def save(self: Store, data: Any) -> None:
        if str(self.key).startswith("energy_aggregate."):
            if gate is not None:
                await gate.wait()
            await asyncio.sleep(delay)
        await original(self, data)

    monkeypatch.setattr(Store, "async_save", save)


async def _two_areas(hass: HomeAssistant, entry_area_id: str) -> str:
    """Return the ID of a second Area; both count energy, Global aggregates them."""
    second = ar.async_get(hass).async_create("Cellar")
    assert (await async_create_area(hass, second.id, {}))[0]
    await hass.async_block_till_done()
    await _enable(hass, entry_area_id, "sensor.meter_a")
    await _enable(hass, second.id, "sensor.meter_c")
    assert (await async_create_meta_area(hass, "global"))[0]
    assert not await async_update_area(hass, "global", {"features": FEATURES})
    await hass.async_block_till_done()
    return second.id


@pytest.mark.parametrize("delay", [0, 0.05, 0.2, 1.0])
async def test_a_re_added_area_is_counted_without_a_reload(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, delay: float
) -> None:
    """Delete and add Area C again while its first save is slow."""
    _entry, area_a, _lamp = await _house(hass)
    area_c = await _two_areas(hass, area_a)
    assert hass.states.get(META) is not None

    assert not await async_delete_area(hass, area_c)
    await hass.async_block_till_done()
    _slow_first_save(monkeypatch, delay)
    assert (await async_create_area(hass, area_c, {}))[0]
    await _enable(hass, area_c, "sensor.meter_c")
    await hass.async_block_till_done()

    _meter(hass, "sensor.meter_a", 9)
    _meter(hass, "sensor.meter_c", 9)
    await hass.async_block_till_done()
    assert float(hass.states.get(META).state) == 18


async def test_a_reload_adds_nothing_the_late_source_missed(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The total without a reload equals the total after one."""
    entry, area_a, _lamp = await _house(hass)
    area_c = await _two_areas(hass, area_a)
    assert not await async_delete_area(hass, area_c)
    await hass.async_block_till_done()
    _slow_first_save(monkeypatch, 0.2)
    assert (await async_create_area(hass, area_c, {}))[0]
    await _enable(hass, area_c, "sensor.meter_c")
    await hass.async_block_till_done()
    _meter(hass, "sensor.meter_a", 9)
    _meter(hass, "sensor.meter_c", 9)
    await hass.async_block_till_done()
    without_reload = float(hass.states.get(META).state)
    await _reload(hass, entry)
    _meter(hass, "sensor.meter_a", 10)
    _meter(hass, "sensor.meter_c", 10)
    await hass.async_block_till_done()
    assert without_reload == 18
    assert float(hass.states.get(META).state) == 20
