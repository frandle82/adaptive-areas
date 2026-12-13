"""One decision per Area for its switch groups.

The groups of an Area do not act for themselves. On an Area state change the controller
collects what every group asks for, derives one target state per physical switch and
only then sends commands. What the devices currently report never decides which action
is due; it only spares commands a switch does not need.

Order between the groups for one switch:

1. A manual choice holds the switch until the Area is clear.
2. The main action of a group whose states apply beats any opposite action.
3. Among opposite actions, switching off wins.

A command to a group entity that this controller did not send itself is a manual
choice, told apart by its Context. It holds the group's switches, also behind nested
groups and for other groups that share them.

A manual command goes to each member on its own, so its outcome is known per switch.
While it runs, all of them are held. Afterwards a switch is released again if its call
failed and nothing shows that it switched; a failed call of a nested group stays held,
because what it reached cannot be told. Holds from earlier commands are never touched.

Two main actions that contradict each other have equal rank: no group wins and no
opposite action overrides them. The switch gets no command and the conflict is traced,
until a later event finds at most one of them valid.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection
from dataclasses import dataclass
from itertools import chain, count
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
from homeassistant.core import (
    CALLBACK_TYPE,
    Context,
    Event,
    EventStateChangedData,
    callback,
)
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import (
    EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED,
    SWITCH_GROUP_ACTION_TURN_ON,
    AreaStates,
    SwitchGroupCategory,
)
from custom_components.adaptive_areas.helpers.switch_reach import switch_reach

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


@dataclass(slots=True)
class _Command:
    """A command on its way: what it wrote, so that a failure can be taken back."""

    number: int
    state: str
    switches: list[str]
    # Switch -> (the unconfirmed entry this command wrote, what it replaced).
    written: dict[str, tuple[tuple[str, float], tuple[str, float] | None]]


@dataclass(frozen=True, slots=True)
class _Request:
    """What one group asks for in this decision."""

    group: AreaSwitchGroup
    state: str


class SwitchGroupController:
    """Decide and send the switch group commands of one Area."""

    def __init__(self, area: AdaptiveArea) -> None:
        """Start without groups; each one attaches when it is added."""
        self.area = area
        self._groups: list[AreaSwitchGroup] = []
        self._unsubscribe: CALLBACK_TYPE | None = None
        # Commands not answered yet: switch -> {command number: state}, oldest first.
        self._in_flight: dict[str, dict[int, str]] = {}
        # Commanded states a switch has not reported yet: switch -> (state, until).
        self._unconfirmed: dict[str, tuple[str, float]] = {}
        self._numbers = count()
        # Contexts of the commands this controller is sending right now.
        self._own_contexts: set[str] = set()
        # Manual holds besides paused groups: running commands, and the switches of
        # partly carried out ones. Both end with the Area becoming clear.
        self._claims: dict[int, frozenset[str]] = {}
        self._manual: set[str] = set()
        self._releases = 0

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
            if self._unconfirmed.pop(entity_id, None) is not None:
                # After the groups have seen this report.
                self.hass.loop.call_soon(self._settle_groups)

    @callback
    def _settle_groups(self) -> None:
        for group in self._groups:
            if not any(self._pending(e) for e in group.members):
                group.expect_any(0.0)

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
        if AreaStates.CLEAR in states_tuple[0]:
            self.release_manual()
        self._decide(states_tuple[0])
        self.publish()

    @callback
    def _decide(self, new_states: Collection[str]) -> None:
        if not self._groups[0].is_control_enabled():
            # A manual choice ends with the Area becoming clear, automation or not.
            if AreaStates.CLEAR in new_states:
                for group in self._groups:
                    group.reset_control()
            for _group in self._groups:
                self._trace("no_action", "skipped", "control_disabled")
            return
        categories = self._categories()
        if AreaStates.CLEAR in new_states:
            requests = self._clear_requests()
        elif self.area.is_occupied():
            requests = self._occupied_requests(categories, new_states)
        else:
            return
        targets = self._resolve(requests)
        self._send(self._needed(targets), requests)

    def _categories(self) -> list[AreaSwitchGroup]:
        return [g for g in self._groups if g.category != SwitchGroupCategory.ALL]

    def _held(self) -> frozenset[str]:
        """Switches a manual choice holds, those behind nested groups included."""
        paused = (
            entity_id
            for group in self._categories()
            if not group.controlling
            for entity_id in group.members
        )
        return switch_reach(
            self.hass, {*paused, *self._manual, *chain(*self._claims.values())}
        )[0]

    @callback
    def release_manual(self) -> None:
        """End the holds that no group pause carries."""
        self._manual.clear()
        self._claims.clear()
        self._releases += 1

    def _is_held(self, entity_id: str, held: frozenset[str]) -> bool:
        return bool(switch_reach(self.hass, [entity_id])[0] & held)

    def _mains(self, entity_id: str) -> set[str]:
        """States the currently valid main actions ask of a switch."""
        return {
            group.main_state
            for group in self._categories()
            if entity_id in group.members and group.controlling and group.states_apply()
        }

    @callback
    def publish(self) -> None:
        """Let every group show what is held or contradictory among its members."""
        if not self._groups:
            return
        held = self._held()
        enabled = self._groups[0].is_control_enabled()
        for group in self._groups:
            group.show(
                [e for e in group.members if self._is_held(e, held)],
                [e for e in group.members if enabled and len(self._mains(e)) > 1],
            )

    async def async_group_command(
        self,
        group: AreaSwitchGroup,
        state: str,
        context: Context | None,
        forward: Callable[[], Awaitable[None]],
    ) -> None:
        """Carry out a command to a group entity; a foreign one is a manual choice."""
        if context is not None and context.id in self._own_contexts:
            await forward()
            return
        members = list(dict.fromkeys(group.members))
        before = {entity_id: self._reported(entity_id) for entity_id in members}
        occupied = self.area.is_occupied()
        releases = self._releases
        command = self._register(state, members)
        if occupied:
            self._claims[command.number] = frozenset(members)
            self.publish()
        errors: list[Exception] = []
        untouched: list[str] = []
        try:
            results = await asyncio.gather(
                *(
                    self._async_call_member(state, entity_id, context)
                    for entity_id in members
                ),
                return_exceptions=True,
            )
            for entity_id, result in zip(members, results, strict=True):
                if isinstance(result, Exception):
                    errors.append(result)
                    if not self._may_have_switched(entity_id, state, before[entity_id]):
                        untouched.append(entity_id)
                elif result is not None:
                    raise result
        finally:
            # Also when cancelled: what is not known to be untouched stays held.
            affected = [e for e in members if e not in untouched]
            self._forget(command, untouched)
            self._release(command.number, members)
            self._claims.pop(command.number, None)
            # A clear Area in between ended the choice; a removed group holds nothing.
            if (
                occupied
                and releases == self._releases
                and self.area.is_occupied()
                and group in self._groups
            ):
                self._hold(group, affected)
            self.publish()
        if not errors:
            self._trace_manual(state, "executed", group)
            return
        self._trace_manual(
            state,
            "failed",
            group,
            type(errors[0]).__name__,
            "manual_command_partly_failed" if affected else "manual_command_failed",
        )
        raise errors[0]

    async def _async_call_member(
        self, state: str, entity_id: str, context: Context | None
    ) -> None:
        await self.hass.services.async_call(
            SWITCH_DOMAIN,
            _SERVICES[state],
            {ATTR_ENTITY_ID: entity_id},
            blocking=True,
            context=context or Context(),
        )

    def _reported(self, entity_id: str) -> str | None:
        state = self.hass.states.get(entity_id)
        return None if state is None else state.state

    def _may_have_switched(
        self, entity_id: str, state: str, before: str | None
    ) -> bool:
        """Whether a failed call may still have changed something."""
        reached, incomplete = switch_reach(self.hass, [entity_id])
        if incomplete or reached != {entity_id}:
            return True  # a nested group may have switched some of its members
        return before != state and self._reported(entity_id) == state

    def _hold(self, group: AreaSwitchGroup, affected: list[str]) -> None:
        """Keep the manual choice for the switches it reached."""
        if set(affected) != set(group.members):
            self._manual.update(affected)
            return
        # The combined group stands for all its members.
        if group.category == SwitchGroupCategory.ALL:
            for item in self._categories():
                item.pause_control()
        group.pause_control()

    def _trace_manual(
        self,
        state: str,
        outcome: str,
        group: AreaSwitchGroup,
        exception_class: str | None = None,
        reason: str = "manual_command",
    ) -> None:
        self.area.trace_decision(
            feature="switch_groups",
            trigger="manual",
            decision=_SERVICES[state],
            outcome=outcome,
            reason_codes=[reason],
            target_count=len(group.members),
            **({"exception_class": exception_class} if exception_class else {}),
        )

    def _forget(self, command: _Command, failed: list[str]) -> None:
        """Stop waiting for the reports of switches a command did not reach.

        Only what this command wrote is taken back: an earlier unreported command
        counts again, a later one stays as it is.
        """
        if not failed:
            return
        until = self.hass.loop.time() + REPORT_TIMEOUT
        for entity_id in failed:
            pending = self._in_flight.get(entity_id, {})
            pending.pop(command.number, None)
            written = command.written.get(entity_id)
            if written and self._unconfirmed.get(entity_id) == written[0]:
                if written[1] is None:
                    del self._unconfirmed[entity_id]
                else:
                    self._unconfirmed[entity_id] = written[1]
            if pending:
                self._unconfirmed[entity_id] = (list(pending.values())[-1], until)
        succeeded = set(command.switches) - set(failed)
        for group in self._groups:
            members = set(group.members)
            if not members & succeeded and not any(
                self._in_flight.get(e) for e in members - set(failed)
            ):
                group.forget_expected(command.number)
        self._settle_groups()

    def _release(self, number: int, switches: list[str]) -> None:
        for entity_id in switches:
            pending = self._in_flight.get(entity_id)
            if pending is not None:
                pending.pop(number, None)
                if not pending:
                    del self._in_flight[entity_id]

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
            requests.append(_Request(group, group.opposite_state))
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
                requests.append(_Request(group, group.main_state))
            else:
                self._trace(
                    "no_action",
                    "considered",
                    "activation_state_not_matched",
                    group.members,
                )
                if group.inverse_action:
                    requests.append(_Request(group, group.opposite_state))
                else:
                    self._trace(
                        "no_action",
                        "skipped",
                        "inverse_action_disabled",
                        group.members,
                    )
        return requests

    def _resolve(self, requests: list[_Request]) -> dict[str, str]:
        """Derive one target per switch; a switch without a target is left alone."""
        held = self._held()
        targets: dict[str, str] = {}
        dropped: dict[str, list[str]] = {}
        for entity_id in dict.fromkeys(
            entity_id for request in requests for entity_id in request.group.members
        ):
            asked = [r for r in requests if entity_id in r.group.members]
            if self._is_held(entity_id, held):
                dropped.setdefault("manual_override_active", []).append(entity_id)
                continue
            mains = self._mains(entity_id)
            if len(mains) > 1:
                dropped.setdefault("conflicting_group_actions", []).append(entity_id)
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
        return targets

    def _effective(self, entity_id: str) -> str | None:
        """Return the state a switch is heading for, else the reported one."""
        if commands := self._in_flight.get(entity_id):
            return list(commands.values())[-1]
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
        command = self._register(state, switches)

        async def _run() -> None:
            try:
                await self._async_call(target, command)
            except Exception as err:  # noqa: BLE001 - traced, not retried
                _LOGGER.warning(
                    "%s: switch group %s failed: %s", self.area.name, state, err
                )

        self.hass.async_create_task(_run())

    def _register(self, state: str, switches: list[str]) -> _Command:
        """Remember a command before it is sent: reports may arrive during the call."""
        command = _Command(next(self._numbers), state, switches, {})
        before = {group: self._group_state(group) for group in self._groups}
        until = self.hass.loop.time() + REPORT_TIMEOUT
        for entity_id in switches:
            if self._effective(entity_id) != state:
                previous = self._unconfirmed.get(entity_id)
                self._unconfirmed[entity_id] = (state, until)
                command.written[entity_id] = ((state, until), previous)
            self._in_flight.setdefault(entity_id, {})[command.number] = state
        for group, old in before.items():
            new = self._group_state(group)
            if new != old:
                group.expect(new, until, command.number)
            # Members heading different ways: the group may pass through either
            # state while their reports arrive, which says nothing about a person.
            if len({self._pending(e) for e in group.members} - {None}) > 1:
                group.expect_any(until)
        return command

    def _group_state(self, group: AreaSwitchGroup) -> str:
        """State of a group once every outstanding command has arrived."""
        on = any(self._effective(e) == STATE_ON for e in group.members)
        return STATE_ON if on else STATE_OFF

    async def _async_call(self, target: str | list[str], command: _Command) -> None:
        """Send one command of the automation."""
        service = _SERVICES[command.state]
        switches = command.switches
        context = Context()
        self._own_contexts.add(context.id)
        try:
            await self.hass.services.async_call(
                SWITCH_DOMAIN,
                service,
                {ATTR_ENTITY_ID: target},
                blocking=True,
                context=context,
            )
        except Exception as err:
            self._forget(command, switches)
            self._trace(
                service, "failed", "action_failed", switches, type(err).__name__
            )
            raise
        else:
            self._trace(service, "executed", "action_executed", switches)
        finally:
            self._own_contexts.discard(context.id)
            self._release(command.number, switches)

    async def async_call_group(self, group: AreaSwitchGroup, service: str) -> None:
        """Run one action on a group; a failure is raised to the caller."""
        state = STATE_ON if service == SWITCH_GROUP_ACTION_TURN_ON else STATE_OFF
        command = self._register(state, group.members)
        await self._async_call(group.entity_id, command)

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
