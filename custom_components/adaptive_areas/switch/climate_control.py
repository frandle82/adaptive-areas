"""Climate control feature switch."""

import logging
from time import monotonic

from homeassistant.components.climate.const import (
    ATTR_PRESET_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_PRESET_MODE,
)
from homeassistant.const import ATTR_ENTITY_ID, EntityCategory
from homeassistant.core import CALLBACK_TYPE, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_call_later

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import (
    CONF_CLIMATE_CONTROL_ENTITY_ID,
    CONF_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
    CONF_CLIMATE_CONTROL_PRESET_CLEAR,
    CONF_CLIMATE_CONTROL_PRESET_EXTENDED,
    CONF_CLIMATE_CONTROL_PRESET_OCCUPIED,
    CONF_CLIMATE_CONTROL_PRESET_SLEEP,
    DEFAULT_CLIMATE_CONTROL_PRESET_CLEAR,
    DEFAULT_CLIMATE_CONTROL_PRESET_EXTENDED,
    DEFAULT_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
    DEFAULT_CLIMATE_CONTROL_PRESET_OCCUPIED,
    DEFAULT_CLIMATE_CONTROL_PRESET_SLEEP,
    AreaStates,
    AdaptiveAreasEvents,
    AdaptiveAreasFeatureInfoClimateControl,
    AdaptiveAreasFeatures,
)
from custom_components.adaptive_areas.helpers.diagnostics import async_log_functional
from custom_components.adaptive_areas.switch.base import SwitchBase

_LOGGER = logging.getLogger(__name__)


class ClimateControlSwitch(SwitchBase):
    """Switch to enable/disable climate control."""

    feature_info = AdaptiveAreasFeatureInfoClimateControl()
    _attr_entity_category = EntityCategory.CONFIG

    preset_map: dict[str, str]
    climate_entity_id: str | None
    # Last preset failure written to the logbook (preset, exception class); logging only.
    _logged_preset_failure: tuple[str, str] | None = None

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the Climate control switch."""

        SwitchBase.__init__(self, area)
        feature_config = self.area.feature_config(AdaptiveAreasFeatures.CLIMATE_CONTROL)

        self.climate_entity_id = feature_config.get(
            CONF_CLIMATE_CONTROL_ENTITY_ID, None
        )

        if not self.climate_entity_id:
            raise ValueError("Climate entity not set")

        self.preset_map = {
            AreaStates.CLEAR: feature_config.get(
                CONF_CLIMATE_CONTROL_PRESET_CLEAR, DEFAULT_CLIMATE_CONTROL_PRESET_CLEAR
            ),
            AreaStates.OCCUPIED: feature_config.get(
                CONF_CLIMATE_CONTROL_PRESET_OCCUPIED,
                DEFAULT_CLIMATE_CONTROL_PRESET_OCCUPIED,
            ),
            AreaStates.SLEEP: feature_config.get(
                CONF_CLIMATE_CONTROL_PRESET_SLEEP, DEFAULT_CLIMATE_CONTROL_PRESET_SLEEP
            ),
            AreaStates.EXTENDED: feature_config.get(
                CONF_CLIMATE_CONTROL_PRESET_EXTENDED,
                DEFAULT_CLIMATE_CONTROL_PRESET_EXTENDED,
            ),
        }
        self.occupancy_threshold_minutes = feature_config.get(
            CONF_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
            DEFAULT_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
        )
        self._occupied_since: float | None = None
        self._occupancy_threshold_callback: CALLBACK_TYPE | None = None
        self.area.climate_control_switch = self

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
        self.async_on_remove(self._clear_occupancy_threshold_timer)

    async def async_will_remove_from_hass(self) -> None:
        """Drop the transient Area reference when the controller unloads."""
        if getattr(self.area, "climate_control_switch", None) is self:
            del self.area.climate_control_switch
        await super().async_will_remove_from_hass()

    async def area_state_changed(self, area_id, states_tuple):
        """Handle area state change event."""

        if not self.is_on:
            self.logger.debug("%s: Control disabled. Skipping.", self.name)
            self.area.trace_decision(
                feature="climate_control",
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

        if self.area.has_state(AreaStates.OCCUPIED):
            if self._occupied_since is None:
                self._occupied_since = monotonic()
                self._set_occupancy_threshold_timer()
        else:
            self._reset_occupancy_tracking()

        priority_states: list[str] = [
            AreaStates.SLEEP,
            AreaStates.EXTENDED,
            AreaStates.OCCUPIED,
        ]

        # Handle area clear because the other states doesn't matter
        if self.area.has_state(AreaStates.CLEAR):
            self._reset_occupancy_tracking()
            if self.preset_map[AreaStates.CLEAR]:
                await self.apply_preset(AreaStates.CLEAR)
            return

        # Handle each state top priority to last, returning early
        for p_state in priority_states:
            if p_state == AreaStates.OCCUPIED and not self._occupancy_threshold_met():
                self.logger.debug(
                    "%s: Occupancy threshold not met. Skipping occupied preset.",
                    self.name,
                )
                self.area.trace_decision(
                    feature="climate_control",
                    trigger="area_state_changed",
                    decision="no_action",
                    outcome="skipped",
                    reason_codes=["occupancy_threshold_not_met"],
                    target_count=1,
                )
                continue

            if self.area.has_state(p_state) and self.preset_map[p_state]:
                return await self.apply_preset(p_state)

    def _occupancy_threshold_met(self) -> bool:
        """Return True if the room has been occupied long enough to heat."""
        if self.occupancy_threshold_minutes <= 0:
            return True
        if self._occupied_since is None:
            return False

        occupied_duration = (monotonic() - self._occupied_since) / 60
        return occupied_duration >= self.occupancy_threshold_minutes

    @property
    def occupancy_pending(self) -> bool:
        """Return whether the occupied preset is still waiting for its threshold."""
        return (
            self.is_on
            and self.area.has_state(AreaStates.OCCUPIED)
            and not self._occupancy_threshold_met()
        )

    def runtime_decision(self) -> tuple[str, str | None]:
        """Return the current actionable Climate decision and configured preset."""
        if not self.is_on:
            return "no_action", None
        if self.area.has_state(AreaStates.CLEAR):
            state = AreaStates.CLEAR
        elif self.area.has_state(AreaStates.SLEEP):
            state = AreaStates.SLEEP
        elif self.area.has_state(AreaStates.EXTENDED):
            state = AreaStates.EXTENDED
        elif (
            self.area.has_state(AreaStates.OCCUPIED) and self._occupancy_threshold_met()
        ):
            state = AreaStates.OCCUPIED
        else:
            return "no_action", None
        preset = self.preset_map[state]
        return (str(state), preset) if preset else ("no_action", None)

    def _set_occupancy_threshold_timer(self) -> None:
        """Schedule a local re-check when the occupancy threshold expires."""
        self._clear_occupancy_threshold_timer()

        if self.occupancy_threshold_minutes <= 0:
            return

        self._occupancy_threshold_callback = async_call_later(
            self.hass,
            self.occupancy_threshold_minutes * 60,
            self._occupancy_threshold_elapsed,
        )

    def _clear_occupancy_threshold_timer(self) -> None:
        """Clear the local occupancy threshold timer."""
        if self._occupancy_threshold_callback is None:
            return

        self._occupancy_threshold_callback()
        self._occupancy_threshold_callback = None

    def _reset_occupancy_tracking(self) -> None:
        """Reset occupancy timing state."""
        self._occupied_since = None
        self._clear_occupancy_threshold_timer()

    @callback
    def _occupancy_threshold_elapsed(self, _now) -> None:
        """Re-evaluate climate presets after a short occupancy delay."""
        self._occupancy_threshold_callback = None
        self.hass.async_create_task(
            self.area_state_changed(self.area.id, (self.area.states, []))
        )

    async def apply_preset(self, state_name: str):
        """Set climate entity to given preset."""

        selected_preset: str = self.preset_map[state_name]

        try:
            await self.hass.services.async_call(
                CLIMATE_DOMAIN,
                SERVICE_SET_PRESET_MODE,
                {
                    ATTR_ENTITY_ID: self.climate_entity_id,
                    ATTR_PRESET_MODE: selected_preset,
                },
            )
        # pylint: disable-next=broad-exception-caught
        except Exception as e:
            self.logger.error("%s: Error applying preset: %s", self.name, str(e))
            failure = (selected_preset, type(e).__name__)
            if self._logged_preset_failure != failure:
                # Logging only: one entry per new failure cause, reset by a success.
                self._logged_preset_failure = failure
                async_log_functional(
                    self.hass,
                    "climate_preset_failed",
                    name=self.area.name,
                    entity_id=self.entity_id,
                    preset=selected_preset,
                )
            self.area.trace_decision(
                feature="climate_control",
                trigger="area_state_changed",
                decision="set_preset",
                outcome="failed",
                reason_codes=["action_failed"],
                target_count=1,
                exception_class=type(e).__name__,
            )
            return
        self._logged_preset_failure = None
        self.area.trace_decision(
            feature="climate_control",
            trigger="area_state_changed",
            decision="set_preset",
            outcome="executed",
            reason_codes=["area_state_matched", "action_executed"],
            target_count=1,
        )
