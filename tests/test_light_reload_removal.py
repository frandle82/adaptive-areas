"""Technical reload and functional removal are different things.

A reload of the shared GlobalEntry switches nothing. Removing the last automatic claim by
a configuration change switches an automatically lit lamp off, once. Real Home Assistant,
config entries and service calls; time is controlled, no sleeps.
"""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.components.binary_sensor import DATA_COMPONENT as BINARY_SENSOR
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar

from custom_components.adaptive_areas import light as light_platform
from custom_components.adaptive_areas.area_config import async_delete_area
from custom_components.adaptive_areas.helpers.light_transition import (
    TransitionAction,
)
from custom_components.adaptive_areas.light import (
    _active_groups,
    automatic_lamps,
    lamp_priority,
)
from tests import test_light_ownership_runtime as rt
from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    _advance,
    _enable,
    _lux,
    _motion,
    _record_calls,
    _switch,
)
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401
from tests.test_light_reload_override import House
from tests.mocks import MockLight


class Extended(House):
    """The Hall switches its lamp only while it is occupied for longer."""

    def config(self, area_id: str, name: str, motion: str, lamps=None) -> dict:
        """Return one Area whose task group is activated by the extended state."""
        config = super().config(area_id, name, motion, lamps)
        groups = config["features"]["light_groups"]
        groups["overhead_lights"] = []
        if name == "Hall":
            groups["task_lights"] = [self.lamp]
            groups["task_lights_activation"] = "extended"
            groups["task_lights_brightness"] = "ignore"
        config["secondary_states"]["extended_time"] = 1
        return config


async def _sense(house: House, state: str) -> None:
    """Change the Hall's motion sensor itself: it is polled, a mere state would revert."""
    sensor = house.hass.data[BINARY_SENSOR].get_entity(house.motions[0])
    sensor._state = state
    sensor.async_write_ha_state()
    await house.hass.async_block_till_done()


async def _later(house: House, freezer, seconds: float) -> None:
    freezer.tick(seconds)
    await _advance(house.hass, 0)


def _states(house: House) -> list:
    sensor = "binary_sensor.adaptive_areas_presence_tracking_hall_area_state"
    return house.hass.states.get(sensor).attributes["states"]


async def test_extended_need_survives_a_reload(hass: HomeAssistant, freezer) -> None:
    """The Area stays occupied: still extended after the reload and the lamp stays on."""
    house = await Extended().build(hass)
    await _lux(hass, DARK_LUX)
    await _sense(house, STATE_ON)
    await _later(house, freezer, 120)
    assert "extended" in _states(house) and house.state() == STATE_ON

    calls = await house.reload()
    await _later(house, freezer, 45)  # past the next sensor poll

    assert "extended" in _states(house), _states(house)
    assert house.state() == STATE_ON
    assert house.lamp_calls(calls, "turn_off") == [], calls


async def test_deleting_the_area_with_the_last_claim_switches_off(hass) -> None:
    """The Hall switched the lamp on and is deleted: nobody needs it any more."""
    house = await House().build(hass)
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    assert house.state() == STATE_ON
    calls = _record_calls(hass)

    assert await async_delete_area(hass, house.hall) == {}
    await hass.async_block_till_done()

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls, "turn_off")) == 1, calls


async def test_a_changed_extended_state_still_decides(hass, freezer) -> None:
    """Leaving after the reload is a real change: the extended lamp goes off."""
    house = await Extended().build(hass)
    await _lux(hass, DARK_LUX)
    await _sense(house, STATE_ON)
    await _later(house, freezer, 120)
    await house.reload()

    await _sense(house, STATE_OFF)
    await _later(house, freezer, 900)

    assert "extended" not in _states(house)
    assert house.state() == STATE_OFF


async def test_extended_counts_from_the_start_across_a_reload(hass, freezer) -> None:
    """Reload after 40 of 60 seconds: the state is due 20 seconds later, not 60."""
    house = await Extended().build(hass)
    await _lux(hass, DARK_LUX)
    await _sense(house, STATE_ON)
    await _later(house, freezer, 40)
    await house.reload()
    assert "extended" not in _states(house)

    await _later(house, freezer, 25)
    hass.states.async_set(
        house.motions[0], STATE_ON, {"device_class": "motion", "report": 1}
    )
    await hass.async_block_till_done()

    assert "extended" in _states(house), _states(house)


# Removing claims ----------------------------------------------------------------------


async def _hall_lit(hass: HomeAssistant, house: House) -> None:
    """Hall switched the shared lamp on automatically."""
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    assert house.state() == STATE_ON


async def _both_lit(hass: HomeAssistant, house: House) -> None:
    await _hall_lit(hass, house)
    await _motion(hass, house.motions[1], STATE_ON)


def _without(house: House, *area_ids: str) -> dict:
    return {k: v for k, v in house.areas().items() if k not in area_ids}


async def test_removing_a_waiting_claim_switches_nothing(hass) -> None:
    """The Hall keeps the priority when the waiting Office is deleted."""
    house = await House().build(hass)
    await _both_lit(hass, house)

    calls = await house.store(_without(house, house.office))

    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls
    assert lamp_priority(hass).claim(house.lamp).area_id == house.hall


async def test_removing_the_priority_with_another_need_switches_nothing(
    hass,
) -> None:
    """The Office still needs the lamp."""
    house = await House().build(hass)
    await _both_lit(hass, house)

    calls = await house.store(_without(house, house.hall))

    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls
    assert lamp_priority(hass).claim(house.lamp).area_id == house.office


async def test_removing_the_holder_makes_up_the_waiting_off_once(hass) -> None:
    """Hall wanted off, Office held it, Office is deleted."""
    house = await House().build(hass)
    await _both_lit(hass, house)
    await _motion(hass, house.motions[0], STATE_OFF)
    await _advance(hass, 5)
    assert house.state() == STATE_ON

    calls = await house.store(_without(house, house.office))

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls)) == 1, calls


async def test_several_removed_areas_send_one_off(hass) -> None:
    """A third Area stays, both claimants are deleted in one save."""
    house = await House().build(hass)
    attic = ar.async_get(hass).async_create("Attic").id
    areas = house.areas()
    areas[attic] = house.config(attic, "Attic", "binary_sensor.attic", [house.spare])
    await house.store(areas)
    await _enable(hass, _switch("attic"))
    await _both_lit(hass, house)

    calls = await house.store(_without(house, house.hall, house.office))

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls)) == 1, calls
    assert lamp_priority(hass).claim(house.lamp) is None


@pytest.mark.parametrize(
    "change", ["lamp_removed", "group_removed", "feature_removed", "disabled"]
)
async def test_a_configuration_change_that_ends_the_claim(hass, change) -> None:
    """Lamp or group removed, feature or activation disabled: off once."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    areas = house.areas()
    config = house.config(house.hall, "Hall", house.motions[0])
    groups = config["features"]["light_groups"]
    if change == "lamp_removed":
        groups["overhead_lights"] = [house.spare]
    elif change == "group_removed":
        groups["overhead_lights"] = []
    elif change == "feature_removed":
        config["features"] = {}
    else:
        groups["overhead_lights_activation"] = "disabled"
    areas[house.hall] = config

    calls = await house.store(areas)

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls, "turn_off")) == 1, calls


async def test_other_lamps_of_the_group_are_left_alone(hass) -> None:
    """Only the removed lamp is switched; the one that stays gets no call."""
    house = await House().build(hass, shared=2)
    await _hall_lit(hass, house)
    areas = house.areas()
    areas[house.hall] = house.config(
        house.hall, "Hall", house.motions[0], [house.spare]
    )

    calls = await house.store(areas)

    assert house.state() == STATE_OFF and house.state(house.spare) == STATE_ON
    assert not [c for c in calls if c[0] == "turn_off" and house.spare in c[1]], calls


async def test_the_light_control_switch_leaves_lamps_alone(hass) -> None:
    """Product decision: the switch is no removal."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    calls = _record_calls(hass)

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": _switch("hall")}, blocking=True
    )
    await hass.async_block_till_done()

    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls


# Person's choices ------------------------------------------------------------------


@pytest.mark.parametrize("choice", ["override", "off", "lit_before"])
async def test_a_persons_choice_prevents_the_removal_off(hass, choice) -> None:
    """The user's last word stands when the claiming Area is deleted."""
    house = await House().build(hass)
    if choice == "lit_before":
        # Lit by hand first; the automation only finds it already on.
        await _lux(hass, DARK_LUX)
        await house.user("turn_on")
        await _motion(hass, house.motions[0], STATE_ON)
    else:
        await _hall_lit(hass, house)
        if choice == "override":
            await house.user("turn_off")
            await house.user("turn_on")
            assert house.override()
        else:
            await house.user("turn_off")
    expected = house.state()

    calls = await house.store(_without(house, house.hall))

    assert house.state() == expected
    assert house.lamp_calls(calls) == [], calls
    assert house.lamp not in automatic_lamps(hass).lamps


@pytest.mark.parametrize("change", ["on_again", "brightness"])
async def test_dimming_or_on_again_keeps_the_removal_off(hass, change) -> None:
    """Neither is a manual intervention: the lamp stays the automation's."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    if change == "on_again":
        await house.user("turn_on")
    else:
        hass.states.async_set(
            house.lamp, STATE_ON, {"brightness": 30}, context=Context()
        )
        await hass.async_block_till_done()

    calls = await house.store(_without(house, house.hall))

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls, "turn_off")) == 1, calls


async def test_an_override_of_a_remaining_area_prevents_the_removal_off(hass) -> None:
    """The Office holds an override although the lamp itself was not touched."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    await _motion(hass, house.motions[1], STATE_ON)
    group = next(
        g
        for g in _active_groups(hass)
        if g.need_key == (house.office, "overhead_lights")
    )
    group._set_manual_override(True)
    group.async_write_ha_state()
    lamp_priority(hass).release(group.need_key)

    calls = await house.store(_without(house, house.hall))

    assert house.override("office")
    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls


async def test_an_already_lit_lamp_of_a_group_is_not_taken_over(hass) -> None:
    """The automation switches the dark lamp of the group, not the one lit by hand."""
    house = await House().build(hass, shared=2)
    await _lux(hass, DARK_LUX)
    await house.user("turn_on")
    await _motion(hass, house.motions[0], STATE_ON)
    assert house.state(house.spare) == STATE_ON

    assert automatic_lamps(hass).lamps == {house.spare}
    calls = await house.store(_without(house, house.hall))

    assert house.state() == STATE_ON and house.state(house.spare) == STATE_OFF
    assert house.lamp_calls(calls) == [], calls


async def test_a_failed_removal_off_is_not_retried(hass, monkeypatch, caplog) -> None:
    """One attempt, one warning, nothing left waiting."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    attempts: list = []

    def _turn_off(self, **kwargs):
        attempts.append(self.entity_id)
        raise ValueError("probe failure")

    monkeypatch.setattr(MockLight, "turn_off", _turn_off)

    await house.store(_without(house, house.hall))

    assert len(attempts) == 1
    assert "Switching off after a removal failed" in caplog.text
    assert not hass.data.get(light_platform._ORPHANED)


async def test_an_on_that_is_decided_but_not_sent_holds_the_lamp(hass) -> None:
    """A removed claim waits for a pending ON before anything is switched off."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    group = next(
        g
        for g in _active_groups(hass)
        if g.need_key == (house.office, "overhead_lights")
    )
    lamp_priority(hass).release((house.hall, "overhead_lights"))
    hass.data[light_platform._ORPHANED] = {house.lamp}
    calls = _record_calls(hass)

    group._pending_action = TransitionAction.TURN_ON.value
    light_platform._async_release_orphans(hass)
    await hass.async_block_till_done()
    assert house.lamp_calls(calls) == [], calls

    group._pending_action = None
    light_platform._async_release_orphans(hass)
    await hass.async_block_till_done()
    assert [c[0] for c in house.lamp_calls(calls)] == ["turn_off"]


async def test_a_new_need_during_the_reload_wins(hass) -> None:
    """The same save deletes the claimant and adds an occupied Area for the lamp."""
    house = await House().build(hass)
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[1], STATE_ON)
    await _motion(hass, house.motions[1], STATE_OFF)
    await _advance(hass, 5)
    await _hall_lit(hass, house)
    attic = ar.async_get(hass).async_create("Attic").id
    hass.states.async_set("binary_sensor.attic", STATE_ON, {"device_class": "motion"})
    areas = _without(house, house.hall)
    areas[attic] = house.config(attic, "Attic", "binary_sensor.attic")

    calls = await house.store(areas)
    await _enable(hass, _switch("attic"))

    assert house.state() == STATE_ON, calls


async def test_no_command_of_an_old_instance_after_removal(hass) -> None:
    """A pending ON of the deleted Area dies with it."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    old = next(g for g in _active_groups(hass) if g.need_key[0] == house.hall)
    old._async_schedule_command(TransitionAction.TURN_ON, "area_state_changed")

    calls = await house.store(_without(house, house.hall))

    assert not [c for c in calls if c[0] == "turn_on" and house.lamp in c[1]], calls
    assert house.state() == STATE_OFF


async def test_unknown_presence_of_the_removed_area(hass) -> None:
    """The claim existed although presence is unknown now: removal still ends it."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    await _motion(hass, house.motions[0], STATE_UNAVAILABLE)
    assert house.state() == STATE_ON

    calls = await house.store(_without(house, house.hall))

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls)) == 1, calls


async def test_a_surviving_claim_with_unknown_presence_holds(hass) -> None:
    """The Office cannot decide again yet but had a claim: the lamp stays."""
    house = await House().build(hass)
    await _both_lit(hass, house)
    await _motion(hass, house.motions[1], STATE_UNAVAILABLE)

    calls = await house.store(_without(house, house.hall))

    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls


async def test_a_slow_setup_is_waited_for(hass, monkeypatch) -> None:
    """Nothing is switched before the remaining Areas are set up again."""
    house = await House().build(hass)
    await _both_lit(hass, house)
    original = light_platform.async_setup_entry

    async def _slow(*args):
        for _ in range(50):
            await asyncio.sleep(0)
        await original(*args)

    monkeypatch.setattr(light_platform, "async_setup_entry", _slow)

    calls = await house.store(_without(house, house.hall))

    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls


async def test_nothing_remains_after_unload(hass) -> None:
    """Unloading the integration leaves no claim, no mark and no listener state."""
    house = await House().build(hass)
    await _hall_lit(hass, house)
    assert automatic_lamps(hass).lamps

    assert await hass.config_entries.async_unload(house.entry.entry_id)
    await hass.async_block_till_done()

    assert automatic_lamps(hass).lamps == frozenset()
    assert lamp_priority(hass).owners() == {}
    assert not hass.data.get(light_platform._ORPHANED)
    assert house.state() == STATE_ON


# Legacy entries ---------------------------------------------------------------------


@pytest.mark.usefixtures("probe_devices", "lamps")
@pytest.mark.parametrize("change", ["removed", "lamp_removed", "disabled_entry"])
async def test_legacy_entries(hass, change, monkeypatch) -> None:
    """One entry per Area: removal switches off once, a plain unload does not."""
    entries = {
        "a": rt._area_entry("a", [rt.LIGHT], [rt.LIGHT]),
        "b": rt._area_entry("b", [rt.LIGHT_B], [rt.LIGHT_B]),
    }
    removed: list[str] = []

    async def _change(hass_: HomeAssistant) -> None:
        entry = entries["a"]
        if change == "removed":
            await hass_.config_entries.async_remove(entry.entry_id)
            removed.append(entry.entry_id)
        elif change == "disabled_entry":
            assert await hass_.config_entries.async_unload(entry.entry_id)
        else:
            hass_.config_entries.async_update_entry(
                entry, data=rt._area_data("a", [rt.LIGHT_B], [rt.POLICY_LAMP])
            )
            assert await hass_.config_entries.async_reload(entry.entry_id)
        await hass_.async_block_till_done()

    original = rt.shutdown_integration

    async def _shutdown(hass_, entries_):
        await original(hass_, [e for e in entries_ if e.entry_id not in removed])

    expected = STATE_ON if change == "disabled_entry" else STATE_OFF
    monkeypatch.setattr(rt, "shutdown_integration", _shutdown)
    per = await rt._run(
        hass, entries, [rt._dark, rt._occupy("a"), _change, rt._expect(expected)]
    )
    offs = [
        e
        for e in rt._automatic(per[2])
        if e["service"] == "turn_off" and rt.LIGHT in e["targets"]
    ]
    assert len(offs) == (0 if change == "disabled_entry" else 1), per[2]
