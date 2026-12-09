"""The energy aggregate publishes its total in kWh, whatever unit the sources use.

The aggregate keeps its total and the last value of every source in kWh (also in its
store). Before 1.7.0-rc.12 it published that kWh number with the most common source
unit, so two meters reporting 1000 Wh and 2000 Wh gave "3.0 Wh" instead of 3 kWh.
"""

from __future__ import annotations

from typing import Any

from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
)

from homeassistant.components.sensor.const import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
    SensorStateClass,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    EVENT_HOMEASSISTANT_FINAL_WRITE,
    UnitOfEnergy,
    UnitOfPower,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.storage import Store

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    DOMAIN,
    AdaptiveAreasFeatureInfoAggregates,
    AdaptiveConfigEntryVersion,
)
from custom_components.adaptive_areas.helpers.entity_identity import generated_ids
from tests.const import DEFAULT_MOCK_AREA, MockAreaIds
from tests.helpers import (
    async_settle_meta_area_reloads,
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockSensor

SLUG = DEFAULT_MOCK_AREA.value
AGGREGATE = f"{SENSOR_DOMAIN}.adaptive_areas_aggregates_{SLUG}_aggregate_energy"


def _meter(name: str, value: float, unit: str) -> MockSensor:
    return MockSensor(
        name=name,
        unique_id=name,
        native_value=value,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=unit,
        unit_of_measurement=unit,
        extra_state_attributes={ATTR_UNIT_OF_MEASUREMENT: unit},
    )


def _entry() -> MockConfigEntry:
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: ["energy"],
        }
    }
    return MockConfigEntry(
        domain=DOMAIN,
        data=data,
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
    )


async def _existing_total(hass: HomeAssistant, area: str, *sources: str) -> None:
    """Store of an aggregate in use whose sources all stood at 0 so far."""
    await Store(hass, 1, f"energy_aggregate.{area}").async_save(
        {
            "total": 0.0,
            "sources": {source: {"last_value_kwh": 0.0} for source in sources},
        }
    )


async def _setup(
    hass: HomeAssistant, *meters: MockSensor, existing: bool = True
) -> MockConfigEntry:
    if existing:
        await _existing_total(
            hass, SLUG, *(f"{SENSOR_DOMAIN}.{meter.name}" for meter in meters)
        )
    await setup_mock_entities(hass, SENSOR_DOMAIN, {DEFAULT_MOCK_AREA: list(meters)})
    entry = _entry()
    await init_integration(hass, [entry])
    return entry


def _total(hass: HomeAssistant) -> tuple[float, str | None]:
    state = hass.states.get(AGGREGATE)
    assert state is not None
    return float(state.state), state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)


async def _set(hass: HomeAssistant, entity_id: str, value: Any, unit: str) -> None:
    hass.states.async_set(
        entity_id,
        str(value),
        {
            "device_class": SensorDeviceClass.ENERGY,
            ATTR_UNIT_OF_MEASUREMENT: unit,
        },
    )
    await hass.async_block_till_done()


async def _flush_store(hass: HomeAssistant) -> None:
    """Write pending stores, as Home Assistant does when it stops."""
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done(wait_background_tasks=True)


async def test_wh_sources_give_kwh(hass: HomeAssistant) -> None:
    """1000 Wh + 2000 Wh = 3 kWh (failed before: "3.0 Wh")."""
    entry = await _setup(
        hass,
        _meter("plug_a", 1000, UnitOfEnergy.WATT_HOUR),
        _meter("plug_b", 2000, UnitOfEnergy.WATT_HOUR),
    )
    try:
        assert _total(hass) == (3.0, UnitOfEnergy.KILO_WATT_HOUR)
        state = hass.states.get(AGGREGATE)
        assert state.attributes["device_class"] == SensorDeviceClass.ENERGY
        assert state.attributes["state_class"] == SensorStateClass.TOTAL
    finally:
        await shutdown_integration(hass, [entry])


async def test_a_first_activation_starts_at_zero_in_kwh(hass: HomeAssistant) -> None:
    """The readings of Wh meters are the baseline; only the increase counts, in kWh."""
    entry = await _setup(
        hass, _meter("plug_a", 1000, UnitOfEnergy.WATT_HOUR), existing=False
    )
    try:
        assert _total(hass) == (0.0, UnitOfEnergy.KILO_WATT_HOUR)
        assert hass.states.get(AGGREGATE).attributes["last_reset"]
        await _set(hass, f"{SENSOR_DOMAIN}.plug_a", 1500, UnitOfEnergy.WATT_HOUR)
        assert _total(hass) == (0.5, UnitOfEnergy.KILO_WATT_HOUR)
    finally:
        await shutdown_integration(hass, [entry])


async def test_mixed_wh_and_kwh_sources_give_kwh(hass: HomeAssistant) -> None:
    """1000 Wh + 2 kWh = 3 kWh."""
    entry = await _setup(
        hass,
        _meter("plug_a", 1000, UnitOfEnergy.WATT_HOUR),
        _meter("meter_b", 2, UnitOfEnergy.KILO_WATT_HOUR),
    )
    try:
        assert _total(hass) == (3.0, UnitOfEnergy.KILO_WATT_HOUR)
    finally:
        await shutdown_integration(hass, [entry])


async def test_kwh_sources_stay_kwh(hass: HomeAssistant) -> None:
    """1 kWh + 2 kWh = 3 kWh (unchanged behaviour)."""
    entry = await _setup(
        hass,
        _meter("meter_a", 1, UnitOfEnergy.KILO_WATT_HOUR),
        _meter("meter_b", 2, UnitOfEnergy.KILO_WATT_HOUR),
    )
    try:
        assert _total(hass) == (3.0, UnitOfEnergy.KILO_WATT_HOUR)
    finally:
        await shutdown_integration(hass, [entry])


async def test_other_energy_units_are_converted(hass: HomeAssistant) -> None:
    """3.6 MJ + 0.001 MWh + 1000000 mWh = 3 kWh."""
    entry = await _setup(
        hass,
        _meter("meter_mj", 3.6, UnitOfEnergy.MEGA_JOULE),
        _meter("meter_mwh", 0.001, UnitOfEnergy.MEGA_WATT_HOUR),
        _meter("meter_milli", 1_000_000, UnitOfEnergy.MILLIWATT_HOUR),
    )
    try:
        total, unit = _total(hass)
        assert round(total, 6) == 3.0
        assert unit == UnitOfEnergy.KILO_WATT_HOUR
    finally:
        await shutdown_integration(hass, [entry])


async def test_incompatible_unit_is_ignored(hass: HomeAssistant) -> None:
    """A source whose unit is no energy unit does not count."""
    entry = await _setup(
        hass,
        _meter("plug_a", 2000, UnitOfEnergy.WATT_HOUR),
        _meter("plug_b", 1000, UnitOfEnergy.WATT_HOUR),
    )
    try:
        assert _total(hass) == (3.0, UnitOfEnergy.KILO_WATT_HOUR)
        plug_b = f"{SENSOR_DOMAIN}.plug_b"
        await _set(hass, plug_b, 5000, UnitOfPower.WATT)
        assert _total(hass) == (3.0, UnitOfEnergy.KILO_WATT_HOUR)
        # Back to an energy unit: only the increase since its last valid value counts.
        await _set(hass, plug_b, 1500, UnitOfEnergy.WATT_HOUR)
        assert _total(hass) == (3.5, UnitOfEnergy.KILO_WATT_HOUR)
    finally:
        await shutdown_integration(hass, [entry])


async def test_reset_unit_change_and_source_changes(hass: HomeAssistant) -> None:
    """Meter reset, unit change of a source, sources added and removed."""
    entry = await _setup(
        hass,
        _meter("plug_a", 1000, UnitOfEnergy.WATT_HOUR),
        _meter("plug_b", 2000, UnitOfEnergy.WATT_HOUR),
    )
    plug_a, plug_b = f"{SENSOR_DOMAIN}.plug_a", f"{SENSOR_DOMAIN}.plug_b"
    try:
        # Consumption.
        await _set(hass, plug_a, 1500, UnitOfEnergy.WATT_HOUR)
        assert _total(hass) == (3.5, UnitOfEnergy.KILO_WATT_HOUR)
        # Same reading in another unit: no artificial consumption.
        await _set(hass, plug_a, 1.5, UnitOfEnergy.KILO_WATT_HOUR)
        assert _total(hass) == (3.5, UnitOfEnergy.KILO_WATT_HOUR)
        # Meter reset: the new reading is consumption since the reset.
        await _set(hass, plug_b, 100, UnitOfEnergy.WATT_HOUR)
        assert _total(hass) == (3.6, UnitOfEnergy.KILO_WATT_HOUR)

        # A source added at runtime counts only its increase.
        registry = er.async_get(hass)
        late = registry.async_get_or_create(
            SENSOR_DOMAIN,
            "test",
            "late_meter",
            suggested_object_id="late_meter",
            original_device_class=SensorDeviceClass.ENERGY,
        )
        await _set(hass, late.entity_id, 50000, UnitOfEnergy.WATT_HOUR)
        registry.async_update_entity(late.entity_id, area_id=DEFAULT_MOCK_AREA.value)
        await hass.async_block_till_done()
        assert hass.states.get(AGGREGATE).attributes["source_count"] == 3
        assert _total(hass) == (3.6, UnitOfEnergy.KILO_WATT_HOUR)
        await _set(hass, late.entity_id, 50400, UnitOfEnergy.WATT_HOUR)
        assert round(_total(hass)[0], 6) == 4.0

        # A removed source keeps the energy counted so far.
        registry.async_remove(late.entity_id)
        await hass.async_block_till_done()
        assert hass.states.get(AGGREGATE).attributes["source_count"] == 2
        assert round(_total(hass)[0], 6) == 4.0
    finally:
        await shutdown_integration(hass, [entry])


async def test_restart_restores_the_kwh_total_without_converting_it_again(
    hass: HomeAssistant,
) -> None:
    """The stored total is kWh; after a reload it is published unchanged in kWh."""
    entry = await _setup(
        hass,
        _meter("plug_a", 1000, UnitOfEnergy.WATT_HOUR),
        _meter("plug_b", 2000, UnitOfEnergy.WATT_HOUR),
    )
    try:
        await _set(hass, f"{SENSOR_DOMAIN}.plug_a", 1500, UnitOfEnergy.WATT_HOUR)
        await _flush_store(hass)
        assert await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert _total(hass) == (3.5, UnitOfEnergy.KILO_WATT_HOUR)
        assert hass.states.get(AGGREGATE).attributes["restored"] is True
    finally:
        await shutdown_integration(hass, [entry])


async def test_upgrade_of_an_existing_wh_aggregate_keeps_ids_and_total(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """An aggregate created before the fix (unit Wh) keeps its IDs and stored total."""
    entity_id_before, unique_id = generated_ids(
        AdaptiveAreasFeatureInfoAggregates, SENSOR_DOMAIN, SLUG, "energy"
    )
    registry = er.async_get(hass)
    registry.async_get_or_create(
        SENSOR_DOMAIN,
        DOMAIN,
        unique_id,
        suggested_object_id=entity_id_before.split(".", 1)[1],
        unit_of_measurement=UnitOfEnergy.WATT_HOUR,
    )
    # Store of the previous version: kWh values.
    hass_storage[f"energy_aggregate.{SLUG}"] = {
        "version": 1,
        "minor_version": 1,
        "key": f"energy_aggregate.{SLUG}",
        "data": {
            "total": 12.5,
            "sources": {
                f"{SENSOR_DOMAIN}.plug_a": {"last_value_kwh": 1.0},
                f"{SENSOR_DOMAIN}.plug_b": {"last_value_kwh": 2.0},
            },
        },
    }
    entry = await _setup(
        hass,
        _meter("plug_a", 1000, UnitOfEnergy.WATT_HOUR),
        _meter("plug_b", 2000, UnitOfEnergy.WATT_HOUR),
        existing=False,
    )
    try:
        assert registry.async_get_entity_id(SENSOR_DOMAIN, DOMAIN, unique_id) == (
            entity_id_before
        )
        assert entity_id_before == AGGREGATE
        # Home Assistant keeps the former unit (Wh) as display unit of the existing
        # entity and converts the kWh value: the stored 12.5 kWh are shown as 12500 Wh
        # (before the fix: 12.5 Wh). The stored total is not converted a second time.
        options = registry.async_get(AGGREGATE).options
        assert options["sensor.private"]["suggested_unit_of_measurement"] == (
            UnitOfEnergy.WATT_HOUR
        )
        assert _total(hass) == (12500.0, UnitOfEnergy.WATT_HOUR)
        await _set(hass, f"{SENSOR_DOMAIN}.plug_a", 1250, UnitOfEnergy.WATT_HOUR)
        assert _total(hass) == (12750.0, UnitOfEnergy.WATT_HOUR)
    finally:
        await shutdown_integration(hass, [entry])


async def test_meta_area_sums_member_energy_in_kwh(
    hass: HomeAssistant,
    all_areas_with_meta_config_entry: list[MockConfigEntry],
) -> None:
    """A Meta Area sums the member aggregates; both are kWh."""
    await setup_mock_entities(
        hass,
        SENSOR_DOMAIN,
        {
            MockAreaIds.KITCHEN: [_meter("plug_kitchen", 1000, UnitOfEnergy.WATT_HOUR)],
            MockAreaIds.LIVING_ROOM: [
                _meter("meter_living", 2, UnitOfEnergy.KILO_WATT_HOUR)
            ],
        },
    )
    entries = all_areas_with_meta_config_entry
    for entry in entries:
        aggregates = entry.data[CONF_ENABLED_FEATURES][CONF_FEATURE_AGGREGATION]
        aggregates[CONF_AGGREGATES_SENSOR_DEVICE_CLASSES] = ["energy"]
        aggregates[CONF_AGGREGATES_MIN_ENTITIES] = 1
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
    await _existing_total(hass, "kitchen", f"{SENSOR_DOMAIN}.plug_kitchen")
    await _existing_total(hass, "living_room", f"{SENSOR_DOMAIN}.meter_living")
    await _existing_total(
        hass,
        "interior",
        *(
            f"{SENSOR_DOMAIN}.adaptive_areas_aggregates_{area}_aggregate_energy"
            for area in ("kitchen", "living_room")
        ),
    )
    # Members first, Meta Areas afterwards. Set up together (`init_integration` starts all
    # entries at once) a Meta Area can be built before a member's aggregate exists; that
    # member is then a late source, which only sets a baseline, so its 1 kWh is not counted
    # (seen as "2.0 != 3.0" under CPU load).
    members = [
        entry
        for area, entry in zip(MockAreaIds, entries, strict=True)
        if area in non_meta
    ]
    metas = [entry for entry in entries if entry not in members]
    await init_integration(hass, members, non_meta)
    for entry in metas:
        entry.add_to_hass(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await async_settle_meta_area_reloads(hass)
    try:
        await hass.async_block_till_done()
        kitchen = hass.states.get(
            f"{SENSOR_DOMAIN}.adaptive_areas_aggregates_kitchen_aggregate_energy"
        )
        assert (float(kitchen.state), kitchen.attributes[ATTR_UNIT_OF_MEASUREMENT]) == (
            1.0,
            UnitOfEnergy.KILO_WATT_HOUR,
        )
        interior = hass.states.get(
            f"{SENSOR_DOMAIN}.adaptive_areas_aggregates_interior_aggregate_energy"
        )
        assert interior is not None
        assert (
            float(interior.state),
            interior.attributes[ATTR_UNIT_OF_MEASUREMENT],
        ) == (3.0, UnitOfEnergy.KILO_WATT_HOUR)
    finally:
        await shutdown_integration(hass, entries)
