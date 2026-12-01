"""Suitable aggregate sources counted for the Area editor (aggregate_sources.py)."""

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
from homeassistant.const import PERCENTAGE, UnitOfTemperature
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.aggregate_sources import aggregate_source_counts
from custom_components.adaptive_areas.area_config import area_configurations
from custom_components.adaptive_areas.binary_sensor import (
    discover_binary_aggregate_source_groups,
)
from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
)
from custom_components.adaptive_areas.sensor import discover_aggregate_source_groups
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor, MockSensor


def _sensor(name: str, device_class: str, unit: str | None) -> MockSensor:
    attributes = {"unit_of_measurement": unit} if unit else {}
    return MockSensor(
        name=name,
        unique_id=name,
        native_value=20,
        device_class=device_class,
        native_unit_of_measurement=unit,
        unit_of_measurement=unit,
        extra_state_attributes=attributes,
    )


def _binary(name: str, device_class: str) -> MockBinarySensor:
    return MockBinarySensor(name=name, unique_id=name, device_class=device_class)


async def _setup_sources(hass: HomeAssistant) -> None:
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _sensor(
                    "temp_a", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS
                ),
                _sensor(
                    "temp_b", SensorDeviceClass.TEMPERATURE, UnitOfTemperature.CELSIUS
                ),
                # Without a unit a sensor is no aggregate source.
                _sensor("humidity_a", SensorDeviceClass.HUMIDITY, None),
                _sensor("humidity_b", SensorDeviceClass.HUMIDITY, PERCENTAGE),
            ]
        },
    )
    await setup_mock_entities(
        hass,
        BINARY_SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _binary("motion_a", BinarySensorDeviceClass.MOTION),
                _binary("motion_b", BinarySensorDeviceClass.MOTION),
                _binary("window_a", BinarySensorDeviceClass.WINDOW),
                _binary("connectivity_a", BinarySensorDeviceClass.CONNECTIVITY),
            ]
        },
    )


def _entry(features: dict[str, Any]) -> MockConfigEntry:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = features
    return MockConfigEntry(domain=DOMAIN, data=data, version=2, minor_version=12)


async def test_counts_match_the_discovery_and_exclude_own_aggregates(
    hass: HomeAssistant,
) -> None:
    """The counts are the platform discovery before the minimum, keyed by Area ID."""
    await _setup_sources(hass)
    entry = _entry({CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_MIN_ENTITIES: 2}})
    await init_integration(hass, [entry])
    try:
        counts = aggregate_source_counts(hass)
        area_id = area_configurations(entry)[0]["area_id"]
        assert list(counts) == [area_id]
        sensors, binaries = (
            counts[area_id][SENSOR_DOMAIN],
            counts[area_id][BINARY_SENSOR_DOMAIN],
        )
        # The temperature aggregate exists now; it is not counted as its own source.
        assert sensors["temperature"] == 2
        assert sensors["humidity"] == 1
        assert binaries["motion"] == 2
        assert binaries["window"] == 1
        # Not offered and not stored: not counted.
        assert "connectivity" not in binaries
        area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]
        created = {
            group.device_class: len(group.entity_ids)
            for group in discover_aggregate_source_groups(area)
        }
        created_binary = {
            group.device_class: len(group.entity_ids)
            for group in discover_binary_aggregate_source_groups(area)
        }
        # Every created aggregate has exactly the counted sources; the ones below the
        # minimum (humidity, window) are counted but not created.
        assert created == {"temperature": 2}
        assert created_binary == {"motion": 2}
    finally:
        await shutdown_integration(hass, [entry])


async def test_counts_without_the_aggregates_feature(hass: HomeAssistant) -> None:
    """Counting does not depend on the feature: the editor may enable it."""
    await _setup_sources(hass)
    entry = _entry({"presence_hold": {}})
    await init_integration(hass, [entry])
    try:
        (area_counts,) = aggregate_source_counts(hass).values()
        assert area_counts[SENSOR_DOMAIN]["temperature"] == 2
        assert area_counts[BINARY_SENSOR_DOMAIN]["motion"] == 2
        assert "connectivity" not in area_counts[BINARY_SENSOR_DOMAIN]
    finally:
        await shutdown_integration(hass, [entry])


async def test_counts_a_stored_legacy_type(hass: HomeAssistant) -> None:
    """A stored type that is no longer offered is counted until it is removed."""
    await _setup_sources(hass)
    entry = _entry(
        {
            CONF_FEATURE_AGGREGATION: {
                CONF_AGGREGATES_MIN_ENTITIES: 2,
                CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["connectivity"],
            }
        }
    )
    await init_integration(hass, [entry])
    try:
        (area_counts,) = aggregate_source_counts(hass).values()
        assert area_counts[BINARY_SENSOR_DOMAIN]["connectivity"] == 1
    finally:
        await shutdown_integration(hass, [entry])
