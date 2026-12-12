"""An OFF that becomes valid while a lamp of the group is still switching on is not lost.

Two lamps of a group are lit at once, a third answers its ON call late (a slow bridge). The
Area becomes clear during that call. The OFF must reach the slow lamp once its ON has ended,
only while the OFF is still wanted, and never against a person's choice or another Area's
need. Real Home Assistant, config entries and service events; the slow lamp is held by an
event, never by a sleep.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant

from custom_components.adaptive_areas.light import _active_groups
from tests import test_light_coordination_regression as regression
from tests import test_light_ownership_runtime as rt
from tests import test_light_priority as prio
from tests.mocks import MockLight
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401

pytestmark = pytest.mark.usefixtures("probe_devices", "lamps")

FAST, SLOW = rt.LIGHT, rt.POLICY_LAMP  # both in the kitchen (Area A)
OTHER = rt.LIGHT_B  # living room (Area B)
A_OVERHEAD = rt.OVERHEAD


class Gate:
    """Holds the ON call of the slow lamp until the test opens it."""

    def __init__(self) -> None:
        """Create the events."""
        self.started = asyncio.Event()
        self.opened = asyncio.Event()
        self.fail = False
        self.calls = 0

    def open(self) -> None:
        """Let the held call finish."""
        self.opened.set()


@pytest.fixture(name="gate")
def _gate(monkeypatch: pytest.MonkeyPatch) -> Gate:
    gate = Gate()

    async def _turn_on(self: MockLight, **kwargs: Any) -> None:
        if self.entity_id == SLOW:
            gate.calls += 1
            gate.started.set()
            await gate.opened.wait()
            if gate.fail:
                raise ValueError("probe failure")
        self.turn_on(**kwargs)
        # A real lamp reports its state itself, before the group call returns.
        self.async_write_ha_state()

    monkeypatch.setattr(MockLight, "async_turn_on", _turn_on)
    return gate


async def _settle(hass: HomeAssistant) -> None:
    """Let the scheduled work run without waiting for the held call."""
    for _ in range(40):
        await asyncio.sleep(0)


def _motion(key: str, state: str) -> Callable:
    async def step(hass: HomeAssistant) -> None:
        hass.states.async_set(rt.MOTION[key], state, {"device_class": "motion"})
        await _settle(hass)

    return step


def _state(hass: HomeAssistant, lamp: str) -> str:
    return hass.states.get(lamp).state


async def _through(hass: HomeAssistant, entries: dict, gate: Gate, steps: list) -> list:
    """Run the steps in ONE step so the held call never blocks the harness."""

    async def _all(hass_: HomeAssistant) -> None:
        try:
            await _drive(hass_, steps)
        finally:
            gate.open()

    async def _drive(hass_: HomeAssistant, steps: list) -> None:
        for step in steps:
            if step == gate.open:
                gate.open()
                await hass_.async_block_till_done()
            else:
                await step(hass_)

    try:
        per = await rt._run(hass, entries, [rt._dark, _all])
    finally:
        gate.open()
    return per[1]


def _calls(events: list[dict], lamp: str) -> list[str]:
    return prio._lamp_calls(events, lamp)


def _a_only(lamps: tuple[str, ...] = (FAST, SLOW)) -> dict:
    return {
        "a": rt._area_entry("a", list(lamps), list(lamps)),
        "b": rt._area_entry("b", [OTHER], [OTHER]),
    }


async def _groups_on(hass: HomeAssistant, gate: Gate) -> None:
    """Wait until the group entities show the fast lamp: the group is on, one lamp still coming."""
    for _ in range(300):
        if all(
            hass.states.get(group).state == STATE_ON
            for group in (rt.KITCHEN_ALL, A_OVERHEAD)
        ):
            return
        await asyncio.sleep(0.01)  # state writes of the groups pass a worker thread
    raise TimeoutError(
        f"groups never on: { {e: hass.states.get(e).state for e in (rt.KITCHEN_ALL, A_OVERHEAD, FAST, SLOW)} }"
    )


def _started(gate: Gate, groups: bool = True) -> Callable:
    async def step(hass: HomeAssistant) -> None:
        await asyncio.wait_for(gate.started.wait(), 5)
        if groups:
            await _groups_on(hass, gate)

    return step


async def _in_flight(hass: HomeAssistant, gate: Gate) -> None:
    await asyncio.wait_for(gate.started.wait(), 5)
    assert _state(hass, FAST) == STATE_ON
    assert _state(hass, SLOW) == STATE_OFF


# R1 / R2 -------------------------------------------------------------------------------


@pytest.mark.parametrize("members", [(SLOW,), (FAST, SLOW)], ids=["slow_only", "mixed"])
async def test_an_off_during_a_running_on_reaches_the_slow_lamp(
    hass, gate, members
) -> None:
    """R1 (whole group dark) and R2 (two lamps lit, one coming): all lamps end off."""
    states: dict[str, str] = {}

    async def _check(hass_: HomeAssistant) -> None:
        states.update({lamp: _state(hass_, lamp) for lamp in (FAST, SLOW)})

    events = await _through(
        hass,
        _a_only(members),
        gate,
        [
            _motion("a", STATE_ON),
            _started(gate, FAST in members),
            _motion("a", STATE_OFF),
            gate.open,
            _check,
        ],
    )
    assert states[SLOW] == STATE_OFF, (states, events)
    assert states[FAST] == STATE_OFF or FAST not in members
    assert _calls(events, SLOW) == ["turn_on", "turn_off"], events
    assert gate.calls == 1


# R3 ------------------------------------------------------------------------------------


async def test_an_off_after_the_on_ended_is_unchanged(hass, gate) -> None:
    """R3: the OFF comes when the call is over: one OFF for each lamp, as before."""
    gate.open()
    events = await _through(
        hass,
        _a_only(),
        gate,
        [_motion("a", STATE_ON), _motion("a", STATE_OFF)],
    )
    assert _calls(events, SLOW) == ["turn_on", "turn_off"], events
    assert _calls(events, FAST) == ["turn_on", "turn_off"], events
    assert _state(hass, SLOW) == _state(hass, FAST) == STATE_OFF


# R4 ------------------------------------------------------------------------------------


async def test_a_new_need_during_the_call_cancels_the_wish(hass, gate) -> None:
    """R4: OFF during the call, then the Area is occupied again: nothing switches off."""
    events = await _through(
        hass,
        _a_only(),
        gate,
        [
            _motion("a", STATE_ON),
            _started(gate),
            _motion("a", STATE_OFF),
            _motion("a", STATE_ON),
            gate.open,
        ],
    )
    assert "turn_off" not in _calls(events, SLOW), events
    assert _state(hass, SLOW) == STATE_ON
    assert _state(hass, FAST) == STATE_ON
    assert not [g for g in _active_groups(hass) if g.wishes_off]


# R5 ------------------------------------------------------------------------------------


async def test_a_persons_off_during_the_call_is_not_countered(hass, gate) -> None:
    """R5: a person switches the group off while the slow lamp is still coming on."""

    async def _person_off(hass_: HomeAssistant) -> None:
        await hass_.services.async_call(
            "light",
            "turn_off",
            {ATTR_ENTITY_ID: A_OVERHEAD},
            blocking=True,
            context=Context(user_id=regression.PROBE_USER[0]),
        )

    events = await _through(
        hass,
        _a_only(),
        gate,
        [
            _motion("a", STATE_ON),
            _started(gate),
            _person_off,
            gate.open,
        ],
    )
    automatic = [e for e in rt._automatic(events) if e["service"] == "turn_off"]
    assert automatic == [], events  # the person's choice is never answered by an OFF
    assert not [g for g in _active_groups(hass) if g.wishes_off]


# R6 ------------------------------------------------------------------------------------


async def test_a_lamp_another_area_needs_stays_on(hass, gate) -> None:
    """R6: A leaves during the call; the shared lamp B needs stays, the slow lamp goes."""
    entries = {
        "a": rt._area_entry("a", [FAST, SLOW], [FAST, SLOW]),
        "b": rt._area_entry("b", [FAST], [FAST]),
    }
    events = await _through(
        hass,
        entries,
        gate,
        [
            _motion("b", STATE_ON),  # B has the priority for the shared lamp
            _motion("a", STATE_ON),
            _started(gate),
            _motion("a", STATE_OFF),
            gate.open,
        ],
    )
    assert _state(hass, FAST) == STATE_ON, events
    assert _state(hass, SLOW) == STATE_OFF, events
    assert "turn_off" not in _calls(events, FAST), events
    assert _calls(events, SLOW).count("turn_off") == 1


# Extras --------------------------------------------------------------------------------


async def test_a_failed_on_leaves_no_wish_and_no_retry(hass, gate) -> None:
    """The slow call fails after the OFF was wished: nothing is retried, nothing waits."""
    gate.fail = True
    events = await _through(
        hass,
        _a_only(),
        gate,
        [
            _motion("a", STATE_ON),
            _started(gate),
            _motion("a", STATE_OFF),
            gate.open,
        ],
    )
    assert gate.calls == 1
    assert _calls(events, SLOW).count("turn_off") == 0, events
    assert _state(hass, FAST) == STATE_OFF
    assert not [g for g in _active_groups(hass) if g.wishes_off]


async def test_repeated_switching_during_the_call_ends_with_one_off(hass, gate) -> None:
    """ON/OFF/ON/OFF while the call runs: the slow lamp is switched off exactly once."""
    events = await _through(
        hass,
        _a_only(),
        gate,
        [
            _motion("a", STATE_ON),
            _started(gate),
            _motion("a", STATE_OFF),
            _motion("a", STATE_ON),
            _motion("a", STATE_OFF),
            gate.open,
        ],
    )
    assert _state(hass, SLOW) == STATE_OFF, events
    assert _calls(events, SLOW).count("turn_off") == 1, events
