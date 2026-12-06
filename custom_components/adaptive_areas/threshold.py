"""Platform file for Adaptive Areas threhsold sensors."""

import logging

from homeassistant.components.binary_sensor.const import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.components.sensor.const import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
)
from homeassistant.components.threshold.binary_sensor import ThresholdSensor
from homeassistant.const import ATTR_DEVICE_CLASS
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity import Entity

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.aggregate_selection import (
    effective_aggregate_classes,
)
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_ILLUMINANCE_THRESHOLD,
    CONF_AGGREGATES_ILLUMINANCE_THRESHOLD_HYSTERESIS,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    DEFAULT_AGGREGATES_ILLUMINANCE_THRESHOLD,
    DEFAULT_AGGREGATES_ILLUMINANCE_THRESHOLD_HYSTERESIS,
    EMPTY_STRING,
    AdaptiveAreasFeatureInfoAggregates,
    AdaptiveAreasFeatureInfoThrehsold,
)

_LOGGER = logging.getLogger(__name__)


def create_illuminance_threshold(
    hass: HomeAssistant, area: AdaptiveArea
) -> Entity | None:
    """Create threhsold light binary sensor based off illuminance aggregate."""

    if not area.has_feature(CONF_FEATURE_AGGREGATION):
        return None

    illuminance_threshold = area.feature_config(CONF_FEATURE_AGGREGATION).get(
        CONF_AGGREGATES_ILLUMINANCE_THRESHOLD, DEFAULT_AGGREGATES_ILLUMINANCE_THRESHOLD
    )

    if illuminance_threshold == 0:
        return None

    # A configured threshold requires the illuminance aggregate (see
    # helpers/aggregate_selection.py), so it is effective even when not selected.
    if SensorDeviceClass.ILLUMINANCE not in effective_aggregate_classes(
        area.config.get(CONF_ENABLED_FEATURES), SENSOR_DOMAIN
    ):
        return None

    if SENSOR_DOMAIN not in area.entities:
        return None

    illuminance_sensors = [
        sensor["entity_id"]
        for sensor in area.entities[SENSOR_DOMAIN]
        if ATTR_DEVICE_CLASS in sensor
        and sensor[ATTR_DEVICE_CLASS] == SensorDeviceClass.ILLUMINANCE
    ]

    if not illuminance_sensors:
        return None

    illuminance_threshold_hysteresis_percentage = area.feature_config(
        CONF_FEATURE_AGGREGATION
    ).get(
        CONF_AGGREGATES_ILLUMINANCE_THRESHOLD_HYSTERESIS,
        DEFAULT_AGGREGATES_ILLUMINANCE_THRESHOLD_HYSTERESIS,
    )
    illuminance_threshold_hysteresis = 0

    if illuminance_threshold_hysteresis_percentage > 0:
        illuminance_threshold_hysteresis = illuminance_threshold * (
            illuminance_threshold_hysteresis_percentage / 100
        )

    # A single illuminance source is already the complete signal.  Using the
    # aggregate in that case can introduce a stale/indirect state change and
    # unnecessarily couples the threshold to the aggregate platform.  Keep
    # the aggregate as the source only when multiple illuminance sensors need
    # to be combined.
    illuminance_entity_id = (
        illuminance_sensors[0]
        if len(illuminance_sensors) == 1
        else resolve_generated_entity_id(
            area.hass,
            AdaptiveAreasFeatureInfoAggregates,
            SENSOR_DOMAIN,
            area.slug,
            SensorDeviceClass.ILLUMINANCE,
        )
    )

    if not illuminance_entity_id:
        return None

    _LOGGER.debug(
        "Creating illuminance threhsold sensor for area '%s': Threhsold: %d, Hysteresis: %d (%d%%)",
        area.slug,
        illuminance_threshold,
        illuminance_threshold_hysteresis,
        illuminance_threshold_hysteresis_percentage,
    )

    try:
        return AreaThresholdSensor(
            hass=hass,
            area=area,
            device_class=BinarySensorDeviceClass.LIGHT,
            entity_id=illuminance_entity_id,
            upper=illuminance_threshold,
            hysteresis=illuminance_threshold_hysteresis,
        )
    except Exception as e:  # pylint: disable=broad-exception-caught
        _LOGGER.error(
            "%s: Error creating calculated light sensor: %s",
            area.slug,
            str(e),
        )
        return None


class AreaThresholdSensor(AdaptiveEntity, ThresholdSensor):
    """Threshold sensor based off aggregates."""

    feature_info = AdaptiveAreasFeatureInfoThrehsold()

    def __init__(
        self,
        *,
        hass: HomeAssistant,
        area: AdaptiveArea,
        device_class: BinarySensorDeviceClass,
        entity_id: str,
        upper: int | None = None,
        lower: int | None = None,
        hysteresis: int = 0,
    ) -> None:
        """Initialize an area sensor group binary sensor."""

        AdaptiveEntity.__init__(
            self, area, domain=BINARY_SENSOR_DOMAIN, translation_key=device_class
        )
        ThresholdSensor.__init__(
            self,
            entity_id=entity_id,
            name=EMPTY_STRING,
            unique_id=self.unique_id,
            lower=lower,
            upper=upper,
            hysteresis=hysteresis,
            device_class=device_class,
        )
        delattr(self, "_attr_name")
