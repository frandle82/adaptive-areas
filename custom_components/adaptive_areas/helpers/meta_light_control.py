"""Runtime of the hierarchical Meta Area light control (off unless switched on globally).

A Meta Area claims lamps while one of the Meta states the user configured for it is active
(`meta_light_on_states` / `meta_light_off_states` of its light group feature). Presence never
creates a claim. The claims are runtime data only: nothing is stored, a reload rebuilds them
from the current states, and a stale command is never replayed.

Per physical lamp the claims are arbitrated by `light_hierarchy.arbitrate`. The winning Meta
claim is executed once, as one call per action with the lamp list (never a group entity), for
lamps that are not in the wanted state yet and not held by a manual choice. Normal Areas ask
`hold_for` before every automatic command: a lamp a Meta claim holds is left out, and the
Area decides again from its current state when the claim ends.

See `docs/specifications/meta-area-light-hierarchy.md`.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
import logging
from typing import Any, Protocol

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    ATTR_GROUP_ENTITIES,
    SERVICE_TURN_OFF,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import Context, Event, HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.event import async_track_state_change_event

from custom_components.adaptive_areas.const import (
    ATTR_STATES,
    AdaptiveAreasFeatureInfoPresenceTracking,
    CONF_EXCLUDE_ENTITIES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_GLOBAL_OPTIONS,
    CONF_META_LIGHT_OFF_STATES,
    CONF_META_LIGHT_ON_STATES,
    EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED,
)
from custom_components.adaptive_areas.binary_sensor.presence import (
    meta_secondary_states,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.helpers.entity_identity import (
    resolve_generated_entity_id,
)
from custom_components.adaptive_areas.helpers.light_hierarchy import (
    LampVerdict,
    Wish,
    WishAction,
    arbitrate,
    arbitrate_lamp,
    level_of_area,
    meta_light_hierarchy_enabled,
    plan_calls,
)
from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    gateway_of,
    resolve_lamps,
)

_LOGGER = logging.getLogger(__name__)

# Reason codes of the decision trace. Stable: the panel translates them.
REASON_CLAIM_ON = "meta_claim_on_state"
REASON_CLAIM_OFF = "meta_claim_off_state"
REASON_CLAIM_RELEASED = "meta_claim_released"
REASON_OUTRANKED = "outranked_by_higher_level"
REASON_SAME_LEVEL = "lost_to_same_level"
REASON_MANUAL = "manual_override_holds_lamp"
REASON_UNRESOLVED = "membership_unresolved"
REASON_UNAVAILABLE = "lamp_unavailable"
REASON_FAILED = "action_failed"
REASON_EXECUTED = "action_executed"
REASON_TRANSFERRED = "claim_transferred"
REASON_BUSY = "call_in_flight"

# The identity of an active claim on a lamp: who holds it, at which level, for which action.
ClaimKey = tuple[str, int, WishAction]


def claim_key(wish: Wish) -> ClaimKey:
    """Return the identity of a claim; a different key is a new claim lifecycle."""
    return (wish.owner, int(wish.level), wish.action)


class MetaLightHost(Protocol):
    """What the controller needs from the light platform (kept out of this module)."""

    def manual_lamps(self) -> frozenset[str]:
        """Lamps a person's on/off choice protects at the moment."""

    def in_flight_lamps(self) -> frozenset[str]:
        """Lamps an automatic call of a normal Area is still switching."""

    def child_lamps(self, child_slugs: Iterable[str]) -> frozenset[str]:
        """Lamps the light groups of these Areas control (raw entries, not resolved)."""

    def child_excluded_lamps(self, child_slugs: Iterable[str]) -> frozenset[str]:
        """Lamps these Areas exclude and none of them controls."""

    def legacy_block(
        self, child_slugs: Iterable[str], group: str, excluded: Iterable[str]
    ) -> str | None:
        """Why a Meta Area must not claim a legacy group of its child Areas."""

    def new_context(self, service: str) -> Context:
        """Return the registered Context of one automatic call (so it is not manual)."""

    def expect(self, lamps: Iterable[str], state: str) -> None:
        """Remember the result an own call is about to produce."""

    def forget(self, lamps: Iterable[str], state: str) -> None:
        """Drop the expectation of a call that failed."""

    def mark_automatic(self, lamps: Iterable[str], on: bool) -> None:
        """Mark lamps as under (or released from) automatic control."""

    def reevaluate(self, lamps: Iterable[str]) -> None:
        """Let the normal Areas whose lamps these are decide again from their state."""


@dataclass(frozen=True, slots=True)
class MetaSource:
    """One Meta Area that may claim lamps right now."""

    area: Any
    level_wish: Wish | None  # None: no active claim
    lamps: frozenset[str]
    doubtful: frozenset[str]
    reason: str
    legacy: frozenset[str] = frozenset()  # claimed legacy groups (deCONZ, Hue v1)
    blocked: tuple[str, ...] = ()  # why legacy groups are not claimed


def desired_action(area: Any) -> tuple[WishAction | None, str]:
    """Return what a Meta Area wants from its current states, and the reason code.

    Only the configured Meta states count. An OFF state wins over an ON state of the same
    Area. Without a configured state, or with none active, there is no claim.
    """
    config = area.feature_config(CONF_FEATURE_LIGHT_GROUPS)
    off_states = list(config.get(CONF_META_LIGHT_OFF_STATES) or [])
    on_states = list(config.get(CONF_META_LIGHT_ON_STATES) or [])
    if not off_states and not on_states:
        return None, ""
    # Calculated from the member Areas, exactly like the presence entity of the Meta Area
    # does, but without it: switching the global entities off must not end a claim.
    current = {str(state) for state in meta_secondary_states(area)}
    if current.intersection(off_states):
        return WishAction.TURN_OFF, REASON_CLAIM_OFF
    if current.intersection(on_states):
        return WishAction.TURN_ON, REASON_CLAIM_ON
    return None, ""


class MetaLightControl:
    """Claims, arbitration and execution for all Meta Areas of the registered entries."""

    def __init__(self, hass: HomeAssistant, host: MetaLightHost) -> None:
        """Create an idle controller; entries are registered by the light platform."""
        self.hass = hass
        self._host = host
        self._entries: dict[str, Callable[[], None]] = {}
        self._winners: dict[str, Wish] = {}
        self._areas: dict[str, Any] = {}
        # Claim identity already attempted per lamp: a manual choice afterwards is not
        # switched back, and a failed call is not repeated, until the claim ended or
        # another holder / level / action takes the lamp over (a new lifecycle).
        self._applied: dict[str, ClaimKey] = {}
        # Lamps a claim wants to switch but a call of a normal Area still occupies. There
        # is no timeout: the end of that call asks for a new evaluation.
        self._blocked: frozenset[str] = frozenset()
        # Bumped when the controller is reset, so a late answer of an old call is dropped.
        self._generation = 0
        self._traced: set[tuple[str, str, str]] = set()
        self._task: asyncio.Task[None] | None = None
        self._dirty = False
        self._trigger = "registered"
        self._watch: frozenset[str] = frozenset()
        self._presence_watch: set[str] = set()
        self._unwatch: Callable[[], None] | None = None

    # Lifecycle

    @property
    def active(self) -> bool:
        """Whether any entry has the hierarchy switched on."""
        return bool(self._entries)

    @callback
    def register_entry(self, entry: Any) -> None:
        """Start serving the Meta Areas of an entry whose hierarchy is on."""
        if entry.entry_id in self._entries:
            return
        remove = async_dispatcher_connect(
            self.hass, EVENT_ADAPTIVEAREAS_AREA_STATE_CHANGED, self._area_state_changed
        )
        self._entries[entry.entry_id] = remove
        entry.async_on_unload(lambda: self.unregister_entry(entry.entry_id))
        self.request("registered")

    @callback
    def unregister_entry(self, entry_id: str) -> None:
        """Stop serving an entry: claims end silently, nothing is switched, nothing stored."""
        remove = self._entries.pop(entry_id, None)
        if remove is None:
            return
        remove()
        if self._entries:
            self.request("unregistered")
            return
        self._dirty = False
        self._generation += 1
        if self._task is not None and not self._task.done():
            self._task.cancel()
        self._task = None
        self._set_watch(frozenset())
        self._winners = {}
        self._blocked = frozenset()
        self._applied = {}
        self._areas = {}
        self._traced = set()

    # Questions of the normal Areas

    def holders(self) -> Mapping[str, Wish]:
        """Return the Meta claim that currently decides each lamp."""
        return self._winners

    def hold_for(self, area_id: str, lamps: Iterable[str]) -> dict[str, LampVerdict]:
        """Return, for the given lamps, the verdicts where a Meta claim decides.

        The Area's own wish takes part in the same arbitration as a Meta claim would: a
        lamp is left out of the Area's command whenever the winner is not the Area.
        """
        held: dict[str, LampVerdict] = {}
        for lamp in lamps:
            winner = self._winners.get(lamp)
            if winner is None:
                continue
            own = Wish(
                area_id,
                level_of_area(is_meta=False, area_id=area_id, floor_id=None),
                winner.action,
            )
            verdict = arbitrate_lamp([winner, own])
            if verdict.winner is not None and verdict.winner != own:
                held[lamp] = verdict
        return held

    # Triggers

    @callback
    def in_flight_ended(self) -> None:
        """Judge again if a claim was waiting for a call of a normal Area that ended."""
        if self._blocked:
            self.request("in_flight_done")

    @callback
    def _area_state_changed(self, area_id: str, _states: Any) -> None:
        if area_id in self._areas or any(
            area.id == area_id for area in self._meta_areas()
        ):
            self.request("meta_state_changed")

    @callback
    def request(self, trigger: str) -> None:
        """Ask for a new evaluation; requests of the same event loop cycle coalesce."""
        if not self._entries:
            return
        self._trigger = trigger
        self._dirty = True
        if self._task is None or self._task.done():
            self._task = self.hass.async_create_task(
                self._async_run(), "adaptive_areas meta light control"
            )

    @callback
    def _watched_changed(self, event: Event[Any]) -> None:
        old, new = event.data.get("old_state"), event.data.get("new_state")
        if new is None:
            return
        if event.data.get("entity_id") in self._presence_watch:
            if old is None or old.attributes.get(ATTR_STATES) != new.attributes.get(
                ATTR_STATES
            ):
                self.request("child_state_changed")
            return
        if old is None or old.state != new.state:
            if old is None or old.state in ("unavailable", "unknown"):
                self.request("lamp_available")
                return
        if old is not None and any(
            old.attributes.get(key) != new.attributes.get(key)
            for key in (ATTR_ENTITY_ID, ATTR_GROUP_ENTITIES)
        ):
            self.request("membership_changed")

    def _set_watch(self, entities: frozenset[str]) -> None:
        if entities == self._watch:
            return
        if self._unwatch is not None:
            self._unwatch()
            self._unwatch = None
        self._watch = entities
        if entities:
            self._unwatch = async_track_state_change_event(
                self.hass, sorted(entities), self._watched_changed
            )

    # Evaluation

    def _meta_areas(self) -> list[Any]:
        return [
            area
            for area in iter_runtime_areas(self.hass)
            if area.is_meta() and area.hass_config.entry_id in self._entries
        ]

    def _sources(self) -> tuple[list[MetaSource], frozenset[str]]:
        """Collect the Meta Areas that currently claim lamps, and every entity to watch."""
        sources: list[MetaSource] = []
        watch: set[str] = set()
        self._presence_watch = set()
        for area in self._meta_areas():
            entry = area.hass_config
            if not meta_light_hierarchy_enabled(
                entry.options.get(CONF_GLOBAL_OPTIONS) or {}
            ):
                continue
            if not area.has_feature(CONF_FEATURE_LIGHT_GROUPS):
                continue
            action, reason = desired_action(area)
            children = getattr(area, "child_areas", []) or []
            raw = self._host.child_lamps(children)
            resolution = resolve_lamps(self.hass, raw)
            excluded = set(area.config.get(CONF_EXCLUDE_ENTITIES, []) or [])
            # Members can change while running: an excluded lamp may now be in a group.
            excluded |= self._host.child_excluded_lamps(children)
            watch |= resolution.groups | resolution.doubtful
            presence = {
                resolve_generated_entity_id(
                    self.hass,
                    AdaptiveAreasFeatureInfoPresenceTracking,
                    BINARY_SENSOR_DOMAIN,
                    slug,
                )
                for slug in area.get_child_areas()
            }
            self._presence_watch |= presence
            watch |= presence
            legacy: set[str] = set()
            blocked: set[str] = set()
            for group in sorted(resolution.legacy_groups - excluded):
                if why := self._host.legacy_block(children, group, excluded):
                    blocked.add(why)
                else:
                    legacy.add(group)
            lamps = frozenset(
                lamp
                for lamp in resolution.lamps - (resolution.doubtful - legacy)
                if lamp not in excluded
            )
            watch |= lamps
            level = level_of_area(
                is_meta=True,
                area_id=str(area.id),
                floor_id=getattr(area, "floor_id", None),
            )
            sources.append(
                MetaSource(
                    area=area,
                    level_wish=(
                        Wish(str(area.id), level, action)
                        if action is not None
                        else None
                    ),
                    lamps=lamps,
                    doubtful=resolution.doubtful - excluded - legacy,
                    reason=reason,
                    legacy=frozenset(legacy),
                    blocked=tuple(sorted(blocked)),
                )
            )
        return sources, frozenset(watch)

    def _drop_opposed_legacy(
        self, sources: list[MetaSource], verdicts: dict[str, LampVerdict]
    ) -> frozenset[str]:
        """Drop claims on legacy groups that another claim on the gateway contradicts.

        The group could contain the other lamp, so two opposite calls must not be sent.
        Returns the Areas that lost such a claim.
        """
        legacy = frozenset[str]().union(*(source.legacy for source in sources))
        claimed = {
            lamp: verdict.winner.action
            for lamp, verdict in verdicts.items()
            if verdict.winner is not None
        }
        owners: set[str] = set()
        for group in sorted(legacy & claimed.keys()):
            gateway = gateway_of(self.hass, group)
            if any(
                action is not claimed[group]
                and gateway_of(self.hass, lamp) in (gateway, None)
                for lamp, action in claimed.items()
            ):
                winner = verdicts[group].winner
                assert winner is not None
                owners.add(winner.owner)
                verdicts[group] = replace(verdicts[group], winner=None, agreeing=())
        return frozenset(owners)

    async def _async_wait_for_setup(self) -> None:
        for entry in self.hass.config_entries.async_entries("adaptive_areas"):
            async with entry.setup_lock:
                pass

    async def _async_run(self) -> None:
        """Evaluate until no request is left; every pass reads the current states."""
        try:
            while self._dirty and self._entries:
                self._dirty = False
                await self._async_wait_for_setup()
                if not self._entries:
                    return
                await self._async_evaluate(self._trigger)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - the automation must not break Home Assistant
            _LOGGER.exception("Hierarchical Meta Area light control failed")

    async def _async_evaluate(self, trigger: str) -> None:
        sources, watch = self._sources()
        self._set_watch(watch)
        wishes: dict[str, list[Wish]] = {}
        for source in sources:
            self._areas[str(source.area.id)] = source.area
            if source.level_wish is None:
                continue
            for lamp in source.lamps:
                wishes.setdefault(lamp, []).append(source.level_wish)
        verdicts = arbitrate(wishes, self._host.manual_lamps())
        opposed = self._drop_opposed_legacy(sources, verdicts)
        winners = {
            lamp: verdict.winner
            for lamp, verdict in verdicts.items()
            if verdict.winner is not None
        }
        self._trace_claims(sources, verdicts, trigger, opposed)

        released = {
            lamp: wish for lamp, wish in self._winners.items() if lamp not in winners
        }
        for lamp in released:
            self._applied.pop(lamp, None)
        # Any other holder, level or action starts a new claim for the lamp: what was
        # attempted for the former claim says nothing about the new one.
        transferred: dict[str, int] = {}
        for lamp, wish in winners.items():
            previous = self._winners.get(lamp)
            if previous is not None and claim_key(previous) != claim_key(wish):
                self._applied.pop(lamp, None)
                transferred[wish.owner] = transferred.get(wish.owner, 0) + 1
        self._winners = winners
        self._trace_transferred(transferred, trigger)
        if released:
            self._trace_released(released, trigger)
            self._host.reevaluate(frozenset(released))

        states = {
            lamp: (
                state.state
                if (state := self.hass.states.get(lamp)) is not None
                else None
            )
            for lamp in winners
        }
        plan = plan_calls(verdicts, states)
        pending = {
            lamp: wish
            for lamp, wish in plan.holders.items()
            if self._applied.get(lamp) != claim_key(wish)
        }
        # A lamp an automatic call of a normal Area is still switching is left alone. A
        # timeout never frees it: the end of that call asks for a new evaluation, which
        # reads the then current claims and states. Other lamps are not held back.
        # Every claimed lamp counts, also one that looks settled: the running call changes
        # its state, and only the end of the call asks for the next evaluation.
        busy = self._host.in_flight_lamps() & frozenset(winners)
        self._blocked = busy
        self._trace_busy(winners, busy, trigger)
        pending = {lamp: wish for lamp, wish in pending.items() if lamp not in busy}
        if not pending:
            self._trace_unavailable(winners, states, trigger)
            return
        for action, service, wanted in (
            (WishAction.TURN_OFF, SERVICE_TURN_OFF, STATE_OFF),
            (WishAction.TURN_ON, SERVICE_TURN_ON, STATE_ON),
        ):
            # Judged again right before every call: a call that was awaited before may
            # have let claims, manual choices or running calls change.
            if self._dirty:
                return
            lamps = sorted(
                lamp
                for lamp, wish in pending.items()
                if wish.action is action
                and self._winners.get(lamp) == wish
                and lamp not in self._host.manual_lamps()
                and lamp not in self._host.in_flight_lamps()
                and self.hass.states.is_state(
                    lamp, STATE_ON if action is WishAction.TURN_OFF else STATE_OFF
                )
            )
            if lamps:
                await self._async_call(service, wanted, lamps, pending, trigger)
        self._trace_unavailable(winners, states, trigger)

    async def _async_call(
        self,
        service: str,
        wanted: str,
        lamps: list[str],
        pending: Mapping[str, Wish],
        trigger: str,
    ) -> None:
        """Send one call; a failed list is tried once per lamp so one device cannot block the rest."""
        if await self._async_send(service, wanted, lamps, pending, trigger):
            return
        if len(lamps) < 2:
            return
        for lamp in lamps:
            if self._dirty:
                return
            if (
                self._winners.get(lamp) == pending[lamp]
                and lamp not in self._host.manual_lamps()
                and lamp not in self._host.in_flight_lamps()
                and self.hass.states.is_state(
                    lamp, STATE_ON if wanted == STATE_OFF else STATE_OFF
                )
            ):
                await self._async_send(service, wanted, [lamp], pending, trigger)

    async def _async_send(
        self,
        service: str,
        wanted: str,
        lamps: list[str],
        pending: Mapping[str, Wish],
        trigger: str,
    ) -> bool:
        """Call the service once for these lamps; return whether it succeeded."""
        generation = self._generation
        on = wanted == STATE_ON
        before_on = {
            lamp for lamp in lamps if self.hass.states.is_state(lamp, STATE_ON)
        }
        context = self._host.new_context(service)
        self._host.expect(lamps, wanted)
        if on:
            self._host.mark_automatic(set(lamps) - before_on, True)
        else:
            self._host.mark_automatic(lamps, False)
        failure: Exception | None = None
        try:
            await self.hass.services.async_call(
                LIGHT_DOMAIN,
                service,
                {ATTR_ENTITY_ID: lamps},
                blocking=True,
                context=context,
            )
        except asyncio.CancelledError:
            self._host.forget(lamps, wanted)
            if on:
                self._host.mark_automatic(set(lamps) - before_on, False)
            raise
        except Exception as err:  # noqa: BLE001 - reported, never retried
            failure = err
        if failure is not None:
            self._host.forget(lamps, wanted)
            if on:
                self._host.mark_automatic(set(lamps) - before_on, False)
        if generation != self._generation:
            # The controller was reset while the call ran: its answer is not ours to keep.
            return failure is None
        # Attempted once for this claim: neither success nor failure repeats the call.
        # A lamp whose claim changed meanwhile keeps the key of its new claim untouched.
        for lamp in lamps:
            if (winner := self._winners.get(lamp)) is not None and winner == pending[
                lamp
            ]:
                self._applied[lamp] = claim_key(winner)
        if failure is not None:
            self._trace_call(lamps, pending, service, "failed", REASON_FAILED, trigger)
            _LOGGER.warning("Meta Area light call %s failed: %s", service, failure)
            return False
        self._trace_call(lamps, pending, service, "executed", REASON_EXECUTED, trigger)
        return True

    # Decision trace (reason codes only; no entity ids, no names of people)

    def _trace(
        self,
        area: Any,
        trigger: str,
        decision: str,
        outcome: str,
        reasons: list[str],
        count: int,
    ) -> None:
        area.trace_decision(
            feature="light_groups",
            trigger=trigger,
            decision=decision,
            outcome=outcome,
            reason_codes=reasons,
            target_count=count,
            group="hierarchy",
        )

    def _trace_call(
        self,
        lamps: list[str],
        pending: Mapping[str, Wish],
        service: str,
        outcome: str,
        reason: str,
        trigger: str,
    ) -> None:
        per_owner: dict[str, int] = {}
        for lamp in lamps:
            owner = pending[lamp].owner
            per_owner[owner] = per_owner.get(owner, 0) + 1
        for owner, count in sorted(per_owner.items()):
            if (area := self._areas.get(owner)) is not None:
                self._trace(area, trigger, service, outcome, [reason], count)

    def _trace_claims(
        self,
        sources: list[MetaSource],
        verdicts: Mapping[str, LampVerdict],
        trigger: str,
        opposed: frozenset[str],
    ) -> None:
        """Trace a claim only when it starts or changes, so a stable claim is not repeated."""
        suppressed: dict[tuple[str, str], int] = {}
        for verdict in verdicts.values():
            for item in verdict.suppressed:
                key = (item.wish.owner, str(item.reason))
                suppressed[key] = suppressed.get(key, 0) + 1
        active: set[tuple[str, str, str]] = set()
        for source in sources:
            area_id = str(source.area.id)
            if source.level_wish is not None:
                signature = (area_id, "claim", f"{source.reason}:{len(source.lamps)}")
                active.add(signature)
                if signature not in self._traced:
                    self._trace(
                        source.area,
                        trigger,
                        str(source.level_wish.action),
                        "claimed",
                        [source.reason],
                        len(source.lamps),
                    )
            blocked = set(source.blocked if source.level_wish is not None else ())
            if area_id in opposed:
                blocked.add("legacy_group_meta_claim")
            for why in sorted(blocked):
                signature = (area_id, why, "")
                active.add(signature)
                if signature not in self._traced:
                    self._trace(source.area, trigger, "no_action", "skipped", [why], 1)
            if source.doubtful:
                signature = (area_id, "doubtful", str(len(source.doubtful)))
                active.add(signature)
                if signature not in self._traced:
                    self._trace(
                        source.area,
                        trigger,
                        "no_action",
                        "skipped",
                        [REASON_UNRESOLVED],
                        len(source.doubtful),
                    )
        for (owner, reason), count in sorted(suppressed.items()):
            signature = (owner, f"suppressed:{reason}", str(count))
            active.add(signature)
            if signature not in self._traced and (area := self._areas.get(owner)):
                self._trace(area, trigger, "no_action", "suppressed", [reason], count)
        self._traced = active

    def _trace_transferred(self, transferred: Mapping[str, int], trigger: str) -> None:
        """Trace that a lamp now belongs to another claim (holder, level or action)."""
        for owner, count in sorted(transferred.items()):
            if (area := self._areas.get(owner)) is not None:
                self._trace(
                    area, trigger, "no_action", "claimed", [REASON_TRANSFERRED], count
                )

    def _trace_busy(
        self, claims: Mapping[str, Wish], busy: frozenset[str], trigger: str
    ) -> None:
        """Trace lamps held back because a call of a normal Area is still running."""
        per_owner: dict[str, int] = {}
        for lamp in busy:
            owner = claims[lamp].owner
            per_owner[owner] = per_owner.get(owner, 0) + 1
        for owner, count in sorted(per_owner.items()):
            signature = (owner, "busy", str(count))
            if signature in self._traced:
                continue
            self._traced.add(signature)
            if (area := self._areas.get(owner)) is not None:
                self._trace(area, trigger, "no_action", "skipped", [REASON_BUSY], count)

    def _trace_released(self, released: Mapping[str, Wish], trigger: str) -> None:
        """Trace the end of a claim once per previous holder."""
        per_owner: dict[str, int] = {}
        for wish in released.values():
            per_owner[wish.owner] = per_owner.get(wish.owner, 0) + 1
        for owner, count in sorted(per_owner.items()):
            if (area := self._areas.get(owner)) is not None:
                self._trace(
                    area,
                    trigger,
                    "no_action",
                    "released",
                    [REASON_CLAIM_RELEASED],
                    count,
                )

    def _trace_unavailable(
        self,
        winners: Mapping[str, Wish],
        states: Mapping[str, str | None],
        trigger: str,
    ) -> None:
        per_owner: dict[str, int] = {}
        for lamp, wish in winners.items():
            if states.get(lamp) not in (STATE_ON, STATE_OFF):
                per_owner[wish.owner] = per_owner.get(wish.owner, 0) + 1
        for owner, count in sorted(per_owner.items()):
            signature = (owner, "unavailable", str(count))
            if signature in self._traced:
                continue
            self._traced.add(signature)
            if (area := self._areas.get(owner)) is not None:
                self._trace(
                    area, trigger, "no_action", "skipped", [REASON_UNAVAILABLE], count
                )
