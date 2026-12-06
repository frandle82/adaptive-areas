"""Fan groups & control for Adaptive Areas."""

import logging

from homeassistant.components.fan.const import DOMAIN as FAN_DOMAIN
from homeassistant.components.group.fan import FanGroup
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import (
    CONF_FEATURE_FAN_GROUPS,
    EMPTY_STRING,
    AdaptiveAreasFeatureInfoFanGroups,
)
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from custom_components.adaptive_areas.util import cleanup_removed_entries
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasConfigEntry

_LOGGER = logging.getLogger(__name__)


# Entities of this platform are event driven (no polling, no coordinator) and own no
# device or service connection. Limiting concurrent actions would only queue unrelated
# Areas and could deadlock a group that forwards to another Adaptive Areas entity.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: AdaptiveAreasConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the Area config entry."""
    for area in get_runtime_areas_for_entry(hass, config_entry):
        await _async_setup_area(hass, area, async_add_entities)


async def _async_setup_area(
    hass: HomeAssistant,
    area: AdaptiveArea,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up fans for one runtime Area."""

    # Check feature availability
    if not area.has_feature(CONF_FEATURE_FAN_GROUPS):
        return

    # Check if there are any fan entities
    if not area.has_entities(FAN_DOMAIN):
        _LOGGER.debug("%s: No %s entities for area.", area.name, FAN_DOMAIN)
        return

    fan_entities: list[str] = [e["entity_id"] for e in area.entities[FAN_DOMAIN]]

    fan_groups: list[AreaFanGroup] = []
    try:
        fan_groups = [AreaFanGroup(area, fan_entities)]
        if fan_groups:
            async_add_entities(fan_groups)
    except Exception as e:  # pylint: disable=broad-exception-caught
        _LOGGER.error(
            "%s: Error creating fan group: %s",
            area.slug,
            str(e),
        )

    if FAN_DOMAIN in area.adaptive_entities:
        cleanup_removed_entries(
            area.hass, fan_groups, area.adaptive_entities[FAN_DOMAIN]
        )


class AreaFanGroup(AdaptiveEntity, FanGroup):
    """Fan Group."""

    feature_info = AdaptiveAreasFeatureInfoFanGroups()

    def __init__(self, area: AdaptiveArea, entities: list[str]) -> None:
        """Init the fan group for the area."""
        AdaptiveEntity.__init__(self, area=area, domain=FAN_DOMAIN)
        FanGroup.__init__(
            self,
            entities=entities,
            name=EMPTY_STRING,
            unique_id=self.unique_id,
        )

        delattr(self, "_attr_name")
