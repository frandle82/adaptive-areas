"""Arbitration of competing automatic light wishes for one physical lamp.

Pure and deterministic: no Home Assistant objects, no clock, no I/O. The caller collects the
current valid wishes of every Area and Meta Area for a lamp and receives one verdict. See
`docs/specifications/meta-area-light-hierarchy.md`.

Three things stay apart (section 4 of the specification):

- the *wish*: what the automation of one Area wants for a lamp (on or off);
- the *claim*: the right to decide for the lamp, held by the winning wish;
- the *service call*: sent by the caller for the winner only. A suppressed wish is never a call.

A lower number is a stronger level. A Meta level always beats the Area level, for ON and for OFF.
Equal Meta levels are ordered by the stable Area identity, never by arrival. Equal Area
levels keep first come, first served: the caller passes the arrival order as `order`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import IntEnum, StrEnum
from typing import Any

from custom_components.adaptive_areas.const import CONF_META_LIGHT_HIERARCHY


class HierarchyLevel(IntEnum):
    """Strength of a control claim; lower wins."""

    GLOBAL = 0
    FLOOR = 1
    TYPE = 2  # Interior or Exterior
    AREA = 3


class WishAction(StrEnum):
    """What a wish wants for a lamp."""

    TURN_ON = "turn_on"
    TURN_OFF = "turn_off"


class SuppressionReason(StrEnum):
    """Stable reason codes of a suppressed wish (also used in the decision trace)."""

    OUTRANKED = "outranked_by_higher_level"
    SAME_LEVEL = "lost_to_same_level"
    MANUAL = "manual_override_holds_lamp"


@dataclass(frozen=True, slots=True)
class Wish:
    """One valid wish of one owner for one lamp."""

    owner: str  # stable Area id (never a name)
    level: HierarchyLevel
    action: WishAction
    order: int = 0  # arrival order; only used between equal Area levels

    @property
    def is_meta(self) -> bool:
        """Whether a Meta Area holds this wish."""
        return self.level is not HierarchyLevel.AREA

    def rank(self) -> tuple[int, int, str]:
        """Sort key: level first; then arrival for Areas, identity for Meta Areas."""
        if self.is_meta:
            return (int(self.level), 0, self.owner)
        return (int(self.level), self.order, self.owner)


@dataclass(frozen=True, slots=True)
class Suppressed:
    """A wish that does not get executed, and why."""

    wish: Wish
    reason: SuppressionReason


@dataclass(frozen=True, slots=True)
class LampVerdict:
    """The decision for one lamp.

    `winner` is None when nobody may switch the lamp (no wish, or a manual hold).
    `agreeing` are wishes with the winner's action that the winner's call fulfils.
    `suppressed` are wishes with the opposite action; they stay wishes and are never sent.
    """

    winner: Wish | None
    agreeing: tuple[Wish, ...] = ()
    suppressed: tuple[Suppressed, ...] = ()
    manual_hold: bool = False

    def may_execute(self, wish: Wish) -> bool:
        """Whether this wish is the one that is executed for the lamp."""
        return self.winner == wish


def arbitrate_lamp(wishes: Iterable[Wish], *, manual_hold: bool = False) -> LampVerdict:
    """Decide one lamp from all its current valid wishes.

    A manual on/off hold of the lamp wins over every automatic wish at every level: nobody
    switches it, and every wish is reported as suppressed by the manual hold.
    The result depends only on the set of wishes, not on the order they are passed in.
    """
    ordered = sorted(set(wishes), key=Wish.rank)
    if manual_hold:
        return LampVerdict(
            winner=None,
            suppressed=tuple(
                Suppressed(wish, SuppressionReason.MANUAL) for wish in ordered
            ),
            manual_hold=True,
        )
    if not ordered:
        return LampVerdict(winner=None)
    winner = ordered[0]
    agreeing: list[Wish] = []
    suppressed: list[Suppressed] = []
    for wish in ordered[1:]:
        if wish.action is winner.action:
            agreeing.append(wish)
        elif wish.level is winner.level:
            suppressed.append(Suppressed(wish, SuppressionReason.SAME_LEVEL))
        else:
            suppressed.append(Suppressed(wish, SuppressionReason.OUTRANKED))
    return LampVerdict(winner, tuple(agreeing), tuple(suppressed))


def arbitrate(
    wishes_by_lamp: Mapping[str, Iterable[Wish]],
    manual_lamps: Iterable[str] = (),
) -> dict[str, LampVerdict]:
    """Decide every lamp independently; the lamps are sorted for a stable result."""
    manual = frozenset(manual_lamps)
    return {
        lamp: arbitrate_lamp(wishes_by_lamp[lamp], manual_hold=lamp in manual)
        for lamp in sorted(wishes_by_lamp)
    }


@dataclass(frozen=True, slots=True)
class CallPlan:
    """The calls to send: one lamp list per action, sorted, never one call per owner."""

    turn_on: tuple[str, ...] = ()
    turn_off: tuple[str, ...] = ()
    # Which owner holds the claim for each planned lamp (for the decision trace).
    holders: Mapping[str, Wish] = field(default_factory=dict)

    def __bool__(self) -> bool:
        """Whether any call is planned."""
        return bool(self.turn_on or self.turn_off)


def plan_calls(
    verdicts: Mapping[str, LampVerdict],
    states: Mapping[str, str | None],
    *,
    only_meta: bool = True,
) -> CallPlan:
    """Turn verdicts into calls, leaving out lamps that already have the wanted state.

    `states` maps a lamp to "on", "off" or anything else. A lamp whose state is neither
    on nor off (unavailable, unknown, missing) is never part of a call: Home Assistant
    would skip it silently and the call must not be reported as executed.
    With `only_meta` (the default) only Meta winners are planned; an Area winner is
    executed by the Area's own command path.
    """
    turn_on: list[str] = []
    turn_off: list[str] = []
    holders: dict[str, Wish] = {}
    for lamp, verdict in sorted(verdicts.items()):
        wish = verdict.winner
        if wish is None or (only_meta and not wish.is_meta):
            continue
        state = states.get(lamp)
        if wish.action is WishAction.TURN_ON and state == "off":
            turn_on.append(lamp)
        elif wish.action is WishAction.TURN_OFF and state == "on":
            turn_off.append(lamp)
        else:
            continue
        holders[lamp] = wish
    return CallPlan(tuple(turn_on), tuple(turn_off), holders)


def level_of_area(
    *, is_meta: bool, area_id: str, floor_id: str | None
) -> HierarchyLevel:
    """Return the hierarchy level of an Area.

    Global is the Meta Area with the id `global`; a Floor Meta Area has a floor id; any
    other Meta Area (Interior, Exterior) is the type level. Every non-Meta Area is AREA.
    """
    if not is_meta:
        return HierarchyLevel.AREA
    if area_id == "global":
        return HierarchyLevel.GLOBAL
    if floor_id:
        return HierarchyLevel.FLOOR
    return HierarchyLevel.TYPE


def meta_light_hierarchy_enabled(options: Mapping[str, Any]) -> bool:
    """Whether the hierarchy is switched on in the global options.

    Off unless the stored value is exactly `True`: a missing or invalid value never
    activates it, and no existing Meta Area activates it by itself.
    """
    return options.get(CONF_META_LIGHT_HIERARCHY) is True
