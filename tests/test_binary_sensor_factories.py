"""Binary sensor factories: create what the configuration asks for, never raise."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from homeassistant.const import ATTR_DEVICE_CLASS, ATTR_ENTITY_ID

from custom_components.adaptive_areas import binary_sensor as platform
from custom_components.adaptive_areas.const import (
    CONF_BLE_TRACKER_ENTITIES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_BLE_TRACKERS,
    CONF_FEATURE_HEALTH,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_HEALTH_SENSOR_DEVICE_CLASSES,
)


def _area(features: dict | None = None, entities: dict | None = None):
    features = features or {}
    return SimpleNamespace(
        slug="kitchen",
        name="Kitchen",
        entities=entities or {},
        config={CONF_ENABLED_FEATURES: features},
        has_feature=lambda feature: feature in features,
        feature_config=lambda feature: features.get(feature, {}),
    )


class _Boom:
    def __init__(self, *args, **kwargs):
        raise RuntimeError("cannot build")


def test_wasp_in_a_box_needs_its_aggregates_and_survives_construction_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only with both features; a failing constructor is logged, not raised."""
    only_wasp = _area({CONF_FEATURE_WASP_IN_A_BOX: {}})
    assert platform.create_wasp_in_a_box_sensor(only_wasp) == []

    both = _area({CONF_FEATURE_WASP_IN_A_BOX: {}, CONF_FEATURE_AGGREGATION: {}})
    with patch.object(platform, "AreaWaspInABoxBinarySensor", _Boom):
        assert platform.create_wasp_in_a_box_sensor(both) == []
    assert "Error creating wasp in a box sensor: cannot build" in caplog.text


def test_ble_tracker_sensor_requires_configured_trackers(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """No feature or no tracker entity gives no sensor; errors are logged."""
    assert platform.create_ble_tracker_sensor(_area()) == []
    empty = _area({CONF_FEATURE_BLE_TRACKERS: {CONF_BLE_TRACKER_ENTITIES: []}})
    assert platform.create_ble_tracker_sensor(empty) == []

    configured = _area(
        {CONF_FEATURE_BLE_TRACKERS: {CONF_BLE_TRACKER_ENTITIES: ["sensor.beacon"]}}
    )
    with patch.object(platform, "AreaBLETrackerBinarySensor", _Boom):
        assert platform.create_ble_tracker_sensor(configured) == []
    assert "Error creating BLE tracker sensor: cannot build" in caplog.text


def test_health_sensor_collects_only_configured_device_classes(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Only binary sensors of the configured distress classes feed the sensor."""
    assert platform.create_health_sensors(_area()) == []
    assert platform.create_health_sensors(_area({CONF_FEATURE_HEALTH: {}})) == []

    entities = {
        "binary_sensor": [
            {ATTR_ENTITY_ID: "binary_sensor.smoke", ATTR_DEVICE_CLASS: "smoke"},
            {ATTR_ENTITY_ID: "binary_sensor.door", ATTR_DEVICE_CLASS: "door"},
            {ATTR_ENTITY_ID: "binary_sensor.plain"},
        ]
    }
    features = {CONF_FEATURE_HEALTH: {CONF_HEALTH_SENSOR_DEVICE_CLASSES: ["smoke"]}}
    built: list[dict] = []

    class _Recorder:
        def __init__(self, area, **kwargs):
            built.append(kwargs)

    with patch.object(platform, "AreaHealthBinarySensor", _Recorder):
        sensors = platform.create_health_sensors(_area(features, entities))
    assert len(sensors) == 1
    assert built[0]["entity_ids"] == ["binary_sensor.smoke"]

    with patch.object(platform, "AreaHealthBinarySensor", _Boom):
        assert platform.create_health_sensors(_area(features, entities)) == []
    assert "Error creating area health sensor: cannot build" in caplog.text

    none_match = {CONF_FEATURE_HEALTH: {CONF_HEALTH_SENSOR_DEVICE_CLASSES: ["gas"]}}
    assert platform.create_health_sensors(_area(none_match, entities)) == []


def test_aggregate_sensors_follow_selection_and_report_errors(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Selected classes with enough sources become aggregates; errors are logged."""
    assert platform.create_aggregate_sensors(_area()) == []
    assert (
        platform.create_aggregate_sensors(_area({CONF_FEATURE_AGGREGATION: {}})) == []
    )

    entities = {
        "binary_sensor": [
            {ATTR_ENTITY_ID: "binary_sensor.m1", ATTR_DEVICE_CLASS: "motion"},
            {ATTR_ENTITY_ID: "binary_sensor.m2", ATTR_DEVICE_CLASS: "motion"},
            {ATTR_ENTITY_ID: "binary_sensor.plain"},
        ]
    }
    area = _area({CONF_FEATURE_AGGREGATION: {}}, entities)
    with (
        patch.object(platform, "minimum_source_count", return_value=1),
        patch.object(platform, "effective_aggregate_classes", return_value=["motion"]),
    ):
        built = []

        class _Recorder:
            def __init__(self, area, device_class, entity_list):
                built.append((device_class, entity_list))

        with patch.object(platform, "AreaAggregateBinarySensor", _Recorder):
            assert len(platform.create_aggregate_sensors(area)) == 1
        assert built == [("motion", ["binary_sensor.m1", "binary_sensor.m2"])]

        with patch.object(platform, "AreaAggregateBinarySensor", _Boom):
            assert platform.create_aggregate_sensors(area) == []
        assert "Error creating 'motion' aggregate sensor: cannot build" in caplog.text

    with patch.object(platform, "minimum_source_count", return_value=3):
        assert platform.create_aggregate_sensors(area) == []
    with (
        patch.object(platform, "minimum_source_count", return_value=1),
        patch.object(platform, "effective_aggregate_classes", return_value=["smoke"]),
    ):
        assert platform.create_aggregate_sensors(area) == []
