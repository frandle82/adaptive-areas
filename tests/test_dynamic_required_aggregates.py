"""Features that read aggregates follow aggregates created or emptied at runtime.

Wasp in a Box and fan control depend on aggregates of their own Area. Such an
aggregate can appear after the feature was set up (first suitable source added),
lose its last source, and come back. The feature must react without a reload, must
not switch on its own when an aggregate appears or disappears, and must keep working
after a reload.
"""

from __future__ import annotations

from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_ENABLED_FEATURES,
    CONF_FAN_GROUPS_REQUIRED_STATE,
    CONF_FAN_GROUPS_SETPOINT,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_WASP_IN_A_BOX_DELAY,
    CONF_WASP_IN_A_BOX_WASP_TIMEOUT,
    DOMAIN,
    AdaptiveConfigEntryVersion,
    AreaStates,
)
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor, MockFan

SLUG = DEFAULT_MOCK_AREA.value
WASP = f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_wasp_in_a_box_{SLUG}"
DOOR_AGGREGATE = (
    f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_aggregates_{SLUG}_aggregate_door"
)
TEMPERATURE_AGGREGATE = (
    f"{SENSOR_DOMAIN}.adaptive_areas_aggregates_{SLUG}_aggregate_temperature"
)
FAN_GROUP = f"{FAN_DOMAIN}.adaptive_areas_fan_groups_{SLUG}_fan_group"
FAN_CONTROL = f"{SWITCH_DOMAIN}.adaptive_areas_fan_groups_{SLUG}_fan_control"
SETPOINT = 30.0


def _entry(**features: Any) -> MockConfigEntry:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        # Minimum 2: required aggregates are created from one source regardless.
        CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_MIN_ENTITIES: 2},
        **features,
    }
    return MockConfigEntry(
        domain=DOMAIN,
        data=data,
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
    )


async def _add_source(
    hass: HomeAssistant,
    domain: str,
    name: str,
    device_class: str,
    state: str,
    unit: str | None = None,
) -> str:
    """Add a source entity of the Area at runtime (registry entry and state)."""
    registry = er.async_get(hass)
    entry = registry.async_get_or_create(
        domain,
        "test",
        name,
        suggested_object_id=name,
        original_device_class=device_class,
    )
    attributes = {"device_class": device_class}
    if unit:
        attributes["unit_of_measurement"] = unit
    hass.states.async_set(entry.entity_id, state, attributes)
    registry.async_update_entity(entry.entity_id, area_id=DEFAULT_MOCK_AREA.value)
    await hass.async_block_till_done()
    return entry.entity_id


async def _remove_source(hass: HomeAssistant, entity_id: str) -> None:
    er.async_get(hass).async_remove(entity_id)
    hass.states.async_remove(entity_id)
    await hass.async_block_till_done()


async def _set(hass: HomeAssistant, entity_id: str, state: str, **attributes) -> None:
    current = hass.states.get(entity_id)
    hass.states.async_set(
        entity_id, state, {**(current.attributes if current else {}), **attributes}
    )
    await hass.async_block_till_done()


# Wasp in a Box


async def test_wasp_in_a_box_follows_a_door_aggregate_created_at_runtime(
    hass: HomeAssistant,
) -> None:
    """No door at start; a later door releases the wasp, also after source changes."""
    motion = MockBinarySensor(
        name="motion_a", unique_id="motion_a", device_class="motion"
    )
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, {DEFAULT_MOCK_AREA: [motion]})
    entry = _entry(
        **{
            CONF_FEATURE_WASP_IN_A_BOX: {
                CONF_WASP_IN_A_BOX_DELAY: 0,
                CONF_WASP_IN_A_BOX_WASP_TIMEOUT: 0,
            }
        }
    )
    await init_integration(hass, [entry])
    try:
        assert hass.states.get(DOOR_AGGREGATE) is None
        await _set(hass, motion.entity_id, STATE_ON)
        await _set(hass, motion.entity_id, STATE_OFF)
        assert hass.states.get(WASP).state == STATE_ON

        # A door added at runtime creates the door aggregate (closed): no switching.
        door = await _add_source(
            hass,
            BINARY_SENSOR_DOMAIN,
            "late_door",
            BinarySensorDeviceClass.DOOR,
            STATE_OFF,
        )
        assert hass.states.get(DOOR_AGGREGATE) is not None
        assert hass.states.get(WASP).state == STATE_ON

        # Opening it releases the wasp.
        await _set(hass, door, STATE_ON)
        assert hass.states.get(WASP).state == STATE_OFF
        await _set(hass, door, STATE_OFF)
        await _set(hass, motion.entity_id, STATE_ON)
        await _set(hass, motion.entity_id, STATE_OFF)
        assert hass.states.get(WASP).state == STATE_ON

        # A second door: either one releases the wasp.
        second = await _add_source(
            hass,
            BINARY_SENSOR_DOMAIN,
            "second_door",
            BinarySensorDeviceClass.DOOR,
            STATE_OFF,
        )
        await _set(hass, second, STATE_ON)
        assert hass.states.get(WASP).state == STATE_OFF
        await _set(hass, second, STATE_OFF)

        # Without any door the wasp stays (nothing can open the box).
        await _set(hass, motion.entity_id, STATE_ON)
        await _set(hass, motion.entity_id, STATE_OFF)
        await _remove_source(hass, door)
        await _remove_source(hass, second)
        assert hass.states.get(DOOR_AGGREGATE).state == STATE_UNAVAILABLE
        assert hass.states.get(WASP).state == STATE_ON

        # A door that comes back works again.
        again = await _add_source(
            hass,
            BINARY_SENSOR_DOMAIN,
            "door_again",
            BinarySensorDeviceClass.DOOR,
            STATE_OFF,
        )
        assert hass.states.get(WASP).state == STATE_ON
        await _set(hass, again, STATE_ON)
        assert hass.states.get(WASP).state == STATE_OFF

        # After a reload the door is used from the start.
        await _set(hass, again, STATE_OFF)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        await _set(hass, motion.entity_id, STATE_ON)
        await _set(hass, motion.entity_id, STATE_OFF)
        assert hass.states.get(WASP).state == STATE_ON
        await _set(hass, again, STATE_ON)
        assert hass.states.get(WASP).state == STATE_OFF
    finally:
        await shutdown_integration(hass, [entry])


# Fan control


async def test_fan_control_follows_a_tracked_aggregate_created_at_runtime(
    hass: HomeAssistant,
) -> None:
    """No temperature source at start; fan control reacts once one appears."""
    fan = MockFan(name="mock_fan_0", unique_id="unique_fan_0")
    motion = MockBinarySensor(
        name="motion_a", unique_id="motion_a", device_class="motion"
    )
    await setup_mock_entities(hass, FAN_DOMAIN, {DEFAULT_MOCK_AREA: [fan]})
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, {DEFAULT_MOCK_AREA: [motion]})
    entry = _entry(
        **{
            CONF_FEATURE_FAN_GROUPS: {
                CONF_FAN_GROUPS_REQUIRED_STATE: AreaStates.OCCUPIED,
                CONF_FAN_GROUPS_SETPOINT: SETPOINT,
            }
        }
    )
    await init_integration(hass, [entry])
    try:
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: FAN_CONTROL}, blocking=True
        )
        await _set(hass, motion.entity_id, STATE_ON)
        assert hass.states.get(TEMPERATURE_AGGREGATE) is None
        assert hass.states.get(FAN_GROUP).state == STATE_OFF

        # The first source above the set point creates the aggregate; the fan follows.
        warm = await _add_source(
            hass,
            SENSOR_DOMAIN,
            "late_temperature",
            "temperature",
            str(SETPOINT + 10),
            UnitOfTemperature.CELSIUS,
        )
        assert float(hass.states.get(TEMPERATURE_AGGREGATE).state) == SETPOINT + 10
        assert hass.states.get(FAN_GROUP).state == STATE_ON

        # A second, cold source: the average falls below the set point.
        cold = await _add_source(
            hass,
            SENSOR_DOMAIN,
            "cold_temperature",
            "temperature",
            str(SETPOINT - 20),
            UnitOfTemperature.CELSIUS,
        )
        assert float(hass.states.get(TEMPERATURE_AGGREGATE).state) == SETPOINT - 5
        assert hass.states.get(FAN_GROUP).state == STATE_OFF

        # Without sources the aggregate has no value and the fan stays off.
        await _remove_source(hass, cold)
        assert hass.states.get(FAN_GROUP).state == STATE_ON
        await _remove_source(hass, warm)
        # Without sources the aggregate has no value (unavailable, never 0).
        assert hass.states.get(TEMPERATURE_AGGREGATE).state == STATE_UNAVAILABLE
        assert hass.states.get(FAN_GROUP).state == STATE_OFF

        # A source that comes back is used again.
        again = await _add_source(
            hass,
            SENSOR_DOMAIN,
            "temperature_again",
            "temperature",
            str(SETPOINT + 5),
            UnitOfTemperature.CELSIUS,
        )
        assert hass.states.get(FAN_GROUP).state == STATE_ON

        # After a reload the aggregate is tracked from the start.
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: FAN_CONTROL}, blocking=True
        )
        await _set(hass, motion.entity_id, STATE_OFF)
        await _set(hass, motion.entity_id, STATE_ON)
        assert hass.states.get(FAN_GROUP).state == STATE_ON
        await _set(hass, again, str(SETPOINT - 10))
        assert hass.states.get(FAN_GROUP).state == STATE_OFF
    finally:
        await shutdown_integration(hass, [entry])
