"""Start, reload and release of shared lamps.

A configured group without an acquired need never keeps a lamp on; a waiting Area with a
valid need takes over. Real Home Assistant, config entries and service events; order is
controlled by events, never by sleeps.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.adaptive_areas.helpers.light_transition import (
    TransitionAction,
)
from custom_components.adaptive_areas.light import _active_groups, lamp_priority
from tests import test_light_ownership_runtime as rt
from tests import test_light_priority as prio
from tests.mocks import MockLight
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401

pytestmark = pytest.mark.usefixtures("probe_devices", "lamps")

LIGHT = rt.LIGHT
A, B = rt.AREA["a"].value, rt.AREA["b"].value
GROUP_B = "light.adaptive_areas_light_groups_living_room_overhead_lights"


def _motion(key: str, state: str) -> Callable:
    async def step(hass: HomeAssistant) -> None:
        hass.states.async_set(rt.MOTION[key], state, {"device_class": "motion"})
        await hass.async_block_till_done()

    return step


def _restart(
    entries: dict, *, only=("a", "b"), order=("a", "b"), motion: dict | None = None
) -> Callable:
    """Set the Areas up from nothing while the shared lamp is on."""

    async def step(hass: HomeAssistant) -> None:
        for entry in entries.values():
            assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert lamp_priority(hass).claim(LIGHT) is None
        await prio._user(hass, "turn_on")
        for key, state in (motion or {}).items():
            # "kitchen" is the second motion sensor of Area A.
            sensor = rt.MOTION.get(key, "binary_sensor.motion_sensor")
            hass.states.async_set(sensor, state, {"device_class": "motion"})
        for key in order:
            if key in only:
                assert await hass.config_entries.async_setup(entries[key].entry_id)
                await hass.async_block_till_done()
        for key in only:
            await rt._enable(hass, rt.AREA[key].value)

    return step


async def _run(hass: HomeAssistant, entries: dict, steps: list) -> list[list[str]]:
    """Run the steps and return the automatic services that reached the lamp, per step."""
    per = await rt._run(hass, entries, [rt._dark, *steps])
    return [prio._lamp_calls(events) for events in per[1:]]


# A merely configured Area holds nothing ----------------------------------------------


async def test_a_never_set_up_area_does_not_keep_the_lamp_on(hass) -> None:
    """B is configured with the lamp but not loaded: A's initial OFF switches it off."""
    entries = rt._shared()
    await _run(
        hass,
        entries,
        [_restart(entries, only=("a",)), rt._expect(STATE_OFF), prio._claim(None)],
    )


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")], ids=["ab", "ba"])
async def test_an_unknown_never_active_area_does_not_keep_the_lamp_on(
    hass, order
) -> None:
    """B's presence is unknown and it never claimed: the lamp ends up off."""
    entries = rt._shared()
    await _run(
        hass,
        entries,
        [
            _restart(entries, order=order, motion={"b": STATE_UNAVAILABLE}),
            rt._expect(STATE_OFF),
            prio._claim(None),
        ],
    )


async def test_a_disabled_group_entity_does_not_keep_the_lamp_on(hass) -> None:
    """B's group exists in the configuration but is disabled in the registry."""
    entries = rt._shared()

    async def _disable_b_group(hass_: HomeAssistant) -> None:
        for entity_id in (GROUP_B, rt.LIVING_ALL):
            er.async_get(hass_).async_update_entity(
                entity_id, disabled_by=er.RegistryEntryDisabler.USER
            )

    await _run(
        hass,
        entries,
        [_disable_b_group, _restart(entries), rt._expect(STATE_OFF), prio._claim(None)],
    )


@pytest.mark.parametrize("order", [("a", "b"), ("b", "a")], ids=["ab", "ba"])
async def test_restart_with_one_occupied_area_keeps_the_lamp_on(hass, order) -> None:
    """A is clear, B occupied: whatever the order, the lamp is on and B has priority."""
    entries = rt._shared()
    await _run(
        hass,
        entries,
        [
            _restart(entries, order=order, motion={"b": STATE_ON}),
            rt._expect(STATE_ON),
            prio._claim(B),
        ],
    )


# Decisions that end without a claim ----------------------------------------------------


async def test_a_failed_on_does_not_leave_the_lamp_on(hass, monkeypatch) -> None:
    """A leaves while B arrives; B's call fails: A's withheld OFF is made up."""
    original = MockLight.turn_on
    fail = {"on": False}

    def _turn_on(self, **kwargs):
        if fail["on"] and self.entity_id == LIGHT:
            raise ValueError("probe failure")
        original(self, **kwargs)

    monkeypatch.setattr(MockLight, "turn_on", _turn_on)

    async def _swap_while_b_fails(hass_: HomeAssistant) -> None:
        # B's group must send: one of its members is off, the shared lamp is on.
        hass_.states.async_set(rt.LIGHT_B, STATE_OFF)
        fail["on"] = True
        hass_.states.async_set(rt.MOTION["a"], STATE_OFF, {"device_class": "motion"})
        hass_.states.async_set(rt.MOTION["b"], STATE_ON, {"device_class": "motion"})
        await hass_.async_block_till_done()

    entries = {
        "a": rt._area_entry("a", [LIGHT], [LIGHT]),
        "b": rt._area_entry("b", [LIGHT, rt.LIGHT_B], [LIGHT, rt.LIGHT_B]),
    }
    await _run(
        hass,
        entries,
        [
            rt._occupy("a"),
            _swap_while_b_fails,
            prio._claim(None),
            rt._expect(STATE_OFF),
        ],
    )


async def test_a_delayed_on_of_a_vacated_area_is_dropped(hass) -> None:
    """An ON that runs after its Area is clear: no call and no claim."""

    async def _late_on(hass_: HomeAssistant) -> None:
        group = next(
            group
            for group in _active_groups(hass_)
            if group.need_key == (A, "overhead_lights")
        )
        group._async_schedule_command(TransitionAction.TURN_ON, "area_state_changed")
        await hass_.async_block_till_done()

    calls = await _run(
        hass,
        rt._shared(),
        [rt._occupy("a"), rt._free("a"), _late_on, prio._claim(None)],
    )
    assert calls[2] == []


# Claims: acquired, waiting, released --------------------------------------------------


async def test_a_only_configured_area_holds_nothing_at_runtime(hass) -> None:
    """B was never active: A's release switches the lamp off."""
    calls = await _run(
        hass,
        rt._shared(),
        [rt._occupy("a"), prio._claim(A), rt._free("a"), rt._expect(STATE_OFF)],
    )
    assert "turn_off" in calls[2]


async def test_a_waiting_area_takes_over_and_releases_last(hass) -> None:
    """The order of the calls: one ON by A, none at the handover, OFF by the last."""
    calls = await _run(
        hass,
        rt._shared(),
        [
            rt._occupy("a"),
            rt._occupy("b"),
            prio._claim(A, (B,)),
            rt._free("a"),
            prio._claim(B),
            rt._free("b"),
            rt._expect(STATE_OFF),
        ],
    )
    assert [set(step) for step in calls[:6]] == [
        {"turn_on"},
        set(),
        set(),
        set(),
        set(),
        {"turn_off"},
    ]


@pytest.mark.parametrize("reloaded", ["a", "b"], ids=["priority", "waiting"])
async def test_reload_of_one_area(hass, reloaded) -> None:
    """The other Area keeps or takes priority; the reloaded one waits."""
    entries = rt._shared()

    async def _reload(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_reload(entries[reloaded].entry_id)
        await hass_.async_block_till_done()
        await rt._enable(hass_, rt.AREA[reloaded].value)

    owner, waiting = (B, A) if reloaded == "a" else (A, B)
    calls = await _run(
        hass,
        entries,
        [
            rt._occupy("a"),
            rt._occupy("b"),
            _reload,
            prio._claim(owner, (waiting,)),
            rt._expect(STATE_ON),
        ],
    )
    assert "turn_off" not in calls[2]


@pytest.mark.parametrize("removed", ["never_active", "priority"])
async def test_removing_an_area(hass, removed) -> None:
    """Removal drops only what that Area had acquired."""
    entries = rt._shared()
    key = "b" if removed == "never_active" else "a"

    async def _remove(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_unload(entries[key].entry_id)
        await hass_.async_block_till_done()

    steps = [rt._occupy("a"), _remove, rt._expect(STATE_ON)]
    if removed == "priority":
        steps = [rt._occupy("a"), rt._occupy("b"), _remove, prio._claim(B)]
        steps += [rt._expect(STATE_ON), rt._free("b"), rt._expect(STATE_OFF)]
    else:
        steps += [prio._claim(A), rt._free("a"), rt._expect(STATE_OFF)]
    await _run(hass, entries, steps)


async def test_no_claim_remains_after_unload(hass) -> None:
    """Unloading everything leaves neither claims nor expected groups behind."""
    entries = rt._shared()

    async def _unload(hass_: HomeAssistant) -> None:
        for entry in entries.values():
            assert await hass_.config_entries.async_unload(entry.entry_id)
        await hass_.async_block_till_done()
        assert lamp_priority(hass_).owners() == {}
        assert not _active_groups(hass_)

    await _run(hass, entries, [rt._occupy("a"), rt._occupy("b"), _unload])


# Unknown presence and manual choices --------------------------------------------------


async def test_an_unknown_acquired_claim_ends_with_the_automation(hass) -> None:
    """A claim survives unknown presence and can still be ended by the user."""

    async def _disable_b(hass_: HomeAssistant) -> None:
        switch = f"switch.adaptive_areas_light_groups_{B}_light_control"
        await hass_.services.async_call(
            "switch", "turn_off", {ATTR_ENTITY_ID: switch}, blocking=True
        )

    await _run(
        hass,
        rt._shared(),
        [
            rt._occupy("a"),
            rt._occupy("b"),
            _motion("b", STATE_UNAVAILABLE),
            prio._claim(A, (B,)),
            _disable_b,
            prio._claim(A),
            rt._free("a"),
            rt._expect(STATE_OFF),
        ],
    )


async def test_a_manual_off_during_a_priority_stays(hass) -> None:
    """A user's off during a priority keeps its override; nothing switches on again."""
    calls = await _run(
        hass,
        rt._shared(),
        [
            rt._occupy("a"),
            rt._occupy("b"),
            prio._user_step("turn_off"),
            rt._free("a"),
            rt._expect(STATE_OFF, b=True),
        ],
    )
    assert "turn_on" not in calls[3]


async def test_a_decision_taken_after_the_start_cannot_take_over(hass) -> None:
    """A's presence recovers later: B keeps the priority although A sorts first.

    Both motion sensors of A fail, so its presence is unknown at the restart.
    """
    entries = rt._shared()
    failed = {"a": STATE_UNAVAILABLE, "kitchen": STATE_UNAVAILABLE, "b": STATE_ON}
    await _run(
        hass,
        entries,
        [
            _restart(entries, motion=failed),
            prio._claim(B),
            _motion("a", STATE_ON),
            prio._claim(B, (A,)),
        ],
    )
