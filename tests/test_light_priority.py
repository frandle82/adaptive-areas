"""First come, first served for shared lamps (product decision of 2026-12-05).

The Area whose automatic ON was executed first has priority for a physical lamp until its
own automation no longer needs it; then the next Area with a need takes over. Real Home
Assistant, config entries and service events; calls and their order are checked.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable

import pytest
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_CALL_SERVICE,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import Context, HomeAssistant, callback
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import (
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
    LIGHT_GROUP_BRIGHTNESS,
)
from custom_components.adaptive_areas.helpers.light_priority import LampPriority
from custom_components.adaptive_areas.light import lamp_priority
from tests import test_light_coordination_regression as regression
from tests import test_light_ownership_runtime as rt
from tests.mocks import MockLight
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401

pytestmark = pytest.mark.usefixtures("probe_devices", "lamps")

LIGHT, LIGHT_B, OWN_A = rt.LIGHT, rt.LIGHT_B, rt.POLICY_LAMP
A, B = rt.AREA["a"].value, rt.AREA["b"].value


# The queue itself ------------------------------------------------------------------------


def _priority(lamps: dict) -> LampPriority:
    return LampPriority(lambda key: lamps.get(key, ()))


def test_first_come_first_served_and_handover() -> None:
    """The first need has priority, later ones wait and take over in order."""
    lamps = {(area, "overhead_lights"): {"light.x"} for area in ("a", "b", "c")}
    priority = _priority(lamps)
    for area in ("b", "a", "c"):
        assert priority.request((area, "overhead_lights"))
    assert priority.claim("light.x").area_id == "b"
    assert priority.claim("light.x").waiting == ("a", "c")
    assert not priority.request(("b", "overhead_lights"))  # no new acquisition
    priority.release(("b", "overhead_lights"))
    assert priority.claim("light.x").area_id == "a"
    priority.release(("a", "overhead_lights"))
    priority.release(("c", "overhead_lights"))
    assert priority.claim("light.x") is None


def test_an_area_keeps_its_place_while_any_of_its_groups_needs_the_lamp() -> None:
    """Groups of one Area never compete; the controlling group follows a fixed order."""
    lamps = {
        ("a", "sleep_lights"): {"light.x"},
        ("a", "overhead_lights"): {"light.x"},
        ("b", "overhead_lights"): {"light.x"},
    }
    priority = _priority(lamps)
    priority.request(("a", "sleep_lights"))
    priority.request(("b", "overhead_lights"))
    priority.request(("a", "overhead_lights"))
    assert priority.claim("light.x").group == "overhead_lights"
    priority.release(("a", "sleep_lights"))
    claim = priority.claim("light.x")
    assert (claim.area_id, claim.waiting) == ("a", ("b",))


def test_needs_of_initial_decisions_are_ordered_by_area_id() -> None:
    """Without a known order after a start, timing does not decide."""
    lamps = {(area, "overhead_lights"): {"light.x"} for area in ("a", "b", "c")}
    priority = _priority(lamps)
    priority.request(("b", "overhead_lights"), restored=True)
    priority.request(("a", "overhead_lights"), restored=True)
    assert priority.claim("light.x").area_id == "a"
    priority.release(("a", "overhead_lights"))
    priority.release(("b", "overhead_lights"))
    priority.request(("c", "overhead_lights"))  # live need
    priority.request(("a", "overhead_lights"), restored=True)
    assert priority.claim("light.x").area_id == "c"


def test_a_reload_does_not_take_back_a_handed_over_priority() -> None:
    """After a release the order is history; a later initial need joins at the end."""
    lamps = {(area, "overhead_lights"): {"light.x"} for area in ("a", "b")}
    priority = _priority(lamps)
    priority.request(("a", "overhead_lights"), restored=True)
    priority.request(("b", "overhead_lights"), restored=True)
    priority.release(("a", "overhead_lights"))  # a reloads: b takes over
    priority.request(("a", "overhead_lights"), restored=True)
    assert priority.claim("light.x").area_id == "b"


def test_priority_is_per_physical_lamp_and_follows_membership() -> None:
    """A lamp added to a needing group is covered at the next query."""
    lamps = {("a", "overhead_lights"): {"light.x"}}
    priority = _priority(lamps)
    priority.request(("a", "overhead_lights"))
    assert "light.y" not in priority.owners()
    lamps[("a", "overhead_lights")] = {"light.x", "light.y"}
    assert priority.owners()["light.y"] == "a"
    lamps[("a", "overhead_lights")] = set()
    assert priority.owners() == {}


# Real service calls -----------------------------------------------------------------------


def _claim(area: str | None, waiting: tuple[str, ...] = (), lamp: str = LIGHT):
    async def step(hass: HomeAssistant) -> None:
        claim = lamp_priority(hass).claim(lamp)
        assert (claim and claim.area_id) == area, claim
        if claim:
            assert claim.waiting == waiting, claim

    return step


def _lamp_calls(events: list[dict], lamp: str = LIGHT) -> list[str]:
    """Return the services of the automatic calls that reach this lamp, in order."""
    return [e["service"] for e in rt._automatic(events) if lamp in e["targets"]]


async def _user(hass: HomeAssistant, service: str, **data) -> None:
    await hass.services.async_call(
        "light",
        service,
        {ATTR_ENTITY_ID: LIGHT, **data},
        blocking=True,
        context=Context(user_id=regression.PROBE_USER[0]),
    )


def _user_step(service: str, **data) -> Callable:
    async def step(hass: HomeAssistant) -> None:
        await _user(hass, service, **data)

    return step


async def test_priority_is_acquired_waited_for_handed_over_and_ended(hass) -> None:
    """A first, B waits, B cannot switch off, A releases, B takes over, then off."""
    per = await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            _claim(A),
            rt._occupy("b"),
            _claim(A, (B,)),
            rt._free("b"),
            _claim(A),
            rt._occupy("b"),
            rt._free("a"),
            _claim(B),
            rt._expect(STATE_ON, b=False),
            rt._free("b"),
            _claim(None),
            rt._expect(STATE_OFF),
        ],
    )
    assert _lamp_calls(per[1]) and set(_lamp_calls(per[1])) == {"turn_on"}
    for index in (3, 5, 7, 8):  # waiting ON, refused OFF, waiting again, handover
        assert _lamp_calls(per[index]) == [], index
    assert set(_lamp_calls(per[11])) == {"turn_off"}


@pytest.mark.parametrize(("first", "second"), [("a", "b"), ("b", "a")])
async def test_near_simultaneous_requests_are_ordered(hass, first, second) -> None:
    """Both Areas become occupied in one loop run: one ON call, one clear order."""

    async def _both(hass_: HomeAssistant) -> None:
        for key in (first, second):
            hass_.states.async_set(rt.MOTION[key], STATE_ON, {"device_class": "motion"})
        await hass_.async_block_till_done()

    per = await rt._run(
        hass,
        rt._shared(),
        [rt._dark, _both, _claim(rt.AREA[first].value, (rt.AREA[second].value,))],
    )
    on_calls = [
        e for e in rt._automatic(per[1]) if LIGHT in e["targets"]
    ]  # the group call and its forwarded member call
    assert {e["service"] for e in on_calls} == {"turn_on"}
    assert len(on_calls) == 1


async def test_mixed_groups_switch_only_what_they_may(hass) -> None:
    """B switches its own lamp and never the lamp A has priority for."""
    entries = {
        "a": rt._area_entry("a", [LIGHT, OWN_A], [LIGHT, OWN_A]),
        "b": rt._area_entry("b", [LIGHT, LIGHT_B], [LIGHT, LIGHT_B]),
    }
    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            _claim(A, (B,)),
            _claim(B, lamp=LIGHT_B),
            rt._free("b"),
        ],
    )
    assert _lamp_calls(per[2], LIGHT_B) == ["turn_on"]
    assert _lamp_calls(per[2]) == []
    assert _lamp_calls(per[5], LIGHT_B) == ["turn_off"]
    assert _lamp_calls(per[5]) == []


async def test_automatic_calls_carry_no_brightness_or_colour(hass) -> None:
    """There are no automatic settings to arbitrate: only the lamps are named."""
    data: list[set] = []

    @callback
    def _keys(event) -> None:
        if event.data["domain"] == "light" and not event.context.user_id:
            data.append(set(event.data["service_data"]))

    unsubscribe = hass.bus.async_listen(EVENT_CALL_SERVICE, _keys)
    try:
        await rt._run(
            hass,
            rt._shared(),
            [rt._dark, rt._occupy("a"), rt._occupy("b"), rt._free("a"), rt._free("b")],
        )
    finally:
        unsubscribe()
    assert data and all(keys == {ATTR_ENTITY_ID} for keys in data)


async def test_a_manual_brightness_change_is_not_undone(hass) -> None:
    """A user's brightness starts no override and no automatic call follows from it."""
    per = await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            _user_step("turn_on", brightness=40),
            rt._expect(STATE_ON, a=False, b=False),
            rt._free("b"),
            rt._occupy("b"),
        ],
    )
    assert [_lamp_calls(per[index]) for index in (3, 5, 6)] == [[], [], []]


async def test_a_manual_off_is_not_undone_by_a_later_area(hass) -> None:
    """A user switches off while only A is occupied: B arriving does not switch on."""
    per = await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            _user_step("turn_off"),
            rt._occupy("b"),
            rt._expect(STATE_OFF, a=True),
            rt._free("a"),
            rt._free("b"),
            rt._occupy("b"),
        ],
    )
    assert _lamp_calls(per[3]) == []
    assert _lamp_calls(per[5]) == []  # no stale ON at the handover
    assert "turn_on" in _lamp_calls(per[7])  # a new occupation decides again


async def test_a_manual_on_is_not_undone_by_another_area_leaving(hass) -> None:
    """A user switches on in the occupied Area B; A's clear leaves the lamp on."""
    entries = rt._shared()
    rt._groups(entries["a"])[LIGHT_GROUP_BRIGHTNESS[CONF_OVERHEAD_LIGHTS]] = "ignore"

    async def _bright(hass_: HomeAssistant) -> None:
        await rt._bright(hass_)

    per = await rt._run(
        hass,
        entries,
        [
            _bright,
            rt._occupy("b"),
            rt._occupy("a"),
            _user_step("turn_off"),
            _user_step("turn_on"),
            rt._free("a"),
            rt._expect(STATE_ON),
        ],
    )
    assert _lamp_calls(per[5]) == []


async def test_a_bright_off_of_the_owner_hands_over(hass) -> None:
    """The owner releases on bright; the lamp stays on for the next need."""
    entries = rt._shared()
    mode = LIGHT_GROUP_BRIGHTNESS[CONF_OVERHEAD_LIGHTS]
    rt._groups(entries["a"])[mode] = "dark_on_bright_off"
    rt._groups(entries["b"])[mode] = "ignore"
    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._bright,
            _claim(B),
            rt._expect(STATE_ON, a=False, b=False),
        ],
    )
    assert _lamp_calls(per[3]) == []


async def test_a_bright_off_without_other_need_switches_off(hass) -> None:
    """Nobody else needs the lamp: the owner's bright OFF is sent."""
    entries = rt._shared()
    rt._groups(entries["a"])[
        LIGHT_GROUP_BRIGHTNESS[CONF_OVERHEAD_LIGHTS]
    ] = "dark_on_bright_off"
    await rt._run(
        hass,
        entries,
        [rt._dark, rt._occupy("a"), rt._bright, _claim(None), rt._expect(STATE_OFF)],
    )


async def test_only_when_dark_keeps_its_need_in_its_own_light(hass) -> None:
    """B acquired a need in the dark; a brighter room does not end it."""
    await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            rt._bright,
            _claim(A, (B,)),
            rt._free("a"),
            _claim(B),
            rt._expect(STATE_ON),
        ],
    )


async def test_presence_alone_is_no_need(hass) -> None:
    """B arrives in a room that is already bright: it never asked for light."""
    await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            rt._bright,
            rt._occupy("b"),
            _claim(A),
            rt._free("a"),
            _claim(None),
            rt._expect(STATE_OFF),
        ],
    )


async def test_unknown_presence_keeps_an_acquired_need(hass) -> None:
    """B's presence sensor fails: that is no vacancy, A leaving keeps the lamp on."""

    async def _lose_b(hass_: HomeAssistant) -> None:
        hass_.states.async_set(
            rt.MOTION["b"], STATE_UNAVAILABLE, {"device_class": "motion"}
        )
        await hass_.async_block_till_done()

    await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            _lose_b,
            rt._free("a"),
            _claim(B),
            rt._expect(STATE_ON),
        ],
    )


async def test_disabling_the_owners_automation_hands_over_without_a_call(hass) -> None:
    """The release sends nothing; the waiting Area has priority."""

    async def _disable_a(hass_: HomeAssistant) -> None:
        switch = f"switch.adaptive_areas_light_groups_{A}_light_control"
        await hass_.services.async_call(
            "switch", "turn_off", {ATTR_ENTITY_ID: switch}, blocking=True
        )

    per = await rt._run(
        hass,
        rt._shared(),
        [rt._dark, rt._occupy("a"), rt._occupy("b"), _disable_a, _claim(B)],
    )
    assert _lamp_calls(per[3]) == []


async def test_removing_the_owner_hands_over_and_leaves_no_orphan(hass) -> None:
    """Unloading the owning Area ends its claim; the last need ends the priority."""
    entries = rt._shared()

    async def _remove_a(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_unload(entries["a"].entry_id)
        await hass_.async_block_till_done()

    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            _remove_a,
            _claim(B),
            rt._free("b"),
            _claim(None),
            rt._expect(STATE_OFF),
        ],
    )
    assert _lamp_calls(per[3]) == []


@pytest.mark.parametrize("order", ["ab", "ba"])
async def test_a_restart_orders_restored_needs_by_area_id(hass, order) -> None:
    """Both Areas are set up again from nothing: the earlier history is not claimed."""
    entries = rt._shared()

    async def _restart(hass_: HomeAssistant) -> None:
        for key in order:
            assert await hass_.config_entries.async_unload(entries[key].entry_id)
        await hass_.async_block_till_done()
        assert lamp_priority(hass_).claim(LIGHT) is None
        for key in order:
            assert await hass_.config_entries.async_setup(entries[key].entry_id)
        await hass_.async_block_till_done()
        await rt._enable(hass_, A)
        await rt._enable(hass_, B)

    await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("b"),
            rt._occupy("a"),
            _claim(B, (A,)),
            _restart,
            _claim(min(A, B), (max(A, B),)),
            rt._expect(STATE_ON),
        ],
    )


async def test_an_unknown_area_without_claim_does_not_hold_the_initial_off(
    hass,
) -> None:
    """B's presence is unknown and it holds no claim: A's confirmed vacancy decides."""
    entries = rt._shared()

    async def _restart_with_unknown_b(hass_: HomeAssistant) -> None:
        for entry in entries.values():
            assert await hass_.config_entries.async_unload(entry.entry_id)
        await _user(hass_, "turn_on")
        hass_.states.async_set(
            rt.MOTION["b"], STATE_UNAVAILABLE, {"device_class": "motion"}
        )
        for entry in entries.values():
            assert await hass_.config_entries.async_setup(entry.entry_id)
        await hass_.async_block_till_done()
        await rt._enable(hass_, A)
        await rt._enable(hass_, B)

    per = await rt._run(
        hass,
        entries,
        [rt._dark, _restart_with_unknown_b, rt._expect(STATE_OFF), _claim(None)],
    )
    assert "turn_off" in _lamp_calls(per[1])


async def test_a_failed_on_acquires_no_priority(hass, monkeypatch) -> None:
    """A's call fails: no claim remains and B can switch the lamp."""
    original = MockLight.turn_on
    failures = iter([True])

    def _turn_on(self, **kwargs):
        if self.entity_id == LIGHT and next(failures, False):
            raise ValueError("probe failure")
        original(self, **kwargs)

    monkeypatch.setattr(MockLight, "turn_on", _turn_on)
    await rt._run(
        hass,
        rt._shared(),
        [
            rt._dark,
            rt._occupy("a"),
            _claim(None),
            rt._occupy("b"),
            _claim(B),
            rt._expect(STATE_ON),
        ],
    )


async def test_an_unavailable_lamp_acquires_nothing_and_is_not_replayed(hass) -> None:
    """No priority for a group that cannot switch; recovery sends no old command."""

    async def _lamp(hass_: HomeAssistant, state: str) -> None:
        hass_.states.async_set(LIGHT, state)
        await hass_.async_block_till_done()

    async def _gone(hass_: HomeAssistant) -> None:
        await _lamp(hass_, STATE_UNAVAILABLE)

    async def _back(hass_: HomeAssistant) -> None:
        await _lamp(hass_, STATE_OFF)

    per = await rt._run(
        hass, rt._shared(), [rt._dark, _gone, rt._occupy("a"), _claim(None), _back]
    )
    assert _lamp_calls(per[2]) == []


@pytest.mark.parametrize("nested", [False, True], ids=["group", "nested_group"])
async def test_nested_native_groups_cannot_bypass_the_priority(hass, nested) -> None:
    """B reaches the lamp only through light group helpers: still left out."""
    members = [LIGHT]
    names = ["inner", "outer"] if nested else ["inner"]
    for name in names:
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
    group = members[0]
    entries = {
        "a": rt._area_entry("a", [LIGHT], [LIGHT]),
        "b": rt._area_entry("b", [LIGHT_B], [group, LIGHT_B]),
    }
    per = await rt._run(
        hass,
        entries,
        [rt._dark, rt._occupy("a"), rt._occupy("b"), _claim(A, (B,)), rt._free("b")],
    )
    for index in (2, 4):
        targets = {t for e in rt._automatic(per[index]) for t in e["targets"]}
        assert LIGHT not in targets and group not in targets, targets
        assert LIGHT_B in targets


async def test_two_groups_of_one_area_send_one_call(hass, monkeypatch) -> None:
    """Overhead and sleep of one Area share the lamp: one ON, one claim.

    The lamp answers slowly, so the second group decides while the first call runs.
    """
    original = MockLight.async_turn_on

    async def _slow_on(self, **kwargs):
        for _ in range(20):
            await asyncio.sleep(0)
        await original(self, **kwargs)

    monkeypatch.setattr(MockLight, "async_turn_on", _slow_on)
    entries = {
        "a": rt._area_entry("a", [LIGHT], [LIGHT]),
        "b": rt._area_entry("b", [LIGHT_B], [LIGHT_B]),
    }
    groups = rt._groups(entries["a"])
    groups[CONF_SLEEP_LIGHTS] = [LIGHT]
    groups["sleep_lights_activation"] = "occupied"

    per = await rt._run(
        hass,
        entries,
        [rt._dark, rt._occupy("a"), _claim(A), rt._free("a"), _claim(None)],
    )
    assert _lamp_calls(per[1]) == ["turn_on"]
    assert _lamp_calls(per[3]) == ["turn_off"]


async def test_a_leaving_while_b_arrives_does_not_blink(hass) -> None:
    """B's ON is decided but not yet executed when A's OFF runs: no OFF is sent."""

    async def _swap(hass_: HomeAssistant) -> None:
        for key, state in (("a", STATE_OFF), ("b", STATE_ON)):
            hass_.states.async_set(rt.MOTION[key], state, {"device_class": "motion"})
        await hass_.async_block_till_done()

    per = await rt._run(
        hass,
        rt._shared(),
        [rt._dark, rt._occupy("a"), _swap, _claim(B), rt._expect(STATE_ON)],
    )
    assert "turn_off" not in _lamp_calls(per[2])


async def test_one_lamp_of_a_lit_group_starts_no_override(hass) -> None:
    """Unchanged limit: switching off one lamp while the group stays on is no override.

    Priority still keeps the waiting Area from switching the lamp on again; the owning
    Area's own next activity does.
    """
    entries = {
        "a": rt._area_entry("a", [LIGHT, OWN_A], [LIGHT, OWN_A]),
        "b": rt._area_entry("b", [LIGHT, LIGHT_B], [LIGHT, LIGHT_B]),
    }

    async def _activity_b(hass_: HomeAssistant) -> None:
        hass_.states.async_set(
            rt.MOTION["b"], STATE_ON, {"device_class": "motion", "seq": 1}
        )
        await hass_.async_block_till_done()

    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            rt._occupy("b"),
            _user_step("turn_off"),
            rt._expect(STATE_OFF, a=False, b=False),
            _activity_b,
            rt._expect(STATE_OFF),
        ],
    )
    assert _lamp_calls(per[5]) == []
