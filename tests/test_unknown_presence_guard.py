"""Unknown presence is not confirmed absence (work package M2a).

When every measuring presence source of an Area is lost, the Area still turns `clear` after
its clear timeout, but nothing was measured: light and switch groups must not read that as
a departure. A manual hold stays, and an action that was held back is made up once when
absence is measured again.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.const import (
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.helpers import area_registry as ar
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.adaptive_areas.const import DOMAIN
from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    _devices,
    _enable,
    _global_entry,
    _lux,
    _record_calls,
    _setup as _setup_light,
    _switch,
    validate_area_options,
)
from tests.test_switch_group_configuration import (  # noqa: F401  (fixtures)
    KITCHEN,
    LIVING,
    _entry_with_hold,
    _settle,
    _setup,
    entries_fixture,
)
from tests.test_switch_group_shared_between_areas import House
from tests.test_switch_group_timing import A, B, devices_fixture, groups  # noqa: F401

LOST = [STATE_UNAVAILABLE, STATE_UNKNOWN]
MOTION = {
    KITCHEN: "binary_sensor.motion_kitchen",
    LIVING: "binary_sensor.motion_living",
}


def _task(area: str) -> str:
    return f"switch.adaptive_areas_switch_groups_{area}_task_switches"


def _control(area: str) -> str:
    return f"switch.adaptive_areas_switch_groups_{area}_switch_group_control"


def _presence(area: str) -> str:
    return f"binary_sensor.adaptive_areas_presence_tracking_{area}_area_state"


async def _motion(hass, entity_id: str, state: str) -> None:
    hass.states.async_set(entity_id, state, {"device_class": "motion"})
    await hass.async_block_till_done()


async def _wait(hass, freezer, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    await hass.async_block_till_done()


# Switch groups -------------------------------------------------------------------------


async def _houses(
    hass, entries, devices, config: dict, with_hold: bool = True
) -> House:
    """Set up the given Areas, each with its own motion sensor and a one minute timeout."""
    switches, log = devices
    areas = {}
    for area, area_groups in config.items():
        hass.states.async_set(MOTION[area], STATE_OFF, {"device_class": "motion"})
        stored = _entry_with_hold(area_groups).options["areas"][KITCHEN]
        stored = {**stored, "id": area, "name": area.title()}
        stored["include_entities"] = [MOTION[area]]
        stored["clear_timeout"] = 1
        if not with_hold:
            stored["features"] = {
                k: v for k, v in stored["features"].items() if k != "presence_hold"
            }
        areas[area] = stored
    base = _entry_with_hold(next(iter(config.values())))
    from pytest_homeassistant_custom_component.common import MockConfigEntry

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=base.unique_id,
        version=base.version,
        minor_version=base.minor_version,
        data=dict(base.data),
        options={**base.options, "areas": areas},
    )
    await _setup(hass, entries, entry)
    for area in config:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": _control(area)}, blocking=True
        )
    await _settle(hass)
    log.clear()
    return House(hass, switches, log)


def _held(house: House, area: str) -> bool:
    return house.hass.states.get(_task(area)).attributes["controlling"] is False


TURN_ON_A = groups(task=([A], "turn_on", ["occupied"]))
TURN_OFF_A = groups(task=([A], "turn_off", ["occupied"]))


@pytest.mark.parametrize("lost", LOST)
async def test_s1_s2_lost_sources_send_no_clear_action(
    hass, entries, devices, freezer, lost
) -> None:
    """S1 s2 lost sources send no clear action."""
    house = await _houses(hass, entries, devices, {KITCHEN: TURN_ON_A})
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    assert house.state("a") == [STATE_ON]
    house.log.clear()

    await _motion(hass, MOTION[KITCHEN], lost)
    await _wait(hass, freezer, 70)

    assert hass.states.get(_presence(KITCHEN)).state == STATE_UNKNOWN
    assert house.sent("a") == []
    assert house.state("a") == [STATE_ON]


@pytest.mark.parametrize("lost", LOST)
@pytest.mark.parametrize("by_hand", [STATE_OFF, STATE_ON])
async def test_s3_s4_a_manual_hold_survives_lost_sources(
    hass, entries, devices, freezer, lost, by_hand
) -> None:
    """S3 s4 a manual hold survives lost sources."""
    house = await _houses(hass, entries, devices, {KITCHEN: TURN_ON_A})
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    house.log.clear()
    await house.call(_task(KITCHEN), by_hand == STATE_ON)
    await _settle(hass)
    assert _held(house, KITCHEN)

    await _motion(hass, MOTION[KITCHEN], lost)
    await _wait(hass, freezer, 3600)

    assert _held(house, KITCHEN)
    assert house.coordinator.held() == {"switch.a"}


async def test_s5_the_hold_still_protects_the_shared_switch(
    hass, entries, devices, freezer
) -> None:
    """S5 the hold still protects the shared switch."""
    house = await _houses(
        hass, entries, devices, {KITCHEN: TURN_ON_A, LIVING: TURN_ON_A}
    )
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await house.call(_task(KITCHEN), False)
    await _settle(hass)
    await _motion(hass, MOTION[KITCHEN], STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    house.log.clear()

    await _motion(hass, MOTION[LIVING], STATE_ON)

    assert house.sent("a") == []
    assert house.coordinator.held() == {"switch.a"}


async def test_s6_an_unrelated_area_clearing_keeps_the_hold(
    hass, entries, devices, freezer
) -> None:
    """S6 an unrelated area clearing keeps the hold."""
    house = await _houses(
        hass, entries, devices, {KITCHEN: TURN_ON_A, LIVING: TURN_ON_A}
    )
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await house.call(_task(KITCHEN), False)
    await _settle(hass)
    await _motion(hass, MOTION[LIVING], STATE_ON)
    await _motion(hass, MOTION[LIVING], STATE_OFF)
    await _wait(hass, freezer, 70)  # the living room is measured clear

    assert hass.states.get(_presence(LIVING)).state == STATE_OFF
    assert _held(house, KITCHEN)


@pytest.mark.parametrize("hold", [True, False], ids=["hold-feature", "no-feature"])
async def test_s7_measured_absence_still_acts_and_releases(
    hass, entries, devices, freezer, hold
) -> None:
    """S7 measured absence still acts and releases."""
    house = await _houses(hass, entries, devices, {KITCHEN: TURN_ON_A}, with_hold=hold)
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await house.call(_task(KITCHEN), False)
    await _settle(hass)
    await _motion(hass, MOTION[KITCHEN], STATE_OFF)
    house.log.clear()

    await _wait(hass, freezer, 70)

    assert hass.states.get(_presence(KITCHEN)).state == STATE_OFF
    await _settle(hass)
    assert not _held(house, KITCHEN)


async def test_s8_no_new_command_from_contradicting_areas(
    hass, entries, devices, freezer
) -> None:
    """S8 no new command from contradicting areas."""
    house = await _houses(
        hass, entries, devices, {KITCHEN: TURN_ON_A, LIVING: TURN_OFF_A}
    )
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await _motion(hass, MOTION[LIVING], STATE_ON)
    house.log.clear()

    await _motion(hass, MOTION[KITCHEN], STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)

    assert house.log == []


async def test_s9_a_restored_hold_survives_lost_sources(
    hass, entries, devices, freezer
) -> None:
    """S9 a restored hold survives lost sources."""
    house = await _houses(hass, entries, devices, {KITCHEN: TURN_ON_A})
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await house.call(_task(KITCHEN), False)
    await _settle(hass)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert _held(house, KITCHEN)

    await _motion(hass, MOTION[KITCHEN], STATE_UNAVAILABLE)
    await _wait(hass, freezer, 3600)

    assert _held(house, KITCHEN)


async def test_s10_a_protected_switch_does_not_block_the_others(
    hass, entries, devices, freezer
) -> None:
    """S10 a protected switch does not block the others."""
    both = groups(task=([A, B], "turn_on", ["occupied"]))
    house = await _houses(hass, entries, devices, {KITCHEN: TURN_ON_A, LIVING: both})
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await _motion(hass, MOTION[LIVING], STATE_ON)
    assert house.state("a", "b") == [STATE_ON, STATE_ON]
    await house.call(_task(KITCHEN), False)
    await _settle(hass)
    await _motion(hass, MOTION[KITCHEN], STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    house.log.clear()

    await _motion(hass, MOTION[LIVING], STATE_OFF)
    await _wait(hass, freezer, 70)

    assert house.sent("b") == [STATE_OFF]
    assert house.sent("a") == []


# Catching up -----------------------------------------------------------------------------


async def _lost_and_cleared(hass, entries, devices, freezer, config=TURN_ON_A) -> House:
    house = await _houses(hass, entries, devices, {KITCHEN: config})
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    house.log.clear()
    await _motion(hass, MOTION[KITCHEN], STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    assert house.log == []
    return house


async def test_the_held_back_clear_action_is_made_up_once(
    hass, entries, devices, freezer
) -> None:
    """The held back clear action is made up once."""
    house = await _lost_and_cleared(hass, entries, devices, freezer)

    await _motion(hass, MOTION[KITCHEN], STATE_OFF)
    await _settle(hass)
    assert house.sent("a") == [STATE_OFF]

    await _motion(hass, MOTION[KITCHEN], STATE_OFF)  # an identical report
    await _motion(hass, MOTION[KITCHEN], STATE_UNAVAILABLE)
    await _motion(hass, MOTION[KITCHEN], STATE_OFF)
    await _settle(hass)
    assert house.sent("a") == [STATE_OFF]


async def test_a_new_loss_makes_up_nothing(hass, entries, devices, freezer) -> None:
    """A new loss makes up nothing."""
    house = await _lost_and_cleared(hass, entries, devices, freezer)

    await _motion(hass, MOTION[KITCHEN], STATE_UNKNOWN)
    await _settle(hass)

    assert house.log == []


async def test_confirmed_presence_cancels_the_held_back_action(
    hass, entries, devices, freezer
) -> None:
    """Confirmed presence cancels the held back action."""
    house = await _lost_and_cleared(hass, entries, devices, freezer)

    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await _motion(hass, MOTION[KITCHEN], STATE_OFF)
    await _settle(hass)

    assert house.sent("a") == []  # still occupied (timeout), nothing is made up
    await _wait(hass, freezer, 70)
    assert house.sent("a") == [STATE_OFF]  # a fresh, real clear acts once


async def test_a_hold_ends_when_absence_is_measured(
    hass, entries, devices, freezer
) -> None:
    """A hold ends when absence is measured."""
    house = await _houses(hass, entries, devices, {KITCHEN: TURN_ON_A})
    await _motion(hass, MOTION[KITCHEN], STATE_ON)
    await house.call(_task(KITCHEN), False)
    await _settle(hass)
    await _motion(hass, MOTION[KITCHEN], STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    assert _held(house, KITCHEN)

    await _motion(hass, MOTION[KITCHEN], STATE_OFF)
    await _settle(hass)

    assert not _held(house, KITCHEN)


async def test_a_reload_drops_a_held_back_action(
    hass, entries, devices, freezer
) -> None:
    """A reload drops a held back action."""
    house = await _lost_and_cleared(hass, entries, devices, freezer)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    house.log.clear()

    await _motion(hass, MOTION[KITCHEN], STATE_OFF)
    await _settle(hass)

    assert house.log == []  # no replay of a pre-reload wish


async def test_a_removed_area_makes_nothing_up(hass, entries, devices, freezer) -> None:
    """A removed area makes nothing up."""
    house = await _lost_and_cleared(hass, entries, devices, freezer)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _settle(hass)
    house.log.clear()

    await _motion(hass, MOTION[KITCHEN], STATE_OFF)
    await _settle(hass)

    assert house.log == []


# Sensorless Areas keep their behaviour --------------------------------------------------


async def test_a_sensorless_area_with_only_a_hold_still_clears(
    hass, entries, devices, freezer
) -> None:
    """A sensorless area with only a hold still clears."""
    switches, log = devices
    entry = _entry_with_hold(TURN_ON_A)
    entry.options["areas"][KITCHEN]["clear_timeout"] = 1
    await _setup(hass, entries, entry)
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": _control(KITCHEN)}, blocking=True
    )
    hold = f"switch.adaptive_areas_presence_hold_{KITCHEN}"
    await hass.services.async_call(
        "switch", "turn_on", {"entity_id": hold}, blocking=True
    )
    await _settle(hass)
    assert switches["a"].state == STATE_ON
    log.clear()

    await hass.services.async_call(
        "switch", "turn_off", {"entity_id": hold}, blocking=True
    )
    await hass.async_block_till_done()
    await _wait(hass, freezer, 70)
    await _settle(hass)

    assert [s for s, t in log if t == "switch.a"] == [STATE_OFF]


# Light ---------------------------------------------------------------------------------


MOTION_LIGHT = "binary_sensor.m_hall"
HALL = "binary_sensor.adaptive_areas_presence_tracking_hall_area_state"
OVERHEAD = "light.adaptive_areas_light_groups_hall_overhead_lights"


async def _light_house(hass, *, extra=None, motions=(MOTION_LIGHT,), lamps=("hall",)):
    await _lux(hass, DARK_LUX)
    ar.async_get(hass).async_create("Hall")
    lights, _ = await _devices(hass, list(lamps))
    for motion in motions:
        hass.states.async_set(motion, STATE_OFF, {"device_class": "motion"})
    features = {
        "light": {"turn_on_below": 90.0, "turn_off_above": 110.0},
        "light_groups": {
            "overhead_lights": [lights[0]],
            "overhead_lights_act_on": ["occupancy_change"],
            "overhead_lights_states": ["occupied"],
            "overhead_lights_brightness": "ignore",
        },
        **(extra or {}),
    }
    config, errors = validate_area_options(
        {"type": "interior"},
        {"include_entities": list(motions), "features": features, "clear_timeout": 1},
    )
    assert config is not None, errors
    hall = next(a for a in ar.async_get(hass).async_list_areas() if a.name == "Hall")
    entry = _global_entry({hall.id: {**config, "id": hall.id, "name": "Hall"}})
    await _setup_light(hass, entry)
    await _enable(hass, _switch("hall"))
    return entry, lights[0], _record_calls(hass)


def _offs(calls) -> int:
    return sum(1 for service, _t in calls if service == "turn_off")


HELPERS = {
    "none": None,
    "hold": {"presence_hold": {}},
    "wasp": {"aggregates": {}, "wasp_in_a_box": {}},
    "ble": {"ble_trackers": {"ble_tracker_entities": ["sensor.ble"]}},
}


@pytest.mark.parametrize("lost", LOST)
@pytest.mark.parametrize("helper", ["none", "hold", "wasp", "ble"])
async def test_l1_to_l5_lost_sources_do_not_switch_the_light_off(
    hass, freezer, lost, helper
) -> None:
    """L1 to l5 lost sources do not switch the light off."""
    hass.states.async_set("sensor.ble", STATE_UNAVAILABLE)
    entry, lamp, calls = await _light_house(hass, extra=HELPERS[helper])
    await _motion(hass, MOTION_LIGHT, STATE_ON)
    assert hass.states.get(lamp).state == STATE_ON
    calls.clear()

    await _motion(hass, MOTION_LIGHT, lost)
    await _wait(hass, freezer, 70)

    if helper != "wasp":  # a wasp in the box holds the presence by itself
        assert hass.states.get(HALL).state == STATE_UNKNOWN
    assert _offs(calls) == 0
    assert hass.states.get(lamp).state == STATE_ON


async def test_l5_a_usable_ble_sensor_still_measures_absence(hass, freezer) -> None:
    """L5 a usable ble sensor still measures absence."""
    hass.states.async_set("sensor.ble", "kitchen")
    entry, lamp, calls = await _light_house(hass, extra=HELPERS["ble"])
    await _motion(hass, MOTION_LIGHT, STATE_ON)
    calls.clear()

    await _motion(hass, MOTION_LIGHT, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)

    assert hass.states.get(HALL).state == STATE_OFF
    assert hass.states.get(lamp).state == STATE_OFF


async def test_l6_an_active_hold_keeps_the_light(hass, freezer) -> None:
    """L6 an active hold keeps the light."""
    entry, lamp, calls = await _light_house(hass, extra=HELPERS["hold"])
    await _motion(hass, MOTION_LIGHT, STATE_ON)
    await hass.services.async_call(
        "switch",
        "turn_on",
        {"entity_id": "switch.adaptive_areas_presence_hold_hall"},
        blocking=True,
    )
    await hass.async_block_till_done()
    await _motion(hass, MOTION_LIGHT, STATE_UNAVAILABLE)
    calls.clear()

    await _wait(hass, freezer, 3600)

    assert hass.states.get(lamp).state == STATE_ON
    assert _offs(calls) == 0


@pytest.mark.parametrize("helper", ["none", "hold"])
async def test_l7_measured_absence_switches_the_light_off(
    hass, freezer, helper
) -> None:
    """L7 measured absence switches the light off."""
    entry, lamp, calls = await _light_house(hass, extra=HELPERS[helper])
    await _motion(hass, MOTION_LIGHT, STATE_ON)
    await _motion(hass, MOTION_LIGHT, STATE_OFF)

    await _wait(hass, freezer, 70)

    assert hass.states.get(lamp).state == STATE_OFF


@pytest.mark.parametrize("helper", ["none", "hold"])
async def test_l8_a_manual_override_survives_lost_sources(
    hass, freezer, helper
) -> None:
    """L8 a manual override survives lost sources."""
    entry, lamp, calls = await _light_house(hass, extra=HELPERS[helper])
    await _motion(hass, MOTION_LIGHT, STATE_ON)
    await hass.services.async_call(
        "light", "turn_off", {"entity_id": OVERHEAD}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(OVERHEAD).attributes["manual_override"] is True

    await _motion(hass, MOTION_LIGHT, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 3600)
    assert hass.states.get(OVERHEAD).attributes["manual_override"] is True

    await _motion(hass, MOTION_LIGHT, STATE_OFF)
    await hass.async_block_till_done()
    assert hass.states.get(OVERHEAD).attributes["manual_override"] is False


@pytest.mark.parametrize("helper", ["none", "hold"])
async def test_the_light_off_is_made_up_once_when_absence_is_measured(
    hass, freezer, helper
) -> None:
    """The light off is made up once when absence is measured."""
    entry, lamp, calls = await _light_house(hass, extra=HELPERS[helper])
    await _motion(hass, MOTION_LIGHT, STATE_ON)
    await _motion(hass, MOTION_LIGHT, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    assert hass.states.get(lamp).state == STATE_ON
    calls.clear()

    await _motion(hass, MOTION_LIGHT, STATE_OFF)
    await hass.async_block_till_done()
    assert hass.states.get(lamp).state == STATE_OFF
    first = _offs(calls)
    assert first >= 1

    await _motion(hass, MOTION_LIGHT, STATE_OFF)
    await _motion(hass, MOTION_LIGHT, STATE_UNAVAILABLE)
    await _motion(hass, MOTION_LIGHT, STATE_OFF)
    await hass.async_block_till_done()
    assert _offs(calls) == first


async def test_l9_a_lost_area_does_not_switch_a_shared_lamp_off(hass, freezer) -> None:
    """The kitchen loses its sensors, the living room still needs the shared lamp."""
    await _lux(hass, DARK_LUX)
    ar.async_get(hass).async_create("Hall")
    ar.async_get(hass).async_create("Den")
    lights, _ = await _devices(hass, ["shared"])
    lamp = lights[0]
    motions = {"hall": "binary_sensor.m_hall", "den": "binary_sensor.m_den"}
    areas = {}
    for name, motion in motions.items():
        hass.states.async_set(motion, STATE_OFF, {"device_class": "motion"})
        config, errors = validate_area_options(
            {"type": "interior"},
            {
                "include_entities": [motion],
                "features": {
                    "light": {"turn_on_below": 90.0, "turn_off_above": 110.0},
                    "light_groups": {
                        "overhead_lights": [lamp],
                        "overhead_lights_act_on": ["occupancy_change"],
                        "overhead_lights_states": ["occupied"],
                        "overhead_lights_brightness": "ignore",
                    },
                    "presence_hold": {},
                },
                "clear_timeout": 1,
            },
        )
        assert config is not None, errors
        area = next(
            a for a in ar.async_get(hass).async_list_areas() if a.name.lower() == name
        )
        areas[area.id] = {**config, "id": area.id, "name": name.title()}
    entry = _global_entry(areas)
    await _setup_light(hass, entry)
    for name in motions:
        await _enable(hass, _switch(name))
    await _motion(hass, motions["hall"], STATE_ON)
    await _motion(hass, motions["den"], STATE_ON)
    assert hass.states.get(lamp).state == STATE_ON
    calls = _record_calls(hass)

    await _motion(hass, motions["hall"], STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)

    assert hass.states.get(lamp).state == STATE_ON
    assert _offs(calls) == 0


# Meta Areas ------------------------------------------------------------------------------


async def test_a_meta_area_is_unconfirmed_only_while_no_member_tells(hass) -> None:
    """A Meta Area is free only if no member is present and none is lost (M2b).

    M2a let one member that reports `off` outvote a lost one; that read a lost child as
    an empty room. Since M2b a present member still keeps the Meta Area occupied, but a
    lost member keeps the absence unconfirmed.
    """
    from custom_components.adaptive_areas.helpers.sources import (
        area_absence_unconfirmed,
        area_presence_known,
    )
    from tests.test_presence_unknown_state import _house, _set

    entry, motions = await _house(hass)
    meta = entry.runtime_data.areas["ground"]
    assert area_absence_unconfirmed(meta) is False

    await _set(hass, motions["hall"], STATE_UNAVAILABLE)
    assert area_absence_unconfirmed(meta) is True  # the bath is off, the hall is lost
    assert area_presence_known(meta) is False

    await _set(hass, motions["bath"], STATE_UNKNOWN)
    assert area_absence_unconfirmed(meta) is True
    assert area_presence_known(meta) is False

    await _set(hass, motions["bath"], STATE_ON)
    assert area_absence_unconfirmed(meta) is False
    assert area_presence_known(meta) is True

    await _set(hass, motions["bath"], STATE_OFF)
    assert area_absence_unconfirmed(meta) is True  # the hall is still lost

    await _set(hass, motions["hall"], STATE_OFF)
    assert area_absence_unconfirmed(meta) is False
