"""Main presence tracking entity for Adaptive Areas."""

from collections import Counter
from collections.abc import Callable, Collection
from typing import Any
from contextlib import suppress
from datetime import UTC, datetime, timedelta
import asyncio
import logging

from homeassistant.components.binary_sensor import BinarySensorEntity
from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.components.sun.const import STATE_ABOVE_HORIZON
from homeassistant.const import STATE_OFF, STATE_ON, STATE_OPEN, STATE_PLAYING
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import (
    HomeAssistant,
    Event,
    EventStateChangedData,
    EventStateReportedData,
    callback,
)
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import (
    async_call_later,
    async_track_state_change_event,
    async_track_state_report_event,
)

from custom_components.adaptive_areas.base.entities import BinaryAdaptiveEntity
from custom_components.adaptive_areas.base.adaptive import (
    AdaptiveArea,
    AdaptiveMetaArea,
)
from custom_components.adaptive_areas.helpers.brightness import (
    BrightnessState,
    area_brightness,
)
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.helpers.meta_summary import meta_area_summary
from custom_components.adaptive_areas.helpers.sources import (
    area_absence_measurable,
    entity_device_class,
    is_presence_source_active,
)
from custom_components.adaptive_areas.const import (
    DOMAIN,
    ATTR_ACTIVE_SENSORS,
    ATTR_ACTIVE_SOURCE_COUNT,
    ATTR_ACTIVE_SOURCES,
    ATTR_ACTIVE_STATES,
    ATTR_AREAS,
    ATTR_AVAILABLE_SOURCE_COUNT,
    ATTR_CLEAR_AT,
    ATTR_CLEAR_TIMEOUT,
    ATTR_CONFIGURED_SOURCE_COUNT,
    ATTR_LAST_ACTIVITY,
    ATTR_LAST_ACTIVE_SENSORS,
    ATTR_LAST_ACTIVE_SOURCES,
    ATTR_LAST_CLEARED,
    ATTR_LAST_REASON,
    ATTR_LAST_TRANSITION,
    ATTR_OCCUPIED_SINCE,
    ATTR_PRESENCE_SENSORS,
    ATTR_STATES,
    ATTR_TYPE,
    CONF_CLEAR_TIMEOUT,
    CONF_EXTENDED_TIME,
    CONF_EXTENDED_TIMEOUT,
    CONF_KEEP_ONLY_ENTITIES,
    CONF_PRESENCE_CONTROL_ENTITIES,
    CONF_GLOBAL_LIGHT_SENSOR,
    CONF_GLOBAL_OPTIONS,
    CONF_SECONDARY_STATES,
    CONF_SECONDARY_STATES_CALCULATION_MODE,
    CONF_SLEEP_TIMEOUT,
    CONF_TYPE,
    CONFIGURABLE_AREA_STATE_MAP,
    DEFAULT_CLEAR_TIMEOUT,
    DEFAULT_EXTENDED_TIME,
    DEFAULT_EXTENDED_TIMEOUT,
    DEFAULT_SECONDARY_STATES_CALCULATION_MODE,
    DEFAULT_SLEEP_TIMEOUT,
    EMPTY_STRING,
    EVENT_ADAPTIVE_AREAS_AREA,
    INVALID_STATES,
    ONE_MINUTE,
    PRESENCE_CONTROL_VALID_ON_STATES,
    AreaStates,
    CalculationMode,
    AdaptiveAreasEvents,
    AdaptiveAreasFeatureInfo,
    AdaptiveAreasFeatureInfoPresenceTracking,
)

_LOGGER = logging.getLogger(__name__)


# Start of running occupations while their config entry is reloaded.
_OCCUPANCY_CARRY = f"{DOMAIN}_occupancy_carry"


async def _async_drop_occupancy(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    key: tuple[str, str],
    since: datetime,
) -> None:
    """Forget the start when the reload, or the plain unload, of the entry is over."""
    async with entry.setup_lock:
        pass
    if hass.data[_OCCUPANCY_CARRY].get(key) is since:
        del hass.data[_OCCUPANCY_CARRY][key]


class AreaStateTrackerEntity(BinaryAdaptiveEntity):
    """Tracks an area's state by tracking the configured entities."""

    ignore_non_state_change: bool = True

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the area tracker."""

        BinaryAdaptiveEntity.__init__(self, area, domain=BINARY_SENSOR_DOMAIN)

        self.area: AdaptiveArea | AdaptiveMetaArea = area

        self._state: bool = False

        self._last_off_time: datetime = datetime.now(UTC) - timedelta(days=2)
        self._clear_timeout_callback: Callable[[], None] | None = None

        self._sensors: list[str] = []
        self._presence_control_entities: list[str] = self.area.config.get(
            CONF_PRESENCE_CONTROL_ENTITIES, []
        )
        self._active_sensors: list[str] = []
        self._last_active_sensors: list[str] = []
        self._occupied_since: datetime | None = None
        self._last_activity: datetime | None = None
        self._last_cleared: datetime | None = None
        self._clear_at: datetime | None = None
        # Deadline of a clear timeout that ran before a reload or restart, until the
        # timer is set up again or a source ends it.
        self._restored_clear_at: datetime | None = None
        self._last_reason: str | None = None
        self._last_transition: datetime | None = None
        self._pending_reason: str | None = None
        self._remove_update_callback: Callable[[], object] | None = None
        self._pending_activity_reason: str | None = None

        self._load_presence_sensors()

        _LOGGER.debug("%s: presence tracker initialized", self.area.name)

    def _setup_tracking_listeners(self) -> None:
        # Track presence sensor
        self.async_on_remove(
            async_track_state_change_event(
                self.hass, self._sensors, self._sensor_state_change
            )
        )

        # ``_sensors`` already contains only configured primary presence
        # sources; secondary/control entities are deliberately excluded.
        report_sensors = list(self._sensors)
        if not self.area.is_meta() and report_sensors:
            self.async_on_remove(
                async_track_state_report_event(
                    self.hass, report_sensors, self._sensor_state_report
                )
            )

        if self._presence_control_entities:
            _LOGGER.debug(
                "%s: Presence control entity tracking: %s",
                self.area.name,
                str(self._presence_control_entities),
            )
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass,
                    self._presence_control_entities,
                    self._presence_control_state_change,
                )
            )

        # Track secondary states
        secondary_state_entities: list[str] = []
        configurable_states = self._get_configured_secondary_states()

        for configurable_state in configurable_states:
            configurable_state_entity = CONFIGURABLE_AREA_STATE_MAP[configurable_state]
            tracked_entity = self.area.config.get(CONF_SECONDARY_STATES, {}).get(
                configurable_state_entity, None
            )
            if not tracked_entity:
                continue

            secondary_state_entities.append(tracked_entity)

        if secondary_state_entities:
            _LOGGER.debug(
                "%s: Secondary state tracking: %s",
                self.area.name,
                str(secondary_state_entities),
            )
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, secondary_state_entities, self._secondary_state_change
                )
            )

        brightness_source = self._brightness_source_id()
        if brightness_source and not self.area.is_meta():
            self.async_on_remove(
                async_track_state_change_event(
                    self.hass, [brightness_source], self._brightness_source_change
                )
            )

        self.async_on_remove(self._cleanup_timers)

    def _brightness_source_id(self) -> str | None:
        """Return the configured global brightness sensor (E2: no area fallback)."""
        options = self.area.hass_config.options.get(CONF_GLOBAL_OPTIONS, {})
        source = (
            options.get(CONF_GLOBAL_LIGHT_SENSOR) if isinstance(options, dict) else None
        )
        return source if isinstance(source, str) and source else None

    @callback
    def _brightness_source_change(self, _event: Event[EventStateChangedData]) -> None:
        """Recalculate the area state when the global brightness sensor changes."""
        self._schedule_update()

    @callback
    def _cleanup_timers(self) -> None:
        """Remove pending timers."""
        self._remove_clear_timeout()
        if self._remove_update_callback is not None:
            self._remove_update_callback()
            self._remove_update_callback = None

    @callback
    def _validate_state_consistency(self, now: datetime | None = None) -> None:
        """Validate area state consistency and schedule clear timeout if needed.

        Catches edge cases where:
        1. Area is stuck occupied due to a race condition or bug
        2. Sensors became unavailable during startup
        3. Any other scenario where occupied state has no timeout scheduled
        """
        if not self.area.is_occupied():
            return

        has_active_sensors = self._get_sensors_state()
        has_timeout_pending = self._is_on_clear_timeout()

        if not has_active_sensors and not has_timeout_pending:
            _LOGGER.warning(
                "%s: State inconsistency detected - occupied with no active sensors "
                "and no timeout scheduled. Scheduling clear timeout.",
                self.area.name,
            )
            self._set_clear_timeout()

    # Public methods

    def get_sensors(self) -> list[str]:
        """Return sensors used for tracking."""
        return self._sensors

    def get_metadata(self) -> dict[str, Any]:
        """Return metadata information about the area's occupancy."""
        available_source_count = sum(
            (state := self.hass.states.get(entity_id)) is not None
            and state.state not in INVALID_STATES
            for entity_id in self._sensors
        )
        return {
            ATTR_PRESENCE_SENSORS: self._sensors,
            ATTR_ACTIVE_SENSORS: self._active_sensors,
            ATTR_LAST_ACTIVE_SENSORS: self._last_active_sensors,
            ATTR_STATES: self.area.states,
            ATTR_CLEAR_TIMEOUT: self._get_clear_timeout() / ONE_MINUTE,
            ATTR_OCCUPIED_SINCE: self._as_iso(self._occupied_since),
            ATTR_LAST_ACTIVITY: self._as_iso(self._last_activity),
            ATTR_LAST_CLEARED: self._as_iso(self._last_cleared),
            ATTR_CLEAR_AT: self._as_iso(self._clear_at),
            ATTR_CONFIGURED_SOURCE_COUNT: len(self._sensors),
            ATTR_AVAILABLE_SOURCE_COUNT: available_source_count,
            ATTR_ACTIVE_SOURCE_COUNT: len(self._active_sensors),
            ATTR_ACTIVE_SOURCES: list(self._active_sensors),
            ATTR_LAST_ACTIVE_SOURCES: list(self._last_active_sensors),
            ATTR_LAST_REASON: self._last_reason,
            ATTR_LAST_TRANSITION: self._as_iso(self._last_transition),
            ATTR_ACTIVE_STATES: sorted(str(state) for state in self.area.states),
        }

    @staticmethod
    def _as_iso(value: datetime | None) -> str | None:
        """Return a stable UTC ISO-8601 value."""
        return value.isoformat() if value is not None else None

    def _reason_for_source(self, entity_id: str) -> str:
        """Return a stable reason code for a real presence source."""
        if self.area.is_meta():
            return "meta_child_occupied"
        if "ble_tracker" in entity_id:
            return "ble_presence"
        if "wasp_in_a_box" in entity_id:
            return "wasp_presence"
        if "presence_hold" in entity_id:
            return "presence_source_on"
        if entity_device_class(self.hass, entity_id) == "motion":
            return "motion_detected"
        return "presence_source_on"

    def _publish_metadata(self) -> None:
        """Publish changed explanatory metadata without recalculating state."""
        if not isinstance(self, AreaStateBinarySensor) or self.hass is None:
            return
        if self._pending_reason is not None:
            self._last_reason = self._pending_reason
            self._pending_reason = None
        self._attr_extra_state_attributes.update(self.get_metadata())
        self.async_write_ha_state()

    # Helpers

    def _get_configured_secondary_states(self) -> list[str]:
        """Return configured secondary states."""
        secondary_states = []

        for (
            configurable_state,
            configurable_state_entity,
        ) in CONFIGURABLE_AREA_STATE_MAP.items():
            # DARK/BRIGHT come from the Lux configuration (helpers/brightness.py),
            # never from a configured darkness entity (removed, stored values ignored).
            if configurable_state == AreaStates.DARK:
                continue
            secondary_state_entity = self.area.config.get(
                CONF_SECONDARY_STATES, {}
            ).get(configurable_state_entity, None)

            if not secondary_state_entity:
                continue

            secondary_states.append(configurable_state)

        return secondary_states

    # Entity loading

    def _load_presence_sensors(self) -> None:
        """Load sensors that are relevant for presence sensing."""

        self._sensors = self.area.get_presence_sensors()

    # Entity state tracking & reporting
    def _is_valid_presence_activity(self, entity_id: str, state: str) -> bool:
        """Validate source activity before updating metadata or publishing it."""
        return (
            not self.area.is_meta()
            and state not in INVALID_STATES
            and is_presence_source_active(
                self.hass, entity_id, state, area_id=self.area.id
            )
            and entity_id in self._sensors
            and self._presence_control_enabled()
        )

    @callback
    def _secondary_state_change(self, event: Event[EventStateChangedData]) -> None:
        """Handle area secondary state change event."""
        if event.data["new_state"] is None:
            return

        to_state = event.data["new_state"].state
        entity_id = event.data["entity_id"]

        _LOGGER.debug(
            "%s: Secondary state change: entity '%s' changed to %s",
            self.area.name,
            entity_id,
            to_state,
        )

        if to_state in INVALID_STATES:
            _LOGGER.debug(
                "%s: sensor '%s' has invalid state %s",
                self.area.name,
                entity_id,
                to_state,
            )
            return None

        self._pending_reason = "secondary_state_change"
        self._schedule_update()

    @callback
    def _presence_control_state_change(
        self, event: Event[EventStateChangedData]
    ) -> None:
        """Handle state changes on entities that gate normal presence sensors."""
        if event.data["new_state"] is None:
            return

        if (
            self.ignore_non_state_change
            and event.data["old_state"]
            and event.data["new_state"].state == event.data["old_state"].state
        ):
            return

        _LOGGER.debug(
            "%s: Presence control entity '%s' changed to %s",
            self.area.name,
            event.data["entity_id"],
            event.data["new_state"].state,
        )
        if event.data["new_state"].state in PRESENCE_CONTROL_VALID_ON_STATES:
            self._pending_reason = "presence_control_on"
        self._schedule_update()

    @callback
    def _sensor_state_report(self, event: Event[EventStateReportedData]) -> None:
        """Handle a source report with unchanged state and attributes."""
        if is_presence_source_active(
            self.hass,
            event.data["entity_id"],
            event.data["new_state"],
            area_id=self.area.id,
        ):
            self._sensor_state_change(event)

    @callback
    def _sensor_state_change(self, event: Event[Any]) -> None:
        """Actions when a sensor state changed or was reported unchanged.

        The data is an `EventStateChangedData` or an `EventStateReportedData` (no
        `old_state` key), which are different TypedDicts, hence `Event[Any]`.
        """
        if event.data["new_state"] is None:
            return

        to_state = event.data["new_state"].state
        entity_id = event.data["entity_id"]
        activity_reason = None
        if self._is_valid_presence_activity(entity_id, to_state):
            activity_reason = self._reason_for_source(entity_id)
            self._last_activity = datetime.now(UTC)
            self._pending_reason = activity_reason
        elif self.area.is_meta() and to_state not in INVALID_STATES:
            self._pending_reason = (
                self._reason_for_source(entity_id)
                if is_presence_source_active(
                    self.hass, entity_id, to_state, area_id=self.area.id
                )
                else "meta_child_cleared"
            )

        # An unchanged active report is real activity, but not a state transition.
        if self.ignore_non_state_change and (
            "old_state" not in event.data
            or (event.data["old_state"] and to_state == event.data["old_state"].state)
        ):
            if activity_reason is not None:
                self._schedule_update(activity_reason)
            self._publish_metadata()
            return

        _LOGGER.debug(
            "%s: sensor '%s' changed to {%s}",
            self.area.name,
            entity_id,
            to_state,
        )

        if to_state in INVALID_STATES:
            _LOGGER.debug(
                "%s: sensor '%s' has invalid state %s",
                self.area.name,
                entity_id,
                to_state,
            )
            self._schedule_update()
            return

        # A running deadline only moves when a source's activity ends. A source that
        # comes back as inactive, or only changes attributes, saw nothing end.
        # A state report has no old state.
        old_state = event.data.get("old_state")
        activity_ended = (
            old_state is not None
            and old_state.state not in INVALID_STATES
            and is_presence_source_active(
                self.hass, entity_id, old_state.state, area_id=self.area.id
            )
        )
        has_deadline = (
            self._is_on_clear_timeout() or self._restored_clear_at is not None
        )

        if (
            to_state
            and (activity_ended or not has_deadline)
            and not is_presence_source_active(
                self.hass, entity_id, to_state, area_id=self.area.id
            )
        ):
            _LOGGER.debug(
                "Setting last non-normal time %s %s",
                event.data.get("old_state"),
                event.data["new_state"],
            )
            self._last_off_time = datetime.now(UTC)  # Update last_off_time
            # Clear the timeout
            self._remove_clear_timeout()

        self._schedule_update(activity_reason)

    @callback
    def _schedule_update(self, activity_reason: str | None = None) -> None:
        """Schedule one same-loop state evaluation."""
        if activity_reason is not None:
            self._pending_activity_reason = activity_reason
        if self._remove_update_callback is not None:
            return
        # The pending evaluation belongs to this entity: removal cancels it (see
        # _cleanup_timers), so it never runs, and never starts a timer, after unload.
        task = self.hass.async_create_task(self._run_scheduled_update())
        self._remove_update_callback = task.cancel

    async def _run_scheduled_update(self) -> None:
        """Run after Home Assistant has delivered all listeners for the event."""
        await asyncio.sleep(0)
        self._remove_update_callback = None
        reason = self._pending_activity_reason
        self._pending_activity_reason = None
        self._update_state()
        if self._is_on_clear_timeout() and self._get_clear_timeout() == 0:
            self._update_state()
        if reason is not None:
            async_dispatcher_send(
                self.hass,
                AdaptiveAreasEvents.AREA_PRESENCE_ACTIVITY,
                self.area.id,
                reason,
            )

    @callback
    def _update_state(self, extra: datetime | None = None) -> None:
        """Update the area's state and report changes."""

        previous_states = set(self.area.states)
        states_tuple: tuple[Collection[str], Collection[str]] = (
            self._update_area_states()
        )
        new_states, lost_states = states_tuple
        explanation_states = states_tuple

        state_changed = any(
            state in new_states for state in [AreaStates.OCCUPIED, AreaStates.CLEAR]
        )

        _LOGGER.debug(
            "%s: States updated. New states: %s / Lost states: %s",
            self.area.name,
            str(new_states),
            str(lost_states),
        )

        if state_changed:
            # Consider all secondary states new
            states_tuple = (self.area.states.copy(), [])

        if explanation_states != (set(), set()):
            self._update_explanation(
                previous_states, set(self.area.states), explanation_states
            )
        elif self._pending_reason is not None and not (
            self._pending_reason == "meta_child_cleared" and self._is_on_clear_timeout()
        ):
            self._last_reason = self._pending_reason
            self._pending_reason = None

        self._report_state_change(states_tuple)

        # Safety check: ensure stuck states get cleared
        self._validate_state_consistency()

    def _update_explanation(
        self,
        previous_states: set[str],
        current_states: set[str],
        states_tuple: tuple[Collection[str], Collection[str]],
    ) -> None:
        """Update transition metadata and fire public semantic events."""
        now = datetime.now(UTC)
        new_states, lost_states = (set(states_tuple[0]), set(states_tuple[1]))
        was_occupied = AreaStates.OCCUPIED in previous_states
        is_occupied = AreaStates.OCCUPIED in current_states
        if is_occupied and not was_occupied:
            self._occupied_since = now
        elif was_occupied and not is_occupied:
            self._occupied_since = None
            self._last_cleared = now
            self._clear_at = None

        semantic_events: dict[str, tuple[str, str]] = {
            AreaStates.OCCUPIED: ("occupied", "presence_source_on"),
            AreaStates.CLEAR: ("cleared", "clear_timeout_expired"),
            AreaStates.DARK: ("dark_started", "secondary_state_change"),
            AreaStates.SLEEP: ("sleep_started", "secondary_state_change"),
            AreaStates.EXTENDED: ("extended_started", "extended_state_entered"),
            AreaStates.ACCENT: ("accented_started", "secondary_state_change"),
        }
        ended_events: dict[str, str] = {
            AreaStates.DARK: "dark_ended",
            AreaStates.SLEEP: "sleep_ended",
            AreaStates.EXTENDED: "extended_ended",
            AreaStates.ACCENT: "accented_ended",
        }
        reason = self._pending_reason
        if AreaStates.CLEAR in new_states and reason is None:
            reason = "clear_timeout_expired"
        if new_states or lost_states:
            self._last_transition = now
            self._last_reason = reason or "area_state_changed"
        if previous_states:
            for state in sorted(new_states):
                event_info = semantic_events.get(state)
                if event_info:
                    self._fire_area_event(
                        event_info[0],
                        previous_states,
                        current_states,
                        reason or event_info[1],
                    )
            for state in sorted(lost_states):
                if state in ended_events:
                    self._fire_area_event(
                        ended_events[state],
                        previous_states,
                        current_states,
                        reason or "secondary_state_change",
                    )
        self._pending_reason = None

    def _fire_area_event(
        self,
        event_type: str,
        previous_states: set[str],
        states: set[str],
        reason: str,
    ) -> None:
        """Fire one privacy-conscious public Area event."""
        self.hass.bus.async_fire(
            EVENT_ADAPTIVE_AREAS_AREA,
            {
                "area_id": self.area.id,
                "area_type": str(self.area.area_type),
                "event_type": event_type,
                "previous_states": sorted(str(state) for state in previous_states),
                "states": sorted(str(state) for state in states),
                "reason": reason,
            },
        )

    def _report_state_change(
        self,
        states_tuple: tuple[Collection[str], Collection[str]] = ([], []),
    ) -> None:
        """Fire an event reporting area state change."""
        new_states, lost_states = states_tuple
        _LOGGER.debug(
            "%s: Reporting state change (new states: %s/lost states: %s)",
            self.area.name,
            str(new_states),
            str(lost_states),
        )
        async_dispatcher_send(
            self.hass,
            AdaptiveAreasEvents.AREA_STATE_CHANGED,
            self.area.id,
            states_tuple,
        )

    # Area state calculations

    def _update_area_states(self) -> tuple[set[str], set[str]]:
        """Return new and lost states for this area."""

        last_state: set[str] = set(self.area.states.copy())
        current_state: set[str] = set(self._get_area_states())

        if last_state == current_state:
            return (set(), set())

        # Calculate what's new
        new_states: set[str] = current_state - last_state
        lost_states: set[str] = last_state - current_state
        _LOGGER.debug(
            "%s: Current state: %s, last state: %s -> new states %s / lost states %s",
            self.area.name,
            str(current_state),
            str(last_state),
            str(new_states),
            str(lost_states),
        )

        self.area.states = list(current_state)
        # Initial state population is not an automated decision and should leave
        # a newly loaded area's trace empty.
        if last_state:
            self._trace_state_transitions(new_states, lost_states)

        return (new_states, lost_states)

    def _trace_state_transitions(
        self, new_states: set[str], lost_states: set[str]
    ) -> None:
        """Record privacy-safe state transitions without changing state logic."""
        transitions: dict[str, tuple[str | None, str]] = {
            AreaStates.OCCUPIED: (AreaStates.CLEAR, "presence_detected"),
            AreaStates.CLEAR: (AreaStates.OCCUPIED, "presence_cleared"),
            AreaStates.EXTENDED: (AreaStates.OCCUPIED, "extended_state_entered"),
            AreaStates.DARK: (AreaStates.BRIGHT, "dark_state_active"),
            AreaStates.BRIGHT: (AreaStates.DARK, "bright_state_active"),
            AreaStates.SLEEP: (None, "sleep_state_active"),
            AreaStates.ACCENT: (None, "accent_state_active"),
        }
        for state in sorted(new_states):
            from_state, reason = transitions.get(state, (None, "area_state_changed"))
            if state in (AreaStates.OCCUPIED, AreaStates.CLEAR):
                # Trace only: reuse the source reason already computed for last_reason.
                # last_reason itself is not changed.
                reason = self._pending_reason or (
                    "presence_source_on"
                    if state == AreaStates.OCCUPIED
                    else "clear_timeout_expired"
                )
            self.area.trace_decision(
                feature="presence",
                trigger="state_recalculated",
                decision="state_transition",
                outcome="observed",
                reason_codes=[reason],
                from_state=from_state,
                to_state=state,
            )
        for state in sorted(lost_states - new_states):
            if state not in (AreaStates.EXTENDED, AreaStates.SLEEP, AreaStates.ACCENT):
                continue
            self.area.trace_decision(
                feature="presence",
                trigger="state_recalculated",
                decision="state_transition",
                outcome="observed",
                reason_codes=[f"{state}_state_inactive"],
                from_state=state,
                to_state=(
                    AreaStates.OCCUPIED if self.area.is_occupied() else AreaStates.CLEAR
                ),
            )

    def _get_area_states(self) -> list[str]:
        """Return states for the area."""
        states: list[str] = []

        # Get Main occupancy state
        current_state = self._get_occupancy_state()
        last_state = self.area.is_occupied()

        states.append(AreaStates.OCCUPIED if current_state else AreaStates.CLEAR)
        if current_state != last_state:
            self.area.last_changed = datetime.now(UTC)
            _LOGGER.debug(
                "%s: State changed to %s at %s",
                self.area.name,
                current_state,
                self.area.last_changed,
            )

        # Extended state
        seconds_since_last_change = (
            datetime.now(UTC) - self.area.last_changed
        ).total_seconds()

        extended_time = self.area.config.get(CONF_SECONDARY_STATES, {}).get(
            CONF_EXTENDED_TIME, DEFAULT_EXTENDED_TIME
        )

        if (
            AreaStates.OCCUPIED in states
            and (seconds_since_last_change / ONE_MINUTE) >= extended_time
        ):
            states.append(AreaStates.EXTENDED)

        states.extend(self._get_secondary_states())

        return states

    def _get_secondary_states(self) -> list[AreaStates]:
        """Return secondary states for an area."""

        states: list[AreaStates] = []

        configurable_states = self._get_configured_secondary_states()

        # DARK/BRIGHT: one classification from the global sensor and the light Lux
        # limits. UNKNOWN adds neither state (no default "dark").
        brightness = area_brightness(self.hass, self.area)
        if brightness.state == BrightnessState.DARK:
            states.append(AreaStates.DARK)
        elif brightness.state == BrightnessState.BRIGHT:
            states.append(AreaStates.BRIGHT)

        for configurable_state in configurable_states:
            configurable_state_entity = CONFIGURABLE_AREA_STATE_MAP[configurable_state]

            secondary_state_entity = self.area.config.get(
                CONF_SECONDARY_STATES, {}
            ).get(configurable_state_entity, None)

            if not secondary_state_entity:
                continue

            entity = self.hass.states.get(secondary_state_entity)
            if not entity:
                continue

            entity_state = entity.state.lower()
            state_to_add = None

            # The automatically generated illuminance threshold has explicit
            # light semantics: OFF means DARK and ON means BRIGHT.  Do not
            # interpret UNKNOWN/UNAVAILABLE as DARK; preserve the last valid
            # brightness state until the source becomes valid again.
            if entity_state in {
                STATE_ON,
                STATE_OPEN,
                STATE_PLAYING,
                STATE_ABOVE_HORIZON,
            }:
                state_to_add = configurable_state

            if state_to_add:
                _LOGGER.debug(
                    "%s: Secondary state: %s is at %s, adding %s",
                    self.area.name,
                    secondary_state_entity,
                    entity.state.lower(),
                    state_to_add,
                )
                states.append(AreaStates(state_to_add))

        return states

    def _get_occupancy_state(self) -> bool:
        """Return occupancy state for an area."""

        area_state = self._get_sensors_state()

        if not area_state:
            if not self.area.is_occupied():
                return False

            if self._is_on_clear_timeout():
                _LOGGER.debug("%s: Area is on timeout", self.area.name)
                if self._timeout_exceeded():
                    return False
            else:
                if self.area.is_occupied() and not area_state:
                    _LOGGER.debug(
                        "%s: Area not on timeout, setting call_later", self.area.name
                    )
                    self._set_clear_timeout()
        else:
            self._remove_clear_timeout()

        return True

    def _get_sensors_state(self) -> bool:
        """Fetch state from tracked sensors."""

        _LOGGER.debug("%s: Updating presence source states", self.area.name)

        if not self._presence_control_enabled():
            _LOGGER.debug(
                "%s: Presence control entities are inactive, ignoring presence sensors.",
                self.area.name,
            )
            if self._active_sensors:
                self._last_active_sensors = self._active_sensors
            self._active_sensors = []
            return False

        active_sensors = []
        available_sensors = self._sensors.copy()

        # Filter out keep-only sensors if the area isn't occupied
        if not self.area.is_occupied():
            keep_only_entities = self.area.config.get(CONF_KEEP_ONLY_ENTITIES, [])
            available_sensors = [
                sensor for sensor in self._sensors if sensor not in keep_only_entities
            ]

        # Loop over all entities and check their state
        for sensor in available_sensors:
            try:
                entity = self.hass.states.get(sensor)

                if not entity:
                    _LOGGER.debug(
                        "%s: Could not get sensor state: '%s' entity not found, skipping",
                        self.area.name,
                        sensor,
                    )
                    continue

                _LOGGER.debug(
                    "%s: Sensor '%s' state: %s", self.area.name, sensor, entity.state
                )

                # Skip unavailable entities
                if entity.state in INVALID_STATES:
                    _LOGGER.debug(
                        "%s: Sensor '%s' is unavailable, skipping...",
                        self.area.name,
                        sensor,
                    )
                    continue

                if is_presence_source_active(
                    self.hass, sensor, entity, area_id=self.area.id
                ):
                    _LOGGER.debug(
                        "%s: Valid presence sensor found: %s.", self.area.name, sensor
                    )
                    active_sensors.append(sensor)

            # Adding pylint exception because this is a last-resort hail-mary catch-all
            # pylint: disable-next=broad-exception-caught
            except Exception as e:
                _LOGGER.error(
                    "%s: Error getting entity state for '%s': %s",
                    self.area.name,
                    sensor,
                    str(e),
                )

        # Populate metadata
        if self._active_sensors:
            self._last_active_sensors = self._active_sensors

        self._active_sensors = active_sensors

        return len(active_sensors) > 0

    def _presence_control_enabled(self) -> bool:
        """Return True when the optional presence-control gate is open."""
        if not self._presence_control_entities:
            return True

        for entity_id in self._presence_control_entities:
            entity = self.hass.states.get(entity_id)

            if not entity:
                _LOGGER.debug(
                    "%s: Presence control entity '%s' not found, skipping",
                    self.area.name,
                    entity_id,
                )
                continue

            if entity.state in INVALID_STATES:
                _LOGGER.debug(
                    "%s: Presence control entity '%s' is unavailable, skipping",
                    self.area.name,
                    entity_id,
                )
                continue

            if entity.state in PRESENCE_CONTROL_VALID_ON_STATES:
                return True

        return False

    # Clear timeout

    def _set_clear_timeout(self) -> bool | None:
        """Set clear timeout."""
        if not self.area.is_occupied():
            return False

        timeout = self._get_clear_timeout()
        duration = timedelta(seconds=timeout)
        now = datetime.now(UTC)
        start = now
        if self._restored_clear_at is not None:
            # Only the remainder, and never more than the timeout configured now.
            start = min(now, self._restored_clear_at - duration)
            self._restored_clear_at = None
        # _timeout_exceeded counts from here. Without it, a timeout that no source
        # ending its activity started would already be over at the next evaluation.
        self._last_off_time = start
        self._clear_at = start + duration
        delay = max(0.0, (self._clear_at - now).total_seconds())

        _LOGGER.debug("%s: Scheduling clear in %s seconds", self.area.name, delay)
        self._clear_timeout_callback = async_call_later(
            self.hass, delay, self._clear_timer_fired
        )
        return None

    @callback
    def _clear_timer_fired(self, now: datetime) -> None:
        """Evaluate at the deadline; wait on if it has not been reached yet.

        The timer runs on the loop clock and may fire just before the deadline, and
        the timeout can grow while it runs (sleep). A used timer must not stay as
        the pending one.
        """
        due = self._last_off_time + timedelta(seconds=self._get_clear_timeout())
        wait = (due - datetime.now(UTC)).total_seconds()
        if wait > 0:
            self._clear_timeout_callback = async_call_later(
                self.hass, wait, self._clear_timer_fired
            )
            return
        self._update_state(now)

    def _get_clear_timeout(self) -> int:
        """Return configured clear timeout value."""
        seconds: int
        if self.area.has_state(AreaStates.SLEEP):
            seconds = (
                self.area.config.get(CONF_SECONDARY_STATES, {}).get(
                    CONF_SLEEP_TIMEOUT, DEFAULT_SLEEP_TIMEOUT
                )
                * ONE_MINUTE
            )
        elif self.area.has_state(AreaStates.EXTENDED):
            seconds = (
                self.area.config.get(CONF_SECONDARY_STATES, {}).get(
                    CONF_EXTENDED_TIMEOUT, DEFAULT_EXTENDED_TIMEOUT
                )
                * ONE_MINUTE
            )
        else:
            seconds = (
                self.area.config.get(CONF_CLEAR_TIMEOUT, DEFAULT_CLEAR_TIMEOUT)
                * ONE_MINUTE
            )
        return seconds

    def _remove_clear_timeout(self) -> None:
        self._clear_at = None
        self._restored_clear_at = None
        if not self._clear_timeout_callback:
            return

        _LOGGER.debug(
            "%s: Clearing timeout",
            self.area.name,
        )

        # pylint: disable-next=not-callable
        self._clear_timeout_callback()
        self._clear_timeout_callback = None

    def _is_on_clear_timeout(self) -> bool:
        return self._clear_timeout_callback is not None

    def _timeout_exceeded(self) -> bool:
        """Check if clear timeout is exceeded."""
        if not self.area.is_occupied():
            return False

        clear_delta = timedelta(seconds=self._get_clear_timeout())

        last_clear = self._last_off_time
        clear_time = last_clear + clear_delta
        time_now = datetime.now(UTC)

        if time_now >= clear_time:
            _LOGGER.debug("%s: Clear Timeout exceeded.", self.area.name)
            self._remove_clear_timeout()
            return True

        return False


class AreaStateBinarySensor(AreaStateTrackerEntity, BinarySensorEntity):
    """Create an area presence sensor entity that tracks the current occupied state."""

    feature_info: AdaptiveAreasFeatureInfo = AdaptiveAreasFeatureInfoPresenceTracking()

    # Init & Teardown

    def __init__(self, area: AdaptiveArea) -> None:
        """Initialize the area presence binary sensor."""

        AreaStateTrackerEntity.__init__(self, area)
        BinarySensorEntity.__init__(self)

        self._attr_device_class = BinarySensorDeviceClass.OCCUPANCY
        self._attr_extra_state_attributes = {}
        self._attr_is_on: bool | None = False

        self._attr_icon: str = self.area.icon or self.feature_info.icons.get(
            BINARY_SENSOR_DOMAIN, EMPTY_STRING
        )

    async def async_added_to_hass(self) -> None:
        """Call to add the system to hass."""
        await super().async_added_to_hass()
        await self.restore_state()
        await self._load_attributes()

        # Setup the listeners
        await self._setup_listeners()

        self._update_state(datetime.now(UTC))

        _LOGGER.debug("%s: area presence binary sensor initialized", self.area.name)

    async def restore_state(self) -> None:
        """Restore the state of the entity and area.states list.

        Extends parent to also restore area.states from saved attributes,
        fixing the bug where timers don't fire after HA restart because
        area.is_occupied() returns False when area.states is empty.
        """
        await super().restore_state()

        # Restore area.states from saved attributes
        last_state = await self.async_get_last_state()
        if last_state is not None and ATTR_STATES in last_state.attributes:
            restored_states = last_state.attributes[ATTR_STATES]
            if isinstance(restored_states, list):
                self.area.states = list(restored_states)
                _LOGGER.info(
                    "%s: Restored area.states from attributes: %s",
                    self.area.name,
                    restored_states,
                )
        if last_state is not None:
            for attribute, target in (
                (ATTR_OCCUPIED_SINCE, "_occupied_since"),
                (ATTR_LAST_ACTIVITY, "_last_activity"),
                (ATTR_LAST_CLEARED, "_last_cleared"),
                (ATTR_CLEAR_AT, "_clear_at"),
                (ATTR_LAST_TRANSITION, "_last_transition"),
            ):
                value = last_state.attributes.get(attribute)
                if isinstance(value, str):
                    with suppress(ValueError):
                        setattr(self, target, datetime.fromisoformat(value))
            self._last_reason = last_state.attributes.get(ATTR_LAST_REASON)

        deadline = self._clear_at
        if deadline is not None and deadline.tzinfo and self.area.is_occupied():
            self._restored_clear_at = deadline

        self._continue_occupancy()

    def _continue_occupancy(self) -> None:
        """Keep the start of an occupation that a reload only interrupted technically.

        The extended state counts from there. The start is handed over in memory while the
        config entry is reloaded; after an unload or a Home Assistant restart nothing is
        known about the gap, so a new occupation begins.
        """
        key = (self.area.hass_config.entry_id, self.area.id)
        carried = self.hass.data.get(_OCCUPANCY_CARRY, {}).pop(key, None)
        if carried is not None and self.area.is_occupied():
            self.area.last_changed = carried

        @callback
        def _hand_over() -> None:
            if not self.area.is_occupied():
                return
            since = self.area.last_changed
            self.hass.data.setdefault(_OCCUPANCY_CARRY, {})[key] = since
            self.hass.async_create_task(
                _async_drop_occupancy(self.hass, self.area.hass_config, key, since)
            )

        self.async_on_remove(_hand_over)

    async def _setup_listeners(self) -> None:
        # Setup state change listener
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                AdaptiveAreasEvents.AREA_STATE_CHANGED,
                self._area_state_changed,
            )
        )
        if isinstance(self.area, AdaptiveMetaArea):
            self.async_on_remove(
                async_dispatcher_connect(
                    self.hass,
                    AdaptiveAreasEvents.CLEANING_UPDATED,
                    self._cleaning_updated,
                )
            )

        self._setup_tracking_listeners()

    @callback
    def _cleaning_updated(self, area_id: str) -> None:
        """Refresh a Meta Area summary after a child tracker update."""
        if not isinstance(self.area, AdaptiveMetaArea):
            return
        if area_id not in {child.id for child in self._meta_children()}:
            return
        self._publish_metadata()

    def _meta_children(self) -> list[AdaptiveArea]:
        """Return runtime child objects for listener filtering."""
        from custom_components.adaptive_areas.helpers.area import iter_runtime_areas

        if not isinstance(self.area, AdaptiveMetaArea):
            return []
        child_slugs = set(self.area.get_child_areas())
        return [
            area for area in iter_runtime_areas(self.hass) if area.slug in child_slugs
        ]

    # Helpers

    async def _load_attributes(self) -> None:
        # Add common attributes
        defaults: dict[str, Any] = {
            ATTR_STATES: [],
            ATTR_ACTIVE_SENSORS: [],
            ATTR_LAST_ACTIVE_SENSORS: [],
            ATTR_PRESENCE_SENSORS: [],
            ATTR_TYPE: self.area.config.get(CONF_TYPE),
            ATTR_CLEAR_TIMEOUT: 0,
            ATTR_OCCUPIED_SINCE: None,
            ATTR_LAST_ACTIVITY: None,
            ATTR_LAST_CLEARED: None,
            ATTR_CLEAR_AT: None,
            ATTR_ACTIVE_SOURCE_COUNT: 0,
            ATTR_AVAILABLE_SOURCE_COUNT: 0,
            ATTR_CONFIGURED_SOURCE_COUNT: 0,
            ATTR_ACTIVE_SOURCES: [],
            ATTR_LAST_ACTIVE_SOURCES: [],
            ATTR_LAST_REASON: None,
            ATTR_LAST_TRANSITION: None,
            ATTR_ACTIVE_STATES: [],
        }
        for key, value in defaults.items():
            self._attr_extra_state_attributes.setdefault(key, value)

    # Area change handlers
    @callback
    def _area_state_changed(
        self, area_id: str, states_tuple: tuple[list[str], list[str]]
    ) -> None:
        """Handle area state change event."""

        # pylint: disable-next=unused-variable
        new_states, old_states = states_tuple

        if area_id != self.area.id:
            _LOGGER.debug(
                "%s: Area state change event not for us. Skipping. (req: %s}/self: %s)",
                self.area.name,
                area_id,
                self.area.id,
            )
            return

        _LOGGER.debug(
            "%s: Binary presence sensor detected area state change.", self.area.name
        )

        self._attr_is_on = self._detected_presence()
        self._attr_extra_state_attributes.update(self.get_metadata())
        self.async_write_ha_state()

    def _detected_presence(self) -> bool | None:
        """Return on, off, or None while no source can tell.

        Only the published state: automations of this integration follow
        `area.states`.
        """
        if self.area.is_occupied():
            return True
        return False if area_absence_measurable(self.area) else None


class MetaAreaStateBinarySensor(AreaStateBinarySensor):
    """Create an area presence sensor entity that tracks the current occupied state (Meta)."""

    area: AdaptiveMetaArea
    ignore_non_state_change: bool = False

    def __init__(self, area: AdaptiveMetaArea) -> None:
        """Initialize the area presence binary sensor."""

        AreaStateBinarySensor.__init__(self, area)

    # Without members there is nothing to derive presence from: the state is unknown
    # at once. This ranks before the restored state and the clear timeout.

    def _has_no_members(self) -> bool:
        return not self.area.get_child_areas()

    def _forget_presence(self) -> None:
        """Drop every remembered occupancy and timer of this Meta Area."""
        self._remove_clear_timeout()
        self.area.states = []
        self._active_sensors = []
        self._occupied_since = None
        self._pending_reason = None
        self._attr_is_on = None

    def _detected_presence(self) -> bool | None:
        """Return off only when every loaded member detected absence."""
        if self.area.is_occupied():
            return True
        members = [
            self.hass.states.get(entity_id)
            for entity_id in self.area.get_presence_sensors()
        ]
        if members and all(
            member is not None and member.state == STATE_OFF for member in members
        ):
            return False
        return None

    async def restore_state(self) -> None:
        """Restore the entity; a Meta Area without members restores no presence."""
        await super().restore_state()
        if self._has_no_members():
            self._forget_presence()

    @callback
    def _update_state(self, extra: datetime | None = None) -> None:
        """Update the state, or report unknown while there are no members."""
        if not self._has_no_members():
            super()._update_state(extra)
            return
        self._forget_presence()
        # No gained or lost states: neither an occupancy nor a vacancy happened.
        self._report_state_change((set(), set()))

    @callback
    def _area_state_changed(
        self, area_id: str, states_tuple: tuple[list[str], list[str]]
    ) -> None:
        """Publish unknown instead of off while there are no members."""
        if area_id != self.area.id or not self._has_no_members():
            super()._area_state_changed(area_id, states_tuple)
            return
        self._attr_is_on = None
        self._attr_extra_state_attributes.update(self.get_metadata())
        self.async_write_ha_state()

    async def _load_attributes(self) -> None:
        await super()._load_attributes()
        self._attr_extra_state_attributes.update(
            {
                ATTR_AREAS: self.area.get_child_areas(),
            }
        )

    def get_metadata(self) -> dict[str, Any]:
        """Return presence metadata plus child status and cleaning summaries."""
        return {**super().get_metadata(), **meta_area_summary(self.area)}

    def _get_secondary_states(self) -> list[AreaStates]:
        """Return secondary states for an area through calculation."""

        states: list[AreaStates] = []
        mode: CalculationMode = CalculationMode(
            self.area.config.get(CONF_SECONDARY_STATES, {}).get(
                CONF_SECONDARY_STATES_CALCULATION_MODE,
                DEFAULT_SECONDARY_STATES_CALCULATION_MODE,
            )
        )

        child_areas: list[str] = self.area.get_child_areas()
        states_list: list[AreaStates] = []
        # One state list per child that reports states; a child without states is unknown.
        child_state_lists: list[list[str]] = []

        for area_slug in child_areas:
            area_entity_id: str = resolve_generated_entity_id(
                self.hass,
                AdaptiveAreasFeatureInfoPresenceTracking,
                BINARY_SENSOR_DOMAIN,
                area_slug,
            )
            area_state = self.hass.states.get(area_entity_id)

            if not area_state:
                continue
            if ATTR_STATES not in area_state.attributes:
                continue

            states_list.extend(area_state.attributes[ATTR_STATES])
            child_state_lists.append(area_state.attributes[ATTR_STATES])

        state_counter = Counter(states_list)
        child_area_count: int = len(child_areas)

        for secondary_state in CONFIGURABLE_AREA_STATE_MAP:
            if secondary_state not in state_counter:
                continue

            amt_states = state_counter[AreaStates(secondary_state)]

            if mode == CalculationMode.ANY and amt_states > 0:
                states.append(AreaStates(secondary_state))
                continue

            if mode == CalculationMode.ALL and amt_states == child_area_count:
                states.append(AreaStates(secondary_state))
                continue

            if mode == CalculationMode.MAJORITY and amt_states >= (
                child_area_count / 2
            ):
                states.append(AreaStates(secondary_state))
                continue

        # DARK/BRIGHT follow the child Areas: DARK when any child is DARK; BRIGHT only when
        # every child reports BRIGHT. Missing or UNKNOWN children never make a Meta-Area BRIGHT.
        if any(AreaStates.DARK in child for child in child_state_lists):
            states.append(AreaStates.DARK)
        elif (
            child_area_count > 0
            and len(child_state_lists) == child_area_count
            and all(AreaStates.BRIGHT in child for child in child_state_lists)
        ):
            states.append(AreaStates.BRIGHT)

        return states
