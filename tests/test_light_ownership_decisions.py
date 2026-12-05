"""Product decisions of 2026-12-05: the user's light configuration is authoritative.

Shared lamps and unknown group members never refuse a save. Known excluded lamps are only
refused when a save newly reaches them. How shared lamps are switched is tested in test_light_ownership_runtime.py.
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
    CONF_TYPE,
)
from custom_components.adaptive_areas.helpers import light_ownership_runtime as runtime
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
from tests.test_light_ownership_save import _light_groups, _shared_lamps

pytestmark = pytest.mark.usefixtures("entities_light_two")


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


# Shared lamps -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "groups",
    [
        {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
        {CONF_OVERHEAD_LIGHTS: [], CONF_TASK_LIGHTS: [LIGHT_A]},
        {CONF_OVERHEAD_LIGHTS: [LIGHT_A], CONF_TASK_LIGHTS: [LIGHT_A]},
        {CONF_SLEEP_LIGHTS: [LIGHT_A, LIGHT_B], CONF_TASK_LIGHTS: [LIGHT_A]},
    ],
    ids=["kept", "moved", "extra_group", "two_groups_and_more"],
)
@pytest.mark.parametrize("shared", [False, True], ids=["free", "shared"])
async def test_an_area_can_be_regrouped_in_one_save(hass, groups, shared) -> None:
    """Moving and adding group memberships needs no intermediate save."""
    container = await _setup(
        hass,
        {
            MockAreaIds.KITCHEN: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]},
            MockAreaIds.LIVING_ROOM: (
                {CONF_OVERHEAD_LIGHTS: [LIGHT_A]} if shared else {}
            ),
        },
    )
    try:
        assert (await _save(hass, KITCHEN, groups))[0] == {}
        stored = _light_groups(container, KITCHEN)
        assert {key: stored[key] for key in groups} == groups
    finally:
        await shutdown_integration(hass, [container])


async def test_declared_members_are_still_recognised_while_unavailable(hass) -> None:
    """Resolution stays useful: sharing through an unavailable helper is known."""
    container = await _kitchen_and_living(hass, [])
    group = await _native_group(hass, "native_a", [LIGHT_A])
    try:
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: [group]}))[0] == {}
        await _unavailable(hass, LIGHT_A)
        helper = hass.config_entries.async_entries("group")[0]
        assert await hass.config_entries.async_unload(helper.entry_id)
        await hass.async_block_till_done()
        assert hass.data[DATA_COMPONENT].get_entity(group) is None

        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}))[0] == {}
        assert _shared_lamps(hass) == [LIGHT_A]
    finally:
        await shutdown_integration(hass, [container])


async def test_removing_the_sharing_survives_a_reload(hass) -> None:
    """Share, reload, then remove one Area from the stored configuration."""
    container = await _kitchen_and_living(hass, [LIGHT_A])
    try:
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}))[0] == {}
        assert await hass.config_entries.async_reload(container.entry_id)
        await hass.async_block_till_done()
        assert _shared_lamps(hass) == [LIGHT_A]

        areas = dict(container.options[CONF_AREAS])
        areas.pop(LIVING)
        hass.config_entries.async_update_entry(
            container, options={**container.options, CONF_AREAS: areas}
        )
        await hass.async_block_till_done()
        assert _shared_lamps(hass) == []
        assert _light_groups(container, KITCHEN)[CONF_OVERHEAD_LIGHTS] == [LIGHT_A]
    finally:
        await shutdown_integration(hass, [container])


# Unknown membership -------------------------------------------------------------------


@pytest.mark.parametrize("create", [True, False], ids=["create", "update"])
async def test_a_group_with_unknown_members_is_saved(hass, create) -> None:
    """Creating and editing accept a group whose members nobody can tell."""
    ghost = _ghost_group(hass)
    container = await _kitchen_and_living(hass, [LIGHT_A])
    hass.states.async_set(ghost, "unavailable")
    ar.async_get(hass).async_create("Office")
    updates = {
        CONF_ENABLED_FEATURES: {
            CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [ghost, LIGHT_A]}
        }
    }
    try:
        with patch(
            "custom_components.adaptive_areas.area_config.async_wait_for_entry_reload",
            new_callable=AsyncMock,
        ):
            if create:
                _created, errors = await async_create_area(hass, "office", updates)
            else:
                errors = await async_update_area(hass, LIVING, updates)
        assert errors == {}
    finally:
        await shutdown_integration(hass, [container])


async def test_unknown_membership_never_blocks_other_changes(hass) -> None:
    """With a stored unreadable group every other change stays possible."""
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
        groups = {CONF_SLEEP_LIGHTS: [LIGHT_B, LIGHT_A]}
        assert (await _save(hass, LIVING, groups))[0] == {}
        assert _shared_lamps(hass) == []
    finally:
        await shutdown_integration(hass, [container])


async def test_recovery_reveals_the_members_again(hass) -> None:
    """Once the group reports members, a shared lamp is recognised."""
    ghost = _ghost_group(hass)
    container = await _kitchen_and_living(hass, [ghost])
    hass.states.async_set(ghost, "unavailable")
    try:
        assert (await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}))[0] == {}
        assert _shared_lamps(hass) == []
        hass.states.async_set(ghost, "off", {"entity_id": [LIGHT_A]})
        assert _shared_lamps(hass) == [LIGHT_A]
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
            assert runtime.physical_lamps(hass, [ghost]) == {ghost}
    finally:
        await shutdown_integration(hass, [container])


# Unknown, unavailable and stateless lamps ---------------------------------------------


async def test_new_lamps_by_what_home_assistant_knows_about_them(hass) -> None:
    """Only an entity that does not exist is refused."""
    container = await _kitchen_and_living(hass, [])
    unavailable = _registered(hass, "zha", "sleeping", state="unavailable")
    stateless = _registered(hass, "zha", "silent", state=None)
    try:
        groups = {CONF_OVERHEAD_LIGHTS: [unavailable, stateless]}
        assert (await _save(hass, LIVING, groups))[0] == {}
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: ["light.nope"]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_entity_unknown"}
    finally:
        await shutdown_integration(hass, [container])


async def test_a_stored_vanished_lamp_can_be_used_by_a_second_area_only_if_it_exists(
    hass,
) -> None:
    """A vanished id stays where it is stored but cannot be newly added elsewhere."""
    container = await _kitchen_and_living(hass, ["light.gone"])
    try:
        assert (await _save(hass, KITCHEN, {CONF_OVERHEAD_LIGHTS: ["light.gone"]}))[
            0
        ] == {}
        errors, _ = await _save(hass, LIVING, {CONF_OVERHEAD_LIGHTS: ["light.gone"]})
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_entity_unknown"}
    finally:
        await shutdown_integration(hass, [container])


# Every save path ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lamp", "error"),
    [(LIGHT_A, None), (LIGHT_B, None), ("light.nope", "light_entity_unknown")],
)
async def test_websocket_create_and_update_apply_the_same_rule(
    hass, lamp, error
) -> None:
    """Both WebSocket commands answer alike for shared, free and unknown lamps."""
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
            created = await _call(
                hass, "adaptive_areas/create_area", area_id="office", options=options
            )
        for result in (updated, created):
            assert result["ok"] is (error is None)
            if error:
                assert result["errors"] == {CONF_OVERHEAD_LIGHTS: error}
                assert result["details"][CONF_OVERHEAD_LIGHTS]["light"] == lamp
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize(
    ("lamp", "expected"),
    [(LIGHT_A, None), (LIGHT_B, None), ("light.nope", "light_entity_unknown")],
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


async def test_a_stored_excluded_case_never_blocks_other_changes(hass) -> None:
    """Only what a save newly reaches is refused; further hits are still reported."""
    container = await _setup(hass, {MockAreaIds.DINING_ROOM: {}})
    group = await _native_group(hass, "native_a", [LIGHT_A, LIGHT_B])
    areas = dict(container.options[CONF_AREAS])
    areas[DINING] = {
        **areas[DINING],
        CONF_EXCLUDE_ENTITIES: [LIGHT_A],
        CONF_ENABLED_FEATURES: {
            CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [group]}
        },
    }
    try:
        hass.config_entries.async_update_entry(
            container, options={**container.options, CONF_AREAS: areas}
        )
        await hass.async_block_till_done()
        groups = {CONF_OVERHEAD_LIGHTS: [group], CONF_SLEEP_LIGHTS: [LIGHT_C]}
        assert (await _save(hass, DINING, groups))[0] == {}
        errors, _ = await _save(
            hass, DINING, {**groups, CONF_SLEEP_LIGHTS: [LIGHT_C, LIGHT_A]}
        )
        assert LIGHT_A in errors[CONF_ENABLED_FEATURES]
    finally:
        await shutdown_integration(hass, [container])


async def test_unknown_members_are_no_exclusion_hit(hass) -> None:
    """A group with unknown members is saved and controlled despite exclusions."""
    ghost = _ghost_group(hass)
    container = await _setup(hass, {MockAreaIds.DINING_ROOM: {}})
    hass.states.async_set(ghost, "unavailable")
    try:
        errors = await async_update_area(
            hass,
            DINING,
            {
                CONF_EXCLUDE_ENTITIES: [LIGHT_A],
                CONF_ENABLED_FEATURES: {
                    CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [ghost]}
                },
            },
        )
        assert errors == {}
        assert runtime.excluded_members_by_group(hass, [ghost], [LIGHT_A]) == {}
    finally:
        await shutdown_integration(hass, [container])


@pytest.mark.parametrize("step", ["light_groups", "area_config"])
async def test_options_flow_refuses_a_new_excluded_lamp_case(hass, step) -> None:
    """The options flow applies the excluded lamp rule like the panel."""
    groups = {} if step == "light_groups" else {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}
    kitchen = _entry(MockAreaIds.KITCHEN, groups)
    await init_integration(hass, [kitchen], areas=[MockAreaIds.KITCHEN])
    try:
        flow = await _flow(hass, kitchen)
        if step == "light_groups":
            flow.area_options[CONF_EXCLUDE_ENTITIES] = [LIGHT_A]
            result = await flow.async_step_feature_conf_light_groups(
                {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}
            )
            field = CONF_OVERHEAD_LIGHTS
        else:
            await flow.async_step_area_config()
            result = await flow.async_step_area_config(
                {CONF_TYPE: "interior", CONF_EXCLUDE_ENTITIES: [LIGHT_A]}
            )
            field = CONF_EXCLUDE_ENTITIES
        assert result["errors"] == {field: "light_excluded_member"}
        assert result["description_placeholders"] == {"light": LIGHT_A}
    finally:
        await shutdown_integration(hass, [kitchen])


async def test_options_flow_keeps_other_changes_with_a_stored_excluded_case(
    hass,
) -> None:
    """A stored case does not block an independent light group change."""
    kitchen = _entry(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]})
    await init_integration(hass, [kitchen], areas=[MockAreaIds.KITCHEN])
    try:
        flow = await _flow(hass, kitchen)
        flow.area_options[CONF_EXCLUDE_ENTITIES] = [LIGHT_A]
        result = await flow.async_step_feature_conf_light_groups(
            {CONF_OVERHEAD_LIGHTS: [LIGHT_A], CONF_SLEEP_LIGHTS: [LIGHT_B]}
        )
        assert not result.get("errors")
    finally:
        await shutdown_integration(hass, [kitchen])


async def test_panel_refuses_excluding_a_grouped_lamp(hass) -> None:
    """A save that only changes the excluded entities is checked as well."""
    container = await _setup(
        hass, {MockAreaIds.DINING_ROOM: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}}
    )
    try:
        errors = await async_update_area(
            hass, DINING, {CONF_EXCLUDE_ENTITIES: [LIGHT_A]}
        )
        assert LIGHT_A in errors[CONF_ENABLED_FEATURES]
    finally:
        await shutdown_integration(hass, [container])
