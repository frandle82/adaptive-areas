"""Suitable aggregate sources per loaded Area, counted for the Area editor of the panel.

Read-only. The counts come from the same discovery the sensor and binary sensor
platforms use to create aggregates (`aggregate_source_candidates`,
`binary_aggregate_source_candidates`), before the minimum number of sources is
applied, so the panel shows what the backend would find. Counted are the catalog
types, the stored legacy types and the types Wasp in a Box and fan control can
require, whether or not the aggregates feature is enabled: the panel applies the
selection, the requirements and the minimum to the configuration being edited.
A Meta Area counts the aggregates of its member Areas, because those are its sources.
"""

from __future__ import annotations

from typing import Any

from homeassistant.components.binary_sensor.const import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.binary_sensor import (
    binary_aggregate_source_candidates,
)
from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    CONF_RETAINED_FEATURES,
    FAN_GROUPS_ALLOWED_TRACKED_DEVICE_CLASS,
    WASP_IN_A_BOX_BOX_DEVICE_CLASSES,
    WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
)
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    selectable_aggregate_classes,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.sensor import aggregate_source_candidates

_REQUIRABLE: dict[str, tuple[str, ...]] = {
    SENSOR_DOMAIN: tuple(str(item) for item in FAN_GROUPS_ALLOWED_TRACKED_DEVICE_CLASS),
    BINARY_SENSOR_DOMAIN: tuple(
        str(item)
        for item in (
            *WASP_IN_A_BOX_WASP_DEVICE_CLASSES,
            *WASP_IN_A_BOX_BOX_DEVICE_CLASSES,
        )
    ),
}


def _counted_classes(config: Any, domain: str) -> list[str]:
    """Return the classes to count: catalog, stored legacy and requirable classes."""
    aggregates: Any = None
    if isinstance(config, dict):
        for key in (CONF_ENABLED_FEATURES, CONF_RETAINED_FEATURES):
            features = config.get(key)
            if isinstance(features, dict) and isinstance(
                features.get(CONF_FEATURE_AGGREGATION), dict
            ):
                aggregates = features[CONF_FEATURE_AGGREGATION]
                break
    classes = selectable_aggregate_classes(aggregates, domain)
    return classes + [item for item in _REQUIRABLE[domain] if item not in classes]


def aggregate_source_counts(
    hass: HomeAssistant,
) -> dict[str, dict[str, dict[str, int]]]:
    """Return {area_id: {domain: {device_class: suitable sources}}} for loaded Areas.

    Areas that are not loaded are missing; the panel shows their count as unknown.
    """
    counts: dict[str, dict[str, dict[str, int]]] = {}
    for area in iter_runtime_areas(hass):
        sensors, _units = aggregate_source_candidates(
            area, _counted_classes(area.config, SENSOR_DOMAIN)
        )
        binaries = binary_aggregate_source_candidates(
            area, _counted_classes(area.config, BINARY_SENSOR_DOMAIN)
        )
        counts[str(area.id)] = {
            SENSOR_DOMAIN: {key: len(value) for key, value in sensors.items()},
            BINARY_SENSOR_DOMAIN: {key: len(value) for key, value in binaries.items()},
        }
    return counts
