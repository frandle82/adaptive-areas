"""Lamps the light automation switched on, and changes that make them somebody else's.

Volatile, in memory only. A lamp is "automatic" from an executed automatic ON that found it
off until it goes off, or somebody else changes or calls it. Only such a lamp may be
switched off because a configuration change removed the claim on it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ENTITY_MATCH_ALL,
    EVENT_CALL_SERVICE,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.target import (
    TargetSelection,
    async_extract_referenced_entity_ids,
)

from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    physical_lamps,
)

# A change of these attributes that no own call explains is somebody's choice.
_CHOICE_ATTRIBUTES = (
    "brightness",
    "color_temp_kelvin",
    "hs_color",
    "rgb_color",
    "rgbw_color",
    "rgbww_color",
    "xy_color",
    "effect",
)


def ends_automatic_control(event: Event, is_own: Callable[[Context], bool]) -> bool:
    """Whether a state change means the lamp is off or was changed by somebody else."""
    old, new = event.data.get("old_state"), event.data.get("new_state")
    if old is None or new is None:
        return False
    if new.state == STATE_OFF:
        return True
    if old.state != STATE_ON or new.state != STATE_ON:
        # Going to or coming back from unavailable is no choice of anybody.
        return False
    return not is_own(event.context) and any(
        old.attributes.get(name) != new.attributes.get(name)
        for name in _CHOICE_ATTRIBUTES
    )


def foreign_light_call(
    hass: HomeAssistant, event: Event, is_own: Callable[[Context], bool]
) -> frozenset[str] | None:
    """Return the lamps somebody else calls a light service for; None means all.

    Seen even when nothing changes, for example "on" for a lamp that is already on.
    """
    if event.data.get("domain") != LIGHT_DOMAIN or is_own(event.context):
        return frozenset()
    data = event.data.get("service_data") or {}
    if data.get(ATTR_ENTITY_ID) == ENTITY_MATCH_ALL:
        return None
    selected = async_extract_referenced_entity_ids(hass, TargetSelection(data))
    return physical_lamps(hass, selected.referenced | selected.indirectly_referenced)


class AutomaticLamps:
    """The lamps currently under automatic control; listens only while there are any."""

    def __init__(self, hass: HomeAssistant, is_own: Callable[[Context], bool]) -> None:
        """Take the check for calls of the light automation."""
        self._hass = hass
        self._is_own = is_own
        self._unsubscribe: tuple[Callable[[], None], ...] = ()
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
        for remove in self._unsubscribe:
            remove()
        self._unsubscribe = ()
        self.lamps = lamps
        if lamps:
            self._unsubscribe = (
                async_track_state_change_event(
                    self._hass, sorted(lamps), self._changed
                ),
                self._hass.bus.async_listen(EVENT_CALL_SERVICE, self._called),
            )

    @callback
    def _changed(self, event: Event) -> None:
        if ends_automatic_control(event, self._is_own):
            self.discard({event.data["entity_id"]})

    @callback
    def _called(self, event: Event) -> None:
        called = foreign_light_call(self._hass, event, self._is_own)
        self.discard(self.lamps if called is None else called)
