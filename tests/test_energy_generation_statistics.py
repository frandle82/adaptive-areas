"""Energy statistics across generations of one Area, measured with the recorder.

The entity ID, and with it the statistic ID, is reused. A new generation counts from 0
and reports `last_reset`, so the recorded sum neither falls nor counts readings twice.
"""

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.recorder.statistics import statistics_during_period
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from pytest_homeassistant_custom_component.components.recorder.common import (
    async_wait_recording_done,
    do_adhoc_statistics,
)

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_create_meta_area,
    async_delete_area,
    async_update_area,
)
from tests.test_area_data_generations import _meter, _with_trackers
from tests.test_area_lifecycle import _house, _record
from tests.test_global_entry_lifecycle import _reload

TOTAL = "sensor.adaptive_areas_aggregates_hall_aggregate_energy"


@pytest.fixture(autouse=True)
async def auto_enable_custom_integrations(recorder_mock, enable_custom_integrations):
    """Set up the recorder before Home Assistant, as its fixture requires."""
    yield


class Recording:
    """Five minute statistics periods under a controlled clock."""

    def __init__(self, hass: HomeAssistant, freezer: Any) -> None:
        """Start at a full hour of tomorrow, with microseconds in every timestamp.

        On startup the recorder marks all past periods as compiled; a later request
        for one of them does nothing.
        """
        self.hass = hass
        self.freezer = freezer
        self.start = dt_util.utcnow().replace(
            minute=0, second=0, microsecond=0
        ) + timedelta(days=1)
        self.period = 0
        freezer.move_to(self.start + timedelta(seconds=61, microseconds=123457))

    async def close(
        self, statistic_id: str = TOTAL, *, expect_row: bool | None = True
    ) -> dict[str, Any] | None:
        """Compile the running period, return its row and open the next one.

        An unavailable sensor may or may not get a row: pass `expect_row=None`.
        """
        await self.hass.async_block_till_done()
        await async_wait_recording_done(self.hass)
        begin = self.start + timedelta(minutes=5 * self.period)
        do_adhoc_statistics(self.hass, start=begin)
        await async_wait_recording_done(self.hass)
        rows = await self.rows(statistic_id)
        found = [(row["start"], row["sum"]) for row in rows]
        newest = rows[-1] if rows else None
        has_row = newest is not None and newest["start"] == begin.timestamp()
        assert expect_row is None or has_row is expect_row, (self.period, found)
        self.period += 1
        self.freezer.move_to(
            self.start + timedelta(minutes=5 * self.period, microseconds=654321)
        )
        return newest

    async def rows(self, statistic_id: str = TOTAL) -> list[dict[str, Any]]:
        """Return every recorded row."""
        result = await self.hass.async_add_executor_job(
            statistics_during_period,
            self.hass,
            self.start,
            None,
            {statistic_id},
            "5minute",
            None,
            {"sum", "state", "last_reset", "change"},
        )
        return result.get(statistic_id, [])


async def _save(hass: HomeAssistant, freezer: Any) -> None:
    """Run the delayed saves. A final write event would also stop the recorder."""
    freezer.tick(timedelta(seconds=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


async def _setup(hass: HomeAssistant, freezer: Any):
    assert await async_setup_component(hass, "sensor", {})
    recording = Recording(hass, freezer)
    entry, area_id, _lamp = await _house(hass)
    return recording, entry, area_id


async def _read(hass: HomeAssistant, value: float) -> None:
    _meter(hass, value)
    await hass.async_block_till_done()


async def _add_again(hass: HomeAssistant, area_id: str, reading: float) -> None:
    """Delete, add with the same Area ID, enable energy while the meter shows a value."""
    assert not await async_delete_area(hass, area_id)
    assert (await async_create_area(hass, area_id, {}))[0]
    await hass.async_block_till_done()
    await _with_trackers(hass, area_id, reading)


async def _existing_area(hass: HomeAssistant, area_id: str) -> None:
    """Enable energy as recorded before the update: total 0, no cycle."""
    await Store(hass, 1, f"energy_aggregate.{area_id}").async_save(
        {"total": 0.0, "sources": {}}
    )
    await _with_trackers(hass, area_id, 0)


def _total(hass: HomeAssistant, entity_id: str = TOTAL) -> float:
    return float(hass.states.get(entity_id).state)


async def test_statistics_across_generations_reload_restart_and_meter_reset(
    hass: HomeAssistant, freezer
) -> None:
    """The sum only grows by what the meter measured while an Area counted it."""
    recording, entry, area_id = await _setup(hass, freezer)
    registry = er.async_get(hass)

    # An existing Area with 600 kWh.
    await _existing_area(hass, area_id)
    await _read(hass, 600)
    row = await recording.close()
    assert (_total(hass), row["sum"], row.get("last_reset")) == (600, 600, None)
    unique_id = registry.async_get(TOTAL).unique_id
    first = _record(entry, area_id)["id"]

    # Added again: counts from 0 although the meter already shows 600.
    await _add_again(hass, area_id, 600)
    second = dict(_record(entry, area_id))
    row = await recording.close()
    created = datetime.fromisoformat(second["created_at"]).timestamp()
    assert (_total(hass), row["sum"]) == (0, 600)
    assert row["last_reset"] == pytest.approx(created, abs=1e-5)
    assert registry.async_get(TOTAL).unique_id == unique_id

    await _read(hass, 605)
    assert (await recording.close())["sum"] == 605
    assert _total(hass) == 5

    # Reload and restart change nothing, also over a period boundary.
    await _save(hass, freezer)
    await _reload(hass, entry)
    assert (await recording.close())["sum"] == 605
    await _save(hass, freezer)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert (await recording.close())["sum"] == 605
    assert _total(hass) == 5

    # The meter starts again at 0 and counts 2.
    await _read(hass, 2)
    assert (await recording.close())["sum"] == 607
    assert _total(hass) == 7

    # A third generation of the same Area ID.
    await _save(hass, freezer)
    await _add_again(hass, area_id, 2)
    third = dict(_record(entry, area_id))
    assert (await recording.close())["sum"] == 607
    await _read(hass, 4)
    assert (await recording.close())["sum"] == 609
    assert _total(hass) == 2
    await _save(hass, freezer)

    rows = await recording.rows()
    assert [row["sum"] for row in rows] == [600, 600, 605, 605, 605, 607, 607, 609]
    # The first row is the zero point of the statistic; no change is ever negative.
    assert [row["change"] for row in rows][1:] == [0, 5, 0, 0, 2, 0, 2]
    # Each generation keeps its own stored total.
    for key, total in (
        (f"energy_aggregate.{area_id}", 600),
        (f"energy_aggregate.{area_id}.{second['id']}", 7),
        (f"energy_aggregate.{area_id}.{third['id']}", 2),
    ):
        assert (await Store(hass, 1, key).async_load())["total"] == total
    assert len({first, second["id"], third["id"]}) == 3


async def test_a_source_that_appears_later_is_only_a_baseline(
    hass: HomeAssistant, freezer
) -> None:
    """A meter that is unavailable when the Area is added books nothing."""
    recording, _entry, area_id = await _setup(hass, freezer)
    await _with_trackers(hass, area_id, 0)
    await _read(hass, 600)
    await recording.close()

    await _add_again(hass, area_id, "unavailable")
    await _read(hass, 600)
    assert (await recording.close())["sum"] == 600
    assert _total(hass) == 0
    await _read(hass, 603)
    assert (await recording.close())["sum"] == 603


async def test_a_renamed_sensor_keeps_its_statistic(
    hass: HomeAssistant, freezer
) -> None:
    """Home Assistant restores the chosen entity ID, so the statistic continues."""
    renamed = "sensor.hall_energy"
    recording, _entry, area_id = await _setup(hass, freezer)
    await _with_trackers(hass, area_id, 0)
    er.async_get(hass).async_update_entity(TOTAL, new_entity_id=renamed)
    await hass.async_block_till_done()
    await _read(hass, 600)
    await recording.close(renamed)

    await _add_again(hass, area_id, 600)
    await _read(hass, 605)
    row = await recording.close(renamed)

    assert hass.states.get(TOTAL) is None
    assert row["sum"] == 605


async def test_a_meta_area_is_not_shifted_by_adding_a_member_again(
    hass: HomeAssistant, freezer
) -> None:
    """The Global total counts what its member counts, never a drop or a jump."""
    recording, _entry, area_id = await _setup(hass, freezer)
    await _with_trackers(hass, area_id, 0)
    assert (await async_create_meta_area(hass, "global"))[0]
    assert not await async_update_area(
        hass,
        "global",
        {
            "features": {
                "aggregates": {
                    "aggregates_min_entities": 1,
                    "aggregates_sensor_device_classes": ["energy"],
                }
            }
        },
    )
    await hass.async_block_till_done()
    meta = "sensor.adaptive_areas_aggregates_global_aggregate_energy"
    await _read(hass, 600)
    before = (await recording.close(meta))["sum"]
    total = _total(hass, meta)

    await _save(hass, freezer)
    await _add_again(hass, area_id, 600)
    assert (await recording.close(meta))["sum"] == before
    assert _total(hass, meta) == total
    await _read(hass, 605)
    assert (await recording.close(meta))["sum"] == before + 5
    assert _total(hass, meta) == total + 5


async def test_an_existing_area_starts_no_new_cycle(
    hass: HomeAssistant, freezer
) -> None:
    """Reload and restart keep total, sum and a statistic without `last_reset`."""
    recording, entry, area_id = await _setup(hass, freezer)
    await _existing_area(hass, area_id)
    await _read(hass, 600)
    await recording.close()

    await _save(hass, freezer)
    await _reload(hass, entry)
    await recording.close()
    await _save(hass, freezer)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await recording.close()
    await _read(hass, 601)
    await recording.close()

    rows = await recording.rows()
    assert [row["sum"] for row in rows] == [600, 600, 600, 601]
    assert [row.get("last_reset") for row in rows] == [None] * 4
    assert "last_reset" not in hass.states.get(TOTAL).attributes
