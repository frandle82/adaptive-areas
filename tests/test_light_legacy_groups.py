"""deCONZ and Hue bridge v1 groups list no members: the conditional compatibility rule.

Such a group is switched as before unless its gateway gives a concrete occasion: an
excluded lamp or a manual override in the Area, or a Meta Area claim for the opposite
action. Neither integration runs here: the groups are lamps carrying the integration's
state attribute, registered under a config entry that stands for the gateway. Assertions
read the light actions that were called and what the lamps report afterwards.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import CONF_AREAS
from custom_components.adaptive_areas.helpers import light_ownership_runtime as runtime
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from tests import test_light_group_members as members
from tests.mocks import MockLight
from tests.test_global_entry_lifecycle import BRIGHT_LUX, DARK_LUX, _lux, _reload
from tests.test_light_group_members import Home, one

MARKS = {"dc": "is_deconz_group", "hue": "is_hue_group"}


class LegacyGroup(MockLight):
    """A gateway group as deCONZ and Hue v1 present it: a mark, no members."""

    def __init__(self, name: str, lamps: list[MockLight]) -> None:
        """Keep the lamps to switch; Home Assistant never learns about them."""
        super().__init__(name=name, state=STATE_OFF, unique_id=name)
        self.members = lamps
        mark = MARKS["hue" if name.startswith("hue") else "dc"]
        self._attr_extra_state_attributes = {mark: True}

    def _forward(self, on: bool) -> None:
        for member in self.members:
            (member.turn_on if on else member.turn_off)()
            member.schedule_update_ha_state()

    def turn_on(self, **kwargs: Any) -> None:
        """Switch the group and its lamps."""
        super().turn_on(**kwargs)
        self._forward(True)

    def turn_off(self, **kwargs: Any) -> None:
        """Switch the group and its lamps."""
        super().turn_off(**kwargs)
        self._forward(False)


async def build(
    hass: HomeAssistant,
    areas: dict[str, dict[str, list[str]]],
    gateways: dict[str, list[str]],
    **kwargs: Any,
) -> Home:
    """Set up like the members tests and put lamps and groups on their gateways."""
    home = await members.build(hass, areas, device_type=LegacyGroup, **kwargs)
    registry = er.async_get(hass)
    for gateway, names in gateways.items():
        entry = MockConfigEntry(domain="deconz", title=gateway)
        entry.add_to_hass(hass)
        for name in names:
            registry.async_update_entity(
                home.lamps.get(name, f"light.{name}"), config_entry_id=entry.entry_id
            )
    await hass.async_block_till_done()
    home.calls.clear()
    return home


def touched(home: Home, name: str) -> list[str]:
    """Which actions named a group entity."""
    return [s for s, targets in home.calls if f"light.{name}" in targets]


def floor_reasons(home: Home) -> list[str]:
    """Return the reason codes of the Floor Meta Area's decision trace."""
    floor = next(
        item
        for item in get_runtime_areas_for_entry(home.hass, home.entry)
        if item.name == "Upstairs"
    )
    return [c for e in floor.decision_trace.export() for c in e["reason_codes"]]


async def by_hand(home: Home, service: str, entity_id: str) -> None:
    """Switch like a person."""
    await home.hass.services.async_call(
        "light", service, {"entity_id": entity_id}, blocking=True, context=Context()
    )
    await home.hass.async_block_till_done()


# Allowed -----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["dc1", "hue1"])
async def test_a_single_legacy_group_is_switched_as_before(hass, name) -> None:
    """On and off through the Area's group; the trace says the lamps are unknown."""
    home = await build(
        hass, {"hall": one(name)}, {"one": [name, "a", "b"]}, devices={name: ["a", "b"]}
    )
    await home.occupy("hall")
    assert home.group("hall") in home.targets("turn_on")
    assert touched(home, name) == ["turn_on"]
    assert "legacy_group_members_unknown" in home.reasons("hall")
    await home.occupy("hall", False)
    assert touched(home, name) == ["turn_on", "turn_off"]
    assert home.on("a", "b") == [False, False]
    assert home.override("hall") is False


@pytest.mark.parametrize(
    "areas",
    [
        {"hall": one("dc1"), "office": one("dc2")},
        {"hall": {"overhead_lights": ["dc1"], "task_lights": ["dc2"]}},
        {"hall": one("dc1"), "office": one("c")},
    ],
    ids=["two-areas", "one-area", "beside-a-lamp"],
)
async def test_the_number_of_groups_blocks_nothing(hass, areas) -> None:
    """Several groups of one gateway without a concrete occasion are all switched."""
    home = await build(
        hass,
        areas,
        {"one": ["dc1", "dc2", "a", "b", "c"]},
        devices={"dc1": ["a"], "dc2": ["b"]},
    )
    for area in areas:
        await home.occupy(area)
    assert touched(home, "dc1") == ["turn_on"]
    assert home.on("a") == [True]
    for area in areas:
        await home.occupy(area, False)
    assert home.on("a", "b", "c") == [False, False, False]


async def test_a_hidden_overlap_stays_the_documented_risk(hass) -> None:
    """Accepted limit: nobody can see that the Hall's group also holds the Office lamp."""
    home = await build(
        hass,
        {"hall": one("dc1"), "office": one("dc2")},
        {"one": ["dc1", "dc2", "a", "b"]},
        devices={"dc1": ["a", "b"], "dc2": ["b"]},
    )
    await home.occupy("hall")
    await home.occupy("office")
    await home.occupy("hall", False)
    assert home.on("b") == [False]  # although the Office is occupied


# Excluded lamps ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gateways", "blocked"),
    [
        ({"one": ["dc1", "a", "c"]}, True),
        ({"one": ["dc1", "a"], "two": ["c"]}, False),
        ({"one": ["dc1", "a"]}, True),  # the excluded lamp has no config entry
    ],
    ids=["same-gateway", "other-gateway", "lamp-without-gateway"],
)
async def test_an_excluded_lamp_counts_by_its_gateway(hass, gateways, blocked) -> None:
    """Two entries of one integration are two gateways; no entry proves nothing."""
    home = await build(
        hass,
        {"hall": one("dc1")},
        gateways,
        devices={"dc1": ["a"]},
        exclude={"hall": ["c"]},
    )
    await home.occupy("hall")
    await home.occupy("hall", False)
    assert touched(home, "dc1") == ([] if blocked else ["turn_on", "turn_off"])
    assert ("legacy_group_excluded_lamp" in home.reasons("hall")) is blocked
    if blocked:
        assert home.targets("turn_on") == []


@pytest.mark.parametrize("rule", ["exclusion", "second-group", "none"])
async def test_a_group_without_gateway_follows_the_strict_rule(hass, rule) -> None:
    """Without a config entry nothing can be judged by the gateway."""
    areas = {"hall": one("dc1")}
    if rule == "second-group":
        areas["office"] = one("c")
    home = await build(
        hass,
        areas,
        {},
        devices={"dc1": ["a"]},
        exclude={"hall": ["b"]} if rule == "exclusion" else None,
    )
    await home.occupy("hall")
    if rule == "none":
        assert touched(home, "dc1") == ["turn_on"]
    else:
        assert touched(home, "dc1") == []
        assert home.group("hall") not in home.targets("turn_on")
        assert "legacy_group_gateway_unknown" in home.reasons("hall")


# Manual override -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gateways", "blocked"),
    [
        ({"one": ["dc1", "a", "b"]}, True),
        ({"one": ["dc1", "a"], "two": ["b"]}, False),
    ],
    ids=["same-gateway", "other-gateway"],
)
async def test_an_override_of_the_area_holds_groups_of_its_gateway(
    hass, gateways, blocked
) -> None:
    """A lamp of the Area was switched by hand, then it gets dark."""
    home = await build(
        hass,
        {"hall": {"overhead_lights": ["dc1"], "task_lights": ["b"]}},
        gateways,
        devices={"dc1": ["a"]},
    )
    await _lux(hass, BRIGHT_LUX)
    await home.occupy("hall")
    await by_hand(home, "turn_on", home.group("hall", "task_lights"))
    assert home.override("hall", "task_lights") is True
    home.calls.clear()
    await _lux(hass, DARK_LUX)
    assert touched(home, "dc1") == ([] if blocked else ["turn_on"])
    assert ("legacy_group_manual_override" in home.reasons("hall")) is blocked


async def test_an_override_of_another_area_does_not_hold_the_group(hass) -> None:
    """Accepted limit: the Office's choice says nothing about the Hall's group."""
    home = await build(
        hass,
        {"hall": one("dc1"), "office": one("b")},
        {"one": ["dc1", "a", "b"]},
        devices={"dc1": ["a", "b"]},
    )
    await home.occupy("office")
    await by_hand(home, "turn_off", home.group("office"))
    home.calls.clear()
    await home.occupy("hall")
    assert touched(home, "dc1") == ["turn_on"]


# Meta-Area claims ----------------------------------------------------------------------


async def claimed(
    hass: HomeAssistant, gateways: dict[str, list[str]], **kwargs: Any
) -> Home:
    """Build a Hall with a legacy group and a sleeping Office with a plain lamp."""
    home = await build(
        hass,
        {"hall": one("dc1"), "office": one("b")},
        gateways,
        devices={"dc1": ["a"]},
        **kwargs,
    )
    await members._sleep(hass, "office")
    home.calls.clear()
    return home


@pytest.mark.parametrize(
    ("gateways", "blocked"),
    [
        ({"one": ["dc1", "a", "b"]}, True),
        ({"one": ["dc1", "a"], "two": ["b"]}, False),
    ],
    ids=["same-gateway", "other-gateway"],
)
async def test_an_opposite_meta_claim_holds_groups_of_its_gateway(
    hass, gateways, blocked
) -> None:
    """The Floor keeps the Office lamp off; the Hall wants its group on."""
    home = await claimed(hass, gateways, floor={"off": ["sleep"], "exclude": ["dc1"]})
    await home.occupy("hall")
    assert touched(home, "dc1") == ([] if blocked else ["turn_on"])
    assert ("legacy_group_meta_claim" in home.reasons("hall")) is blocked


async def test_the_hierarchy_without_an_active_claim_blocks_nothing(hass) -> None:
    """Enabled alone is no occasion."""
    home = await build(
        hass,
        {"hall": one("dc1")},
        {"one": ["dc1", "a"]},
        devices={"dc1": ["a"]},
        floor={"off": ["sleep"]},
    )
    await home.occupy("hall")
    assert touched(home, "dc1") == ["turn_on"]


async def test_a_meta_claim_switches_a_legacy_group(hass) -> None:
    """As before: the Floor switches the group of its sleeping member Area."""
    home = await build(
        hass,
        {"hall": one("dc1"), "office": one("b")},
        {"one": ["dc1", "a", "b"]},
        devices={"dc1": ["a"]},
        floor={"on": ["sleep"]},
    )
    await members._sleep(hass, "office")
    assert "light.dc1" in home.targets("turn_on")
    assert home.on("a") == [True]


@pytest.mark.parametrize(
    ("gateways", "switched"),
    [
        ({"one": ["dc1", "a", "b"]}, False),
        ({"one": ["dc1", "a"], "two": ["b"]}, True),
    ],
    ids=["same-gateway", "other-gateway"],
)
async def test_opposite_meta_claims_on_one_gateway_leave_the_group(
    hass, gateways, switched
) -> None:
    """The Floor wants the group on while Global keeps another lamp off."""
    home = await build(
        hass,
        {"hall": one("dc1"), "office": one("b")},
        gateways,
        devices={"dc1": ["a"]},
        floor={"on": ["sleep"]},
        everywhere={"off": ["sleep"], "exclude": ["dc1"]},
    )
    home.calls.clear()
    await members._sleep(hass, "hall")
    assert ("light.dc1" in home.targets("turn_on")) is switched
    if not switched:
        assert "legacy_group_meta_claim" in floor_reasons(home)


@pytest.mark.parametrize(
    "rule", ["meta-exclusion", "child-exclusion", "child-override"]
)
async def test_a_meta_area_keeps_the_same_conditions(hass, rule) -> None:
    """The Floor claims a legacy group only when its gateway gives no occasion."""
    home = await build(
        hass,
        {"hall": {"overhead_lights": ["dc1"], "task_lights": ["b"]}},
        {"one": ["dc1", "a", "b", "c"]},
        devices={"dc1": ["a"]},
        exclude={"hall": ["c"]} if rule == "child-exclusion" else None,
        floor={"on": ["sleep"], "exclude": ["c"] if rule == "meta-exclusion" else []},
    )
    if rule == "child-override":
        await home.occupy("hall")
        await by_hand(home, "turn_off", home.group("hall", "task_lights"))
    home.calls.clear()
    await members._sleep(hass, "hall")
    assert "light.dc1" not in home.targets("turn_on")
    expected = "manual_override" if rule == "child-override" else "excluded_lamp"
    assert f"legacy_group_{expected}" in floor_reasons(home)


# Which groups the rule covers ------------------------------------------------------------


@pytest.mark.parametrize(
    "attributes",
    [{"group_entities": []}, {"is_hue_group": True, "entity_id": []}],
    ids=["other-unknown-group", "hue-v2"],
)
async def test_other_groups_are_never_treated_as_legacy(hass, attributes) -> None:
    """Only a marked group without any member list is one."""
    hass.states.async_set("light.other", STATE_OFF, attributes)
    resolution = runtime.resolve_lamps(hass, ["light.other"])
    assert resolution.unknown_groups == {"light.other"}
    assert resolution.legacy_groups == frozenset()


async def test_a_partly_known_group_keeps_the_strict_rule(hass) -> None:
    """A device group with a missing member is not covered by the compatibility rule."""
    home = await members.build(
        hass, {"hall": one("room"), "office": one("c")}, devices={"room": ["a"]}
    )
    device = home.devices["room"]
    device.group.member_unique_ids = ["a", "ghost"]
    device.async_write_ha_state()
    await hass.async_block_till_done()
    home.calls.clear()
    await home.occupy("hall")
    assert home.targets("turn_on") == [home.lamps["a"]]
    assert "membership_unresolved" in home.reasons("hall")


# Runtime and lifecycle -------------------------------------------------------------------


async def test_a_group_that_starts_listing_members_is_resolved(hass) -> None:
    """From then on the excluded lamp is left out by name."""
    home = await build(
        hass,
        {"hall": one("dc1")},
        {"one": ["dc1", "a", "b"]},
        devices={"dc1": ["a", "b"]},
        exclude={"hall": ["b"]},
    )
    device = home.devices["dc1"]
    device._attr_extra_state_attributes = {
        "entity_id": [home.lamps["a"], home.lamps["b"]]
    }
    device.async_write_ha_state()
    await hass.async_block_till_done()
    home.calls.clear()
    await home.occupy("hall")
    assert home.targets("turn_on") == [home.lamps["a"]]
    assert "excluded_lamp_left_out" in home.reasons("hall")


async def test_reload_and_unload(hass) -> None:
    """A reload switches nothing and keeps the rule; after unload nothing is sent."""
    home = await build(
        hass,
        {"hall": one("dc1")},
        {"one": ["dc1", "a", "c"]},
        devices={"dc1": ["a"]},
        exclude={"hall": ["c"]},
    )
    await _reload(hass, home.entry)
    assert home.calls == []
    await home.occupy("hall")
    assert touched(home, "dc1") == []
    home.calls.clear()
    assert await hass.config_entries.async_unload(home.entry.entry_id)
    hass.states.async_set(home.motion["hall"], STATE_ON)
    await hass.async_block_till_done()
    assert home.calls == []


@pytest.mark.parametrize("held", [False, True], ids=["free", "override"])
async def test_a_removed_legacy_group_is_switched_off_unless_held(hass, held) -> None:
    """Removing the group ends its claim; an override on the gateway keeps it on."""
    home = await build(
        hass,
        {"hall": one("dc1"), "office": one("b")},
        {"one": ["dc1", "a", "b"]},
        devices={"dc1": ["a"]},
    )
    await home.occupy("hall")
    await home.occupy("office")
    if held:
        await by_hand(home, "turn_off", home.group("office"))
    home.calls.clear()
    options = deepcopy(dict(home.entry.options))
    hall = next(a for a in options[CONF_AREAS].values() if a["name"] == "Hall")
    hall["features"]["light_groups"]["overhead_lights"] = []
    hass.config_entries.async_update_entry(home.entry, options=options)
    await hass.async_block_till_done()
    await _reload(hass, home.entry)
    assert ("light.dc1" in home.targets("turn_off")) is not held


async def test_a_removed_group_without_gateway_stays_on(hass) -> None:
    """Replaced by another lamp: nothing can be judged, so no off command."""
    home = await build(hass, {"hall": one("dc1")}, {}, devices={"dc1": ["a"]})
    await home.occupy("hall")  # alone, so switched as before
    assert home.on("a") == [True]
    home.calls.clear()
    options = deepcopy(dict(home.entry.options))
    hall = next(a for a in options[CONF_AREAS].values() if a["name"] == "Hall")
    hall["features"]["light_groups"]["overhead_lights"] = [home.lamps["c"]]
    hass.config_entries.async_update_entry(home.entry, options=options)
    await hass.async_block_till_done()
    await _reload(hass, home.entry)
    assert "light.dc1" not in home.targets("turn_off")
    assert home.on("a") == [True]
