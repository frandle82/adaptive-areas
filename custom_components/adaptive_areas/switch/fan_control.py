"""Fan Control switch."""

from collections.abc import Collection
import logging

from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.sensor.const import DOMAIN as SENSOR_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    EntityCategory,
)
from homeassistant.core import CoreState, Event, EventStateChangedData
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.helpers.absence_gate import AbsenceGate
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.const import (
    CONF_FAN_GROUPS_REQUIRED_STATE,
    CONF_FAN_GROUPS_SETPOINT,
    CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    DEFAULT_FAN_GROUPS_REQUIRED_STATE,
    DEFAULT_FAN_GROUPS_SETPOINT,
    DEFAULT_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    AreaStates,
    AdaptiveAreasEvents,
    AdaptiveAreasFeatureInfoAggregates,
    AdaptiveAreasFeatureInfoFanGroups,
    AdaptiveAreasFeatures,
)
from custom_components.adaptive_areas.switch.base import SwitchBase

_LOGGER = logging.getLogger(__name__)


class FanControlSwitch(SwitchBase):
    """Switch to enable/disable fan control."""

    feature_info = AdaptiveAreasFeatureInfoFanGroups()
    _attr_entity_category = EntityCategory.CONFIG

    setpoint: float = 0.0
    tracked_entity_id: str

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the Fan control switch."""

        SwitchBase.__init__(self, area)
        self._absence = AbsenceGate(area, "fan_control")

        tracked_device_class = self.area.feature_config(
            AdaptiveAreasFeatures.FAN_GROUPS
        ).get(
            CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
            DEFAULT_FAN_GROUPS_TRACKED_DEVICE_CLASS,
        )
        self.tracked_entity_id = resolve_generated_entity_id(
            area.hass,
            AdaptiveAreasFeatureInfoAggregates,
            SENSOR_DOMAIN,
            self.area.slug,
            tracked_device_class,
        )

        self.setpoint = float(
            self.area.feature_config(AdaptiveAreasFeatures.FAN_GROUPS).get(
                CONF_FAN_GROUPS_SETPOINT, DEFAULT_FAN_GROUPS_SETPOINT
            )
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
        if self.area.environment is not None and not self.area.is_exterior():
            self.async_on_remove(
                self.area.environment.register_listener(
                    lambda: self.hass.async_create_task(
                        self.run_logic(self.area.states, trigger="environment_changed")
                    )
                )
            )
        if self.tracked_entity_id:
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    [self.tracked_entity_id],
                    self.aggregate_sensor_state_changed,
                )
            )

    async def aggregate_sensor_state_changed(
        self, event: Event[EventStateChangedData]
    ) -> None:
        """Call update state from track state change event."""

        await self.run_logic(self.area.states, trigger="aggregate_sensor_changed")

    async def area_state_changed(
        self, area_id: str, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> None:
        """Handle area state change event."""

        if area_id != self.area.id:
            _LOGGER.debug(
                "%s: Area state change event not for us. Skipping. (event: %s/self: %s)",
                self.name,
                area_id,
                self.area.id,
            )
            return

        # pylint: disable-next=unused-variable
        new_states, lost_states = states_tuple
        await self.run_logic(states=new_states)

    async def run_logic(
        self, states: Collection[str], *, trigger: str = "area_state_changed"
    ) -> None:
        """Run fan control logic."""

        if not self.is_on:
            _LOGGER.debug("%s: Control disabled, skipping.", self.name)
            self._absence.reset()
            self.area.trace_decision(
                feature="fan_control",
                trigger="area_state_changed",
                decision="no_action",
                outcome="skipped",
                reason_codes=["control_disabled"],
            )
            return

        if self.hass.state is not CoreState.running:
            # Start-up: no automatic command, and its events are not replayed. The next
            # regular state change decides.
            return

        fan_group_entity_id = resolve_generated_entity_id(
            self.area.hass,
            AdaptiveAreasFeatureInfoFanGroups,
            FAN_DOMAIN,
            self.area.slug,
        )

        if self.area.environment is not None and not self.area.is_exterior():
            await self._run_environment_request(trigger)
            return

        states = self._absence.confirmed(states, trigger)
        if AreaStates.CLEAR in states:
            _LOGGER.debug("%s: Area clear, turning off fans", self.name)
            await self._async_apply_service(SERVICE_TURN_OFF, "presence_cleared")
            return

        required_state = self.area.feature_config(AdaptiveAreasFeatures.FAN_GROUPS).get(
            CONF_FAN_GROUPS_REQUIRED_STATE, DEFAULT_FAN_GROUPS_REQUIRED_STATE
        )

        if required_state not in states:
            _LOGGER.debug(
                "%s: Area not in required state '%s' (states: %s)",
                self.name,
                required_state,
                str(states),
            )
            self.area.trace_decision(
                feature="fan_control",
                trigger="area_state_changed",
                decision="no_action",
                outcome="skipped",
                reason_codes=["required_state_not_matched"],
                target_count=1,
            )
            return

        _LOGGER.debug(
            "%s: Area in required state '%s', checking tracked aggregate and setpoint.",
            self.name,
            required_state,
        )
        if self.is_setpoint_reached():
            _LOGGER.debug("%s: Setpoint reached, turning on fans", self.name)
            await self._async_apply_service(SERVICE_TURN_ON, "threshold_met")
        else:
            fan_group_state = self.hass.states.get(fan_group_entity_id)
            if fan_group_state and fan_group_state.state == STATE_ON:
                _LOGGER.debug("%s: Setpoint not reached, turning off fans", self.name)
                await self._async_apply_service(SERVICE_TURN_OFF, "threshold_not_met")
            else:
                self.area.trace_decision(
                    feature="fan_control",
                    trigger="aggregate_sensor_changed",
                    decision="no_action",
                    outcome="skipped",
                    reason_codes=["threshold_not_met", "already_off"],
                    target_count=1,
                )
        return

    async def _run_environment_request(self, trigger: str) -> None:
        """Consume environment requests without changing their assessment."""
        assert self.area.environment is not None
        assessment = self.area.environment.assessment
        ventilation_request = str(assessment.get("ventilation_fan_request", "none"))
        circulation_request = str(assessment.get("circulation_fan_request", "none"))
        request_active = any(
            request != "none" for request in (ventilation_request, circulation_request)
        )
        fan_group_entity_id = resolve_generated_entity_id(
            self.area.hass,
            AdaptiveAreasFeatureInfoFanGroups,
            FAN_DOMAIN,
            self.area.slug,
        )
        fan_group_state = self.hass.states.get(fan_group_entity_id)
        if request_active:
            await self._async_apply_service(
                SERVICE_TURN_ON,
                "environment_request",
                trigger=trigger,
            )
        elif fan_group_state is not None and fan_group_state.state != STATE_OFF:
            await self._async_apply_service(
                SERVICE_TURN_OFF,
                "environment_request_cleared",
                trigger=trigger,
            )
        else:
            self.area.trace_decision(
                feature="fan_control",
                trigger=trigger,
                decision="no_action",
                outcome="skipped",
                reason_codes=["no_environment_fan_request"],
            )

    async def _async_apply_service(
        self,
        service: str,
        reason: str,
        *,
        entity_ids: list[str] | None = None,
        trigger: str = "aggregate_sensor_changed",
    ) -> None:
        """Run a fan action and record its safe result."""
        fan_group_entity_id = resolve_generated_entity_id(
            self.area.hass,
            AdaptiveAreasFeatureInfoFanGroups,
            FAN_DOMAIN,
            self.area.slug,
        )
        targets = entity_ids or ([fan_group_entity_id] if fan_group_entity_id else [])
        if not targets:
            return
        try:
            await self.hass.services.async_call(
                FAN_DOMAIN,
                service,
                {ATTR_ENTITY_ID: targets},
            )
        except Exception as err:
            self.area.trace_decision(
                feature="fan_control",
                trigger=trigger,
                decision=service,
                outcome="failed",
                reason_codes=[reason, "action_failed"],
                target_count=len(targets),
                exception_class=type(err).__name__,
            )
            raise
        self.area.trace_decision(
            feature="fan_control",
            trigger=trigger,
            decision=service,
            outcome="executed",
            reason_codes=[reason, "action_executed"],
            target_count=len(targets),
        )

    def is_setpoint_reached(self) -> bool:
        """Check wether the setpoint is reached."""

        tracked_sensor_state = self.hass.states.get(self.tracked_entity_id)

        if not tracked_sensor_state:
            _LOGGER.warning(
                "%s: Tracked sensor entity '%s' is not found. Please ensure aggregates are enabled and the selected device class is configured.",
                self.name,
                self.tracked_entity_id,
            )
            return False

        try:
            tracked_sensor_value = float(tracked_sensor_state.state)
        except TypeError, ValueError:
            _LOGGER.debug(
                "%s: Tracked sensor entity '%s' has a non-numeric state '%s'.",
                self.name,
                self.tracked_entity_id,
                tracked_sensor_state.state,
            )
            return False
        _LOGGER.debug(
            "%s: Setpoint value: %.2f, Sensor value: %.2f",
            self.name,
            self.setpoint,
            tracked_sensor_value,
        )
        return tracked_sensor_value >= self.setpoint
