"""Catalog of the aggregating sensor types that Adaptive Areas offers.

This module is the single source of the offered aggregate types: the device classes,
their functional category, whether they are selected by default and how their sources
are combined. It deliberately imports nothing from `const` so that `const` can derive
its defaults from it.

Device classes outside this catalog are no longer offered. A configuration that already
stores such a class keeps it (legacy selection) until the user removes it; it can never
be added again. Classes another feature depends on are created regardless of the
selection (see `helpers/aggregate_selection.py`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

from homeassistant.components.binary_sensor import BinarySensorDeviceClass
from homeassistant.components.sensor import SensorDeviceClass

SENSOR: Final = "sensor"
BINARY_SENSOR: Final = "binary_sensor"

# Aggregation methods. Sensor groups use Home Assistant's group sensor types,
# binary sensors combine with a logical OR (Home Assistant's binary sensor group, any).
METHOD_MEAN: Final = "mean"
METHOD_MAX: Final = "max"
METHOD_SUM: Final = "sum"
METHOD_ANY: Final = "any"


@dataclass(frozen=True)
class AggregateType:
    """One offered aggregate: a device class of one domain."""

    domain: str
    device_class: str
    method: str
    default: bool = True

    @property
    def key(self) -> str:
        """Return the identifier used in texts and the panel."""
        return f"{self.domain}_{self.device_class}"


@dataclass(frozen=True)
class AggregateCategory:
    """A functional group of aggregate types."""

    key: str
    icon: str
    types: tuple[AggregateType, ...]


def _sensor(device_class: str, method: str, default: bool = True) -> AggregateType:
    return AggregateType(SENSOR, str(device_class), method, default)


def _binary(device_class: str, default: bool = True) -> AggregateType:
    return AggregateType(BINARY_SENSOR, str(device_class), METHOD_ANY, default)


AGGREGATE_CATEGORIES: Final[tuple[AggregateCategory, ...]] = (
    AggregateCategory(
        "room_climate",
        "mdi:home-thermometer-outline",
        (
            _sensor(SensorDeviceClass.TEMPERATURE, METHOD_MEAN),
            _sensor(SensorDeviceClass.HUMIDITY, METHOD_MEAN),
            _sensor(SensorDeviceClass.ILLUMINANCE, METHOD_MEAN),
        ),
    ),
    AggregateCategory(
        "air_quality",
        "mdi:air-filter",
        (
            _sensor(SensorDeviceClass.CO2, METHOD_MAX),
            _sensor(SensorDeviceClass.CO, METHOD_MAX),
            _sensor(SensorDeviceClass.PM25, METHOD_MAX),
            _sensor(SensorDeviceClass.PM10, METHOD_MAX),
            _sensor(SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS, METHOD_MAX),
            _sensor(SensorDeviceClass.VOLATILE_ORGANIC_COMPOUNDS_PARTS, METHOD_MAX),
        ),
    ),
    AggregateCategory(
        "presence",
        "mdi:motion-sensor",
        (
            _binary(BinarySensorDeviceClass.MOTION),
            _binary(BinarySensorDeviceClass.OCCUPANCY),
            _binary(BinarySensorDeviceClass.PRESENCE),
            _binary(BinarySensorDeviceClass.WINDOW),
            _binary(BinarySensorDeviceClass.DOOR),
            _binary(BinarySensorDeviceClass.OPENING, default=False),
        ),
    ),
    AggregateCategory(
        "safety",
        "mdi:shield-alert-outline",
        (
            _binary(BinarySensorDeviceClass.SMOKE),
            _binary(BinarySensorDeviceClass.GAS),
            _binary(BinarySensorDeviceClass.MOISTURE),
            _binary(BinarySensorDeviceClass.CO),
            _binary(BinarySensorDeviceClass.SAFETY, default=False),
        ),
    ),
    AggregateCategory(
        "energy",
        "mdi:lightning-bolt-outline",
        (
            _sensor(SensorDeviceClass.POWER, METHOD_SUM, default=False),
            _sensor(SensorDeviceClass.ENERGY, METHOD_SUM, default=False),
        ),
    ),
)

AGGREGATE_TYPES: Final[tuple[AggregateType, ...]] = tuple(
    item for category in AGGREGATE_CATEGORIES for item in category.types
)


def supported_aggregate_classes(domain: str) -> list[str]:
    """Return the offered device classes of a domain, in catalog order."""
    return [item.device_class for item in AGGREGATE_TYPES if item.domain == domain]


def default_aggregate_classes(domain: str) -> list[str]:
    """Return the device classes of a domain that a new configuration selects."""
    return [
        item.device_class
        for item in AGGREGATE_TYPES
        if item.domain == domain and item.default
    ]


def sensor_aggregation_method(device_class: str) -> str:
    """Return how a sensor aggregate combines its sources.

    Classes outside the catalog (legacy selections and feature dependencies) keep the
    method they had before the catalog existed: sum for power, current and energy,
    otherwise the mean.
    """
    for item in AGGREGATE_TYPES:
        if item.domain == SENSOR and item.device_class == device_class:
            return item.method
    if device_class in (
        SensorDeviceClass.POWER,
        SensorDeviceClass.CURRENT,
        SensorDeviceClass.ENERGY,
    ):
        return METHOD_SUM
    return METHOD_MEAN
