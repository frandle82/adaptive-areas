"""Existing Repair checks evaluate every Area of a GlobalEntry (RC.6, N31-N40).

A GlobalEntry stores each Area below `options.areas`. The checks read only the top level of
the entry, so feature, brightness and Area Climate problems of an Area were never reported,
and `no_presence_sources` was reported although the Areas had presence sources. Issue IDs
stay per entry (one issue per category, counted over all Areas); no category is added.
"""

from __future__ import annotations

from copy import deepcopy
from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.area_registry import async_get as async_get_area_registry
from homeassistant.helpers.entity_registry import async_get as async_get_entity_registry

from custom_components.adaptive_areas.base.adaptive import AdaptiveArea
from custom_components.adaptive_areas.const import CONF_AREAS, DOMAIN
from custom_components.adaptive_areas.repairs import (
    async_evaluate_config_entry,
    get_repair_summary,
)
from tests.test_retained_feature_reactivation import ws_call

THERMOSTAT = "climate.repairs_thermostat"
NO_THERMOSTAT = {"climate_control": {"preset_clear": "away"}}


async def _global_entry(hass: HomeAssistant):
    flow = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    await hass.async_block_till_done()
    hass.states.async_set(THERMOSTAT, "heat")
    return flow["result"]


async def _store_areas(hass: HomeAssistant, entry, areas: dict[str, dict]) -> dict:
    """Store Area configurations as they are persisted (also incomplete ones from RC.5)."""
    registry = async_get_area_registry(hass)
    stored = deepcopy(entry.options.get(CONF_AREAS, {}))
    ids = {}
    for name, config in areas.items():
        area = registry.async_get_area_by_name(name) or registry.async_create(name)
        stored[area.id] = {"id": area.id, "name": name, "type": "interior", **config}
        ids[name] = area.id
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_AREAS: stored}
    )
    await hass.async_block_till_done()
    return ids


def _motion_sensor(hass: HomeAssistant, area_id: str, key: str) -> None:
    registry = async_get_entity_registry(hass)
    entry = registry.async_get_or_create(
        "binary_sensor", "test", key, suggested_object_id=f"motion_{key}"
    )
    registry.async_update_entity(
        entry.entity_id, area_id=area_id, original_device_class="motion"
    )
    hass.states.async_set(entry.entity_id, "off", {"device_class": "motion"})


def _issue(hass: HomeAssistant, entry, category: str):
    return ir.async_get(hass).async_get_issue(DOMAIN, f"{category}_{entry.entry_id}")


async def test_missing_thermostat_of_an_area_is_reported(hass: HomeAssistant) -> None:
    """N31, N32: an Area with Climate control but no thermostat; a valid Area adds nothing."""
    entry = await _global_entry(hass)
    await _store_areas(
        hass,
        entry,
        {
            "Bad": {"features": NO_THERMOSTAT},
            "Gut": {"features": {"climate_control": {"entity_id": THERMOSTAT}}},
        },
    )

    await async_evaluate_config_entry(hass, entry)

    summary = get_repair_summary(hass, entry)["feature_configuration"]
    assert summary == {
        "count": 1,
        "features": {"climate_control": ["missing_target_entity"]},
    }
    issue = _issue(hass, entry, "invalid_feature_configuration")
    assert issue is not None
    assert issue.translation_placeholders["count"] == "1"


async def test_problems_of_several_areas_are_counted_and_fixed_independently(
    hass: HomeAssistant,
) -> None:
    """N33, N34, N38, N39: every Area counts; fixing one keeps the others reported."""
    entry = await _global_entry(hass)
    ids = await _store_areas(
        hass,
        entry,
        {
            "Bad": {"features": NO_THERMOSTAT},
            "Flur": {"features": {"wasp_in_a_box": {}}},
            "Kammer": {"features": {"ble_trackers": {}}},
        },
    )
    await async_evaluate_config_entry(hass, entry)
    summary = get_repair_summary(hass, entry)["feature_configuration"]
    assert summary["count"] == 3
    assert summary["features"] == {
        "ble_trackers": ["missing_tracker_entities"],
        "climate_control": ["missing_target_entity"],
        "wasp_in_a_box": ["missing_aggregation"],
    }

    # Fix only the Climate Area: the issue stays for the other two Areas.
    stored = deepcopy(entry.options[CONF_AREAS])
    stored[ids["Bad"]]["features"]["climate_control"]["entity_id"] = THERMOSTAT
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_AREAS: stored}
    )
    await hass.async_block_till_done()
    await async_evaluate_config_entry(hass, entry)

    issue = _issue(hass, entry, "invalid_feature_configuration")
    assert issue is not None
    assert issue.translation_placeholders["count"] == "2"


async def test_wasp_with_aggregates_is_not_reported(hass: HomeAssistant) -> None:
    """N38: the existing rule itself is unchanged (Wasp needs aggregates)."""
    entry = await _global_entry(hass)
    await _store_areas(
        hass, entry, {"Flur": {"features": {"wasp_in_a_box": {}, "aggregates": {}}}}
    )
    await async_evaluate_config_entry(hass, entry)
    assert get_repair_summary(hass, entry)["feature_configuration"]["count"] == 0
    assert _issue(hass, entry, "invalid_feature_configuration") is None


async def test_parked_feature_is_not_reported(hass: HomeAssistant) -> None:
    """N37: a disabled (parked) incomplete Climate configuration is no problem."""
    entry = await _global_entry(hass)
    await _store_areas(
        hass, entry, {"Bad": {"features": {}, "retained_features": NO_THERMOSTAT}}
    )
    await async_evaluate_config_entry(hass, entry)
    assert get_repair_summary(hass, entry)["feature_configuration"]["count"] == 0
    assert _issue(hass, entry, "invalid_feature_configuration") is None


async def test_setup_and_reload_evaluate_the_global_entry_once(
    hass: HomeAssistant,
) -> None:
    """N35: setup and reload evaluate the GlobalEntry (as for single-Area entries), no duplicates."""
    entry = await _global_entry(hass)
    await _store_areas(hass, entry, {"Bad": {"features": NO_THERMOSTAT}})
    # The options update reloaded the entry; no explicit evaluation here.
    assert _issue(hass, entry, "invalid_feature_configuration") is not None

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    ours = [
        issue_id
        for (domain, issue_id) in ir.async_get(hass).issues
        if domain == DOMAIN and issue_id.startswith("invalid_feature_configuration")
    ]
    assert ours == [f"invalid_feature_configuration_{entry.entry_id}"]


async def test_failed_setup_keeps_an_existing_repair_issue(
    hass: HomeAssistant,
) -> None:
    """R03: the successful-end evaluation cannot clear an issue on failed setup."""
    entry = await _global_entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    ids = await _store_areas(hass, entry, {"Bad": {"features": NO_THERMOSTAT}})
    await async_evaluate_config_entry(hass, entry)
    assert _issue(hass, entry, "invalid_feature_configuration") is not None

    stored = deepcopy(entry.options[CONF_AREAS])
    stored[ids["Bad"]]["features"]["climate_control"]["entity_id"] = THERMOSTAT
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_AREAS: stored}
    )
    with patch.object(
        AdaptiveArea, "initialize", side_effect=RuntimeError("initialise failed")
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _issue(hass, entry, "invalid_feature_configuration") is not None


async def test_incomplete_initialisation_creates_no_repair_issue(
    hass: HomeAssistant,
) -> None:
    """R04: a failed container setup never evaluates its incomplete runtime."""
    entry = await _global_entry(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await _store_areas(hass, entry, {"Bad": {"features": NO_THERMOSTAT}})
    assert _issue(hass, entry, "invalid_feature_configuration") is None

    with patch.object(
        AdaptiveArea, "initialize", side_effect=RuntimeError("initialise failed")
    ):
        assert not await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _issue(hass, entry, "invalid_feature_configuration") is None


async def test_deleting_the_faulty_area_clears_its_issue(hass: HomeAssistant) -> None:
    """N36: the issue disappears with the last faulty Area; other issues are not touched."""
    entry = await _global_entry(hass)
    ids = await _store_areas(
        hass,
        entry,
        {
            "Bad": {"features": NO_THERMOSTAT},
            "Gut": {"features": {"climate_control": {"entity_id": THERMOSTAT}}},
        },
    )
    assert _issue(hass, entry, "invalid_feature_configuration") is not None

    result = await ws_call(hass, "adaptive_areas/delete_area", area_id=ids["Bad"])

    assert result["ok"], result
    await hass.async_block_till_done()
    assert _issue(hass, entry, "invalid_feature_configuration") is None


async def test_presence_sources_are_counted_per_area(hass: HomeAssistant) -> None:
    """The top-level check reported missing presence sources although the Area had one."""
    entry = await _global_entry(hass)
    ids = await _store_areas(hass, entry, {"Mit Sensor": {}})
    _motion_sensor(hass, ids["Mit Sensor"], "with_sensor")
    await async_evaluate_config_entry(hass, entry)
    assert get_repair_summary(hass, entry)["presence"]["problem"] is None
    assert _issue(hass, entry, "no_presence_sources") is None

    await _store_areas(hass, entry, {"Ohne Sensor": {}})
    await async_evaluate_config_entry(hass, entry)
    assert get_repair_summary(hass, entry)["presence"]["problem"] == (
        "no_presence_sources"
    )
    assert _issue(hass, entry, "no_presence_sources") is not None


async def test_brightness_and_area_climate_problems_of_an_area_are_reported(
    hass: HomeAssistant,
) -> None:
    """Brightness limits, Area Climate sources and its entity references per Area."""
    entry = await _global_entry(hass)
    hass.states.async_set("light.repairs_lamp", "off")
    hass.states.async_set("light.repairs_not_a_window", "off")
    await _store_areas(
        hass,
        entry,
        {
            "Licht": {
                "features": {
                    "light_groups": {
                        "overhead_lights": ["light.repairs_lamp"],
                        "overhead_lights_brightness": "require_dark",
                    }
                }
            },
            "Klima": {
                "features": {"environment": {}},
                "area_temperature_sensor": "sensor.repairs_missing",
                "relevant_windows": ["light.repairs_not_a_window"],
            },
        },
    )
    await async_evaluate_config_entry(hass, entry)
    summary = get_repair_summary(hass, entry)

    assert "missing_brightness_limits" in summary["brightness_configuration"]["reasons"]
    assert summary["environment"]["enabled"] is True
    assert summary["environment"]["problem"] == "environment_without_sources"
    assert summary["missing_entities"]["category_counts"].get("area_climate") == 1
    assert summary["invalid_entities"]["category_counts"].get("room_climate") == 1


async def test_evaluation_adds_no_listener_and_no_timer(hass: HomeAssistant) -> None:
    """N40: the evaluation reads configuration only."""
    entry = await _global_entry(hass)
    await _store_areas(hass, entry, {"Bad": {"features": NO_THERMOSTAT}})
    # A first evaluation settles Home Assistant's own issue registry store (its delayed save
    # registers one final-write listener); the measured evaluations then must add nothing.
    await async_evaluate_config_entry(hass, entry)
    await hass.async_block_till_done()
    listeners = dict(hass.bus.async_listeners())
    timers = len(hass.loop._scheduled)  # pylint: disable=protected-access

    await async_evaluate_config_entry(hass, entry)
    await async_evaluate_config_entry(hass, entry)

    assert dict(hass.bus.async_listeners()) == listeners
    assert len(hass.loop._scheduled) == timers  # pylint: disable=protected-access
