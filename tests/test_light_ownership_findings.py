"""Light ownership: unresolved groups, error fields and stored (legacy) conflicts.

NEGATIVE / SAFETY TESTS: every shared lamp here is an invalid configuration on purpose.

Rule (docs/DECISIONS.md): a save is refused only when it creates or worsens a conflict, or
adds lamps whose ownership cannot be verified. Stored conflicts never block independent
changes or repairs, and stay blocked at runtime. ``test_control_*`` tests prove the setup,
the others pin the rule.
"""

from __future__ import annotations

import logging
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
    CONF_ACCENT_LIGHTS,
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
)
from custom_components.adaptive_areas.helpers import light_ownership_runtime as runtime
from tests.const import MockAreaIds
from tests.helpers import init_integration, shutdown_integration
from tests.test_light import setup_entities_light_two  # noqa: F401
from tests.test_light_ownership_options import _entry, _flow
from tests.test_light_ownership_save import _area, _container, _light_groups

pytestmark = pytest.mark.usefixtures("entities_light_two")

LIGHT_A = "light.mock_light_1"
LIGHT_B = "light.mock_light_2"
LIGHT_C = "light.third_lamp"
LIGHT_D = "light.fourth_lamp"
KITCHEN = MockAreaIds.KITCHEN.value
LIVING = MockAreaIds.LIVING_ROOM.value
DINING = MockAreaIds.DINING_ROOM.value
BEDROOM = MockAreaIds.MASTER_BEDROOM.value


async def _native_group(hass: HomeAssistant, name: str, members: list[str]) -> str:
    """Create a real Home Assistant light group helper and return its entity id."""
    entry = MockConfigEntry(
        domain="group",
        title=name,
        options={
            "group_type": "light",
            "name": name,
            "entities": members,
            "hide_members": False,
            "all": False,
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return f"light.{name}"


async def _save(hass: HomeAssistant, area_id: str, groups: dict) -> tuple[dict, dict]:
    """Save light groups through the panel path; return (errors, placeholders)."""
    details: dict = {}
    errors = await async_update_area(
        hass,
        area_id,
        {CONF_ENABLED_FEATURES: {CONF_FEATURE_LIGHT_GROUPS: groups}},
        details,
    )
    await hass.async_block_till_done()
    return errors, details


async def _setup(
    hass: HomeAssistant, areas: dict[MockAreaIds, dict]
) -> MockConfigEntry:
    container = _container(
        {area.value: _area(area, groups) for area, groups in areas.items()}
    )
    await init_integration(hass, [container], areas=list(areas))
    for lamp in (LIGHT_C, LIGHT_D):
        hass.states.async_set(lamp, "off")
    return container


# A: unavailable native light group ----------------------------------------------


async def _kitchen_owns_a_living_empty(hass: HomeAssistant) -> MockConfigEntry:
    return await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {},
        },
    )


async def test_control_a_available_native_group_is_refused(hass) -> None:
    """The group reports its members: the hidden conflict is refused."""
    container = await _kitchen_owns_a_living_empty(hass)
    group = await _native_group(hass, "native_a", [LIGHT_A])
    try:
        assert hass.states.get(group).attributes["entity_id"] == [LIGHT_A]
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [group]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_ownership_conflict_overhead"}
    finally:
        await shutdown_integration(hass, [container])


async def test_expected_a_unavailable_native_group_is_not_saved(hass) -> None:
    """An unavailable group cannot be resolved, so the save must be refused."""
    container = await _kitchen_owns_a_living_empty(hass)
    group = await _native_group(hass, "native_a", [LIGHT_A])
    hass.states.async_set(LIGHT_A, "unavailable")
    await hass.async_block_till_done()
    try:
        state = hass.states.get(group)
        assert state.state == "unavailable"
        assert "entity_id" not in state.attributes
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [group]})
        assert errors, f"saved: {_light_groups(container, LIVING)}"
    finally:
        await shutdown_integration(hass, [container])


async def test_impact_a_recovery_blocks_both_areas(hass) -> None:
    """Inverted after the fix: nothing is saved, so recovery blocks no Area."""
    container = await _kitchen_owns_a_living_empty(hass)
    group = await _native_group(hass, "native_a", [LIGHT_A])
    kitchen_group = "light.adaptive_areas_light_groups_kitchen_overhead_lights"
    try:
        hass.states.async_set(LIGHT_A, "unavailable")
        await hass.async_block_till_done()
        errors, details = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [group]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_group_unresolved"}
        assert details[CONF_OVERHEAD_LIGHTS] == {"light": group, "area": ""}
        assert _light_groups(container, LIVING) == {}

        hass.states.async_set(LIGHT_A, "off")
        await hass.async_block_till_done()
        assert not runtime.group_is_blocked(hass, kitchen_group, [LIGHT_A])
        # Once readable, the same save is refused for the real reason.
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [group]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_ownership_conflict_overhead"}
    finally:
        await shutdown_integration(hass, [container])


# B: error field and placeholders -------------------------------------------------


async def test_control_b_direct_lamp_names_the_saved_field(hass) -> None:
    """A directly listed lamp puts the error on the group that lists it."""
    container = await _kitchen_owns_a_living_empty(hass)
    try:
        errors, _ = await _save(
            hass,
            LIVING,
            {CONF_OVERHEAD_LIGHTS: [LIGHT_B], CONF_SLEEP_LIGHTS: [LIGHT_A]},
        )
        assert list(errors) == [CONF_SLEEP_LIGHTS]
    finally:
        await shutdown_integration(hass, [container])


async def test_expected_b_lamp_inside_a_group_names_the_saved_field(hass) -> None:
    """The conflict sits in sleep_lights (through a group): the error belongs there."""
    container = await _kitchen_owns_a_living_empty(hass)
    group = await _native_group(hass, "native_a", [LIGHT_A])
    try:
        errors, _ = await _save(
            hass,
            LIVING,
            {CONF_OVERHEAD_LIGHTS: [LIGHT_B], CONF_SLEEP_LIGHTS: [group]},
        )
        assert errors == {CONF_SLEEP_LIGHTS: "light_ownership_conflict_overhead"}
    finally:
        await shutdown_integration(hass, [container])


async def test_expected_b_nested_owner_names_the_owning_area(hass) -> None:
    """The message must name the owning Area, also through a nested group."""
    container = await _setup(
        hass, {MockAreaIds.KITCHEN: {}, MockAreaIds.LIVING_ROOM: {}}
    )
    inner = await _native_group(hass, "native_inner", [LIGHT_A])
    outer = await _native_group(hass, "native_outer", [inner])
    try:
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: [outer]}))[0] == {}
        errors, details = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_ownership_conflict_overhead"}
        assert details[CONF_OVERHEAD_LIGHTS]["area"] == KITCHEN
    finally:
        await shutdown_integration(hass, [container])


# C: stored conflicts between other Areas ------------------------------------------


async def test_expected_c_unrelated_area_can_save_distinct_lights(hass) -> None:
    """Kitchen and living room share a lamp; the dining room uses its own lamp."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.DINING_ROOM: {},
        },
    )
    try:
        errors, details = await _save(hass, DINING, {CONF_OVERHEAD_LIGHTS: [LIGHT_C]})
        assert errors == {}, f"refused with {errors} {details}"
    finally:
        await shutdown_integration(hass, [container])


async def test_expected_c_unrelated_panel_edit_is_not_blocked(hass) -> None:
    """The panel sends the whole feature map on every save, also for non-light edits."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.DINING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_C]},
        },
    )
    try:
        features = dict(container.options[CONF_AREAS][DINING][CONF_ENABLED_FEATURES])
        errors = await async_update_area(
            hass,
            DINING,
            {"include_entities": ["sensor.after"], CONF_ENABLED_FEATURES: features},
        )
        await hass.async_block_till_done()
        assert errors == {}, f"refused with {errors}"
    finally:
        await shutdown_integration(hass, [container])


async def test_control_c_single_stored_conflict_can_be_repaired(hass) -> None:
    """With one stored conflict, removing the shared lamp from one Area is accepted."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
        },
    )
    try:
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_B]})
        assert errors == {}
        assert runtime.runtime_ownership_conflicts(hass) == []
    finally:
        await shutdown_integration(hass, [container])


async def test_expected_c_two_stored_conflicts_can_be_repaired_one_by_one(hass) -> None:
    """Two independent stored conflicts: the user must be able to fix them in turn."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.DINING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_C]},
            MockAreaIds.MASTER_BEDROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_C]},
        },
    )
    try:
        # Try every single-Area repair: each removes the shared lamp from one Area.
        results = {}
        for area_id, replacement in (
            (KITCHEN, LIGHT_B),
            (LIVING, LIGHT_B),
            (DINING, LIGHT_D),
            (BEDROOM, LIGHT_D),
        ):
            errors, _ = await _save(
                hass, area_id, {CONF_OVERHEAD_LIGHTS: [replacement]}
            )
            results[area_id] = errors
            if not errors:
                break
        assert {} in results.values(), f"every repair refused: {results}"
    finally:
        await shutdown_integration(hass, [container])


async def test_control_c_disabling_the_feature_is_a_way_out(hass) -> None:
    """A save without the light group feature is not checked and removes one conflict."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.DINING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_C]},
            MockAreaIds.MASTER_BEDROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_C]},
        },
    )
    try:
        errors = await async_update_area(hass, LIVING, {CONF_ENABLED_FEATURES: {}})
        await hass.async_block_till_done()
        assert errors == {}
        assert [c.light for c in runtime.runtime_ownership_conflicts(hass)] == [LIGHT_C]
    finally:
        await shutdown_integration(hass, [container])


async def test_expected_c_unknown_lamp_elsewhere_does_not_block(hass) -> None:
    """A vanished lamp of another Area controls nothing: it blocks no other Area."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: ["light.gone"]},
            MockAreaIds.DINING_ROOM: {},
        },
    )
    try:
        errors, details = await _save(hass, DINING, {CONF_OVERHEAD_LIGHTS: [LIGHT_C]})
        assert errors == {}, f"refused with {errors} {details}"
    finally:
        await shutdown_integration(hass, [container])


# Unresolved groups ----------------------------------------------------------------


async def test_unavailable_yaml_group_without_unique_id_is_not_saved(hass) -> None:
    """A YAML group has no registry entry; the loaded group platform identifies it."""
    container = await _kitchen_owns_a_living_empty(hass)
    await hass.data[DATA_COMPONENT].async_setup_platform(
        "group", {"platform": "group", "name": "yaml_group", "entities": [LIGHT_A]}
    )
    await hass.async_block_till_done()
    group = "light.yaml_group"
    hass.states.async_set(LIGHT_A, "unavailable")
    await hass.async_block_till_done()
    try:
        assert er.async_get(hass).async_get(group) is None
        assert "entity_id" not in hass.states.get(group).attributes
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [group]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_group_unresolved"}
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize(
    ("platform", "translation_key", "unresolved"),
    [
        ("group", None, True),
        ("adaptive_areas", None, True),
        ("hue", "hue_grouped_light", True),
        ("hue", None, False),
        ("zha", None, False),
    ],
)
async def test_which_stateful_entities_count_as_unreadable_groups(
    hass, platform, translation_key, unresolved
) -> None:
    """Only platforms known to be groups are unresolved without member list."""
    container = await _setup(hass, {MockAreaIds.LIVING_ROOM: {}})
    entity_id = (
        er.async_get(hass)
        .async_get_or_create(
            "light",
            platform,
            "probe",
            suggested_object_id="probe",
            translation_key=translation_key,
        )
        .entity_id
    )
    hass.states.async_set(entity_id, "unavailable")
    try:
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [entity_id]})
        expected = {CONF_OVERHEAD_LIGHTS: "light_group_unresolved"}
        assert errors == (expected if unresolved else {})
    finally:
        await shutdown_integration(hass, [container])


async def test_stored_unreadable_group_blocks_only_new_members(hass) -> None:
    """Edits, re-saves and removals pass; adding a lamp cannot be verified."""
    container = await _setup(
        hass, {MockAreaIds.KITCHEN: {}, MockAreaIds.LIVING_ROOM: {}}
    )
    group = await _native_group(hass, "native_a", [LIGHT_A])
    try:
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: [group]}))[0] == {}
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_B]}))[0] == {}
        hass.states.async_set(LIGHT_A, "unavailable")
        await hass.async_block_till_done()

        errors = await async_update_area(
            hass, LIVING, {"include_entities": ["sensor.after"]}
        )
        assert errors == {}
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: [group]}))[0] == {}

        errors, details = await _save(
            hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_B, LIGHT_C]}
        )
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_group_unresolved"}
        assert details[CONF_OVERHEAD_LIGHTS]["light"] == group
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: []}))[0] == {}
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: []}))[0] == {}
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_C]}))[0] == {}
    finally:
        await shutdown_integration(hass, [container])


async def test_missing_group_member_is_refused_until_it_exists(hass) -> None:
    """A member without state and registry entry cannot be verified."""
    container = await _setup(hass, {MockAreaIds.LIVING_ROOM: {}})
    group = await _native_group(hass, "native_a", [LIGHT_B, "light.later"])
    try:
        errors, details = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [group]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_entity_unknown"}
        assert details[CONF_OVERHEAD_LIGHTS]["light"] == "light.later"
        hass.states.async_set("light.later", "off")
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [group]}))[0] == {}
    finally:
        await shutdown_integration(hass, [container])


async def test_unavailable_group_nested_in_a_readable_group_is_refused(hass) -> None:
    """The inner group hides its members although the outer group lists it."""
    container = await _setup(hass, {MockAreaIds.LIVING_ROOM: {}})
    inner = await _native_group(hass, "native_inner", [LIGHT_A])
    outer = await _native_group(hass, "native_outer", [inner, LIGHT_B])
    hass.states.async_set(LIGHT_A, "unavailable")
    await hass.async_block_till_done()
    try:
        assert hass.states.get(outer).attributes["entity_id"] == [inner, LIGHT_B]
        errors, details = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [outer]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_group_unresolved"}
        assert details[CONF_OVERHEAD_LIGHTS]["light"] == inner
    finally:
        await shutdown_integration(hass, [container])


async def test_stored_unreadable_group_is_diagnosed_once(
    hass, monkeypatch, caplog
) -> None:
    """The runtime check reports a stored group whose members cannot be read."""
    monkeypatch.setattr(runtime, "_REPORTED", set())
    caplog.set_level(logging.WARNING)
    container = await _setup(hass, {MockAreaIds.KITCHEN: {}})
    group = await _native_group(hass, "native_a", [LIGHT_A])
    try:
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: [group]}))[0] == {}
        hass.states.async_set(LIGHT_A, "unavailable")
        await hass.async_block_till_done()
        caplog.clear()
        runtime.conflicted_lights(hass)
        runtime.conflicted_lights(hass)
        found = [r for r in caplog.records if "cannot be verified" in r.getMessage()]
        assert len(found) == 1
        assert group in found[0].getMessage()
    finally:
        await shutdown_integration(hass, [container])


# New, unchanged, worsened and repaired conflicts ------------------------------------


async def _shared(hass: HomeAssistant) -> MockConfigEntry:
    """Kitchen and living room share LIGHT_A; the dining room is free."""
    return await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.DINING_ROOM: {},
        },
    )


@pytest.mark.parametrize(
    ("area_id", "groups", "field"),
    [
        (DINING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}, CONF_OVERHEAD_LIGHTS),
        (
            LIVING,
            {CONF_OVERHEAD_LIGHTS: [LIGHT_A], CONF_SLEEP_LIGHTS: [LIGHT_A]},
            CONF_SLEEP_LIGHTS,
        ),
        (LIVING, {CONF_ACCENT_LIGHTS: [LIGHT_A]}, CONF_ACCENT_LIGHTS),
    ],
    ids=["third_area_joins", "second_group_added", "moved_between_groups"],
)
async def test_worsening_a_stored_conflict_is_refused(
    hass, area_id, groups, field
) -> None:
    """A new place that controls the shared lamp is refused on the changed field."""
    container = await _shared(hass)
    try:
        before = _light_groups(container, area_id)
        errors, _ = await _save(hass, area_id, groups)
        assert list(errors) == [field]
        assert errors[field].startswith("light_ownership_conflict_")
        assert _light_groups(container, area_id) == before
    finally:
        await shutdown_integration(hass, [container])


async def test_involved_area_keeps_saving_independent_settings(hass) -> None:
    """Unchanged conflict: other settings and conflict-free groups save; still blocked."""
    container = await _shared(hass)
    try:
        features = dict(container.options[CONF_AREAS][LIVING][CONF_ENABLED_FEATURES])
        errors = await async_update_area(
            hass,
            LIVING,
            {"include_entities": ["sensor.after"], CONF_ENABLED_FEATURES: features},
        )
        assert errors == {}
        errors, _ = await _save(
            hass,
            LIVING,
            {CONF_OVERHEAD_LIGHTS: [LIGHT_A], CONF_SLEEP_LIGHTS: [LIGHT_C]},
        )
        assert errors == {}
        assert [c.light for c in runtime.runtime_ownership_conflicts(hass)] == [LIGHT_A]
        assert runtime.group_is_blocked(hass, "light.any_group", [LIGHT_A])
    finally:
        await shutdown_integration(hass, [container])


async def test_partial_repair_of_two_conflicts(hass) -> None:
    """One of two shared lamps can be removed; the other one stays blocked."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A, LIGHT_C]},
            MockAreaIds.LIVING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A, LIGHT_C]},
        },
    )
    try:
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_C]})
        assert errors == {}
        assert [c.light for c in runtime.runtime_ownership_conflicts(hass)] == [LIGHT_C]
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: []}))[0] == {}
        assert runtime.runtime_ownership_conflicts(hass) == []
    finally:
        await shutdown_integration(hass, [container])


# Other save paths ------------------------------------------------------------------


@pytest.mark.parametrize("shared", [True, False])
async def test_creating_an_area_checks_ownership(hass, shared) -> None:
    """A new Area must not create a conflict either."""
    container = await _kitchen_owns_a_living_empty(hass)
    ar.async_get(hass).async_create("Office")
    lamp = LIGHT_A if shared else LIGHT_B
    details: dict = {}
    try:
        with patch(
            "custom_components.adaptive_areas.area_config.async_wait_for_entry_reload",
            new_callable=AsyncMock,
        ):
            entry, errors = await async_create_area(
                hass,
                "office",
                {
                    CONF_ENABLED_FEATURES: {
                        CONF_FEATURE_LIGHT_GROUPS: {CONF_SLEEP_LIGHTS: [lamp]}
                    }
                },
                details,
            )
        await hass.async_block_till_done()
        if shared:
            assert entry is None
            assert errors == {CONF_SLEEP_LIGHTS: "light_ownership_conflict_overhead"}
            assert details[CONF_SLEEP_LIGHTS] == {"light": LIGHT_A, "area": KITCHEN}
            assert "office" not in container.options[CONF_AREAS]
        else:
            assert errors == {}
            assert "office" in container.options[CONF_AREAS]
    finally:
        await shutdown_integration(hass, [container])


async def test_options_flow_names_the_changed_field_and_ignores_foreign_conflicts(
    hass,
) -> None:
    """Options flow: same field rule, and a conflict of other entries does not block."""
    kitchen = _entry(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
    living = _entry(MockAreaIds.LIVING_ROOM, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
    dining = _entry(MockAreaIds.DINING_ROOM, {})
    entries = [kitchen, living, dining]
    await init_integration(
        hass,
        entries,
        areas=[
            MockAreaIds.KITCHEN,
            MockAreaIds.LIVING_ROOM,
            MockAreaIds.DINING_ROOM,
        ],
    )
    hass.states.async_set(LIGHT_C, "off")
    group = await _native_group(hass, "native_a", [LIGHT_A])
    try:
        flow = await _flow(hass, dining)
        result = await flow.async_step_feature_conf_light_groups(
            {CONF_OVERHEAD_LIGHTS: [LIGHT_C], CONF_SLEEP_LIGHTS: [group]}
        )
        assert result["errors"] == {
            CONF_SLEEP_LIGHTS: "light_ownership_conflict_overhead"
        }
        flow = await _flow(hass, dining)
        result = await flow.async_step_feature_conf_light_groups(
            {CONF_OVERHEAD_LIGHTS: [LIGHT_C]}
        )
        assert not result.get("errors")
    finally:
        await shutdown_integration(hass, entries)


# D: recurring conflict -------------------------------------------------------------


def _stored_conflict(hass: HomeAssistant) -> MockConfigEntry:
    entry = _container(
        {
            KITCHEN: _area(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}),
            LIVING: _area(MockAreaIds.LIVING_ROOM, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}),
        }
    )
    entry.add_to_hass(hass)
    return entry


def _conflict_fix_conflict(hass: HomeAssistant) -> list[bool]:
    """Conflict, repaired, same conflict again; return the blocked state of each step."""
    entry = _stored_conflict(hass)
    broken = dict(entry.options)
    fixed = {
        CONF_AREAS: {
            **broken[CONF_AREAS],
            LIVING: _area(MockAreaIds.LIVING_ROOM, {}),
        }
    }
    blocked = []
    for options in (broken, fixed, broken):
        hass.config_entries.async_update_entry(entry, options=options)
        blocked.append(runtime.group_is_blocked(hass, "light.any_group", [LIGHT_A]))
    return blocked


async def test_control_d_recurring_conflict_is_blocked_again(hass, monkeypatch) -> None:
    """Enforcement and the live flag used by the dashboard follow every change."""
    monkeypatch.setattr(runtime, "_REPORTED", set())
    assert _conflict_fix_conflict(hass) == [True, False, True]


async def test_expected_d_recurring_conflict_is_logged_again(
    hass, monkeypatch, caplog
) -> None:
    """A conflict that returns after a repair is a new event for the log."""
    monkeypatch.setattr(runtime, "_REPORTED", set())
    caplog.set_level(logging.WARNING)
    _conflict_fix_conflict(hass)
    warnings = [r for r in caplog.records if "Light ownership conflict" in r.message]
    assert len(warnings) == 2, f"logged {len(warnings)} time(s)"
