"""A deleted and re-created Area does not take over the presence of its predecessor.

Found on HAOS: Home Assistant keeps the last state of a removed entity for seven days
and hands it to a new entity with the same entity ID. A reload or restart of an Area
that still exists must keep restoring.
"""

import pytest
from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import floor_registry as fr
from pytest_homeassistant_custom_component.common import mock_restore_cache

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_create_meta_area,
    async_delete_area,
)
from tests.test_global_entry_lifecycle import (
    BRIGHT_LUX,
    DARK_LUX,
    _advance,
    _area_config,
    _devices,
    _enable,
    _global_entry,
    _lux,
    _motion,
    _record_calls,
    _reload,
    _setup,
)

HALL = "binary_sensor.adaptive_areas_presence_tracking_hall_area_state"
FLOOR = "binary_sensor.adaptive_areas_presence_tracking_ground_area_state"
HOLD = "switch.adaptive_areas_presence_hold_hall"


async def _house(hass: HomeAssistant, **extra):
    """One Area with a motion sensor and a light, cleared two minutes after motion."""
    await _lux(hass, DARK_LUX)
    floor = fr.async_get(hass).async_create("Ground")
    hall = ar.async_get(hass).async_create("Hall")
    ar.async_get(hass).async_update(hall.id, floor_id=floor.floor_id)
    # The sensors are in no Home Assistant Area: only the stored selection uses them.
    (lamp, _), (motion, other) = await _devices(hass, ["hall", "other"])
    config = _area_config(
        hall.id, "Hall", lamp, motion, **{"clear_timeout": 2, **extra}
    )
    entry = _global_entry({hall.id: config})
    await _setup(hass, entry)
    return entry, hall.id, motion, other


async def _recreate(hass: HomeAssistant, area_id: str, **options) -> None:
    assert not await async_delete_area(hass, area_id)
    await hass.async_block_till_done()
    entry, errors = await async_create_area(
        hass, area_id, {"clear_timeout": 2, **options}
    )
    assert entry is not None, errors
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, entity_id: str) -> str:
    return hass.states.get(entity_id).state


@pytest.mark.parametrize("sources", ["same", "other", "none"])
@pytest.mark.parametrize("before", ["occupied", "clearing", "clear"])
async def test_recreated_area_starts_from_its_current_sources(
    hass: HomeAssistant, sources: str, before: str
) -> None:
    """Neither a stored occupancy nor a running clear timer is taken over."""
    _entry, area_id, motion, other = await _house(hass)
    if before != "clear":
        await _motion(hass, motion, STATE_ON)
        assert _state(hass, HALL) == STATE_ON
    if before == "clearing":
        await _motion(hass, motion, STATE_OFF)
        assert _state(hass, HALL) == STATE_ON
    calls = _record_calls(hass)
    include = {"same": [motion], "other": [other], "none": []}[sources]
    # With the same sensor still active the new Area is rightly occupied.
    expected = STATE_ON if sources == "same" and before == "occupied" else STATE_OFF

    if sources == "none":
        expected = STATE_UNKNOWN  # no presence source: nothing can tell

    await _recreate(hass, area_id, include_entities=include)

    assert _state(hass, HALL) == expected
    if sources == "none":
        assert hass.states.get(HALL).attributes["configured_source_count"] == 0
    if expected != STATE_ON:
        assert not [call for call in calls if call[0] == "turn_on"]
        # The old sensor of an Area that no longer uses it has no listener left.
        if sources != "same":
            await _motion(hass, motion, STATE_OFF)
            await _motion(hass, motion, STATE_ON)
            assert _state(hass, HALL) == expected
        await _advance(hass, 150)
        assert _state(hass, HALL) == expected


async def test_recreated_after_another_reload(hass: HomeAssistant) -> None:
    """A reload between deleting and creating changes nothing."""
    entry, area_id, motion, _other = await _house(hass)
    await _motion(hass, motion, STATE_ON)
    assert not await async_delete_area(hass, area_id)
    await _motion(hass, motion, STATE_OFF)
    await _reload(hass, entry)

    assert (await async_create_area(hass, area_id, {"clear_timeout": 2}))[0]
    await hass.async_block_till_done()

    assert _state(hass, HALL) == STATE_UNKNOWN
    assert hass.states.get(HALL).attributes["configured_source_count"] == 0


async def test_recreated_after_restart(hass: HomeAssistant) -> None:
    """The state stored before the restart belongs to the deleted Area."""
    mock_restore_cache(hass, [State(HALL, STATE_ON, {"states": ["occupied"]})])
    hall = ar.async_get(hass).async_create("Hall")
    await _setup(hass, _global_entry({}))

    assert (await async_create_area(hass, hall.id, {"clear_timeout": 2}))[0]
    await hass.async_block_till_done()

    assert _state(hass, HALL) == STATE_UNKNOWN
    assert hass.states.get(HALL).attributes["configured_source_count"] == 0


async def test_recreated_area_does_not_take_over_presence_hold(
    hass: HomeAssistant,
) -> None:
    """A held presence ends with the Area that held it."""
    _entry, area_id, _motion_id, _other = await _house(hass)
    hold = {"features": {"presence_hold": {}}}
    await _recreate(hass, area_id, **hold)
    await _enable(hass, HOLD)

    await _recreate(hass, area_id, **hold)

    assert _state(hass, HOLD) == STATE_OFF
    # Presence Hold alone measures nothing.
    assert _state(hass, HALL) == STATE_UNKNOWN


async def test_reload_of_an_existing_area_still_restores(
    hass: HomeAssistant, freezer
) -> None:
    """Occupancy, clear timeout and presence hold survive a reload."""
    entry, area_id, motion, _other = await _house(hass)
    await _motion(hass, motion, STATE_ON)
    await _motion(hass, motion, STATE_OFF)
    await _reload(hass, entry)
    assert _state(hass, HALL) == STATE_ON
    # The clock has to move: the timeout ends at its deadline, not when a timer fires.
    freezer.tick(150)
    await _advance(hass, 0)
    assert _state(hass, HALL) == STATE_OFF

    hold = {"features": {"presence_hold": {}}}
    await _recreate(hass, area_id, **hold)
    await _enable(hass, HOLD)
    await _reload(hass, entry)
    assert _state(hass, HOLD) == STATE_ON


async def test_restart_of_an_existing_area_still_restores(
    hass: HomeAssistant,
) -> None:
    """A registered Area keeps its stored occupancy over a restart."""
    entry, _area_id, _motion_id, _other = await _house(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    mock_restore_cache(hass, [State(HALL, STATE_ON, {"states": ["occupied"]})])

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _state(hass, HALL) == STATE_ON


async def test_recreated_meta_area_starts_from_its_members(
    hass: HomeAssistant,
) -> None:
    """A re-created floor Meta Area takes nothing over from the removed one."""
    _entry, _area_id, motion, _other = await _house(hass, clear_timeout=0)
    await _lux(hass, BRIGHT_LUX)
    assert (await async_create_meta_area(hass, "ground"))[0]
    await hass.async_block_till_done()
    await _motion(hass, motion, STATE_ON)
    assert _state(hass, FLOOR) == STATE_ON
    assert "occupied" in hass.states.get(FLOOR).attributes["states"]
    assert not await async_delete_area(hass, "ground")
    await _motion(hass, motion, STATE_OFF)
    assert _state(hass, HALL) == STATE_OFF

    assert (await async_create_meta_area(hass, "ground"))[0]
    await hass.async_block_till_done()

    assert _state(hass, FLOOR) == STATE_OFF
    # A restored occupancy would end here as a vacancy that never happened.
    assert hass.states.get(FLOOR).attributes["last_cleared"] is None


async def test_a_disabled_entry_is_not_a_new_area(hass: HomeAssistant) -> None:
    """Disabling disables the devices; they still stand for their Areas."""
    entry, _area_id, motion, _other = await _house(hass)
    await _motion(hass, motion, STATE_ON)
    await _motion(hass, motion, STATE_OFF)
    await hass.config_entries.async_set_disabled_by(
        entry.entry_id, ConfigEntryDisabler.USER
    )
    await hass.async_block_till_done()

    await hass.config_entries.async_set_disabled_by(entry.entry_id, None)
    await hass.async_block_till_done()

    assert _state(hass, HALL) == STATE_ON
