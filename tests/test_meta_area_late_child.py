"""A child Area whose entry is set up after its floor Meta Area.

Config entries of legacy single-Area setups are set up concurrently, so a child Area
can finish after the Meta Areas of its floor. The floor Meta Area must then include
the child: it schedules its debounced reload when an Area of its floor is loaded.
Before, the check used the Meta Area's stale child list, so a late child of the
floor was never added to the floor's aggregates or presence.
"""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import patch

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers.area_registry import async_get as async_get_area_registry
from homeassistant.util.dt import utcnow
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from tests.const import MockAreaIds
from tests.helpers import (
    async_settle_meta_area_reloads,
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor

FLOOR = MockAreaIds.FIRST_FLOOR
FLOOR_MOTION = (
    f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_aggregates_{FLOOR.value}_aggregate_motion"
)
FLOOR_STATE = (
    f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_presence_tracking_{FLOOR.value}_area_state"
)
KITCHEN_MOTION = (
    f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_aggregates_"
    f"{MockAreaIds.KITCHEN.value}_aggregate_motion"
)


def _entry(area: MockAreaIds) -> MockConfigEntry:
    data = get_basic_config_entry_data(area)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_MIN_ENTITIES: 1}
    }
    return MockConfigEntry(domain=DOMAIN, data=data)


async def test_floor_meta_area_includes_a_child_set_up_later(
    hass: HomeAssistant,
) -> None:
    """The floor Meta Area picks up a child Area that loads after it."""
    sensors = {
        area: [
            MockBinarySensor(
                name=f"motion_{area.value}",
                unique_id=f"motion_{area.value}",
                device_class=BinarySensorDeviceClass.MOTION,
            )
        ]
        for area in (MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM)
    }
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, sensors)
    early = [_entry(MockAreaIds.LIVING_ROOM), _entry(FLOOR)]
    late = _entry(MockAreaIds.KITCHEN)
    await init_integration(
        hass, early, areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    )
    try:
        floor = next(a for a in iter_runtime_areas(hass) if a.slug == FLOOR.value)
        assert MockAreaIds.KITCHEN.value not in floor.child_areas

        # The kitchen entry is set up after its floor Meta Area.
        late.add_to_hass(hass)
        assert await hass.config_entries.async_setup(late.entry_id)
        await hass.async_block_till_done()
        await async_settle_meta_area_reloads(hass)

        floor = next(a for a in iter_runtime_areas(hass) if a.slug == FLOOR.value)
        assert MockAreaIds.KITCHEN.value in floor.child_areas
        assert KITCHEN_MOTION in hass.states.get(FLOOR_MOTION).attributes["entity_id"]

        kitchen_motion = sensors[MockAreaIds.KITCHEN][0].entity_id
        hass.states.async_set(kitchen_motion, STATE_ON)
        await hass.async_block_till_done()
        assert hass.states.get(FLOOR_MOTION).state == STATE_ON
        assert hass.states.get(FLOOR_STATE).state == STATE_ON
        hass.states.async_set(kitchen_motion, STATE_OFF)
        await hass.async_block_till_done()
        assert hass.states.get(FLOOR_MOTION).state == STATE_OFF
    finally:
        await shutdown_integration(hass, [*early, late])


# Further regression cases (review follow-up) -----------------------------------------


def _motion_sensors(
    areas: list[MockAreaIds],
) -> dict[MockAreaIds, list[MockBinarySensor]]:
    return {
        area: [
            MockBinarySensor(
                name=f"motion_{area.value}",
                unique_id=f"motion_{area.value}",
                device_class=BinarySensorDeviceClass.MOTION,
            )
        ]
        for area in areas
    }


def _meta(hass: HomeAssistant, slug: str):
    return next(a for a in iter_runtime_areas(hass) if a.slug == slug)


class _ReloadSpy:
    """Record which config entries Meta Areas schedule for a reload."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.entry_ids: list[str] = []
        original = hass.config_entries.async_schedule_reload

        def record(entry_id: str) -> None:
            self.entry_ids.append(entry_id)
            original(entry_id)

        self._patch = patch.object(
            hass.config_entries, "async_schedule_reload", side_effect=record
        )

    def __enter__(self) -> _ReloadSpy:
        self._patch.__enter__()
        return self

    def __exit__(self, *args) -> None:
        self._patch.__exit__(*args)

    def count(self, entry: MockConfigEntry) -> int:
        return self.entry_ids.count(entry.entry_id)


async def _add_late(hass: HomeAssistant, *entries: MockConfigEntry) -> None:
    for entry in entries:
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_area_on_another_floor_does_not_reload_the_floor_meta_area(
    hass: HomeAssistant,
) -> None:
    """A late child on the second floor reloads only the second floor Meta Area."""
    areas = [MockAreaIds.LIVING_ROOM, MockAreaIds.MASTER_BEDROOM]
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, _motion_sensors(areas))
    first, second = _entry(MockAreaIds.FIRST_FLOOR), _entry(MockAreaIds.SECOND_FLOOR)
    early = [_entry(MockAreaIds.LIVING_ROOM), first, second]
    late = _entry(MockAreaIds.MASTER_BEDROOM)
    await init_integration(hass, early, areas=areas)
    try:
        with _ReloadSpy(hass) as spy:
            await _add_late(hass, late)
            await async_settle_meta_area_reloads(hass)
        assert spy.count(first) == 0
        assert spy.count(second) == 1
        assert (
            MockAreaIds.MASTER_BEDROOM.value in _meta(hass, "second_floor").child_areas
        )
        assert (
            MockAreaIds.MASTER_BEDROOM.value
            not in _meta(hass, "first_floor").child_areas
        )
    finally:
        await shutdown_integration(hass, [*early, late])


async def test_area_without_floor_reloads_no_floor_meta_area(
    hass: HomeAssistant,
) -> None:
    """A late child without a floor is no floor child; its type Meta Area reloads."""
    areas = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, _motion_sensors(areas))
    floor, interior = _entry(FLOOR), _entry(MockAreaIds.INTERIOR)
    early = [_entry(MockAreaIds.LIVING_ROOM), floor, interior]
    late = _entry(MockAreaIds.KITCHEN)
    await init_integration(hass, early, areas=areas)
    try:
        area_registry = async_get_area_registry(hass)
        area_registry.async_update(MockAreaIds.KITCHEN.value, floor_id=None)
        with _ReloadSpy(hass) as spy:
            await _add_late(hass, late)
            await async_settle_meta_area_reloads(hass)
        assert spy.count(floor) == 0
        assert spy.count(interior) == 1
        assert MockAreaIds.KITCHEN.value not in _meta(hass, FLOOR.value).child_areas
        assert MockAreaIds.KITCHEN.value in _meta(hass, "interior").child_areas
    finally:
        await shutdown_integration(hass, [*early, late])


async def test_several_late_children_need_one_reload_and_settle(
    hass: HomeAssistant,
) -> None:
    """Several late children settle in one debounced reload of the floor Meta Area.

    One child loads while the reload is still pending; no further reload follows.
    """
    areas = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM, MockAreaIds.DINING_ROOM]
    sensors = _motion_sensors(areas)
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, sensors)
    floor = _entry(FLOOR)
    early = [_entry(MockAreaIds.LIVING_ROOM), floor]
    late = [_entry(MockAreaIds.KITCHEN), _entry(MockAreaIds.DINING_ROOM)]
    await init_integration(hass, early, areas=areas)
    try:
        with _ReloadSpy(hass) as spy:
            await _add_late(hass, late[0])
            assert _meta(hass, FLOOR.value).reloading
            # The second child loads while the first reload is still pending.
            await _add_late(hass, late[1])
            await async_settle_meta_area_reloads(hass)
            assert spy.count(floor) == 1
            # No further reload without a relevant change.
            async_fire_time_changed(hass, utcnow() + timedelta(seconds=30))
            await hass.async_block_till_done()
            assert spy.count(floor) == 1
        meta = _meta(hass, FLOOR.value)
        assert not meta.reloading
        sources = hass.states.get(FLOOR_MOTION).attributes["entity_id"]
        for area in (MockAreaIds.KITCHEN, MockAreaIds.DINING_ROOM):
            assert area.value in meta.child_areas
            assert (
                f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_aggregates_"
                f"{area.value}_aggregate_motion" in sources
            )
    finally:
        await shutdown_integration(hass, [*early, *late])


async def test_child_loaded_while_the_reload_runs_is_included(
    hass: HomeAssistant,
) -> None:
    """A child whose entry is set up while the floor Meta Area reloads is included."""
    areas = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM, MockAreaIds.DINING_ROOM]
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, _motion_sensors(areas))
    floor = _entry(FLOOR)
    early = [_entry(MockAreaIds.LIVING_ROOM), floor]
    kitchen, dining = _entry(MockAreaIds.KITCHEN), _entry(MockAreaIds.DINING_ROOM)
    await init_integration(hass, early, areas=areas)
    try:
        with _ReloadSpy(hass) as spy:
            await _add_late(hass, kitchen)
            dining.add_to_hass(hass)
            # Fire the debounce and start the dining entry in the same loop turn.
            async_fire_time_changed(hass, utcnow() + timedelta(seconds=10))
            setup = hass.async_create_task(
                hass.config_entries.async_setup(dining.entry_id)
            )
            await hass.async_block_till_done()
            assert setup.result()
            await async_settle_meta_area_reloads(hass)
            # Bounded: at most one reload per late child, no cascade.
            assert 1 <= spy.count(floor) <= 2
        meta = _meta(hass, FLOOR.value)
        assert {MockAreaIds.KITCHEN.value, MockAreaIds.DINING_ROOM.value} <= set(
            meta.child_areas
        )
        sources = hass.states.get(FLOOR_MOTION).attributes["entity_id"]
        assert KITCHEN_MOTION in sources
        assert (
            f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_aggregates_dining_room_aggregate_motion"
            in sources
        )
    finally:
        await shutdown_integration(hass, [*early, kitchen, dining])


async def test_global_entry_schedules_no_meta_reload(hass: HomeAssistant) -> None:
    """Areas of the GlobalEntry never schedule a Meta Area reload of their own entry."""
    from homeassistant.helpers import floor_registry as fr

    from tests.test_global_entry_lifecycle import (
        _area_config,
        _devices,
        _global_entry,
        _meta_config,
        _setup,
    )

    og = fr.async_get(hass).async_create("OG")
    registry = async_get_area_registry(hass)
    bad = registry.async_create("Bad", floor_id=og.floor_id)
    flur = registry.async_create("Flur", floor_id=og.floor_id)
    (lamp_bad, lamp_flur), (m_bad, m_flur) = await _devices(
        hass, ["bad", "flur"], {"bad": bad.id, "flur": flur.id}
    )
    entry = _global_entry(
        {
            bad.id: _area_config(bad.id, "Bad", lamp_bad, m_bad),
            flur.id: _area_config(flur.id, "Flur", lamp_flur, m_flur),
            og.floor_id: _meta_config(og.floor_id, "OG"),
        }
    )
    with _ReloadSpy(hass) as spy:
        await _setup(hass, entry)
        async_fire_time_changed(hass, utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()
        assert spy.entry_ids == []
    meta = next(a for a in iter_runtime_areas(hass) if a.is_meta())
    assert not meta.reloading
    assert {bad.id, flur.id} <= {
        area.id for area in iter_runtime_areas(hass) if area.slug in meta.child_areas
    }
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
