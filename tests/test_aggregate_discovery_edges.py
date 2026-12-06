"""Aggregate sensor discovery without the feature and with a failing class."""

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.sensor import (
    create_aggregate_sensors,
    discover_aggregate_source_groups,
)

from tests.test_environment import _area


def test_discovery_without_aggregation_feature_is_empty(hass: HomeAssistant) -> None:
    """No aggregation feature means no aggregate sources and no sensors."""
    area = _area(hass, environment=False)
    assert discover_aggregate_source_groups(area) == []
    assert create_aggregate_sensors(area) == []


def test_failing_class_is_logged_and_skipped(hass: HomeAssistant, caplog) -> None:
    """A class whose unit map is broken is logged; other classes are unaffected."""
    from unittest.mock import patch

    from custom_components.adaptive_areas import sensor as module
    from custom_components.adaptive_areas.const import (
        CONF_ENABLED_FEATURES,
        CONF_FEATURE_AGGREGATION,
    )

    area = _area(hass, environment=False)
    area.config[CONF_ENABLED_FEATURES] = {CONF_FEATURE_AGGREGATION: {}}
    with (
        patch.object(
            module, "effective_aggregate_classes", return_value={"temperature"}
        ),
        patch.object(
            module,
            "aggregate_source_candidates",
            return_value=({"temperature": ["sensor.a", "sensor.b"]}, {}),
        ),
        patch.object(module, "minimum_source_count", return_value=1),
    ):
        assert discover_aggregate_source_groups(area) == []
    assert "Error discovering 'temperature' aggregate sensor" in caplog.text
