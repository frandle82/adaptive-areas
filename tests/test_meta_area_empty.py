"""A Meta Area without members is unknown at once, whatever it remembered."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import floor_registry as fr
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.adaptive_areas.const import CONF_AREAS
from custom_components.adaptive_areas.dashboard import build_area_summary

from tests.test_global_entry_lifecycle import (
    BRIGHT_LUX,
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
from tests.test_meta_area_management import _meta, _presence

META = "ground"


async def _house(hass: HomeAssistant, timeout: int, *, light_groups: bool = False):
    """Set up a floor Meta Area with two members, Hall and Den."""
    await _lux(hass, BRIGHT_LUX)
    fr.async_get(hass).async_create("Ground")
    areas = ar.async_get(hass)
    hall = areas.async_create("Hall", floor_id=META)
    den = areas.async_create("Den", floor_id=META)
    (lamp_h, lamp_d), (motion_h, motion_d) = await _devices(
        hass, ["hall", "den"], {"hall": hall.id, "den": den.id}
    )
    meta = {**_meta_config(META, "Ground"), "clear_timeout": timeout}
    if light_groups:
        meta["features"] = {"light_groups": {}}
    entry = _global_entry(
        {
            hall.id: _area_config(hall.id, "Hall", lamp_h, motion_h),
            den.id: _area_config(den.id, "Den", lamp_d, motion_d),
            META: meta,
        }
    )
    await _setup(hass, entry)
    return entry, (motion_h, motion_d)


async def _set_floor(hass: HomeAssistant, entry, floor_id, *area_ids) -> None:
    for area_id in area_ids:
        ar.async_get(hass).async_update(area_id, floor_id=floor_id)
    await hass.async_block_till_done()
    await _reload(hass, entry)


async def _advance(hass: HomeAssistant, freezer, minutes: float) -> None:
    freezer.tick(timedelta(minutes=minutes))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


def _watch(hass: HomeAssistant) -> list[str]:
    """Record every state the Meta presence sensor publishes."""
    seen: list[str] = []

    @callback
    def _record(event) -> None:
        if event.data["entity_id"] == _presence(META) and event.data["new_state"]:
            seen.append(event.data["new_state"].state)

    hass.bus.async_listen("state_changed", _record)
    return seen


def _assert_empty(hass: HomeAssistant, entry) -> None:
    state = hass.states.get(_presence(META))
    assert state.state == STATE_UNKNOWN
    assert state.attributes["states"] == []
    assert state.attributes["clear_at"] is None
    assert state.attributes["occupied_since"] is None
    summary = build_area_summary(hass, _meta(hass, entry, META))
    assert (summary["members"], summary["presence"]["state"]) == ([], "unknown")
    assert summary["occupied"] is False
    assert META in entry.options[CONF_AREAS]


@pytest.mark.parametrize("timeout", [0, 2, 10])
@pytest.mark.parametrize("order", [("hall", "den"), ("den", "hall")])
async def test_occupied_meta_area_losing_all_members_is_unknown(
    hass: HomeAssistant, freezer, timeout: int, order: tuple[str, str]
) -> None:
    """No clear timeout applies without members, in either order of the events."""
    entry, (motion_h, _motion_d) = await _house(hass, timeout)
    await _motion(hass, motion_h, STATE_ON)
    assert hass.states.get(_presence(META)).state == STATE_ON
    seen = _watch(hass)

    await _set_floor(hass, entry, None, *order)

    _assert_empty(hass, entry)
    await _advance(hass, freezer, timeout + 1)
    _assert_empty(hass, entry)
    assert seen[-1] == STATE_UNKNOWN


@pytest.mark.parametrize("running_timer", [False, True])
async def test_clear_or_timing_out_meta_area_becomes_unknown(
    hass: HomeAssistant, freezer, running_timer: bool
) -> None:
    """A free Meta Area and one waiting for its clear timeout both become unknown."""
    entry, (motion_h, _motion_d) = await _house(hass, 2)
    if running_timer:
        await _motion(hass, motion_h, STATE_ON)
        await _motion(hass, motion_h, STATE_OFF)
        await _advance(hass, freezer, 1)
    await _set_floor(hass, entry, None, "hall", "den")

    _assert_empty(hass, entry)
    await _reload(hass, entry)
    seen = _watch(hass)
    await _advance(hass, freezer, 20)
    _assert_empty(hass, entry)
    assert seen == []


async def test_restart_with_stored_occupied_state(hass: HomeAssistant, freezer) -> None:
    """A state remembered from before the restart is not taken over."""
    mock_restore_cache(
        hass,
        [
            State(
                _presence(META),
                STATE_ON,
                {
                    "states": ["occupied", "extended"],
                    "occupied_since": dt_util.utcnow().isoformat(),
                    "clear_at": dt_util.utcnow().isoformat(),
                },
            )
        ],
    )
    await _lux(hass, BRIGHT_LUX)
    fr.async_get(hass).async_create("Ground")
    hall = ar.async_get(hass).async_create("Hall")
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    entry = _global_entry(
        {
            hall.id: _area_config(hall.id, "Hall", lamp, motion),
            META: {**_meta_config(META, "Ground"), "clear_timeout": 5},
        }
    )
    seen = _watch(hass)
    await _setup(hass, entry, restart=True)

    _assert_empty(hass, entry)
    assert STATE_ON not in seen and STATE_OFF not in seen


@pytest.mark.parametrize("returns_occupied", [True, False])
async def test_returning_member_is_evaluated_afresh(
    hass: HomeAssistant, freezer, returns_occupied: bool
) -> None:
    """The presence comes from the members as they are now; no old timer resumes."""
    entry, (motion_h, _motion_d) = await _house(hass, 10)
    await _motion(hass, motion_h, STATE_ON)
    await _set_floor(hass, entry, None, "hall", "den")
    if not returns_occupied:
        await _motion(hass, motion_h, STATE_OFF)
        await _advance(hass, freezer, 2)

    await _set_floor(hass, entry, META, "hall")

    expected = STATE_ON if returns_occupied else STATE_OFF
    assert hass.states.get(_presence(META)).state == expected
    assert hass.states.get(_presence(META)).attributes["clear_at"] is None


@pytest.mark.parametrize("remaining_occupied", [True, False])
async def test_losing_one_of_two_members_keeps_the_usual_behaviour(
    hass: HomeAssistant, freezer, remaining_occupied: bool
) -> None:
    """With a member left the clear timeout applies as before."""
    entry, (motion_h, motion_d) = await _house(hass, 2)
    await _motion(hass, motion_h, STATE_ON)
    if remaining_occupied:
        await _motion(hass, motion_d, STATE_ON)

    await _set_floor(hass, entry, None, "hall")

    assert hass.states.get(_presence(META)).state == STATE_ON
    await _advance(hass, freezer, 3)
    expected = STATE_ON if remaining_occupied else STATE_OFF
    assert hass.states.get(_presence(META)).state == expected


async def test_emptying_sends_no_light_command(hass: HomeAssistant, freezer) -> None:
    """Losing the members switches nothing, even with a Meta light group."""
    entry, (motion_h, _motion_d) = await _house(hass, 2, light_groups=True)
    await _enable(hass, _switch("hall"))
    await _motion(hass, motion_h, STATE_ON)
    calls = _record_calls(hass)

    await _set_floor(hass, entry, None, "hall", "den")
    await _advance(hass, freezer, 3)

    assert calls == []


async def test_regular_area_keeps_its_clear_timeout_over_a_reload(
    hass: HomeAssistant, freezer
) -> None:
    """The rule is for Meta Areas only."""
    entry, (motion_h, _motion_d) = await _house(hass, 2)
    await _motion(hass, motion_h, STATE_ON)
    await _motion(hass, motion_h, STATE_OFF)

    await _reload(hass, entry)

    assert hass.states.get(_presence("hall")).state == STATE_ON
    await _advance(hass, freezer, 3)
    assert hass.states.get(_presence("hall")).state == STATE_OFF
