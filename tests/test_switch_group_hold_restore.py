"""A manual hold of a switch group survives a reload and a restart (work package M1b).

The hold of a whole group is the ``controlling`` attribute of the group entity, which Home
Assistant restores. It must not be lost because the group entity is written before the
presence of its Area is known, and it must still protect a switch shared with another Area.
"""

from __future__ import annotations

from homeassistant.const import STATE_ON
from homeassistant.core import Event
from homeassistant.helpers import restore_state

from custom_components.adaptive_areas.const import DOMAIN
from tests.test_switch_group_configuration import (  # noqa: F401  (fixtures)
    KITCHEN,
    LIVING,
    _settle,
    entries_fixture,
)
from tests.test_switch_group_shared_between_areas import (
    AREAS,
    TURN_ON_A,
    House,
    build,
)
from tests.test_switch_group_timing import A, devices_fixture, groups  # noqa: F401


def _task(area: str) -> str:
    return f"switch.adaptive_areas_switch_groups_{area}_task_switches"


def _presence(area: str) -> str:
    return f"binary_sensor.adaptive_areas_presence_tracking_{area}_area_state"


def _controlling(house: House, area: str) -> bool:
    return bool(house.hass.states.get(_task(area)).attributes["controlling"])


def _held(house: House, area: str) -> frozenset[str]:
    return house.controller(area).held()


async def _entry(hass):
    return hass.config_entries.async_entries(DOMAIN)[0]


async def reload(hass) -> None:
    """Reload the entry the way the Home Assistant UI does."""
    entry = await _entry(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)


async def restart(hass, hass_storage, *, edit=None) -> None:
    """Stop and start Home Assistant: only what the restore store has survives.

    The restore store is written, the entry is unloaded and the in-memory cache that a
    running instance keeps is dropped and read back from the store, as a new process does.
    ``edit`` may change the stored states, as if the world changed while Home Assistant
    was down.
    """
    data = restore_state.async_get(hass)
    await data.async_dump_states()
    entry = await _entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await data.async_dump_states()
    data.last_states = {}
    await data.async_load()
    if edit is not None:
        edit(data.last_states)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)


def freed(states: dict) -> None:
    """Edit the stored states as if the kitchen had been left while nothing ran."""
    for entity_id, state, extra in (
        (_presence(KITCHEN), "off", {"states": ["clear"]}),
        (f"switch.adaptive_areas_presence_hold_{KITCHEN}", "off", {}),
    ):
        stored = states[entity_id]
        states[entity_id] = type(stored)(
            stored.state.__class__(
                entity_id, state, {**stored.state.attributes, **extra}
            ),
            stored.extra_data,
            stored.last_seen,
        )


async def held_kitchen(hass, entries, devices) -> House:
    """Set up the houses with the kitchen occupied and its task group switched by hand."""
    house = await build(
        hass,
        entries,
        devices,
        groups(task=([A], "turn_on", ["sleep"])),
        TURN_ON_A,
    )
    await house.occupy(KITCHEN)
    await house.call(_task(KITCHEN), False)
    await _settle(hass)
    assert _controlling(house, KITCHEN) is False
    assert _held(house, KITCHEN) == {"switch.a"}
    house.log.clear()
    return house


# Reload ------------------------------------------------------------------------------


async def test_a_whole_group_hold_survives_a_reload(hass, entries, devices) -> None:
    """Scenario A: the area stays occupied, the hold stays, nothing is sent."""
    house = await held_kitchen(hass, entries, devices)

    await reload(hass)

    assert _controlling(house, KITCHEN) is False
    assert _held(house, KITCHEN) == {"switch.a"}
    assert house.log == []


async def test_a_restored_hold_ignores_the_first_write_of_the_group(
    hass, entries, devices
) -> None:
    """Scenarios B and C: the first write comes before the Area state is known."""
    house = await held_kitchen(hass, entries, devices)
    group = next(
        g for g in house.controller(KITCHEN).groups if g.entity_id == _task(KITCHEN)
    )
    area = group.area
    states = list(area.states)
    area.states = ["clear"]  # what an Area reports before its presence is restored
    house.controller(KITCHEN).hold_restored()  # the group restored its hold just now
    try:
        old = hass.states.get(_task(KITCHEN))
        group.group_state_changed(
            Event(
                "state_changed",
                {
                    "entity_id": group.entity_id,
                    "old_state": old.__class__(group.entity_id, "unavailable"),
                    "new_state": old,
                },
            )
        )
        assert group.controlling is False
        assert house.controller(KITCHEN).restoring is True
    finally:
        area.states = states


async def test_the_hold_still_protects_the_shared_switch_after_a_reload(
    hass, entries, devices
) -> None:
    """Scenario E: the living room does not take the switch the kitchen holds."""
    house = await held_kitchen(hass, entries, devices)

    await reload(hass)
    await house.occupy(LIVING)

    assert house.sent("a") == []
    assert house.coordinator.held() == {"switch.a"}


async def test_another_area_clearing_does_not_end_the_hold(
    hass, entries, devices
) -> None:
    """Scenario F."""
    house = await held_kitchen(hass, entries, devices)
    await house.occupy(LIVING)
    await reload(hass)

    await house.occupy(LIVING, occupied=False)

    assert _controlling(house, KITCHEN) is False
    assert _held(house, KITCHEN) == {"switch.a"}
    assert house.sent("a") == []


async def test_the_hold_ends_when_its_own_area_clears_after_a_reload(
    hass, entries, devices
) -> None:
    """Scenario D: the existing release rule is still the only way out."""
    house = await held_kitchen(hass, entries, devices)
    await reload(hass)

    await house.occupy(KITCHEN, occupied=False)

    assert _controlling(house, KITCHEN) is True
    assert _held(house, KITCHEN) == frozenset()


async def test_a_hold_of_an_area_that_is_free_after_the_reload_ends(
    hass, entries, devices
) -> None:
    """The Area became clear while the hold could not be told: it must not stay forever."""
    house = await held_kitchen(hass, entries, devices)
    entry = await _entry(hass)
    data = restore_state.async_get(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    freed(data.last_states)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)

    assert hass.states.get(_presence(KITCHEN)).state != STATE_ON
    assert _controlling(house, KITCHEN) is True
    assert _held(house, KITCHEN) == frozenset()


async def test_a_group_without_a_hold_gets_none_from_a_reload(
    hass, entries, devices
) -> None:
    """Scenario G."""
    house = await build(
        hass, entries, devices, groups(task=([A], "turn_on", ["sleep"])), TURN_ON_A
    )
    await house.occupy(KITCHEN)

    await reload(hass)

    for area in AREAS:
        assert _controlling(house, area) is True
        assert _held(house, area) == frozenset()


async def test_a_partial_hold_is_not_restored_as_a_whole_group_hold(
    hass, entries, devices
) -> None:
    """Scenario H: a hold on part of a group lives in memory and ends with the reload."""
    house = await build(
        hass, entries, devices, groups(task=([A], "turn_on", ["sleep"])), TURN_ON_A
    )
    await house.occupy(KITCHEN)
    house.controller(KITCHEN)._manual.add("switch.a")
    assert _controlling(house, KITCHEN) is True
    assert _held(house, KITCHEN) == {"switch.a"}

    await reload(hass)

    assert _controlling(house, KITCHEN) is True
    assert _held(house, KITCHEN) == frozenset()


# Restart -----------------------------------------------------------------------------


async def test_a_whole_group_hold_survives_a_restart(
    hass, hass_storage, entries, devices
) -> None:
    """Scenario J: the stored group state carries the hold, the stored presence the Area."""
    house = await held_kitchen(hass, entries, devices)

    await restart(hass, hass_storage)

    assert _controlling(house, KITCHEN) is False
    assert _held(house, KITCHEN) == {"switch.a"}
    await house.occupy(LIVING)
    assert house.sent("a") == []


async def test_a_restart_with_a_free_area_ends_the_hold(
    hass, hass_storage, entries, devices
) -> None:
    """The Area was left while Home Assistant was down: no blocked automation."""
    house = await held_kitchen(hass, entries, devices)

    await restart(hass, hass_storage, edit=freed)

    assert _controlling(house, KITCHEN) is True
    assert _held(house, KITCHEN) == frozenset()


async def test_an_event_before_the_presence_is_evaluated_judges_nothing(
    hass, entries, devices
) -> None:
    """Scenario C: whatever order the platforms start in, only an evaluated Area judges."""
    house = await held_kitchen(hass, entries, devices)
    controller = house.controller(KITCHEN)
    area = controller.area
    states, ready = list(area.states), area.presence_ready
    area.states, area.presence_ready = ["clear"], False
    controller.hold_restored()
    try:
        controller.async_decide((set(), set()))
        assert controller.restoring is True
        assert _controlling(house, KITCHEN) is False

        area.presence_ready = True  # evaluated, and the Area is free: the hold ends
        controller.async_decide((set(), set()))
        assert controller.restoring is False
        await _settle(hass)
        assert _controlling(house, KITCHEN) is True
    finally:
        area.states, area.presence_ready = states, ready
