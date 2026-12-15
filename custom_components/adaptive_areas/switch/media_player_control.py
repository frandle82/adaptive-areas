"""Media player control feature switch."""

from collections.abc import Collection
import logging

from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_OFF, EntityCategory
from homeassistant.core import CoreState
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.absence_gate import AbsenceGate
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.const import (
    AreaStates,
    AdaptiveAreasEvents,
    AdaptiveAreasFeatureInfoMediaPlayerGroups,
)
from custom_components.adaptive_areas.switch.base import SwitchBase

_LOGGER = logging.getLogger(__name__)


class MediaPlayerControlSwitch(SwitchBase):
    """Switch to enable/disable climate control."""

    feature_info = AdaptiveAreasFeatureInfoMediaPlayerGroups()
    _attr_entity_category = EntityCategory.CONFIG

    media_player_group_id: str

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the Climate control switch."""

        SwitchBase.__init__(self, area)
        self._absence = AbsenceGate(area, "media_player_control")

        self.media_player_group_id = resolve_generated_entity_id(
            area.hass,
            AdaptiveAreasFeatureInfoMediaPlayerGroups,
            MEDIA_PLAYER_DOMAIN,
            self.area.slug,
        )

    async def async_added_to_hass(self) -> None:
        """Call when entity about to be added to hass."""
        await super().async_added_to_hass()

        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                AdaptiveAreasEvents.AREA_STATE_CHANGED,
                self.area_state_changed,
            )
        )

    async def area_state_changed(
        self, area_id: str, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> None:
        """Handle area state change event."""

        if not self.is_on:
            self._absence.reset()
            self.logger.debug("%s: Control disabled. Skipping.", self.name)
            self.area.trace_decision(
                feature="media_player_control",
                trigger="area_state_changed",
                decision="no_action",
                outcome="skipped",
                reason_codes=["control_disabled"],
            )
            return

        if area_id != self.area.id:
            _LOGGER.debug(
                "%s: Area state change event not for us. Skipping. (event: %s/self: %s)",
                self.name,
                area_id,
                self.area.id,
            )
            return

        if self.hass.state is not CoreState.running:
            # Start-up: no automatic command, and its events are not replayed. The next
            # regular state change decides.
            return

        # pylint: disable-next=unused-variable
        new_states, lost_states = states_tuple
        new_states = self._absence.confirmed(new_states)

        if AreaStates.CLEAR in new_states and self.media_player_group_id:
            _LOGGER.debug("%s: Area clear, turning off media players.", self.name)
            try:
                await self.hass.services.async_call(
                    MEDIA_PLAYER_DOMAIN,
                    SERVICE_TURN_OFF,
                    {ATTR_ENTITY_ID: self.media_player_group_id},
                )
            except Exception as err:
                self.area.trace_decision(
                    feature="media_player_control",
                    trigger="area_state_changed",
                    decision="turn_off",
                    outcome="failed",
                    reason_codes=["presence_cleared", "action_failed"],
                    target_count=1,
                    exception_class=type(err).__name__,
                )
                raise
            self.area.trace_decision(
                feature="media_player_control",
                trigger="area_state_changed",
                decision="turn_off",
                outcome="executed",
                reason_codes=["presence_cleared", "action_executed"],
                target_count=1,
            )
            return
