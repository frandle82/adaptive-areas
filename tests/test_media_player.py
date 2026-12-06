"""Test for aggregate (group) sensor behavior."""

from collections.abc import AsyncGenerator
import logging
from typing import Any

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.media_player.const import (
    ATTR_MEDIA_CONTENT_ID,
    ATTR_MEDIA_CONTENT_TYPE,
    DOMAIN as MEDIA_PLAYER_DOMAIN,
    SERVICE_PLAY_MEDIA,
    MediaType,
)
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_MEDIA_STOP,
    STATE_IDLE,
    STATE_OFF,
    STATE_ON,
    STATE_PLAYING,
)
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    ATTR_STATES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER,
    CONF_NOTIFICATION_DEVICES,
    CONF_NOTIFY_STATES,
    DOMAIN,
    AreaStates,
)

from tests.const import DEFAULT_MOCK_AREA, MockAreaIds
from tests.helpers import (
    assert_in_attribute,
    assert_state,
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor, MockMediaPlayer

_LOGGER = logging.getLogger(__name__)


# Fixtures


@pytest.fixture(name="area_aware_media_player_global_config_entry")
def mock_config_entry_area_aware_media_player_global() -> MockConfigEntry:
    """Fixture for mock configuration entry."""
    data = get_basic_config_entry_data(MockAreaIds.GLOBAL)
    return MockConfigEntry(domain=DOMAIN, data=data)


@pytest.fixture(name="area_aware_media_player_area_config_entry")
def mock_config_entry_area_aware_media_player_area() -> MockConfigEntry:
    """Fixture for mock configuration entry."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data.update(
        {
            CONF_ENABLED_FEATURES: {
                CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER: {
                    CONF_NOTIFICATION_DEVICES: ["media_player.media_player_1"],
                    CONF_NOTIFY_STATES: [AreaStates.OCCUPIED],
                }
            }
        }
    )
    return MockConfigEntry(domain=DOMAIN, data=data)


@pytest.fixture(name="_setup_integration_area_aware_media_player")
async def setup_integration_area_aware_media_player(
    hass: HomeAssistant,
    area_aware_media_player_global_config_entry: MockConfigEntry,
    area_aware_media_player_area_config_entry: MockConfigEntry,
) -> AsyncGenerator[Any]:
    """Set up integration with secondary states config."""

    await init_integration(
        hass,
        [
            area_aware_media_player_area_config_entry,
            area_aware_media_player_global_config_entry,
        ],
    )
    yield
    await shutdown_integration(
        hass,
        [
            area_aware_media_player_area_config_entry,
            area_aware_media_player_global_config_entry,
        ],
    )


# Entities


@pytest.fixture(name="entities_media_player_single")
async def setup_entities_media_player_single(
    hass: HomeAssistant,
) -> list[MockMediaPlayer]:
    """Create multiple mock sensor and setup the system with it."""

    mock_media_player_entities = []

    mock_media_player_entities.append(
        MockMediaPlayer(name="media_player_1", unique_id="media_player_1")
    )
    await setup_mock_entities(
        hass, MEDIA_PLAYER_DOMAIN, {DEFAULT_MOCK_AREA: mock_media_player_entities}
    )
    return mock_media_player_entities


# Tests


async def test_area_aware_media_player(
    hass: HomeAssistant,
    entities_media_player_single: list[MockMediaPlayer],
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    _setup_integration_area_aware_media_player: AsyncGenerator[Any],
) -> None:
    """Test the area aware media player."""

    area_aware_media_player_id = (
        f"{MEDIA_PLAYER_DOMAIN}.adaptive_areas_area_aware_media_player_global"
    )

    area_sensor_entity_id = (
        f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_presence_tracking_kitchen_area_state"
    )
    motion_sensor_entity_id = entities_binary_sensor_motion_one[0].entity_id

    # Initialization tests

    # Mock media player
    media_player_state = hass.states.get(entities_media_player_single[0].entity_id)
    assert_state(media_player_state, STATE_OFF)

    # Area-Aware media player
    area_aware_media_player_state = hass.states.get(area_aware_media_player_id)
    assert_state(area_aware_media_player_state, STATE_IDLE)

    # AAMP and media-player groups are independent features. AAMP alone must not
    # create the media-player group automation switch.
    media_player_control_id = f"{SWITCH_DOMAIN}.adaptive_areas_media_player_groups_{DEFAULT_MOCK_AREA}_media_player_control"
    assert hass.states.get(media_player_control_id) is None

    # Test area clear

    # Ensure area is clear
    area_state = hass.states.get(area_sensor_entity_id)
    assert_state(area_state, STATE_OFF)

    # Send play to AAMP
    service_data = {
        ATTR_ENTITY_ID: area_aware_media_player_id,
        ATTR_MEDIA_CONTENT_TYPE: MediaType.MUSIC,
        ATTR_MEDIA_CONTENT_ID: 42,
    }
    await hass.services.async_call(
        MEDIA_PLAYER_DOMAIN, SERVICE_PLAY_MEDIA, service_data
    )
    await hass.async_block_till_done()

    # Ensure area MP & AAMP is NOT playing
    media_player_state = hass.states.get(entities_media_player_single[0].entity_id)
    assert_state(media_player_state, STATE_OFF)

    area_aware_media_player_state = hass.states.get(area_aware_media_player_id)
    assert_state(area_aware_media_player_state, STATE_IDLE)

    # Test area occupied

    # Ensure area is occupied
    # Turn on motion sensor
    hass.states.async_set(motion_sensor_entity_id, STATE_ON)
    await hass.async_block_till_done()

    area_binary_sensor = hass.states.get(area_sensor_entity_id)
    motion_sensor = hass.states.get(motion_sensor_entity_id)

    assert_state(motion_sensor, STATE_ON)
    assert_state(area_binary_sensor, STATE_ON)
    assert_in_attribute(area_binary_sensor, ATTR_STATES, AreaStates.OCCUPIED)

    # Send play to AAMP
    service_data = {
        ATTR_ENTITY_ID: area_aware_media_player_id,
        ATTR_MEDIA_CONTENT_TYPE: MediaType.MUSIC,
        ATTR_MEDIA_CONTENT_ID: 42,
    }
    await hass.services.async_call(
        MEDIA_PLAYER_DOMAIN, SERVICE_PLAY_MEDIA, service_data
    )
    await hass.async_block_till_done()

    # Ensure area MP is playing
    media_player_state = hass.states.get(entities_media_player_single[0].entity_id)
    assert_state(media_player_state, STATE_PLAYING)

    area_aware_media_player_state = hass.states.get(area_aware_media_player_id)
    assert_state(area_aware_media_player_state, STATE_IDLE)

    # Turn off area MP
    await hass.services.async_call(
        MEDIA_PLAYER_DOMAIN,
        SERVICE_MEDIA_STOP,
        {ATTR_ENTITY_ID: entities_media_player_single[0].entity_id},
    )
    await hass.async_block_till_done()

    # Ensure area MP is stopped
    media_player_state = hass.states.get(entities_media_player_single[0].entity_id)
    assert_state(media_player_state, STATE_IDLE)

    # Test area occupied + sleep

    # Ensure area is occupied + sleep

    # Send play to AAMP

    # Ensure area MP is NOT playing

    # Turn off AAMP


def _aamp(hass: HomeAssistant):
    return next(
        e
        for e in hass.data[MEDIA_PLAYER_DOMAIN].entities
        if e.entity_id.endswith("area_aware_media_player_global")
    )


async def test_active_areas_respect_sleep_and_notification_states(
    hass: HomeAssistant,
    entities_media_player_single: list[MockMediaPlayer],
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    _setup_integration_area_aware_media_player: AsyncGenerator[Any],
) -> None:
    """A sleeping Area is skipped unless sleep is a notify state; missing sensors are skipped."""
    entity = _aamp(hass)
    area = next(a for a in entity.areas if a.id == DEFAULT_MOCK_AREA)
    area_sensor = area.area_state_entity_id()

    hass.states.async_set(area_sensor, STATE_ON)
    area.states = [AreaStates.OCCUPIED]
    assert entity.get_active_areas() == [area]

    area.states = [AreaStates.OCCUPIED, AreaStates.SLEEP]
    assert entity.get_active_areas() == []  # sleep is not a notification state

    area.states = ["unrelated_state"]
    assert entity.get_active_areas() == []

    hass.states.async_remove(area_sensor)
    assert entity.get_active_areas() == []


async def test_failed_play_media_is_raised_and_attributes_list_areas(
    hass: HomeAssistant,
    entities_media_player_single: list[MockMediaPlayer],
    entities_binary_sensor_motion_one: list[MockBinarySensor],
    _setup_integration_area_aware_media_player: AsyncGenerator[Any],
) -> None:
    """A play command that cannot be sent is not swallowed."""
    from homeassistant.exceptions import HomeAssistantError

    entity = _aamp(hass)
    area = next(a for a in entity.areas if a.id == DEFAULT_MOCK_AREA)
    hass.states.async_set(area.area_state_entity_id(), STATE_ON)
    area.states = [AreaStates.OCCUPIED]
    entity.update_attributes()
    assert entity.extra_state_attributes["areas"]

    hass.services.async_remove(MEDIA_PLAYER_DOMAIN, SERVICE_PLAY_MEDIA)
    with pytest.raises(HomeAssistantError):
        await entity.async_play_media(MediaType.MUSIC, "42")
