"""Light ownership product decisions for PR #18: allowed and forbidden saves.

NEGATIVE / SAFETY TESTS: every shared lamp here is an invalid configuration on purpose.

Top safety rule: two Areas must never control one physical lamp automatically.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.light import DATA_COMPONENT
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_update_area,
)
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_EXCLUDE_ENTITIES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
    CONF_TASK_LIGHTS,
)
from custom_components.adaptive_areas.helpers import light_ownership_runtime as runtime
from custom_components.adaptive_areas.helpers.light_ownership import (
    new_ownership_conflicts,
)
from tests.const import MockAreaIds
from tests.helpers import init_integration, shutdown_integration
from tests.test_area_crud import _call
from tests.test_light import setup_entities_light_two  # noqa: F401
from tests.test_light_ownership_findings import (
    DINING,
    KITCHEN,
    LIGHT_A,
    LIGHT_B,
    LIGHT_C,
    LIVING,
    _native_group,
    _save,
    _setup,
)
from tests.test_light_ownership_options import _entry, _flow
from tests.test_light_ownership_save import _light_groups

pytestmark = pytest.mark.usefixtures("entities_light_two")

CONFLICT = "light_ownership_conflict_overhead"
UNRESOLVED = "light_group_unresolved"


def _registered(
    hass: HomeAssistant,
    platform: str,
    unique_id: str,
    *,
    state: str | None = "off",
    **kwargs,
) -> str:
    """Register a light entity without any loaded entity object behind it."""
    entity_id = (
        er.async_get(hass)
        .async_get_or_create(
            "light", platform, unique_id, suggested_object_id=unique_id, **kwargs
        )
        .entity_id
    )
    if state is not None:
        hass.states.async_set(entity_id, state)
    return entity_id


def _ghost_group(hass: HomeAssistant) -> str:
    """Return a light group whose membership no source can tell."""
    return _registered(hass, "group", "ghost_group", state="unavailable")


async def _kitchen_and_living(
    hass: HomeAssistant, kitchen: list[str]
) -> MockConfigEntry:
    return await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: kitchen},
            MockAreaIds.LIVING_ROOM: {},
        },
    )


async def _unavailable(hass: HomeAssistant, *entity_ids: str) -> None:
    for entity_id in entity_ids:
        hass.states.async_set(entity_id, "unavailable")
    await hass.async_block_till_done()


# Unreadable state, membership provable ---------------------------------------------


@pytest.mark.parametrize("unload_helper", [False, True], ids=["loaded", "unloaded"])
async def test_declared_members_decide_while_a_group_is_unavailable(
    hass, unload_helper
) -> None:
    """A foreign lamp is provably free, a member of the group is a provable conflict."""
    container = await _kitchen_and_living(hass, [])
    group = await _native_group(hass, "native_a", [LIGHT_A])
    try:
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: [group]}))[0] == {}
        await _unavailable(hass, LIGHT_A)
        if unload_helper:
            # Only the stored helper options still know the members.
            helper = hass.config_entries.async_entries("group")[0]
            assert await hass.config_entries.async_unload(helper.entry_id)
            await hass.async_block_till_done()
            assert hass.data[DATA_COMPONENT].get_entity(group) is None
        assert "entity_id" not in hass.states.get(group).attributes

        errors, details = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
        assert errors == {CONF_OVERHEAD_LIGHTS: CONFLICT}
        assert details[CONF_OVERHEAD_LIGHTS] == {"light": LIGHT_A, "area": KITCHEN}
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_B]}))[0] == {}
    finally:
        await shutdown_integration(hass, [container])


async def test_runtime_blocks_a_lamp_shared_through_an_unavailable_group(hass) -> None:
    """A stored hidden conflict is blocked although the group state has no members."""
    container = await _setup(
        hass, {MockAreaIds.KITCHEN: {}, MockAreaIds.LIVING_ROOM: {}}
    )
    group = await _native_group(hass, "native_a", [LIGHT_A])
    areas = dict(container.options[CONF_AREAS])
    for area_id, lamp in ((KITCHEN, group), (LIVING, LIGHT_A)):
        areas[area_id] = {
            **areas[area_id],
            CONF_ENABLED_FEATURES: {
                CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [lamp]}
            },
        }
    await _unavailable(hass, LIGHT_A)
    try:
        with patch.object(hass.config_entries, "async_reload", new_callable=AsyncMock):
            hass.config_entries.async_update_entry(
                container, options={**container.options, CONF_AREAS: areas}
            )
            await hass.async_block_till_done()
        assert [c.light for c in runtime.runtime_ownership_conflicts(hass)] == [LIGHT_A]
        assert runtime.group_is_blocked(hass, group, [group])
    finally:
        await shutdown_integration(hass, [container])


# Membership not determinable --------------------------------------------------------


async def test_unknown_membership_elsewhere_keeps_other_changes_possible(hass) -> None:
    """Edits, unchanged re-saves, moves and removals work; additions do not."""
    ghost = _ghost_group(hass)
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [ghost]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_B]},
        },
    )
    hass.states.async_set(ghost, "unavailable")
    try:
        errors = await async_update_area(
            hass, LIVING, {"include_entities": ["sensor.after"]}
        )
        assert errors == {}
        assert (await _save(hass, LIVING, {CONF_SLEEP_LIGHTS: [LIGHT_B]}))[0] == {}
        errors, details = await _save(
            hass, LIVING, {CONF_SLEEP_LIGHTS: [LIGHT_B, LIGHT_A]}
        )
        assert errors == {CONF_SLEEP_LIGHTS: UNRESOLVED}
        assert details[CONF_SLEEP_LIGHTS]["light"] == ghost
        assert (await _save(hass, LIVING, {CONF_SLEEP_LIGHTS: []}))[0] == {}
    finally:
        await shutdown_integration(hass, [container])


async def test_recovery_makes_the_membership_decidable_again(hass) -> None:
    """Once the group reports members, free lamps pass and members are conflicts."""
    ghost = _ghost_group(hass)
    container = await _kitchen_and_living(hass, [ghost])
    hass.states.async_set(ghost, "unavailable")
    try:
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_B]})
        assert errors == {CONF_OVERHEAD_LIGHTS: UNRESOLVED}
        hass.states.async_set(ghost, "off", {"entity_id": [LIGHT_A]})
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
        assert errors == {CONF_OVERHEAD_LIGHTS: CONFLICT}
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_B]}))[0] == {}
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize(
    ("lamp", "allowed"),
    [("plain", True), ("other_bridge", True), ("same_bridge", False)],
)
async def test_hue_room_can_only_hide_lamps_of_its_own_bridge(
    hass, lamp, allowed
) -> None:
    """An unreadable Hue room cannot contain lamps of another integration or bridge."""
    bridge = MockConfigEntry(domain="hue")
    other = MockConfigEntry(domain="hue")
    bridge.add_to_hass(hass)
    other.add_to_hass(hass)
    room = _registered(
        hass,
        "hue",
        "room",
        state="unavailable",
        config_entry=bridge,
        translation_key="hue_grouped_light",
    )
    lamps = {
        "plain": LIGHT_B,
        "other_bridge": _registered(hass, "hue", "far", config_entry=other),
        "same_bridge": _registered(hass, "hue", "near", config_entry=bridge),
    }
    container = await _kitchen_and_living(hass, [room])
    hass.states.async_set(room, "unavailable")
    try:
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [lamps[lamp]]})
        assert errors == ({} if allowed else {CONF_OVERHEAD_LIGHTS: UNRESOLVED})
    finally:
        await shutdown_integration(hass, [container])


async def test_an_empty_member_list_of_an_unloaded_object_is_no_proof(hass) -> None:
    """No declared members means unknown, never "contains nothing"."""
    ghost = _ghost_group(hass)
    container = await _kitchen_and_living(hass, [ghost])
    hass.states.async_set(ghost, "unavailable")
    entity = AsyncMock()
    entity.extra_state_attributes = {"entity_id": []}
    try:
        with patch.object(hass.data[DATA_COMPONENT], "get_entity", return_value=entity):
            errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_B]})
        assert errors == {CONF_OVERHEAD_LIGHTS: UNRESOLVED}
    finally:
        await shutdown_integration(hass, [container])


# Moving lamps between groups ---------------------------------------------------------


@pytest.mark.parametrize("conflicted", [False, True], ids=["free", "shared"])
async def test_move_to_another_group_of_the_same_area_in_one_save(
    hass, conflicted
) -> None:
    """The end state counts: one group before, one group after, no new Area."""
    areas = {
        MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
        MockAreaIds.LIVING_ROOM: (
            {CONF_OVERHEAD_LIGHTS: [LIGHT_A]} if conflicted else {}
        ),
    }
    container = await _setup(hass, areas)
    try:
        errors, _ = await _save(
            hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: [], CONF_TASK_LIGHTS: [LIGHT_A]}
        )
        assert errors == {}
        assert _light_groups(container, KITCHEN)[CONF_TASK_LIGHTS] == [LIGHT_A]
        blocked = runtime.group_is_blocked(hass, "light.any_group", [LIGHT_A])
        assert blocked is conflicted
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize("conflicted", [False, True], ids=["free", "shared"])
async def test_an_additional_group_membership_is_refused(hass, conflicted) -> None:
    """Keeping the old group and adding a second one adds competing control."""
    areas = {
        MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
        MockAreaIds.LIVING_ROOM: (
            {CONF_OVERHEAD_LIGHTS: [LIGHT_A]} if conflicted else {}
        ),
    }
    container = await _setup(hass, areas)
    try:
        errors, _ = await _save(
            hass,
            KITCHEN,
            {CONF_OVERHEAD_LIGHTS: [LIGHT_A], CONF_TASK_LIGHTS: [LIGHT_A]},
        )
        assert list(errors) == [CONF_TASK_LIGHTS]
    finally:
        await shutdown_integration(hass, [container])


async def test_transfer_between_areas_needs_removal_first(hass) -> None:
    """Saves change one Area: adding before removing would create a conflict."""
    container = await _kitchen_and_living(hass, [LIGHT_A])
    try:
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
        assert errors == {CONF_OVERHEAD_LIGHTS: CONFLICT}
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: []}))[0] == {}
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}))[0] == {}
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize(
    ("after", "refused"),
    [
        (["a#task", "b#overhead"], False),
        (["a#overhead"], False),
        (["a#overhead", "a#task", "b#overhead"], True),
        (["a#overhead", "c#overhead"], True),
        (["a#overhead", "a#task"], True),
    ],
    ids=["moved", "repaired", "extra_group", "area_swapped", "area_traded_for_group"],
)
def test_new_conflicts_are_judged_per_area_and_group_count(after, refused) -> None:
    """No new Area and no Area with more places than before."""

    def snapshot(units: list[str]) -> dict:
        return {unit: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]} for unit in units}

    before = snapshot(["a#overhead", "b#overhead"])
    assert bool(new_ownership_conflicts(before, snapshot(after))) is refused


# Unknown, unavailable and stateless lamps --------------------------------------------


async def test_a_stored_unknown_id_cannot_be_assigned_a_second_time(hass) -> None:
    """The identical entity id is a conflict even without any state."""
    container = await _kitchen_and_living(hass, ["light.gone"])
    try:
        errors, details = await _save(
            hass, LIVING, {CONF_OVERHEAD_LIGHTS: ["light.gone"]}
        )
        assert errors == {CONF_OVERHEAD_LIGHTS: CONFLICT}
        assert details[CONF_OVERHEAD_LIGHTS]["area"] == KITCHEN
    finally:
        await shutdown_integration(hass, [container])


async def test_new_lamps_by_what_home_assistant_knows_about_them(hass) -> None:
    """Unavailable is fine, unknown is refused, registered without state is unverified."""
    container = await _kitchen_and_living(hass, [])
    unavailable = _registered(hass, "zha", "sleeping", state="unavailable")
    stateless = _registered(hass, "zha", "silent", state=None)
    try:
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [unavailable]}))[
            0
        ] == {}
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: ["light.nope"]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_entity_unknown"}
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [stateless]})
        assert errors == {CONF_OVERHEAD_LIGHTS: UNRESOLVED}
    finally:
        await shutdown_integration(hass, [container])


# Every save path ---------------------------------------------------------------------


async def test_area_without_light_groups_is_created_despite_stored_conflicts(
    hass,
) -> None:
    """Creation without light groups is never an ownership question."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
        },
    )
    ar.async_get(hass).async_create("Office")
    try:
        with patch(
            "custom_components.adaptive_areas.area_config.async_wait_for_entry_reload",
            new_callable=AsyncMock,
        ):
            _entry_, errors = await async_create_area(hass, "office", {})
        assert errors == {}
        assert "office" in container.options[CONF_AREAS]
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize(("lamp", "refused"), [(LIGHT_A, True), (LIGHT_B, False)])
async def test_websocket_create_and_update_apply_the_same_rule(
    hass, lamp, refused
) -> None:
    """Both WebSocket commands return the same errors and placeholders."""
    container = await _kitchen_and_living(hass, [LIGHT_A])
    ar.async_get(hass).async_create("Office")
    options = {
        CONF_ENABLED_FEATURES: {
            CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [lamp]}
        }
    }
    try:
        with patch(
            "custom_components.adaptive_areas.area_config.async_wait_for_entry_reload",
            new_callable=AsyncMock,
        ):
            updated = await _call(
                hass, "adaptive_areas/update_area", area_id=LIVING, options=options
            )
            if not refused:
                # The lamp now belongs to the living room: free it for the new Area.
                await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: []})
            created = await _call(
                hass, "adaptive_areas/create_area", area_id="office", options=options
            )
        for result in (updated, created):
            assert result["ok"] is not refused
            if refused:
                assert result["errors"] == {CONF_OVERHEAD_LIGHTS: CONFLICT}
                assert result["details"][CONF_OVERHEAD_LIGHTS] == {
                    "light": LIGHT_A,
                    "area": KITCHEN,
                }
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize(
    ("lamp", "expected"),
    [(LIGHT_A, CONFLICT), (LIGHT_B, None), ("light.nope", "light_entity_unknown")],
)
async def test_options_flow_applies_the_same_rule(hass, lamp, expected) -> None:
    """The options flow refuses and accepts exactly like the panel."""
    kitchen = _entry(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
    living = _entry(MockAreaIds.LIVING_ROOM, {})
    entries = [kitchen, living]
    await init_integration(
        hass, entries, areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    )
    try:
        flow = await _flow(hass, living)
        result = await flow.async_step_feature_conf_light_groups(
            {CONF_OVERHEAD_LIGHTS: [lamp]}
        )
        errors = result.get("errors") or {}
        assert errors == ({CONF_OVERHEAD_LIGHTS: expected} if expected else {})
    finally:
        await shutdown_integration(hass, entries)


# Excluded lamps --------------------------------------------------------------------


async def _nested_with_excluded_lamp(hass: HomeAssistant) -> str:
    inner = await _native_group(hass, "native_inner", [LIGHT_A])
    outer = await _native_group(hass, "native_outer", [inner, LIGHT_B])
    await _unavailable(hass, LIGHT_A, LIGHT_B)
    assert "entity_id" not in hass.states.get(outer).attributes
    return outer


async def test_excluded_lamp_is_found_inside_unavailable_nested_groups(hass) -> None:
    """The runtime does not control such a group, as when it is available."""
    container = await _setup(hass, {MockAreaIds.DINING_ROOM: {}})
    outer = await _nested_with_excluded_lamp(hass)
    try:
        assert runtime.excluded_members_by_group(hass, [outer], [LIGHT_A]) == {
            outer: [LIGHT_A]
        }
        assert runtime.excluded_members_by_group(hass, [outer], [LIGHT_C]) == {}
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize("create", [True, False], ids=["create", "update"])
async def test_saving_a_group_with_an_excluded_lamp_is_refused(hass, create) -> None:
    """Creation applies the excluded lamp rule like an update."""
    container = await _setup(hass, {MockAreaIds.DINING_ROOM: {}})
    outer = await _nested_with_excluded_lamp(hass)
    ar.async_get(hass).async_create("Office")
    updates = {
        CONF_EXCLUDE_ENTITIES: [LIGHT_A],
        CONF_ENABLED_FEATURES: {
            CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [outer]}
        },
    }
    try:
        with patch(
            "custom_components.adaptive_areas.area_config.async_wait_for_entry_reload",
            new_callable=AsyncMock,
        ):
            if create:
                _created, errors = await async_create_area(hass, "office", updates)
                assert "office" not in container.options[CONF_AREAS]
            else:
                errors = await async_update_area(hass, DINING, updates)
        assert LIGHT_A in errors[CONF_ENABLED_FEATURES]
    finally:
        await shutdown_integration(hass, [container])
