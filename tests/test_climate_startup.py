"""Climate control sends no automatic command before Home Assistant has started.

AGENTS.md ("Home Assistant principles"): during setup and start-up no control action changes a
device. The controller sets up, listens and prepares; once Home Assistant is running
(`async_at_started`) it evaluates the current state once. Events of the start-up phase are not
replayed as commands. The decision itself (profile, presence, override) is unchanged.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, STATE_OFF, STATE_ON
from homeassistant.core import CoreState, HomeAssistant, ServiceCall, State

from custom_components.adaptive_areas.helpers.climate_override import SOURCE_EXTERNAL
from tests.test_climate_restart import (
    KITCHEN,
    LIVING,
    House,
    climate,
    stored,
    switch,
)


class StartHouse(House):
    """A House that records when the commands arrive relative to the start."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Remember the Home Assistant state of every call."""
        super().__init__(hass)
        self.call_states: list[CoreState] = []
        self.before_start: list[tuple[str, str]] | None = None
        self.state_at_start: CoreState | None = None
        self.on_start: Any = None
        self.run_start = True

        original = hass.async_start

        async def _start(*args: Any, **kwargs: Any) -> None:
            await hass.async_block_till_done()
            self.before_start = list(self.calls)
            self.state_at_start = hass.state
            if self.on_start is not None:
                await self.on_start()
            if self.run_start:
                await original(*args, **kwargs)

        hass.async_start = _start  # type: ignore[method-assign]

    async def _service(self, call: ServiceCall) -> None:
        self.call_states.append(self.hass.state)
        await super()._service(call)


@pytest.fixture(name="house")
async def house_fixture(hass: HomeAssistant):
    """Provide a StartHouse and unload it again."""
    house = StartHouse(hass)
    yield house
    if house.entry is not None:
        await hass.config_entries.async_unload(house.entry.entry_id)


@pytest.mark.parametrize(
    ("motion", "preset"), [(STATE_OFF, "away"), (STATE_ON, "comfort")]
)
async def test_1_2_a_cold_start_sends_the_profile_only_after_the_start(
    house, motion, preset
) -> None:
    """A free and an occupied Area: nothing before the start, the profile once after."""
    await house.start({KITCHEN: motion})
    assert house.state_at_start is CoreState.not_running
    assert house.before_start == []
    assert house.sent() == [preset]
    assert house.call_states == [CoreState.running]


async def test_3_unknown_presence_sends_nothing_and_a_return_decides(house) -> None:
    """Lost sources are no absence proof; the first measurement decides afterwards."""
    await house.start({KITCHEN: "unavailable"})
    assert house.before_start == []
    assert house.sent() == []
    await house.move(STATE_ON)
    assert house.sent() == ["comfort"]
    assert set(house.call_states) == {CoreState.running}


async def test_4_a_load_into_a_running_home_assistant_decides_once(
    house, monkeypatch
) -> None:
    """No second start is needed and no start routine decides twice."""
    house.hass.set_state(CoreState.running)
    monkeypatch.setattr(house.hass, "set_state", lambda *_: None)
    house.run_start = False
    await house.start({KITCHEN: STATE_ON})
    assert house.state_at_start is CoreState.running
    assert house.sent() == ["comfort"]
    assert house.call_states == [CoreState.running]


async def test_5_a_reload_adds_no_listener_and_no_stale_command(house) -> None:
    """The start listener ends with the first evaluation; a reload sends only what differs."""
    await house.start({KITCHEN: STATE_ON})
    listeners = house.hass.bus.async_listeners().get(EVENT_HOMEASSISTANT_STARTED, 0)
    await house.reload()
    await house.reload()
    assert house.hass.bus.async_listeners().get(EVENT_HOMEASSISTANT_STARTED, 0) == (
        listeners
    )
    assert house.sent() == ["comfort"]
    assert set(house.call_states) == {CoreState.running}


async def test_6_an_unload_before_the_start_sends_nothing_later(house) -> None:
    """The start callback is released with the entity."""
    house.on_start = house.unload
    await house.start({KITCHEN: STATE_ON})
    assert house.calls == []
    assert house.hass.bus.async_listeners().get(EVENT_HOMEASSISTANT_STARTED, 0) == 0


@pytest.mark.parametrize("missing", [None, {"state": "unavailable"}])
async def test_7_an_unavailable_thermostat_is_not_retried(house, missing) -> None:
    """Nothing is sent at the start; the thermostat's return decides, as before."""
    await house.start({KITCHEN: STATE_ON}, device={KITCHEN: missing})
    assert house.calls == []
    await house.thermostat()
    assert house.sent() == ["comfort"]
    assert set(house.call_states) == {CoreState.running}


@pytest.mark.parametrize(
    ("presence", "motion"), [("occupied", STATE_ON), ("clear", STATE_OFF)]
)
async def test_8_a_restored_manual_override_is_not_overwritten(
    house, presence, motion
) -> None:
    """The override survives the start and ends only by a confirmed presence change."""
    override = {
        "manual_override": True,
        "manual_override_source": SOURCE_EXTERNAL,
        "manual_override_presence": presence,
        "manual_override_profile": None,
        "manual_override_entity": climate(KITCHEN),
    }
    await house.start(
        {KITCHEN: motion}, restore=[State(switch(KITCHEN), STATE_ON, override)]
    )
    assert house.calls == []
    state = house.hass.states.get(switch(KITCHEN))
    assert state is not None
    assert state.attributes["manual_override"] is True


async def test_8b_an_override_still_ends_by_a_presence_change_during_the_start(
    house,
) -> None:
    """Presence is observed during the start; only the command waits for it."""
    override = {
        "manual_override": True,
        "manual_override_source": SOURCE_EXTERNAL,
        "manual_override_presence": "occupied",
        "manual_override_profile": None,
        "manual_override_entity": climate(KITCHEN),
    }
    await house.start(
        {KITCHEN: STATE_OFF}, restore=[State(switch(KITCHEN), STATE_ON, override)]
    )
    state = house.hass.states.get(switch(KITCHEN))
    assert state is not None
    assert state.attributes["manual_override"] is False
    assert house.before_start == []
    assert house.sent() == ["away"]
    assert set(house.call_states) == {CoreState.running}


async def test_9_several_areas_decide_once_each(house) -> None:
    """Every controller evaluates once after the start; none before."""
    await house.start({KITCHEN: STATE_ON, LIVING: STATE_OFF})
    assert house.before_start == []
    assert house.sent(KITCHEN) == ["comfort"]
    assert house.sent(LIVING) == ["away"]
    assert set(house.call_states) == {CoreState.running}


async def test_stored_clear_is_judged_after_the_start(house) -> None:
    """A restored `clear` is judged once at the start, not before."""
    await house.start({KITCHEN: STATE_OFF}, restore=[stored(KITCHEN, "clear")])
    assert house.before_start == []
    assert house.sent() == ["away"]
