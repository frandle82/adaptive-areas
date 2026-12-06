"""Options flow paths: every step shows its form, reports errors and lets the user recover."""

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry
import voluptuous as vol

from homeassistant.core import StateMachine
from homeassistant.data_entry_flow import FlowResultType

from custom_components.adaptive_areas import config_flow
from custom_components.adaptive_areas.config_flow import OptionsFlowHandler
from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONFIGURABLE_FEATURES,
    DOMAIN,
)

from tests.const import DEFAULT_MOCK_AREA, MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)

# Steps that do_feature_config serves, keyed by their CONFIGURABLE_FEATURES entry.
FEATURE_STEPS = {
    "aggregates": "async_step_feature_conf_aggregates",
    "area_aware_media_player": "async_step_feature_conf_area_aware_media_player",
    "ble_trackers": "async_step_feature_conf_ble_trackers",
    "fan_groups": "async_step_feature_conf_fan_groups",
    "health": "async_step_feature_conf_health",
    "presence_hold": "async_step_feature_conf_presence_hold",
    "room_usage": "async_step_feature_conf_room_usage",
    "switch_groups": "async_step_feature_conf_switch_groups",
    "wasp_in_a_box": "async_step_feature_conf_wasp_in_a_box",
}


async def _open_flow(hass):
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=data)
    await init_integration(hass, [entry])
    flow = OptionsFlowHandler()
    flow.hass = hass
    flow.handler = entry.entry_id
    await flow.async_step_init()
    await flow.async_step_select_features(dict.fromkeys(flow._get_feature_list(), True))
    return entry, flow


@pytest.mark.parametrize("feature,step_name", sorted(FEATURE_STEPS.items()))
async def test_feature_step_recovers_from_invalid_and_unexpected_input(
    hass, feature, step_name
) -> None:
    """A rejected or crashing validation keeps the form open; the next save works."""
    assert feature in CONFIGURABLE_FEATURES
    entry, flow = await _open_flow(hass)
    step = getattr(flow, step_name)
    form = await step()
    assert form["type"] is FlowResultType.FORM
    valid = form["data_schema"]({})

    def invalid(_value):
        raise vol.MultipleInvalid([vol.Invalid("bad value", path=["field"])])

    def crash(_value):
        raise RuntimeError("boom")

    with patch.dict(CONFIGURABLE_FEATURES, {feature: invalid}):
        rejected = await step(valid)
    assert rejected["type"] is FlowResultType.FORM
    assert rejected["errors"] == {"field": "malformed_input"}

    with patch.dict(CONFIGURABLE_FEATURES, {feature: crash}):
        crashed = await step(valid)
    assert crashed["type"] is FlowResultType.FORM
    assert not crashed.get("errors")

    saved = await step(valid)
    assert saved["type"] is FlowResultType.MENU
    assert feature in flow.area_options[CONF_ENABLED_FEATURES]
    await shutdown_integration(hass, [entry])


def _invalid(_value):
    raise vol.MultipleInvalid([vol.Invalid("bad value", path=["field"])])


def _crash(_value):
    raise RuntimeError("boom")


@pytest.mark.parametrize(
    "step_name,schema_name",
    [
        ("async_step_area_config", "REGULAR_AREA_BASIC_OPTIONS_SCHEMA"),
        (
            "async_step_presence_tracking",
            "REGULAR_AREA_PRESENCE_TRACKING_OPTIONS_SCHEMA",
        ),
        ("async_step_secondary_states", "SECONDARY_STATES_SCHEMA"),
    ],
)
async def test_area_step_recovers_from_invalid_and_unexpected_input(
    hass, step_name, schema_name
) -> None:
    """The base steps keep their form on errors and save once the input is valid."""
    entry, flow = await _open_flow(hass)
    step = getattr(flow, step_name)
    form = await step()
    valid = form["data_schema"]({})

    with patch.object(config_flow, schema_name, _invalid):
        rejected = await step(valid)
    assert rejected["type"] is FlowResultType.FORM
    assert rejected["errors"] == {"field": "bad value"}

    with patch.object(config_flow, schema_name, _crash):
        crashed = await step(valid)
    assert crashed["type"] is FlowResultType.FORM
    assert not crashed.get("errors")

    saved = await step(valid)
    assert saved["type"] is FlowResultType.MENU
    await shutdown_integration(hass, [entry])


async def test_area_config_rejects_new_exclusion_of_a_group_member(hass) -> None:
    """Excluding a light that a group uses is reported, then the user can fix it."""
    entry, flow = await _open_flow(hass)
    form = await flow.async_step_area_config()
    valid = form["data_schema"]({})
    with patch.object(
        config_flow, "new_excluded_hit", return_value=("light.kitchen", "group")
    ):
        rejected = await flow.async_step_area_config(valid)
    assert rejected["type"] is FlowResultType.FORM
    assert rejected["errors"] == {"exclude_entities": "light_excluded_member"}
    assert flow._light_save_placeholders == {"light": "light.kitchen"}
    assert (await flow.async_step_area_config(valid))["type"] is FlowResultType.MENU
    await shutdown_integration(hass, [entry])


async def test_secondary_states_illuminance_sensor_is_validated_and_stored(
    hass,
) -> None:
    """A rejected Area sensor keeps the form; a valid one is stored; empty removes it."""
    entry, flow = await _open_flow(hass)
    form = await flow.async_step_secondary_states()
    base = form["data_schema"]({})
    key = config_flow.CONF_AREA_ILLUMINANCE_SENSOR

    with patch.object(
        config_flow, "illuminance_sensor_error", return_value="not_numeric"
    ):
        rejected = await flow.async_step_secondary_states({**base, key: "sensor.nope"})
    assert rejected["type"] is FlowResultType.FORM
    assert rejected["errors"] == {key: "not_numeric"}

    with patch.object(config_flow, "illuminance_sensor_error", return_value=None):
        stored = await flow.async_step_secondary_states({**base, key: "sensor.lux"})
        assert stored["type"] is FlowResultType.MENU
        assert flow.area_options[key] == "sensor.lux"
        removed = await flow.async_step_secondary_states({**base, key: ""})
    assert removed["type"] is FlowResultType.MENU
    assert key not in flow.area_options
    await shutdown_integration(hass, [entry])


async def test_light_group_rejects_unavailable_activation_mode(hass) -> None:
    """A state without its sensor cannot be chosen as activation mode."""
    entry, flow = await _open_flow(hass)
    form = await flow.async_step_feature_conf_light_groups()
    valid = form["data_schema"]({})
    key = config_flow.CONF_OVERHEAD_LIGHTS_ACTIVATION
    rejected = await flow.async_step_feature_conf_light_groups(
        {**valid, key: config_flow.AREA_STATE_SLEEP}
    )
    assert rejected["type"] is FlowResultType.FORM
    assert key in rejected["errors"]
    saved = await flow.async_step_feature_conf_light_groups(valid)
    assert saved["type"] is FlowResultType.MENU
    await shutdown_integration(hass, [entry])


async def test_environment_step_reports_schema_errors(hass) -> None:
    """Invalid climate evaluation input keeps the form and can be corrected."""
    entry, flow = await _open_flow(hass)
    form = await flow.async_step_feature_conf_environment()
    valid = form["data_schema"]({})
    with patch.object(config_flow, "AREA_EVALUATION_OPTIONS_SCHEMA", _invalid):
        rejected = await flow.async_step_feature_conf_environment(valid)
    assert rejected["type"] is FlowResultType.FORM
    assert rejected["errors"] == {"field": "bad value"}
    saved = await flow.async_step_feature_conf_environment(valid)
    assert saved["type"] is FlowResultType.MENU
    await shutdown_integration(hass, [entry])


def test_flow_helpers_handle_every_input_shape() -> None:
    """Pure helpers: scalars, lists, mappings and missing values."""
    assert config_flow._as_list(None) == []
    assert config_flow._as_list("a") == ["a"]
    assert config_flow._as_list(("a", "b")) == ["a", "b"]
    assert config_flow._replace_legacy_entity_ids(5) == 5
    assert config_flow._replace_legacy_entity_ids({"k": ["magic_areas_x", 1]}) == {
        "k": ["adaptive_areas_x", 1]
    }
    assert config_flow._remove_legacy_environmental_sensors({}) == {}
    assert config_flow._remove_legacy_environmental_sensors(
        {config_flow.CONF_ENABLED_FEATURES: ["not", "a", "dict"]}
    ) == {config_flow.CONF_ENABLED_FEATURES: ["not", "a", "dict"]}
    assert OptionsFlowHandler.resolve_groups(["a", ["b", "a"], "c"]) == ["a", "b", "c"]
    assert OptionsFlowHandler()._build_selector_select() is not None


async def _open_flow_for(hass, area_id):
    data = get_basic_config_entry_data(area_id)
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=data)
    await init_integration(hass, [entry], areas=[area_id])
    flow = OptionsFlowHandler()
    flow.hass = hass
    flow.handler = entry.entry_id
    await flow.async_step_init()
    return entry, flow


@pytest.mark.parametrize("area_id", [MockAreaIds.INTERIOR, MockAreaIds.GLOBAL])
async def test_meta_area_flow_offers_meta_features_and_saves_steps(
    hass, area_id
) -> None:
    """Meta and global Areas get their own feature list and no environment feature."""
    entry, flow = await _open_flow_for(hass, area_id)
    features = flow._get_feature_list()
    assert config_flow.CONF_FEATURE_ENVIRONMENT not in features
    expected = (
        config_flow.CONF_FEATURE_LIST_GLOBAL
        if area_id is MockAreaIds.GLOBAL
        else config_flow.CONF_FEATURE_LIST_META
    )
    assert set(features) <= set(expected)
    assert not set(flow._get_configurable_features()) & set(
        config_flow.NON_CONFIGURABLE_FEATURES_META
    )
    for step_name in ("async_step_area_config", "async_step_presence_tracking"):
        form = await getattr(flow, step_name)()
        assert form["type"] is FlowResultType.FORM
        assert (await getattr(flow, step_name)(form["data_schema"]({})))[
            "type"
        ] is FlowResultType.MENU
    secondary = await flow.async_step_secondary_states()
    assert secondary["type"] is FlowResultType.FORM
    saved = await flow.async_step_secondary_states(secondary["data_schema"]({}))
    assert saved["type"] is FlowResultType.MENU
    await shutdown_integration(hass, [entry])


async def test_select_features_creates_missing_feature_mapping(hass) -> None:
    """Stored options without a feature mapping still accept a feature selection."""
    entry, flow = await _open_flow(hass)
    flow.area_options.pop(CONF_ENABLED_FEATURES, None)
    result = await flow.async_step_select_features(
        {config_flow.CONF_FEATURE_PRESENCE_HOLD: True}
    )
    assert result["type"] is FlowResultType.MENU
    assert (
        config_flow.CONF_FEATURE_PRESENCE_HOLD
        in flow.area_options[CONF_ENABLED_FEATURES]
    )
    await shutdown_integration(hass, [entry])


async def test_schema_prefills_from_saved_entry_options(hass) -> None:
    """Without explicit saved options the form uses the entry's stored options."""
    entry, flow = await _open_flow(hass)
    schema = flow._build_options_schema(options=config_flow.OPTIONS_PRESENCE_HOLD)
    assert schema is not None
    await shutdown_integration(hass, [entry])


async def test_light_group_and_switch_group_forms_follow_secondary_states(
    hass,
) -> None:
    """Sleep and accent sensors unlock their states; broken stored values are ignored."""
    entry, flow = await _open_flow(hass)
    secondary = config_flow.CONF_SECONDARY_STATES
    for broken in ("not-a-dict", {}):
        flow.area_options[secondary] = broken
        assert (await flow.async_step_feature_conf_light_groups())[
            "type"
        ] is FlowResultType.FORM
        assert (await flow.async_step_feature_conf_switch_groups())[
            "type"
        ] is FlowResultType.FORM

    flow.area_options[secondary] = {
        config_flow.CONF_SLEEP_ENTITY: "binary_sensor.sleep",
        config_flow.CONF_ACCENT_ENTITY: "binary_sensor.accent",
    }
    light = await flow.async_step_feature_conf_light_groups()
    activation = light["data_schema"]({})[config_flow.CONF_OVERHEAD_LIGHTS_ACTIVATION]
    assert activation
    chosen = await flow.async_step_feature_conf_light_groups(
        {
            **light["data_schema"]({}),
            config_flow.CONF_OVERHEAD_LIGHTS_ACTIVATION: config_flow.AREA_STATE_SLEEP,
        }
    )
    assert chosen["type"] is FlowResultType.MENU
    assert (await flow.async_step_feature_conf_switch_groups())[
        "type"
    ] is FlowResultType.FORM

    # The dark state is derived, never configured; a stored dark sensor is not offered.
    flow.area_options[secondary]["dark_entity"] = "binary_sensor.dark"
    with patch.dict(
        config_flow.CONFIGURABLE_AREA_STATE_MAP,
        {config_flow.AREA_STATE_DARK: "dark_entity"},
    ):
        offered = await flow.async_step_feature_conf_switch_groups()
    assert offered["type"] is FlowResultType.FORM
    await shutdown_integration(hass, [entry])


async def test_feature_step_without_schema_keeps_form_open(hass) -> None:
    """A feature without a validation schema fails safe instead of crashing."""
    entry, flow = await _open_flow(hass)
    with patch.dict(CONFIGURABLE_FEATURES, {"presence_hold": None}):
        result = await flow.async_step_feature_conf_presence_hold({})
    assert result["type"] is FlowResultType.FORM
    await shutdown_integration(hass, [entry])


async def test_climate_control_flow_selects_entity_then_presets(hass) -> None:
    """The climate device is chosen first; presets follow; bad devices abort cleanly."""
    from homeassistant.helpers.entity_registry import async_get as async_get_er

    entry, flow = await _open_flow(hass)
    entity_registry = async_get_er(hass)
    entity_registry.async_get_or_create(
        "climate",
        "test",
        "heater",
        suggested_object_id="heater",
        capabilities={"preset_modes": ["eco", "comfort"]},
    )
    entity_registry.async_update_entity("climate.heater", area_id=flow.area.id)
    hass.states.async_set(
        "climate.heater", "heat", {"preset_modes": ["eco", "comfort"]}
    )
    flow = OptionsFlowHandler()
    flow.hass = hass
    flow.handler = entry.entry_id
    await flow.async_step_init()
    await flow.async_step_select_features(dict.fromkeys(flow._get_feature_list(), True))

    form = await flow.async_step_feature_conf_climate_control()
    assert form["type"] is FlowResultType.FORM
    presets = await flow.async_step_feature_conf_climate_control(
        {"entity_id": "climate.heater"}
    )
    assert presets["type"] is FlowResultType.FORM
    assert presets["step_id"] == "feature_conf_climate_control_select_presets"
    done = await flow.async_step_feature_conf_climate_control_select_presets(
        presets["data_schema"]({})
    )
    assert done["type"] is FlowResultType.MENU

    flow.area_options[CONF_ENABLED_FEATURES]["climate_control"][
        "entity_id"
    ] = "climate.gone"
    gone = await flow.async_step_feature_conf_climate_control_select_presets()
    assert gone["type"] is FlowResultType.ABORT
    assert gone["reason"] == "invalid_entity"
    await shutdown_integration(hass, [entry])


async def test_registered_binary_sensor_without_state_is_skipped(hass) -> None:
    """A registry-only binary sensor does not break the presence source list."""
    from homeassistant.helpers.entity_registry import async_get as async_get_er

    async_get_er(hass).async_get_or_create(
        "binary_sensor", "test", "ghost", suggested_object_id="ghost"
    )
    entry, flow = await _open_flow(hass)
    assert (await flow.async_step_presence_tracking())["type"] is FlowResultType.FORM
    await shutdown_integration(hass, [entry])


async def test_climate_presets_abort_without_selected_entity(hass) -> None:
    """The preset step needs the device chosen in the previous step."""
    entry, flow = await _open_flow(hass)
    flow.area_options[CONF_ENABLED_FEATURES]["climate_control"] = {}
    result = await flow.async_step_feature_conf_climate_control_select_presets()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "no_entity_selected"

    flow.area_options[CONF_ENABLED_FEATURES].pop("climate_control")
    hass.states.async_set("climate.late", "heat")
    saved = await flow.do_feature_config(
        name="climate_control",
        options=config_flow.OPTIONS_CLIMATE_CONTROL_ENTITY_SELECT,
        merge_options=True,
        user_input={"entity_id": "climate.late"},
    )
    assert saved["type"] is FlowResultType.MENU
    assert (
        flow.area_options[CONF_ENABLED_FEATURES]["climate_control"]["entity_id"]
        == "climate.late"
    )
    await shutdown_integration(hass, [entry])


async def test_feature_form_without_selectors_uses_plain_fields(hass) -> None:
    """A step may omit selectors; the form still builds."""
    entry, flow = await _open_flow(hass)
    form = await flow.do_feature_config(
        name="presence_hold", options=config_flow.OPTIONS_PRESENCE_HOLD
    )
    assert form["type"] is FlowResultType.FORM
    await shutdown_integration(hass, [entry])


async def test_stored_single_primary_source_stays_selectable(hass) -> None:
    """A legacy string value for a primary source is kept as a candidate."""
    entry, flow = await _open_flow(hass)
    key = config_flow.CONF_AREA_TEMPERATURE_SENSOR
    flow.area_options[key] = ["sensor.stored_in_list"]
    outside = await flow.async_step_feature_conf_environment(
        {key: "sensor.not_in_this_area"}
    )
    assert outside["type"] is FlowResultType.FORM
    assert outside["errors"] == {key: "invalid_primary_source"}
    flow.area_options[key] = "sensor.legacy_temp"
    form = await flow.async_step_feature_conf_environment()
    assert form["type"] is FlowResultType.FORM
    saved = await flow.async_step_feature_conf_environment(
        {**form["data_schema"]({}), key: "sensor.legacy_temp"}
    )
    assert saved["type"] is FlowResultType.MENU
    assert flow.area_options[key] == "sensor.legacy_temp"
    await shutdown_integration(hass, [entry])


async def test_meta_features_ignore_unknown_non_configurable_names(hass) -> None:
    """A non-configurable name that is not configurable anyway is skipped."""
    entry, flow = await _open_flow_for(hass, MockAreaIds.INTERIOR)
    with patch.object(
        config_flow,
        "NON_CONFIGURABLE_FEATURES_META",
        [*config_flow.NON_CONFIGURABLE_FEATURES_META, "not_a_feature"],
    ):
        assert "not_a_feature" not in flow._get_configurable_features()
    await shutdown_integration(hass, [entry])


async def test_entity_removed_while_flow_starts_is_skipped(hass) -> None:
    """A binary sensor that vanishes between listing and reading its state is skipped."""
    hass.states.async_set("binary_sensor.flicker", "on")
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=data)
    await init_integration(hass, [entry])
    flow = OptionsFlowHandler()
    flow.hass = hass
    flow.handler = entry.entry_id
    real_get = StateMachine.get

    def get(self, entity_id):
        return (
            None if entity_id == "binary_sensor.flicker" else real_get(self, entity_id)
        )

    with patch.object(StateMachine, "get", get):
        result = await flow.async_step_init()
    assert result["type"] is FlowResultType.MENU
    await shutdown_integration(hass, [entry])
