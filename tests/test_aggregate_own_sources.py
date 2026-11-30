"""An Area's binary aggregates never read the Area's own presence chain.

The Area state sensor (occupancy), the BLE tracker monitor (occupancy) and the Wasp in
a Box sensor (presence) of an Area are results of its presence logic. Used as sources
of the Area's own occupancy or presence aggregate they echo the Area state, and with
Wasp in a Box (which reads the occupancy aggregate as a wasp) they form a feedback
loop: the wasp keeps the Area occupied, the occupied Area keeps the wasp. The
generated illuminance threshold stays a source (light aggregate).
"""

from __future__ import annotations

import pytest

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.binary_sensor import (
    discover_binary_aggregate_source_groups,
)
from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_WASP_IN_A_BOX_DELAY,
    CONF_WASP_IN_A_BOX_WASP_TIMEOUT,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
    AdaptiveConfigEntryVersion,
)
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor

SLUG = DEFAULT_MOCK_AREA.value
AREA_STATE = (
    f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_presence_tracking_{SLUG}_area_state"
)
WASP = f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_wasp_in_a_box_{SLUG}"


def _entry() -> MockConfigEntry:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: [
                "motion",
                "occupancy",
                "presence",
                "door",
                "light",
            ],
        },
        # Default wasp classes: motion and occupancy aggregates.
        CONF_FEATURE_WASP_IN_A_BOX: {
            CONF_WASP_IN_A_BOX_DELAY: 0,
            CONF_WASP_IN_A_BOX_WASP_TIMEOUT: 0,
        },
    }
    return MockConfigEntry(
        domain=DOMAIN,
        data=data,
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
    )


SCENARIOS = ("first_setup", "reload", "restart")


async def _setup(
    hass: HomeAssistant, scenario: str = "reload"
) -> tuple[MockConfigEntry, str, str]:
    motion = MockBinarySensor(
        name="motion", unique_id="motion", device_class=BinarySensorDeviceClass.MOTION
    )
    door = MockBinarySensor(
        name="door", unique_id="door", device_class=BinarySensorDeviceClass.DOOR
    )
    await setup_mock_entities(
        hass, BINARY_SENSOR_DOMAIN, {DEFAULT_MOCK_AREA: [motion, door]}
    )
    entry = _entry()
    await init_integration(hass, [entry])
    # After a restart or reload the generated entities are already registered, so
    # the first discovery pass sees them (the defect appeared only then).
    if scenario == "reload":
        assert await hass.config_entries.async_reload(entry.entry_id)
    elif scenario == "restart":
        # Unload and set up again with the registries kept, as after a restart.
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry, motion.entity_id, door.entity_id


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_own_presence_entities_are_not_aggregate_sources(
    hass: HomeAssistant, scenario: str
) -> None:
    """Area state and Wasp in a Box never feed the Area's own aggregates."""
    entry, _motion, _door = await _setup(hass, scenario)
    try:
        area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
        sources = {
            group.device_class: group.entity_ids
            for group in discover_binary_aggregate_source_groups(area)
        }
        flat = {entity_id for ids in sources.values() for entity_id in ids}
        assert AREA_STATE not in flat
        assert WASP not in flat
        # Without a real occupancy or presence sensor there is no such aggregate.
        assert "occupancy" not in sources
        assert "presence" not in sources
        assert set(sources) == {"motion", "door"}
    finally:
        await shutdown_integration(hass, [entry])


@pytest.mark.parametrize("scenario", SCENARIOS)
async def test_wasp_in_a_box_releases_the_area_when_the_door_opens(
    hass: HomeAssistant, scenario: str
) -> None:
    """No feedback loop: opening the door without motion ends the wasp."""
    entry, motion, door = await _setup(hass, scenario)
    try:
        hass.states.async_set(motion, STATE_ON)
        await hass.async_block_till_done()
        assert hass.states.get(WASP).state == STATE_ON
        assert hass.states.get(AREA_STATE).state == STATE_ON

        hass.states.async_set(motion, STATE_OFF)
        await hass.async_block_till_done()
        # Box closed: the wasp is still in the box.
        assert hass.states.get(WASP).state == STATE_ON

        hass.states.async_set(door, STATE_ON)
        await hass.async_block_till_done()
        assert hass.states.get(WASP).state == STATE_OFF
    finally:
        await shutdown_integration(hass, [entry])


async def test_no_area_aggregates_its_own_generated_entities(
    hass: HomeAssistant,
    entities_binary_sensor_motion_all_areas_with_meta,
    _setup_integration_all_areas_with_meta,
) -> None:
    """No direct cycle in any Area; Meta Areas read regular children only."""
    from custom_components.adaptive_areas.helpers.area import (
        generated_entities_for_area,
        iter_runtime_areas,
    )
    from custom_components.adaptive_areas.sensor import (
        discover_aggregate_source_groups,
    )

    _ = entities_binary_sensor_motion_all_areas_with_meta
    areas = list(iter_runtime_areas(hass))
    owner = {
        entry.entity_id: area
        for area in areas
        for entry in generated_entities_for_area(hass, area)
    }
    metas = [area for area in areas if area.is_meta()]
    assert metas
    for area in areas:
        groups = [
            *discover_binary_aggregate_source_groups(area),
            *discover_aggregate_source_groups(area),
        ]
        for group in groups:
            for entity_id in group.entity_ids:
                source_area = owner.get(entity_id)
                if source_area is None:
                    continue
                # Only the generated illuminance threshold may feed its own Area.
                assert source_area is not area or "threshold" in entity_id, (
                    area.slug,
                    entity_id,
                )
                if area.is_meta():
                    assert not source_area.is_meta(), (area.slug, entity_id)
                    assert source_area.slug in area.child_areas, (area.slug, entity_id)
