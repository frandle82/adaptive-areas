"""One decision per Area for its switch groups.

The groups of an Area do not act for themselves. On an Area state change the controller
collects what every group asks for, derives one target state per physical switch and
only then sends commands. What the devices currently report never decides which action
is due; it only spares commands a switch does not need.

Order between the groups for one switch:

1. A manual choice holds the switch until the Area is clear.
2. The main action of a group whose states apply beats any opposite action.
3. Among opposite actions, switching off wins.

Two main actions that contradict each other have no defined order. That case is left as
it was and reported.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from itertools import count
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import CALLBACK_TYPE, Event, EventStateChangedData, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import (
    EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED,
    SWITCH_GROUP_ACTION_TURN_ON,
    AreaStates,
    SwitchGroupCategory,
)

if TYPE_CHECKING:
    from custom_components.adaptive_areas.switch import AreaSwitchGroup

_LOGGER = logging.getLogger(__name__)

_SERVICES = {STATE_ON: SERVICE_TURN_ON, STATE_OFF: SERVICE_TURN_OFF}
# How long an unreported command still counts. Without a limit a device that never
# answers would be taken to be in the commanded state for good.
REPORT_TIMEOUT = 60.0
_GROUP_ORDER: dict[str, int] = {
    SwitchGroupCategory.SLEEP: 0,
    SwitchGroupCategory.TASK: 1,
}


@dataclass(frozen=True, slots=True)
class _Request:
    """What one group asks for in this decision."""

    group: AreaSwitchGroup
    main: bool  # False: the opposite action
    state: str


class SwitchGroupController:
    """Decide and send the switch group commands of one Area."""

    def __init__(self, area: AdaptiveArea) -> None:
        """Start without groups; each one attaches when it is added."""
        self.area = area
        self._groups: list[AreaSwitchGroup] = []
        self._unsubscribe: CALLBACK_TYPE | None = None
        # Commands not answered yet: switch -> (number, state).
        self._in_flight: dict[str, tuple[int, str]] = {}
        # Commanded states a switch has not reported yet: switch -> (state, until).
        self._unconfirmed: dict[str, tuple[str, float]] = {}
        self._numbers = count()

    @property
    def hass(self) -> Any:
        """Return Home Assistant."""
        return self.area.hass

    @callback
    def async_attach(self, group: AreaSwitchGroup) -> CALLBACK_TYPE:
        """Serve a group until the returned callback releases it."""
        if self._unsubscribe is None:
            self._unsubscribe = async_dispatcher_connect(
                self.hass,
                EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED,
                self._area_state_changed,
            )
        self._groups.append(group)
        self._groups.sort(key=lambda item: _GROUP_ORDER.get(item.category or "", 2))
        untrack = async_track_state_change_event(
            self.hass, group.members, self._switch_reported
        )

        @callback
        def _release() -> None:
            untrack()
            self._groups.remove(group)
            if not self._groups and self._unsubscribe is not None:
                self._unsubscribe()
                self._unsubscribe = None

        return _release

    @callback
    def _switch_reported(self, event: Event[EventStateChangedData]) -> None:
        """Forget a command once the switch reports its result."""
        entity_id = event.data["entity_id"]
        new_state = event.data["new_state"]
        if new_state is None or new_state.state in (
            self._pending(entity_id),
            STATE_UNAVAILABLE,
        ):
            self._unconfirmed.pop(entity_id, None)

    def _pending(self, entity_id: str) -> str | None:
        """Return the commanded state a switch is still expected to report."""
        state, until = self._unconfirmed.get(entity_id, (None, 0.0))
        return state if state is not None and self.hass.loop.time() < until else None

    @callback
    def _area_state_changed(
        self, area_id: str, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> None:
        if area_id == self.area.id:
            self.async_decide(states_tuple)

    @callback
    def async_decide(
        self, states_tuple: tuple[Collection[str], Collection[str]]
    ) -> None:
        """Make one decision for all groups and send what is needed."""
        if not self._groups:
            return
        if not self._groups[0].is_control_enabled():
            for _group in self._groups:
                self._trace("no_action", "skipped", "control_disabled")
            return
        new_states = states_tuple[0]
        categories = [
            group for group in self._groups if group.category != SwitchGroupCategory.ALL
        ]
        if AreaStates.CLEAR in new_states:
            requests = self._clear_requests()
        elif self.area.is_occupied():
            requests = self._occupied_requests(categories, new_states)
        else:
            return
        targets, unchanged = self._resolve(categories, requests)
        self._send(self._needed(targets), requests)
        # Contradicting main actions: each group acts on its own, as it always did.
        for request, entity_id in unchanged:
            self._send({entity_id: request.state}, [request])

    def _clear_requests(self) -> list[_Request]:
        """Every group with the opposite action asks for it; overrides end."""
        requests = []
        for group in self._groups:
            group.reset_control()
            if not group.inverse_action:
                self._trace(
                    "no_action", "skipped", "inverse_action_disabled", group.members
                )
                continue
            # The combined group has the action "on", so its opposite switches off.
            requests.append(_Request(group, False, group.opposite_state))
        return requests

    def _occupied_requests(
        self, categories: list[AreaSwitchGroup], new_states: Collection[str]
    ) -> list[_Request]:
        requests = []
        for group in categories:
            if not group.reacts_to(new_states) or not group.assigned_states:
                continue
            if not group.controlling:
                self._trace(
                    "no_action", "skipped", "manual_override_active", group.members
                )
            elif group.states_apply():
                requests.append(_Request(group, True, group.main_state))
            else:
                self._trace(
                    "no_action",
                    "considered",
                    "activation_state_not_matched",
                    group.members,
                )
                if group.inverse_action:
                    requests.append(_Request(group, False, group.opposite_state))
                else:
                    self._trace(
                        "no_action",
                        "skipped",
                        "inverse_action_disabled",
                        group.members,
                    )
        return requests

    def _resolve(
        self, categories: list[AreaSwitchGroup], requests: list[_Request]
    ) -> tuple[dict[str, str], list[tuple[_Request, str]]]:
        """Derive one target per switch; return it and the undecidable commands."""
        held = {
            entity_id
            for group in categories
            if not group.controlling
            for entity_id in group.members
        }
        targets: dict[str, str] = {}
        unchanged: list[tuple[_Request, str]] = []
        dropped: dict[str, list[str]] = {}
        for entity_id in dict.fromkeys(
            entity_id for request in requests for entity_id in request.group.members
        ):
            asked = [r for r in requests if entity_id in r.group.members]
            if entity_id in held:
                dropped.setdefault("manual_override_active", []).append(entity_id)
                continue
            mains = {
                group.main_state
                for group in categories
                if entity_id in group.members
                and group.controlling
                and group.states_apply()
            }
            if len(mains) > 1:
                dropped.setdefault("conflicting_group_actions", []).append(entity_id)
                unchanged.extend(
                    (request, entity_id)
                    for request in asked
                    if request.main
                    and request.group.is_on != (request.state == STATE_ON)
                )
                continue
            if mains:
                target = mains.pop()
                reason = "superseded_by_active_group"
            else:
                target = (
                    STATE_OFF if any(r.state == STATE_OFF for r in asked) else STATE_ON
                )
                reason = "superseded_by_switch_off"
            if any(r.state != target for r in asked):
                dropped.setdefault(reason, []).append(entity_id)
            if any(r.state == target for r in asked):
                targets[entity_id] = target
        for reason, entity_ids in dropped.items():
            self._trace("no_action", "suppressed", reason, entity_ids)
        return targets, unchanged

    def _effective(self, entity_id: str) -> str | None:
        """Return the state a switch is heading for, else the reported one."""
        if entity_id in self._in_flight:
            return self._in_flight[entity_id][1]
        if pending := self._pending(entity_id):
            return pending
        state = self.hass.states.get(entity_id)
        return None if state is None else state.state

    def _needed(self, targets: dict[str, str]) -> dict[str, str]:
        """Leave out switches that need no command or cannot take one."""
        needed: dict[str, str] = {}
        unavailable = []
        reached = []
        for entity_id, target in targets.items():
            state = self.hass.states.get(entity_id)
            if state is None or state.state == STATE_UNAVAILABLE:
                unavailable.append(entity_id)
            elif self._effective(entity_id) == target:
                reached.append(entity_id)
            else:
                needed[entity_id] = target
        for reason, entity_ids in (
            ("switch_unavailable", unavailable),
            ("already_in_target_state", reached),
        ):
            if entity_ids:
                self._trace("no_action", "skipped", reason, entity_ids)
        return needed

    def _send(self, needed: dict[str, str], requests: list[_Request]) -> None:
        """Send the commands, through a group that asked where all its members need it."""
        for state in (STATE_OFF, STATE_ON):
            wanted = [e for e, target in needed.items() if target == state]
            covered: set[str] = set()
            for group in [r.group for r in requests if r.state == state]:
                members = set(group.members)
                if members <= set(wanted) and members - covered:
                    covered |= members
                    self._schedule(state, group.entity_id, group.members)
            if rest := [e for e in wanted if e not in covered]:
                self._schedule(state, rest, rest)

    def _schedule(
        self, state: str, target: str | list[str], switches: list[str]
    ) -> None:
        number = self._register(state, switches)

        async def _run() -> None:
            try:
                await self._async_call(state, target, switches, number)
            except Exception as err:  # noqa: BLE001 - traced, not retried
                _LOGGER.warning(
                    "%s: switch group %s failed: %s", self.area.name, state, err
                )

        self.hass.async_create_task(_run())

    def _register(self, state: str, switches: list[str]) -> int:
        """Remember a command before it is sent: reports may arrive during the call."""
        number = next(self._numbers)
        before = {group: self._group_state(group) for group in self._groups}
        until = self.hass.loop.time() + REPORT_TIMEOUT
        for entity_id in switches:
            if self._effective(entity_id) != state:
                self._unconfirmed[entity_id] = (state, until)
            self._in_flight[entity_id] = (number, state)
        for group, old in before.items():
            new = self._group_state(group)
            if new != old:
                group.expect(new, until)
        return number

    def _group_state(self, group: AreaSwitchGroup) -> str:
        """State of a group once every outstanding command has arrived."""
        on = any(self._effective(e) == STATE_ON for e in group.members)
        return STATE_ON if on else STATE_OFF

    async def _async_call(
        self, state: str, target: str | list[str], switches: list[str], number: int
    ) -> None:
        service = _SERVICES[state]
        try:
            await self.hass.services.async_call(
                SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: target}, blocking=True
            )
        except Exception as err:
            for entity_id in switches:
                if self._in_flight.get(entity_id, (None,))[0] == number:
                    self._unconfirmed.pop(entity_id, None)
            for group in self._groups:
                group.forget_expected(state)
            self._trace(
                service, "failed", "action_failed", switches, type(err).__name__
            )
            raise
        else:
            self._trace(service, "executed", "action_executed", switches)
        finally:
            for entity_id in switches:
                if self._in_flight.get(entity_id, (None,))[0] == number:
                    del self._in_flight[entity_id]

    async def async_call_group(self, group: AreaSwitchGroup, service: str) -> None:
        """Run one action on a group; a failure is raised to the caller."""
        state = STATE_ON if service == SWITCH_GROUP_ACTION_TURN_ON else STATE_OFF
        number = self._register(state, group.members)
        await self._async_call(state, group.entity_id, group.members, number)

    def _trace(
        self,
        decision: str,
        outcome: str,
        reason: str,
        switches: list[str] | None = None,
        exception_class: str | None = None,
    ) -> None:
        self.area.trace_decision(
            feature="switch_groups",
            trigger="area_state_changed",
            decision=decision,
            outcome=outcome,
            reason_codes=[reason],
            **({} if switches is None else {"target_count": len(switches)}),
            **({"exception_class": exception_class} if exception_class else {}),
        )
