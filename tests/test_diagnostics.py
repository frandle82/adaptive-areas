"""Tests for native Adaptive Areas diagnostics."""

import json

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from custom_components.adaptive_areas.const import (
    CONF_BLE_TRACKER_ENTITIES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_BLE_TRACKERS,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_INCLUDE_ENTITIES,
    CONF_NOTIFICATION_DEVICES,
    CONF_PRESENCE_CONTROL_ENTITIES,
    DOMAIN,
)
from custom_components.adaptive_areas.diagnostics import (
    async_get_config_entry_diagnostics,
    async_get_device_diagnostics,
)

from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    global_config_entry,
    get_basic_config_entry_data,
    init_integration,
)


async def test_config_entry_diagnostics_sections(
    hass: HomeAssistant, basic_config_entry: MockConfigEntry, _setup_integration_basic
) -> None:
    """GlobalEntry diagnostics expose stable sections and one summary per Area."""
    diagnostics = await async_get_config_entry_diagnostics(hass, basic_config_entry)
    assert set(diagnostics) == {
        "integration",
        "configuration",
        "container",
        "areas",
        "repairs",
    }
    assert diagnostics["integration"]["name"] == "Adaptive Areas"
    integration = await async_get_integration(hass, DOMAIN)
    assert diagnostics["integration"]["version"] == integration.version
    assert diagnostics["integration"]["loaded"] is True
    assert diagnostics["configuration"] == {"runtime_available": True}
    assert diagnostics["container"] == {
        "logical_area_count": 1,
        "runtime_area_count": 1,
    }
    assert set(diagnostics["areas"]) == {DEFAULT_MOCK_AREA.value}
    summary = diagnostics["areas"][DEFAULT_MOCK_AREA.value]
    assert summary["type"] == "regular"
    assert set(summary) == {
        "name",
        "type",
        "enabled_features",
        "generated_entity_count",
    }
    assert diagnostics["repairs"]["active_issue_count"] == 1
    assert diagnostics["repairs"]["summary"]["presence"]["problem"] == (
        "no_presence_sources"
    )


async def test_diagnostics_redact_sensitive_references(hass: HomeAssistant) -> None:
    """Representative personal, tracker, BLE, and media values never export."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data.update(
        {
            CONF_INCLUDE_ENTITIES: ["person.andreas_secret"],
            CONF_PRESENCE_CONTROL_ENTITIES: ["device_tracker.andreas_phone_secret"],
            CONF_ENABLED_FEATURES: {
                CONF_FEATURE_LIGHT_GROUPS: {},
                CONF_FEATURE_BLE_TRACKERS: {
                    CONF_BLE_TRACKER_ENTITIES: ["sensor.aa_bb_cc_dd_ee_ff_secret_uuid"]
                },
                "area_aware_media_player": {
                    CONF_NOTIFICATION_DEVICES: ["media_player.private_bedroom"]
                },
            },
        }
    )
    entry = global_config_entry(data)
    await init_integration(hass, [entry])
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    serialized = json.dumps(diagnostics)

    for secret in (
        "andreas_secret",
        "andreas_phone_secret",
        "aa_bb_cc_dd_ee_ff_secret_uuid",
        "private_bedroom",
        "AA:BB:CC:DD:EE:FF",
        "secret media title",
    ):
        assert secret not in serialized
    assert "person.<redacted>" not in serialized
    assert diagnostics["repairs"]["summary"]["missing_entities"]["count"] == 4


async def test_device_diagnostics_use_config_entry_mapping(
    hass: HomeAssistant, basic_config_entry: MockConfigEntry, _setup_integration_basic
) -> None:
    """Device diagnostics reuse the stable one-device-per-entry mapping."""
    diagnostics = await async_get_device_diagnostics(hass, basic_config_entry, object())
    assert diagnostics["device"] == {"mapping": "adaptive_area_config_entry"}


def test_enabled_features_accepts_every_stored_shape() -> None:
    """Legacy lists, current mappings and broken values all give a stable list."""
    from types import SimpleNamespace

    from custom_components.adaptive_areas.diagnostics import _enabled_features

    def area(value):
        return SimpleNamespace(config={CONF_ENABLED_FEATURES: value})

    assert _enabled_features(area({"b": {}, "a": {}})) == ["a", "b"]
    assert _enabled_features(area(["z", "y"])) == ["y", "z"]
    assert _enabled_features(area("not-a-collection")) == []
    assert _enabled_features(SimpleNamespace(config={})) == []


async def test_meta_area_diagnostics_summarise_children_without_names(
    hass: HomeAssistant,
) -> None:
    """A Meta Area reports a classification, not the identifiers of its children."""
    from tests.const import MockAreaIds

    entry = global_config_entry(
        get_basic_config_entry_data(MockAreaIds.KITCHEN),
        get_basic_config_entry_data(MockAreaIds.INTERIOR),
    )
    await init_integration(
        hass, [entry], areas=[MockAreaIds.KITCHEN, MockAreaIds.INTERIOR]
    )

    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    interior = diagnostics["areas"][MockAreaIds.INTERIOR.value]
    assert interior["type"] == "interior"
    assert "kitchen" not in json.dumps(interior).lower()
    assert diagnostics["container"]["logical_area_count"] == 2
