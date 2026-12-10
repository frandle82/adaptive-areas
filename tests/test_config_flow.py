"""Tests for config flow behavior."""

from types import SimpleNamespace
from unittest.mock import Mock


from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.config_entries import ConfigEntryState

from custom_components.adaptive_areas.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.adaptive_areas.dashboard import build_overview
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from custom_components.adaptive_areas.const import (
    CONF_AREA_HUMIDITY_SENSOR,
    CONF_AREA_TEMPERATURE_SENSOR,
    CONF_FEATURE_LIGHT,
    CONF_FEATURE_ROOM_USAGE,
    CONF_AREAS,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    DOMAIN,
    CONF_FEATURE_LIST_META,
    REGULAR_AREA_SCHEMA,
    GLOBAL_ENTRY_UNIQUE_ID,
)


def test_room_usage_is_not_a_meta_area_option() -> None:
    """Cleaning suitability remains limited to physical regular Areas."""
    assert CONF_FEATURE_ROOM_USAGE not in CONF_FEATURE_LIST_META


def test_future_light_feature_is_regular_area_only() -> None:
    """The configuration-only light feature must not enable meta-area runtime."""
    assert CONF_FEATURE_LIGHT not in CONF_FEATURE_LIST_META


def test_regular_area_schema_preserves_primary_climate_sources() -> None:
    """Full options validation must retain authoritative primary sensors."""
    options = {
        CONF_AREA_TEMPERATURE_SENSOR: "sensor.arbeitszimmer_temperatur",
        CONF_AREA_HUMIDITY_SENSOR: "sensor.arbeitszimmer_luftfeuchtigkeit",
    }

    validated = REGULAR_AREA_SCHEMA(options)

    assert validated[CONF_AREA_TEMPERATURE_SENSOR] == "sensor.arbeitszimmer_temperatur"
    assert (
        validated[CONF_AREA_HUMIDITY_SENSOR] == "sensor.arbeitszimmer_luftfeuchtigkeit"
    )


async def test_user_flow_creates_empty_global_entry(hass) -> None:
    """A fresh public installation creates one valid empty GlobalEntry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.unique_id == GLOBAL_ENTRY_UNIQUE_ID
    assert entry.data == {CONF_GLOBAL_ENTRY: True}
    assert entry.options == {CONF_GLOBAL_OPTIONS: {}, CONF_AREAS: {}}


async def test_user_flow_aborts_when_global_entry_exists(hass) -> None:
    """A second public setup cannot create another GlobalEntry."""
    first = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    second = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )

    assert first["type"] is FlowResultType.CREATE_ENTRY
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_empty_global_entry_loads_without_runtime_areas_or_entities(hass) -> None:
    """A fresh GlobalEntry is a valid zero-area runtime container."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    entry = result["result"]

    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert get_runtime_areas_for_entry(hass, entry) == []
    assert build_overview(hass)["areas"] == []
    handler, schema = hass.data["websocket_api"][
        "adaptive_areas/get_area_configuration"
    ]
    connection = Mock(user=SimpleNamespace(is_admin=True))
    message = {"id": 1, "type": "adaptive_areas/get_area_configuration"}
    handler(hass, connection, message if schema is False else schema(message))
    await hass.async_block_till_done()
    assert connection.send_result.call_args.args[1]["areas"] == []
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["configuration"]["runtime_available"] is True
    assert diagnostics["container"] == {
        "logical_area_count": 0,
        "runtime_area_count": 0,
    }
