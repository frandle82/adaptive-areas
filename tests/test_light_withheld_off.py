"""An OFF left out for another claim is made up when the last claim ends.

Exactly once, only while still wanted, and never against a new need or a person's choice.
Real Home Assistant, config entries and service events; no sleeps.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_HOMEASSISTANT_START,
    EVENT_HOMEASSISTANT_STARTED,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import Context, CoreState, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas import light as light_platform
from custom_components.adaptive_areas.const import CONF_SLEEP_LIGHTS, AreaStates
from custom_components.adaptive_areas.helpers.light_transition import (
    TransitionAction,
)
from custom_components.adaptive_areas.light import _active_groups, lamp_priority
from tests import test_light_coordination_regression as regression
from tests import test_light_ownership_runtime as rt
from tests import test_light_priority as prio
from tests.const import MockAreaIds
from tests.mocks import MockLight
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401

pytestmark = pytest.mark.usefixtures("probe_devices", "lamps")

LIGHT = rt.LIGHT
A, B = rt.AREA["a"].value, rt.AREA["b"].value
B_GROUPS = (
    "light.adaptive_areas_light_groups_living_room_overhead_lights",
    rt.LIVING_ALL,
)
# A holds the priority, B waits, A leaves: A's OFF is withheld.
WITHHELD = [rt._occupy("a"), rt._occupy("b"), rt._free("a"), rt._expect(STATE_ON)]


def _switch(area: str) -> str:
    return f"switch.adaptive_areas_light_groups_{area}_light_control"


def _automation(area: str, service: str) -> Callable:
    async def step(hass: HomeAssistant) -> None:
        await hass.services.async_call(
            "switch", service, {ATTR_ENTITY_ID: _switch(area)}, blocking=True
        )

    return step


def _b_ends(how: str, entries: dict) -> Callable:
    """End B's claim without any OFF command of B."""

    async def step(hass: HomeAssistant) -> None:
        if how == "automation_off":
            await _automation(B, "turn_off")(hass)
        elif how == "reassigned":
            # B no longer lists the shared lamp; the entry reloads with the change.
            hass.config_entries.async_update_entry(
                entries["b"], data=rt._area_data("b", [rt.LIGHT_B], [rt.LIGHT_B])
            )
            assert await hass.config_entries.async_reload(entries["b"].entry_id)
        elif how == "unloaded":
            assert await hass.config_entries.async_unload(entries["b"].entry_id)
        elif how == "removed":
            await hass.config_entries.async_remove(entries["b"].entry_id)
        else:
            registry = er.async_get(hass)
            for entity_id in B_GROUPS:
                registry.async_update_entity(
                    entity_id, disabled_by=er.RegistryEntryDisabler.USER
                )
        await hass.async_block_till_done()

    return step


def _no_wish(hass: HomeAssistant) -> None:
    assert not [g for g in _active_groups(hass) if g.wishes_off]


async def _nothing_waits(hass: HomeAssistant) -> None:
    _no_wish(hass)


async def _run(hass: HomeAssistant, entries: dict, steps: list) -> list[list[str]]:
    """Run the steps; return the automatic services that reached the lamp, per step."""
    per = await rt._run(hass, entries, [rt._dark, *steps])
    return [prio._lamp_calls(events) for events in per[1:]]


async def _waiting(hass: HomeAssistant) -> None:
    """A's ALL group remembers the shared lamp: the OFF is really withheld."""
    wishes = {g.area.id: g._wished_off for g in _active_groups(hass) if g.wishes_off}
    assert wishes == {A: frozenset({LIGHT})}, wishes


@pytest.mark.parametrize(
    "how", ["automation_off", "unloaded", "removed", "groups_disabled", "reassigned"]
)
async def test_the_withheld_off_is_made_up_exactly_once(hass, how, monkeypatch) -> None:
    """B's last claim ends without an OFF: A's still valid wish switches off once."""
    original = rt.shutdown_integration

    async def _shutdown(hass_, entries_):
        known = {entry.entry_id for entry in hass_.config_entries.async_entries()}
        await original(hass_, [e for e in entries_ if e.entry_id in known])

    monkeypatch.setattr(rt, "shutdown_integration", _shutdown)
    entries = rt._shared()
    calls = await _run(
        hass,
        entries,
        [
            *WITHHELD,
            _waiting,
            _b_ends(how, entries),
            rt._expect(STATE_OFF),
            _nothing_waits,
        ],
    )
    assert calls[2] == []
    assert calls[5] == ["turn_off"]
    assert calls[6] == calls[7] == []


async def test_b_switching_off_itself_sends_one_off(hass) -> None:
    """B leaves normally: one OFF, whoever sends it."""
    calls = await _run(
        hass, rt._shared(), [*WITHHELD, rt._free("b"), rt._expect(STATE_OFF)]
    )
    assert calls[4] == ["turn_off"]


@pytest.mark.parametrize("b_returns", [True, False], ids=["claims_again", "unknown"])
async def test_reload_of_the_holder(hass, b_returns) -> None:
    """A reloaded B first decides again; only without a new claim A switches off."""
    entries = rt._shared()

    async def _reload(hass_: HomeAssistant) -> None:
        if not b_returns:
            hass_.states.async_set(
                rt.MOTION["b"], STATE_UNAVAILABLE, {"device_class": "motion"}
            )
            await hass_.async_block_till_done()
        assert await hass_.config_entries.async_reload(entries["b"].entry_id)
        await hass_.async_block_till_done()

    expected = STATE_ON if b_returns else STATE_OFF
    calls = await _run(hass, entries, [*WITHHELD, _reload, rt._expect(expected)])
    assert calls[4] == ([] if b_returns else ["turn_off"])


# A third Area -----------------------------------------------------------------------


def _three(hass: HomeAssistant, monkeypatch) -> dict:
    # The sensor has to exist at setup, otherwise Area C never tracks it.
    hass.states.async_set(
        "binary_sensor.probe_motion_dining", STATE_OFF, {"device_class": "motion"}
    )
    monkeypatch.setitem(rt.AREA, "c", MockAreaIds.DINING_ROOM)
    monkeypatch.setitem(rt.MOTION, "c", "binary_sensor.probe_motion_dining")
    return {key: rt._area_entry(key, [LIGHT], [LIGHT]) for key in ("a", "b", "c")}


async def _enable_c(hass: HomeAssistant) -> None:
    await rt._enable(hass, MockAreaIds.DINING_ROOM.value)


async def test_a_third_need_keeps_the_lamp_until_it_ends_too(hass, monkeypatch) -> None:
    """C needs the lamp as well: on, until C's claim ends without an OFF."""
    entries = _three(hass, monkeypatch)
    calls = await _run(
        hass,
        entries,
        [
            _enable_c,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._occupy("c"),
            rt._free("a"),
            _b_ends("automation_off", entries),
            rt._expect(STATE_ON),
            _automation(MockAreaIds.DINING_ROOM.value, "turn_off"),
            rt._expect(STATE_OFF),
        ],
    )
    assert calls[5] == [] and calls[7] == ["turn_off"]


async def test_a_need_acquired_during_the_release_wins(hass, monkeypatch) -> None:
    """B ends and C arrives in the same loop run: nothing is switched off."""
    entries = _three(hass, monkeypatch)

    async def _swap(hass_: HomeAssistant) -> None:
        hass_.states.async_set(rt.MOTION["c"], STATE_ON, {"device_class": "motion"})
        await _automation(B, "turn_off")(hass_)
        await hass_.async_block_till_done()

    calls = await _run(
        hass, entries, [_enable_c, *WITHHELD, _swap, rt._expect(STATE_ON)]
    )
    assert "turn_off" not in calls[5]


async def test_two_waiting_wishes_send_one_off(hass, monkeypatch) -> None:
    """A and B both left; C held the lamp and ends silently: one call."""
    entries = _three(hass, monkeypatch)
    calls = await _run(
        hass,
        entries,
        [
            _enable_c,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._occupy("c"),
            rt._free("a"),
            rt._free("b"),
            rt._expect(STATE_ON),
            _automation(MockAreaIds.DINING_ROOM.value, "turn_off"),
            rt._expect(STATE_OFF),
            _nothing_waits,
        ],
    )
    assert calls[7] == ["turn_off"]


async def test_two_holders_end_in_the_same_run(hass, monkeypatch) -> None:
    """B and C release without waiting in between: one call."""
    entries = _three(hass, monkeypatch)

    async def _both_end(hass_: HomeAssistant) -> None:
        for area in (B, MockAreaIds.DINING_ROOM.value):
            await hass_.services.async_call(
                "switch", "turn_off", {ATTR_ENTITY_ID: _switch(area)}
            )
        await hass_.async_block_till_done()

    calls = await _run(
        hass,
        entries,
        [
            _enable_c,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._occupy("c"),
            rt._free("a"),
            _both_end,
            rt._expect(STATE_OFF),
        ],
    )
    assert calls[5] == ["turn_off"]


async def test_unload_between_scheduling_and_execution_sends_nothing(hass) -> None:
    """A is removed after the release OFF was scheduled but before it ran."""

    async def _schedule_then_remove(hass_: HomeAssistant) -> None:
        group = next(
            g for g in _active_groups(hass_) if g.need_key == (A, "all_lights")
        )
        group._async_schedule_command(TransitionAction.TURN_OFF, "release_check")
        group._async_deactivate()
        await hass_.async_block_till_done()
        assert group._wish_unsubscribe is None

    calls = await _run(
        hass, rt._shared(), [*WITHHELD, _schedule_then_remove, rt._expect(STATE_ON)]
    )
    assert calls[4] == []


# Obsolete wishes ---------------------------------------------------------------------


async def test_a_new_need_of_the_origin_ends_its_wish(hass) -> None:
    """A is occupied again before B ends: A needs the lamp."""
    calls = await _run(
        hass,
        rt._shared(),
        [*WITHHELD, rt._occupy("a"), _automation(B, "turn_off"), rt._expect(STATE_ON)],
    )
    assert "turn_off" not in calls[4] + calls[5]


async def test_the_state_is_judged_again_right_before_the_call(hass) -> None:
    """Nothing holds the lamp, but A is occupied when the scheduled OFF runs."""

    async def _late(hass_: HomeAssistant) -> None:
        group = next(
            g for g in _active_groups(hass_) if g.need_key == (A, "all_lights")
        )
        # No events: only the check right before the call can notice the change.
        group.area.states.append(AreaStates.OCCUPIED)
        lamp_priority(hass_).release((B, "overhead_lights"))
        group._async_schedule_command(TransitionAction.TURN_OFF, "release_check")
        await hass_.async_block_till_done()

    calls = await _run(hass, rt._shared(), [*WITHHELD, _late, rt._expect(STATE_ON)])
    assert calls[4] == []


async def test_an_invalid_wish_is_dropped_not_kept(hass) -> None:
    """Judged while A is occupied, the wish is gone and cannot come back later."""

    async def _judge(hass_: HomeAssistant) -> None:
        group = next(
            g for g in _active_groups(hass_) if g.need_key == (A, "all_lights")
        )
        assert group.wishes_off
        group.area.states.append(AreaStates.OCCUPIED)
        group.async_check_withheld_off()
        assert not group.wishes_off

    await _run(hass, rt._shared(), [*WITHHELD, _judge])


async def test_a_slow_reload_of_the_holder_is_waited_for(hass, monkeypatch) -> None:
    """The platform setup takes many loop runs: B still claims before A decides."""
    original = light_platform.async_setup_entry

    async def _slow_setup(*args):
        for _ in range(50):
            await asyncio.sleep(0)
        await original(*args)

    entries = rt._shared()

    async def _reload(hass_: HomeAssistant) -> None:
        monkeypatch.setattr(light_platform, "async_setup_entry", _slow_setup)
        assert await hass_.config_entries.async_reload(entries["b"].entry_id)
        await hass_.async_block_till_done()

    calls = await _run(hass, entries, [*WITHHELD, _reload, rt._expect(STATE_ON)])
    assert calls[4] == []


async def test_two_areas_leaving_together_send_one_off(hass, monkeypatch) -> None:
    """The lamp answers slowly and both OFFs run at once: one call."""
    original = MockLight.async_turn_off

    async def _slow_off(self, **kwargs):
        for _ in range(20):
            await asyncio.sleep(0)
        await original(self, **kwargs)

    monkeypatch.setattr(MockLight, "async_turn_off", _slow_off)

    async def _both_leave(hass_: HomeAssistant) -> None:
        for key in ("a", "b"):
            hass_.states.async_set(
                rt.MOTION[key], STATE_OFF, {"device_class": "motion"}
            )
        await hass_.async_block_till_done()

    calls = await _run(
        hass,
        rt._shared(),
        [rt._occupy("a"), rt._occupy("b"), _both_leave, rt._expect(STATE_OFF)],
    )
    assert calls[2] == ["turn_off"]


async def test_a_disabled_origin_sends_nothing(hass) -> None:
    """A's automation is switched off after its wish: B's end switches nothing."""
    calls = await _run(
        hass,
        rt._shared(),
        [
            *WITHHELD,
            _automation(A, "turn_off"),
            _automation(B, "turn_off"),
            rt._expect(STATE_ON),
        ],
    )
    assert calls[4] == calls[5] == []


async def test_an_unloaded_origin_sends_nothing_and_leaves_nothing(hass) -> None:
    """A is unloaded after its wish; no listener and no command remain."""
    entries = rt._shared()
    origin: list = []

    async def _unload_a(hass_: HomeAssistant) -> None:
        origin.extend(g for g in _active_groups(hass_) if g.area.id == A)
        assert await hass_.config_entries.async_unload(entries["a"].entry_id)
        await hass_.async_block_till_done()
        assert all(g._wish_unsubscribe is None for g in origin)

    calls = await _run(
        hass,
        entries,
        [*WITHHELD, _unload_a, _automation(B, "turn_off"), rt._expect(STATE_ON)],
    )
    assert calls[4] == calls[5] == []


# A person's choice -------------------------------------------------------------------


def _user(service: str, **data) -> Callable:
    return prio._user_step(service, **data)


@pytest.mark.parametrize(
    ("steps", "expected"),
    [
        ([_user("turn_on")], STATE_ON),  # "on" again: no state change at all
        ([_user("turn_off"), _user("turn_on")], STATE_ON),
        ([_user("turn_off")], STATE_OFF),
        ([_user("turn_on", brightness=40)], STATE_ON),
    ],
    ids=["on_again", "off_then_on", "off", "brightness"],
)
async def test_a_persons_choice_ends_the_wish(hass, steps, expected) -> None:
    """After a manual action nothing is made up."""
    calls = await _run(
        hass,
        rt._shared(),
        [
            *WITHHELD,
            *steps,
            _nothing_waits,
            _automation(B, "turn_off"),
            rt._expect(expected),
        ],
    )
    assert calls[-2] == []


@pytest.mark.parametrize(
    "attributes", [{"brightness": 40}, {"color_temp_kelvin": 3000}], ids=str
)
async def test_a_foreign_attribute_change_ends_the_wish(hass, attributes) -> None:
    """A device or another system changes brightness or colour: the wish is gone."""

    async def _change(hass_: HomeAssistant) -> None:
        hass_.states.async_set(LIGHT, STATE_ON, attributes, context=Context())
        await hass_.async_block_till_done()

    await _run(hass, rt._shared(), [*WITHHELD, _change, _nothing_waits])


async def test_a_call_to_the_area_counts_as_a_choice(hass) -> None:
    """A user addresses the lamp through its Home Assistant area."""

    async def _area_on(hass_: HomeAssistant) -> None:
        area_id = er.async_get(hass_).async_get(LIGHT).area_id
        device_area = (
            area_id or ar.async_get(hass_).async_get_area_by_name("kitchen").id
        )
        await hass_.services.async_call(
            "light",
            "turn_on",
            {"area_id": device_area},
            blocking=True,
            context=Context(user_id=regression.PROBE_USER[0]),
        )

    await _run(hass, rt._shared(), [*WITHHELD, _area_on, _nothing_waits])


# Failures ---------------------------------------------------------------------------


async def test_a_failed_made_up_off_is_not_retried(hass, monkeypatch) -> None:
    """The call fails: one attempt, no remaining wish, no loop."""
    original = MockLight.turn_off
    attempts: list[str] = []

    def _turn_off(self, **kwargs):
        if self.entity_id == LIGHT:
            attempts.append(self.entity_id)
            raise ValueError("probe failure")
        original(self, **kwargs)

    monkeypatch.setattr(MockLight, "turn_off", _turn_off)
    await _run(
        hass,
        rt._shared(),
        [
            *WITHHELD,
            _automation(B, "turn_off"),
            _nothing_waits,
            rt._occupy("b"),
            rt._expect(STATE_ON),
        ],
    )
    assert len(attempts) == 1


# Groups ------------------------------------------------------------------------------


async def test_a_second_group_of_the_origin_area_keeps_the_lamp(hass) -> None:
    """Overhead and sleep of A share the lamp with B: one OFF at the very end."""
    entries = rt._shared()
    groups = rt._groups(entries["a"])
    groups[CONF_SLEEP_LIGHTS] = [LIGHT]
    groups["sleep_lights_activation"] = "occupied"
    calls = await _run(
        hass,
        entries,
        [*WITHHELD, _automation(B, "turn_off"), rt._expect(STATE_OFF), _nothing_waits],
    )
    assert calls[4] == ["turn_off"]


async def test_a_nested_holder_group(hass) -> None:
    """B holds the lamp through a nested helper group; its end releases it once."""
    members = [LIGHT]
    for name in ("inner", "outer"):
        helper = MockConfigEntry(
            domain="group",
            title=name,
            options={
                "group_type": "light",
                "name": name,
                "entities": members,
                "hide_members": False,
                "all": False,
            },
        )
        helper.add_to_hass(hass)
        assert await hass.config_entries.async_setup(helper.entry_id)
        await hass.async_block_till_done()
        members = [f"light.{name}"]
    entries = {
        "a": rt._area_entry("a", [LIGHT], [LIGHT]),
        "b": rt._area_entry("b", [rt.LIGHT_B], [members[0]]),
    }
    calls = await _run(
        hass, entries, [*WITHHELD, _automation(B, "turn_off"), rt._expect(STATE_OFF)]
    )
    assert calls[4] == ["turn_off"]


# Legacy entries at a Home Assistant start ----------------------------------------------


@pytest.mark.parametrize("occupied", ["a", "b"])
@pytest.mark.parametrize("order", ["ab", "ba"])
async def test_legacy_entries_at_boot_do_not_switch_a_needed_lamp_off(
    hass, occupied, order
) -> None:
    """Single Area entries set up before the start: no OFF and ON again."""
    entries = rt._shared()
    start: list[int] = []

    async def _boot(hass_: HomeAssistant) -> None:
        for entry in entries.values():
            assert await hass_.config_entries.async_unload(entry.entry_id)
        await prio._user(hass_, "turn_on")
        hass_.states.async_set(
            rt.MOTION[occupied], STATE_ON, {"device_class": "motion"}
        )
        start.append(len(rt.EVENTS))
        hass_.set_state(CoreState.not_running)
        for key in order:
            assert await hass_.config_entries.async_setup(entries[key].entry_id)
            await hass_.async_block_till_done()
        hass_.set_state(CoreState.starting)
        hass_.bus.async_fire(EVENT_HOMEASSISTANT_START)
        await hass_.async_block_till_done()
        hass_.set_state(CoreState.running)
        hass_.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
        await hass_.async_block_till_done()
        assert "turn_off" not in prio._lamp_calls(rt.EVENTS[start[0] :])
        for key in "ab":
            await rt._enable(hass_, rt.AREA[key].value)
        assert lamp_priority(hass_).claim(LIGHT).area_id == rt.AREA[occupied].value

    await _run(hass, entries, [_boot, rt._expect(STATE_ON)])
