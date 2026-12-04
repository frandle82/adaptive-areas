"""An enabled Climate control needs a thermostat on every save path (RC.6, N19-N30).

The options flow already requires the thermostat. The panel/WebSocket path accepted an
enabled Climate control without one; the runtime then created no controller and only logged
an error. All saves go through the production WebSocket handlers.
"""

from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers.area_registry import async_get as async_get_area_registry

from custom_components.adaptive_areas.config_flow import OptionsFlowHandler
from custom_components.adaptive_areas.const import CONF_AREAS, DOMAIN
from tests.test_retained_feature_reactivation import ws_call

THERMOSTAT = "climate.validation_thermostat"
VALID = {"entity_id": THERMOSTAT, "preset_clear": "away", "preset_occupied": "home"}
# Error key = form field name (the panel marks the section), value = dashboard text key.
ERROR = {"climate:entity_id": "climate_entity_required"}


async def _global_entry(hass: HomeAssistant):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.async_block_till_done()
    hass.states.async_set(THERMOSTAT, "heat", {"preset_modes": ["away", "home"]})
    return flow["result"]


async def _area(hass: HomeAssistant, name: str, features: dict) -> str:
    area = async_get_area_registry(hass).async_create(name)
    result = await ws_call(
        hass,
        "adaptive_areas/create_area",
        area_id=area.id,
        options={"features": deepcopy(features)},
    )
    assert result["ok"], result
    return area.id


def _stored(entry, area_id: str) -> dict:
    return deepcopy(entry.options[CONF_AREAS][area_id])


async def _update(hass: HomeAssistant, area_id: str, options: dict) -> dict:
    return await ws_call(
        hass, "adaptive_areas/update_area", area_id=area_id, options=options
    )


async def test_create_without_thermostat_is_rejected(hass: HomeAssistant) -> None:
    """N19, N30: a direct create_area call cannot store an enabled Climate without thermostat."""
    entry = await _global_entry(hass)
    area = async_get_area_registry(hass).async_create("Bad")

    result = await ws_call(
        hass,
        "adaptive_areas/create_area",
        area_id=area.id,
        options={"features": {"climate_control": {"preset_clear": "away"}}},
    )

    assert result["ok"] is False
    assert result["errors"] == ERROR
    assert area.id not in entry.options.get(CONF_AREAS, {})


async def test_valid_climate_configuration_is_accepted(hass: HomeAssistant) -> None:
    """N20, N28: a configured thermostat is accepted, also when it is unavailable right now."""
    entry = await _global_entry(hass)
    area_id = await _area(hass, "Bad", {"climate_control": VALID})
    hass.states.async_set(THERMOSTAT, "unavailable")

    result = await _update(
        hass, area_id, {"features": {"climate_control": {**VALID, "preset_sleep": "x"}}}
    )

    assert result["ok"], result
    assert _stored(entry, area_id)["features"]["climate_control"]["preset_sleep"] == "x"


async def test_enabling_without_thermostat_is_rejected_atomically(
    hass: HomeAssistant,
) -> None:
    """N19, N25, N26, N30: nothing is stored, other features stay, no reload."""
    entry = await _global_entry(hass)
    area_id = await _area(hass, "Bad", {"presence_hold": {"presence_hold_timeout": 5}})
    before = _stored(entry, area_id)

    with patch.object(
        hass.config_entries, "async_reload", wraps=hass.config_entries.async_reload
    ) as reload:
        result = await _update(
            hass,
            area_id,
            {
                "clear_timeout": 9,
                "features": {
                    "presence_hold": {"presence_hold_timeout": 30},
                    "climate_control": {"preset_clear": "away"},
                },
            },
        )

    assert result == {"ok": False, "errors": ERROR, "details": {}}
    assert _stored(entry, area_id) == before
    assert reload.await_count == 0


async def test_clearing_the_thermostat_is_rejected(hass: HomeAssistant) -> None:
    """N21: the panel drops a cleared thermostat; the save is refused, nothing changes."""
    entry = await _global_entry(hass)
    area_id = await _area(hass, "Bad", {"climate_control": VALID})
    before = _stored(entry, area_id)
    cleared = {k: v for k, v in VALID.items() if k != "entity_id"}

    result = await _update(hass, area_id, {"features": {"climate_control": cleared}})

    assert result["errors"] == ERROR
    assert _stored(entry, area_id) == before


async def test_parked_climate_keeps_values_and_reenables(hass: HomeAssistant) -> None:
    """N22, N23, N24: disabling parks the settings; enabling with {} restores and validates them."""
    entry = await _global_entry(hass)
    area_id = await _area(hass, "Bad", {"climate_control": VALID})
    original = _stored(entry, area_id)["features"]["climate_control"]

    assert (await _update(hass, area_id, {"features": {}}))["ok"]
    assert _stored(entry, area_id)["retained_features"]["climate_control"] == original

    # An update without features leaves the parked settings alone.
    assert (await _update(hass, area_id, {"clear_timeout": 4}))["ok"]
    assert _stored(entry, area_id)["retained_features"]["climate_control"] == original

    result = await _update(hass, area_id, {"features": {"climate_control": {}}})
    assert result["ok"], result
    assert _stored(entry, area_id)["features"]["climate_control"] == original


async def test_reenabling_a_parked_climate_without_thermostat_is_rejected(
    hass: HomeAssistant,
) -> None:
    """N19 with N24: the merged configuration counts, not only the submitted payload."""
    entry = await _global_entry(hass)
    area_id = await _area(hass, "Bad", {})
    stored = deepcopy(entry.options[CONF_AREAS])
    stored[area_id]["retained_features"] = {"climate_control": {"preset_clear": "away"}}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_AREAS: stored}
    )
    await hass.async_block_till_done()
    before = _stored(entry, area_id)

    result = await _update(hass, area_id, {"features": {"climate_control": {}}})

    assert result["errors"] == ERROR
    assert _stored(entry, area_id) == before


async def test_stored_incomplete_climate_does_not_block_unrelated_changes(
    hass: HomeAssistant,
) -> None:
    """N29: an older incomplete configuration (as RC.5 could store it) blocks nothing else."""
    entry = await _global_entry(hass)
    area_id = await _area(hass, "Bad", {})
    stored = deepcopy(entry.options[CONF_AREAS])
    stored[area_id]["features"] = {"climate_control": {"preset_clear": "away"}}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_AREAS: stored}
    )
    await hass.async_block_till_done()
    incomplete = _stored(entry, area_id)["features"]["climate_control"]

    # The panel resends the unchanged feature configuration with every save.
    result = await _update(
        hass,
        area_id,
        {"clear_timeout": 6, "features": {"climate_control": deepcopy(incomplete)}},
    )

    assert result["ok"], result
    after = _stored(entry, area_id)
    assert after["clear_timeout"] == 6
    # Stored as it was (the schema fills its usual defaults), nothing is invented or removed.
    assert "entity_id" not in after["features"]["climate_control"]
    assert after["features"]["climate_control"]["preset_clear"] == "away"

    # Changing the incomplete Climate configuration itself requires the thermostat.
    changed = {**incomplete, "preset_clear": "eco"}
    result = await _update(hass, area_id, {"features": {"climate_control": changed}})
    assert result["errors"] == ERROR


async def test_meta_area_climate_is_validated_the_same_way(hass: HomeAssistant) -> None:
    """N27: a Meta Area runs the same Climate controller and needs a thermostat as well."""
    entry = await _global_entry(hass)
    stored = deepcopy(entry.options.get(CONF_AREAS, {}))
    stored["global"] = {"id": "global", "name": "Global", "type": "meta"}
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_AREAS: stored}
    )
    await hass.async_block_till_done()

    rejected = await _update(
        hass, "global", {"features": {"climate_control": {"preset_clear": "away"}}}
    )
    accepted = await _update(hass, "global", {"features": {"climate_control": VALID}})

    assert rejected["errors"] == ERROR
    assert accepted["ok"], accepted
    assert (
        entry.options[CONF_AREAS]["global"]["features"]["climate_control"]["entity_id"]
        == THERMOSTAT
    )


# --- Individual climate profiles ----------------------------------------------------

CAPABILITIES = {
    "preset_modes": ["away", "home"],
    "hvac_modes": ["off", "heat"],
    "supported_features": 1,
    "min_temp": 7,
    "max_temp": 30,
}
HEAT = {"type": "custom", "hvac_mode": "heat", "temperature": 21}


async def _profile_area(hass: HomeAssistant):
    entry = await _global_entry(hass)
    hass.states.async_set(THERMOSTAT, "heat", CAPABILITIES)
    return entry, await _area(hass, "Bad", {"climate_control": VALID})


def _climate(entry, area_id: str) -> dict:
    return _stored(entry, area_id)["features"]["climate_control"]


async def test_profile_is_saved_with_its_unit_and_survives_parking(
    hass: HomeAssistant,
) -> None:
    """Profile is saved with its unit and survives parking."""
    entry, area_id = await _profile_area(hass)

    result = await _update(
        hass,
        area_id,
        {"features": {"climate_control": {**VALID, "profile_sleep": HEAT}}},
    )

    assert result["ok"], result
    saved = _climate(entry, area_id)
    assert saved["profile_sleep"] == {**HEAT, "temperature_unit": "°C"}
    assert saved["preset_clear"] == "away"

    assert (await _update(hass, area_id, {"features": {}}))["ok"]
    hass.states.async_set(THERMOSTAT, "heat", {**CAPABILITIES, "max_temp": 10})
    # Re-enabling the unchanged parked profile is not blocked by changed capabilities.
    assert (await _update(hass, area_id, {"features": {"climate_control": {}}}))["ok"]
    assert _climate(entry, area_id) == saved


async def test_invalid_profile_is_rejected_atomically(hass: HomeAssistant) -> None:
    """Invalid profile is rejected atomically."""
    entry, area_id = await _profile_area(hass)
    before = _stored(entry, area_id)

    result = await _update(
        hass,
        area_id,
        {
            "clear_timeout": 9,
            "features": {
                "climate_control": {
                    **VALID,
                    "profile_sleep": {**HEAT, "temperature": 80},
                }
            },
        },
    )

    assert result["errors"] == {"climate:profile_sleep": "climate_profile_out_of_range"}
    assert _stored(entry, area_id) == before


async def test_exchanged_thermostat_keeps_profiles_and_blocks_nothing(
    hass: HomeAssistant,
) -> None:
    """Exchanged thermostat keeps profiles and blocks nothing."""
    entry, area_id = await _profile_area(hass)
    climate = {**VALID, "profile_sleep": HEAT}
    assert (await _update(hass, area_id, {"features": {"climate_control": climate}}))[
        "ok"
    ]
    other = "climate.cooling_only"
    hass.states.async_set(other, "cool", {"hvac_modes": ["off", "cool"]})
    saved = _climate(entry, area_id)

    result = await _update(
        hass,
        area_id,
        {
            "clear_timeout": 7,
            "features": {"climate_control": {**saved, "entity_id": other}},
        },
    )

    assert result["ok"], result
    assert _climate(entry, area_id) == {**saved, "entity_id": other}


@pytest.mark.parametrize("presets", [["away", "home"], None])
async def test_options_flow_keeps_individual_profiles(
    hass: HomeAssistant, presets
) -> None:
    """The options flow edits effective presets only and never resets profiles."""
    climate = {
        "entity_id": "climate.flow",
        "preset_clear": "away",
        "preset_sleep": "home",
        "profile_sleep": {**HEAT, "temperature_unit": "°C"},
    }
    flow = object.__new__(OptionsFlowHandler)
    flow.hass = hass
    flow.area = SimpleNamespace(name="Bad")
    flow.area_options = {"features": {"climate_control": deepcopy(climate)}}
    flow.config_entry_options = {}
    entity = SimpleNamespace(capabilities={"preset_modes": presets} if presets else {})
    saved = []

    async def _menu():
        return {"type": "menu"}

    flow.async_step_show_menu = _menu
    flow.async_show_form = lambda **kwargs: saved.append(kwargs) or kwargs

    with (
        patch.object(OptionsFlowHandler, "config_entry", SimpleNamespace(options={})),
        patch(
            "custom_components.adaptive_areas.config_flow.entityreg_async_get",
            return_value=SimpleNamespace(async_get=lambda _entity_id: entity),
        ),
    ):
        form = await flow.async_step_feature_conf_climate_control_select_presets()
        fields = {str(marker) for marker in form["data_schema"].schema}
        assert ("preset_sleep" in fields) is False
        assert ("preset_clear" in fields) is bool(presets)
        user_input = {"climate_occupancy_threshold": 3}
        if presets:
            user_input["preset_clear"] = "home"
        await flow.async_step_feature_conf_climate_control_select_presets(user_input)

    result = flow.area_options["features"]["climate_control"]
    assert result["profile_sleep"] == climate["profile_sleep"]
    assert result["preset_sleep"] == "home"
    assert result["preset_clear"] == ("home" if presets else "away")
    assert result["climate_occupancy_threshold"] == 3
