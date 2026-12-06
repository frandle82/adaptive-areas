"""Area entity filtering and Meta Area child state lookup."""

from homeassistant.const import STATE_OFF, STATE_ON, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_registry import RegistryEntry
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_EXCLUDE_ENTITIES,
    CONF_FEATURE_ENVIRONMENT,
    CONF_IGNORE_DIAGNOSTIC_ENTITIES,
    DATA_AREA_OBJECT,
    DOMAIN,
    MODULE_DATA,
)

from tests.const import DEFAULT_MOCK_AREA, MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)


def _entry(hass: HomeAssistant, name: str, **kwargs) -> RegistryEntry:
    return er.async_get(hass).async_get_or_create("sensor", "test", name, **kwargs)


async def test_entity_exclusion_rules(hass: HomeAssistant) -> None:
    """Disabled, excluded, config and diagnostic entities are not area sources."""
    entry = MockConfigEntry(
        domain=DOMAIN, data=get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    )
    await init_integration(hass, [entry])
    area = hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]

    plain = _entry(hass, "plain", suggested_object_id="plain")
    assert area._should_exclude_entity(plain) is False

    assert area._should_exclude_entity(
        _entry(
            hass,
            "off",
            suggested_object_id="off",
            disabled_by=er.RegistryEntryDisabler.USER,
        )
    )

    area.config[CONF_EXCLUDE_ENTITIES] = ["sensor.plain"]
    assert area._should_exclude_entity(plain) is True
    area.config[CONF_EXCLUDE_ENTITIES] = []

    area.config[CONF_IGNORE_DIAGNOSTIC_ENTITIES] = True
    assert area._should_exclude_entity(
        _entry(
            hass,
            "cfg",
            suggested_object_id="cfg",
            entity_category=EntityCategory.CONFIG,
        )
    )
    diagnostic = _entry(
        hass,
        "diag",
        suggested_object_id="diag",
        entity_category=EntityCategory.DIAGNOSTIC,
    )
    assert area._should_exclude_entity(diagnostic) is True

    # A diagnostic pollutant sensor stays a source when the Area evaluates its climate.
    hass.states.async_set("sensor.diag", "5", {"device_class": "pm25"})
    area.config[CONF_ENABLED_FEATURES] = {CONF_FEATURE_ENVIRONMENT: {}}
    assert area._should_exclude_entity(diagnostic) is False
    area.config[CONF_ENABLED_FEATURES] = {}
    assert area._should_exclude_entity(diagnostic) is True

    area.config[CONF_IGNORE_DIAGNOSTIC_ENTITIES] = False
    assert area._should_exclude_entity(diagnostic) is False
    await shutdown_integration(hass, [entry])


async def test_meta_area_lists_only_occupied_children(hass: HomeAssistant) -> None:
    """Children without a state or switched off are skipped."""
    child = MockConfigEntry(
        domain=DOMAIN, data=get_basic_config_entry_data(MockAreaIds.KITCHEN)
    )
    meta_entry = MockConfigEntry(
        domain=DOMAIN, data=get_basic_config_entry_data(MockAreaIds.INTERIOR)
    )
    await init_integration(
        hass, [child, meta_entry], areas=[MockAreaIds.KITCHEN, MockAreaIds.INTERIOR]
    )
    meta = hass.data[MODULE_DATA][meta_entry.entry_id][DATA_AREA_OBJECT]

    hass.states.async_set("binary_sensor.area_kitchen", STATE_ON)
    hass.states.async_set("binary_sensor.area_cellar", STATE_OFF)
    meta.child_areas = ["kitchen", "cellar", "missing"]
    assert meta.get_active_areas() == ["kitchen"]
    await shutdown_integration(hass, [child, meta_entry])
