"""`off` means absence was detected; without usable information presence is unknown."""

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import floor_registry as fr

from custom_components.adaptive_areas.dashboard import (
    _presence_state,
    _source_coverage,
)
from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    _area_config,
    _devices,
    _enable,
    _global_entry,
    _lux,
    _meta_config,
    _motion,
    _record_calls,
    _reload,
    _setup,
    _switch,
)

PREFIX = "binary_sensor.adaptive_areas_presence_tracking_"
HALL = f"{PREFIX}hall_area_state"
BATH = f"{PREFIX}bath_area_state"
FLOOR = f"{PREFIX}ground_area_state"


async def _house(hass: HomeAssistant):
    await _lux(hass, DARK_LUX)
    floor = fr.async_get(hass).async_create("Ground")
    areas, ids = {}, {}
    for name in ("Hall", "Bath"):
        area = ar.async_get(hass).async_create(name)
        ar.async_get(hass).async_update(area.id, floor_id=floor.floor_id)
        ids[name.lower()] = area.id
    lamps, motions = await _devices(hass, ["hall", "bath"], ids)
    for name, lamp, motion in zip(ids, lamps, motions, strict=True):
        areas[ids[name]] = _area_config(
            ids[name], name.title(), lamp, motion, clear_timeout=0
        )
    areas[floor.floor_id] = {
        **_meta_config(floor.floor_id, "Ground"),
        "clear_timeout": 0,
    }
    entry = _global_entry(areas)
    await _setup(hass, entry)
    return entry, dict(zip(ids, motions, strict=True))


async def _set(hass: HomeAssistant, entity_id: str, state: str) -> None:
    hass.states.async_set(entity_id, state, {"device_class": "motion"})
    await hass.async_block_till_done()
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, entity_id: str = HALL) -> str:
    return hass.states.get(entity_id).state


async def test_usable_inactive_sources_are_off(hass: HomeAssistant) -> None:
    """Absence that was measured stays `off`, in the Area and the floor."""
    await _house(hass)

    assert [_state(hass, e) for e in (HALL, BATH, FLOOR)] == [STATE_OFF] * 3


@pytest.mark.parametrize("lost", [STATE_UNAVAILABLE, STATE_UNKNOWN])
async def test_no_usable_source_is_unknown(hass: HomeAssistant, lost: str) -> None:
    """Losing every source makes presence unknown, and recovery makes it off."""
    _entry, motions = await _house(hass)

    await _set(hass, motions["hall"], lost)

    assert _state(hass) == STATE_UNKNOWN
    assert _state(hass, BATH) == STATE_OFF
    assert _state(hass, FLOOR) == STATE_UNKNOWN
    floor = hass.states.get(FLOOR).attributes
    assert floor["clear_area_count"] == 1

    await _set(hass, motions["hall"], STATE_OFF)
    assert _state(hass) == STATE_OFF
    assert _state(hass, FLOOR) == STATE_OFF


async def test_an_occupied_member_outweighs_unknown(hass: HomeAssistant) -> None:
    """Detected presence is `on`, whatever the other member knows."""
    _entry, motions = await _house(hass)
    await _set(hass, motions["hall"], STATE_UNAVAILABLE)

    await _motion(hass, motions["bath"], STATE_ON)
    assert _state(hass, FLOOR) == STATE_ON

    await _motion(hass, motions["bath"], STATE_OFF)
    assert _state(hass, FLOOR) == STATE_UNKNOWN


async def test_a_reload_without_usable_sources(hass: HomeAssistant) -> None:
    """Unknown is not restored as a detected absence or presence."""
    entry, motions = await _house(hass)
    await _set(hass, motions["hall"], STATE_UNAVAILABLE)

    await _reload(hass, entry)

    assert _state(hass) == STATE_UNKNOWN
    assert _state(hass, FLOOR) == STATE_UNKNOWN


async def test_unknown_switches_no_light_on(hass: HomeAssistant) -> None:
    """Neither losing nor regaining a source lights a lamp."""
    entry, motions = await _house(hass)
    await _enable(hass, _switch("hall"))
    calls = _record_calls(hass)

    await _set(hass, motions["hall"], STATE_UNAVAILABLE)
    await _reload(hass, entry)
    await _set(hass, motions["hall"], STATE_OFF)

    assert not [call for call in calls if call[0] == "turn_on"]


@pytest.mark.parametrize(
    "features",
    [
        {"presence_hold": {}},
        {"ble_trackers": {"ble_tracker_entities": ["sensor.ble"]}},
        {"aggregates": {}, "wasp_in_a_box": {}},
    ],
    ids=["presence_hold", "ble", "wasp"],
)
async def test_a_generated_source_does_not_measure_absence(
    hass: HomeAssistant, features: dict
) -> None:
    """A switch or derived sensor that is off cannot replace a lost sensor."""
    hall = ar.async_get(hass).async_create("Hall")
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    hass.states.async_set("sensor.ble", STATE_UNAVAILABLE)
    config = _area_config(
        hall.id, "Hall", lamp, motion, clear_timeout=0, features=features
    )
    entry = _global_entry({hall.id: config})
    await _setup(hass, entry)
    assert _state(hass) == STATE_OFF

    await _set(hass, motion, STATE_UNAVAILABLE)

    assert _state(hass) == STATE_UNKNOWN
    area = entry.runtime_data.areas[hall.id]
    coverage = _source_coverage(hass, area.get_presence_sensors())
    assert _presence_state(hass, area, coverage) == "unknown"


async def test_a_usable_ble_sensor_measures_absence(hass: HomeAssistant) -> None:
    """The BLE monitor counts through the sensors it reads."""
    hall = ar.async_get(hass).async_create("Hall")
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    hass.states.async_set("sensor.ble", "kitchen")
    features = {"ble_trackers": {"ble_tracker_entities": ["sensor.ble"]}}
    config = _area_config(
        hall.id, "Hall", lamp, motion, clear_timeout=0, features=features
    )
    await _setup(hass, _global_entry({hall.id: config}))

    await _set(hass, motion, STATE_UNAVAILABLE)

    assert _state(hass) == STATE_OFF
