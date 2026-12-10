"""D01: the Area brightness sensor in the Options Flow and in the repairs.

Same key, same validation as the dashboard (area_config.illuminance_sensor_error).
The legacy binary dark entity is ignored and never reported as a repair.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_AREA_ILLUMINANCE_SENSOR,
    CONF_SECONDARY_STATES,
)
from custom_components.adaptive_areas.repairs import async_evaluate_config_entry
from tests.helpers import global_config_entry, get_basic_config_entry_data
from tests.const import MockAreaIds

LUX = "sensor.flow_lux"
BINARY = "binary_sensor.flow_dark"


async def test_repairs_report_a_missing_area_sensor_and_ignore_the_legacy_dark_entity(
    hass: HomeAssistant,
) -> None:
    """A deleted Area sensor is a missing reference; a legacy binary dark entity is not."""
    data = get_basic_config_entry_data(MockAreaIds.KITCHEN)
    data[CONF_AREA_ILLUMINANCE_SENSOR] = "sensor.deleted_area_lux"
    entry = global_config_entry(data, title="Safe entry")
    summary = await async_evaluate_config_entry(hass, entry)
    assert summary["missing_entities"]["category_counts"] == {"area_illuminance": 1}

    legacy = get_basic_config_entry_data(MockAreaIds.KITCHEN)
    legacy[CONF_SECONDARY_STATES] = {"dark_entity": "binary_sensor.deleted_dark"}
    entry = global_config_entry(legacy, title="Safe entry")
    summary = await async_evaluate_config_entry(hass, entry)
    assert summary["missing_entities"]["count"] == 0
