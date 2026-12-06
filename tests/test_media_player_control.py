"""Media player control switch: turn off the area's players when the area clears."""

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_mock_service,
)

from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import SERVICE_TURN_OFF, SERVICE_TURN_ON, STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_send

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_MEDIA_PLAYER_GROUPS,
    DOMAIN,
    AdaptiveAreasEvents,
    AreaStates,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockMediaPlayer

SWITCH_ID = (
    f"{SWITCH_DOMAIN}.adaptive_areas_media_player_groups_"
    f"{DEFAULT_MOCK_AREA}_media_player_control"
)


@pytest.fixture(name="control_entry")
async def _control_entry(hass: HomeAssistant) -> MockConfigEntry:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {CONF_FEATURE_MEDIA_PLAYER_GROUPS: {}}
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=data)
    await setup_mock_entities(
        hass,
        MEDIA_PLAYER_DOMAIN,
        {DEFAULT_MOCK_AREA: [MockMediaPlayer(name="mp_1", unique_id="mp_1")]},
    )
    await init_integration(hass, [entry])
    assert hass.states.get(SWITCH_ID).state == STATE_OFF  # control starts disabled
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {"entity_id": SWITCH_ID}, blocking=True
    )
    await hass.async_block_till_done()
    return entry


def _clear(hass: HomeAssistant, area_id: str) -> None:
    async_dispatcher_send(
        hass, AdaptiveAreasEvents.AREA_STATE_CHANGED, area_id, ([AreaStates.CLEAR], [])
    )


async def test_clear_turns_off_the_group_and_ignores_other_areas(
    hass: HomeAssistant, control_entry: MockConfigEntry
) -> None:
    """Only this Area's clear event switches the group off, once, via the service."""
    assert hass.states.get(SWITCH_ID).state == STATE_ON
    calls = async_mock_service(hass, MEDIA_PLAYER_DOMAIN, SERVICE_TURN_OFF)

    _clear(hass, "another_area")
    await hass.async_block_till_done()
    assert calls == []

    _clear(hass, DEFAULT_MOCK_AREA)
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert calls[0].data["entity_id"].startswith("media_player.adaptive_areas_")
    await shutdown_integration(hass, [control_entry])


async def test_disabled_control_sends_no_command(
    hass: HomeAssistant, control_entry: MockConfigEntry
) -> None:
    """Switching the control off stops the automation; switching it on resumes it."""
    calls = async_mock_service(hass, MEDIA_PLAYER_DOMAIN, SERVICE_TURN_OFF)
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {"entity_id": SWITCH_ID}, blocking=True
    )
    await hass.async_block_till_done()
    assert hass.states.get(SWITCH_ID).state == STATE_OFF

    _clear(hass, DEFAULT_MOCK_AREA)
    await hass.async_block_till_done()
    assert calls == []

    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {"entity_id": SWITCH_ID}, blocking=True
    )
    await hass.async_block_till_done()
    _clear(hass, DEFAULT_MOCK_AREA)
    await hass.async_block_till_done()
    assert len(calls) == 1
    await shutdown_integration(hass, [control_entry])


async def test_non_clear_state_change_sends_no_command(
    hass: HomeAssistant, control_entry: MockConfigEntry
) -> None:
    """Occupied states never switch the players off."""
    calls = async_mock_service(hass, MEDIA_PLAYER_DOMAIN, SERVICE_TURN_OFF)
    async_dispatcher_send(
        hass,
        AdaptiveAreasEvents.AREA_STATE_CHANGED,
        DEFAULT_MOCK_AREA,
        ([AreaStates.OCCUPIED], []),
    )
    await hass.async_block_till_done()
    assert calls == []
    await shutdown_integration(hass, [control_entry])


async def test_unavailable_turn_off_service_is_not_hidden(
    hass: HomeAssistant, control_entry: MockConfigEntry
) -> None:
    """A service call that cannot be made is re-raised instead of swallowed."""
    hass.services.async_remove(MEDIA_PLAYER_DOMAIN, SERVICE_TURN_OFF)
    switch = next(e for e in hass.data["switch"].entities if e.entity_id == SWITCH_ID)
    with pytest.raises(HomeAssistantError):
        await switch.area_state_changed(DEFAULT_MOCK_AREA, ([AreaStates.CLEAR], []))
    await shutdown_integration(hass, [control_entry])
