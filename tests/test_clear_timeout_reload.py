"""A running clear timeout keeps its deadline over a reload or restart.

Found on HAOS and in the analysis: every reload started the full timeout again, and the
first unrelated evaluation afterwards (a brightness change) could end it at once.

The clear timeout is two minutes. `clear_at` is the deadline the presence sensor
publishes and stores.
"""

from datetime import timedelta

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import floor_registry as fr
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from tests.test_global_entry_lifecycle import (
    BRIGHT_LUX,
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

HALL = "binary_sensor.adaptive_areas_presence_tracking_hall_area_state"
FLOOR = "binary_sensor.adaptive_areas_presence_tracking_ground_area_state"


async def _house(hass: HomeAssistant, *, timeout: int = 2, meta: int | None = None):
    await _lux(hass, DARK_LUX)
    floor = fr.async_get(hass).async_create("Ground")
    hall = ar.async_get(hass).async_create("Hall")
    ar.async_get(hass).async_update(hall.id, floor_id=floor.floor_id)
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    areas = {
        hall.id: _area_config(hall.id, "Hall", lamp, motion, clear_timeout=timeout)
    }
    if meta is not None:
        areas[floor.floor_id] = {
            **_meta_config(floor.floor_id, "Ground"),
            "clear_timeout": meta,
        }
    entry = _global_entry(areas)
    await _setup(hass, entry)
    return entry, motion, lamp


async def _restart_with(hass: HomeAssistant, clear_at) -> None:
    """Set up an existing Area again with a stored occupancy and deadline."""
    entry, _motion_id, _lamp = await _house(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    mock_restore_cache(
        hass,
        [
            State(
                HALL,
                STATE_ON,
                {"states": ["occupied"], "clear_at": clear_at.isoformat()},
            )
        ],
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def _occupy_and_leave(hass: HomeAssistant, motion: str) -> None:
    await _motion(hass, motion, STATE_ON)
    await _motion(hass, motion, STATE_OFF)


async def _pass(hass: HomeAssistant, freezer, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def _state(hass: HomeAssistant, entity_id: str = HALL) -> str:
    return hass.states.get(entity_id).state


def _deadline(hass: HomeAssistant, entity_id: str = HALL):
    value = hass.states.get(entity_id).attributes["clear_at"]
    return None if value is None else dt_util.parse_datetime(value)


def _off_by(hass: HomeAssistant, expected, entity_id: str = HALL) -> bool:
    return abs((_deadline(hass, entity_id) - expected).total_seconds()) < 1


@pytest.mark.parametrize("after", [[30], [119], [10, 20, 30, 40]])
async def test_reload_keeps_the_deadline(
    hass: HomeAssistant, freezer, after: list[int]
) -> None:
    """One or several reloads leave only the remaining time."""
    entry, motion, _lamp = await _house(hass)
    await _occupy_and_leave(hass, motion)
    deadline = _deadline(hass)
    for seconds in after:
        await _pass(hass, freezer, seconds)
        await _reload(hass, entry)
        assert _state(hass) == STATE_ON
        assert _off_by(hass, deadline)

    await _pass(hass, freezer, 120 - sum(after) - 0.5)
    assert _state(hass) == STATE_ON
    await _pass(hass, freezer, 1.5)
    assert _state(hass) == STATE_OFF


async def test_reload_after_the_deadline_clears(hass: HomeAssistant, freezer) -> None:
    """A deadline that passed while unloaded is not started again."""
    entry, motion, _lamp = await _house(hass)
    await _occupy_and_leave(hass, motion)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    await _pass(hass, freezer, 200)
    calls = _record_calls(hass)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _pass(hass, freezer, 0.5)

    assert _state(hass) == STATE_OFF
    assert not [call for call in calls if call[0] == "turn_on"]


@pytest.mark.parametrize("change", ["brightness", "color"])
@pytest.mark.parametrize("reloaded", [True, False])
async def test_unrelated_changes_do_not_move_the_deadline(
    hass: HomeAssistant, freezer, change: str, reloaded: bool
) -> None:
    """Neither brightness nor a lamp's colour ends or extends the timeout."""
    entry, motion, lamp = await _house(hass)
    await _occupy_and_leave(hass, motion)
    deadline = _deadline(hass)
    await _pass(hass, freezer, 30)
    if reloaded:
        await _reload(hass, entry)
    await _pass(hass, freezer, 5)

    if change == "brightness":
        await _lux(hass, BRIGHT_LUX)
    else:
        hass.states.async_set(lamp, STATE_ON, {"hs_color": (120.0, 50.0)})
        await hass.async_block_till_done()

    assert _state(hass) == STATE_ON
    assert _off_by(hass, deadline)


async def test_unavailable_source_does_not_end_the_timeout_early(
    hass: HomeAssistant, freezer
) -> None:
    """The same happened without a reload when the only sensor became unavailable."""
    _entry, motion, _lamp = await _house(hass)
    await _motion(hass, motion, STATE_ON)
    await _motion(hass, motion, STATE_UNAVAILABLE)
    await _pass(hass, freezer, 5)

    await _lux(hass, BRIGHT_LUX)

    assert _state(hass) == STATE_ON
    await _pass(hass, freezer, 116)
    assert _state(hass) == STATE_OFF


async def test_source_unavailable_during_the_reload(
    hass: HomeAssistant, freezer
) -> None:
    """The stored deadline stays valid without a usable source."""
    entry, motion, _lamp = await _house(hass)
    await _occupy_and_leave(hass, motion)
    deadline = _deadline(hass)
    await _pass(hass, freezer, 30)
    hass.states.async_set(motion, STATE_UNAVAILABLE)

    await _reload(hass, entry)

    assert _state(hass) == STATE_ON
    assert _off_by(hass, deadline)


@pytest.mark.parametrize("reloaded", [True, False])
async def test_a_recovering_source_does_not_restart_the_timeout(
    hass: HomeAssistant, freezer, reloaded: bool
) -> None:
    """Coming back as inactive is not new activity."""
    entry, motion, _lamp = await _house(hass)
    await _occupy_and_leave(hass, motion)
    deadline = _deadline(hass)
    await _pass(hass, freezer, 20)
    hass.states.async_set(motion, STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    if reloaded:
        await _reload(hass, entry)

    await _motion(hass, motion, STATE_OFF)

    assert _state(hass) == STATE_ON
    assert _off_by(hass, deadline)


async def test_motion_again_starts_a_new_timeout(hass: HomeAssistant, freezer) -> None:
    """An active source after the reload ends the old deadline."""
    entry, motion, _lamp = await _house(hass)
    await _occupy_and_leave(hass, motion)
    await _pass(hass, freezer, 30)
    await _reload(hass, entry)

    await _motion(hass, motion, STATE_ON)
    assert _deadline(hass) is None
    await _pass(hass, freezer, 200)
    assert _state(hass) == STATE_ON
    await _motion(hass, motion, STATE_OFF)

    assert _off_by(hass, dt_util.utcnow() + timedelta(seconds=120))


async def test_restart_uses_the_stored_deadline(hass: HomeAssistant, freezer) -> None:
    """After a restart only the stored remainder runs."""
    await _restart_with(hass, dt_util.utcnow() + timedelta(seconds=45))

    await _pass(hass, freezer, 44)
    assert _state(hass) == STATE_ON
    await _pass(hass, freezer, 2)
    assert _state(hass) == STATE_OFF


async def test_a_stored_deadline_never_exceeds_the_configured_timeout(
    hass: HomeAssistant, freezer
) -> None:
    """A shortened timeout or a clock jump cannot keep the Area occupied for long."""
    await _restart_with(hass, dt_util.utcnow() + timedelta(hours=1))

    await _pass(hass, freezer, 121)
    assert _state(hass) == STATE_OFF


async def test_without_a_clear_timeout(hass: HomeAssistant, freezer) -> None:
    """Timeout 0 stays immediate, also over a reload."""
    entry, motion, _lamp = await _house(hass, timeout=0)
    await _occupy_and_leave(hass, motion)
    await _pass(hass, freezer, 0.5)
    assert _state(hass) == STATE_OFF

    await _reload(hass, entry)
    assert _state(hass) == STATE_OFF


async def test_meta_area_keeps_its_deadline(hass: HomeAssistant, freezer) -> None:
    """A floor with its own timeout does not start over on a reload."""
    entry, motion, _lamp = await _house(hass, timeout=0, meta=2)
    await _occupy_and_leave(hass, motion)
    await _pass(hass, freezer, 0.5)
    deadline = _deadline(hass, FLOOR)
    await _pass(hass, freezer, 30)

    await _reload(hass, entry)

    assert _state(hass, FLOOR) == STATE_ON
    assert _off_by(hass, deadline, FLOOR)
    await _pass(hass, freezer, 91)
    assert _state(hass, FLOOR) == STATE_OFF


async def test_meta_area_deadline_ignores_unrelated_child_updates(
    hass: HomeAssistant, freezer
) -> None:
    """A child that only changes its attributes does not restart the floor."""
    _entry, motion, _lamp = await _house(hass, timeout=0, meta=2)
    await _occupy_and_leave(hass, motion)
    await _pass(hass, freezer, 0.5)
    deadline = _deadline(hass, FLOOR)
    await _pass(hass, freezer, 30)

    await _lux(hass, BRIGHT_LUX)

    assert _state(hass, FLOOR) == STATE_ON
    assert _off_by(hass, deadline, FLOOR)


async def test_one_timer_and_no_light_command(hass: HomeAssistant, freezer) -> None:
    """Reloads leave one running timer, no listener behind and switch nothing early."""
    entry, motion, _lamp = await _house(hass)
    await _enable(hass, _switch("hall"))
    await _occupy_and_leave(hass, motion)
    listeners = None
    for _ in range(3):
        await _pass(hass, freezer, 10)
        await _reload(hass, entry)
        count = sum(hass.bus.async_listeners().values())
        assert listeners in (None, count)
        listeners = count
    calls = _record_calls(hass)
    writes = []
    hass.bus.async_listen(
        "state_changed",
        lambda event: writes.append(event) if event.data["entity_id"] == HALL else None,
    )

    await _pass(hass, freezer, 80)
    assert not calls
    await _pass(hass, freezer, 15)

    assert _state(hass) == STATE_OFF
    assert not [call for call in calls if call[0] == "turn_on"]
    await hass.async_block_till_done()
    assert (
        len(
            [
                e
                for e in writes
                if e.data["old_state"].state != e.data["new_state"].state
            ]
        )
        == 1
    )
