"""Two Areas that share one physical switch (work package M1, finding S1).

The decision for a switch must not depend on which Area's controller happens to run first.
Real entry, real group entities, switches that report only when the test says so. Both
Areas are driven through their own Presence Hold switch, so the test controls the
synchronisation points: events of both Areas in the same loop turn, or one after the other.
"""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import CONF_AREAS, DOMAIN
from tests.test_switch_group_configuration import (  # noqa: F401  (fixtures)
    KITCHEN,
    LIVING,
    _entry_with_hold,
    _settle,
    _setup,
    entries_fixture,
)
from tests.test_switch_group_timing import (  # noqa: F401  (fixtures)
    A,
    B,
    C,
    SlowSwitch,
    devices_fixture,
    groups,
)

AREAS = (KITCHEN, LIVING)
ORDERS = {"kitchen-first": AREAS, "living-first": AREAS[::-1]}


def _hold(area: str) -> str:
    return f"switch.adaptive_areas_presence_hold_{area}"


def _control(area: str) -> str:
    return f"switch.adaptive_areas_switch_groups_{area}_switch_group_control"


class House:
    """Two Areas with their own switch groups and the commands that reached the devices."""

    def __init__(self, hass, switches: dict, log: list) -> None:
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

    @property
    def coordinator(self):
        """Return the coordinator of the entry."""
        return self.hass.config_entries.async_entries(DOMAIN)[
            0
        ].runtime_data.switch_coordinator

    def controller(self, area: str):
        """Return the controller of an Area."""
        return next(c for c in self.coordinator.controllers() if c.area.id == area)

    async def call(self, entity_id: str, on: bool) -> None:
        """Call a switch action without a context of the integration."""
        await self._call(entity_id, on)

    async def _call(self, entity_id: str, on: bool) -> None:
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON if on else SERVICE_TURN_OFF,
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
        )

    async def occupy(self, *areas: str, occupied: bool = True) -> None:
        """Occupy (or clear) these Areas one after the other, settling in between."""
        for area in areas:
            await self._call(_hold(area), occupied)
            await _settle(self.hass)

    async def occupy_together(self, *areas: str, occupied: bool = True) -> None:
        """Change the presence of all these Areas before anything is allowed to settle."""
        await asyncio.gather(*(self._call(_hold(a), occupied) for a in areas))
        await _settle(self.hass)

    async def report(self, *names: str) -> None:
        """Let switches report, one after the other."""
        for name in names or self.switches:
            self.switches[name].report()
            await _settle(self.hass)

    def reasons(self, area: str) -> list[str]:
        """Return the reason codes of the switch group decisions of an Area."""
        runtime = self.hass.config_entries.async_entries(DOMAIN)[0].runtime_data
        return [
            code
            for item in runtime.areas[area].decision_trace.export()
            if item["feature"] == "switch_groups"
            for code in item["reason_codes"]
        ]


async def build(
    hass,
    entries,
    devices,
    kitchen: dict,
    living: dict,
    on: tuple[str, ...] = (),
    control: tuple[str, ...] = AREAS,
) -> House:
    """Set up both Areas with group control on and some switches already on."""
    switches, log = devices
    for name in on:
        switches[name]._state = STATE_ON
        switches[name].async_write_ha_state()
    base = _entry_with_hold(kitchen)
    living_area = _entry_with_hold(living).options[CONF_AREAS][KITCHEN]
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=base.unique_id,
        version=base.version,
        minor_version=base.minor_version,
        data=dict(base.data),
        options={
            **base.options,
            CONF_AREAS: {
                KITCHEN: base.options[CONF_AREAS][KITCHEN],
                LIVING: {**living_area, "id": LIVING, "name": "Living"},
            },
        },
    )
    await _setup(hass, entries, entry)
    for area in control:
        await hass.services.async_call(
            SWITCH_DOMAIN,
            SERVICE_TURN_ON,
            {ATTR_ENTITY_ID: _control(area)},
            blocking=True,
        )
    await _settle(hass)
    log.clear()
    return House(hass, switches, log)


TURN_ON_A = groups(task=([A], "turn_on", ["occupied"]))
TURN_OFF_A = groups(task=([A], "turn_off", ["occupied"]))


# A and B: contradicting main actions ---------------------------------------------------


@pytest.mark.parametrize("on", [(), ("a",)], ids=["a-off", "a-on"])
@pytest.mark.parametrize("order", ORDERS)
async def test_contradicting_main_actions_of_two_areas_send_nothing(
    hass, entries, devices, order, on
) -> None:
    """One Area turns the shared switch on, the other off, in the same loop turn."""
    house = await build(hass, entries, devices, TURN_ON_A, TURN_OFF_A, on)
    before = house.state("a")

    await house.occupy_together(*ORDERS[order])

    assert house.sent("a") == []  # neither Area wins
    assert house.state("a") == before


@pytest.mark.parametrize("order", ORDERS)
async def test_the_decision_does_not_depend_on_the_controller_order(
    hass, entries, devices, order
) -> None:
    """The same conflict, the Areas occupied in either order, ends in the same state."""
    house = await build(hass, entries, devices, TURN_ON_A, TURN_OFF_A)

    await house.occupy_together(*ORDERS[order])

    assert house.sent("a") == []
    assert house.state("a") == [STATE_OFF]


# D and E: no conflict ----------------------------------------------------------------


@pytest.mark.parametrize("order", ORDERS)
async def test_the_same_request_of_two_areas_is_sent_once(
    hass, entries, devices, order
) -> None:
    """Both Areas want the switch on: it is switched on, without contradicting commands."""
    house = await build(hass, entries, devices, TURN_ON_A, TURN_ON_A)

    await house.occupy_together(*ORDERS[order])

    assert house.sent("a") == [STATE_ON]  # one command, not one per Area
    assert house.state("a") == [STATE_ON]


@pytest.mark.parametrize("order", ORDERS)
async def test_one_active_main_action_is_carried_out(
    hass, entries, devices, order
) -> None:
    """Only one Area has a request that applies; it is not blocked by the other."""
    house = await build(
        hass,
        entries,
        devices,
        TURN_ON_A,
        groups(task=([A], "turn_off", ["sleep"])),
    )

    await house.occupy_together(*ORDERS[order])

    assert house.sent("a") == [STATE_ON]
    assert house.state("a") == [STATE_ON]


# F and G: main against opposite action, opposite actions among each other ---------------

ON_AT_SLEEP = groups(task=([A], "turn_on", ["sleep"]))  # occupied: asks for off
OFF_AT_SLEEP = groups(task=([A], "turn_off", ["sleep"]))  # occupied: asks for on


@pytest.mark.parametrize("order", ORDERS)
async def test_a_main_action_beats_the_opposite_action_of_another_area(
    hass, entries, devices, order
) -> None:
    """Kitchen turns the shared switch on; the living room only asks for off."""
    house = await build(hass, entries, devices, TURN_ON_A, ON_AT_SLEEP)

    await house.occupy_together(*ORDERS[order])

    assert house.sent("a") == [STATE_ON]
    assert house.state("a") == [STATE_ON]


@pytest.mark.parametrize("order", ORDERS)
async def test_opposite_actions_of_two_areas_end_off(
    hass, entries, devices, order
) -> None:
    """The existing rule among opposite actions: switching off wins."""
    house = await build(hass, entries, devices, OFF_AT_SLEEP, ON_AT_SLEEP, ("a",))

    await house.occupy_together(*ORDERS[order])

    assert house.sent("a") == [STATE_OFF]
    assert house.state("a") == [STATE_OFF]


# H: a manual choice protects the shared switch ---------------------------------------


@pytest.mark.parametrize("on", [True, False], ids=["manual-on", "manual-off"])
async def test_a_manual_choice_in_one_area_protects_the_switch_in_the_other(
    hass, entries, devices, on
) -> None:
    """The kitchen's group is operated by hand; the living room must not undo it."""
    house = await build(
        hass,
        entries,
        devices,
        groups(task=([A], "turn_on", ["sleep"])),
        TURN_OFF_A if on else TURN_ON_A,  # asks for the opposite of the choice
        () if on else ("a",),
    )
    await house.occupy(KITCHEN)
    house.log.clear()
    await house.call(f"switch.adaptive_areas_switch_groups_{KITCHEN}_task_switches", on)
    await _settle(hass)
    assert house.sent("a") == [STATE_ON if on else STATE_OFF]
    house.log.clear()

    await house.occupy(LIVING)

    assert house.sent("a") == []
    assert house.state("a") == [STATE_ON if on else STATE_OFF]


async def test_the_protection_ends_with_the_area_that_made_the_choice(
    hass, entries, devices
) -> None:
    """The kitchen clears: its hold ends; the living room acts at its next decision."""
    house = await build(
        hass, entries, devices, groups(task=([A], "turn_on", ["sleep"])), TURN_ON_A
    )
    await house.occupy(KITCHEN)
    await house.call(
        f"switch.adaptive_areas_switch_groups_{KITCHEN}_task_switches", False
    )
    await _settle(hass)
    await house.occupy(LIVING)
    assert house.sent("a") == [
        STATE_OFF
    ]  # the choice itself, nothing from the living room

    await house.occupy(KITCHEN, occupied=False)
    house.log.clear()
    house.controller(LIVING).async_decide(({"occupied"}, set()))
    await _settle(hass)

    assert house.sent("a") == [STATE_ON]


async def test_an_unrelated_area_clearing_keeps_the_protection(
    hass, entries, devices
) -> None:
    """Only the Area that made the choice releases it."""
    house = await build(
        hass, entries, devices, groups(task=([A], "turn_on", ["sleep"])), TURN_ON_A
    )
    await house.occupy(KITCHEN)
    await house.call(
        f"switch.adaptive_areas_switch_groups_{KITCHEN}_task_switches", False
    )
    await _settle(hass)
    await house.occupy(LIVING)
    await house.occupy(LIVING, occupied=False)
    house.log.clear()

    house.controller(LIVING).async_decide(({"occupied"}, set()))
    await _settle(hass)

    assert house.sent("a") == []


# Own commands are not manual choices of the other Area ---------------------------------


async def test_a_command_of_one_area_is_no_manual_choice_of_the_other(
    hass, entries, devices
) -> None:
    """The living room only watches the switch; the kitchen switches it on."""
    quiet = groups(task=([A], "turn_on", ["sleep"]), task_inverse=False)
    house = await build(hass, entries, devices, TURN_ON_A, quiet)
    await house.occupy(LIVING)

    await house.occupy(KITCHEN)

    assert house.state("a") == [STATE_ON]
    group = hass.states.get(
        f"switch.adaptive_areas_switch_groups_{LIVING}_task_switches"
    )
    assert group.attributes["controlling"] is True


# C: a command that is not reported yet --------------------------------------------------


@pytest.mark.parametrize("order", ORDERS)
async def test_an_unreported_command_does_not_invite_a_counter_command(
    hass, entries, devices, order
) -> None:
    """Kitchen's on is on its way; the living room then wants the switch off."""
    # The first Area's command must change something: it is the opposite of the start.
    house = await build(
        hass,
        entries,
        devices,
        TURN_ON_A,
        TURN_OFF_A,
        ("a",) if order == "living-first" else (),
    )
    house.switches["a"].slow = True
    first, second = ORDERS[order]
    await house.occupy(first)
    sent = house.sent("a")
    assert len(sent) == 1

    await house.occupy(second)

    assert house.sent("a") == sent  # nothing new while the first one is unreported
    await house.report("a")
    assert house.state("a") == [sent[0]]


# J: independent members of the same groups ----------------------------------------------


@pytest.mark.parametrize("order", ORDERS)
async def test_the_conflict_of_one_switch_leaves_the_others_alone(
    hass, entries, devices, order
) -> None:
    """A is contested; b (kitchen) and c (living room) are decided as usual."""
    house = await build(
        hass,
        entries,
        devices,
        groups(task=([A, B], "turn_on", ["occupied"])),
        groups(task=([A, C], "turn_off", ["occupied"]), task_inverse=False),
        ("c",),
    )

    await house.occupy_together(*ORDERS[order])

    assert house.sent("a") == []
    assert house.sent("b") == [STATE_ON]
    assert house.sent("c") == [STATE_OFF]


# The same loop turn, injected: no dependence on how the tasks happen to interleave -------


def _inject(
    house: House, order: tuple[str, ...], states=frozenset({"occupied"})
) -> None:
    """Let the Areas report a change one after the other without yielding in between."""
    for area in order:
        house.controller(area).async_decide((set(states), set()))


async def _occupied_without_control(hass, entries, devices, kitchen, living, on=()):
    """Both Areas occupied; the automation of both is still off."""
    house = await build(hass, entries, devices, kitchen, living, on, control=())
    await house.occupy(*AREAS)
    for area in AREAS:
        await house.call(_control(area), True)
    await _settle(hass)
    house.log.clear()
    return house


@pytest.mark.parametrize("on", [(), ("a",)], ids=["a-off", "a-on"])
@pytest.mark.parametrize("order", ORDERS)
async def test_one_loop_turn_has_no_winner_whatever_the_controller_order(
    hass, entries, devices, order, on
) -> None:
    """Both controllers report before the loop turn ends; the first one does not win."""
    house = await _occupied_without_control(
        hass, entries, devices, TURN_ON_A, TURN_OFF_A, on
    )
    before = house.state("a")

    _inject(house, ORDERS[order])
    await _settle(hass)

    assert house.sent("a") == []
    assert house.state("a") == before
    for area in AREAS:
        assert "conflicting_group_actions" in house.reasons(area)


@pytest.mark.parametrize("order", ORDERS)
async def test_the_same_request_in_one_loop_turn_is_sent_once(
    hass, entries, devices, order
) -> None:
    """Two Areas ask for the same state at once: one command, no contradicting one."""
    house = await _occupied_without_control(
        hass, entries, devices, TURN_ON_A, TURN_ON_A
    )

    _inject(house, ORDERS[order])
    await _settle(hass)

    assert house.sent("a") == [STATE_ON]


# Different loop turns: what was sent stays, the later contradiction adds nothing ---------


@pytest.mark.parametrize("order", ORDERS)
async def test_a_contradiction_in_a_later_turn_sends_nothing_new(
    hass, entries, devices, order
) -> None:
    """The first Area's command is out and cannot be taken back; the second adds none."""
    house = await build(
        hass,
        entries,
        devices,
        TURN_ON_A,
        TURN_OFF_A,
        ("a",) if order == "living-first" else (),
    )
    first, second = ORDERS[order]

    await house.occupy(first)
    sent = house.sent("a")
    assert len(sent) == 1
    await house.occupy(second)

    assert house.sent("a") == sent
    assert house.state("a") == sent
    assert "conflicting_group_actions" in house.reasons(second)


# Resolution without a new presence change ---------------------------------------------


async def test_a_conflict_ends_without_a_presence_change(
    hass, entries, devices
) -> None:
    """The kitchen's states stop applying; the living room's request is carried out."""
    kitchen = groups(task=([A], "turn_on", ["sleep"]), task_inverse=False)
    house = await build(hass, entries, devices, kitchen, TURN_OFF_A, ("a",))
    # Both asked: the kitchen is asleep, the living room is occupied.
    kitchen_area = house.controller(KITCHEN).area
    await house.occupy(KITCHEN)
    kitchen_area.states = [*kitchen_area.states, "sleep"]
    house.log.clear()
    house.controller(KITCHEN).async_decide(({"sleep"}, set()))
    await house.occupy(LIVING)
    assert house.sent("a") == []  # the contradiction holds the living room back
    assert "conflicting_group_actions" in house.reasons(LIVING)

    kitchen_area.states = [s for s in kitchen_area.states if s != "sleep"]
    house.controller(KITCHEN).async_decide((set(), {"sleep"}))
    await _settle(hass)

    assert house.sent("a") == [STATE_OFF]
    assert "conflict_resolved" in house.reasons(LIVING)


async def test_removing_an_area_ends_its_conflict(hass, entries, devices) -> None:
    """The remaining Area's request is carried out once the other one is gone."""
    from custom_components.adaptive_areas.area_config import async_delete_area

    house = await build(hass, entries, devices, TURN_ON_A, TURN_OFF_A)
    await house.occupy_together(*AREAS)
    assert house.sent("a") == []

    assert await async_delete_area(hass, LIVING) == {}
    await _settle(hass)

    assert [c.area.id for c in house.coordinator.controllers()] == [KITCHEN]
    assert house.sent("a") == [STATE_ON]


async def test_a_disabled_automation_takes_no_part_in_the_decision(
    hass, entries, devices
) -> None:
    """An Area whose switch group control is off does not contradict anybody."""
    house = await build(
        hass, entries, devices, TURN_ON_A, TURN_OFF_A, control=(KITCHEN,)
    )

    await house.occupy_together(*AREAS)

    assert house.sent("a") == [STATE_ON]


# Own commands and foreign ones --------------------------------------------------------


async def test_the_own_command_of_one_area_leaves_every_other_group_in_control(
    hass, entries, devices
) -> None:
    """No hold, no pause and no override in the Area that only watches."""
    quiet = groups(task=([A, B], "turn_on", ["sleep"]), task_inverse=False)
    house = await build(hass, entries, devices, TURN_ON_A, quiet)
    house.switches["a"].slow = True
    await house.occupy(LIVING)

    await house.occupy(KITCHEN)  # the command is out, the device has not reported
    await house.report("a")

    group = hass.states.get(
        f"switch.adaptive_areas_switch_groups_{LIVING}_task_switches"
    )
    assert group.attributes["controlling"] is True
    assert group.attributes["held_switches"] == []
    assert len(house.coordinator.own_contexts) == 0  # no context outlives its call


@pytest.mark.parametrize("on", [True, False], ids=["script-on", "script-off"])
async def test_a_foreign_call_to_the_switch_is_manual_in_every_area(
    hass, entries, devices, on
) -> None:
    """An automation or script that switches the physical switch holds it everywhere."""
    house = await build(
        hass,
        entries,
        devices,
        groups(task=([A], "turn_on", ["sleep"]), task_inverse=False),
        groups(task=([A], "turn_on", ["sleep"]), task_inverse=False),
        () if on else ("a",),
    )
    await house.occupy(*AREAS)

    await house.call(A, on)
    await _settle(hass)

    for area in AREAS:
        group = hass.states.get(
            f"switch.adaptive_areas_switch_groups_{area}_task_switches"
        )
        assert group.attributes["controlling"] is False, area
    house.log.clear()
    _inject(house, AREAS)
    await _settle(hass)
    assert house.sent("a") == []


# Partly failed and unavailable switches ------------------------------------------------


async def test_a_failed_command_of_one_area_does_not_count_as_done(
    hass, entries, devices
) -> None:
    """The other Area may still send the command, and nobody is held."""
    house = await build(hass, entries, devices, TURN_ON_A, TURN_ON_A)
    house.switches["a"].fail = True
    await house.occupy(KITCHEN)
    assert house.sent("a") == [STATE_ON]  # tried, rejected
    house.switches["a"].fail = False
    house.log.clear()

    await house.occupy(LIVING)

    assert house.sent("a") == [STATE_ON]
    assert house.state("a") == [STATE_ON]
    for area in AREAS:
        group = hass.states.get(
            f"switch.adaptive_areas_switch_groups_{area}_task_switches"
        )
        assert group.attributes["controlling"] is True


async def test_an_unavailable_shared_switch_gets_nothing_from_either_area(
    hass, entries, devices
) -> None:
    """Unavailable stays unavailable; the other switches of the groups are served."""
    house = await build(
        hass,
        entries,
        devices,
        groups(task=([A, B], "turn_on", ["occupied"])),
        groups(task=([A, C], "turn_on", ["occupied"])),
    )
    hass.states.async_set(A, "unavailable")

    await house.occupy_together(*AREAS)

    assert house.sent("a") == []
    assert house.sent("b") == [STATE_ON]
    assert house.sent("c") == [STATE_ON]


# Members that cannot be told ------------------------------------------------------------


async def test_a_group_of_unknown_members_waits_for_a_contradicting_area(
    hass, entries, devices
) -> None:
    """Only the group that cannot be resolved is held back; the known switches are not."""
    from homeassistant.helpers import entity_registry as er

    registry = er.async_get(hass)
    registry.async_get_or_create(
        "switch", "group", "mystery", suggested_object_id="mystery"
    )
    hass.states.async_set("switch.mystery", STATE_OFF)
    house = await build(
        hass,
        entries,
        devices,
        groups(task=(["switch.mystery", B], "turn_on", ["occupied"])),
        TURN_OFF_A,
    )

    await house.occupy_together(*AREAS)

    assert house.sent("b") == [STATE_ON]  # a known switch is not blocked
    assert "switch_membership_unknown" in house.reasons(KITCHEN)
    assert [t for _s, t in house.log if t == "switch.mystery"] == []


# Lifecycle -----------------------------------------------------------------------------


async def test_a_reload_starts_a_fresh_coordinator_and_decides_as_before(
    hass, entries, devices
) -> None:
    """After a reload both Areas share a new book and a conflict is still not sent."""
    house = await build(hass, entries, devices, TURN_ON_A, TURN_OFF_A)
    old = house.coordinator
    entry = hass.config_entries.async_entries(DOMAIN)[0]

    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)

    fresh = house.coordinator
    assert fresh is not old
    assert old.controllers() == []
    assert {str(c.area.id) for c in fresh.controllers()} == set(AREAS)
    assert fresh.in_flight == {}
    assert not fresh.own_contexts
    house.log.clear()
    await house.occupy_together(*AREAS)

    assert house.sent("a") == []  # still contradicting, still nothing sent
    assert "conflicting_group_actions" in house.reasons(KITCHEN)


async def test_unload_releases_the_coordinator_and_sends_nothing_more(
    hass, entries, devices
) -> None:
    """A pending decision of an unloaded entry never runs."""
    house = await build(hass, entries, devices, TURN_ON_A, TURN_ON_A)
    coordinator = house.coordinator
    house.switches["a"].slow = True
    await house.occupy(KITCHEN)
    house.log.clear()
    house.controller(LIVING).async_decide(({"occupied"}, set()))  # queued, not judged

    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _settle(hass)

    assert house.log == []
    assert coordinator.controllers() == []
    assert coordinator._queue == []
    assert coordinator._handle is None
    assert coordinator._withheld == {}
