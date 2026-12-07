"""Overlapping commands, late answers, manual choices and lifecycle of light groups.

One GlobalEntry with two Areas sharing a lamp. Device answers are controlled by the test:
every turn_on of the lamp waits for its own future. No sleeps.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
from homeassistant.components.light import ColorMode
from homeassistant.components.light.const import DATA_COMPONENT as LIGHT_COMPONENT
from homeassistant.const import EVENT_CALL_SERVICE, STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant, State, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.adaptive_areas.light import _active_groups, lamp_priority
from tests.mocks import MockLight
from tests import test_light_ownership_runtime as rt
from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    _advance,
    _group,
    _lux,
    _motion,
    _record_calls,
    _switch,
)
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401
from tests.test_light_reload_override import House
from tests.test_light_reload_removal import Extended, _later, _sense, _states

OK = "ok"  # executed and reported
SILENT = "silent"  # executed; the device reports later
FAIL = "fail"


class Gate:
    """Hold every turn_on of a lamp until the test answers it."""

    def __init__(self) -> None:
        """Start open: calls are executed at once."""
        self.closed = False
        self.calls: list[asyncio.Future] = []

    async def answer(self, index: int, result: str) -> None:
        """Answer one waiting call."""
        self.calls[index].set_result(result)
        await _spin()


@pytest.fixture(autouse=True)
async def call_listener(hass: HomeAssistant) -> None:
    """Listen for service calls, as a real system always does.

    Without a listener Home Assistant creates no call event, and the state changes of a
    service call look like reports of a device.
    """
    hass.bus.async_listen(EVENT_CALL_SERVICE, callback(lambda event: None))


@pytest.fixture
def gate(monkeypatch) -> Gate:
    """Control the answers of the mock lamps."""
    gate = Gate()

    async def async_turn_on(self, **kwargs) -> None:
        result = OK
        if gate.closed:
            future = self.hass.loop.create_future()
            gate.calls.append(future)
            result = await future
        if result == FAIL:
            raise RuntimeError("device error")
        if result == SILENT:
            return
        self.turn_on(**kwargs)
        self.async_write_ha_state()

    monkeypatch.setattr(MockLight, "async_turn_on", async_turn_on)
    monkeypatch.setattr(MockLight, "parallel_updates", None, raising=False)
    return gate


async def _spin() -> None:
    for _ in range(200):
        await asyncio.sleep(0)


async def _move(hass: HomeAssistant, entity_id: str, state: str) -> None:
    """Report motion without waiting for calls that are held back."""
    hass.states.async_set(entity_id, state, {"device_class": "motion"})
    await _spin()


async def _dark_house(hass: HomeAssistant) -> House:
    house = await House().build(hass)
    await _lux(hass, DARK_LUX)
    return house


async def _leave(hass: HomeAssistant, house: House, index: int) -> None:
    await _motion(hass, house.motions[index], STATE_OFF)
    await _advance(hass, 5)


def _owner(hass: HomeAssistant, house: House) -> str | None:
    claim = lamp_priority(hass).claim(house.lamp)
    return None if claim is None else claim.area_id


# B1: overlapping commands ----------------------------------------------------------------


@pytest.mark.parametrize("order", ["old_first", "new_first"])
async def test_a_failed_older_on_keeps_the_newer_claim(hass, gate, order) -> None:
    """Occupied, left, occupied again; the first ON fails, the second succeeds."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await _move(hass, house.motions[0], STATE_OFF)
    await _move(hass, house.motions[0], STATE_ON)
    assert len(gate.calls) == 2

    answers = [(0, FAIL), (1, OK)]
    for index, result in answers if order == "old_first" else answers[::-1]:
        await gate.answer(index, result)
    gate.closed = False
    await hass.async_block_till_done()

    assert house.state() == STATE_ON
    assert _owner(hass, house) == house.hall

    # Another Area comes and goes: the Hall still needs the lamp.
    await _motion(hass, house.motions[1], STATE_ON)
    await _leave(hass, house, 1)
    assert house.state() == STATE_ON


async def test_both_ons_failing_releases_the_claim(hass, gate) -> None:
    """No executed ON: nothing is claimed, whatever the order of the failures."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await _move(hass, house.motions[0], STATE_OFF)
    await _move(hass, house.motions[0], STATE_ON)

    await gate.answer(0, FAIL)
    await gate.answer(1, FAIL)
    await hass.async_block_till_done()

    assert _owner(hass, house) is None and len(gate.calls) == 2


# W1: leaving while the ON is in flight --------------------------------------------------


async def test_leaving_while_the_on_runs_switches_off_afterwards(hass, gate) -> None:
    """The ON succeeds after everybody left: one OFF follows."""
    house = await _dark_house(hass)
    calls = _record_calls(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await _move(hass, house.motions[0], STATE_OFF)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await _spin()

    await gate.answer(0, OK)
    await hass.async_block_till_done()

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls, "turn_off")) == 1, calls


# W3: failed priority --------------------------------------------------------------------


async def test_the_waiting_area_takes_over_after_a_failed_on(hass, gate) -> None:
    """The Office waited; the Hall's ON fails: the Office switches without new motion."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await _move(hass, house.motions[1], STATE_ON)
    assert len(gate.calls) == 1

    await gate.answer(0, FAIL)
    assert len(gate.calls) == 2
    await gate.answer(1, OK)
    gate.closed = False
    await hass.async_block_till_done()

    assert house.state() == STATE_ON and _owner(hass, house) == house.office


async def test_a_broken_lamp_causes_no_retry_storm(hass, gate) -> None:
    """Every Area tries once; then it stays quiet."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await _move(hass, house.motions[1], STATE_ON)

    await gate.answer(0, FAIL)
    await gate.answer(1, FAIL)
    await _advance(hass, 120)
    await _spin()

    assert len(gate.calls) == 2 and _owner(hass, house) is None


# W4: delayed report ---------------------------------------------------------------------


async def test_a_late_report_of_the_own_on_is_no_manual_choice(hass, gate) -> None:
    """The device reports after Home Assistant dropped the call's context."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await gate.answer(0, SILENT)
    await hass.async_block_till_done()
    assert house.state() == STATE_OFF

    hass.states.async_set(house.lamp, STATE_ON)  # new context, much later
    await hass.async_block_till_done()
    assert not house.override()

    # The expectation is used up: the next change is a person's.
    hass.states.async_set(house.lamp, STATE_OFF)
    await hass.async_block_till_done()
    assert house.override()


async def test_a_report_after_a_foreign_call_is_not_ours(hass, gate) -> None:
    """Somebody called the lamp meanwhile: its next report is a person's."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await gate.answer(0, SILENT)
    await hass.async_block_till_done()

    await house.user("turn_off")  # changes nothing, but ends the expectation
    hass.states.async_set(house.lamp, STATE_ON)
    await hass.async_block_till_done()

    assert house.override()


async def test_a_report_with_a_user_is_never_ours(hass, gate) -> None:
    """A change carrying a user is that user's, also in the expected direction."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await gate.answer(0, SILENT)
    await hass.async_block_till_done()

    hass.states.async_set(house.lamp, STATE_ON, context=Context(user_id="somebody"))
    await hass.async_block_till_done()

    assert house.override()


@pytest.mark.parametrize("order", ["old_first", "new_first"])
async def test_an_outdated_answer_does_not_touch_the_newer_command(
    hass, gate, order
) -> None:
    """Neither its marker nor its failure belongs to the older command."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await _move(hass, house.motions[0], STATE_OFF)
    await _move(hass, house.motions[0], STATE_ON)

    async def _activity() -> None:
        hass.states.async_set(
            house.motions[0], STATE_ON, {"device_class": "motion", "seq": 1}
        )
        await _spin()

    if order == "old_first":
        await gate.answer(0, SILENT)
        await _activity()  # the newer ON is still pending: no third call
        assert len(gate.calls) == 2
    else:
        await gate.answer(1, SILENT)
        await gate.answer(0, FAIL)
        await _activity()  # the lamp is still off and may be switched again
        assert len(gate.calls) == 3
    gate.closed = False
    for future in gate.calls:
        if not future.done():
            future.set_result(OK)
    await hass.async_block_till_done()


async def test_a_foreign_call_ends_the_expectation(hass, gate) -> None:
    """Somebody else calls the lamp before it reported: that report is theirs."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await gate.answer(0, SILENT)
    gate.closed = False
    await house.user("turn_on", context=Context())  # no user, no parent

    assert house.state() == STATE_ON and house.override()


# W5: only switching on and off is a manual intervention ---------------------------------


async def _lit(hass: HomeAssistant) -> House:
    house = await _dark_house(hass)
    await _motion(hass, house.motions[0], STATE_ON)
    assert house.state() == STATE_ON and not house.override()
    return house


def _make_dimmable(hass: HomeAssistant, lamp: str) -> None:
    entity = hass.data[LIGHT_COMPONENT].get_entity(lamp)
    entity._attr_supported_color_modes = {ColorMode.HS, ColorMode.COLOR_TEMP}
    entity._attr_color_mode = ColorMode.HS
    entity.brightness = 255
    entity.hs_color = (0, 0)
    entity.async_write_ha_state()


@pytest.mark.parametrize(
    "way",
    ["device_brightness", "device_colour", "service_brightness", "service_temperature"],
)
async def test_dimming_and_colour_are_no_manual_intervention(
    hass, way, monkeypatch
) -> None:
    """No override, no change of the claim, and leaving still switches off."""
    house = await _lit(hass)
    monkeypatch.setattr(
        MockLight,
        "color_temp_kelvin",
        property(
            lambda self: self.__dict__.get("kelvin"),
            lambda self, value: self.__dict__.__setitem__("kelvin", value),
        ),
    )
    _make_dimmable(hass, house.lamp)
    await hass.async_block_till_done()
    before = _owner(hass, house)
    attributes = dict(hass.states.get(house.lamp).attributes)
    if way == "device_brightness":
        hass.states.async_set(house.lamp, STATE_ON, {"brightness": 40})
    elif way == "device_colour":
        hass.states.async_set(house.lamp, STATE_ON, {"hs_color": (10, 20)})
    elif way == "service_brightness":
        await house.user("turn_on", target={"entity_id": _group("hall")}, brightness=40)
    else:
        await house.user(
            "turn_on",
            target={"entity_id": _group("hall")},
            color_temp_kelvin=3000,
        )
    await hass.async_block_till_done()

    assert dict(hass.states.get(house.lamp).attributes) != attributes
    assert not house.override() and _owner(hass, house) == before
    await _leave(hass, house, 0)
    assert house.state() == STATE_OFF


@pytest.mark.parametrize("target", ["lamp", "group", "area", "device"])
async def test_switching_off_by_hand_is_a_manual_intervention(hass, target) -> None:
    """Entity, group, Area target and a device report."""
    house = await _lit(hass)
    if target == "device":
        hass.states.async_set(house.lamp, STATE_OFF)
        await hass.async_block_till_done()
    else:
        await house.user(
            "turn_off",
            target={
                "lamp": {"entity_id": house.lamp},
                "group": {"entity_id": _group("hall")},
                "area": {"area_id": house.hall},
            }[target],
        )

    assert house.override()


async def test_switching_on_by_hand_with_brightness_is_manual(hass) -> None:
    """From off to on is a manual ON, whatever else the call sets."""
    house = await _lit(hass)
    await house.user("turn_off")
    await house.user("turn_on", brightness=80)

    assert house.override() and house.state() == STATE_ON


async def test_another_areas_commands_start_no_override(hass) -> None:
    """The Office switches the shared lamp automatically; the Hall stays automatic."""
    house = await _dark_house(hass)
    await _motion(hass, house.motions[0], STATE_ON)
    await _motion(hass, house.motions[1], STATE_ON)
    await _leave(hass, house, 0)
    await _leave(hass, house, 1)
    await _motion(hass, house.motions[0], STATE_ON)
    await _motion(hass, house.motions[1], STATE_ON)

    assert not house.override("hall") and not house.override("office")


# W2: a waiting OFF across a reload ------------------------------------------------------


async def _waiting_off(hass: HomeAssistant) -> House:
    """Both occupied; the Hall leaves and waits for the Office."""
    house = await _dark_house(hass)
    await _motion(hass, house.motions[0], STATE_ON)
    await _motion(hass, house.motions[1], STATE_ON)
    await _leave(hass, house, 0)
    assert house.state() == STATE_ON
    return house


async def _office_automation_off(hass: HomeAssistant) -> None:
    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": _switch("office")}, blocking=True
    )
    await hass.async_block_till_done()


@pytest.mark.parametrize("reloads", [1, 3])
async def test_a_waiting_off_survives_reloads(hass, reloads) -> None:
    """The reload sends nothing; when nobody needs the lamp it goes off once."""
    house = await _waiting_off(hass)
    for _ in range(reloads):
        calls = _record_calls(hass)
        assert await hass.config_entries.async_reload(house.entry.entry_id)
        await hass.async_block_till_done()
        assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls

    calls = _record_calls(hass)
    await _office_automation_off(hass)
    await _leave(hass, house, 1)

    assert house.state() == STATE_OFF
    assert len(house.lamp_calls(calls, "turn_off")) == 1, calls


async def test_a_manual_choice_ends_the_waiting_off(hass) -> None:
    """Switched by hand after the reload: no automatic OFF follows."""
    house = await _waiting_off(hass)
    assert await hass.config_entries.async_reload(house.entry.entry_id)
    await hass.async_block_till_done()
    await house.user("turn_off")
    await house.user("turn_on")
    await _office_automation_off(hass)

    assert house.state() == STATE_ON


# B2: renamed group entity ---------------------------------------------------------------


@pytest.mark.parametrize("renamed", ["hall", "office"], ids=["owner", "waiting"])
async def test_renaming_a_group_keeps_its_claim(hass, renamed) -> None:
    """The same group under another entity ID keeps its place."""
    house = await _dark_house(hass)
    await _motion(hass, house.motions[0], STATE_ON)
    await _motion(hass, house.motions[1], STATE_ON)
    calls = _record_calls(hass)

    er.async_get(hass).async_update_entity(
        _group(renamed), new_entity_id=f"light.renamed_{renamed}_overhead"
    )
    await hass.async_block_till_done()

    claim = lamp_priority(hass).claim(house.lamp)
    assert (claim.area_id, claim.waiting) == (house.hall, (house.office,))
    assert house.lamp_calls(calls) == [], calls

    # The other Area leaves: the remaining one keeps the lamp on.
    await _leave(hass, house, 1 if renamed == "hall" else 0)
    assert house.state() == STATE_ON
    await _leave(hass, house, 0 if renamed == "hall" else 1)
    assert house.state() == STATE_OFF


async def test_renaming_a_group_keeps_its_manual_override(hass) -> None:
    """A person's choice stays with the renamed group."""
    house = await _lit(hass)
    await house.user("turn_off")
    new_id = "light.renamed_hall_overhead"

    er.async_get(hass).async_update_entity(_group("hall"), new_entity_id=new_id)
    await hass.async_block_till_done()

    assert hass.states.get(new_id).attributes["manual_override"]


async def test_a_disabled_group_loses_its_claim(hass) -> None:
    """Disabled is no rename: another Area may switch the lamp off."""
    house = await _dark_house(hass)
    await _motion(hass, house.motions[0], STATE_ON)
    er.async_get(hass).async_update_entity(
        _group("hall"), disabled_by=er.RegistryEntryDisabler.USER
    )
    await hass.async_block_till_done()
    assert _owner(hass, house) is None

    await _motion(hass, house.motions[1], STATE_ON)
    await _leave(hass, house, 1)
    assert house.state() == STATE_OFF


# B3: occupancy phases -------------------------------------------------------------------


async def test_a_gap_starts_a_new_occupancy(hass, freezer) -> None:
    """Unloaded, left, hours later somebody returns: not extended."""
    house = await Extended().build(hass)
    await _lux(hass, DARK_LUX)
    await _sense(house, STATE_ON)
    await _later(house, freezer, 120)
    assert "extended" in _states(house)

    assert await hass.config_entries.async_unload(house.entry.entry_id)
    await hass.async_block_till_done()
    await _sense(house, STATE_OFF)
    await hass.services.async_call(
        "light", "turn_off", {"entity_id": house.lamp}, blocking=True
    )
    await _later(house, freezer, 5 * 3600)
    await _sense(house, STATE_ON)
    calls = _record_calls(hass)
    assert await hass.config_entries.async_setup(house.entry.entry_id)
    await hass.async_block_till_done()

    assert "extended" not in _states(house), _states(house)
    assert house.lamp_calls(calls, "turn_on") == [], calls


async def test_continuous_occupancy_stays_extended_over_reloads(hass, freezer) -> None:
    """Several reloads while somebody stays: the same occupancy."""
    house = await Extended().build(hass)
    await _lux(hass, DARK_LUX)
    await _sense(house, STATE_ON)
    await _later(house, freezer, 120)

    for _ in range(3):
        assert await hass.config_entries.async_reload(house.entry.entry_id)
        await hass.async_block_till_done()
        await _later(house, freezer, 45)
        assert "extended" in _states(house), _states(house)
        assert house.state() == STATE_ON


# Further lifecycle cases ----------------------------------------------------------------


async def test_a_failed_late_on_leaves_no_trap_for_a_person(hass, gate) -> None:
    """The ON of an empty Area fails; switching on by hand later stays on."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    await _move(hass, house.motions[0], STATE_OFF)
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=5))
    await _spin()
    await gate.answer(0, FAIL)
    gate.closed = False
    await hass.async_block_till_done()

    calls = _record_calls(hass)
    entity = hass.data[LIGHT_COMPONENT].get_entity(house.lamp)
    entity.turn_on()  # at the device
    entity.async_write_ha_state()
    await hass.async_block_till_done()
    await _advance(hass, 60)

    assert house.state() == STATE_ON
    assert house.lamp_calls(calls) == [], calls


async def test_renaming_while_the_on_runs_keeps_the_need(hass, gate) -> None:
    """The rename overtakes the command: the group still ends up on and claiming."""
    house = await _dark_house(hass)
    gate.closed = True
    await _move(hass, house.motions[0], STATE_ON)
    er.async_get(hass).async_update_entity(
        _group("hall"), new_entity_id="light.renamed_hall_overhead"
    )
    await _spin()
    gate.closed = False
    await gate.answer(0, OK)
    await hass.async_block_till_done()

    assert house.state() == STATE_ON and _owner(hass, house) == house.hall
    await _leave(hass, house, 0)
    assert house.state() == STATE_OFF


async def test_a_child_context_of_an_own_call_is_own(hass) -> None:
    """A device integration that derives a context from the call changes nothing."""
    calls: list[Context] = []

    @callback
    def _remember(event) -> None:
        if event.data["domain"] == "light":
            calls.append(event.context)

    hass.bus.async_listen(EVENT_CALL_SERVICE, _remember)
    house = await _lit(hass)

    hass.states.async_set(house.lamp, STATE_OFF, context=Context(parent_id=calls[0].id))
    await hass.async_block_till_done()

    assert not house.override()


def _overhead(hass: HomeAssistant, area_id: str):
    return next(
        group
        for group in _active_groups(hass)
        if group.need_key == (area_id, "overhead_lights")
    )


@pytest.mark.parametrize("holder", ["hall", "office"])
async def test_an_override_ends_a_waiting_off(hass, holder) -> None:
    """Own or another group's override: nothing is made up any more."""
    house = await _waiting_off(hass)
    if holder == "office":
        _overhead(hass, house.office)._set_manual_override(True)
    else:
        for group in _active_groups(hass):
            if group.wishes_off:
                group._set_manual_override(True)

    await _office_automation_off(hass)

    assert house.state() == STATE_ON
    assert not any(g.wishes_off for g in _active_groups(hass))


async def test_an_override_of_an_empty_area_protects_nothing(hass) -> None:
    """Only an occupied Area's manual choice holds a lamp."""
    house = await _dark_house(hass)
    group = _overhead(hass, house.office)
    assert not group.area.is_occupied()
    group._set_manual_override(True)

    await _motion(hass, house.motions[0], STATE_ON)

    assert house.state() == STATE_ON


async def test_a_restored_occupancy_is_not_extended_after_a_restart(
    hass, freezer
) -> None:
    """Stored states and an old start of occupation: the occupation begins anew."""
    mock_restore_cache(
        hass,
        [
            State(
                "binary_sensor.adaptive_areas_presence_tracking_hall_area_state",
                STATE_ON,
                {
                    "states": ["occupied", "extended"],
                    "occupied_since": (
                        dt_util.utcnow() - timedelta(hours=5)
                    ).isoformat(),
                },
            )
        ],
    )
    house = await Extended().build(hass, restart=True)
    await _sense(house, STATE_ON)
    await _later(house, freezer, 5)

    assert "extended" not in _states(house), _states(house)


@pytest.mark.usefixtures("probe_devices", "lamps")
async def test_legacy_entries_keep_a_waiting_off_over_a_reload(hass) -> None:
    """One entry per Area: reloading the waiting one still switches off later."""
    entries = {
        "a": rt._area_entry("a", [rt.LIGHT], [rt.LIGHT]),
        "b": rt._area_entry("b", [rt.LIGHT], [rt.LIGHT]),
    }

    async def _reload(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_reload(entries["a"].entry_id)
        await hass_.async_block_till_done()

    await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._free("a"),
            _reload,
            rt._expect(STATE_ON),
            rt._free("b"),
            rt._expect(STATE_OFF),
        ],
    )
