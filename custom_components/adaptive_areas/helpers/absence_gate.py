"""Hold back an absence action while no source measures it, and make it up once.

A clear timeout that ran out while every measuring presence source is lost is not a
departure (decision "Unknown presence is not absence"). The consumers that act on
`clear` (fans, media players) ask this gate first: it removes such a CLEAR, remembers
that one was held back, and gives it back once when absence is measured again and the
Area was not occupied in between. The memory lives in the consumer and is gone with a
reload; nothing is stored.
"""

from __future__ import annotations

from collections.abc import Collection

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import AreaStates
from custom_components.adaptive_areas.helpers.sources import area_absence_unconfirmed


class AbsenceGate:
    """Filter the CLEAR of one consumer of one Area."""

    def __init__(self, area: AdaptiveArea, feature: str) -> None:
        """Create a gate that traces its decisions under the given feature."""
        self.area = area
        self.feature = feature
        self._pending = False

    @property
    def pending(self) -> bool:
        """Whether a CLEAR was held back and not yet made up or dropped."""
        return self._pending

    def reset(self) -> None:
        """Forget a held-back CLEAR (the consumer was switched off)."""
        self._pending = False

    def confirmed(
        self, new_states: Collection[str], trigger: str = "area_state_changed"
    ) -> Collection[str]:
        """Pass a CLEAR on only when the absence is measured; make it up later, once."""
        if AreaStates.CLEAR in new_states:
            if not area_absence_unconfirmed(self.area):
                self._pending = False
                return new_states
            self._pending = True
            self._trace(trigger, "skipped", "presence_unknown")
            return [state for state in new_states if state != AreaStates.CLEAR]
        if self._pending:
            if self.area.is_occupied():
                self._pending = False
            elif not area_absence_unconfirmed(self.area):
                self._pending = False
                self._trace(trigger, "considered", "absence_confirmed")
                return [*new_states, AreaStates.CLEAR]
        return new_states

    def _trace(self, trigger: str, outcome: str, reason: str) -> None:
        self.area.trace_decision(
            feature=self.feature,
            trigger=trigger,
            decision="no_action",
            outcome=outcome,
            reason_codes=[reason],
        )
