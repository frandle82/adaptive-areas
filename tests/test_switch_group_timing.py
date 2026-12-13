"""Switch groups decide from the Area state, not from when the devices report (issue #81).

The switches here do not report while the command runs: a test decides when each one
does. Assertions look at the switch actions that reached the devices and, separately, at
the states the devices report in the end.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNKNOWN,
)
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.adaptive_areas.const import (
    CONF_ACCENT_ENTITY,
    CONF_AREAS,
    CONF_SECONDARY_STATES,
    CONF_SLEEP_ENTITY,
)
from tests.const import MockAreaIds
from tests.helpers import global_config_entry, setup_mock_entities
from tests.mocks import MockSwitch
from tests.test_switch_group_configuration import (  # noqa: F401  (fixtures)
    CONTROL,
    HOLD,
    KITCHEN,
    LIVING,
    _entry_with_hold,
    _group,
    _settle,
    _setup,
    entries_fixture,
)

A, B, C = "switch.a", "switch.b", "switch.c"
SLEEPING, ACCENTING = "binary_sensor.sleeping", "binary_sensor.accenting"
SECONDARY = {CONF_SLEEP_ENTITY: SLEEPING, CONF_ACCENT_ENTITY: ACCENTING}
ORDERS = {
    "a-first": ("a", "b", "c"),
    "b-first": ("b", "a", "c"),
}


class SlowSwitch(MockSwitch):
    """A switch that reports only when the test says so."""

    def __init__(self, name: str, log: list) -> None:
        """Start off, reporting at once until the test makes it slow."""
        super().__init__(name=name, state=STATE_OFF, unique_id=name)
        self.log = log
        self.slow = False
        self.fail = False
        self.pending: list[str] = []
        self.gate: asyncio.Event | None = None

    async def _command(self, state: str) -> None:
        self.log.append((state, self.entity_id))
        if self.fail:
            raise RuntimeError("device rejected the command")
        if self.gate is not None:
            await self.gate.wait()
        self.pending.append(state)
        if not self.slow:
            self.report()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Accept the command."""
        await self._command(STATE_ON)

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Accept the command."""
        await self._command(STATE_OFF)

    def report(self) -> None:
        """Report every accepted command, in order."""
        while self.pending:
            self._state = self.pending.pop(0)
            self.async_write_ha_state()


class Room:
    """One Area with three switches and the actions that reached them."""

    def __init__(self, hass: HomeAssistant, switches: dict, log: list) -> None:
        """Keep the handles."""
        self.hass = hass
        self.switches = switches
        self.log = log

    def state(self, *names: str) -> list[str]:
        """Return the reported states."""
        return [self.hass.states.get(f"switch.{n}").state for n in names]

    def sent(self, name: str) -> list[str]:
        """Return the states this switch was commanded to."""
        return [s for s, target in self.log if target == f"switch.{name}"]

    def slow(self, *names: str) -> None:
        """Make these switches report later."""
        for name in names or self.switches:
            self.switches[name].slow = True

    async def report(self, *names: str) -> None:
        """Let switches report, one after the other."""
        for name in names or self.switches:
            self.switches[name].report()
            await _settle(self.hass)

    async def occupy(self, occupied: bool = True) -> None:
        """Set presence through the hold switch."""
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON if occupied else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: HOLD},
            blocking=True,
        )
        await _settle(self.hass)

    def group(self, category: str):
        """Return the group entity of a category."""
        entity_id = _group(self.hass, category).entity_id
        return next(
            e
            for e in self.hass.data[SWITCH_DOMAIN].entities
            if e.entity_id == entity_id
        )

    def reasons(self) -> list[str]:
        """Return the reason codes of the switch group decisions."""
        area = self.group("switch_group").area
        return [
            code
            for item in area.decision_trace.export()
            if item["feature"] == "switch_groups"
            for code in item["reason_codes"]
        ]


@pytest.fixture(name="devices")
async def devices_fixture(hass: HomeAssistant):
    """Three switches that can be made slow."""
    areas = ar.async_get(hass)
    for area_id in (KITCHEN, LIVING):
        areas.async_create(name=area_id)
    log: list = []
    switches = {n: SlowSwitch(n, log) for n in ("a", "b", "c")}
    await setup_mock_entities(
        hass, SWITCH_DOMAIN, {MockAreaIds.KITCHEN: list(switches.values())}
    )
    return switches, log


def groups(
    sleep: tuple[list[str], str, list[str]] | None = None,
    task: tuple[list[str], str, list[str]] | None = None,
    sleep_inverse: bool = True,
    task_inverse: bool = True,
) -> dict[str, Any]:
    """Build the stored configuration: (members, main action, active states)."""
    result: dict[str, Any] = {}
    for prefix, group, inverse in (
        ("sleep", sleep, sleep_inverse),
        ("task", task, task_inverse),
    ):
        if group is None:
            continue
        members, action, states = group
        result[f"{prefix}_switches"] = members
        result[f"{prefix}_switches_action"] = action
        result[f"{prefix}_switches_states"] = states
        result[f"{prefix}_switches_inverse_action"] = inverse
    return result


async def build(
    hass,
    entries,
    devices,
    config,
    on: tuple[str, ...] = (),
    secondary: dict[str, str] | None = None,
) -> Room:
    """Set up the Area with group control on and some switches already on."""
    switches, log = devices
    for name in on:
        switches[name]._state = STATE_ON
        switches[name].async_write_ha_state()
    entry = _entry_with_hold(config)
    if secondary:
        area = entry.options[CONF_AREAS][KITCHEN]
        entry = global_config_entry({**area, CONF_SECONDARY_STATES: secondary})
    await _setup(hass, entries, entry)
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: CONTROL}, blocking=True
    )
    await _settle(hass)
    log.clear()
    return Room(hass, switches, log)


OFF_WHILE_OCCUPIED = ([A], "turn_off", ["occupied"])
ON_WHILE_OCCUPIED = ([B], "turn_on", ["occupied"])


# The two cases of issue #81 --------------------------------------------------------------


@pytest.mark.parametrize("slow", [(), ("a",), ("b",), ("a", "b")])
@pytest.mark.parametrize("order", ORDERS)
async def test_clear_does_not_depend_on_report_speed(
    hass, entries, devices, slow, order
) -> None:
    """Sleep turns a off, tasks turns b on; a clear Area leaves both off."""
    room = await build(
        hass, entries, devices, groups(OFF_WHILE_OCCUPIED, ON_WHILE_OCCUPIED), ("a",)
    )
    if slow:
        room.slow(*slow)
    await room.occupy()
    await room.report(*ORDERS[order])
    room.log.clear()
    await room.occupy(False)
    assert room.sent("a") == []  # never on and off again
    assert room.sent("b") == [STATE_OFF]
    await room.report(*ORDERS[order])
    assert room.state("a", "b") == [STATE_OFF, STATE_OFF]


@pytest.mark.parametrize("slow", [False, True], ids=["immediate", "delayed"])
async def test_a_shared_switch_ends_off_at_clear(hass, entries, devices, slow) -> None:
    """Both groups turn it off while occupied; neither turns it on at clear."""
    config = groups(([A], "turn_off", ["occupied"]), ([A], "turn_off", ["occupied"]))
    room = await build(hass, entries, devices, config, ("a",))
    if slow:
        room.slow()
    await room.occupy()
    assert room.sent("a") == [STATE_OFF]  # once for both groups
    await room.report()
    room.log.clear()
    await room.occupy(False)
    await room.report()
    assert room.sent("a") == []
    assert room.state("a") == [STATE_OFF]


@pytest.mark.parametrize("slow", [False, True], ids=["immediate", "delayed"])
async def test_clear_before_the_report_still_switches_off(
    hass, entries, devices, slow
) -> None:
    """The ON is not reported yet when the Area clears: the OFF is sent anyway."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    if slow:
        room.slow()
    await room.occupy()
    await room.occupy(False)
    assert room.sent("b") == [STATE_ON, STATE_OFF]
    await room.report()
    assert room.state("b") == [STATE_OFF]


# Priorities ------------------------------------------------------------------------------


@pytest.mark.parametrize("slow", [False, True], ids=["immediate", "delayed"])
async def test_an_active_group_beats_another_groups_opposite_action(
    hass, entries, devices, slow
) -> None:
    """Sleep wants the shared switch on; the inactive task group may not switch it off."""
    config = groups(([A], "turn_on", ["occupied"]), ([A], "turn_on", ["accented"]))
    room = await build(hass, entries, devices, config, ("a",))
    if slow:
        room.slow()
    await room.occupy()
    await room.report()
    assert room.sent("a") == []
    assert room.state("a") == [STATE_ON]
    assert "superseded_by_active_group" in room.reasons()


async def test_an_active_off_beats_another_groups_opposite_on(
    hass, entries, devices
) -> None:
    """The same rule for an active switch-off."""
    config = groups(([A], "turn_off", ["occupied"]), ([A], "turn_off", ["accented"]))
    room = await build(hass, entries, devices, config, ("a",))
    await room.occupy()
    assert room.sent("a") == [STATE_OFF]
    assert room.state("a") == [STATE_OFF]


@pytest.mark.parametrize(
    ("sleep_inverse", "task_inverse", "ends"),
    [
        (True, True, [STATE_OFF, STATE_OFF]),
        (False, True, [STATE_OFF, STATE_OFF]),
        (True, False, [STATE_ON, STATE_ON]),
        (False, False, [STATE_OFF, STATE_ON]),
    ],
    ids=["both", "tasks-only", "sleep-only", "none"],
)
async def test_each_combination_of_opposite_actions(
    hass, entries, devices, sleep_inverse, task_inverse, ends
) -> None:
    """Separate switches, slow devices: only the configured opposite actions happen."""
    config = groups(OFF_WHILE_OCCUPIED, ON_WHILE_OCCUPIED, sleep_inverse, task_inverse)
    room = await build(hass, entries, devices, config, ("a",))
    room.slow()
    await room.occupy()
    await room.report()
    await room.occupy(False)
    await room.report()
    assert room.state("a", "b") == ends


async def test_without_a_conflict_nothing_changes(hass, entries, devices) -> None:
    """Separate members: main actions while occupied, the opposite at clear."""
    room = await build(
        hass, entries, devices, groups(task=([B, C], "turn_on", ["occupied"]))
    )
    await room.occupy()
    assert room.state("b", "c") == [STATE_ON, STATE_ON]
    await room.occupy(False)
    assert room.state("b", "c") == [STATE_OFF, STATE_OFF]
    assert room.sent("b") == [STATE_ON, STATE_OFF]
    assert room.group("task_switches").controlling is True


async def test_clearing_again_sends_nothing_twice(hass, entries, devices) -> None:
    """A repeated clear does not repeat a command that is on its way."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    room.slow()
    await room.occupy()
    await room.occupy(False)
    controller = room.group("task_switches").area_controller
    for _ in range(2):
        controller.async_decide((["clear"], []))
    await _settle(hass)
    assert room.sent("b") == [STATE_ON, STATE_OFF]


async def test_a_new_decision_while_a_call_is_running(hass, entries, devices) -> None:
    """The newer OFF is not dropped because the earlier ON has not returned."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    gate = room.switches["b"].gate = asyncio.Event()

    async def hold(service: str) -> None:
        # Not waited for with async_block_till_done: a call is deliberately stuck.
        await hass.services.async_call(
            SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: HOLD}, blocking=True
        )
        for _ in range(3):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))
            await asyncio.sleep(0.05)

    try:
        await hold(SERVICE_TURN_ON)
        assert room.sent("b") == [STATE_ON]
        await hold(SERVICE_TURN_OFF)
    finally:
        gate.set()
    await _settle(hass)
    assert room.sent("b") == [STATE_ON, STATE_OFF]
    assert room.state("b") == [STATE_OFF]
    assert room.group("task_switches").controlling is True


# Manual override ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "by_hand"),
    [("turn_on", SERVICE_TURN_OFF), ("turn_off", SERVICE_TURN_ON)],
    ids=["switched-off-by-hand", "switched-on-by-hand"],
)
async def test_a_manual_choice_holds_the_switch_until_clear(
    hass, entries, devices, action, by_hand
) -> None:
    """Also against another group that shares the switch."""
    config = groups(([A], action, ["occupied"]), ([A, B], action, ["accented"]))
    room = await build(
        hass, entries, devices, config, ("a",) if action == "turn_off" else ()
    )
    await room.occupy()
    await hass.services.async_call(
        SWITCH_DOMAIN,
        by_hand,
        {ATTR_ENTITY_ID: _group(hass, "sleep_switches").entity_id},
        blocking=True,
        context=Context(),
    )
    await _settle(hass)
    assert room.group("sleep_switches").controlling is False
    room.log.clear()
    hass.states.async_set("binary_sensor.unrelated", STATE_ON)
    room.group("task_switches").area_controller.async_decide((set(), {"dark"}))
    await _settle(hass)
    assert room.sent("a") == []


async def test_a_late_report_of_an_own_command_is_no_manual_choice(
    hass, entries, devices
) -> None:
    """The devices answer after the next decision was already made."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    room.slow()
    await room.occupy()
    await room.occupy(False)
    await room.occupy()
    await room.report()
    assert room.group("task_switches").controlling is True
    assert room.state("b") == [STATE_ON]
    assert room.sent("b") == [STATE_ON, STATE_OFF, STATE_ON]


# Device states -------------------------------------------------------------------------------


async def test_an_unknown_state_is_not_read_as_off(hass, entries, devices) -> None:
    """The command is sent; nothing is assumed about the device."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    await room.occupy()
    hass.states.async_set(B, STATE_UNKNOWN)
    await _settle(hass)
    room.log.clear()
    await room.occupy(False)
    assert room.sent("b") == [STATE_OFF]


async def test_an_unavailable_switch_gets_no_command(hass, entries, devices) -> None:
    """And the others are still switched, without retries."""
    room = await build(
        hass, entries, devices, groups(task=([B, C], "turn_on", ["occupied"]))
    )
    await room.occupy()
    room.switches["b"]._attr_available = False
    room.switches["b"].async_write_ha_state()
    await _settle(hass)
    room.log.clear()
    await room.occupy(False)
    assert room.log == [(STATE_OFF, C)]
    assert "switch_unavailable" in room.reasons()


async def test_a_failed_call_is_not_retried(hass, entries, devices) -> None:
    """The next decision asks again; nothing is reported as done."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    room.switches["b"].fail = True
    await room.occupy()
    assert room.sent("b") == [STATE_ON]
    assert "action_failed" in room.reasons()
    assert "action_executed" not in room.reasons()
    room.switches["b"].fail = False
    room.log.clear()
    await _settle(hass)
    assert room.log == []  # no retry of its own
    await room.occupy(False)
    await room.occupy()
    assert room.state("b") == [STATE_ON]  # a later decision asks again


async def test_a_command_a_device_never_answers_is_not_trusted_for_good(
    hass, entries, devices
) -> None:
    """After the report time limit the reported state counts again."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    room.slow()
    await room.occupy()
    await room.occupy(False)  # OFF follows the unreported ON; the device stays silent
    room.switches["b"].pending.clear()
    controller = room.group("task_switches").area_controller
    state, _ = controller._unconfirmed["switch.b"]
    controller._unconfirmed["switch.b"] = (state, 0.0)  # the time limit has passed
    room.switches["b"]._state = STATE_ON  # switched at the device
    room.switches["b"].async_write_ha_state()
    await _settle(hass)
    room.log.clear()
    controller.async_decide((["clear"], []))
    await _settle(hass)
    assert room.sent("b") == [STATE_OFF]


# Lifecycle ---------------------------------------------------------------------------------------


async def test_reload_and_unload_with_commands_on_the_way(
    hass, entries, devices
) -> None:
    """A reload decides afresh from the Area state; nothing is sent after unload."""
    room = await build(hass, entries, devices, groups(task=ON_WHILE_OCCUPIED))
    room.slow()
    await room.occupy()
    entry = entries[0]
    room.log.clear()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    # Still occupied and the switch still off: asked for once, from the current state.
    assert room.sent("b") == [STATE_ON]
    await room.report()
    assert room.state("b") == [STATE_ON]
    room.log.clear()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _settle(hass)
    assert room.log == []


# Two active main actions that contradict each other ------------------------------------------


@pytest.mark.parametrize("reports", [None, *ORDERS], ids=["immediate", *ORDERS])
@pytest.mark.parametrize("on", [(), ("a",)], ids=["a-off", "a-on"])
@pytest.mark.parametrize(
    ("sleep_action", "task_action"),
    [("turn_off", "turn_on"), ("turn_on", "turn_off")],
    ids=["sleep-off-tasks-on", "sleep-on-tasks-off"],
)
async def test_contradicting_main_actions_leave_the_switch_alone(
    hass, entries, devices, sleep_action, task_action, on, reports
) -> None:
    """Neither group wins; the switch only one of them wants is switched as usual."""
    config = groups(
        ([A], sleep_action, ["occupied"]), ([A, B], task_action, ["occupied"])
    )
    wanted = STATE_ON if task_action == "turn_on" else STATE_OFF
    room = await build(
        hass, entries, devices, config, on if wanted == STATE_ON else (*on, "b")
    )
    before = room.state("a")
    if reports:
        room.slow()
    await room.occupy()  # both become valid at the same moment
    if reports:
        await room.report(*ORDERS[reports])
    assert room.sent("a") == []
    assert room.sent("b") == [wanted]
    assert room.state("a") == before
    assert room.state("b") == [wanted]
    assert "conflicting_group_actions" in room.reasons()
    # Nothing is repeated on its own.
    room.log.clear()
    await _settle(hass)
    assert room.log == []


@pytest.mark.parametrize(
    ("ends", "on", "expected"),
    [(SLEEPING, (), STATE_ON), (ACCENTING, ("a",), STATE_OFF)],
    ids=["off-group-ends", "on-group-ends"],
)
async def test_a_resolved_conflict_is_decided_again(
    hass, entries, devices, ends, on, expected
) -> None:
    """Once only one main action is valid, exactly its command is sent."""
    config = groups(([A], "turn_off", ["sleep"]), ([A], "turn_on", ["accented"]))
    for entity_id in (SLEEPING, ACCENTING):
        hass.states.async_set(entity_id, STATE_ON)
    room = await build(hass, entries, devices, config, on, SECONDARY)
    await room.occupy()
    assert room.sent("a") == []
    assert "conflicting_group_actions" in room.reasons()
    hass.states.async_set(ends, STATE_OFF)
    await _settle(hass)
    assert room.sent("a") == [expected]
    assert room.state("a") == [expected]


async def test_a_manual_choice_during_a_conflict_holds_the_switch(
    hass, entries, devices
) -> None:
    """Also after the conflict has ended; the Area becoming clear releases it."""
    config = groups(([A], "turn_off", ["sleep"]), ([A], "turn_on", ["accented"]))
    for entity_id in (SLEEPING, ACCENTING):
        hass.states.async_set(entity_id, STATE_ON)
    room = await build(hass, entries, devices, config, (), SECONDARY)
    await room.occupy()
    await hass.services.async_call(
        SWITCH_DOMAIN,
        SERVICE_TURN_ON,
        {ATTR_ENTITY_ID: A},
        blocking=True,
        context=Context(),
    )
    await _settle(hass)
    assert room.group("sleep_switches").controlling is False
    assert room.group("task_switches").controlling is False
    room.log.clear()
    hass.states.async_set(ACCENTING, STATE_OFF)  # only the OFF group is left
    await _settle(hass)
    assert room.log == []
    assert room.state("a") == [STATE_ON]
    # The sleep state has a longer clear timeout; end it before presence ends.
    hass.states.async_set(SLEEPING, STATE_OFF)
    await _settle(hass)
    assert room.log == []
    await room.occupy(False)
    assert room.group("task_switches").controlling is True
    assert room.state("a") == [STATE_OFF]
