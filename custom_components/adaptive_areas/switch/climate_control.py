"""Climate control feature switch.

Adaptive Areas only decides which climate profile applies and sends it once through
Home Assistant's native climate services. The temperature regulation stays with the
climate entity: no control loop, no retry. The profile is evaluated when the switch is
added, when the Area state changes and when the climate entity becomes available. A
profile refused as unsupported is evaluated again once the entity reports the functions
it needs.
"""

import asyncio
from collections.abc import Collection, Mapping
from datetime import datetime
import logging
from time import monotonic
from types import MappingProxyType
from typing import Any

from homeassistant.components.climate.const import (
    ATTR_FAN_MODE,
    ATTR_HUMIDITY,
    ATTR_HVAC_MODE,
    ATTR_PRESET_MODE,
    ATTR_SWING_HORIZONTAL_MODE,
    ATTR_SWING_MODE,
    ATTR_TARGET_TEMP_HIGH,
    ATTR_TARGET_TEMP_LOW,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_FAN_MODE,
    SERVICE_SET_HUMIDITY,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_SWING_HORIZONTAL_MODE,
    SERVICE_SET_SWING_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACMode,
)
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_TEMPERATURE,
    SERVICE_TURN_OFF,
    EntityCategory,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    State,
    callback,
)
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)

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
from custom_components.adaptive_areas.helpers.climate_profile import (
    PROFILE_PRESET,
    ClimateDecision,
    ClimateProfile,
    action_identity,
    build_profile,
    decide,
    is_available,
    pending_settings,
    profile_key,
    unsupported_settings,
    wanted_settings,
)
from custom_components.adaptive_areas.helpers.diagnostics import async_log_functional
from custom_components.adaptive_areas.helpers.sources import area_absence_confirmed
from custom_components.adaptive_areas.switch.base import SwitchBase

_LOGGER = logging.getLogger(__name__)

_TEMPERATURE_SETTINGS = ("temperature", "target_temp_range")


class ClimateControlSwitch(SwitchBase):
    """Switch to enable/disable climate control."""

    feature_info = AdaptiveAreasFeatureInfoClimateControl()
    _attr_entity_category = EntityCategory.CONFIG

    preset_map: dict[str, str]
    climate_entity_id: str
    # Stored ``profile_<state>`` entries; empty for a pure preset configuration.
    profile_config: Mapping[str, Mapping[str, Any]] = MappingProxyType({})
    # Identity of the last action handled in this runtime. Never persisted.
    handled_identity: tuple[Any, ...] | None = None
    # Result of the last handled action, for diagnostics.
    last_result: dict[str, Any] | None = None
    # Last failure written to the logbook (action, cause); logging only.
    _logged_failure: tuple[Any, ...] | None = None
    _unloaded = False
    # Number of the newest command sequence; only that one may still send.
    _sequence = 0
    # Until a first decision was possible, evaluations are traced as initial.
    _initial_done = False
    # Whether the current unknown presence is already in the decision trace.
    _unknown_traced = False
    # Action refused because the entity did not offer it; nothing was sent for it.
    _refused_identity: tuple[Any, ...] | None = None

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the Climate control switch."""

        SwitchBase.__init__(self, area)
        feature_config = self.area.feature_config(AdaptiveAreasFeatures.CLIMATE_CONTROL)

        climate_entity_id = feature_config.get(CONF_CLIMATE_CONTROL_ENTITY_ID, None)

        if not climate_entity_id:
            raise ValueError("Climate entity not set")
        self.climate_entity_id = climate_entity_id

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
        self.profile_config = {
            state: feature_config.get(profile_key(state)) or {}
            for state in self.preset_map
        }
        self.occupancy_threshold_minutes = feature_config.get(
            CONF_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
            DEFAULT_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
        )
        self._occupied_since: float | None = None
        self._occupancy_threshold_callback: CALLBACK_TYPE | None = None
        # One command sequence at a time: a newer profile waits until an older sequence
        # has stopped before it reads the entity state.
        self._command_lock = asyncio.Lock()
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
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, [self.climate_entity_id], self._climate_state_changed
            )
        )
        # The Area may have reported its state before this switch listened, and a
        # permanently empty room reports nothing further.
        self.hass.async_create_task(self._evaluate())

    async def async_will_remove_from_hass(self) -> None:
        """Drop the transient Area reference when the controller unloads."""
        self._unloaded = True
        if getattr(self.area, "climate_control_switch", None) is self:
            del self.area.climate_control_switch
        await super().async_will_remove_from_hass()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the automation; the next area state applies its profile again."""
        if not self.is_on:
            self.handled_identity = None
        await super().async_turn_on(**kwargs)

    @callback
    def _climate_state_changed(self, event: Event[EventStateChangedData]) -> None:
        """Decide again when the climate entity returns or offers a refused action."""
        old, new = event.data["old_state"], event.data["new_state"]
        if new is None or not is_available(new):
            return
        returned = old is None or not is_available(old)
        trigger = "climate_available" if returned else "climate_capabilities_changed"
        if self._refused_action_supported(new):
            self.handled_identity = self._refused_identity = None
        elif not returned:
            return
        self.hass.async_create_task(self._evaluate(trigger))

    def _refused_action_supported(self, state: State) -> bool:
        """Return whether the refused current action has become possible."""
        if (
            self._unloaded
            or not self.is_on
            or self._refused_identity is None
            or self._refused_identity != self.handled_identity
        ):
            return False
        profile = self._decide().profile
        if profile is None or self._identity(profile) != self._refused_identity:
            return False
        wanted = wanted_settings(profile, self.hass.config.units.temperature_unit)
        return not unsupported_settings(wanted, state)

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

        await self._evaluate("area_state_changed")

    async def _evaluate(self, trigger: str = "initial") -> None:
        """Apply the profile of the current Area state, if it is not handled yet."""
        # A presence sensor that has not evaluated yet reports its state afterwards.
        if self._unloaded or not self.area.states:
            return
        if not self._initial_done:
            trigger = "initial"

        if not self.is_on:
            self.logger.debug("%s: Control disabled. Skipping.", self.name)
            self._trace(
                "no_action",
                "skipped",
                ["control_disabled"],
                target_count=0,
                trigger=trigger,
            )
            return

        if self.area.has_state(AreaStates.OCCUPIED):
            if self._occupied_since is None:
                self._occupied_since = monotonic()
                self._set_occupancy_threshold_timer()
        else:
            self._reset_occupancy_tracking()

        # Handle area clear because the other states doesn't matter
        if self.area.has_state(AreaStates.CLEAR):
            self._reset_occupancy_tracking()

        decision = self._decide()
        if decision.reason == "presence_unknown":
            # Nothing is sent or forgotten; the recovered source reports again.
            if not self._unknown_traced:
                self._unknown_traced = True
                self._trace(
                    "no_action", "skipped", ["presence_unknown"], trigger=trigger
                )
            return
        self._initial_done = True
        self._unknown_traced = False
        if decision.profile is None or decision.state is None:
            if decision.reason == "occupancy_pending":
                self.logger.debug(
                    "%s: Occupancy threshold not met. Skipping occupied profile.",
                    self.name,
                )
                self._trace(
                    "no_action",
                    "skipped",
                    ["occupancy_threshold_not_met"],
                    trigger=trigger,
                )
            elif decision.state == AreaStates.CLEAR:
                # A vacancy ends the cycle: the next occupancy applies its profile again.
                self.handled_identity = None
                self.last_result = None
            return

        identity = self._identity(decision.profile)
        if identity == self.handled_identity:
            return
        if not identity:
            # "No change": a deliberate selection without any command.
            self.handled_identity = identity
            self.last_result = None
            self._trace("no_action", "skipped", ["profile_keep"], trigger=trigger)
            return
        await self.apply_profile(decision.state, decision.profile, trigger)

    def profiles(self) -> dict[str, ClimateProfile]:
        """Return the configured profile of every Area state."""
        return {
            state: build_profile(preset, self.profile_config.get(state))
            for state, preset in self.preset_map.items()
        }

    def _absence_confirmed(self) -> bool:
        """Return whether a clear Area is known to be empty."""
        return area_absence_confirmed(self.area)

    def _decide(self) -> ClimateDecision:
        if self.area.has_state(AreaStates.CLEAR) and not self._absence_confirmed():
            # Missing presence data never selects the clear profile.
            return ClimateDecision("presence_unknown")
        return decide(
            self.profiles(), self.area.has_state, self._occupancy_threshold_met
        )

    def _identity(self, profile: ClimateProfile) -> tuple[Any, ...]:
        return action_identity(profile, self.hass.config.units.temperature_unit)

    def _still_wanted(self, identity: tuple[Any, ...], sequence: int) -> bool:
        """Return whether a command sequence may still send commands."""
        if sequence != self._sequence or self._unloaded or not self.is_on:
            return False
        profile = self._decide().profile
        return profile is not None and self._identity(profile) == identity

    def _occupancy_threshold_met(self) -> bool:
        """Return True if the room has been occupied long enough to heat."""
        if self.occupancy_threshold_minutes <= 0:
            return True
        if self._occupied_since is None:
            return False

        occupied_duration = (monotonic() - self._occupied_since) / 60
        return bool(occupied_duration >= self.occupancy_threshold_minutes)

    @property
    def occupancy_pending(self) -> bool:
        """Return whether the occupied profile is still waiting for its threshold."""
        return bool(
            self.is_on
            and self.area.has_state(AreaStates.OCCUPIED)
            and not self._occupancy_threshold_met()
        )

    def runtime_decision(self) -> ClimateDecision:
        """Return the effective decision, as execution would take it now."""
        if not self.is_on:
            return ClimateDecision("control_disabled")
        return self._decide()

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
    def _occupancy_threshold_elapsed(self, _now: datetime) -> None:
        """Re-evaluate climate profiles after a short occupancy delay."""
        self._occupancy_threshold_callback = None
        self.hass.async_create_task(
            self.area_state_changed(self.area.id, (self.area.states, []))
        )

    async def apply_profile(
        self,
        state_name: str,
        profile: ClimateProfile,
        trigger: str = "area_state_changed",
    ) -> None:
        """Send the commands one profile still needs.

        Nothing is sent when any part of the action is unsupported. A failing command
        stops the sequence; earlier commands are neither repeated nor reverted.
        """
        identity = self._identity(profile)
        # Remembered before waiting: further events with this action add nothing.
        self.handled_identity = identity
        self._refused_identity = None
        self._sequence += 1
        sequence = self._sequence
        # An older sequence is still sending: the reported state may not show its
        # commands yet, so nothing is then skipped as already set.
        overtakes = self._command_lock.locked()
        async with self._command_lock:
            if not self._still_wanted(identity, sequence):
                self._forget(identity, sequence)
                return
            wanted = wanted_settings(profile, self.hass.config.units.temperature_unit)
            state = self.hass.states.get(self.climate_entity_id)
            if state is None or not is_available(state):
                # Nothing was sent, so a later area state may try this profile again.
                self._forget(identity, sequence)
                self._set_result(state_name, "skipped", "entity_unavailable")
                self._trace(
                    self._decision_code(profile),
                    "skipped",
                    ["entity_unavailable"],
                    trigger=trigger,
                )
                return
            if problems := unsupported_settings(wanted, state):
                setting, problem = problems[0]
                self.logger.warning(
                    "%s: Climate profile not applied, %s is %s for %s",
                    self.name,
                    setting,
                    problem.replace("_", " "),
                    self.climate_entity_id,
                )
                self._refused_identity = identity
                self._report_failure(
                    state_name,
                    profile,
                    setting,
                    "unsupported_setting",
                    [],
                    trigger=trigger,
                )
                return
            await self._send_sequence(
                state_name, profile, wanted, state, sequence, overtakes, trigger
            )

    async def _send_sequence(
        self,
        state_name: str,
        profile: ClimateProfile,
        wanted: Mapping[str, Any],
        state: State,
        sequence: int,
        overtakes: bool,
        trigger: str,
    ) -> None:
        identity = self._identity(profile)
        changes_mode = "hvac_mode" in wanted and state.state != wanted["hvac_mode"]
        done: list[str] = []
        for key, value in pending_settings(wanted, state, resend=overtakes):
            if done and not self._still_wanted(identity, sequence):
                self._forget(identity, sequence)
                self._set_result(state_name, "partial", "superseded", done)
                return
            if changes_mode and key in _TEMPERATURE_SETTINGS:
                # The new mode may offer other temperature features and limits.
                current = self.hass.states.get(self.climate_entity_id)
                if (
                    current is None
                    or not is_available(current)
                    or unsupported_settings({key: value}, current)
                ):
                    self._report_failure(
                        state_name,
                        profile,
                        key,
                        "unsupported_setting",
                        done,
                        trigger=trigger,
                    )
                    return
            try:
                await self._async_send(key, value, state)
            # pylint: disable-next=broad-exception-caught
            except Exception as err:
                self.logger.error(
                    "%s: Error applying climate setting %s: %s",
                    self.name,
                    key,
                    str(err),
                )
                self._report_failure(
                    state_name,
                    profile,
                    key,
                    "service_failed",
                    done,
                    type(err).__name__,
                    trigger=trigger,
                )
                return
            done.append(key)

        self._logged_failure = None
        if not done:
            self._set_result(state_name, "unchanged", "already_set")
            self._trace(
                self._decision_code(profile),
                "skipped",
                ["climate_already_set"],
                trigger=trigger,
            )
            return
        self._set_result(state_name, "executed", None, done)
        self._trace(
            self._decision_code(profile),
            "executed",
            ["area_state_matched", "action_executed"],
            trigger=trigger,
        )

    async def _async_send(self, key: str, value: Any, state: State) -> None:
        """Send one native climate command."""
        data: dict[str, Any] = {ATTR_ENTITY_ID: self.climate_entity_id}
        if key == "preset":
            service, data[ATTR_PRESET_MODE] = SERVICE_SET_PRESET_MODE, value
        elif key == "hvac_mode":
            if value == HVACMode.OFF and value not in (
                state.attributes.get("hvac_modes") or []
            ):
                service = SERVICE_TURN_OFF
            else:
                service, data[ATTR_HVAC_MODE] = SERVICE_SET_HVAC_MODE, value
        elif key == "temperature":
            service, data[ATTR_TEMPERATURE] = SERVICE_SET_TEMPERATURE, value
        elif key == "target_temp_range":
            service = SERVICE_SET_TEMPERATURE
            data[ATTR_TARGET_TEMP_LOW], data[ATTR_TARGET_TEMP_HIGH] = value
        elif key == "fan_mode":
            service, data[ATTR_FAN_MODE] = SERVICE_SET_FAN_MODE, value
        elif key == "humidity":
            service, data[ATTR_HUMIDITY] = SERVICE_SET_HUMIDITY, value
        elif key == "swing_mode":
            service, data[ATTR_SWING_MODE] = SERVICE_SET_SWING_MODE, value
        else:
            service = SERVICE_SET_SWING_HORIZONTAL_MODE
            data[ATTR_SWING_HORIZONTAL_MODE] = value
        await self.hass.services.async_call(
            CLIMATE_DOMAIN, service, data, blocking=True
        )

    def _forget(self, identity: tuple[Any, ...], sequence: int) -> None:
        """Forget an action that was not completed, unless a newer one replaced it."""
        if sequence == self._sequence and self.handled_identity == identity:
            self.handled_identity = None

    def _report_failure(
        self,
        state_name: str,
        profile: ClimateProfile,
        setting: str,
        reason: str,
        done: list[str],
        exception_class: str | None = None,
        *,
        trigger: str,
    ) -> None:
        """Record a failed or partial action. Only another action tries again."""
        self._set_result(
            state_name, "partial" if done else "failed", reason, done, setting
        )
        failure = (self._identity(profile), exception_class or reason)
        if self._logged_failure != failure:
            # Logging only: one entry per new failure cause, reset by a success.
            self._logged_failure = failure
            if profile.control_type == PROFILE_PRESET:
                async_log_functional(
                    self.hass,
                    "climate_preset_failed",
                    name=self.area.name,
                    entity_id=self.entity_id,
                    preset=profile.preset,
                )
            else:
                async_log_functional(
                    self.hass,
                    "climate_profile_failed",
                    name=self.area.name,
                    entity_id=self.entity_id,
                    setting=setting,
                )
        reason_codes = ["action_failed" if reason == "service_failed" else reason]
        if done:
            reason_codes.append("action_partial")
        self._trace(
            self._decision_code(profile),
            "failed",
            reason_codes,
            exception_class=exception_class,
            trigger=trigger,
        )

    def _set_result(
        self,
        state_name: str,
        outcome: str,
        reason: str | None,
        executed: list[str] | None = None,
        failed: str | None = None,
    ) -> None:
        self.last_result = {
            "state": str(state_name),
            "outcome": outcome,
            "reason": reason,
            "executed": list(executed or []),
            "failed": failed,
        }

    @staticmethod
    def _decision_code(profile: ClimateProfile) -> str:
        return (
            "set_preset" if profile.control_type == PROFILE_PRESET else "apply_profile"
        )

    def _trace(
        self,
        decision: str,
        outcome: str,
        reason_codes: list[str],
        *,
        trigger: str,
        target_count: int = 1,
        exception_class: str | None = None,
    ) -> None:
        extra = {"exception_class": exception_class} if exception_class else {}
        self.area.trace_decision(
            feature="climate_control",
            trigger=trigger,
            decision=decision,
            outcome=outcome,
            reason_codes=reason_codes,
            target_count=target_count,
            **extra,
        )
