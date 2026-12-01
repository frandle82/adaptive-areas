"""Minimum number of sources of selected and of required aggregates.

Aggregates another enabled feature needs (Wasp in a Box, fan groups, the illuminance
threshold) are created from one suitable source. Aggregates that are only selected
keep the configured minimum. Without a suitable source nothing is created.

Entity lifecycle: an aggregate that loses its requirement (feature switched off) and
does not reach the configured minimum is not created at the next setup; Home
Assistant removes its registry entry through the existing platform cleanup, and
automations using it lose the entity. A source removed at runtime empties the
aggregate's sources; the entity stays until the next setup.
"""

from __future__ import annotations

from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.components.sensor.const import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
)
from homeassistant.const import (
    LIGHT_LUX,
    PERCENTAGE,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.adaptive_areas.area_config import async_update_area
from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    CONF_AGGREGATES_ILLUMINANCE_THRESHOLD,
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    CONF_ENABLED_FEATURES,
    CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_WASP_IN_A_BOX_DELAY,
    CONF_WASP_IN_A_BOX_WASP_TIMEOUT,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    REQUIRED_MINIMUM_SOURCES,
    aggregate_selection_dto,
    configured_minimum_sources,
    minimum_source_count,
)
from tests.aggregate_rules import apply_dto_minimum
from tests.const import DEFAULT_MOCK_AREA, MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor, MockSensor

SLUG = DEFAULT_MOCK_AREA.value
WASP = {CONF_WASP_IN_A_BOX_DELAY: 0, CONF_WASP_IN_A_BOX_WASP_TIMEOUT: 0}


def _id(domain: str, device_class: str, slug: str = SLUG) -> str:
    return f"{domain}.adaptive_areas_aggregates_{slug}_aggregate_{device_class}"


def _aggregates(sensor=None, binary=None, **extra) -> dict[str, Any]:
    config: dict[str, Any] = {CONF_AGGREGATES_MIN_ENTITIES: 2, **extra}
    if sensor is not None:
        config[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] = sensor
    if binary is not None:
        config[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] = binary
    return config


def _entry(aggregates: dict[str, Any], **features: Any) -> MockConfigEntry:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {CONF_FEATURE_AGGREGATION: aggregates, **features}
    return MockConfigEntry(
        domain=DOMAIN,
        data=data,
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
    )


def _binary(name: str, device_class: str) -> MockBinarySensor:
    return MockBinarySensor(name=name, unique_id=name, device_class=device_class)


def _sensor(name: str, device_class: str, value: Any, unit: str) -> MockSensor:
    return MockSensor(
        name=name,
        unique_id=name,
        native_value=value,
        device_class=device_class,
        native_unit_of_measurement=unit,
        unit_of_measurement=unit,
        extra_state_attributes={"unit_of_measurement": unit},
    )


async def _single_door(hass: HomeAssistant) -> str:
    door = _binary("door_a", BinarySensorDeviceClass.DOOR)
    await setup_mock_entities(hass, BINARY_SENSOR_DOMAIN, {DEFAULT_MOCK_AREA: [door]})
    return door.entity_id


async def _features(hass: HomeAssistant, entry: MockConfigEntry, features) -> None:
    errors = await async_update_area(hass, entry, {CONF_ENABLED_FEATURES: features})
    assert errors == {}
    await hass.async_block_till_done()


# Central rule (pure)


def test_minimum_rule_prefers_requirements() -> None:
    """Required: one source; selected only: configured; both: the requirement wins."""
    selected = {CONF_FEATURE_AGGREGATION: _aggregates(binary=["door"])}
    assert minimum_source_count(selected, "binary_sensor", "door") == 2
    both = {**selected, CONF_FEATURE_WASP_IN_A_BOX: {}}
    assert minimum_source_count(both, "binary_sensor", "door") == 1
    assert minimum_source_count(both, "binary_sensor", "window") == 2
    fans = {
        CONF_FEATURE_AGGREGATION: _aggregates(),
        CONF_FEATURE_FAN_GROUPS: {CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS: "humidity"},
    }
    assert minimum_source_count(fans, "sensor", "humidity") == 1
    assert minimum_source_count(fans, "sensor", "temperature") == 2
    threshold = {
        CONF_FEATURE_AGGREGATION: _aggregates(
            **{CONF_AGGREGATES_ILLUMINANCE_THRESHOLD: 50}
        )
    }
    assert minimum_source_count(threshold, "sensor", "illuminance") == 1
    # A requirement exists only while the aggregates feature is enabled.
    # (Without the aggregates feature no aggregate exists; the fallback applies.)
    assert (
        minimum_source_count({CONF_FEATURE_WASP_IN_A_BOX: {}}, "binary_sensor", "door")
        == 0
    )


def test_configured_minimum_keeps_the_former_fallbacks() -> None:
    """Missing minimum: sensors 2, binary sensors 0 (unchanged behaviour)."""
    assert configured_minimum_sources({}, "sensor") == 2
    assert configured_minimum_sources({}, "binary_sensor") == 0
    assert configured_minimum_sources({CONF_AGGREGATES_MIN_ENTITIES: 3}, "sensor") == 3
    assert (
        configured_minimum_sources({CONF_AGGREGATES_MIN_ENTITIES: "x"}, "sensor") == 2
    )


def test_panel_minimum_matches_the_backend_rule() -> None:
    """The DTO minimum rule gives minimum_source_count for selected and required types."""
    for config in (
        {CONF_FEATURE_AGGREGATION: _aggregates()},
        {CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_MIN_ENTITIES: 1}},
        {CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_MIN_ENTITIES: 4}},
        {CONF_FEATURE_AGGREGATION: {}},
    ):
        features = {**config, CONF_FEATURE_WASP_IN_A_BOX: {}}
        dto = aggregate_selection_dto({CONF_ENABLED_FEATURES: features})
        assert dto["minimum"]["required"] == REQUIRED_MINIMUM_SOURCES
        for domain, device_class in (
            ("binary_sensor", "door"),
            ("binary_sensor", "window"),
            ("sensor", "temperature"),
        ):
            assert apply_dto_minimum(
                dto, features, domain, device_class
            ) == minimum_source_count(features, domain, device_class)
    # The fallbacks without a configured minimum are the former platform fallbacks.
    assert aggregate_selection_dto({})["minimum"] == {
        "option": CONF_AGGREGATES_MIN_ENTITIES,
        "required": 1,
        "fallback": {"sensor": 2, "binary_sensor": 0},
    }


# Runtime


async def test_selected_aggregate_with_one_source_waits_for_the_minimum(
    hass: HomeAssistant,
) -> None:
    """Case 1: selected only, one source, minimum 2: nothing is created."""
    await _single_door(hass)
    entry = _entry(_aggregates(binary=["door"]))
    await init_integration(hass, [entry])
    try:
        assert hass.states.get(_id(BINARY_SENSOR_DOMAIN, "door")) is None
    finally:
        await shutdown_integration(hass, [entry])


async def test_required_aggregates_use_one_source_and_need_one(
    hass: HomeAssistant,
) -> None:
    """Cases 2, 3, 4: required with one source, required without source, both."""
    await _single_door(hass)
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _sensor("hum_a", SensorDeviceClass.HUMIDITY, 50, PERCENTAGE)
            ]
        },
    )
    entry = _entry(
        _aggregates(sensor=["humidity"], binary=["door"]),
        **{
            CONF_FEATURE_WASP_IN_A_BOX: WASP,
            CONF_FEATURE_FAN_GROUPS: {CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS: "humidity"},
        },
    )
    await init_integration(hass, [entry])
    try:
        # Selected and required (door, humidity): the requirement wins.
        assert hass.states.get(_id(BINARY_SENSOR_DOMAIN, "door")) is not None
        assert float(hass.states.get(_id(SENSOR_DOMAIN, "humidity")).state) == 50
        # Required without any source: nothing is created.
        for device_class in ("garage_door", "motion", "occupancy"):
            assert hass.states.get(_id(BINARY_SENSOR_DOMAIN, device_class)) is None
    finally:
        await shutdown_integration(hass, [entry])


async def test_enabling_and_disabling_a_feature_changes_the_entity_lifecycle(
    hass: HomeAssistant,
) -> None:
    """Cases 5-7: enabling and disabling a feature, with and without a selection.

    The unique ID is the same whenever the entity exists.
    """
    door_source = await _single_door(hass)
    entry = _entry(_aggregates(binary=["door"]))
    await init_integration(hass, [entry])
    registry = er.async_get(hass)
    door = _id(BINARY_SENSOR_DOMAIN, "door")
    try:
        assert hass.states.get(door) is None

        # 5: enabling Wasp in a Box creates the door aggregate from one source.
        await _features(
            hass,
            entry,
            {
                CONF_FEATURE_AGGREGATION: _aggregates(binary=["door"]),
                CONF_FEATURE_WASP_IN_A_BOX: WASP,
            },
        )
        assert hass.states.get(door) is not None
        unique_id = registry.async_get(door).unique_id
        assert hass.states.get(door).attributes["entity_id"] == [door_source]

        # 6: disabling it while door stays selected: one source < minimum 2, so the
        # aggregate is not created and its registry entry is removed.
        await _features(
            hass, entry, {CONF_FEATURE_AGGREGATION: _aggregates(binary=["door"])}
        )
        assert hass.states.get(door) is None
        assert registry.async_get(door) is None

        # 7: enabled again without a manual selection, then disabled again.
        await _features(
            hass,
            entry,
            {
                CONF_FEATURE_AGGREGATION: _aggregates(binary=["window"]),
                CONF_FEATURE_WASP_IN_A_BOX: WASP,
            },
        )
        assert hass.states.get(door) is not None
        # Same generated unique ID as before.
        assert registry.async_get(door).unique_id == unique_id
        await _features(
            hass, entry, {CONF_FEATURE_AGGREGATION: _aggregates(binary=["window"])}
        )
        assert registry.async_get(door) is None
    finally:
        await shutdown_integration(hass, [entry])


async def test_wasp_in_a_box_with_a_single_door_and_motion_sensor(
    hass: HomeAssistant,
) -> None:
    """Case 8: one door and one motion sensor at the default minimum of 2."""
    motion = _binary("motion_a", BinarySensorDeviceClass.MOTION)
    door = _binary("door_a", BinarySensorDeviceClass.DOOR)
    await setup_mock_entities(
        hass, BINARY_SENSOR_DOMAIN, {DEFAULT_MOCK_AREA: [motion, door]}
    )
    entry = _entry(_aggregates(binary=[]), **{CONF_FEATURE_WASP_IN_A_BOX: WASP})
    await init_integration(hass, [entry])
    wasp = f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_wasp_in_a_box_{SLUG}"
    try:
        assert hass.states.get(_id(BINARY_SENSOR_DOMAIN, "door")) is not None
        assert hass.states.get(_id(BINARY_SENSOR_DOMAIN, "motion")) is not None

        hass.states.async_set(motion.entity_id, STATE_ON)
        await hass.async_block_till_done()
        assert hass.states.get(wasp).state == STATE_ON
        hass.states.async_set(motion.entity_id, STATE_OFF)
        await hass.async_block_till_done()
        assert hass.states.get(wasp).state == STATE_ON
        hass.states.async_set(door.entity_id, STATE_ON)
        await hass.async_block_till_done()
        assert hass.states.get(wasp).state == STATE_OFF
    finally:
        await shutdown_integration(hass, [entry])


async def test_required_aggregate_follows_sources_added_and_removed_at_runtime(
    hass: HomeAssistant,
) -> None:
    """Case 10: a required aggregate follows runtime sources.

    It appears with its first source and becomes unavailable when that source is
    removed; the entity stays until the next setup.
    """
    entry = _entry(_aggregates(binary=[]), **{CONF_FEATURE_WASP_IN_A_BOX: WASP})
    await init_integration(hass, [entry])
    registry = er.async_get(hass)
    door = _id(BINARY_SENSOR_DOMAIN, "door")
    try:
        assert hass.states.get(door) is None
        source = registry.async_get_or_create(
            BINARY_SENSOR_DOMAIN,
            "test",
            "late_door",
            suggested_object_id="late_door",
            original_device_class=BinarySensorDeviceClass.DOOR,
        )
        hass.states.async_set(source.entity_id, STATE_OFF, {"device_class": "door"})
        registry.async_update_entity(source.entity_id, area_id=DEFAULT_MOCK_AREA.value)
        await hass.async_block_till_done()
        assert hass.states.get(door) is not None
        assert hass.states.get(door).attributes["source_count"] == 1

        registry.async_remove(source.entity_id)
        await hass.async_block_till_done()
        # Without a source the aggregate has no value: it is unavailable and does not
        # keep the last state of the removed source.
        assert hass.states.get(door).state == STATE_UNAVAILABLE
    finally:
        await shutdown_integration(hass, [entry])


async def test_meta_area_required_aggregate_uses_one_child_aggregate(
    hass: HomeAssistant,
    all_areas_with_meta_config_entry: list[MockConfigEntry],
) -> None:
    """Case 9: a Meta Area's illuminance threshold needs one child aggregate only."""
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            MockAreaIds.KITCHEN: [
                _sensor("lux_kitchen", SensorDeviceClass.ILLUMINANCE, 80, LIGHT_LUX)
            ]
        },
    )
    entries = all_areas_with_meta_config_entry
    by_area = {entry.data["id"]: entry for entry in entries}
    by_area[MockAreaIds.INTERIOR.value].data[CONF_ENABLED_FEATURES][
        CONF_FEATURE_AGGREGATION
    ] = _aggregates(
        sensor=["illuminance"], **{CONF_AGGREGATES_ILLUMINANCE_THRESHOLD: 100}
    )
    by_area[MockAreaIds.GLOBAL.value].data[CONF_ENABLED_FEATURES][
        CONF_FEATURE_AGGREGATION
    ] = _aggregates(sensor=["illuminance"])
    regular = [
        area
        for area in MockAreaIds
        if area
        not in (
            MockAreaIds.INTERIOR,
            MockAreaIds.EXTERIOR,
            MockAreaIds.GLOBAL,
            MockAreaIds.GROUND_LEVEL,
            MockAreaIds.FIRST_FLOOR,
            MockAreaIds.SECOND_FLOOR,
        )
    ]
    await init_integration(hass, entries, regular)
    try:
        await hass.async_block_till_done()
        interior = next(
            runtime[DATA_AREA_OBJECT]
            for runtime in hass.data[MODULE_DATA].values()
            if runtime[DATA_AREA_OBJECT].id == MockAreaIds.INTERIOR
        )
        assert (
            minimum_source_count(
                interior.config.get(CONF_ENABLED_FEATURES), "sensor", "illuminance"
            )
            == 1
        )
        state = hass.states.get(
            _id(SENSOR_DOMAIN, "illuminance", MockAreaIds.INTERIOR.value)
        )
        assert state is not None
        assert float(state.state) == 80
        assert state.attributes["source_count"] == 1
        # Control: the global Meta Area has no threshold and keeps the minimum 2.
        assert (
            hass.states.get(_id(SENSOR_DOMAIN, "illuminance", MockAreaIds.GLOBAL.value))
            is None
        )
    finally:
        await shutdown_integration(hass, entries)
