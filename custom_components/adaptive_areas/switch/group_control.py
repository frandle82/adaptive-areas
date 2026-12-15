"""One decision per physical switch for the switch groups of every Area.

The groups of an Area do not act for themselves. On an Area state change the controller
of that Area collects what its groups ask for. The coordinator of the config entry
gathers the requests of every Area that changed in the same loop turn, derives one
target state per physical switch and only then sends commands. What the devices
currently report never decides which action is due; it only spares commands a switch
does not need.

Order between the groups for one switch, across all Areas:

1. A manual choice holds the switch until the Area that made it is clear.
2. The main action of a group whose states apply beats any opposite action.
3. Among opposite actions, switching off wins.

A command to a group entity that this controller did not send itself is a manual
choice, told apart by its Context. It holds the group's switches, also behind nested
groups and for other groups that share them.

A manual command goes to each member on its own, so its outcome is known per switch.
While it runs, all of them are held. Afterwards a switch is released again if its call
failed and nothing shows that it switched; a failed call of a nested group stays held,
because what it reached cannot be told. Holds from earlier commands are never touched.

Two main actions that contradict each other have equal rank, also when they belong to
different Areas: no group wins and no opposite action overrides them. The switch gets
no command and the conflict is traced. The suppressed main actions are remembered; when
a later decision finds at most one of them valid, the remaining one is carried out and
the resolution is traced. A command that was already sent is never taken back.

Commands, their expected reports and their Contexts are tracked once for the whole
entry, so a command of one Area is no manual choice in another Area that shares the
switch. A manual choice holds the switch in every Area until the Area that made it is
clear. The coordinator lives in the runtime data of the config entry and is released
with the last group.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass
from itertools import chain, count
import logging
from typing import TYPE_CHECKING, Any

from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntryState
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
    CoreState,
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
from custom_components.adaptive_areas.helpers.sources import area_absence_unconfirmed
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


@dataclass(slots=True)
class _Resolution:
    """What the joint decision of one batch came to."""

    targets: dict[str, str]
    # Area controller -> reason -> switches whose request was not carried out.
    dropped: dict[SwitchGroupController, dict[str, list[str]]]
    # Switches whose main actions contradict each other -> the requests behind it.
    conflicts: dict[str, list[_Request]]
    # Switches that were decided without a conflict.
    settled: set[str]


class SwitchGroupCoordinator:
    """The one place that decides for every physical switch of a config entry.

    The controllers collect what the groups of their Area ask for; the coordinator turns
    the requests of all Areas that changed in the same loop turn into one target per
    switch and hands the commands back to the controllers that send them. Commands in
    flight, unconfirmed commands, expected reports and the Contexts of own commands are
    kept here once, so every Area sees the commands of every other Area as what they
    are.
    """

    def __init__(self, hass: Any) -> None:
        """Start without controllers."""
        self.hass = hass
        # Commands not answered yet: switch -> {command number: state}, oldest first.
        self.in_flight: dict[str, dict[int, str]] = {}
        # Commanded states a switch has not reported yet: switch -> (state, until).
        self.unconfirmed: dict[str, tuple[str, float]] = {}
        self.numbers = count()
        # Contexts of the commands being sent right now; each one leaves when its call ends.
        self.own_contexts: set[str] = set()
        self._controllers: list[SwitchGroupController] = []
        self._queue: list[tuple[SwitchGroupController, tuple[Any, Any]]] = []
        self._handle: asyncio.Handle | None = None
        # Main actions suppressed by a conflict, per switch: (controller, group).
        self._withheld: dict[
            str, list[tuple[SwitchGroupController, AreaSwitchGroup]]
        ] = {}

    # Membership ---------------------------------------------------------------------

    @callback
    def attach(self, controller: SwitchGroupController) -> None:
        """Take part in the decisions."""
        if controller not in self._controllers:
            self._controllers.append(controller)

    @callback
    def detach(self, controller: SwitchGroupController) -> None:
        """Leave: nothing queued or withheld for this controller is carried out."""
        if controller in self._controllers:
            self._controllers.remove(controller)
        self._queue = [item for item in self._queue if item[0] is not controller]
        for switch in list(self._withheld):
            kept = [
                item for item in self._withheld[switch] if item[0] is not controller
            ]
            if kept:
                self._withheld[switch] = kept
            else:
                del self._withheld[switch]
        if not self._controllers:
            self._queue.clear()
            self._withheld.clear()
            if self._handle is not None:
                self._handle.cancel()
                self._handle = None
        else:
            # The conflict this controller was part of may be over.
            self._schedule_flush()

    def controllers(self) -> list[SwitchGroupController]:
        """Return the controllers in a fixed order, independent of when they attached."""
        return sorted(self._controllers, key=lambda item: str(item.area.id))

    def groups(self) -> list[AreaSwitchGroup]:
        """Return every attached group of every Area."""
        return [group for item in self.controllers() for group in item.groups]

    # Commands and reports -----------------------------------------------------------

    def pending(self, entity_id: str) -> str | None:
        """Return the commanded state a switch is still expected to report."""
        state, until = self.unconfirmed.get(entity_id, (None, 0.0))
        return state if state is not None and self.hass.loop.time() < until else None

    @callback
    def settle_groups(self) -> None:
        """Stop accepting every change for groups whose switches have all reported."""
        for group in self.groups():
            if not any(self.pending(e) for e in group.members):
                group.expect_any(0.0)

    # Holds and standing requests ----------------------------------------------------

    def held(self) -> frozenset[str]:
        """Return the switches any Area's manual choice holds, nested groups included."""
        held: set[str] = set()
        for controller in self.controllers():
            held |= controller.held()
        return frozenset(held)

    def is_held(self, entity_id: str, held: frozenset[str]) -> bool:
        """Whether a manual choice holds this switch or anything behind it."""
        return bool(switch_reach(self.hass, [entity_id])[0] & held)

    def mains(
        self, entity_id: str, askers: Collection[SwitchGroupController] = ()
    ) -> tuple[set[str], set[str]]:
        """Return the states the valid main actions of all Areas ask of a switch.

        The first set comes from groups that reach the switch. The second only exists
        for a switch whose own members cannot be told (a group that lists none): the
        main actions of the other Areas might reach it, so they count too.
        """
        reached, incomplete = switch_reach(self.hass, [entity_id])
        reached = reached | {entity_id}
        known: set[str] = set()
        unknown: set[str] = set()
        for controller in self.controllers():
            if not controller.control_enabled():
                continue
            for group in controller.categories():
                if not (group.controlling and group.states_apply()):
                    continue
                covered = switch_reach(self.hass, group.members)[0] | set(group.members)
                if reached & covered:
                    known.add(group.main_state)
                elif incomplete and controller not in askers:
                    unknown.add(group.main_state)
        return known, unknown

    @callback
    def publish_all(self) -> None:
        """Let every group show what is held or contradictory among its members."""
        held = self.held()
        for controller in self.controllers():
            if not controller.groups:
                continue
            enabled = controller.control_enabled()
            for group in controller.groups:
                group.show(
                    [e for e in group.members if self.is_held(e, held)],
                    [
                        e
                        for e in group.members
                        if enabled and len(self.mains(e, (controller,))[0]) > 1
                    ],
                )

    # Decisions ----------------------------------------------------------------------

    @callback
    def schedule(
        self, controller: SwitchGroupController, states_tuple: tuple[Any, Any]
    ) -> None:
        """Queue an Area state change; every Area that changes in this loop turn is judged together."""
        if controller not in self._controllers:
            return
        self._queue.append((controller, states_tuple))
        self._schedule_flush()

    def _schedule_flush(self) -> None:
        if self._handle is None:
            self._handle = self.hass.loop.call_soon(self._flush)

    @callback
    def _flush(self) -> None:
        """Judge the queued Area changes together."""
        self._handle = None
        if any(
            controller.area.hass_config.state is ConfigEntryState.UNLOAD_IN_PROGRESS
            for controller in self._controllers
        ):
            # An entry that is going away sends nothing any more.
            self._queue.clear()
            return
        first: dict[SwitchGroupController, tuple[Any, Any]] = {}
        later: list[tuple[SwitchGroupController, tuple[Any, Any]]] = []
        for controller, states_tuple in self._queue:
            if controller not in self._controllers or not controller.groups:
                continue
            if controller in first:
                later.append((controller, states_tuple))  # its next turn
            else:
                first[controller] = states_tuple
        self._queue = later
        requests: list[_Request] = []
        for controller in self.controllers():
            if controller not in first:
                continue
            new_states = controller.confirmed(first[controller][0])
            if AreaStates.CLEAR in new_states:
                controller.release_manual()
            requests.extend(controller.collect(new_states))
        # Start-up: no automatic command, and its events are not replayed. The next regular
        # state change decides.
        if self.hass.state is CoreState.running:
            self._decide(requests)
            self._retry({e for r in requests for e in r.group.members})
        self.publish_all()
        if self._queue:
            self._schedule_flush()

    def _resolve(self, requests: list[_Request]) -> _Resolution:
        """Derive one target per switch from the requests of every Area."""
        held = self.held()
        result = _Resolution({}, {}, {}, set())
        by_switch: dict[str, list[_Request]] = {}
        for request in requests:
            for entity_id in dict.fromkeys(request.group.members):
                by_switch.setdefault(entity_id, []).append(request)
        for entity_id, asked in by_switch.items():
            askers = {r.group.area_controller for r in asked}

            def drop(reason: str, only: Iterable[_Request] = asked) -> None:
                for request in only:
                    reasons = result.dropped.setdefault(
                        request.group.area_controller, {}
                    )
                    switches = reasons.setdefault(reason, [])
                    if entity_id not in switches:
                        switches.append(entity_id)

            if self.is_held(entity_id, held):
                drop("manual_override_active")
                continue
            known, unknown = self.mains(entity_id, askers)
            mains = known | unknown
            if len(mains) > 1:
                drop(
                    "conflicting_group_actions"
                    if len(known) > 1
                    else "switch_membership_unknown"
                )
                result.conflicts[entity_id] = asked
                continue
            result.settled.add(entity_id)
            if mains:
                target = next(iter(mains))
                reason = "superseded_by_active_group"
            else:
                target = (
                    STATE_OFF if any(r.state == STATE_OFF for r in asked) else STATE_ON
                )
                reason = "superseded_by_switch_off"
            drop(reason, [r for r in asked if r.state != target])
            if any(r.state == target for r in asked):
                result.targets[entity_id] = target
        return result

    def _decide(self, requests: list[_Request], *, resolved: bool = False) -> None:
        """Decide for all requests at once and let the controllers send."""
        if not requests:
            return
        result = self._resolve(requests)
        for entity_id in result.settled:
            self._withheld.pop(entity_id, None)
        for entity_id, asked in result.conflicts.items():
            self._withheld[entity_id] = [
                (r.group.area_controller, r.group)
                for r in asked
                if r.state == r.group.main_state
            ]
        for controller in self.controllers():
            if resolved:
                break  # a retry reports only what it carries out
            for reason, switches in result.dropped.get(controller, {}).items():
                controller.trace("no_action", "suppressed", reason, switches)
        # Every switch is commanded once: by the first Area (in a fixed order) that asked
        # for the state it is going to.
        owners: dict[str, SwitchGroupController] = {}
        for controller in self.controllers():
            for request in requests:
                if request.group.area_controller is not controller:
                    continue
                for entity_id in request.group.members:
                    if result.targets.get(entity_id) == request.state:
                        owners.setdefault(entity_id, controller)
        for controller in self.controllers():
            own = {e: result.targets[e] for e, o in owners.items() if o is controller}
            if not own:
                continue
            if resolved:
                controller.trace(
                    "no_action", "considered", "conflict_resolved", list(own)
                )
            controller.send(
                controller.needed(own),
                [r for r in requests if r.group.area_controller is controller],
            )

    def _retry(self, handled: set[str]) -> None:
        """Carry out main actions that a conflict held back and that are valid alone now."""
        requests: list[_Request] = []
        for entity_id in list(self._withheld):
            if entity_id in handled:
                continue
            valid = [
                (controller, group)
                for controller, group in self._withheld[entity_id]
                if controller in self._controllers
                and group in controller.groups
                and controller.control_enabled()
                and group.controlling
                and group.states_apply()
            ]
            if not valid:
                del self._withheld[entity_id]
                continue
            self._withheld[entity_id] = valid
            requests.extend(_Request(group, group.main_state) for _c, group in valid)
        if requests:
            self._decide(requests, resolved=True)


def coordinator_of(area: AdaptiveArea) -> SwitchGroupCoordinator:
    """Return the coordinator of the entry the Area belongs to; create it on first use."""
    runtime = getattr(area.hass_config, "runtime_data", None)
    if runtime is None:
        # No runtime (a controller outside a loaded entry): it decides on its own.
        return SwitchGroupCoordinator(area.hass)
    if runtime.switch_coordinator is None:
        runtime.switch_coordinator = SwitchGroupCoordinator(area.hass)
    coordinator: SwitchGroupCoordinator = runtime.switch_coordinator
    return coordinator


class SwitchGroupController:
    """Decide and send the switch group commands of one Area."""

    def __init__(self, area: AdaptiveArea) -> None:
        """Start without groups; each one attaches when it is added."""
        self.area = area
        self._groups: list[AreaSwitchGroup] = []
        self._unsubscribe: CALLBACK_TYPE | None = None
        self._coordinator = coordinator_of(area)
        # Shared with every other Area of the entry: a command is one command for all.
        self._in_flight = self._coordinator.in_flight
        self._unconfirmed = self._coordinator.unconfirmed
        self._numbers = self._coordinator.numbers
        self._own_contexts = self._coordinator.own_contexts
        # Manual holds besides paused groups: running commands, and the switches of
        # partly carried out ones. Both end with the Area becoming clear.
        self._claims: dict[int, frozenset[str]] = {}
        self._manual: set[str] = set()
        self._releases = 0
        # A hold a group restored is judged once, at the first Area event after the
        # presence of the Area was evaluated; until then it is neither kept nor ended
        # by what the not yet restored Area state looks like.
        self._restoring = False
        # A CLEAR that was not acted on because no source measures the absence.
        self._clear_pending = False

    @property
    def hass(self) -> Any:
        """Return Home Assistant."""
        return self.area.hass

    @property
    def groups(self) -> list[AreaSwitchGroup]:
        """Return the groups of this Area, in decision order."""
        return self._groups

    def categories(self) -> list[AreaSwitchGroup]:
        """Return the groups of the categories, without the combined group."""
        return self._categories()

    def control_enabled(self) -> bool:
        """Whether the automation of this Area is switched on."""
        return bool(self._groups) and self._groups[0].is_control_enabled()

    def held(self) -> frozenset[str]:
        """Return the switches this Area's manual choices hold."""
        return self._held()

    @callback
    def async_attach(self, group: AreaSwitchGroup) -> CALLBACK_TYPE:
        """Serve a group until the returned callback releases it."""
        if self._unsubscribe is None:
            self._unsubscribe = async_dispatcher_connect(
                self.hass,
                EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED,
                self._area_state_changed,
            )
            self._coordinator.attach(self)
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
                self._coordinator.detach(self)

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
        self._coordinator.settle_groups()

    def _pending(self, entity_id: str) -> str | None:
        """Return the commanded state a switch is still expected to report."""
        return self._coordinator.pending(entity_id)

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
        """Hand an Area state change to the coordinator, which decides for all Areas."""
        self._judge_restored()
        if self._groups:
            self._coordinator.schedule(self, states_tuple)

    @callback
    def collect(self, new_states: Collection[str]) -> list[_Request]:
        """Return what the groups of this Area ask for after a change of its state."""
        if not self._groups[0].is_control_enabled():
            # A manual choice ends with the Area becoming clear, automation or not.
            if AreaStates.CLEAR in new_states:
                for group in self._groups:
                    group.reset_control()
            for _group in self._groups:
                self._trace("no_action", "skipped", "control_disabled")
            return []
        categories = self._categories()
        if AreaStates.CLEAR in new_states:
            return self._clear_requests()
        if self.area.is_occupied():
            return self._occupied_requests(categories, new_states)
        return []

    def send(self, needed: dict[str, str], requests: list[_Request]) -> None:
        """Send what the coordinator decided this Area is to send."""
        self._send(needed, requests)

    def needed(self, targets: dict[str, str]) -> dict[str, str]:
        """Leave out the switches that need no command or cannot take one."""
        return self._needed(targets)

    def trace(
        self,
        decision: str,
        outcome: str,
        reason: str,
        switches: list[str] | None = None,
    ) -> None:
        """Record a decision in the Decision Trace of this Area."""
        self._trace(decision, outcome, reason, switches)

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

    @property
    def restoring(self) -> bool:
        """Return True while a restored hold waits for the Area state to be known."""
        return self._restoring

    @callback
    def hold_restored(self) -> None:
        """Note that a group restored a hold, to be judged when the Area state is known."""
        self._restoring = True

    @property
    def absence_unconfirmed(self) -> bool:
        """Return True while the Area has measuring sources and none of them tells."""
        return area_absence_unconfirmed(self.area)

    @callback
    def confirmed(self, new_states: Collection[str]) -> Collection[str]:
        """Pass a CLEAR on only when the absence is measured; make it up later, once.

        A clear timeout that ran out while no source measures anything is not a departure:
        it sends no opposite action and ends no manual hold. When the absence is measured
        later, the CLEAR is handled as it would have been, unless the Area was occupied
        in between. Nothing is kept across a reload.
        """
        if AreaStates.CLEAR in new_states:
            if not self.absence_unconfirmed:
                self._clear_pending = False
                return new_states
            self._clear_pending = True
            self._trace("no_action", "skipped", "presence_unknown")
            return [state for state in new_states if state != AreaStates.CLEAR]
        if self._clear_pending:
            if self.area.is_occupied():
                self._clear_pending = False
            elif not self.absence_unconfirmed:
                self._clear_pending = False
                self._trace("no_action", "considered", "absence_confirmed")
                return [*new_states, AreaStates.CLEAR]
        return new_states

    @callback
    def _judge_restored(self) -> None:
        """Keep a restored hold while its Area is occupied; end it if the Area is free."""
        if not self._restoring or not self.area.presence_ready:
            return
        self._restoring = False
        if self.area.is_occupied():
            return
        if self.absence_unconfirmed:
            # Free only because nothing measures: the hold stays until absence is measured.
            self._clear_pending = True
            return
        for group in self._groups:
            group.reset_control()
        self.release_manual()
        self.publish()

    @callback
    def release_manual(self) -> None:
        """End the holds that no group pause carries."""
        self._manual.clear()
        self._claims.clear()
        self._releases += 1

    @callback
    def publish(self) -> None:
        """Let every group show what is held or contradictory among its members."""
        self._coordinator.publish_all()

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
        for group in self._coordinator.groups():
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
        groups = self._coordinator.groups()
        before = {group: self._group_state(group) for group in groups}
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
