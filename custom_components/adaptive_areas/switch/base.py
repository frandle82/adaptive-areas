"""Base classes for switch."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.components.switch import SwitchDeviceClass
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.helpers.event import async_call_later

from custom_components.adaptive_areas.base.entities import AdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import ONE_MINUTE


class SwitchBase(AdaptiveEntity, SwitchEntity):
    """The base class for all the switches."""

    _skips_restore_when_new = True

    # ToggleEntity declares `_attr_state` as None; this class stores the on/off text there.
    _attr_state: str  # type: ignore[assignment]

    def __init__(self, area: AdaptiveArea, translation_key: str | None = None) -> None:
        """Initialize the base switch bits, basic just a mixin for the two types."""
        AdaptiveEntity.__init__(
            self, area, domain=SWITCH_DOMAIN, translation_key=translation_key
        )
        SwitchEntity.__init__(self)
        self._attr_device_class = SwitchDeviceClass.SWITCH
        self._attr_should_poll = False
        self._attr_is_on = False

    async def async_added_to_hass(self) -> None:
        """Call when entity about to be added to hass."""
        await super().async_added_to_hass()

        # Restore state
        last_state = await self.async_get_last_state()
        if last_state:
            self._attr_is_on = last_state.state == STATE_ON
            self._attr_extra_state_attributes = dict(last_state.attributes)

        self.async_write_ha_state()
        self.schedule_update_ha_state()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on presence hold."""
        self._attr_state = STATE_ON
        self._attr_is_on = True
        self.schedule_update_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off presence hold."""
        self._attr_state = STATE_OFF
        self._attr_is_on = False
        self.schedule_update_ha_state()


class ResettableSwitchBase(SwitchBase):
    """Control the presense/state from being changed for the device."""

    timeout: int

    def __init__(self, area: AdaptiveArea, timeout: int = 0) -> None:
        """Initialize the switch."""
        super().__init__(area)

        self.timeout = timeout
        self._timeout_callback: Callable[[], None] | None = None

    async def async_added_to_hass(self) -> None:
        """Register the timer cleanup once the entity is part of Home Assistant."""
        await super().async_added_to_hass()
        self.async_on_remove(self._clear_timers)

    def _clear_timers(self) -> None:
        """Remove the timer on entity removal."""
        if self._timeout_callback:
            self._timeout_callback()
            self._timeout_callback = None

    async def _timeout_turn_off(self, next_interval: datetime) -> None:
        """Turn off the presence hold after the timeout."""
        if self._attr_state == STATE_ON:
            await self.async_turn_off()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Turn on presence hold."""
        self._attr_state = STATE_ON
        self._attr_is_on = True
        self.schedule_update_ha_state()

        if self.timeout and not self._timeout_callback:
            self._timeout_callback = async_call_later(
                self.hass, self.timeout * ONE_MINUTE, self._timeout_turn_off
            )

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Turn off presence hold."""
        self._attr_state = STATE_OFF
        self._attr_is_on = False
        self.schedule_update_ha_state()

        if self._timeout_callback:
            self._timeout_callback()
            self._timeout_callback = None
