"""A child Area whose entry is set up after its floor Meta Area.

Config entries of legacy single-Area setups are set up concurrently, so a child Area
can finish after the Meta Areas of its floor. The floor Meta Area must then include
the child: it schedules its debounced reload when an Area of its floor is loaded.
Before, the check used the Meta Area's stale child list, so a late child of the
floor was never added to the floor's aggregates or presence.
"""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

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
