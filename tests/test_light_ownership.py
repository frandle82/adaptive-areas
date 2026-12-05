"""Pure checks: group membership resolution and when a group still needs its lamps."""

from __future__ import annotations

import pytest

from custom_components.adaptive_areas.helpers.brightness import BrightnessState
from custom_components.adaptive_areas.helpers.light_ownership import (
    MAX_GROUP_NODES,
    expand_members,
    resolve_group_tree,
)
from custom_components.adaptive_areas.helpers.light_transition import (
    MODE_DARK_ON_BRIGHT_OFF,
    MODE_IGNORE,
    MODE_REQUIRE_DARK,
    AreaState,
    GroupConfig,
    Override,
    keeps_light_on,
)

L1, L2 = "light.one", "light.two"
GROUP = "light.adaptive_areas_light_groups_kitchen_overhead_lights"


def test_unknown_group_entity_is_treated_as_physical_light() -> None:
    """A light group without a known membership stays one entry of its own."""
    assert expand_members([GROUP], {}) == frozenset({GROUP})


def _states(mapping):
    """Attribute lookup: None for unknown state, attributes dict otherwise."""
    return lambda entity_id: mapping.get(entity_id)


def test_nested_groups_are_expanded_to_physical_lights() -> None:
    """A group in a group resolves to the physical lights at the bottom."""
    members = {"light.outer": ["light.inner"], "light.inner": [L1, L2]}
    assert expand_members(["light.outer"], members) == frozenset({L1, L2})


def test_cyclic_group_references_terminate() -> None:
    """A group that contains itself (directly or through another) is cut, not recursed."""
    members = {"light.a": ["light.b"], "light.b": ["light.a", L1]}
    assert expand_members(["light.a"], members) == frozenset({L1})
    assert expand_members(["light.b"], {"light.b": ["light.b"]}) == frozenset()


def test_depth_limit_stops_deep_chains_without_recursion_error() -> None:
    """A very deep chain is capped: no unbounded recursion."""
    members = {f"light.g{i}": [f"light.g{i + 1}"] for i in range(1000)}
    members["light.g1000"] = [L1]
    resolved = expand_members(["light.g0"], members)
    assert L1 not in resolved  # beyond the depth cap: a group id is kept, not expanded
    assert resolved


def test_tree_walk_separates_physical_unknown_and_unresolved() -> None:
    """Unavailable physical light is fine; unknown id and registry-only id are reported."""
    attrs = {
        L1: {"friendly_name": "one"},
        "light.group": {"entity_id": [L1, "light.ghost", "light.registered"]},
    }
    registry = {"light.registered"}
    members, unresolved, unknown = resolve_group_tree(
        ["light.group"], _states(attrs), lambda e: e in registry
    )
    assert members == {"light.group": [L1, "light.ghost", "light.registered"]}
    assert unknown == ["light.ghost"]
    assert unresolved == ["light.registered"]


def test_tree_walk_is_cycle_safe_and_bounded() -> None:
    """A cycle terminates; a huge tree is cut at MAX_GROUP_NODES and reported as unresolved."""
    attrs = {
        "light.x": {"entity_id": ["light.y"]},
        "light.y": {"entity_id": ["light.x"]},
    }
    members, unresolved, unknown = resolve_group_tree(
        ["light.x"], _states(attrs), lambda e: False
    )
    assert set(members) == {"light.x", "light.y"}
    assert unresolved == [] and unknown == []
    huge = {
        f"light.n{i}": {"entity_id": [f"light.n{i + 1}"]}
        for i in range(MAX_GROUP_NODES + 50)
    }
    _members, unresolved, _unknown = resolve_group_tree(
        ["light.n0"], _states(huge), lambda e: True
    )
    assert unresolved, "truncation must never look conflict-free"


def test_nested_sharing_is_found_through_the_tree() -> None:
    """A nested group and a direct entry resolve to the same physical lamp."""
    attrs = {
        "light.outer": {"entity_id": ["light.inner"]},
        "light.inner": {"entity_id": [L1]},
    }
    members, _u, _k = resolve_group_tree(
        ["light.outer"], _states(attrs), lambda e: True
    )
    assert expand_members(["light.outer"], members) == expand_members([L1], members)


def _state(**changes) -> AreaState:
    values = {
        "occupied": True,
        "brightness": BrightnessState.DARK,
        "activation_matches": True,
        "blocked": False,
        "controlling": True,
        "override": Override.NONE,
    }
    return AreaState(**{**values, **changes})


@pytest.mark.parametrize(
    ("mode", "changes", "keeps"),
    [
        (MODE_REQUIRE_DARK, {}, True),
        (MODE_IGNORE, {"brightness": BrightnessState.BRIGHT}, True),
        (MODE_REQUIRE_DARK, {"brightness": BrightnessState.BRIGHT}, True),
        (MODE_REQUIRE_DARK, {"brightness": BrightnessState.UNKNOWN}, True),
        (MODE_DARK_ON_BRIGHT_OFF, {"brightness": BrightnessState.BRIGHT}, False),
        (MODE_IGNORE, {"blocked": True}, False),
        (MODE_IGNORE, {"activation_matches": False}, False),
        (MODE_IGNORE, {"occupied": False}, False),
        (MODE_IGNORE, {"occupied": None}, False),
        (MODE_IGNORE, {"controlling": False}, False),
        (MODE_IGNORE, {"override": Override.FORCE_OFF}, True),
    ],
)
def test_when_a_group_still_needs_its_lamps(mode, changes, keeps) -> None:
    """Only an occupied, automated group that would not switch off itself keeps lamps."""
    config = GroupConfig(mode=mode, activation_enabled=True)
    assert keeps_light_on(config, _state(**changes)) is keeps


def test_a_disabled_or_off_only_group_keeps_nothing() -> None:
    """Disabled activation and the ALL group (no automatic ON) keep no lamp on."""
    for config in (
        GroupConfig(mode=MODE_IGNORE, activation_enabled=False),
        GroupConfig(mode=MODE_IGNORE, activation_enabled=True, allow_on=False),
    ):
        assert not keeps_light_on(config, _state())
