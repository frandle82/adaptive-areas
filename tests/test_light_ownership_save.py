"""Panel save path and runtime check for shared lamps in the GlobalEntry (real HA)."""

from __future__ import annotations

from collections import Counter

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.area_config import async_update_area
from custom_components.adaptive_areas.const import (
    AdaptiveConfigEntryVersion,
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_GLOBAL_ENTRY,
    CONF_OVERHEAD_LIGHTS,
    CONF_SLEEP_LIGHTS,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.light_ownership import GROUP_MEMBER_KEYS
from custom_components.adaptive_areas.helpers.light_ownership_runtime import (
    light_group_configs_of_entry,
    physical_lamps,
)
from tests.const import MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light import setup_entities_light_two  # noqa: F401

pytestmark = pytest.mark.usefixtures("entities_light_one", "entities_light_two")

LIGHT_A = "light.mock_light_1"
LIGHT_B = "light.mock_light_2"
KITCHEN = MockAreaIds.KITCHEN.value
LIVING = MockAreaIds.LIVING_ROOM.value


def _area(area: MockAreaIds, groups: dict) -> dict:
    cfg = get_basic_config_entry_data(area)
    cfg[CONF_ENABLED_FEATURES] = {CONF_FEATURE_LIGHT_GROUPS: groups}
    return cfg


def _container(areas: dict) -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        data={CONF_GLOBAL_ENTRY: True},
        options={CONF_AREAS: areas},
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
    )


def _light_groups(entry: MockConfigEntry, area_id: str) -> dict:
    cfg = entry.options[CONF_AREAS][area_id]
    return cfg.get(CONF_ENABLED_FEATURES, {}).get(CONF_FEATURE_LIGHT_GROUPS, {})


def _shared_lamps(hass: HomeAssistant) -> list[str]:
    """Physical lamps that are in more than one stored individual light group."""
    places = Counter(
        lamp
        for entry in hass.config_entries.async_entries(DOMAIN)
        for groups in light_group_configs_of_entry(entry).values()
        for key in GROUP_MEMBER_KEYS
        for lamp in physical_lamps(hass, groups.get(key) or [])
    )
    return sorted(lamp for lamp, count in places.items() if count > 1)


async def test_panel_save_accepts_a_light_of_another_area(
    hass: HomeAssistant,
) -> None:
    """Living room may use the kitchen's overhead lamp; the kitchen stays unchanged."""
    container = _container(
        {
            KITCHEN: _area(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}),
            LIVING: _area(MockAreaIds.LIVING_ROOM, {}),
        }
    )
    await init_integration(
        hass, [container], areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    )
    try:
        before = dict(container.options[CONF_AREAS][KITCHEN])
        errors = await async_update_area(
            hass,
            LIVING,
            {
                CONF_ENABLED_FEATURES: {
                    CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}
                }
            },
        )
        assert errors == {}
        assert _light_groups(container, LIVING)[CONF_OVERHEAD_LIGHTS] == [LIGHT_A]
        assert dict(container.options[CONF_AREAS][KITCHEN]) == before
    finally:
        await shutdown_integration(hass, [container])


async def test_panel_save_accepts_distinct_lights_across_areas(
    hass: HomeAssistant,
) -> None:
    """Distinct lamps in two Areas of one GlobalEntry are saved."""
    container = _container(
        {
            KITCHEN: _area(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}),
            LIVING: _area(MockAreaIds.LIVING_ROOM, {}),
        }
    )
    await init_integration(
        hass, [container], areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    )
    try:
        errors = await async_update_area(
            hass,
            LIVING,
            {
                CONF_ENABLED_FEATURES: {
                    CONF_FEATURE_LIGHT_GROUPS: {CONF_OVERHEAD_LIGHTS: [LIGHT_B]}
                }
            },
        )
        assert errors == {}
        assert _light_groups(container, LIVING)[CONF_OVERHEAD_LIGHTS] == [LIGHT_B]
    finally:
        await shutdown_integration(hass, [container])


async def test_panel_save_accepts_a_second_group_of_the_same_area(
    hass: HomeAssistant,
) -> None:
    """Overhead and sleep of one Area may hold the same lamp."""
    container = _container({KITCHEN: _area(MockAreaIds.KITCHEN, {})})
    await init_integration(hass, [container], areas=[MockAreaIds.KITCHEN])
    try:
        errors = await async_update_area(
            hass,
            KITCHEN,
            {
                CONF_ENABLED_FEATURES: {
                    CONF_FEATURE_LIGHT_GROUPS: {
                        CONF_OVERHEAD_LIGHTS: [LIGHT_A],
                        CONF_SLEEP_LIGHTS: [LIGHT_A],
                    }
                }
            },
        )
        assert errors == {}
        assert _light_groups(container, KITCHEN)[CONF_SLEEP_LIGHTS] == [LIGHT_A]
    finally:
        await shutdown_integration(hass, [container])


async def test_sharing_between_stored_areas_of_the_global_entry(
    hass: HomeAssistant,
) -> None:
    """A lamp stored in two Areas of the GlobalEntry stays as configured."""
    container = _container(
        {
            KITCHEN: _area(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}),
            LIVING: _area(MockAreaIds.LIVING_ROOM, {CONF_OVERHEAD_LIGHTS: [LIGHT_A]}),
        }
    )
    await init_integration(
        hass, [container], areas=[MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]
    )
    try:
        assert _shared_lamps(hass) == [LIGHT_A]
    finally:
        await shutdown_integration(hass, [container])


async def test_panel_save_refuses_a_light_home_assistant_does_not_know(
    hass: HomeAssistant,
) -> None:
    """An entity that does not exist cannot be newly added."""
    container = _container({KITCHEN: _area(MockAreaIds.KITCHEN, {})})
    await init_integration(hass, [container], areas=[MockAreaIds.KITCHEN])
    try:
        details: dict = {}
        errors = await async_update_area(
            hass,
            KITCHEN,
            {
                CONF_ENABLED_FEATURES: {
                    CONF_FEATURE_LIGHT_GROUPS: {
                        CONF_OVERHEAD_LIGHTS: ["light.unknown_lamp"]
                    }
                }
            },
            details,
        )
        assert errors == {CONF_OVERHEAD_LIGHTS: "light_entity_unknown"}
        assert details[CONF_OVERHEAD_LIGHTS] == {
            "light": "light.unknown_lamp",
            "area": "",
        }
        assert _light_groups(container, KITCHEN) == {}
    finally:
        await shutdown_integration(hass, [container])


async def test_unrelated_save_ignores_a_stored_light_that_is_unknown(
    hass: HomeAssistant,
) -> None:
    """An unrelated Area edit is not blocked by a stored lamp that no longer exists."""
    container = _container(
        {KITCHEN: _area(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: ["light.gone"]})}
    )
    await init_integration(hass, [container], areas=[MockAreaIds.KITCHEN])
    try:
        errors = await async_update_area(
            hass, KITCHEN, {"include_entities": ["sensor.after"]}
        )
        assert errors == {}
        assert container.options[CONF_AREAS][KITCHEN]["include_entities"] == [
            "sensor.after"
        ]
    finally:
        await shutdown_integration(hass, [container])
