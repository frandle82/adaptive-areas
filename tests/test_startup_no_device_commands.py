"""Fan, media player and switch group control send nothing while Home Assistant starts.

AGENTS.md ("Home Assistant principles"): during setup and start-up no automatic control action
changes a device. Events of that phase are not replayed as commands; the next regular state
change decides again. (Climate control: `tests/test_climate_startup.py`; light groups have
their own start-up check, `_startup_over`.)
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.const import STATE_OFF, STATE_ON, UnitOfTemperature
from homeassistant.core import CoreState, HomeAssistant

from tests.test_switch_group_configuration import (  # noqa: F401  (fixtures)
    KITCHEN,
    entries_fixture,
)
from tests.test_switch_group_shared_between_areas import TURN_ON_A, build
from tests.test_switch_group_timing import devices_fixture  # noqa: F401
from tests.test_unknown_presence_guard_fan_media import (
    _fan_running,
    _hot,
    _house,
    _motion,
    _offs,
    _record,
    _wait,
    TEMPERATURE,
)


async def test_fan_control_waits_for_the_start(hass: HomeAssistant) -> None:
    """A hot and occupied Area at the start switches the fan on only after the start."""
    await _house(hass, fan=True)
    calls = _record(hass, FAN_DOMAIN)
    hass.set_state(CoreState.starting)

    await _hot(hass)
    await _motion(hass, STATE_ON)
    assert calls == []

    hass.set_state(CoreState.running)
    await _motion(hass, STATE_OFF)
    await _motion(hass, STATE_ON)
    assert calls == []  # the start-up events are not replayed
    await hass.async_block_till_done()
    hass.states.async_set(  # a regular state change decides again
        TEMPERATURE, "70", {"unit_of_measurement": UnitOfTemperature.CELSIUS}
    )
    await hass.async_block_till_done()
    own = [s for s, targets in calls if any(".adaptive_areas_" in t for t in targets)]
    assert own == ["turn_on"]  # the group's members follow from it


async def test_fan_control_clear_waits_for_the_start(
    hass: HomeAssistant, freezer: Any
) -> None:
    """A running fan is not switched off by a clear that happens during the start."""
    calls = await _fan_running(hass)
    hass.set_state(CoreState.starting)

    await _motion(hass, STATE_OFF)
    await _wait(hass, freezer, 70)

    assert _offs(calls) == 0


async def test_media_player_control_waits_for_the_start(
    hass: HomeAssistant, freezer: Any
) -> None:
    """A clear during the start does not switch the players off; a later one does."""
    await _house(hass, media=True)
    calls = _record(hass, MEDIA_PLAYER_DOMAIN)
    hass.set_state(CoreState.starting)

    await _motion(hass, STATE_ON)
    await _motion(hass, STATE_OFF)
    await _wait(hass, freezer, 70)
    assert _offs(calls) == 0

    hass.set_state(CoreState.running)
    await _motion(hass, STATE_ON)
    await _motion(hass, STATE_OFF)
    await _wait(hass, freezer, 70)
    assert _offs(calls) == 1


async def test_switch_groups_wait_for_the_start(hass, entries, devices) -> None:
    """An Area that is occupied during the start switches nothing until it has started."""
    house = await build(hass, entries, devices, TURN_ON_A, {}, ())
    hass.set_state(CoreState.starting)

    await house.occupy(KITCHEN)
    assert house.sent("a") == []
    assert house.state("a") == [STATE_OFF]

    hass.set_state(CoreState.running)
    await house.occupy(KITCHEN, occupied=False)
    await house.occupy(KITCHEN)
    assert house.sent("a") == [STATE_ON]
