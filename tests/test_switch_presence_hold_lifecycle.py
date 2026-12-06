"""The presence hold switch registers its timer cleanup with the entity lifecycle."""

from unittest.mock import MagicMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_PRESENCE_HOLD,
    CONF_PRESENCE_HOLD_TIMEOUT,
    DOMAIN,
)
from custom_components.adaptive_areas.switch.presence_hold import PresenceHoldSwitch
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import get_basic_config_entry_data, init_integration

TIMER = "custom_components.adaptive_areas.switch.base.async_call_later"


async def _setup(hass: HomeAssistant) -> tuple[MockConfigEntry, str]:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_PRESENCE_HOLD: {CONF_PRESENCE_HOLD_TIMEOUT: 1}
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=data)
    await init_integration(hass, [entry])
    registry = er.async_get(hass)
    (hold,) = [
        e
        for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        if e.domain == "switch" and "presence_hold" in e.unique_id
    ]
    return entry, hold.entity_id


def test_constructor_registers_no_remove_callback(hass: HomeAssistant) -> None:
    """Cleanup belongs to the lifecycle: a switch that is never added registers none."""
    area = MagicMock()
    area.slug = "kitchen"
    area.feature_config.return_value = {CONF_PRESENCE_HOLD_TIMEOUT: 1}
    switch = PresenceHoldSwitch(area)
    assert switch.timeout == 1
    assert not getattr(switch, "_on_remove", None)


async def test_unload_cancels_the_pending_timeout_timer(hass: HomeAssistant) -> None:
    """Removing the switch cancels its running timeout exactly once."""
    entry, entity_id = await _setup(hass)
    cancel = MagicMock()
    with patch(TIMER, return_value=cancel) as call_later:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": entity_id}, blocking=True
        )
        await hass.async_block_till_done()
        assert hass.states.get(entity_id).state == STATE_ON
        call_later.assert_called_once()
        cancel.assert_not_called()

        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()

    cancel.assert_called_once()


async def test_turn_off_cancels_the_timer_and_removal_does_not_cancel_twice(
    hass: HomeAssistant,
) -> None:
    """After turn-off no timer is left for the removal to cancel."""
    entry, entity_id = await _setup(hass)
    cancel = MagicMock()
    with patch(TIMER, return_value=cancel):
        for service in ("turn_on", "turn_off"):
            await hass.services.async_call(
                "switch", service, {"entity_id": entity_id}, blocking=True
            )
            await hass.async_block_till_done()
        cancel.assert_called_once()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    cancel.assert_called_once()
