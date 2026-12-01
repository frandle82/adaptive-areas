"""Aggregating sensors with the reduced catalog on a real Home Assistant instance.

Covers the config entry migration (former defaults are kept), the new defaults for
current configurations, the maximum of air pollutants, unit handling, unknown and
unavailable sources, classes created because another feature needs them, the save
rule for no longer offered classes, unique IDs and Meta Areas.
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.binary_sensor import (
    DOMAIN as BINARY_SENSOR_DOMAIN,
    BinarySensorDeviceClass,
)
from homeassistant.components.sensor.const import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
)
from homeassistant.const import (
    CONCENTRATION_PARTS_PER_MILLION,
    PERCENTAGE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfElectricCurrent,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.adaptive_areas import async_migrate_entry
from custom_components.adaptive_areas.area_config import async_update_area
from custom_components.adaptive_areas.binary_sensor import (
    discover_binary_aggregate_source_groups,
)
from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES,
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_WASP_IN_A_BOX,
    CONF_GLOBAL_ENTRY,
    CONF_WASP_IN_A_BOX_DELAY,
    DATA_AREA_OBJECT,
    DOMAIN,
    GLOBAL_ENTRY_UNIQUE_ID,
    MODULE_DATA,
    AdaptiveAreasFeatureInfoAggregates,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.helpers.aggregate_catalog import (
    LEGACY_DEFAULT_BINARY_SENSOR_CLASSES,
    LEGACY_DEFAULT_SENSOR_CLASSES,
)
from custom_components.adaptive_areas.helpers.entity_identity import generated_ids
from custom_components.adaptive_areas.sensor import discover_aggregate_source_groups

from tests.const import DEFAULT_MOCK_AREA, MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor, MockSensor

SLUG = DEFAULT_MOCK_AREA.value


def _aggregate_id(domain: str, device_class: str, slug: str = SLUG) -> str:
    return f"{domain}.adaptive_areas_aggregates_{slug}_aggregate_{device_class}"


def _entry(
    aggregates: dict[str, Any], *, minor: int, **features: Any
) -> MockConfigEntry:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {CONF_FEATURE_AGGREGATION: aggregates, **features}
    return MockConfigEntry(domain=DOMAIN, data=data, version=2, minor_version=minor)


def _sensor(name: str, device_class: str, value: Any, unit: str | None) -> MockSensor:
    attributes = {"unit_of_measurement": unit} if unit else {}
    return MockSensor(
        name=name,
        unique_id=name,
        native_value=value,
        device_class=device_class,
        native_unit_of_measurement=unit,
        unit_of_measurement=unit,
        extra_state_attributes=attributes,
    )


def _binary(name: str, device_class: str) -> MockBinarySensor:
    return MockBinarySensor(name=name, unique_id=name, device_class=device_class)


def _area(hass: HomeAssistant, entry: MockConfigEntry):
    return hass.data[MODULE_DATA][entry.entry_id][DATA_AREA_OBJECT]


async def test_migration_keeps_every_former_default_aggregate(
    hass: HomeAssistant,
) -> None:
    """A 2.11 entry without a selection keeps its aggregates and their IDs."""
    await setup_mock_entities(
        hass,
        BINARY_SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _binary("connectivity_a", BinarySensorDeviceClass.CONNECTIVITY),
                _binary("connectivity_b", BinarySensorDeviceClass.CONNECTIVITY),
            ]
        },
    )
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _sensor("current_a", SensorDeviceClass.CURRENT, 1, "A"),
                _sensor("current_b", SensorDeviceClass.CURRENT, 2, "A"),
            ]
        },
    )
    entry = _entry({CONF_AGGREGATES_MIN_ENTITIES: 1}, minor=11)
    await init_integration(hass, [entry])
    try:
        assert entry.minor_version == AdaptiveConfigEntryVersion.MINOR == 12
        stored = entry.data[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION]
        assert stored[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] == list(
            LEGACY_DEFAULT_SENSOR_CLASSES
        )
        assert stored[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] == list(
            LEGACY_DEFAULT_BINARY_SENSOR_CLASSES
        )
        assert stored[CONF_AGGREGATES_MIN_ENTITIES] == 1

        registry = er.async_get(hass)
        for domain, device_class, expected in (
            (BINARY_SENSOR_DOMAIN, "connectivity", None),
            (SENSOR_DOMAIN, "current", "3.0"),
        ):
            entity_id = _aggregate_id(domain, device_class)
            state = hass.states.get(entity_id)
            assert state is not None, entity_id
            if expected is not None:
                assert float(state.state) == float(expected)
            entry_reg = registry.async_get(entity_id)
            assert entry_reg is not None
            assert (
                entry_reg.unique_id
                == generated_ids(
                    AdaptiveAreasFeatureInfoAggregates, domain, SLUG, device_class
                )[1]
            )
    finally:
        await shutdown_integration(hass, [entry])


async def test_explicit_selection_is_not_touched_by_the_migration(
    hass: HomeAssistant,
) -> None:
    """A stored selection, also one with removed classes, stays exactly as it was."""
    entry = _entry(
        {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["pressure", "temperature"],
            CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["motion"],
        },
        minor=11,
    )
    await init_integration(hass, [entry])
    try:
        stored = entry.data[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION]
        assert stored[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] == [
            "pressure",
            "temperature",
        ]
        assert stored[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] == ["motion"]
    finally:
        await shutdown_integration(hass, [entry])


async def test_global_entry_migration_writes_the_former_defaults_per_area(
    hass: HomeAssistant,
) -> None:
    """Every GlobalEntry Area without a selection keeps the former defaults."""
    kitchen = get_basic_config_entry_data(MockAreaIds.KITCHEN)
    kitchen[CONF_ENABLED_FEATURES] = {CONF_FEATURE_AGGREGATION: {}}
    living = get_basic_config_entry_data(MockAreaIds.LIVING_ROOM)
    living[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["humidity"]}
    }
    dining = get_basic_config_entry_data(MockAreaIds.DINING_ROOM)
    dining[CONF_ENABLED_FEATURES] = {}
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=GLOBAL_ENTRY_UNIQUE_ID,
        version=2,
        minor_version=11,
        data={CONF_GLOBAL_ENTRY: True},
        options={
            CONF_AREAS: {
                "kitchen": kitchen,
                "living_room": living,
                "dining_room": dining,
            }
        },
    )
    entry.add_to_hass(hass)

    assert await async_migrate_entry(hass, entry)

    areas = entry.options[CONF_AREAS]
    assert entry.minor_version == 12
    assert areas["kitchen"][CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION] == {
        CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: list(LEGACY_DEFAULT_SENSOR_CLASSES),
        CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: list(
            LEGACY_DEFAULT_BINARY_SENSOR_CLASSES
        ),
    }
    living_aggregates = areas["living_room"][CONF_ENABLED_FEATURES][
        CONF_FEATURE_AGGREGATION
    ]
    assert living_aggregates[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] == ["humidity"]
    assert living_aggregates[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] == list(
        LEGACY_DEFAULT_BINARY_SENSOR_CLASSES
    )
    assert areas["dining_room"] == dining

    # A current GlobalEntry is not migrated again: a missing selection means the
    # new defaults from now on.
    areas["dining_room"][CONF_ENABLED_FEATURES] = {CONF_FEATURE_AGGREGATION: {}}
    hass.config_entries.async_update_entry(entry, options={CONF_AREAS: areas})
    assert await async_migrate_entry(hass, entry)
    assert entry.options[CONF_AREAS]["dining_room"][CONF_ENABLED_FEATURES] == {
        CONF_FEATURE_AGGREGATION: {}
    }


async def test_new_configuration_uses_the_reduced_defaults(
    hass: HomeAssistant,
) -> None:
    """A current entry creates whitelisted defaults only; power stays off."""
    await setup_mock_entities(
        hass,
        BINARY_SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _binary("connectivity_a", BinarySensorDeviceClass.CONNECTIVITY),
                _binary("smoke_a", BinarySensorDeviceClass.SMOKE),
            ]
        },
    )
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _sensor(
                    "temp_a",
                    SensorDeviceClass.TEMPERATURE,
                    20,
                    UnitOfTemperature.CELSIUS,
                ),
                _sensor(
                    "current_a",
                    SensorDeviceClass.CURRENT,
                    1,
                    UnitOfElectricCurrent.AMPERE,
                ),
                _sensor("power_a", SensorDeviceClass.POWER, 100, UnitOfPower.WATT),
            ]
        },
    )
    entry = _entry({CONF_AGGREGATES_MIN_ENTITIES: 1}, minor=12)
    await init_integration(hass, [entry])
    try:
        assert hass.states.get(_aggregate_id(SENSOR_DOMAIN, "temperature")) is not None
        assert hass.states.get(_aggregate_id(BINARY_SENSOR_DOMAIN, "smoke")) is not None
        assert hass.states.get(_aggregate_id(SENSOR_DOMAIN, "current")) is None
        assert (
            hass.states.get(_aggregate_id(BINARY_SENSOR_DOMAIN, "connectivity")) is None
        )
        assert hass.states.get(_aggregate_id(SENSOR_DOMAIN, "power")) is None
    finally:
        await shutdown_integration(hass, [entry])


async def test_optional_power_is_summed_when_selected(hass: HomeAssistant) -> None:
    """Power is created only when selected and sums its sources."""
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _sensor("power_a", SensorDeviceClass.POWER, 100, UnitOfPower.WATT),
                _sensor("power_b", SensorDeviceClass.POWER, 50, UnitOfPower.WATT),
            ]
        },
    )
    entry = _entry(
        {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["power"],
        },
        minor=12,
    )
    await init_integration(hass, [entry])
    try:
        state = hass.states.get(_aggregate_id(SENSOR_DOMAIN, "power"))
        assert state is not None
        assert float(state.state) == 150
    finally:
        await shutdown_integration(hass, [entry])


async def test_pollutants_use_the_highest_value_and_skip_missing_values(
    hass: HomeAssistant,
) -> None:
    """CO2 uses the maximum; unknown and unavailable sources are not counted."""
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _sensor(
                    "co2_a", SensorDeviceClass.CO2, 400, CONCENTRATION_PARTS_PER_MILLION
                ),
                _sensor(
                    "co2_b",
                    SensorDeviceClass.CO2,
                    1200,
                    CONCENTRATION_PARTS_PER_MILLION,
                ),
            ]
        },
    )
    entry = _entry({CONF_AGGREGATES_MIN_ENTITIES: 1}, minor=12)
    await init_integration(hass, [entry])
    try:
        aggregate = _aggregate_id(SENSOR_DOMAIN, "carbon_dioxide")
        assert float(hass.states.get(aggregate).state) == 1200

        unit = {"unit_of_measurement": CONCENTRATION_PARTS_PER_MILLION}
        hass.states.async_set("sensor.co2_b", STATE_UNAVAILABLE, unit)
        await hass.async_block_till_done()
        assert float(hass.states.get(aggregate).state) == 400
        assert hass.states.get(aggregate).attributes["unavailable_count"] == 1

        hass.states.async_set("sensor.co2_a", STATE_UNKNOWN, unit)
        await hass.async_block_till_done()
        # No valid source: never a guessed value.
        assert hass.states.get(aggregate).state in (STATE_UNAVAILABLE, STATE_UNKNOWN)

        hass.states.async_set("sensor.co2_a", "650", unit)
        await hass.async_block_till_done()
        assert float(hass.states.get(aggregate).state) == 650
    finally:
        await shutdown_integration(hass, [entry])


async def test_units_are_converted_or_excluded(hass: HomeAssistant) -> None:
    """Convertible units are converted; an incompatible unit is not aggregated."""
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _sensor(
                    "temp_c",
                    SensorDeviceClass.TEMPERATURE,
                    20,
                    UnitOfTemperature.CELSIUS,
                ),
                _sensor(
                    "temp_c2",
                    SensorDeviceClass.TEMPERATURE,
                    22,
                    UnitOfTemperature.CELSIUS,
                ),
                _sensor(
                    "temp_f",
                    SensorDeviceClass.TEMPERATURE,
                    69.8,
                    UnitOfTemperature.FAHRENHEIT,
                ),
                _sensor("hum_a", SensorDeviceClass.HUMIDITY, 40, PERCENTAGE),
                _sensor("hum_b", SensorDeviceClass.HUMIDITY, 60, PERCENTAGE),
                _sensor("hum_bad", SensorDeviceClass.HUMIDITY, 5, "g/m³"),
            ]
        },
    )
    entry = _entry({CONF_AGGREGATES_MIN_ENTITIES: 1}, minor=12)
    await init_integration(hass, [entry])
    try:
        temperature = hass.states.get(_aggregate_id(SENSOR_DOMAIN, "temperature"))
        assert (
            temperature.attributes["unit_of_measurement"] == UnitOfTemperature.CELSIUS
        )
        assert round(float(temperature.state), 2) == 21.0
        humidity = hass.states.get(_aggregate_id(SENSOR_DOMAIN, "humidity"))
        assert humidity.attributes["unit_of_measurement"] == PERCENTAGE
        assert float(humidity.state) == 50
    finally:
        await shutdown_integration(hass, [entry])


async def test_classes_required_by_features_are_created_without_selection(
    hass: HomeAssistant,
) -> None:
    """Wasp in a Box and fan control get their aggregates even when not selected."""
    await setup_mock_entities(
        hass,
        BINARY_SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                _binary("door_a", BinarySensorDeviceClass.DOOR),
                _binary("motion_a", BinarySensorDeviceClass.MOTION),
                _binary("garage_a", BinarySensorDeviceClass.GARAGE_DOOR),
                _binary("window_a", BinarySensorDeviceClass.WINDOW),
            ]
        },
    )
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {DEFAULT_MOCK_AREA: [_sensor("aqi_a", SensorDeviceClass.AQI, 30, None)]},
    )
    entry = _entry(
        {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["temperature"],
            CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["window"],
        },
        minor=12,
        **{
            CONF_FEATURE_WASP_IN_A_BOX: {CONF_WASP_IN_A_BOX_DELAY: 0},
            CONF_FEATURE_FAN_GROUPS: {CONF_FAN_GROUPS_TRACKED_DEVICE_CLASS: "aqi"},
        },
    )
    await init_integration(hass, [entry])
    try:
        for device_class in ("window", "door", "motion", "garage_door"):
            assert (
                hass.states.get(_aggregate_id(BINARY_SENSOR_DOMAIN, device_class))
                is not None
            ), device_class
        area = _area(hass, entry)
        binary = {g.device_class for g in discover_binary_aggregate_source_groups(area)}
        assert binary == {"window", "door", "motion", "garage_door"}
        # Without a unit no sensor aggregate is created, but the class is eligible.
        assert "aqi" not in {
            g.device_class for g in discover_aggregate_source_groups(area)
        }
        hass.states.async_set(
            "sensor.aqi_a", "30", {"device_class": "aqi", "unit_of_measurement": "AQI"}
        )
        await hass.async_block_till_done()
        assert "aqi" in {g.device_class for g in discover_aggregate_source_groups(area)}
        # The stored selection is unchanged: requirements are never written.
        stored = entry.data[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION]
        assert stored[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES] == ["window"]
    finally:
        await shutdown_integration(hass, [entry])


async def test_panel_save_refuses_to_add_a_no_longer_offered_class(
    hass: HomeAssistant,
) -> None:
    """A stored legacy class may stay or be removed, never be added (again)."""
    entry = _entry(
        {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["temperature", "pressure"],
            CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["motion"],
        },
        minor=12,
    )
    await init_integration(hass, [entry])

    def features(sensor: list[str]) -> dict[str, Any]:
        return {
            CONF_ENABLED_FEATURES: {
                CONF_FEATURE_AGGREGATION: {
                    CONF_AGGREGATES_MIN_ENTITIES: 1,
                    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: sensor,
                    CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["motion"],
                }
            }
        }

    def stored() -> list[str]:
        options = entry.options or entry.data
        return options[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION][
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES
        ]

    try:
        errors = await async_update_area(
            hass, entry, features(["temperature", "pressure", "ozone"])
        )
        assert errors == {
            CONF_ENABLED_FEATURES: "Unsupported aggregate sensor type: sensor.ozone"
        }
        assert stored() == ["temperature", "pressure"]

        assert (
            await async_update_area(hass, entry, features(["pressure", "pm25"])) == {}
        )
        assert stored() == ["pressure", "pm25"]

        assert await async_update_area(hass, entry, features(["pm25"])) == {}
        assert stored() == ["pm25"]

        errors = await async_update_area(hass, entry, features(["pm25", "pressure"]))
        assert errors == {
            CONF_ENABLED_FEATURES: "Unsupported aggregate sensor type: sensor.pressure"
        }
        assert stored() == ["pm25"]
    finally:
        await shutdown_integration(hass, [entry])


async def test_meta_area_aggregates_only_child_aggregates(
    hass: HomeAssistant,
    all_areas_with_meta_config_entry: list[MockConfigEntry],
) -> None:
    """A Meta Area combines its children's aggregates once, never raw sources."""
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            MockAreaIds.KITCHEN: [
                _sensor(
                    "co2_kitchen",
                    SensorDeviceClass.CO2,
                    900,
                    CONCENTRATION_PARTS_PER_MILLION,
                )
            ],
            MockAreaIds.LIVING_ROOM: [
                _sensor(
                    "co2_living",
                    SensorDeviceClass.CO2,
                    500,
                    CONCENTRATION_PARTS_PER_MILLION,
                )
            ],
        },
    )
    entries = all_areas_with_meta_config_entry
    for entry in entries:
        entry.data[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION][
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES
        ] = ["carbon_dioxide"]
    non_meta = [
        area
        for area in MockAreaIds
        if area
        not in (
            MockAreaIds.INTERIOR,
            MockAreaIds.EXTERIOR,
            MockAreaIds.GLOBAL,
            MockAreaIds.GROUND_LEVEL,
            MockAreaIds.FIRST_FLOOR,
            MockAreaIds.SECOND_FLOOR,
        )
    ]
    await init_integration(hass, entries, non_meta)
    try:
        await hass.async_block_till_done()
        children = {
            _aggregate_id(SENSOR_DOMAIN, "carbon_dioxide", "kitchen"),
            _aggregate_id(SENSOR_DOMAIN, "carbon_dioxide", "living_room"),
        }
        for meta in (MockAreaIds.FIRST_FLOOR, MockAreaIds.INTERIOR, MockAreaIds.GLOBAL):
            area = next(
                runtime[DATA_AREA_OBJECT]
                for runtime in hass.data[MODULE_DATA].values()
                if runtime[DATA_AREA_OBJECT].id == meta
            )
            groups = {
                group.device_class: group.entity_ids
                for group in discover_aggregate_source_groups(area)
            }
            assert set(groups["carbon_dioxide"]) == children, meta
            state = hass.states.get(
                _aggregate_id(SENSOR_DOMAIN, "carbon_dioxide", meta.value)
            )
            assert state is not None, meta
            assert float(state.state) == 900, meta
            assert state.attributes["source_count"] == 2, meta
    finally:
        await shutdown_integration(hass, entries)


async def test_options_flow_offers_only_the_catalog_and_stored_legacy_types(
    hass: HomeAssistant,
) -> None:
    """The legacy per-Area options flow has no long device class lists anymore."""
    from homeassistant.helpers.selector import SelectSelector

    from custom_components.adaptive_areas.config_flow import OptionsFlowHandler
    from custom_components.adaptive_areas.helpers.aggregate_catalog import (
        supported_aggregate_classes,
    )

    entry = _entry(
        {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["temperature", "pressure"],
            CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES: ["motion"],
        },
        minor=12,
    )
    # The options flow edits the entry options.
    hass_entry = MockConfigEntry(
        domain=DOMAIN,
        data=entry.data,
        options=dict(entry.data),
        version=2,
        minor_version=12,
    )
    entry = hass_entry
    await init_integration(hass, [entry])
    try:
        flow = OptionsFlowHandler()
        flow.hass = hass
        flow.handler = entry.entry_id
        await flow.async_step_init()
        result = await flow.async_step_feature_conf_aggregates()
        assert result["type"] == "form"
        selectors = {
            str(marker.schema): value
            for marker, value in result["data_schema"].schema.items()
            if isinstance(value, SelectSelector)
        }
        sensor = selectors[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES].config
        binary = selectors[CONF_AGGREGATES_BINARY_SENSOR_DEVICE_CLASSES].config
        assert sensor["options"] == [*supported_aggregate_classes("sensor"), "pressure"]
        assert binary["options"] == supported_aggregate_classes("binary_sensor")
        assert sensor["translation_key"] == "aggregate_sensor_device_classes"
        assert binary["translation_key"] == "aggregate_binary_sensor_device_classes"
        assert sensor["multiple"] is True
    finally:
        await shutdown_integration(hass, [entry])


async def test_migration_is_idempotent_and_runs_only_below_minor_12(
    hass: HomeAssistant,
) -> None:
    """A second migration changes nothing, and a minor 12 entry is never migrated."""
    entry = _entry({CONF_AGGREGATES_MIN_ENTITIES: 1}, minor=11)
    entry.add_to_hass(hass)
    assert await async_migrate_entry(hass, entry)
    assert entry.minor_version == AdaptiveConfigEntryVersion.MINOR
    migrated = deepcopy(dict(entry.data))
    assert migrated[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION][
        CONF_AGGREGATES_SENSOR_DEVICE_CLASSES
    ] == list(LEGACY_DEFAULT_SENSOR_CLASSES)
    assert await async_migrate_entry(hass, entry)
    assert dict(entry.data) == migrated

    # A current entry without a stored selection keeps using the reduced defaults:
    # the former defaults are not written into it.
    # (The general Area schema normalisation of legacy entries is not part of this.)
    current = _entry({CONF_AGGREGATES_MIN_ENTITIES: 1}, minor=12)
    current.add_to_hass(hass)
    assert await async_migrate_entry(hass, current)
    assert current.data[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION] == {
        CONF_AGGREGATES_MIN_ENTITIES: 1
    }
