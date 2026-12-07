"""A configuration reload is no light command and keeps a person's choice.

One GlobalEntry with two Areas sharing a lamp (legacy entries at the end). Saving goes
through the panel path, which reloads the whole entry. Real Home Assistant, config
entries and service calls; no sleeps.
"""

from __future__ import annotations

import asyncio

import pytest
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar

from custom_components.adaptive_areas import light as light_platform
from custom_components.adaptive_areas.area_config import async_update_area
from custom_components.adaptive_areas.const import CONF_AREAS
from custom_components.adaptive_areas.helpers.light_transition import (
    TransitionAction,
)
from custom_components.adaptive_areas.light import _active_groups, lamp_priority
from tests import test_light_ownership_runtime as rt
from tests.test_global_entry_lifecycle import (
    BRIGHT_LUX,
    DARK_LUX,
    _advance,
    _area_config,
    _devices,
    _enable,
    _global_entry,
    _group,
    _lux,
    _motion,
    _record_calls,
    _setup,
    _switch,
)
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import probe_devices  # noqa: F401
from tests.test_light_ownership_runtime import setup_lamps  # noqa: F401

SLEEP = "binary_sensor.reload_sleep"


class House:
    """Hall and Office share one lamp; both have a spare lamp available."""

    async def build(
        self, hass: HomeAssistant, *, shared: int = 1, restart: bool = False
    ) -> House:
        """Set up both Areas with their automation enabled."""
        areas = ar.async_get(hass)
        self.hass = hass
        self.hall = areas.async_create("Hall").id
        self.office = areas.async_create("Office").id
        (self.lamp, self.spare), self.motions = await _devices(
            hass, ["hall", "office"], {"hall": self.hall, "office": self.office}
        )
        self.lamps = [self.lamp, self.spare][:shared]
        hass.states.async_set(SLEEP, STATE_OFF)
        self.entry = _global_entry(
            {
                self.hall: self.config(self.hall, "Hall", self.motions[0]),
                self.office: self.config(self.office, "Office", self.motions[1]),
            }
        )
        await _setup(hass, self.entry, restart=restart)
        await _enable(hass, _switch("hall"))
        await _enable(hass, _switch("office"))
        return self

    def config(self, area_id: str, name: str, motion: str, lamps=None) -> dict:
        """Return one Area configuration with a sleep blocker."""
        config = _area_config(area_id, name, self.lamp, motion, clear_timeout=0)
        groups = config["features"]["light_groups"]
        groups["overhead_lights"] = list(lamps or self.lamps)
        groups["overhead_lights_blocking_states"] = ["sleep"]
        config["secondary_states"] = {
            **config.get("secondary_states", {}),
            "sleep_entity": SLEEP,
        }
        return config

    def override(self, slug: str = "hall") -> bool:
        """Return the manual override of one overhead group."""
        return self.hass.states.get(_group(slug)).attributes["manual_override"]

    def state(self, lamp: str | None = None) -> str:
        """Return the state of a lamp, by default the shared one."""
        return self.hass.states.get(lamp or self.lamp).state

    async def user(self, service: str, context: Context | None = None, **data) -> None:
        """Call a light service as an admin user, or with the given context."""
        target = data.pop("target", {"entity_id": self.lamp})
        if context is None:
            user = await self.hass.auth.async_create_user(
                f"user-{service}", group_ids=["system-admin"]
            )
            context = Context(user_id=user.id)
        await self.hass.services.async_call(
            "light", service, {**target, **data}, blocking=True, context=context
        )
        await self.hass.async_block_till_done()

    async def reload(self) -> list:
        """Save an independent setting of the Office; return the calls it caused."""
        calls = _record_calls(self.hass)
        options = {"include_entities": [self.motions[1], "sensor.unrelated"]}
        assert await async_update_area(self.hass, self.office, options) == {}
        await self.hass.async_block_till_done()
        return calls

    async def store(self, areas: dict) -> list:
        """Store the Areas, reload and return the calls."""
        calls = _record_calls(self.hass)
        self.hass.config_entries.async_update_entry(
            self.entry, options={**self.entry.options, CONF_AREAS: areas}
        )
        await self.hass.async_block_till_done()
        return calls

    def areas(self) -> dict:
        """Return a copy of the stored Areas."""
        return dict(self.entry.options[CONF_AREAS])

    def lamp_calls(self, calls: list, service: str | None = None) -> list:
        """Return the calls that reach the shared lamp."""
        return [
            c
            for c in calls
            if self.lamp in c[1] and (service is None or c[0] == service)
        ]


async def _lit_by_hand(hass: HomeAssistant, house: House) -> None:
    """Hall occupied in a bright room: nothing automatic; the user switches on."""
    await _lux(hass, BRIGHT_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    await house.user("turn_on")
    assert house.override()


# The central case ---------------------------------------------------------------------


@pytest.mark.parametrize("hall_occupied", [True, False], ids=["override", "empty"])
async def test_a_manually_lit_lamp_survives_saving_another_area(
    hass, hall_occupied
) -> None:
    """No OFF and no other call to the lamp because of the reload."""
    house = await House().build(hass)
    await _lux(hass, BRIGHT_LUX)
    if hall_occupied:
        await _motion(hass, house.motions[0], STATE_ON)
    await house.user("turn_on")
    assert house.override() is hall_occupied

    calls = await house.reload()

    assert house.state() == STATE_ON
    assert house.lamp_calls(calls) == [], calls
    assert house.override() is hall_occupied


async def test_a_manual_off_survives_the_reload(hass) -> None:
    """Dark and occupied: without the override the new instance would switch on."""
    house = await House().build(hass)
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    assert house.state() == STATE_ON
    await house.user("turn_off")

    calls = await house.reload()

    assert house.state() == STATE_OFF and house.override()
    assert house.lamp_calls(calls) == [], calls
    assert lamp_priority(hass).claim(house.lamp) is not None  # claim from before


async def test_a_manual_brightness_change_survives(hass) -> None:
    """The lamp keeps what was set; the reload sends nothing to it."""
    house = await House().build(hass)
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    hass.states.async_set(house.lamp, STATE_ON, {"brightness": 40})
    await hass.async_block_till_done()

    calls = await house.reload()

    assert house.lamp_calls(calls) == [], calls
    assert hass.states.get(house.lamp).attributes["brightness"] == 40


async def test_several_shared_lamps(hass) -> None:
    """Two shared lamps lit by hand both stay on."""
    house = await House().build(hass, shared=2)
    await _lux(hass, BRIGHT_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    for lamp in house.lamps:
        await house.user("turn_on", target={"entity_id": lamp})

    calls = await house.reload()

    assert [house.state(lamp) for lamp in house.lamps] == [STATE_ON, STATE_ON]
    assert not [c for c in calls if c[0] == "turn_off"], calls


@pytest.mark.parametrize("way", ["entity", "area", "automation", "device"])
async def test_every_way_of_operating_is_protected(hass, way) -> None:
    """Dashboard or service, area target, automation or script, and device report."""
    house = await House().build(hass)
    await _lux(hass, BRIGHT_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    if way == "entity":
        await house.user("turn_on")
    elif way == "area":
        await house.user("turn_on", target={"area_id": house.hall})
    elif way == "automation":
        await house.user("turn_on", context=Context(parent_id=Context().id))
    else:
        hass.states.async_set(house.lamp, STATE_ON)
        await hass.async_block_till_done()
    assert house.override()

    calls = await house.reload()

    assert house.override() and house.state() == STATE_ON
    assert house.lamp_calls(calls) == [], calls


async def test_a_call_without_a_change_starts_no_override(hass) -> None:
    """Unchanged rule: "on" for a lit lamp is no override; the reload sends nothing."""
    house = await House().build(hass)
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    await house.user("turn_on")

    calls = await house.reload()

    assert not house.override()
    assert house.lamp_calls(calls) == [], calls


# End conditions ------------------------------------------------------------------------


async def test_the_restored_override_ends_when_the_area_is_left(hass) -> None:
    """After the reload a real departure ends it and switches off, once."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)
    await house.reload()
    calls = _record_calls(hass)

    await _motion(hass, house.motions[0], STATE_OFF)
    await _advance(hass, 120)

    assert not house.override()
    assert house.state() == STATE_OFF
    assert len([c for c in house.lamp_calls(calls) if c[1] == [house.lamp]]) == 1


async def test_the_restored_override_ends_with_a_blocking_state(hass) -> None:
    """Sleep blocks the group: the override is gone."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)
    await house.reload()
    assert house.override()

    hass.states.async_set(SLEEP, STATE_ON)
    await hass.async_block_till_done()

    assert not house.override()


async def test_an_ended_override_is_not_restored(hass) -> None:
    """Left before the reload: nothing comes back."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)
    await _motion(hass, house.motions[0], STATE_OFF)
    await _advance(hass, 5)
    assert not house.override()

    await house.reload()

    assert not house.override()


async def test_leaving_while_the_reload_runs_is_a_real_change(
    hass, monkeypatch
) -> None:
    """The departure happens between unload and setup: no override, one OFF."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)
    original = light_platform.async_setup_entry

    async def _leave_first(*args):
        hass.states.async_set(house.motions[0], STATE_OFF, {"device_class": "motion"})
        for _ in range(20):
            await asyncio.sleep(0)
        await original(*args)

    monkeypatch.setattr(light_platform, "async_setup_entry", _leave_first)
    await house.reload()
    await _advance(hass, 120)

    assert not house.override()
    assert house.state() == STATE_OFF


# Priority and waiting offs --------------------------------------------------------------


async def _both_lit(hass: HomeAssistant, house: House) -> None:
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    await _motion(hass, house.motions[1], STATE_ON)


async def test_priority_and_waiting_claim_return_without_calls(hass) -> None:
    """Claims of the old instances are released and registered again silently."""
    house = await House().build(hass)
    await _both_lit(hass, house)
    claim = lamp_priority(hass).claim(house.lamp)
    assert claim.area_id == house.hall and claim.waiting == (house.office,)

    calls = await house.reload()

    claim = lamp_priority(hass).claim(house.lamp)
    assert {claim.area_id, *claim.waiting} == {house.hall, house.office}
    assert claim.area_id == min(house.hall, house.office)
    assert house.lamp_calls(calls) == [], calls


async def test_a_manual_override_creates_no_claim(hass) -> None:
    """Lit by hand: after the reload nobody has priority."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)

    await house.reload()

    assert lamp_priority(hass).claim(house.lamp) is None


async def test_a_waiting_off_is_kept_without_a_call(hass) -> None:
    """The wish returns without a call; the lamp goes off with the last claim, once."""
    house = await House().build(hass)
    await _both_lit(hass, house)
    await _motion(hass, house.motions[0], STATE_OFF)
    await _advance(hass, 5)
    assert any(g.wishes_off for g in _active_groups(hass))

    calls = await house.reload()

    assert any(g.wishes_off for g in _active_groups(hass))
    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls
    calls = _record_calls(hass)
    await _motion(hass, house.motions[1], STATE_OFF)
    await _advance(hass, 120)
    assert house.state() == STATE_OFF
    assert len([c for c in calls if c == ("turn_off", [house.lamp])]) == 1


async def test_a_command_of_the_old_instance_is_never_sent(hass) -> None:
    """An OFF scheduled just before the reload dies with its instance."""
    house = await House().build(hass)
    await _both_lit(hass, house)
    old = next(g for g in _active_groups(hass) if str(g.category) == "all_lights")
    calls = _record_calls(hass)
    old._async_schedule_command(TransitionAction.TURN_OFF, "area_state_changed")

    await house.reload()

    assert house.state() == STATE_ON
    assert house.lamp_calls(calls) == [], calls


# Configuration changes --------------------------------------------------------------


async def test_a_lamp_added_to_the_group_is_not_covered_by_the_override(hass) -> None:
    """The former lamp stays held; the new one is controlled as usual."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)
    areas = house.areas()
    areas[house.hall] = house.config(
        house.hall, "Hall", house.motions[0], [house.lamp, house.spare]
    )

    calls = await house.store(areas)
    assert house.lamp_calls(calls) == [], calls
    assert not house.override()

    calls = _record_calls(hass)
    await _lux(hass, DARK_LUX)
    assert house.state(house.spare) == STATE_ON
    await _lux(hass, BRIGHT_LUX)
    assert house.state(house.spare) == STATE_OFF
    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls
    await _motion(hass, house.motions[0], STATE_OFF)
    await _advance(hass, 120)
    assert house.state() == STATE_OFF  # the departure ends the hold
    # The hold is gone for good: the next occupation controls the former lamp again.
    await _lux(hass, DARK_LUX)
    await _motion(hass, house.motions[0], STATE_ON)
    assert house.state() == STATE_ON


async def test_the_former_lamp_stays_held_over_a_second_reload(hass) -> None:
    """The hold of a former override survives further reloads."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)
    areas = house.areas()
    areas[house.hall] = house.config(
        house.hall, "Hall", house.motions[0], [house.lamp, house.spare]
    )
    await house.store(areas)
    await house.reload()

    calls = _record_calls(hass)
    await _lux(hass, DARK_LUX)
    await _lux(hass, BRIGHT_LUX)

    assert house.state() == STATE_ON and house.lamp_calls(calls) == [], calls


async def test_a_lamp_removed_from_the_group_leaves_the_override(hass) -> None:
    """Fewer lamps: the override stays for the remaining ones."""
    house = await House().build(hass, shared=2)
    await _lit_by_hand(hass, house)
    areas = house.areas()
    areas[house.hall] = house.config(house.hall, "Hall", house.motions[0], [house.lamp])

    calls = await house.store(areas)

    assert house.override()
    assert house.lamp_calls(calls) == [], calls


@pytest.mark.parametrize("removed", ["area", "light_groups"])
async def test_removing_area_or_group_leaves_no_state_behind(hass, removed) -> None:
    """The lamp is not touched and no carried state remains."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)
    areas = house.areas()
    if removed == "area":
        areas.pop(house.hall)
    else:
        areas[house.hall] = {**areas[house.hall], "features": {}}

    calls = await house.store(areas)

    assert house.state() == STATE_ON
    assert house.lamp_calls(calls, "turn_off") == [], calls
    assert hass.data.get(light_platform._RELOAD_CARRY) == {}
    assert hass.data.get(light_platform._RELOADING) == {}


async def test_a_newly_added_area_does_not_switch_a_lit_lamp_off(hass) -> None:
    """A group without predecessor is still part of the reload: no OFF."""
    house = await House().build(hass)
    stored = house.areas()
    await house.store({k: v for k, v in stored.items() if k != house.office})
    await _lux(hass, BRIGHT_LUX)
    await house.user("turn_on")

    calls = await house.store(stored)
    await _enable(hass, _switch("office"))

    assert house.state() == STATE_ON
    assert house.lamp_calls(calls, "turn_off") == [], calls


async def test_a_restart_restores_nothing(hass) -> None:
    """Unload and a later setup is no reload: no override, a normal first decision."""
    house = await House().build(hass)
    await _lit_by_hand(hass, house)

    assert await hass.config_entries.async_unload(house.entry.entry_id)
    await hass.async_block_till_done()
    assert hass.data.get(light_platform._RELOAD_CARRY) == {}
    assert await hass.config_entries.async_setup(house.entry.entry_id)
    await hass.async_block_till_done()

    assert not house.override()


# Legacy entries ---------------------------------------------------------------------


@pytest.mark.usefixtures("probe_devices", "lamps")
async def test_legacy_entry_reload_keeps_the_override(hass) -> None:
    """One entry per Area: reloading it keeps its override and sends nothing."""
    entries = {
        "a": rt._area_entry("a", [rt.LIGHT], [rt.LIGHT]),
        "b": rt._area_entry("b", [rt.LIGHT], [rt.LIGHT]),
    }

    async def _by_hand(hass_: HomeAssistant) -> None:
        await hass_.services.async_call(
            "light", "turn_off", {"entity_id": rt.LIGHT}, blocking=True
        )
        await hass_.async_block_till_done()

    async def _reload(hass_: HomeAssistant) -> None:
        assert await hass_.config_entries.async_reload(entries["a"].entry_id)
        await hass_.async_block_till_done()

    per = await rt._run(
        hass,
        entries,
        [
            rt._dark,
            rt._occupy("a"),
            _by_hand,
            _reload,
            rt._expect(STATE_OFF, a=True),
        ],
    )
    assert [e for e in rt._automatic(per[3]) if rt.LIGHT in e["targets"]] == []
