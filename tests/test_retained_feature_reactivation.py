"""Re-enabling a parked feature restores its stored settings (RC.6, N01-N18).

The panel payloads are not written by hand: `tests/frontend/run.mjs --write-payload-fixtures`
records what the shipped panel actually sends for this scenario, and the browser checks fail
when the panel sends anything else. These tests apply exactly those payloads through the
production `adaptive_areas/update_area` handler, so both halves of the contract are real:
backend fixtures -> panel -> payload fixtures -> backend storage, reload and setup.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers.area_registry import async_get as async_get_area_registry

from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_RETAINED_FEATURES,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas

FIXTURE_DIR = Path(__file__).parent / "frontend" / "fixtures"
AREA_NAME = "Arbeitszimmer"
OTHER_AREA_NAME = "Wohnzimmer"
LIGHTS = {
    "overhead": "light.retained_overhead",
    "sleep": "light.retained_sleep",
    "accent": "light.retained_accent",
    "task": "light.retained_task",
}
CLIMATE_ENTITY = "climate.retained_thermostat"
# Every light group parameter differs from its schema default, so a lost value cannot hide
# behind a default that happens to match.
ORIGINAL_FEATURES: dict[str, Any] = {
    "light": {"turn_on_below": 90.0, "turn_off_above": 110.0},
    "light_groups": {
        "overhead_lights": [LIGHTS["overhead"]],
        "overhead_lights_activation": "extended",
        "overhead_lights_blocking_states": ["sleep"],
        "overhead_lights_brightness": "dark_on_bright_off",
        "sleep_lights": [LIGHTS["sleep"]],
        "sleep_lights_activation": "sleep",
        "sleep_lights_blocking_states": ["accented"],
        "sleep_lights_brightness": "ignore",
        "accent_lights": [LIGHTS["accent"]],
        "accent_lights_activation": "accented",
        "accent_lights_blocking_states": ["sleep", "extended"],
        "accent_lights_brightness": "turn_off",
        "task_lights": [LIGHTS["task"]],
        "task_lights_activation": "occupied",
        "task_lights_blocking_states": ["extended"],
        "task_lights_brightness": "ignore",
    },
    "climate_control": {
        "entity_id": CLIMATE_ENTITY,
        "preset_clear": "away",
        "preset_occupied": "home",
        "preset_sleep": "sleep",
        # A stored empty value must come back empty, not as a default or another value.
        "preset_extended": "",
        "climate_occupancy_threshold": 7,
    },
    # A feature without a panel section: the panel sends {} and the backend restores it.
    "presence_hold": {"presence_hold_timeout": 15},
    # Stays enabled through the whole scenario.
    "health": {"health_binary_sensor_device_classes": ["smoke", "moisture"]},
}
PARKED = ("light", "light_groups", "climate_control", "presence_hold")


class _Connection:
    user = SimpleNamespace(is_admin=True)

    def __init__(self) -> None:
        self.result = None

    def send_result(self, _message_id, result=None) -> None:
        self.result = result

    def send_error(self, _message_id, code, message) -> None:
        raise AssertionError(f"unexpected error {code}: {message}")


async def ws_call(hass: HomeAssistant, command: str, **data) -> Any:
    """Invoke one registered production WebSocket command."""
    connection = _Connection()
    handler, schema = hass.data["websocket_api"][command]
    message = {"id": 1, "type": command, **data}
    handler(hass, connection, message if schema is False else schema(message))
    await hass.async_block_till_done()
    return connection.result


async def setup_retained_scenario(hass: HomeAssistant) -> tuple[Any, str]:
    """GlobalEntry with one Area whose features are all configured (nothing parked yet)."""
    area = async_get_area_registry(hass).async_create(AREA_NAME)
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    entry = flow["result"]
    await hass.async_block_till_done()
    for entity_id in LIGHTS.values():
        hass.states.async_set(entity_id, "off", {"friendly_name": entity_id})
    hass.states.async_set(
        CLIMATE_ENTITY,
        "heat",
        {"friendly_name": "Thermostat", "preset_modes": ["away", "home", "sleep"]},
    )
    result = await ws_call(
        hass,
        "adaptive_areas/create_area",
        area_id=area.id,
        options={"features": deepcopy(ORIGINAL_FEATURES)},
    )
    assert result["ok"], result
    return entry, area.id


def stored_area(entry, area_id: str) -> dict[str, Any]:
    """Return a copy of one Area's persisted options."""
    return deepcopy(entry.options[CONF_AREAS][area_id])


def comparable(features: dict[str, Any]) -> dict[str, Any]:
    """Return features with light group blocking states as sets.

    Blocking states are a set; the panel's multi-select sends them in its alphabetical
    option order (also before RC.6), so only their order may differ after a panel save.
    """
    result = deepcopy(features)
    for key, value in (result.get("light_groups") or {}).items():
        if key.endswith("_blocking_states") and isinstance(value, list):
            result["light_groups"][key] = sorted(value)
    return result


def payload_fixture(name: str) -> dict[str, Any]:
    """Return a payload the shipped panel sent (recorded by run.mjs)."""
    return json.loads((FIXTURE_DIR / name).read_text(encoding="utf-8"))


def _runtime_area(hass: HomeAssistant, area_id: str):
    return next(area for area in iter_runtime_areas(hass) if str(area.id) == area_id)


async def _disable_with_panel_payload(hass: HomeAssistant, area_id: str) -> None:
    result = await ws_call(
        hass,
        "adaptive_areas/update_area",
        area_id=area_id,
        options=payload_fixture("panel_payload.retained_disable.json"),
    )
    assert result["ok"], result


async def _reenable_with_panel_payload(hass: HomeAssistant, area_id: str) -> dict:
    return await ws_call(
        hass,
        "adaptive_areas/update_area",
        area_id=area_id,
        options=payload_fixture("panel_payload.retained_reenable.json"),
    )


async def test_panel_disable_parks_every_feature_unchanged(hass: HomeAssistant) -> None:
    """N07 steps 1-4: the panel's disable payload parks the complete configuration."""
    entry, area_id = await setup_retained_scenario(hass)
    original = stored_area(entry, area_id)[CONF_ENABLED_FEATURES]

    await _disable_with_panel_payload(hass, area_id)

    stored = stored_area(entry, area_id)
    assert set(stored[CONF_ENABLED_FEATURES]) == {"health"}
    assert stored[CONF_ENABLED_FEATURES]["health"] == original["health"]
    for key in PARKED:
        assert stored[CONF_RETAINED_FEATURES][key] == original[key], key


async def test_panel_reenable_restores_every_parked_feature(
    hass: HomeAssistant,
) -> None:
    """N01-N04, N13, N17, N18: the recorded panel payload restores the stored settings."""
    entry, area_id = await setup_retained_scenario(hass)
    original = stored_area(entry, area_id)[CONF_ENABLED_FEATURES]
    await _disable_with_panel_payload(hass, area_id)

    result = await _reenable_with_panel_payload(hass, area_id)

    assert result == {"ok": True, "errors": {}, "details": {}}
    stored = stored_area(entry, area_id)
    assert comparable(stored[CONF_ENABLED_FEATURES]) == comparable(original)
    assert stored[CONF_RETAINED_FEATURES] == {}


async def test_restored_configuration_survives_reload_and_setup(
    hass: HomeAssistant,
) -> None:
    """N14, N15 and N07 steps 12-13: persisted and active configuration after reload and setup."""
    entry, area_id = await setup_retained_scenario(hass)
    original = stored_area(entry, area_id)[CONF_ENABLED_FEATURES]
    await _disable_with_panel_payload(hass, area_id)
    await _reenable_with_panel_payload(hass, area_id)

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert comparable(stored_area(entry, area_id)[CONF_ENABLED_FEATURES]) == comparable(
        original
    )
    area = _runtime_area(hass, area_id)
    assert comparable({"light_groups": area.feature_config("light_groups")}) == (
        comparable({"light_groups": original["light_groups"]})
    )
    assert area.feature_config("climate_control") == original["climate_control"]
    assert getattr(area, "climate_control_switch", None) is not None

    # A Home Assistant restart sets the entry up again from the persisted options.
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    area = _runtime_area(hass, area_id)
    assert comparable(area.config[CONF_ENABLED_FEATURES]) == comparable(original)
    assert getattr(area, "climate_control_switch", None) is not None


async def test_restored_light_groups_are_still_ownership_checked(
    hass: HomeAssistant,
) -> None:
    """N16 (negative/safety test with a shared light): a parked lamp now owned elsewhere."""
    entry, area_id = await setup_retained_scenario(hass)
    await _disable_with_panel_payload(hass, area_id)
    other = async_get_area_registry(hass).async_create(OTHER_AREA_NAME)
    created = await ws_call(
        hass,
        "adaptive_areas/create_area",
        area_id=other.id,
        options={"features": {"light_groups": {"overhead_lights": [LIGHTS["accent"]]}}},
    )
    assert created["ok"], created
    before = stored_area(entry, area_id)

    result = await _reenable_with_panel_payload(hass, area_id)

    assert result["ok"] is False
    assert any("ownership" in str(error) for error in result["errors"].values())
    assert stored_area(entry, area_id) == before


async def test_reenabling_one_feature_keeps_the_others_parked(
    hass: HomeAssistant,
) -> None:
    """N05: the panel re-enables Climate only; the other parked features stay parked."""
    entry, area_id = await setup_retained_scenario(hass)
    original = stored_area(entry, area_id)[CONF_ENABLED_FEATURES]
    await _disable_with_panel_payload(hass, area_id)

    result = await ws_call(
        hass,
        "adaptive_areas/update_area",
        area_id=area_id,
        options=payload_fixture("panel_payload.retained_reenable_climate_only.json"),
    )

    assert result["ok"], result
    stored = stored_area(entry, area_id)
    assert set(stored[CONF_ENABLED_FEATURES]) == {"climate_control", "health"}
    assert (
        stored[CONF_ENABLED_FEATURES]["climate_control"] == original["climate_control"]
    )
    for key in ("light", "light_groups", "presence_hold"):
        assert stored[CONF_RETAINED_FEATURES][key] == original[key], key


async def test_panel_and_websocket_preserve_explicitly_empty_light_thresholds(
    hass: HomeAssistant,
) -> None:
    """N19/E02/E03/E08: the panel's empty Light object clears the parked limits."""
    entry, area_id = await setup_retained_scenario(hass)
    original = stored_area(entry, area_id)[CONF_ENABLED_FEATURES]
    await _disable_with_panel_payload(hass, area_id)

    result = await ws_call(
        hass,
        "adaptive_areas/update_area",
        area_id=area_id,
        options=payload_fixture("panel_payload.retained_clear_light.json"),
    )

    assert result == {"ok": True, "errors": {}, "details": {}}
    stored = stored_area(entry, area_id)
    assert stored[CONF_ENABLED_FEATURES]["light"] == {}
    assert stored[CONF_ENABLED_FEATURES]["health"] == original["health"]
    assert "light" not in stored[CONF_RETAINED_FEATURES]
    for key in ("light_groups", "climate_control", "presence_hold"):
        assert stored[CONF_RETAINED_FEATURES][key] == original[key], key
