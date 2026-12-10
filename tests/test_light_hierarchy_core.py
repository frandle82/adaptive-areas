"""The arbitration core of the Meta-Area light hierarchy (pure, no Home Assistant)."""

from __future__ import annotations

from itertools import permutations

import pytest

from custom_components.adaptive_areas.helpers.light_hierarchy import (
    HierarchyLevel,
    SuppressionReason,
    Wish,
    WishAction,
    arbitrate,
    arbitrate_lamp,
    level_of_area,
    plan_calls,
)

ON, OFF = WishAction.TURN_ON, WishAction.TURN_OFF
G, F, T, A = (
    HierarchyLevel.GLOBAL,
    HierarchyLevel.FLOOR,
    HierarchyLevel.TYPE,
    HierarchyLevel.AREA,
)


def w(owner: str, level: HierarchyLevel, action: WishAction, order: int = 0) -> Wish:
    """W."""
    return Wish(owner, level, action, order)


@pytest.mark.parametrize(
    ("wishes", "winner", "action"),
    [
        ([w("kitchen", A, ON), w("floor", F, OFF)], "floor", OFF),  # case 1
        ([w("kitchen", A, OFF), w("floor", F, ON)], "floor", ON),  # case 2
        ([w("floor", F, ON), w("global", G, OFF)], "global", OFF),  # case 3 / C
        ([w("interior", T, OFF), w("floor", F, ON)], "floor", ON),  # case 4 / D
        ([w("interior", T, ON), w("kitchen", A, OFF)], "interior", ON),
    ],
)
def test_the_higher_level_wins_for_on_and_for_off(
    wishes: list[Wish], winner: str, action: WishAction
) -> None:
    """The higher level wins for on and for off."""
    verdict = arbitrate_lamp(wishes)
    assert verdict.winner is not None
    assert (verdict.winner.owner, verdict.winner.action) == (winner, action)
    assert all(s.reason is SuppressionReason.OUTRANKED for s in verdict.suppressed)


def test_the_result_does_not_depend_on_the_order_the_wishes_arrive_in() -> None:
    """The result does not depend on the order the wishes arrive in."""
    wishes = [
        w("kitchen", A, ON, 1),
        w("floor-1", F, OFF),
        w("interior", T, ON),
        w("global", G, ON),
    ]
    results = {arbitrate_lamp(order) for order in permutations(wishes)}
    assert len(results) == 1
    assert next(iter(results)).winner.owner == "global"  # type: ignore[union-attr]


def test_equal_meta_levels_are_decided_by_stable_identity_not_arrival() -> None:
    """Equal meta levels are decided by stable identity not arrival."""
    a, b = w("floor-a", F, ON, order=9), w("floor-b", F, OFF, order=1)
    assert arbitrate_lamp([a, b]).winner == a
    assert arbitrate_lamp([b, a]).winner == a
    loser = arbitrate_lamp([a, b]).suppressed[0]
    assert loser.reason is SuppressionReason.SAME_LEVEL


def test_equal_areas_keep_first_come_first_served() -> None:
    """Equal areas keep first come first served."""
    first, second = w("zz", A, ON, order=1), w("aa", A, OFF, order=2)
    assert arbitrate_lamp([second, first]).winner == first


def test_agreeing_wishes_are_not_suppressed() -> None:
    """Agreeing wishes are not suppressed."""
    verdict = arbitrate_lamp([w("kitchen", A, ON, 1), w("floor", F, ON)])
    assert verdict.winner.owner == "floor"  # type: ignore[union-attr]
    assert [x.owner for x in verdict.agreeing] == ["kitchen"]
    assert verdict.suppressed == ()


def test_a_manual_hold_beats_every_level_and_executes_nothing() -> None:
    """A manual hold beats every level and executes nothing."""
    verdict = arbitrate_lamp(
        [w("global", G, OFF), w("kitchen", A, ON)], manual_hold=True
    )
    assert verdict.winner is None and verdict.manual_hold
    assert {s.reason for s in verdict.suppressed} == {SuppressionReason.MANUAL}


def test_no_wish_means_no_winner() -> None:
    """No wish means no winner."""
    assert arbitrate_lamp([]).winner is None


def test_lamps_are_decided_independently() -> None:
    """Lamps are decided independently."""
    verdicts = arbitrate(
        {
            "light.a": [w("floor", F, OFF), w("kitchen", A, ON, 1)],
            "light.b": [w("kitchen", A, ON, 1)],
            "light.c": [w("floor", F, OFF)],
        },
        manual_lamps=["light.c"],
    )
    assert verdicts["light.a"].winner.owner == "floor"  # type: ignore[union-attr]
    assert verdicts["light.b"].winner.owner == "kitchen"  # type: ignore[union-attr]
    assert verdicts["light.c"].winner is None


def test_the_plan_has_one_call_per_action_and_only_changes_lamps() -> None:
    """The plan has one call per action and only changes lamps."""
    verdicts = arbitrate(
        {
            "light.a": [w("floor", F, OFF)],
            "light.b": [w("floor", F, OFF)],  # already off
            "light.c": [w("floor", F, ON)],
            "light.d": [w("floor", F, ON)],  # unavailable
            "light.e": [w("kitchen", A, ON, 1)],  # Area winner: not planned here
        }
    )
    plan = plan_calls(
        verdicts,
        {
            "light.a": "on",
            "light.b": "off",
            "light.c": "off",
            "light.d": "unavailable",
            "light.e": "off",
        },
    )
    assert plan.turn_off == ("light.a",)
    assert plan.turn_on == ("light.c",)
    assert set(plan.holders) == {"light.a", "light.c"}


def test_planning_is_idempotent_for_an_unchanged_state() -> None:
    """Planning is idempotent for an unchanged state."""
    verdicts = arbitrate({"light.a": [w("floor", F, OFF)]})
    assert not plan_calls(verdicts, {"light.a": "off"})


@pytest.mark.parametrize(
    ("is_meta", "area_id", "floor", "level"),
    [
        (False, "kitchen", "ground", A),
        (True, "global", None, G),
        (True, "ground", "ground", F),
        (True, "interior", None, T),
        (True, "exterior", None, T),
    ],
)
def test_levels_follow_the_structure(
    is_meta: bool, area_id: str, floor: str | None, level: HierarchyLevel
) -> None:
    """Levels follow the structure."""
    assert level_of_area(is_meta=is_meta, area_id=area_id, floor_id=floor) is level


def test_meta_light_rule_keys_accept_only_claimable_states() -> None:
    """The Meta rule keys are optional lists restricted to the offered states."""
    import pytest
    import voluptuous as vol

    from custom_components.adaptive_areas.const import (
        LIGHT_GROUP_FEATURE_SCHEMA,
        META_LIGHT_CLAIM_STATE_OPTIONS,
    )

    base = LIGHT_GROUP_FEATURE_SCHEMA({})
    assert "meta_light_on_states" not in base
    assert "meta_light_off_states" not in base
    ok = LIGHT_GROUP_FEATURE_SCHEMA(
        {
            "meta_light_on_states": [META_LIGHT_CLAIM_STATE_OPTIONS[0]],
            "meta_light_off_states": [],
        }
    )
    assert ok["meta_light_off_states"] == []
    for bad in ("occupied", "presence", "clear"):
        with pytest.raises(vol.Invalid):
            LIGHT_GROUP_FEATURE_SCHEMA({"meta_light_on_states": [bad]})
    assert "occupied" not in META_LIGHT_CLAIM_STATE_OPTIONS
