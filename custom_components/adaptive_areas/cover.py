"""Cover controls for adaptive areas."""

import logging

from homeassistant.components.cover import (
    DEVICE_CLASSES as COVER_DEVICE_CLASSES,
    CoverDeviceClass,
)
from homeassistant.components.cover.const import DOMAIN as COVER_DOMAIN
from homeassistant.components.group.cover import CoverGroup
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.global_entities import (
    KIND_COVER_GROUPS,
    area_provides,
)
from custom_components.adaptive_areas.const import (
    CONF_FEATURE_COVER_GROUPS,
    EMPTY_STRING,
    AdaptiveAreasFeatureInfoCoverGroups,
)
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from custom_components.adaptive_areas.util import cleanup_removed_entries
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasConfigEntry

_LOGGER = logging.getLogger(__name__)
DEPENDENCIES = ["adaptive_areas"]


# Entities of this platform are event driven (no polling, no coordinator) and own no
# device or service connection. Limiting concurrent actions would only queue unrelated
# Areas and could deadlock a group that forwards to another Adaptive Areas entity.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the area cover config entry."""
    for area in get_runtime_areas_for_entry(hass, config_entry):
        await _async_setup_area(hass, area, async_add_entities)


async def _async_setup_area(
    hass: HomeAssistant,
    area: AdaptiveArea,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up covers for one runtime Area."""

    # Check feature availability
    if not area.has_feature(CONF_FEATURE_COVER_GROUPS) or not area_provides(
        area, KIND_COVER_GROUPS
    ):
        return

    # Check if there are any covers
    if not area.has_entities(COVER_DOMAIN):
        _LOGGER.debug("No %s entities for area %s", COVER_DOMAIN, area.name)
        return

    entities_to_add = []

    # Append None to the list of device classes to catch those covers that
    # don't have a device class assigned (and put them in their own group)
    for device_class in [*COVER_DEVICE_CLASSES, None]:
        covers_in_device_class = [
            e["entity_id"]
            for e in area.entities[COVER_DOMAIN]
            if e.get("device_class") == device_class
        ]

        if any(covers_in_device_class):
            _LOGGER.debug(
                "Creating %s cover group for %s with covers: %s",
                device_class,
                area.name,
                covers_in_device_class,
            )
            entities_to_add.append(AreaCoverGroup(area, device_class))

    if entities_to_add:
        async_add_entities(entities_to_add)

    if COVER_DOMAIN in area.adaptive_entities:
        cleanup_removed_entries(
            area.hass, entities_to_add, area.adaptive_entities[COVER_DOMAIN]
        )


class AreaCoverGroup(AdaptiveEntity, CoverGroup):
    """Cover group for handling all the covers in the area."""

    feature_info = AdaptiveAreasFeatureInfoCoverGroups()

    def __init__(self, area: AdaptiveArea, device_class: str | None) -> None:
        """Initialize the cover group."""
        AdaptiveEntity.__init__(
            self, area, domain=COVER_DOMAIN, translation_key=device_class
        )
        sensor_device_class: CoverDeviceClass | None = (
            CoverDeviceClass(device_class) if device_class else None
        )
        self._attr_device_class = sensor_device_class
        self._entities = [
            e
            for e in area.entities[COVER_DOMAIN]
            if e.get("device_class") == device_class
        ]
        CoverGroup.__init__(
            self,
            entities=[e["entity_id"] for e in self._entities],
            name=EMPTY_STRING,
            unique_id=self._attr_unique_id,
        )
        delattr(self, "_attr_name")
