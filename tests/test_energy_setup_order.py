"""Stored energy baselines do not depend on the order in which Areas start.

A source can be readable late when its integration loads after Adaptive Areas. The
meters here are registered (the registry survives a restart) while their state is
missing, as it is before their integration is up. Barriers are `asyncio.Event`s.
"""

import asyncio

from homeassistant.core import HomeAssistant
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers.storage import Store
import pytest

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_create_meta_area,
    async_update_area,
)
from tests.helpers import async_settle_meta_area_reloads
from tests.test_area_data_generations import FEATURES
from tests.test_area_lifecycle import _house
from tests.test_energy_late_source_statistics import _reading, _source
from tests.test_global_entry_lifecycle import _reload
from tests.test_meta_energy_late_source import FEATURES as META_FEATURES, META

HALL = "sensor.adaptive_areas_aggregates_hall_aggregate_energy"
CELLAR = "sensor.adaptive_areas_aggregates_cellar_aggregate_energy"


def _value(hass: HomeAssistant, entity_id: str) -> float:
    return float(hass.states.get(entity_id).state)


async def _flush(hass: HomeAssistant) -> None:
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()


async def _house_with_two_areas(hass: HomeAssistant):
    """Hall and Cellar with two energy meters each, and Global; all counted 2 kWh."""
    entry, hall, _lamp = await _house(hass)
    cellar = ar.async_get(hass).async_create("Cellar").id
    assert (await async_create_area(hass, cellar, {}))[0]
    await hass.async_block_till_done()
    meters = {
        "h1": _source(hass, hall, "meter_h1"),
        "h2": _source(hass, hall, "meter_h2"),
        "c1": _source(hass, cellar, "meter_c1"),
        "c2": _source(hass, cellar, "meter_c2"),
    }
    for meter in meters.values():
        _reading(hass, meter, 5)
    for area_id in (hall, cellar):
        assert not await async_update_area(hass, area_id, {"features": FEATURES})
    assert (await async_create_meta_area(hass, "global"))[0]
    assert not await async_update_area(hass, "global", {"features": META_FEATURES})
    await hass.async_block_till_done()
    for meter in meters.values():
        _reading(hass, meter, 6)
    await hass.async_block_till_done()
    assert [_value(hass, e) for e in (HALL, CELLAR, META)] == [2, 2, 4]
    return entry, meters


def _vanish(hass: HomeAssistant, *meters: str) -> None:
    """Remove the state of meters whose integration is not up yet."""
    for meter in meters:
        hass.states.async_remove(meter)


async def test_global_entry_with_several_areas_counts_late_sources_once(
    hass: HomeAssistant,
) -> None:
    """Two member aggregates and a Meta Area; one source per Area starts late."""
    entry, meters = await _house_with_two_areas(hass)
    await _flush(hass)
    _vanish(hass, meters["h2"], meters["c2"])
    await _reload(hass, entry)
    assert [_value(hass, e) for e in (HALL, CELLAR, META)] == [2, 2, 4]

    _reading(hass, meters["h1"], 7)
    _reading(hass, meters["c1"], 7)
    await hass.async_block_till_done()
    assert [_value(hass, e) for e in (HALL, CELLAR, META)] == [3, 3, 6]

    # The late sources consumed 3 and 2 kWh (6 -> 9 and 6 -> 8) while they were away.
    _reading(hass, meters["h2"], 9)
    _reading(hass, meters["c2"], 8)
    await hass.async_block_till_done()
    expected = [6, 5, 11]
    assert [_value(hass, e) for e in (HALL, CELLAR, META)] == expected
    for entity_id in (HALL, CELLAR, META):
        assert hass.states.get(entity_id).attributes["tracked_source_count"] >= 2

    # Reload and restart change nothing and count nothing twice.
    await _flush(hass)
    await _reload(hass, entry)
    assert [_value(hass, e) for e in (HALL, CELLAR, META)] == expected
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert [_value(hass, e) for e in (HALL, CELLAR, META)] == expected
    assert hass.states.get(META).attributes["source_count"] == 2


async def test_a_meta_area_built_before_its_member_converges(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Hold the Hall aggregate back until Global is up, then let both finish."""
    entry, meters = await _house_with_two_areas(hass)
    await _flush(hass)
    _vanish(hass, meters["h2"])
    gate = asyncio.Event()
    entered = asyncio.Event()
    original = Store.async_load

    async def load(store: Store):
        if (
            str(store.key).startswith("energy_aggregate.")
            and "global" not in str(store.key)
            and store.key.split(".")[1] != "cellar"
        ):
            entered.set()
            await gate.wait()
        return await original(store)

    monkeypatch.setattr(Store, "async_load", load)
    assert await hass.config_entries.async_unload(entry.entry_id)
    reload_task = hass.async_create_task(
        hass.config_entries.async_setup(entry.entry_id)
    )
    await asyncio.wait_for(entered.wait(), 5)
    await asyncio.sleep(0)
    # Global is set up while the Hall aggregate waits for its store: Meta before member.
    hall_state = hass.states.get(HALL)
    assert hall_state is None or hall_state.state in ("unavailable", "unknown")
    assert hass.states.get(META) is not None
    gate.set()
    assert await reload_task
    await hass.async_block_till_done()
    await async_settle_meta_area_reloads(hass)
    assert [_value(hass, e) for e in (HALL, META)] == [2, 4]

    # No manual reload: the Meta Area follows the member's late source.
    _reading(hass, meters["h1"], 7)
    await hass.async_block_till_done()
    assert [_value(hass, e) for e in (HALL, META)] == [3, 5]
    _reading(hass, meters["h2"], 9)  # 3 kWh while it was away
    await hass.async_block_till_done()
    assert [_value(hass, e) for e in (HALL, CELLAR, META)] == [6, 2, 8]
    assert hass.states.get(META).attributes["source_count"] == 2


@pytest.mark.parametrize("reverse", [False, True])
async def test_parallel_legacy_entries_keep_their_baselines(
    hass: HomeAssistant, reverse: bool
) -> None:
    """Two single-Area entries start together; one source of each starts late."""
    from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
    from homeassistant.helpers import entity_registry as er

    from custom_components.adaptive_areas.const import (
        CONF_AGGREGATES_MIN_ENTITIES,
        CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
        CONF_ENABLED_FEATURES,
        CONF_FEATURE_AGGREGATION,
        DOMAIN,
        AdaptiveConfigEntryVersion,
    )
    from tests.const import MockAreaIds
    from tests.helpers import (
        get_basic_config_entry_data,
        init_integration,
        setup_mock_entities,
    )
    from tests.test_energy_aggregate_unit import _meter
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    areas = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    # Readable at start: one meter per Area. Late: a registered meter without state.
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            MockAreaIds.KITCHEN: [_meter("plug_k", 5, "kWh")],
            MockAreaIds.LIVING_ROOM: [_meter("plug_l", 3, "kWh")],
        },
    )
    registry = er.async_get(hass)
    late = {
        MockAreaIds.KITCHEN: registry.async_get_or_create(
            "sensor",
            "test",
            "late_k",
            suggested_object_id="late_k",
            original_device_class="energy",
        ).entity_id,
        MockAreaIds.LIVING_ROOM: registry.async_get_or_create(
            "sensor",
            "test",
            "late_l",
            suggested_object_id="late_l",
            original_device_class="energy",
        ).entity_id,
    }
    stored = {
        MockAreaIds.KITCHEN: (10.0, 5.0, "sensor.plug_k"),
        MockAreaIds.LIVING_ROOM: (20.0, 3.0, "sensor.plug_l"),
    }
    for area, (total, kwh, plug) in stored.items():
        await Store(hass, 1, f"energy_aggregate.{area.value}").async_save(
            {
                "total": total,
                "sources": {
                    plug: {"last_value_kwh": kwh},
                    late[area]: {"last_value_kwh": kwh},
                },
            }
        )
    entries = []
    for area in areas:
        data = get_basic_config_entry_data(area)
        data[CONF_ENABLED_FEATURES] = {
            CONF_FEATURE_AGGREGATION: {
                CONF_AGGREGATES_MIN_ENTITIES: 1,
                CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["energy"],
            }
        }
        entries.append(
            MockConfigEntry(
                domain=DOMAIN,
                data=data,
                version=AdaptiveConfigEntryVersion.MAJOR,
                minor_version=AdaptiveConfigEntryVersion.MINOR,
            )
        )
    if reverse:
        entries.reverse()
    await init_integration(hass, entries, areas)

    started = asyncio.Event()
    started.set()  # both entries are loaded: the late integrations may report now
    await started.wait()
    area_registry = ar.async_get(hass)
    for area, entity_id in late.items():
        registry.async_update_entity(
            entity_id, area_id=area_registry.async_get_area_by_name(area.value).id
        )
    for area, kwh in ((MockAreaIds.KITCHEN, 8), (MockAreaIds.LIVING_ROOM, 7)):
        _reading(hass, late[area], kwh)
    await hass.async_block_till_done()
    kitchen = "sensor.adaptive_areas_aggregates_kitchen_aggregate_energy"
    living = "sensor.adaptive_areas_aggregates_living_room_aggregate_energy"
    # 3 kWh and 4 kWh were consumed since the stored readings.
    assert (_value(hass, kitchen), _value(hass, living)) == (13, 24)
    assert hass.states.get(kitchen).attributes["source_count"] == 2
    assert hass.states.get(living).attributes["source_count"] == 2
