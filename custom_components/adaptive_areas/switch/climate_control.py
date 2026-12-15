"""Climate control feature switch.

Adaptive Areas only decides which climate profile applies and sends it once through
Home Assistant's native climate services. The temperature regulation stays with the
climate entity: no control loop, no retry. The profile is evaluated when the switch is
added, when the Area state changes, when the switch is turned on and when the climate
entity becomes available. A profile refused as unsupported is evaluated again once the
entity reports the functions it needs.

A manual command (helpers/climate_override.py) stops the automation until the confirmed
presence changes or the override is ended.
"""

import asyncio
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, replace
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
    EVENT_CALL_SERVICE,
    SERVICE_TURN_OFF,
    EntityCategory,
)
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    CoreState,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
)
from homeassistant.helpers.start import async_at_started

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import (
    CONF_CLIMATE_CONTROL_ENTITY_ID,
    CONF_CLIMATE_CONTROL_OCCUPANCY_THRESHOLD,
    CONF_CLIMATE_CONTROL_PRESET_CLEAR,
    CONF_CLIMATE_CONTROL_PRESET_EXTENDED,
    CONF_CLIMATE_CONTROL_PRESET_OCCUPIED,
    CONF_CLIMATE_CONTROL_PRESET_SLEEP,
    DOMAIN,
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
from custom_components.adaptive_areas.helpers.climate_override import (
    MANUAL_SERVICES,
    OVERRIDE_ATTRIBUTES,
    PRESENCE_CLEAR,
    PRESENCE_OCCUPIED,
    SOURCE_CONTROL_CENTER,
    SOURCE_EXTERNAL,
    ClimateOverride,
    action_targets,
    is_own_climate_context,
    own_climate_context,
    restored_override,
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
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.helpers.diagnostics import async_log_functional
from custom_components.adaptive_areas.helpers.sources import area_absence_confirmed
from custom_components.adaptive_areas.switch.base import SwitchBase

_LOGGER = logging.getLogger(__name__)

_TEMPERATURE_SETTINGS = ("temperature", "target_temp_range")


@dataclass(frozen=True)
class _Sent:
    """What one command sequence did; ``problem`` is None when it completed."""

    done: list[str]
    failed: str | None = None
    problem: str | None = None
    error: Exception | None = None


def _refused(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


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
    # The valid manual override, mirrored into the switch attributes.
    override: ClimateOverride | None = None
    # Last confirmed presence; unknown presence never replaces it.
    _presence: str | None = None
    # Whether the suppression by the current override is already traced.
    _suppression_traced = False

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
        self.override = restored_override(
            getattr(self, "_attr_extra_state_attributes", None) or {},
            self.climate_entity_id,
        )
        self._write_override()

        self.async_on_remove(
            self.hass.bus.async_listen(
                EVENT_CALL_SERVICE,
                self._climate_action_called,
                event_filter=self._is_climate_action,
            )
        )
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
        # permanently empty room reports nothing further. No command is sent before Home
        # Assistant has started: the current state is judged once at the start (at once when
        # Home Assistant is already running).
        self.async_on_remove(async_at_started(self.hass, self._async_started))

    @callback
    def _async_started(self, _hass: HomeAssistant) -> None:
        """Judge the current state once Home Assistant has started."""
        self.hass.async_create_task(self._evaluate())

    async def async_will_remove_from_hass(self) -> None:
        """Drop the transient Area reference when the controller unloads."""
        self._unloaded = True
        if getattr(self.area, "climate_control_switch", None) is self:
            del self.area.climate_control_switch
        await super().async_will_remove_from_hass()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Enable the automation and evaluate the current Area state at once."""
        enabled = not self.is_on
        if enabled:
            self.handled_identity = None
        await super().async_turn_on(**kwargs)
        if enabled:
            self.hass.async_create_task(self._evaluate("automation_enabled"))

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

        self._observe_presence()
        if self.area.has_state(AreaStates.OCCUPIED):
            if self._occupied_since is None:
                self._occupied_since = monotonic()
                self._set_occupancy_threshold_timer()
        else:
            self._reset_occupancy_tracking()

        if self.hass.state is not CoreState.running:
            # Start-up: no automatic command. Events of this phase are not replayed;
            # `async_at_started` judges the current state once.
            return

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

        if self.override is not None:
            if not self._suppression_traced:
                self._suppression_traced = True
                self._trace(
                    "no_action",
                    "skipped",
                    ["manual_override_active"],
                    trigger=trigger,
                )
            return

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
        if self.override is not None:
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
        sent = await self._send_settings(
            wanted,
            state,
            resend=overtakes,
            still_wanted=lambda: self._still_wanted(identity, sequence),
            context=own_climate_context(self.hass),
        )
        done = sent.done
        if sent.problem == "superseded":
            self._forget(identity, sequence)
            self._set_result(state_name, "partial", "superseded", done)
            return
        if sent.problem is not None and sent.failed is not None:
            self._report_failure(
                state_name,
                profile,
                sent.failed,
                sent.problem,
                done,
                type(sent.error).__name__ if sent.error else None,
                trigger=trigger,
            )
            return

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

    async def _send_settings(
        self,
        wanted: Mapping[str, Any],
        state: State,
        *,
        resend: bool,
        still_wanted: Callable[[], bool],
        context: Context,
    ) -> _Sent:
        """Send the pending settings in order; stop at the first problem."""
        changes_mode = "hvac_mode" in wanted and state.state != wanted["hvac_mode"]
        done: list[str] = []
        for key, value in pending_settings(wanted, state, resend=resend):
            if done and not still_wanted():
                return _Sent(done, key, "superseded")
            if changes_mode and key in _TEMPERATURE_SETTINGS:
                # The new mode may offer other temperature features and limits.
                current = self.hass.states.get(self.climate_entity_id)
                if (
                    current is None
                    or not is_available(current)
                    or unsupported_settings({key: value}, current)
                ):
                    return _Sent(done, key, "unsupported_setting")
            try:
                await self._async_send(key, value, state, context)
            # pylint: disable-next=broad-exception-caught
            except Exception as err:
                self.logger.error(
                    "%s: Error applying climate setting %s: %s",
                    self.name,
                    key,
                    str(err),
                )
                return _Sent(done, key, "service_failed", err)
            done.append(key)
        return _Sent(done)

    async def _async_send(
        self, key: str, value: Any, state: State, context: Context
    ) -> None:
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
            CLIMATE_DOMAIN, service, data, blocking=True, context=context
        )

    # Manual override ----------------------------------------------------------

    def _confirmed_presence(self) -> str | None:
        """Return the measured presence of the Area, or None when it is unknown."""
        if self.area.has_state(AreaStates.OCCUPIED):
            return PRESENCE_OCCUPIED
        if self.area.has_state(AreaStates.CLEAR) and self._absence_confirmed():
            return PRESENCE_CLEAR
        return None

    def _observe_presence(self) -> None:
        """End the override when the confirmed presence differs from the one it began in."""
        presence = self._confirmed_presence()
        if presence is None:
            return
        self._presence = presence
        if self.override is None or self.override.presence == presence:
            return
        if self.override.presence is None:
            self.override = replace(self.override, presence=presence)
            self._write_override()
            return
        self._end_override("presence_changed", "presence_changed")

    def _start_override(self, source: str, profile: str | None = None) -> None:
        """Block the automation; every older command sequence stops."""
        self._sequence += 1
        self.handled_identity = self._refused_identity = None
        self._suppression_traced = False
        self.override = ClimateOverride(
            source,
            self.climate_entity_id,
            self._confirmed_presence() or self._presence,
            profile,
        )
        self._write_override()

    def _end_override(self, reason: str, trigger: str) -> None:
        self._sequence += 1
        self.handled_identity = self._refused_identity = None
        self.override = None
        self._write_override()
        self._trace("manual_override_ended", "executed", [reason], trigger=trigger)

    def _write_override(self) -> None:
        """Mirror the override into the attributes Home Assistant restores."""
        attributes = {
            key: value
            for key, value in (
                getattr(self, "_attr_extra_state_attributes", None) or {}
            ).items()
            if key not in OVERRIDE_ATTRIBUTES
        }
        if self.override is not None:
            attributes.update(self.override.as_attributes())
        else:
            attributes["manual_override"] = False
        self._attr_extra_state_attributes = attributes
        if not self._unloaded and self.hass is not None:
            self.async_write_ha_state()

    @callback
    def _is_climate_action(self, data: Mapping[str, Any]) -> bool:
        return bool(
            data.get("domain") == CLIMATE_DOMAIN
            and data.get("service") in MANUAL_SERVICES
        )

    @callback
    def _climate_action_called(self, event: Event[Any]) -> None:
        """Treat a climate action Adaptive Areas did not send as a manual choice."""
        if is_own_climate_context(self.hass, event.context.id):
            return
        if not action_targets(
            self.hass, event.data.get("service_data") or {}, self.climate_entity_id
        ):
            return
        known = self.override is not None and self.override.source == SOURCE_EXTERNAL
        self._start_override(SOURCE_EXTERNAL)
        if not known:
            self._trace(
                "manual_override_started",
                "executed",
                ["external_change"],
                trigger="external_change",
            )

    def _sharing_controllers(self) -> list[ClimateControlSwitch]:
        """Return every loaded controller of this thermostat, this one first."""
        others = [
            controller
            for area in iter_runtime_areas(self.hass)
            if (controller := getattr(area, "climate_control_switch", None)) is not None
            and controller is not self
            and controller.climate_entity_id == self.climate_entity_id
        ]
        return [self, *others]

    def _checked_profile(
        self, state_name: str
    ) -> tuple[ClimateProfile, dict[str, Any], State]:
        """Return what a manual command would send, or refuse it."""
        profile = self.profiles().get(state_name)
        wanted = (
            wanted_settings(profile, self.hass.config.units.temperature_unit)
            if profile
            else {}
        )
        if profile is None or not wanted:
            raise _refused("climate_profile_not_configured")
        state = self.hass.states.get(self.climate_entity_id)
        if state is None or not is_available(state):
            self._trace_manual("skipped", ["entity_unavailable"])
            raise _refused("climate_entity_unavailable")
        if unsupported_settings(wanted, state):
            self._trace_manual("skipped", ["unsupported_setting"])
            raise _refused("climate_profile_unsupported")
        return profile, wanted, state

    def _trace_manual(
        self, outcome: str, reason_codes: list[str], exception_class: str | None = None
    ) -> None:
        self._trace(
            "manual_profile",
            outcome,
            reason_codes,
            trigger="manual_command",
            exception_class=exception_class,
        )

    async def async_apply_manual_profile(
        self, state_name: str, context: Context
    ) -> dict[str, Any]:
        """Send one configured profile by hand and hold it as manual override.

        The override starts before the first command, so no automatic command can
        interleave. It is taken back only when nothing was certainly carried out.
        """
        self._checked_profile(state_name)
        overtakes = self._command_lock.locked()
        own_climate_context(self.hass, context)
        controllers = self._sharing_controllers()
        previous = [(item.override, item.handled_identity) for item in controllers]
        for item in controllers:
            item._start_override(
                SOURCE_CONTROL_CENTER, state_name if item is self else None
            )
        sequences = [item._sequence for item in controllers]
        sequence = self._sequence
        self._trace_manual("executed", ["manual_requested"])

        def _take_back() -> None:
            """Restore what was valid before; a newer decision stays."""
            for item, (override, identity), number in zip(
                controllers, previous, sequences
            ):
                if item._unloaded or item._sequence != number:
                    continue
                item.override = override
                # An overtaken sequence may have stopped halfway.
                item.handled_identity = None if overtakes else identity
                item._write_override()
                item.hass.async_create_task(item._evaluate("area_state_changed"))

        def _current() -> bool:
            return sequence == self._sequence and not self._unloaded

        async with self._command_lock:
            if not _current():
                return {"outcome": "superseded"}
            try:
                _, wanted, state = self._checked_profile(state_name)
            except ServiceValidationError:
                _take_back()
                raise
            sent = await self._send_settings(
                wanted,
                state,
                resend=overtakes,
                still_wanted=_current,
                context=context,
            )

        if sent.problem is None:
            outcome = "executed" if sent.done else "unchanged"
            self._set_result(state_name, outcome, None, sent.done)
            self._trace_manual(
                "executed" if sent.done else "skipped",
                ["command_sent" if sent.done else "climate_already_set"],
            )
            return {"outcome": outcome}
        if sent.problem == "superseded":
            self._set_result(state_name, "partial", "superseded", sent.done)
            self._trace_manual("skipped", ["superseded", "action_partial"])
            return {"outcome": "superseded"}

        error = type(sent.error).__name__ if sent.error else None
        # A timeout does not say whether the device carried the command out.
        unconfirmed = isinstance(sent.error, TimeoutError)
        reason = "action_failed" if sent.problem == "service_failed" else sent.problem
        self._set_result(
            state_name,
            "partial" if sent.done or unconfirmed else "failed",
            sent.problem,
            sent.done,
            sent.failed,
        )
        if not sent.done and not unconfirmed:
            self._trace_manual("failed", [reason], error)
            _take_back()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="climate_command_failed"
            ) from sent.error
        self._trace_manual(
            "failed",
            [reason, "action_partial" if sent.done else "command_unconfirmed"],
            error,
        )
        return {"outcome": "partial"}

    async def async_end_manual_override(self) -> bool:
        """End the override by hand; the automation takes over at once."""
        if self.override is None:
            return False
        self._end_override("override_released", "override_ended")
        await self._evaluate("override_ended")
        return True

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
