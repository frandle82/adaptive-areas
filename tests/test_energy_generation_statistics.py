"""A new energy generation must not appear as negative consumption."""

from datetime import timedelta

from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
)

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_delete_area,
)
from tests.test_area_data_generations import _meter, _with_trackers
from tests.test_area_lifecycle import _house

TOTAL = "sensor.adaptive_areas_aggregates_hall_aggregate_energy"


@pytest.fixture(autouse=True)
async def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Set up the recorder before Home Assistant, as its fixture requires."""
    yield


async def _change(hass: HomeAssistant, start) -> float:
    rows = await hass.async_add_executor_job(
        statistics_during_period,
        hass,
        start,
        None,
        {TOTAL},
        "5minute",
        None,
        {"sum"},
    )
    return rows[TOTAL][-1]["sum"]


async def test_adding_an_area_again_books_no_negative_energy(
    hass: HomeAssistant, freezer
) -> None:
    """The recorded sum continues instead of falling by the former total."""
    assert await async_setup_component(hass, "sensor", {})
    start = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    freezer.move_to(start + timedelta(minutes=1))
    _entry, area_id, _lamp = await _house(hass)
    await _with_trackers(hass, area_id)
    for value in (100, 600):
        _meter(hass, value)
        await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    do_adhoc_statistics(hass, start=start)
    await async_wait_recording_done(hass)
    before = await _change(hass, start)

    assert before == 590
    freezer.move_to(start + timedelta(minutes=6))
    assert not await async_delete_area(hass, area_id)
    assert (await async_create_area(hass, area_id, {}))[0]
    await _with_trackers(hass, area_id)
    assert float(hass.states.get(TOTAL).state) == 0
    _meter(hass, 15)
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    do_adhoc_statistics(hass, start=start + timedelta(minutes=5))
    await async_wait_recording_done(hass)

    # Neither the former total is subtracted nor the meter reading booked again.
    assert float(hass.states.get(TOTAL).state) == 5
    assert await _change(hass, start) == before + 5
