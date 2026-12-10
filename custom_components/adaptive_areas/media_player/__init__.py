"""Platform file for Adaptive Area's media_player entities."""

import logging

from homeassistant.components.group.media_player import MediaPlayerGroup
from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER_DOMAIN

from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.global_entities import (
    KIND_AREA_AWARE_MEDIA_PLAYER,
    KIND_MEDIA_PLAYER_GROUPS,
    area_provides,
)
from custom_components.adaptive_areas.const import (
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER,
    CONF_FEATURE_MEDIA_PLAYER_GROUPS,
    CONF_NOTIFICATION_DEVICES,
    EMPTY_STRING,
    META_AREA_GLOBAL,
    AdaptiveAreasFeatureInfoMediaPlayerGroups,
)
from custom_components.adaptive_areas.helpers.area import (
    get_runtime_areas_for_entry,
    iter_runtime_areas,
)
from custom_components.adaptive_areas.media_player.area_aware_media_player import (
    AreaAwareMediaPlayer,
)
from custom_components.adaptive_areas.runtime_data import AdaptiveAreasConfigEntry
from custom_components.adaptive_areas.util import cleanup_removed_entries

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
    """Set up the area media player config entry."""
    for area in get_runtime_areas_for_entry(hass, config_entry):
        await _async_setup_area(hass, area, async_add_entities)


async def _async_setup_area(
    hass: HomeAssistant,
    area: AdaptiveArea,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up media players for one runtime Area."""

    entities_to_add: list[AreaAwareMediaPlayer | AreaMediaPlayerGroup] = []

    # Media Player Groups
    if area.has_feature(CONF_FEATURE_MEDIA_PLAYER_GROUPS) and area_provides(
        area, KIND_MEDIA_PLAYER_GROUPS
    ):
        _LOGGER.debug("%s: Setting up media player groups.", area.name)
        entities_to_add.extend(setup_media_player_group(area))

    # Check if we are the Global Meta Area
    if (
        area.is_meta()
        and area.id == META_AREA_GLOBAL.lower()
        and area_provides(area, KIND_AREA_AWARE_MEDIA_PLAYER)
    ):
        # Try to setup AAMP
        _LOGGER.debug("%s: Setting up Area-Aware media player", area.name)
        entities_to_add.extend(setup_area_aware_media_player(area))

    if entities_to_add:
        async_add_entities(entities_to_add)

    if MEDIA_PLAYER_DOMAIN in area.adaptive_entities:
        cleanup_removed_entries(
            area.hass, entities_to_add, area.adaptive_entities[MEDIA_PLAYER_DOMAIN]
        )


def setup_media_player_group(area: AdaptiveArea) -> list[AreaMediaPlayerGroup]:
    """Create the media player groups."""
    # Check if there are any media player devices
    if not area.has_entities(MEDIA_PLAYER_DOMAIN):
        _LOGGER.debug("%s: No %s entities.", area.name, MEDIA_PLAYER_DOMAIN)
        return []

    media_player_entities = [e["entity_id"] for e in area.entities[MEDIA_PLAYER_DOMAIN]]

    return [AreaMediaPlayerGroup(area, media_player_entities)]


def setup_area_aware_media_player(area: AdaptiveArea) -> list[AreaAwareMediaPlayer]:
    """Create Area-aware media player."""
    # Check if we have areas with MEDIA_PLAYER_DOMAIN entities
    areas_with_media_players: list[AdaptiveArea] = []

    for current_area in iter_runtime_areas(area.hass):

        # Skip meta areas
        if current_area.is_meta():
            _LOGGER.debug("%s: Is meta-area, skipping.", current_area.name)
            continue

        # Skip areas with feature not enabled
        if not current_area.has_feature(CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER):
            _LOGGER.debug(
                "%s: Does not have Area-aware media player feature enabled, skipping.",
                current_area.name,
            )
            continue

        # Skip areas without notification devices set
        notification_devices = current_area.feature_config(
            CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER
        ).get(CONF_NOTIFICATION_DEVICES)

        if not notification_devices:
            _LOGGER.debug(
                "%s: Has no notification devices, skipping.", current_area.name
            )
            continue

        # If all passes, we add this valid area to the list
        areas_with_media_players.append(current_area)

    if not areas_with_media_players:
        _LOGGER.debug(
            "No areas with %s notification devices. "
            "Skipping creation of area-aware-media-player",
            MEDIA_PLAYER_DOMAIN,
        )
        return []

    area_names = [i.name for i in areas_with_media_players]

    _LOGGER.debug(
        "%s: Setting up area-aware media player with areas: %s", area.name, area_names
    )

    return [AreaAwareMediaPlayer(area, areas_with_media_players)]


class AreaMediaPlayerGroup(AdaptiveEntity, MediaPlayerGroup):
    """Media player group."""

    feature_info = AdaptiveAreasFeatureInfoMediaPlayerGroups()

    def __init__(self, area: AdaptiveArea, entities: list[str]) -> None:
        """Initialize media player group."""
        AdaptiveEntity.__init__(self, area, domain=MEDIA_PLAYER_DOMAIN)
        MediaPlayerGroup.__init__(
            self,
            name=EMPTY_STRING,
            unique_id=self._attr_unique_id,
            entities=entities,
        )
