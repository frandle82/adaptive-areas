"""Panel feature sections: schema defaults, choices and saving through the panel API."""

import json
import re
from pathlib import Path

from homeassistant import config_entries
from homeassistant.helpers.area_registry import async_get as async_get_area_registry

from custom_components.adaptive_areas.area_config import feature_form_options
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONFIGURABLE_FEATURES,
    DOMAIN,
)
from tests.test_area_crud import _call

PANEL = (
    Path(__file__).parents[1]
    / "custom_components/adaptive_areas/frontend/adaptive-areas-panel.js"
)

# Values as the panel sends them: whole numbers arrive as JSON integers.
PANEL_VALUES = {
    "aggregates": {
        "aggregates_min_entities": 3,
        "aggregates_binary_sensor_device_classes": ["door", "window"],
        "aggregates_sensor_device_classes": ["temperature"],
        "aggregates_illuminance_threshold": 200,
        "aggregates_illuminance_threshold_hysteresis": 10,
    },
    "room_usage": {"presence_minutes_to_due": 240},
    "fan_groups": {
        "required_state": "occupied",
        "tracked_device_class": "humidity",
        "setpoint": 60,
    },
    "area_aware_media_player": {
        "notification_devices": [],
        "notification_states": ["occupied", "sleep"],
    },
    "presence_hold": {"presence_hold_timeout": 30},
    "ble_trackers": {"ble_tracker_entities": ["sensor.phone_ble"]},
    "wasp_in_a_box": {
        "delay": 120,
        "wasp_timeout": 5,
        "wasp_device_classes": ["motion"],
    },
    "health": {"health_binary_sensor_device_classes": ["smoke", "gas"]},
    "switch_groups": {
        "sleep_switches": [],
        "sleep_switches_states": ["sleep"],
        "sleep_switches_act_on": ["sleep"],
        "sleep_switches_action": "turn_off",
        "sleep_switches_inverse_action": False,
        "task_switches": ["switch.elsewhere"],
        "task_switches_states": ["occupied", "accented"],
        "task_switches_act_on": ["occupancy", "dark"],
        "task_switches_action": "turn_on",
        "task_switches_inverse_action": True,
    },
}


def _panel_fields() -> dict[str, list[str]]:
    source = PANEL.read_text(encoding="utf-8")
    table = re.search(r"const FEATURE_FORM_FIELDS=(\{.*?\});", source).group(1)
    table = re.sub(r"(\w+):\[\[", r'"\1":[[', table)
    table = table.replace("true", "1").replace("false", "0")
    return {
        key: [field[0] for field in fields] for key, fields in json.loads(table).items()
    }


# Schema keys edited by a dedicated panel section instead of a generic field: the
# aggregate types are chosen in the aggregating sensors section (`_aggKey`).
SECTION_FIELDS = {
    "aggregates": {
        "aggregates_sensor_device_classes",
        "aggregates_binary_sensor_device_classes",
    }
}


def test_feature_options_mirror_the_feature_schemas() -> None:
    """Defaults are the schema defaults and every panel field is a schema key."""
    options = feature_form_options()
    assert set(options) == set(PANEL_VALUES)
    panel_fields = _panel_fields()
    assert set(panel_fields) == set(options)
    source = PANEL.read_text(encoding="utf-8")
    for feature, spec in options.items():
        defaults = CONFIGURABLE_FEATURES[feature]({})
        assert spec["defaults"] == json.loads(json.dumps(defaults, default=str))
        section = SECTION_FIELDS.get(feature, set())
        assert set(panel_fields[feature]) == set(defaults) - section
        assert not set(panel_fields[feature]) & section
        for key in section:
            assert f'"{key}"' in source, key
        assert set(spec["choices"]) <= set(defaults)
    json.dumps(options)


async def test_panel_feature_values_are_saved_and_reopened(hass) -> None:
    """Each feature section's values pass the save validation and are stored as sent."""
    living = async_get_area_registry(hass).async_create("Wohnzimmer")
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    entry = flow["result"]
    await hass.async_block_till_done()
    hass.states.async_set("sensor.phone_ble", "wohnzimmer")
    assert (
        await _call(hass, "adaptive_areas/create_area", area_id=living.id, options={})
    )["ok"]

    result = await _call(
        hass,
        "adaptive_areas/update_area",
        area_id=living.id,
        options={"features": PANEL_VALUES},
    )

    assert result["ok"], result
    stored = entry.options[CONF_AREAS][living.id]["features"]
    for feature, values in PANEL_VALUES.items():
        assert stored[feature] == values
    assert isinstance(stored["fan_groups"]["setpoint"], float)
    configuration = await _call(hass, "adaptive_areas/get_area_configuration")
    reopened = next(
        area for area in configuration["areas"] if area["area_id"] == living.id
    )
    assert reopened["options"]["features"] == stored
    assert set(configuration["feature_options"]) == set(PANEL_VALUES)
