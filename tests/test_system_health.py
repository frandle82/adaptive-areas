"""Tests for native Adaptive Areas System Health."""

import json

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    get_system_health_info,
)

from homeassistant.core import HomeAssistant
from homeassistant.helpers import floor_registry as fr, issue_registry as ir
from homeassistant.loader import async_get_integration
from homeassistant.setup import async_setup_component

from custom_components.adaptive_areas.const import (
    AdaptiveConfigEntryVersion,
    AREA_TYPE_EXTERIOR,
    AREA_TYPE_INTERIOR,
    AREA_TYPE_META,
    CONF_AREAS,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
)
from custom_components.adaptive_areas.system_health import async_system_health_info


async def test_system_health_summary_is_private(
    hass: HomeAssistant, basic_config_entry: MockConfigEntry, _setup_integration_basic
) -> None:
    """System Health exposes counts and never area or entity identifiers."""
    info = await async_system_health_info(hass)
    integration = await async_get_integration(hass, DOMAIN)
    assert info["version"] == integration.version
    assert info["configured_entries"] == 1
    assert info["loaded_entries"] == 1
    assert info["regular_areas"] == 1
    assert info["meta_areas"] == 0
    assert info["interior_areas"] == 1
    assert info["active_repairs"] == 1
    assert info["environment_areas"] == 0
    assert info["room_usage_areas"] == 0
    assert info["areas_with_cleaning_due"] == 0
    assert info["areas_with_cleaning_overdue"] == 0
    serialized = json.dumps(info)
    assert "kitchen" not in serialized.lower()
    assert "binary_sensor" not in serialized

    ir.async_create_issue(
        hass,
        DOMAIN,
        "test_issue",
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="missing_area",
    )
    info = await async_system_health_info(hass)
    assert info["active_repairs"] == 2


async def test_system_health_registers_natively(
    hass: HomeAssistant, basic_config_entry: MockConfigEntry, _setup_integration_basic
) -> None:
    """Home Assistant registers the platform synchronously and gets the info."""
    assert await async_setup_component(hass, "system_health", {})
    await hass.async_block_till_done()

    info = await get_system_health_info(hass, DOMAIN)

    assert info["configured_entries"] == 1
    assert info["regular_areas"] == 1


async def test_system_health_counts_areas_of_the_global_entry(
    hass: HomeAssistant,
) -> None:
    """A GlobalEntry with several Areas counts Areas, not config entries."""
    floor = fr.async_get(hass).async_create("Ground Floor")

    def area(area_id: str, area_type: str) -> dict[str, str]:
        return {"id": area_id, "name": area_id, "type": area_type}

    MockConfigEntry(
        domain=DOMAIN,
        data={CONF_GLOBAL_ENTRY: True},
        options={
            CONF_GLOBAL_OPTIONS: {},
            CONF_AREAS: {
                "kitchen": area("kitchen", AREA_TYPE_INTERIOR),
                "office": area("office", AREA_TYPE_INTERIOR),
                "garden": area("garden", AREA_TYPE_EXTERIOR),
                floor.floor_id: area(floor.floor_id, AREA_TYPE_META),
                "global": area("global", AREA_TYPE_META),
            },
        },
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
    ).add_to_hass(hass)

    info = await async_system_health_info(hass)

    assert info["configured_entries"] == 1
    assert info["regular_areas"] == 3
    assert info["interior_areas"] == 2
    assert info["exterior_areas"] == 1
    assert info["meta_areas"] == 2
    assert info["floor_meta_areas"] == 1
