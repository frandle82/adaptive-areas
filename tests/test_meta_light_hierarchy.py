"""Hierarchical Meta Area light control (Phase 21): real entry, real service calls.

Meta states are set on the runtime Meta Area and announced with the same dispatcher signal
the Area itself sends, so the claim logic runs exactly as for a computed state. Every
assertion is about the light service calls that were sent or left out.
"""

from __future__ import annotations

from typing import Any

from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import (
    CONF_GLOBAL_LIGHT_SENSOR,
    CONF_GLOBAL_OPTIONS,
    CONF_META_LIGHT_HIERARCHY,
)
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from custom_components.adaptive_areas.light import _META_CONTROL
from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    LUX,
    _area_config,
    _devices,
    _global_entry,
    _lux,
    _motion,
    _record_calls,
    _reload,
    _setup,
    _switch,
)
from tests.test_global_entry_lifecycle import _enable  # noqa: F401


def _meta(
    meta_id: str,
    name: str,
    on: list[str],
    off: list[str],
    mode: str = "any",
    exclude: list[str] | None = None,
) -> dict[str, Any]:
    """Meta."""
    from custom_components.adaptive_areas.area_config import validate_area_options

    config, errors = validate_area_options(
        {"type": "meta"},
        {
            "secondary_states": {"calculation_mode": mode},
            "exclude_entities": exclude or [],
            "features": {
                "light_groups": {
                    "meta_light_on_states": on,
                    "meta_light_off_states": off,
                }
            },
        },
    )
    assert config is not None, errors
    return {**config, "id": meta_id, "name": name, "type": "meta"}


class Scene:
    """A floor with two Areas, a Floor Meta Area and the Global Meta Area."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry) -> None:
        """Init."""
        self.hass = hass
        self.entry = entry
        self.lamps: dict[str, str] = {}
        self.motion: dict[str, str] = {}
        self.calls: list[tuple[str, list[str]]] = []

    def meta(self, meta_id: str) -> Any:
        """Meta."""
        return next(
            a
            for a in get_runtime_areas_for_entry(self.hass, self.entry)
            if a.is_meta() and str(a.id) == meta_id
        )

    async def sleep(self, name: str, on: bool = True) -> None:
        """Switch the sleep entity of an Area; its Meta Areas follow by their own rules."""
        self.hass.states.async_set(
            f"input_boolean.sleep_{name}", STATE_ON if on else STATE_OFF
        )
        await self.hass.async_block_till_done()

    def on(self, name: str) -> bool:
        """On."""
        return self.hass.states.is_state(self.lamps[name], STATE_ON)

    def sent(self, service: str, name: str) -> int:
        """Sent."""
        return sum(
            1
            for svc, targets in self.calls
            if svc == service and self.lamps[name] in targets
        )

    def trace(self, area_id: str, reason: str) -> bool:
        """Trace."""
        area = next(
            a
            for a in get_runtime_areas_for_entry(self.hass, self.entry)
            if str(a.id) == area_id
        )
        return any(reason in e["reason_codes"] for e in area.decision_trace.export())


async def make_scene(
    hass: HomeAssistant,
    *,
    hierarchy: bool = True,
    floor_on: list[str] | None = None,
    floor_off: list[str] | None = None,
    global_on: list[str] | None = None,
    global_off: list[str] | None = None,
    interior_on: list[str] | None = None,
    interior_off: list[str] | None = None,
    global_mode: str = "any",
    office_kind: str = "lamp",
    floor_exclude: list[str] | None = None,
    shared_lamp: bool = False,
    global_options: dict[str, Any] | None = None,
) -> Scene:
    """Make scene."""
    og = fr.async_get(hass).async_create("OG")
    areas = ar.async_get(hass)
    office_member: str | None = None
    hall = areas.async_create("Hall", floor_id=og.floor_id)
    office = areas.async_create("Office", floor_id=og.floor_id)
    (lamp_h, lamp_o), (m_h, m_o) = await _devices(
        hass, ["hall", "office"], {"hall": hall.id, "office": office.id}
    )
    if office_kind == "nested":
        office_member = "light.nested_office"
        hass.states.async_set(office_member, STATE_OFF, {"entity_id": [lamp_o]})
    elif office_kind == "ghost":
        office_member = (
            er.async_get(hass)
            .async_get_or_create("light", "test", "ghost", suggested_object_id="ghost")
            .entity_id
        )
    options: dict[str, Any] = {CONF_GLOBAL_LIGHT_SENSOR: LUX}
    if hierarchy:
        options[CONF_META_LIGHT_HIERARCHY] = True
    options.update(global_options or {})
    entry = _global_entry(
        {
            hall.id: _area_config(
                hall.id,
                "Hall",
                lamp_h,
                m_h,
                secondary_states={"sleep_entity": "input_boolean.sleep_hall"},
                clear_timeout=0,
            ),
            office.id: _area_config(
                office.id,
                "Office",
                lamp_h if shared_lamp else (office_member or lamp_o),
                m_o,
                secondary_states={"sleep_entity": "input_boolean.sleep_office"},
                clear_timeout=0,
            ),
            og.floor_id: _meta(
                og.floor_id,
                "OG",
                floor_on or [],
                floor_off or [],
                exclude=floor_exclude,
            ),
            "global": _meta(
                "global", "Global", global_on or [], global_off or [], global_mode
            ),
            "interior": _meta(
                "interior", "Interior", interior_on or [], interior_off or []
            ),
        },
        **{CONF_GLOBAL_OPTIONS: options},
    )
    await _setup(hass, entry)
    scene = Scene(hass, entry)
    scene.lamps = {"hall": lamp_h, "office": lamp_o}
    scene.motion = {"hall": m_h, "office": m_o}
    scene.floor_id = og.floor_id  # type: ignore[attr-defined]
    scene.calls = _record_calls(hass)
    await _lux(hass, DARK_LUX)
    for name in ("hall", "office"):
        hass.states.async_set(f"input_boolean.sleep_{name}", STATE_OFF)
    await hass.async_block_till_done()
    for name in ("hall", "office"):
        await _enable(hass, _switch(name))
    scene.calls.clear()
    return scene


async def test_smoke_floor_meta_off_claim_beats_an_occupied_area(hass) -> None:
    """Smoke floor meta off claim beats an occupied area."""
    scene = await make_scene(hass, floor_off=["sleep"])
    await scene.sleep("hall")
    meta = scene.meta(scene.floor_id)
    assert "sleep" in meta.states
    await _motion(hass, scene.motion["hall"], STATE_ON)
    assert not scene.on("hall")
    assert scene.sent("turn_on", "hall") == 0


async def _lamp(hass: HomeAssistant, lamp: str, on: bool) -> None:
    """Lamp."""
    await hass.services.async_call(
        "light", "turn_on" if on else "turn_off", {"entity_id": lamp}, blocking=True
    )
    await hass.async_block_till_done()


def _multi(scene: Scene) -> list[tuple[str, list[str]]]:
    """Return the calls that target several lamps at once: those of a Meta Area claim."""
    return [(s, t) for s, t in scene.calls if len(t) > 1]


async def test_off_by_default_nothing_changes(hass) -> None:
    """The switch is off: claims configured on a Meta Area do nothing, Areas decide alone."""
    scene = await make_scene(hass, hierarchy=False, floor_off=["sleep"])
    assert hass.data.get(_META_CONTROL) is None
    await scene.sleep("hall")
    await _motion(hass, scene.motion["hall"], STATE_ON)
    assert scene.on("hall")
    assert not _multi(scene)


async def test_a_meta_area_without_configured_states_never_claims(hass) -> None:
    """Presence alone creates no claim: the Areas behave exactly as before."""
    scene = await make_scene(hass)
    await _motion(hass, scene.motion["hall"], STATE_ON)
    assert scene.on("hall") and not scene.on("office")
    assert not _multi(scene)
    assert not hass.data[_META_CONTROL].holders()


async def test_case_1_area_on_against_meta_off(hass) -> None:
    """The Floor claim keeps the lamp off; the Area decides again when the claim ends."""
    scene = await make_scene(hass, floor_off=["sleep"])
    await scene.sleep("hall")
    await _motion(hass, scene.motion["hall"], STATE_ON)
    assert not scene.on("hall")
    assert scene.sent("turn_on", "hall") == 0
    assert scene.trace("hall", "outranked_by_higher_level")
    scene.calls.clear()
    await scene.sleep("hall", False)
    # Not a replay: derived from the occupied, dark Area now.
    assert scene.on("hall")
    assert scene.sent("turn_on", "hall") >= 1


async def test_case_2_area_off_against_meta_on(hass) -> None:
    """The Floor claim switches on once; the vacant Area's OFF leaves the lamp alone."""
    scene = await make_scene(hass, floor_on=["sleep"])
    await scene.sleep("hall")  # the sleeping Hall makes the OG Meta Area sleep
    assert scene.on("hall") and scene.on("office")
    assert len(_multi(scene)) == 1 and _multi(scene)[0][0] == "turn_on"
    await _motion(hass, scene.motion["office"], STATE_ON)
    await _motion(hass, scene.motion["office"], STATE_OFF)
    assert scene.on("office")
    assert scene.sent("turn_off", "office") == 0
    assert scene.trace("office", "outranked_by_higher_level")
    scene.calls.clear()
    await scene.sleep("hall", False)
    # Claim released: both Areas are vacant now and decide their OFF from the current
    # state; nothing stored is replayed.
    assert not scene.on("office")
    assert not scene.on("hall")


async def test_case_3_global_beats_floor(hass) -> None:
    """Case 3 global beats floor."""
    scene = await make_scene(hass, floor_on=["sleep"], global_off=["sleep"])
    await _lamp(hass, scene.lamps["hall"], True)
    scene.calls.clear()
    await scene.sleep("hall")
    assert not scene.on("hall")
    assert scene.sent("turn_on", "hall") == 0
    assert sum(1 for s, _ in scene.calls if s == "turn_off") == 1


async def test_case_4_floor_beats_interior(hass) -> None:
    """Case 4 floor beats interior."""
    scene = await make_scene(hass, floor_on=["sleep"], interior_off=["sleep"])
    await scene.sleep("hall")
    assert scene.on("hall")
    assert scene.sent("turn_off", "hall") == 0


async def test_case_6_two_areas_with_a_shared_lamp_keep_first_come(hass) -> None:
    """With no claim the hierarchy changes nothing between normal Areas."""
    scene = await make_scene(hass, shared_lamp=True)
    await _motion(hass, scene.motion["hall"], STATE_ON)
    assert scene.on("hall")
    await _motion(hass, scene.motion["office"], STATE_ON)
    await _motion(hass, scene.motion["office"], STATE_OFF)
    assert scene.on("hall")  # hall still needs the shared lamp


async def test_case_7_nested_groups_are_claimed_per_physical_lamp(hass) -> None:
    """Case 7 nested groups are claimed per physical lamp."""
    scene = await make_scene(hass, floor_on=["sleep"], office_kind="nested")
    await scene.sleep("office")
    assert scene.on("office")
    flat = [t for _s, targets in scene.calls for t in targets]
    assert "light.nested_office" not in flat
    assert scene.lamps["office"] in flat


async def test_case_8_unknown_group_members_are_never_switched(hass) -> None:
    """Case 8 unknown group members are never switched."""
    scene = await make_scene(hass, floor_on=["sleep"], office_kind="ghost")
    await scene.sleep("hall")
    assert scene.on("hall")
    flat = [t for _s, targets in scene.calls for t in targets]
    assert "light.ghost" not in flat
    assert scene.trace(scene.floor_id, "membership_unresolved")


async def test_case_9_unavailable_lamp_is_skipped_then_switched_when_back(hass) -> None:
    """Case 9 unavailable lamp is skipped then switched when back."""
    scene = await make_scene(hass, floor_on=["sleep"])
    hass.states.async_set(scene.lamps["office"], STATE_UNAVAILABLE)
    await hass.async_block_till_done()
    await scene.sleep("hall")
    assert scene.on("hall")
    assert scene.sent("turn_on", "office") == 0
    assert scene.trace(scene.floor_id, "lamp_unavailable")
    hass.states.async_set(scene.lamps["office"], STATE_OFF)
    await hass.async_block_till_done()
    assert scene.on("office")


async def test_case_10_a_manual_choice_is_not_switched_back(hass) -> None:
    """Case 10 a manual choice is not switched back."""
    scene = await make_scene(hass, floor_off=["sleep"])
    await scene.sleep("hall")
    await _motion(hass, scene.motion["hall"], STATE_ON)
    from homeassistant.core import Context

    await hass.services.async_call(
        "light",
        "turn_on",
        {"entity_id": scene.lamps["hall"]},
        blocking=True,
        context=Context(parent_id="automation-1"),
    )
    await hass.async_block_till_done()
    assert scene.on("hall")
    scene.calls.clear()
    # An unrelated change re-evaluates the claims; the person's choice stays.
    await scene.sleep("office")
    await scene.sleep("office", False)
    assert scene.on("hall")
    assert scene.sent("turn_off", "hall") == 0


async def test_case_12_reload_rebuilds_claims_and_replays_nothing(hass) -> None:
    """Case 12 reload rebuilds claims and replays nothing."""
    scene = await make_scene(hass, floor_off=["sleep"])
    await scene.sleep("hall")
    scene.calls.clear()
    await _reload(hass, scene.entry)
    assert not any(s == "turn_on" for s, _ in scene.calls)
    assert hass.data[_META_CONTROL].active
    assert "light.lamp_hall" in hass.data[_META_CONTROL].holders()


async def test_case_13_removing_a_meta_area_ends_its_claims_silently(hass) -> None:
    """Case 13 removing a meta area ends its claims silently."""
    from custom_components.adaptive_areas.area_config import async_delete_area

    scene = await make_scene(hass, floor_on=["sleep"])
    await scene.sleep("hall")
    assert scene.on("hall")
    scene.calls.clear()
    assert await async_delete_area(hass, scene.floor_id) == {}
    await hass.async_block_till_done()
    assert not any(s == "turn_off" and len(t) > 1 for s, t in scene.calls)
    assert not hass.data[_META_CONTROL].holders()


async def test_case_14_simultaneous_requests_send_no_contradicting_calls(hass) -> None:
    """Case 14 simultaneous requests send no contradicting calls."""
    scene = await make_scene(hass, floor_off=["sleep"])
    hass.states.async_set("input_boolean.sleep_hall", STATE_ON)
    hass.states.async_set(scene.motion["hall"], STATE_ON, {"device_class": "motion"})
    await hass.async_block_till_done()
    assert not scene.on("hall")
    assert scene.sent("turn_on", "hall") == 0
    assert scene.sent("turn_off", "hall") <= 1


async def test_case_15_membership_change_during_control_drops_the_lamp(hass) -> None:
    """Case 15 membership change during control drops the lamp."""
    scene = await make_scene(hass, floor_off=["sleep"], office_kind="nested")
    await _lamp(hass, scene.lamps["office"], True)
    await scene.sleep("hall")
    assert not scene.on("office")
    await _lamp(hass, scene.lamps["office"], True)
    scene.calls.clear()
    hass.states.async_set("light.nested_office", STATE_OFF, {"entity_id": []})
    await hass.async_block_till_done()
    assert scene.on("office")  # no longer in scope: nothing switched it
    assert scene.lamps["office"] not in hass.data[_META_CONTROL].holders()


async def test_excluded_lamp_is_never_switched(hass) -> None:
    """Excluded lamp is never switched."""
    scene = await make_scene(
        hass, floor_on=["sleep"], floor_exclude=["light.lamp_office"]
    )
    await scene.sleep("hall")
    assert scene.on("hall") and not scene.on("office")


async def test_global_claim_works_with_global_entities_suspended(hass) -> None:
    """Global claim works with global entities suspended."""
    scene = await make_scene(
        hass, global_off=["sleep"], global_options={"global_entities_enabled": False}
    )
    await _lamp(hass, scene.lamps["hall"], True)
    await scene.sleep("hall")
    assert not scene.on("hall")


async def test_unload_releases_the_controller(hass) -> None:
    """Unload releases the controller."""
    scene = await make_scene(hass, floor_off=["sleep"])
    control = hass.data[_META_CONTROL]
    assert control.active
    await hass.config_entries.async_unload(scene.entry.entry_id)
    await hass.async_block_till_done()
    assert not control.active and not control.holders()
    assert control._unwatch is None


async def test_a_failed_meta_call_is_traced_and_not_retried(hass) -> None:
    """A service error is a trace entry, never a retry loop and never a crash."""
    from homeassistant.exceptions import HomeAssistantError

    scene = await make_scene(hass, floor_off=["sleep"])
    await _lamp(hass, scene.lamps["hall"], True)
    scene.calls.clear()

    async def _boom(call) -> None:
        raise HomeAssistantError("lamp offline")

    hass.services.async_register("light", "turn_off", _boom)
    await scene.sleep("hall")
    assert scene.sent("turn_off", "hall") == 1
    assert scene.trace(scene.floor_id, "action_failed")  # type: ignore[attr-defined]
    # A second, unrelated evaluation does not repeat the failed command.
    await scene.sleep("office")
    assert scene.sent("turn_off", "hall") == 1
