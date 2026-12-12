"""Lamps the light automation switched on, and who switched a lamp.

Volatile, in memory only. A lamp is "automatic" from an executed automatic ON that found it
off until it goes off or somebody else switches it on. Only such a lamp may be switched off
because a configuration change removed the claim on it.

Only switching on and off is somebody's choice. Brightness, colour and colour temperature
change nothing here.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ENTITY_MATCH_ALL,
    EVENT_CALL_SERVICE,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import (
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)

from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    physical_lamps,
)

# Remembered late reports that were recognized as own (several listeners ask).
_ACCEPTED_LIMIT = 256


def ends_automatic_control(
    event: Event[Any], is_own: Callable[[Event[Any]], bool]
) -> bool:
    """Whether a state change means the lamp is off or was switched on by somebody."""
    old, new = event.data.get("old_state"), event.data.get("new_state")
    if old is None or new is None or old.state == new.state:
        return False
    # Always asked: the answer also settles what is still expected from the lamp.
    own = is_own(event)
    if new.state == STATE_OFF:
        return True
    # Coming back from unavailable is no choice of anybody.
    return old.state == STATE_OFF and new.state == STATE_ON and not own


def foreign_light_call(
    hass: HomeAssistant, event: Event[Any], is_own: Callable[[Context], bool]
) -> frozenset[str] | None:
    """Return the lamps somebody else calls a light service for; None means all."""
    if event.data.get("domain") != LIGHT_DOMAIN or is_own(event.context):
        return frozenset()
    data = event.data.get("service_data") or {}
    if data.get(ATTR_ENTITY_ID) == ENTITY_MATCH_ALL:
        return None
    selected = async_extract_referenced_entity_ids(hass, TargetSelection(data))
    called = selected.referenced | selected.indirectly_referenced
    # The called entities too: a group may still be expected to report itself.
    return physical_lamps(hass, called) | frozenset(called)


class OwnReports:
    """Lamps that still have to report the result of an own call.

    A device may report long after Home Assistant dropped the context of the call. Such a
    report carries neither a user nor a parent context. It is own if it is the first change
    of the lamp after the call, in the expected direction, and nobody else called the lamp
    in between. A button at the device that is pressed in the same direction before the
    device reported cannot be told apart.
    """

    def __init__(self, hass: HomeAssistant, is_own: Callable[[Context], bool]) -> None:
        """Take the check for calls of the light automation."""
        self._hass = hass
        self._is_own = is_own
        self._expected: dict[str, str] = {}
        self._accepted: OrderedDict[tuple[str, str], None] = OrderedDict()
        self._unsubscribe: tuple[Callable[[], None], ...] = ()
        self._watched: frozenset[str] = frozenset()

    def expect(self, lamps: Iterable[str], state: str) -> None:
        """Remember the lamps a call is about to change to this state."""
        for lamp in lamps:
            if not self._hass.states.is_state(lamp, state):
                self._expected[lamp] = state
        self._watch()

    def forget(self, lamps: Iterable[str], state: str) -> None:
        """Drop the expectations of a call that was not executed."""
        for lamp in lamps:
            if self._expected.get(lamp) == state:
                del self._expected[lamp]
        self._watch()

    def clear(self) -> None:
        """Nothing is expected any more."""
        self._expected.clear()
        self._accepted.clear()
        self._watch()

    def is_own(self, event: Event[Any]) -> bool:
        """Whether a state change of a lamp is the result of an own call."""
        context = event.context
        report = (event.data["entity_id"], context.id)
        if report in self._accepted:
            return True
        old, new = event.data.get("old_state"), event.data.get("new_state")
        own = self._is_own(context)
        if old is None or new is None or old.state == new.state:
            return own
        expected = self._expected.pop(report[0], None)
        self._watch()
        if own:
            return True
        if (
            expected != new.state
            or old.state not in (STATE_ON, STATE_OFF)
            or context.user_id is not None
            or context.parent_id is not None
        ):
            return False
        self._accepted[report] = None
        while len(self._accepted) > _ACCEPTED_LIMIT:
            self._accepted.popitem(last=False)
        return True

    def _watch(self) -> None:
        """Listen only while something is expected: the lamps and calls of others."""
        lamps = frozenset(self._expected)
        if lamps == self._watched:
            return
        for remove in self._unsubscribe:
            remove()
        self._unsubscribe = ()
        self._watched = lamps
        if lamps:
            self._unsubscribe = (
                async_track_state_change_event(
                    self._hass, sorted(lamps), self._reported
                ),
                self._hass.bus.async_listen(EVENT_CALL_SERVICE, self._called),
            )

    @callback
    def _reported(self, event: Event[EventStateChangedData]) -> None:
        # Every change settles the expectation, also if no light group is interested.
        self.is_own(event)

    @callback
    def _called(self, event: Event) -> None:
        called = foreign_light_call(self._hass, event, self._is_own)
        for lamp in list(self._expected) if called is None else called:
            self._expected.pop(lamp, None)
        self._watch()


class AutomaticLamps:
    """The lamps currently under automatic control; listens only while there are any."""

    def __init__(self, hass: HomeAssistant, is_own: Callable[[Event], bool]) -> None:
        """Take the check whether a state change is the result of an own call."""
        self._hass = hass
        self._is_own = is_own
        self._unsubscribe: Callable[[], None] | None = None
        self.lamps: frozenset[str] = frozenset()

    def add(self, lamps: Iterable[str]) -> None:
        """Mark lamps the automation switches on now."""
        self._set(self.lamps | frozenset(lamps))

    def discard(self, lamps: Iterable[str]) -> None:
        """Forget lamps."""
        self._set(self.lamps - frozenset(lamps))

    def _set(self, lamps: frozenset[str]) -> None:
        if lamps == self.lamps:
            return
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        self.lamps = lamps
        if lamps:
            self._unsubscribe = async_track_state_change_event(
                self._hass, sorted(lamps), self._changed
            )

    @callback
    def _changed(self, event: Event[EventStateChangedData]) -> None:
        if ends_automatic_control(event, self._is_own):
            self.discard({event.data["entity_id"]})
