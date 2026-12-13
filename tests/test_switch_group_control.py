"""Switching a switch group by hand from the Control Center (work package C2).

Real entry, real group entities, the real WebSocket API. The switches report when the
test says so, so service calls and reported states are checked separately.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.translation import async_get_translations
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    DOMAIN,
)
from tests.test_switch_group_configuration import (  # noqa: F401  (fixtures)
    HOLD,
    KITCHEN,
    LIVING,
    _entry_with_hold,
    _group,
    _settle,
    _setup,
    entries_fixture,
)
from tests.test_switch_group_timing import (  # noqa: F401  (fixtures)
    A,
    B,
    C,
    Room,
    build,
    devices_fixture,
    groups,
)

COMMAND = "adaptive_areas/switch_switch_group"
SLEEP, TASK, ALL = "sleep_switches", "task_switches", "all_switches"
# The task group turns b on while occupied.
TASKS = groups(task=([B], "turn_on", ["occupied"]))
# The sleep group shares a with the task group and is not active.
SHARED = groups(([A], "turn_on", ["sleep"]), ([A, B], "turn_on", ["occupied"]))


class Panel:
    """The Control Center's requests and the users behind the switch actions."""

    def __init__(self, hass: HomeAssistant, client: Any) -> None:
        """Record every switch action with its user."""
        self.hass = hass
        self.client = client
        self.users: list[tuple[str, Any, str | None]] = []

        @callback
        def _record(event: Event) -> None:
            if event.data["domain"] == SWITCH_DOMAIN:
                self.users.append(
                    (
                        event.data["service"],
                        event.data["service_data"].get("entity_id"),
                        event.context.user_id,
                    )
                )

        hass.bus.async_listen("call_service", _record)

    async def request(self, message: dict[str, Any]) -> dict[str, Any]:
        """Send one command and let Home Assistant settle."""
        await self.client.send_json_auto_id(message)
        response = await self.client.receive_json()
        await _settle(self.hass)
        return response

    async def switch(
        self, category: str, on: bool, area: str = KITCHEN
    ) -> dict[str, Any]:
        """Press On or Off."""
        return await self.request(
            {"type": COMMAND, "area_id": area, "category": category, "on": on}
        )

    async def controls(self, area: str = KITCHEN) -> list[dict[str, Any]]:
        """Read the groups the Room details offer."""
        response = await self.request(
            {"type": "adaptive_areas/get_area", "area_id": area}
        )
        assert response["success"], response
        return response["result"]["switch_group_controls"]


def _refused(response: dict[str, Any]) -> str:
    assert response["success"] is False, response
    return response["error"]["translation_key"]


def _attr(room: Room, category: str, name: str) -> Any:
    key = "switch_group" if category == ALL else category
    return room.hass.states.get(_group(room.hass, key).entity_id).attributes[name]


async def _decide(room: Room) -> None:
    """Send an unchanged presence event, as the clear timeout produces them."""
    room.group(TASK).area_controller.async_decide((set(), set()))
    await _settle(room.hass)


async def _panel(hass, entries, devices, hass_ws_client, config, on=()):
    room = await build(hass, entries, devices, config, on)
    return room, Panel(hass, await hass_ws_client(hass))


# What is offered -------------------------------------------------------------------------


async def test_the_existing_groups_are_offered(
    hass, entries, devices, hass_ws_client
) -> None:
    """Every group that exists, with its entity; no state is copied."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, SHARED)
    controls = await panel.controls()
    assert [c["category"] for c in controls] == [SLEEP, TASK, ALL]
    assert [c["entity_id"] for c in controls] == [
        _group(hass, key).entity_id for key in (SLEEP, TASK, "switch_group")
    ]
    assert not any(c["blocked"] for c in controls)
    assert not {"state", "controlling", "held_switches"} & set(controls[0])


async def test_a_group_that_does_not_exist_is_not_offered(
    hass, entries, devices, hass_ws_client
) -> None:
    """No sleep switches configured, no sleep group."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    assert [c["category"] for c in await panel.controls()] == [TASK, ALL]
    assert _refused(await panel.switch(SLEEP, True)) == "switch_group_not_found"
    assert room.log == []


@pytest.mark.parametrize(
    ("area", "category", "key"),
    [
        ("nowhere", TASK, "switch_group_area_not_found"),
        (KITCHEN, "other_switches", "switch_group_not_found"),
        (KITCHEN, A, "switch_group_not_found"),
        (LIVING, TASK, "switch_group_area_not_found"),
    ],
    ids=["unknown-area", "unknown-category", "entity-as-category", "not-loaded-area"],
)
async def test_unknown_targets_switch_nothing(
    hass, entries, devices, hass_ws_client, area, category, key
) -> None:
    """The client names Areas and categories, never entities."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    assert _refused(await panel.switch(category, True, area)) == key
    assert room.log == [] and panel.users == []


async def test_non_administrators_get_neither_groups_nor_the_command(
    hass, entries, devices, hass_ws_client, hass_read_only_access_token
) -> None:
    """The server, not the panel, is the boundary."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    panel.client = await hass_ws_client(hass, hass_read_only_access_token)
    response = await panel.switch(TASK, True)
    assert response["success"] is False
    assert response["error"]["code"] == "unauthorized"
    area = await panel.request({"type": "adaptive_areas/get_area", "area_id": KITCHEN})
    assert "switch_group_controls" not in area["result"]
    assert room.log == []


# Switching by hand -----------------------------------------------------------------------


@pytest.mark.parametrize("already", [False, True], ids=["change", "already-there"])
@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
async def test_on_and_off_are_native_actions_and_a_manual_choice(
    hass, entries, devices, hass_ws_client, on, already
) -> None:
    """Also when the group already has that state."""
    config = groups(task=([B, C], "turn_on" if on else "turn_off", ["accented"]))
    start = ("b", "c") if on is already else ()
    room, panel = await _panel(hass, entries, devices, hass_ws_client, config, start)
    await room.occupy()
    room.log.clear()
    panel.users.clear()
    assert (await panel.switch(TASK, on))["success"]
    wanted = STATE_ON if on else STATE_OFF
    entity_id = _group(hass, TASK).entity_id
    service, target, user = panel.users[0]
    assert (service, target) == (SERVICE_TURN_ON if on else SERVICE_TURN_OFF, entity_id)
    assert user is not None  # the administrator's context
    assert room.sent("b") == room.sent("c") == [wanted]
    assert room.state("b", "c") == [wanted, wanted]
    assert _attr(room, TASK, "controlling") is False
    assert _attr(room, TASK, "held_switches") == [B, C]


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
async def test_the_automation_respects_the_choice_until_clear(
    hass, entries, devices, hass_ws_client, on
) -> None:
    """Unchanged presence does not undo it; a clear Area releases it."""
    action = "turn_off" if on else "turn_on"
    config = groups(task=([B], action, ["occupied"]))
    room, panel = await _panel(
        hass, entries, devices, hass_ws_client, config, ("b",) if on else ()
    )
    await room.occupy()
    await panel.switch(TASK, on)
    room.log.clear()
    await _decide(room)
    await _decide(room)
    assert room.log == []
    assert room.state("b") == [STATE_ON if on else STATE_OFF]
    await room.occupy(False)
    assert _attr(room, TASK, "controlling") is True
    assert _attr(room, TASK, "held_switches") == []
    await room.occupy()
    assert room.state("b") == [STATE_OFF if on else STATE_ON]


async def test_the_native_group_action_is_the_same_manual_choice(
    hass, entries, devices
) -> None:
    """From any Home Assistant surface, also when the group state does not change."""
    config = groups(task=([B, C], "turn_off", ["occupied"]))
    room = await build(hass, entries, devices, config)
    await room.occupy()
    await hass.services.async_call(
        SWITCH_DOMAIN,
        SERVICE_TURN_OFF,
        {ATTR_ENTITY_ID: _group(hass, TASK).entity_id},
        blocking=True,
        context=Context(),
    )
    await _settle(hass)
    assert _attr(room, TASK, "controlling") is False


async def test_the_automation_itself_is_no_manual_choice(
    hass, entries, devices
) -> None:
    """Its own group calls carry its own context."""
    room = await build(hass, entries, devices, TASKS)
    for occupied in (True, False, True):
        await room.occupy(occupied)
    assert _attr(room, TASK, "controlling") is True
    assert _attr(room, TASK, "held_switches") == []


async def test_a_choice_while_the_area_is_clear_holds_nothing(
    hass, entries, devices, hass_ws_client
) -> None:
    """The existing rule: an override ends with the Area being clear."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    await panel.switch(TASK, True)
    assert _attr(room, TASK, "controlling") is True
    assert _attr(room, TASK, "held_switches") == []


# Shared switches and the combined group --------------------------------------------------


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
async def test_a_shared_switch_is_held_for_every_group(
    hass, entries, devices, hass_ws_client, on
) -> None:
    """Neither the other group's main nor its opposite action undoes the choice."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, SHARED)
    await room.occupy()
    await panel.switch(SLEEP, on)
    assert _attr(room, SLEEP, "controlling") is False
    assert _attr(room, TASK, "controlling") is True
    assert _attr(room, TASK, "held_switches") == [A]
    assert _attr(room, ALL, "held_switches") == [A]
    room.log.clear()
    await _decide(room)
    assert room.sent("a") == []
    assert room.state("a") == [STATE_ON if on else STATE_OFF]
    assert _attr(room, TASK, "controlling") is True


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
async def test_the_combined_group_is_a_choice_for_all_its_switches(
    hass, entries, devices, hass_ws_client, on
) -> None:
    """Every member is held until the Area is clear."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, SHARED)
    await room.occupy()
    assert (await panel.switch(ALL, on))["success"]
    wanted = STATE_ON if on else STATE_OFF
    assert room.state("a", "b") == [wanted, wanted]
    for category in (SLEEP, TASK, ALL):
        assert _attr(room, category, "controlling") is False
    room.log.clear()
    await _decide(room)
    assert room.log == []
    await room.occupy(False)
    for category in (SLEEP, TASK, ALL):
        assert _attr(room, category, "controlling") is True
        assert _attr(room, category, "held_switches") == []


async def test_a_choice_during_contradicting_main_actions(
    hass, entries, devices, hass_ws_client
) -> None:
    """The conflict is shown; the person decides and the automation stays out."""
    config = groups(([A], "turn_off", ["occupied"]), ([A], "turn_on", ["occupied"]))
    room, panel = await _panel(hass, entries, devices, hass_ws_client, config)
    await room.occupy()
    assert room.log == []
    for category in (SLEEP, TASK, ALL):
        assert _attr(room, category, "conflicting_switches") == [A]
    await panel.switch(TASK, True)
    room.log.clear()
    await _decide(room)
    assert room.log == []
    assert room.state("a") == [STATE_ON]
    await room.occupy(False)
    assert _attr(room, TASK, "conflicting_switches") == []


async def test_areas_do_not_affect_each_other(
    hass, entries, devices, hass_ws_client
) -> None:
    """Two Areas with their own groups."""
    kitchen = _entry_with_hold(TASKS).options[CONF_AREAS][KITCHEN]
    living = _entry_with_hold(groups(task=([C], "turn_on", ["occupied"]))).options[
        CONF_AREAS
    ][KITCHEN]
    base = _entry_with_hold(TASKS)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=base.unique_id,
        version=base.version,
        minor_version=base.minor_version,
        data=dict(base.data),
        options={
            **base.options,
            CONF_AREAS: {
                KITCHEN: kitchen,
                LIVING: {**living, "id": LIVING, "name": "Living"},
            },
        },
    )
    await _setup(hass, entries, entry)
    room = Room(hass, *devices)
    panel = Panel(hass, await hass_ws_client(hass))
    room.log.clear()
    assert (await panel.switch(TASK, True, LIVING))["success"]
    assert room.log == [(STATE_ON, C)]
    assert (await panel.switch(TASK, True, KITCHEN))["success"]
    assert room.log == [(STATE_ON, C), (STATE_ON, B)]


# Slow devices and concurrency ------------------------------------------------------------


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
async def test_a_choice_while_an_automatic_command_is_unreported(
    hass, entries, devices, hass_ws_client, on
) -> None:
    """The expected report of the automation does not swallow the manual action."""
    action = "turn_off" if on else "turn_on"
    config = groups(task=([B], action, ["occupied"]))
    room, panel = await _panel(
        hass, entries, devices, hass_ws_client, config, ("b",) if on else ()
    )
    room.slow()
    await room.occupy()  # automatic command sent, not reported
    await panel.switch(TASK, on)
    assert _attr(room, TASK, "controlling") is False
    assert room.state("b") == [STATE_ON if on else STATE_OFF]  # nothing claimed
    await room.report()
    room.log.clear()
    await _decide(room)
    assert room.log == []
    assert room.state("b") == [STATE_ON if on else STATE_OFF]


async def test_late_reports_after_a_choice_change_no_other_group(
    hass, entries, devices, hass_ws_client
) -> None:
    """Reports of both commands are known; only the operated group is held."""
    config = groups(([A], "turn_on", ["sleep"]), ([A, B], "turn_on", ["occupied"]))
    room, panel = await _panel(hass, entries, devices, hass_ws_client, config)
    room.slow()
    await room.occupy()
    await panel.switch(SLEEP, False)
    await room.report()
    assert _attr(room, TASK, "controlling") is True
    assert room.state("a", "b") == [STATE_OFF, STATE_ON]
    room.log.clear()
    await _decide(room)
    assert room.log == []


async def test_a_manual_switch_after_the_reports_is_still_recognised(
    hass, entries, devices, hass_ws_client
) -> None:
    """Accepting intermediate states ends with the last expected report."""
    config = groups(([A], "turn_on", ["sleep"]), ([A, B], "turn_on", ["occupied"]))
    room, panel = await _panel(hass, entries, devices, hass_ws_client, config)
    room.slow()
    await room.occupy()
    await panel.switch(SLEEP, False)
    await room.report()
    assert _attr(room, TASK, "controlling") is True
    room.switches["b"]._state = STATE_OFF  # switched at the device
    room.switches["b"].async_write_ha_state()
    await _settle(hass)
    assert _attr(room, TASK, "controlling") is False


async def test_two_quick_commands_are_carried_out_in_order(
    hass, entries, devices, hass_ws_client
) -> None:
    """The last one counts, before and after the reports."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    await room.occupy()
    room.slow()
    room.log.clear()
    await panel.switch(TASK, False)
    await panel.switch(TASK, True)
    assert room.sent("b") == [STATE_OFF, STATE_ON]
    await room.report()
    assert room.state("b") == [STATE_ON]
    await _decide(room)
    assert room.sent("b") == [STATE_OFF, STATE_ON]


async def test_a_choice_while_an_automatic_call_is_running(
    hass, entries, devices, hass_ws_client
) -> None:
    """The later manual OFF is the final state."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    gate = room.switches["b"].gate = asyncio.Event()
    try:
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: HOLD}, blocking=True
        )
        await asyncio.sleep(0.05)
        assert room.sent("b") == [STATE_ON]
        await panel.client.send_json_auto_id(
            {"type": COMMAND, "area_id": KITCHEN, "category": TASK, "on": False}
        )
        await asyncio.sleep(0.05)
    finally:
        gate.set()
    assert (await panel.client.receive_json())["success"]
    await _settle(hass)
    assert room.sent("b") == [STATE_ON, STATE_OFF]
    assert room.state("b") == [STATE_OFF]
    assert _attr(room, TASK, "controlling") is False


# Device states and failures --------------------------------------------------------------


async def test_an_unavailable_group_is_refused(
    hass, entries, devices, hass_ws_client
) -> None:
    """No action for a group Home Assistant cannot reach."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    room.switches["b"]._attr_available = False
    room.switches["b"].async_write_ha_state()
    await _settle(hass)
    assert hass.states.get(_group(hass, TASK).entity_id).state == STATE_UNAVAILABLE
    assert _refused(await panel.switch(TASK, True)) == "switch_group_unavailable"
    assert room.log == []


async def test_an_unknown_state_can_still_be_switched(
    hass, entries, devices, hass_ws_client
) -> None:
    """Unknown is not unavailable."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    hass.states.async_set(B, STATE_UNKNOWN)
    await _settle(hass)
    assert (await panel.switch(TASK, True))["success"]
    assert room.sent("b") == [STATE_ON]


async def test_a_failing_action_is_reported_without_details(
    hass, entries, devices, hass_ws_client
) -> None:
    """A translated error, no internal message and no claimed state."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    room.switches["b"].fail = True
    response = await panel.switch(TASK, True)
    assert _refused(response) == "switch_group_command_failed"
    assert "rejected" not in response["error"]["message"]
    assert room.state("b") == [STATE_OFF]
    assert "manual_command_failed" in room.reasons()
    assert "manual_command" not in room.reasons()
    assert _attr(room, TASK, "controlling") is True


# Failed and partly failed commands -------------------------------------------------------

# The task group turns b and c on while occupied.
PAIR = groups(task=([B, C], "turn_on", ["occupied"]))


def _answer(switch: Any, *steps: tuple[asyncio.Event | None, bool]) -> None:
    """Script the next calls of a switch: (wait for, raise); later ones succeed."""
    queue = list(steps)
    original = switch._command

    async def _command(state: str) -> None:
        gate, fail = queue.pop(0) if queue else (None, False)
        if gate is not None:
            await gate.wait()
        if fail:
            switch.log.append((state, switch.entity_id))
            raise RuntimeError("device rejected the command")
        await original(state)

    switch._command = _command


def _held(room: Room, category: str = TASK) -> tuple[bool, list[str]]:
    return (
        _attr(room, category, "controlling"),
        _attr(room, category, "held_switches"),
    )


@pytest.mark.parametrize("on", [True, False], ids=["on", "off"])
@pytest.mark.parametrize("category", [TASK, ALL])
async def test_a_wholly_failed_command_leaves_no_override(
    hass, entries, devices, hass_ws_client, category, on
) -> None:
    """Nothing changed: the automation goes on, without a replacement command."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, PAIR)
    await room.occupy()
    for name in ("b", "c"):
        _answer(room.switches[name], (None, True))
    room.log.clear()
    response = await panel.switch(category, on)
    assert _refused(response) == "switch_group_command_failed"
    assert _held(room, category) == (True, [])
    assert _held(room) == (True, [])
    assert "manual_command_failed" in room.reasons()
    assert len(room.log) == 2  # the two refused calls, nothing else
    assert room.state("b", "c") == [STATE_ON, STATE_ON]


@pytest.mark.parametrize("source", ["command", "device"])
async def test_a_failed_command_keeps_an_earlier_override(
    hass, entries, devices, hass_ws_client, source
) -> None:
    """Whether the earlier one came from a command or from the device."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    await room.occupy()
    if source == "command":
        await panel.switch(TASK, False)
    else:
        room.switches["b"]._state = STATE_OFF
        room.switches["b"].async_write_ha_state()
        await _settle(hass)
    assert _held(room) == (False, [B])
    _answer(room.switches["b"], (None, True))
    assert (await panel.switch(TASK, True))["success"] is False
    assert _held(room) == (False, [B])
    room.log.clear()
    await _decide(room)
    assert room.log == []


@pytest.mark.parametrize("category", [TASK, ALL])
async def test_a_partly_failed_command_holds_only_what_it_reached(
    hass, entries, devices, hass_ws_client, category
) -> None:
    """The failed switch stays with the automation, the switched one is held."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, PAIR)
    await room.occupy()
    _answer(room.switches["c"], (None, True))
    assert (await panel.switch(category, False))["success"] is False
    assert room.state("b", "c") == [STATE_OFF, STATE_ON]
    assert _held(room) == (True, [B])
    assert "manual_command_partly_failed" in room.reasons()
    # The automation still works with c, but leaves b alone.
    room.switches["c"]._state = STATE_OFF
    room.switches["c"].async_write_ha_state()
    await _settle(hass)
    room.log.clear()
    hass.states.async_set("binary_sensor.unrelated", STATE_ON)
    await _decide(room)
    assert room.sent("b") == []
    await room.occupy(False)
    assert _held(room) == (True, [])


async def test_success_without_a_report_keeps_the_override(
    hass, entries, devices, hass_ws_client
) -> None:
    """A successful call is no proof; a device that stays unchanged is still held."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    await room.occupy()
    room.slow()
    assert (await panel.switch(TASK, False))["success"]
    room.switches["b"].pending.clear()  # the device never does it
    assert room.state("b") == [STATE_ON]
    assert _held(room) == (False, [B])


async def test_an_error_after_the_switch_changed_keeps_the_override(
    hass, entries, devices, hass_ws_client
) -> None:
    """The reported state shows that the command did reach the switch."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    await room.occupy()
    switch = room.switches["b"]
    original = switch._command

    async def _switch_then_fail(state: str) -> None:
        await original(state)
        raise RuntimeError("the answer was lost")

    switch._command = _switch_then_fail
    assert (await panel.switch(TASK, False))["success"] is False
    assert room.state("b") == [STATE_OFF]
    assert _held(room) == (False, [B])


async def test_a_failed_nested_group_stays_held(
    hass, entries, devices, hass_ws_client
) -> None:
    """What a failed inner group reached cannot be told."""
    inner = await _native_group(hass, "inner", [B, C])
    config = groups(task=([inner], "turn_on", ["occupied"]))
    room, panel = await _panel(hass, entries, devices, hass_ws_client, config)
    await room.occupy()
    _answer(room.switches["c"], (None, True))
    assert (await panel.switch(TASK, False))["success"] is False
    assert _attr(room, TASK, "controlling") is False


@pytest.mark.parametrize("late_fails", [True, False], ids=["first-fails", "both-fail"])
async def test_overlapping_commands_do_not_undo_each_other(
    hass, entries, devices, hass_ws_client, late_fails
) -> None:
    """A late failure of the first command leaves the second one's override."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    await room.occupy()
    gate = asyncio.Event()
    _answer(room.switches["b"], (gate, True), (None, not late_fails))
    try:
        await panel.client.send_json_auto_id(
            {"type": COMMAND, "area_id": KITCHEN, "category": TASK, "on": False}
        )
        await asyncio.sleep(0.05)
        await panel.client.send_json_auto_id(
            {"type": COMMAND, "area_id": KITCHEN, "category": ALL, "on": True}
        )
        second = await asyncio.wait_for(panel.client.receive_json(), 5)
        assert second["success"] is late_fails
        # The first command is still running and holds its switch meanwhile.
        assert _attr(room, TASK, "held_switches") == [B]
    finally:
        gate.set()
    assert (await panel.client.receive_json())["success"] is False
    await _settle(hass)
    assert _held(room) == ((False, [B]) if late_fails else (True, []))


async def test_a_failure_while_an_automatic_command_is_unreported(
    hass, entries, devices, hass_ws_client
) -> None:
    """The automatic report that follows is not read as a person."""
    room, panel = await _panel(hass, entries, devices, hass_ws_client, TASKS)
    room.slow()
    await room.occupy()  # ON sent, not reported
    _answer(room.switches["b"], (None, True))
    assert (await panel.switch(TASK, False))["success"] is False
    await room.report()
    assert room.state("b") == [STATE_ON]
    assert _held(room) == (True, [])
    await _decide(room)
    assert room.sent("b") == [STATE_ON, STATE_OFF]  # no replacement command


@pytest.mark.parametrize("source", ["script", "automation"])
async def test_scripts_and_automations_are_manual_choices(
    hass, entries, devices, source
) -> None:
    """Every command from outside Adaptive Areas counts."""
    room = await build(hass, entries, devices, TASKS)
    await room.occupy()
    action = {
        "action": "switch.turn_off",
        "target": {"entity_id": _group(hass, TASK).entity_id},
    }
    if source == "script":
        assert await async_setup_component(
            hass, "script", {"script": {"press": {"sequence": [action]}}}
        )
        await hass.services.async_call("script", "press", blocking=True)
    else:
        assert await async_setup_component(
            hass,
            "automation",
            {
                "automation": {
                    "trigger": {"platform": "event", "event_type": "press"},
                    "action": action,
                }
            },
        )
        hass.bus.async_fire("press")
    await _settle(hass)
    assert room.state("b") == [STATE_OFF]
    assert _held(room) == (False, [B])
    await room.occupy(False)
    assert _held(room) == (True, [])


@pytest.mark.parametrize("action", ["reload", "unload"])
async def test_a_command_failing_after_reload_or_unload(
    hass, entries, devices, hass_ws_client, action
) -> None:
    """The error is reported; no hold appears and nothing is sent."""
    room, panel = await _panel(
        hass,
        entries,
        devices,
        hass_ws_client,
        groups(task=([B], "turn_on", ["accented"])),
    )
    await room.occupy()
    gate = asyncio.Event()
    _answer(room.switches["b"], (gate, True))
    try:
        await panel.client.send_json_auto_id(
            {"type": COMMAND, "area_id": KITCHEN, "category": TASK, "on": True}
        )
        await asyncio.sleep(0.05)
        method = getattr(hass.config_entries, f"async_{action}")
        lifecycle = hass.async_create_task(method(entries[0].entry_id))
        await asyncio.sleep(0.05)
    finally:
        gate.set()
    assert (await panel.client.receive_json())["success"] is False
    assert await lifecycle
    await _settle(hass)
    assert room.sent("b") == [STATE_ON]
    if action == "reload":
        assert _held(room) == (True, [])


# Nested groups ---------------------------------------------------------------------------


async def _native_group(hass: HomeAssistant, name: str, members: list[str]) -> str:
    """Create a real Home Assistant switch group helper."""
    entry = MockConfigEntry(
        domain="group",
        title=name,
        options={
            "group_type": "switch",
            "name": name,
            "entities": members,
            "hide_members": False,
            "all": False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return f"switch.{name}"


async def test_a_nested_group_holds_the_switches_behind_it(
    hass, entries, devices, hass_ws_client
) -> None:
    """A choice on the nested group also holds b for the group that lists b."""
    inner = await _native_group(hass, "inner", [B])
    config = groups(([B], "turn_on", ["occupied"]), ([inner], "turn_on", ["accented"]))
    room, panel = await _panel(hass, entries, devices, hass_ws_client, config)
    assert not any(c["blocked"] for c in await panel.controls())
    await room.occupy()
    assert (await panel.switch(TASK, False))["success"]
    assert room.state("b") == [STATE_OFF]
    assert _attr(room, SLEEP, "held_switches") == [B]
    room.log.clear()
    await _decide(room)
    assert room.log == []


async def test_a_group_with_unknown_nested_members_is_locked(
    hass, entries, devices, hass_ws_client
) -> None:
    """A registered member without a state could be anything; others stay usable."""
    ghost = er.async_get(hass).async_get_or_create("switch", "test", "ghost")
    nested = "switch.nested"
    hass.states.async_set(nested, STATE_OFF, {"entity_id": [C, ghost.entity_id]})
    config = groups(([nested], "turn_on", ["accented"]), ([B], "turn_on", ["accented"]))
    room, panel = await _panel(hass, entries, devices, hass_ws_client, config)
    blocked = {c["category"]: c["blocked"] for c in await panel.controls()}
    assert blocked == {SLEEP: True, TASK: False, ALL: True}
    panel.users.clear()
    for category in (SLEEP, ALL):
        response = await panel.switch(category, True)
        assert _refused(response) == "switch_group_members_unknown"
    assert panel.users == []
    assert (await panel.switch(TASK, True))["success"]


# Lifecycle -------------------------------------------------------------------------------


@pytest.mark.parametrize("action", ["reload", "unload", "remove-area"])
async def test_reload_unload_and_removal_during_a_command(
    hass, entries, devices, hass_ws_client, action
) -> None:
    """The running call ends; nothing is sent afterwards."""
    room, panel = await _panel(
        hass,
        entries,
        devices,
        hass_ws_client,
        groups(task=([B], "turn_on", ["accented"])),
    )
    entry = entries[0]
    gate = room.switches["b"].gate = asyncio.Event()
    try:
        await panel.client.send_json_auto_id(
            {"type": COMMAND, "area_id": KITCHEN, "category": TASK, "on": True}
        )
        await asyncio.sleep(0.05)
        if action == "reload":
            lifecycle = hass.async_create_task(
                hass.config_entries.async_reload(entry.entry_id)
            )
        elif action == "unload":
            lifecycle = hass.async_create_task(
                hass.config_entries.async_unload(entry.entry_id)
            )
        else:
            hass.config_entries.async_update_entry(
                entry, options={**entry.options, CONF_AREAS: {}}
            )
            lifecycle = None
        await asyncio.sleep(0.05)
    finally:
        gate.set()
    assert (await panel.client.receive_json())["success"]
    if lifecycle:
        assert await lifecycle
    await _settle(hass)
    assert room.sent("b") == [STATE_ON]
    if action != "reload":
        response = await panel.switch(TASK, False)
        assert _refused(response) == "switch_group_area_not_found"
        assert room.sent("b") == [STATE_ON]


# Messages ----------------------------------------------------------------------------------


@pytest.mark.parametrize("language", ["de", "en"])
async def test_every_error_is_translated(hass, language) -> None:
    """German and English texts exist for every refusal."""
    texts = await async_get_translations(hass, language, "exceptions", {DOMAIN})
    for key in (
        "area_not_found",
        "not_found",
        "unavailable",
        "members_unknown",
        "command_failed",
    ):
        message = texts[f"component.{DOMAIN}.exceptions.switch_group_{key}.message"]
        assert message
        assert (language == "de") == any(
            word in message for word in ("Schaltergruppe", "Area gibt")
        )
