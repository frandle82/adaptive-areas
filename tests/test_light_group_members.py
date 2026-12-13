"""The automatic light control sees through every group Home Assistant declares.

Real entry, real group entities and lamps. ZHA and MQTT cannot run here: their groups are
reproduced with Home Assistant's own `IntegrationSpecificGroup` (real `group_entities`) or
with a state carrying that attribute. Assertions read the light actions that were called,
their targets, and what the lamps report afterwards.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import Context, HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers.group import IntegrationSpecificGroup
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    setup_test_component_platform,
)

from custom_components.adaptive_areas.const import (
    CONF_EXCLUDE_ENTITIES,
    CONF_GLOBAL_LIGHT_SENSOR,
    CONF_GLOBAL_OPTIONS,
    CONF_META_LIGHT_HIERARCHY,
)
from custom_components.adaptive_areas.helpers import light_ownership_runtime as runtime
from custom_components.adaptive_areas.helpers import sources
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from tests.mocks import MockBinarySensor, MockLight
from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    LUX,
    _area_config,
    _global_entry,
    _lux,
    _motion,
    _record_calls,
    _reload,
    _setup,
)
from tests.test_light_group_control import _native_group
from tests.test_meta_light_hierarchy import _meta

LAMPS = ("a", "b", "c")


class DeviceGroup(MockLight):
    """A group the device network switches, as ZHA and MQTT declare it."""

    def __init__(self, name: str, members: list[MockLight]) -> None:
        """Declare the members by unique ID, like the integrations do."""
        super().__init__(name=name, state=STATE_OFF, unique_id=name)
        self.members = members
        self.group = IntegrationSpecificGroup(self, [m.unique_id for m in members])

    def _forward(self, on: bool) -> None:
        for member in self.members:
            (member.turn_on if on else member.turn_off)()
            member.schedule_update_ha_state()

    def turn_on(self, **kwargs: Any) -> None:
        """Switch the group and its devices."""
        super().turn_on(**kwargs)
        self._forward(True)

    def turn_off(self, **kwargs: Any) -> None:
        """Switch the group and its devices."""
        super().turn_off(**kwargs)
        self._forward(False)


class Home:
    """Areas with configured light group entries, and the calls they caused."""

    def __init__(self) -> None:
        """Start empty; `build` fills it."""
        self.hass: HomeAssistant
        self.entry: MockConfigEntry
        self.lamps: dict[str, str] = {}
        self.motion: dict[str, str] = {}
        self.devices: dict[str, DeviceGroup] = {}
        self.calls: list[tuple[str, list[str]]] = []

    def group(self, area: str, category: str = "overhead_lights") -> str:
        """Entity ID of an Area's light group."""
        return f"light.adaptive_areas_light_groups_{area}_{category}"

    def targets(self, service: str) -> list[str]:
        """Every entity one of the actions named, in call order."""
        return [t for s, targets in self.calls if s == service for t in targets]

    def on(self, *names: str) -> list[bool]:
        """Whether the lamps report on."""
        return [self.hass.states.is_state(self.lamps[n], STATE_ON) for n in names]

    def override(self, area: str, category: str = "overhead_lights") -> bool:
        """Whether a group reports a manual override."""
        state = self.hass.states.get(self.group(area, category))
        return state.attributes.get("manual_override") is True

    def reasons(self, area: str) -> list[str]:
        """Return the reason codes of the Area's decision trace."""
        item = next(
            a
            for a in get_runtime_areas_for_entry(self.hass, self.entry)
            if a.slug == area
        )
        return [c for e in item.decision_trace.export() for c in e["reason_codes"]]

    async def occupy(self, area: str, occupied: bool = True) -> None:
        """Move or leave."""
        await _motion(self.hass, self.motion[area], STATE_ON if occupied else STATE_OFF)


async def build(
    hass: HomeAssistant,
    areas: dict[str, dict[str, list[str]]],
    *,
    devices: dict[str, list[str]] | None = None,
    groups: dict[str, dict[str, Any]] | None = None,
    helpers: dict[str, list[str]] | None = None,
    exclude: dict[str, list[str]] | None = None,
    floor: dict[str, Any] | None = None,
    everywhere: dict[str, Any] | None = None,
    device_type: Callable[[str, list[MockLight]], MockLight] | None = None,
) -> Home:
    """Set up lamps, device groups, state groups, helpers and the Areas.

    Entries are lamp names ("a"), names of `devices`, `groups` (state attributes) or
    `helpers` (real Home Assistant light groups), all as `light.<name>` otherwise.
    """
    home = Home()
    home.hass = hass
    lamps = {
        n: MockLight(name=f"lamp_{n}", state=STATE_OFF, unique_id=n) for n in LAMPS
    }
    home.devices = {
        name: (device_type or DeviceGroup)(name, [lamps[m] for m in members])
        for name, members in (devices or {}).items()
    }
    motions = [
        MockBinarySensor(
            name=f"motion_{a}", unique_id=f"motion_{a}", device_class="motion"
        )
        for a in areas
    ]
    setup_test_component_platform(
        hass, "light", [*lamps.values(), *home.devices.values()]
    )
    setup_test_component_platform(hass, "binary_sensor", motions)
    for domain in ("light", "binary_sensor"):
        assert await async_setup_component(hass, domain, {domain: {"platform": "test"}})
    await hass.async_block_till_done()
    home.lamps = {n: lamp.entity_id for n, lamp in lamps.items()}
    home.motion = {a: m.entity_id for a, m in zip(areas, motions, strict=True)}

    def entity_id(name: str) -> str:
        return home.lamps.get(name, f"light.{name}")

    for name, attributes in (groups or {}).items():
        attributes = {
            key: [entity_id(m) for m in value] if isinstance(value, list) else value
            for key, value in attributes.items()
        }
        hass.states.async_set(f"light.{name}", STATE_OFF, attributes)
    for name, members in (helpers or {}).items():
        await _native_group(hass, name, [entity_id(m) for m in members])

    floor_id = fr.async_get(hass).async_create("Upstairs").floor_id
    registry = ar.async_get(hass)
    stored: dict[str, Any] = {}
    for name, categories in areas.items():
        area_id = registry.async_create(name.title(), floor_id=floor_id).id
        config = _area_config(
            area_id,
            name.title(),
            entity_id(next(iter(categories.values()))[0]),
            home.motion[name],
            secondary_states={"sleep_entity": f"input_boolean.sleep_{name}"},
            clear_timeout=0,
        )
        light_groups = config["features"]["light_groups"]
        for category, entries in categories.items():
            light_groups[category] = [entity_id(e) for e in entries]
            light_groups[f"{category}_activation"] = "occupied"
            light_groups[f"{category}_brightness"] = "dark_on_bright_off"
        if excluded := (exclude or {}).get(name):
            config[CONF_EXCLUDE_ENTITIES] = [entity_id(e) for e in excluded]
        stored[area_id] = config
    options: dict[str, Any] = {CONF_GLOBAL_LIGHT_SENSOR: LUX}
    if floor is not None:
        options[CONF_META_LIGHT_HIERARCHY] = True
        stored[floor_id] = _meta(
            floor_id,
            "Upstairs",
            floor.get("on", []),
            floor.get("off", []),
            exclude=[entity_id(e) for e in floor.get("exclude", [])] or None,
        )
    if everywhere is not None:
        stored["global"] = _meta(
            "global",
            "Global",
            everywhere.get("on", []),
            everywhere.get("off", []),
            "any",
            exclude=[entity_id(e) for e in everywhere.get("exclude", [])] or None,
        )
    home.entry = _global_entry(stored, **{CONF_GLOBAL_OPTIONS: options})
    for name in areas:
        hass.states.async_set(f"input_boolean.sleep_{name}", STATE_OFF)
    await _setup(hass, home.entry)
    await _lux(hass, DARK_LUX)
    for name in areas:
        await hass.services.async_call(
            "switch",
            "turn_on",
            {"entity_id": f"switch.adaptive_areas_light_groups_{name}_light_control"},
            blocking=True,
        )
    await hass.async_block_till_done()
    home.calls = _record_calls(hass)
    return home


def one(*entries: str) -> dict[str, list[str]]:
    """One overhead group."""
    return {"overhead_lights": list(entries)}


async def _sleep(hass: HomeAssistant, area: str) -> None:
    hass.states.async_set(f"input_boolean.sleep_{area}", STATE_ON)
    await hass.async_block_till_done()


async def _light_up(home: Home, *names: str) -> None:
    """Make state-only groups real: they forward nothing, so lamps report on."""
    for name in names:
        state = home.hass.states.get("light.room")
        await home.hass.services.async_call(
            "light", "turn_on", {"entity_id": home.lamps[name]}, blocking=True
        )
    if state is not None and state.state == STATE_OFF:
        home.hass.states.async_set("light.room", STATE_ON, state.attributes)
    await home.hass.async_block_till_done()


async def _both_then_hall_leaves(home: Home) -> None:
    await home.occupy("hall")
    await home.occupy("office")
    home.calls.clear()
    await home.occupy("hall", False)


# Shared lamps through declared groups --------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"devices": {"room": ["a", "b"]}},
        {"groups": {"room": {"group_entities": ["a", "b"]}}},
        {"helpers": {"room": ["a", "b"]}},
        {"devices": {"inner": ["a", "b"]}, "helpers": {"room": ["inner"]}},
        {
            "devices": {"inner": ["a", "b"]},
            "groups": {"room": {"entity_id": ["inner", "a"]}},
        },
    ],
    ids=["zha-like", "mqtt-like", "native", "nested", "duplicate"],
)
async def test_a_shared_lamp_inside_a_group_is_left_on_for_the_other_area(
    hass, kwargs
) -> None:
    """The Hall leaves: only its own lamp goes off, once, never through the group."""
    home = await build(hass, {"hall": one("room"), "office": one("b")}, **kwargs)
    if "groups" in kwargs:
        await _light_up(home, "a", "b")
    await _both_then_hall_leaves(home)
    assert home.targets("turn_off") == [home.lamps["a"]]


async def test_a_resolved_group_without_conflicts_is_switched_as_before(hass) -> None:
    """Nothing shared, nothing excluded: the command targets the Area's group."""
    home = await build(
        hass, {"hall": one("room"), "office": one("c")}, devices={"room": ["a", "b"]}
    )
    await home.occupy("hall")
    assert home.group("hall") in home.targets("turn_on")
    assert home.on("a", "b", "c") == [True, True, False]
    await home.occupy("hall", False)
    assert home.on("a", "b") == [False, False]
    assert home.override("hall") is False


async def test_a_late_report_of_the_device_group_is_no_manual_intervention(
    hass,
) -> None:
    """The group entity answers with a Context of its own."""
    home = await build(
        hass, {"hall": one("room"), "office": one("c")}, devices={"room": ["a"]}
    )
    device = home.devices["room"]
    device._forward = lambda on: None  # the lamps and the group report later
    await home.occupy("hall")
    device.async_set_context(Context())
    device.async_write_ha_state()
    await hass.async_block_till_done()
    assert home.override("hall") is False


async def test_a_manual_off_holds_the_lamp_also_inside_a_group(hass) -> None:
    """The Office's lamp was switched off by hand: the Hall leaves it alone."""
    home = await build(
        hass, {"hall": one("room"), "office": one("b")}, devices={"room": ["a", "b"]}
    )
    await home.occupy("office")
    await hass.services.async_call(
        "light",
        "turn_off",
        {"entity_id": home.group("office")},
        blocking=True,
        context=Context(),
    )
    await hass.async_block_till_done()
    assert home.override("office") is True
    home.calls.clear()
    await home.occupy("hall")
    assert home.targets("turn_on") == [home.lamps["a"]]
    assert home.on("a", "b") == [True, False]


# Excluded lamps ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"devices": {"room": ["a", "b"]}},
        {"groups": {"room": {"group_entities": ["a", "b"]}}},
    ],
    ids=["zha-like", "mqtt-like"],
)
async def test_a_group_with_an_excluded_lamp_is_not_controlled(hass, kwargs) -> None:
    """As for a native group: the entry is left out, the other lamp still works."""
    home = await build(
        hass, {"hall": one("room", "c")}, exclude={"hall": ["b"]}, **kwargs
    )
    await home.occupy("hall")
    assert home.on("b", "c") == [False, True]
    assert "light.room" not in home.targets("turn_on")
    assert runtime.excluded_members_by_group(
        hass, ["light.room"], [home.lamps["b"]]
    ) == {"light.room": [home.lamps["b"]]}


async def test_a_member_added_while_running_respects_the_exclusion(hass) -> None:
    """The next command reads the current members and leaves the excluded lamp out."""
    home = await build(
        hass, {"hall": one("room")}, devices={"room": ["a"]}, exclude={"hall": ["b"]}
    )
    device = home.devices["room"]
    device.group.member_unique_ids = ["a", "b"]
    device.members = [device.members[0]]  # never forwards to the new one in this test
    device.async_write_ha_state()
    await hass.async_block_till_done()
    home.calls.clear()
    await home.occupy("hall")
    assert home.targets("turn_on") == [home.lamps["a"]]
    assert "excluded_lamp_left_out" in home.reasons("hall")


# Unknown membership ----------------------------------------------------------------------

# A recognised group without members that is no deCONZ or Hue v1 group.
BRIDGE = {"bridge": {"group_entities": []}}


@pytest.mark.parametrize(
    "guard",
    [
        {"areas": {"office": one("c")}},
        {"exclude": {"hall": ["b"]}},
        {"floor": {"off": ["sleep"]}},
        {"areas": {}, "extra": {"task_lights": ["a"]}},
    ],
    ids=["other-area", "exclusion", "hierarchy", "other-group"],
)
async def test_an_unknown_group_is_not_switched_when_it_could_bypass_a_rule(
    hass, guard
) -> None:
    """No call reaches it; the trace says why."""
    areas = {"hall": {**one("bridge"), **guard.get("extra", {})}}
    areas.update(guard.get("areas", {}))
    home = await build(
        hass,
        areas,
        groups=BRIDGE,
        exclude=guard.get("exclude"),
        floor=guard.get("floor"),
    )
    await home.occupy("hall")
    await home.occupy("hall", False)
    assert "light.bridge" not in home.targets("turn_on") + home.targets("turn_off")
    assert home.group("hall") not in home.targets("turn_on")
    assert "membership_unresolved" in home.reasons("hall")


async def test_an_unknown_group_alone_is_switched_as_before(hass) -> None:
    """Nothing is excluded, shared or claimed, so there is no rule to bypass."""
    home = await build(hass, {"hall": one("bridge")}, groups=BRIDGE)
    await home.occupy("hall")
    assert home.group("hall") in home.targets("turn_on")


async def test_the_known_lamps_beside_an_unknown_group_still_work(hass) -> None:
    """Other groups and known members of the same Area are not held back."""
    home = await build(
        hass,
        {
            "hall": {"overhead_lights": ["room"], "task_lights": ["c"]},
            "office": one("b"),
        },
        groups={**BRIDGE, "room": {"entity_id": ["bridge", "a"]}},
    )
    await home.occupy("hall")
    assert home.on("a", "c") == [True, True]  # the known lamp is commanded itself
    assert sorted(home.targets("turn_on")) == sorted(
        [home.lamps["a"], home.group("hall", "task_lights"), home.lamps["c"]]
    )
    assert "light.bridge" not in home.targets("turn_on")


async def test_members_that_appear_later_are_used(hass) -> None:
    """Unknown first, complete afterwards: no restart, no stale members."""
    home = await build(
        hass, {"hall": one("room"), "office": one("c")}, devices={"room": ["a"]}
    )
    device = home.devices["room"]
    device.group.member_unique_ids = ["a", "not_there_yet"]
    device.async_write_ha_state()
    await hass.async_block_till_done()
    home.calls.clear()
    await home.occupy("hall")
    assert home.targets("turn_on") == [home.lamps["a"]]
    await home.occupy("hall", False)
    device.group.member_unique_ids = ["a"]
    device.async_write_ha_state()
    await hass.async_block_till_done()
    home.calls.clear()
    await home.occupy("hall")
    assert home.group("hall") in home.targets("turn_on")


async def test_a_reload_uses_the_new_members_and_switches_nothing(hass) -> None:
    """Membership changed, then reload: the next decision sees the current lamps."""
    home = await build(
        hass, {"hall": one("room"), "office": one("b")}, devices={"room": ["a"]}
    )
    device = home.devices["room"]
    device.group.member_unique_ids = ["a", "b"]
    device.async_write_ha_state()
    await hass.async_block_till_done()
    home.calls.clear()
    await _reload(hass, home.entry)
    assert home.calls == []
    await home.occupy("office")
    await home.occupy("hall")
    home.calls.clear()
    await home.occupy("hall", False)
    assert home.lamps["b"] not in home.targets("turn_off")


async def test_unload_while_a_decision_is_pending_sends_nothing_later(hass) -> None:
    """The motion arrives and the entry is unloaded in the same moment."""
    home = await build(
        hass, {"hall": one("room"), "office": one("b")}, devices={"room": ["a", "b"]}
    )
    hass.states.async_set(home.motion["hall"], STATE_ON)
    assert await hass.config_entries.async_unload(home.entry.entry_id)
    await hass.async_block_till_done()
    seen = list(home.calls)
    hass.states.async_set(home.motion["hall"], STATE_OFF)
    await hass.async_block_till_done()
    assert home.calls == seen


@pytest.mark.parametrize("member", ["a", "room"], ids=["lamp", "group"])
async def test_something_unavailable_stops_nothing_else(hass, member) -> None:
    """Unavailability is not unknown membership."""
    home = await build(
        hass,
        {"hall": one("room", "c"), "office": one("b")},
        groups={"room": {"entity_id": ["a"]}},
    )
    hass.states.async_set(home.lamps.get(member, f"light.{member}"), STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    home.calls.clear()
    await home.occupy("hall")
    assert home.on("c") == [True]
    assert "membership_unresolved" not in home.reasons("hall")


async def test_a_cycle_of_groups_ends(hass) -> None:
    """Two groups that contain each other resolve to their lamps."""
    home = await build(
        hass,
        {"hall": one("first")},
        groups={
            "first": {"entity_id": ["second", "a"]},
            "second": {"group_entities": ["first"]},
        },
    )
    assert runtime.physical_lamps(hass, ["light.first"]) == {home.lamps["a"]}


# Meta-Area hierarchy ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "kwargs",
    [
        {"devices": {"room": ["a", "b"]}},
        {"groups": {"room": {"group_entities": ["a", "b"]}}},
    ],
    ids=["zha-like", "mqtt-like"],
)
async def test_a_meta_claim_covers_lamps_not_the_device_group(hass, kwargs) -> None:
    """The Floor excludes one lamp of the group: it claims and switches only the other."""
    home = await build(
        hass,
        {"hall": one("room")},
        floor={"on": ["sleep"], "exclude": ["b"]},
        **kwargs,
    )
    await _sleep(hass, "hall")
    assert home.targets("turn_on") == [home.lamps["a"]]
    assert home.on("a", "b") == [True, False]


@pytest.mark.parametrize(
    "kwargs",
    [
        {"devices": {"room": ["a", "b"]}},
        {"groups": {"room": {"group_entities": ["a", "b"]}}},
    ],
    ids=["zha-like", "mqtt-like"],
)
async def test_competing_meta_claims_on_group_lamps_send_no_call(hass, kwargs) -> None:
    """Global OFF wins over Floor ON and the occupied Area: nothing is switched on."""
    home = await build(
        hass,
        {"hall": one("room")},
        floor={"on": ["sleep"]},
        everywhere={"off": ["sleep"]},
        **kwargs,
    )
    await _sleep(hass, "hall")
    await home.occupy("hall")
    assert home.targets("turn_on") == []
    assert "outranked_by_higher_level" in home.reasons("hall")


async def test_a_meta_claim_respects_a_lamp_a_child_excludes(hass) -> None:
    """The excluded lamp joins the Hall's group while running: the Floor skips it."""
    home = await build(
        hass,
        {"hall": one("room")},
        groups={"room": {"group_entities": ["a"]}},
        exclude={"hall": ["b"]},
        floor={"on": ["sleep"]},
    )
    hass.states.async_set(
        "light.room",
        STATE_OFF,
        {"group_entities": [home.lamps["a"], home.lamps["b"]]},
    )
    await hass.async_block_till_done()
    home.calls.clear()
    await _sleep(hass, "hall")
    assert home.targets("turn_on") == [home.lamps["a"]]
    assert home.on("b") == [False]


async def test_a_changed_device_group_updates_the_meta_claim(hass) -> None:
    """A member joins while the claim holds: it is switched without other events."""
    home = await build(
        hass,
        {"hall": one("room")},
        groups={"room": {"group_entities": ["a"]}},
        floor={"on": ["sleep"]},
    )
    await _sleep(hass, "hall")
    home.calls.clear()
    hass.states.async_set(
        "light.room",
        STATE_OFF,
        {"group_entities": [home.lamps["a"], home.lamps["b"]]},
    )
    await hass.async_block_till_done()
    assert home.targets("turn_on") == [home.lamps["b"]]


async def test_an_unknown_group_is_never_claimed(hass) -> None:
    """The Meta Area switches the known lamp and leaves the unreadable group."""
    home = await build(
        hass,
        {"hall": one("bridge", "a")},
        groups=BRIDGE,
        floor={"on": ["sleep"]},
    )
    await _sleep(hass, "hall")
    await home.occupy("hall")
    assert home.targets("turn_on") == [home.lamps["a"]]


async def test_the_policy_lookup_uses_the_same_members(hass) -> None:
    """Callers that must not command automated lamps see them through the group."""
    home = await build(hass, {"hall": one("room")}, devices={"room": ["a", "b"]})
    hall = next(
        a for a in get_runtime_areas_for_entry(hass, home.entry) if a.slug == "hall"
    )
    assert sources.automatic_group_lights(hall) == {home.lamps["a"], home.lamps["b"]}
