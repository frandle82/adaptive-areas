"""`minimum`, `maximum` and `spread` use the values the aggregate is calculated from.

Home Assistant's sensor group converts every valid source into the aggregate unit and
leaves out invalid ones. The attributes use exactly those values, so they are in the
aggregate unit and consistent with the aggregate value. Before 1.7.0-rc.12 they were
taken from the raw source states (for example 20 °C and 68 °F gave a spread of 48).
"""

from __future__ import annotations

import math

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.sensor.const import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
)
from homeassistant.const import (
    ATTR_UNIT_OF_MEASUREMENT,
    CONCENTRATION_PARTS_PER_BILLION,
    CONCENTRATION_PARTS_PER_MILLION,
    PERCENTAGE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfPower,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_AGGREGATES_SENSOR_DEVICE_CLASSES,
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    DOMAIN,
    AdaptiveConfigEntryVersion,
)
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockSensor

SLUG = DEFAULT_MOCK_AREA.value


def _aggregate(device_class: str) -> str:
    return f"{SENSOR_DOMAIN}.adaptive_areas_aggregates_{SLUG}_aggregate_{device_class}"


def _sensor(name: str, device_class: str, value, unit: str) -> MockSensor:
    return MockSensor(
        name=name,
        unique_id=name,
        native_value=value,
        device_class=device_class,
        native_unit_of_measurement=unit,
        unit_of_measurement=unit,
        extra_state_attributes={ATTR_UNIT_OF_MEASUREMENT: unit},
    )


async def _setup(hass: HomeAssistant, classes: list[str], *sensors) -> MockConfigEntry:
    await setup_mock_entities(hass, SENSOR_DOMAIN, {DEFAULT_MOCK_AREA: list(sensors)})
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {
            CONF_AGGREGATES_MIN_ENTITIES: 1,
            CONF_AGGREGATES_SENSOR_DEVICE_CLASSES: classes,
        }
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=data,
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
    )
    await init_integration(hass, [entry])
    return entry


async def _set(hass: HomeAssistant, entity_id: str, value, unit: str) -> None:
    hass.states.async_set(entity_id, str(value), {ATTR_UNIT_OF_MEASUREMENT: unit})
    await hass.async_block_till_done()


def _stats(hass: HomeAssistant, device_class: str) -> dict:
    state = hass.states.get(_aggregate(device_class))
    assert state is not None
    keys = (
        "minimum",
        "maximum",
        "spread",
        "source_count",
        "available_count",
        "unavailable_count",
    )
    return {"state": state.state, **{key: state.attributes.get(key) for key in keys}}


async def test_temperature_in_celsius_and_fahrenheit(hass: HomeAssistant) -> None:
    """20 °C and 68 °F are the same temperature: spread 0 (was 48)."""
    entry = await _setup(
        hass,
        ["temperature"],
        _sensor("temp_c", SensorDeviceClass.TEMPERATURE, 20, UnitOfTemperature.CELSIUS),
        _sensor(
            "temp_f", SensorDeviceClass.TEMPERATURE, 68, UnitOfTemperature.FAHRENHEIT
        ),
    )
    try:
        stats = _stats(hass, "temperature")
        assert float(stats["state"]) == 20.0
        assert stats["minimum"] == 20.0
        assert stats["maximum"] == 20.0
        assert stats["spread"] == 0.0
    finally:
        await shutdown_integration(hass, [entry])


async def test_power_in_w_and_kw(hass: HomeAssistant) -> None:
    """500 W, 700 W and 1 kW: minimum 500, maximum 1000, spread 500 (in W)."""
    entry = await _setup(
        hass,
        ["power"],
        _sensor("power_a", SensorDeviceClass.POWER, 500, UnitOfPower.WATT),
        _sensor("power_b", SensorDeviceClass.POWER, 700, UnitOfPower.WATT),
        _sensor("power_c", SensorDeviceClass.POWER, 1, UnitOfPower.KILO_WATT),
    )
    try:
        stats = _stats(hass, "power")
        assert float(stats["state"]) == 2200.0
        assert (stats["minimum"], stats["maximum"], stats["spread"]) == (
            500.0,
            1000.0,
            500.0,
        )
    finally:
        await shutdown_integration(hass, [entry])


async def test_pollutant_in_ppm_and_ppb(hass: HomeAssistant) -> None:
    """2 ppm, 3 ppm and 1000 ppb: the maximum is 3 ppm, the minimum 1 ppm."""
    entry = await _setup(
        hass,
        ["carbon_monoxide"],
        _sensor(
            "co_a",
            SensorDeviceClass.CO,
            2,
            CONCENTRATION_PARTS_PER_MILLION,
        ),
        _sensor(
            "co_b",
            SensorDeviceClass.CO,
            3,
            CONCENTRATION_PARTS_PER_MILLION,
        ),
        _sensor(
            "co_c",
            SensorDeviceClass.CO,
            1000,
            CONCENTRATION_PARTS_PER_BILLION,
        ),
    )
    try:
        stats = _stats(hass, "carbon_monoxide")
        assert float(stats["state"]) == 3.0
        assert (stats["minimum"], stats["maximum"], stats["spread"]) == (
            1.0,
            3.0,
            2.0,
        )
    finally:
        await shutdown_integration(hass, [entry])


async def test_invalid_states_and_units_are_left_out(hass: HomeAssistant) -> None:
    """Incompatible units, text, unknown, unavailable and NaN do not count."""
    entry = await _setup(
        hass,
        ["temperature"],
        _sensor("temp_a", SensorDeviceClass.TEMPERATURE, 18, UnitOfTemperature.CELSIUS),
        _sensor("temp_b", SensorDeviceClass.TEMPERATURE, 22, UnitOfTemperature.CELSIUS),
        _sensor("temp_c", SensorDeviceClass.TEMPERATURE, 25, UnitOfTemperature.CELSIUS),
        _sensor("temp_d", SensorDeviceClass.TEMPERATURE, 30, UnitOfTemperature.CELSIUS),
        _sensor("temp_e", SensorDeviceClass.TEMPERATURE, 40, UnitOfTemperature.CELSIUS),
    )
    ids = [f"{SENSOR_DOMAIN}.temp_{suffix}" for suffix in "abcde"]
    try:
        # Incompatible unit: left out of the value and the attributes.
        await _set(hass, ids[2], 99, PERCENTAGE)
        # Non-numeric text, unknown and unavailable.
        await _set(hass, ids[3], "warm", UnitOfTemperature.CELSIUS)
        await _set(hass, ids[4], STATE_UNKNOWN, UnitOfTemperature.CELSIUS)
        stats = _stats(hass, "temperature")
        assert float(stats["state"]) == 20.0
        assert (stats["minimum"], stats["maximum"], stats["spread"]) == (
            18.0,
            22.0,
            4.0,
        )
        # The counts keep their meaning: unknown and unavailable are unavailable,
        # other states (text, a wrong unit) count as available.
        assert (
            stats["source_count"],
            stats["available_count"],
            stats["unavailable_count"],
        ) == (5, 4, 1)

        await _set(hass, ids[4], STATE_UNAVAILABLE, UnitOfTemperature.CELSIUS)
        assert _stats(hass, "temperature")["unavailable_count"] == 1

        # A NaN or infinite reading is left out of the value and the statistics
        # (before, Home Assistant refused the NaN aggregate and it kept its old value).
        await _set(hass, ids[1], "nan", UnitOfTemperature.CELSIUS)
        stats = _stats(hass, "temperature")
        assert float(stats["state"]) == 18.0
        assert stats["minimum"] == 18.0
        assert stats["maximum"] == 18.0
        assert stats["spread"] == 0.0
        assert all(
            not (isinstance(stats[key], float) and math.isnan(stats[key]))
            for key in ("minimum", "maximum", "spread")
        )
        await _set(hass, ids[1], "inf", UnitOfTemperature.CELSIUS)
        stats = _stats(hass, "temperature")
        assert float(stats["state"]) == 18.0
        assert (stats["minimum"], stats["maximum"]) == (18.0, 18.0)
        # Only non-finite readings: no value, never 0.
        await _set(hass, ids[0], "nan", UnitOfTemperature.CELSIUS)
        stats = _stats(hass, "temperature")
        assert stats["state"] == STATE_UNKNOWN
        assert stats["minimum"] is None
    finally:
        await shutdown_integration(hass, [entry])


async def test_one_valid_source_and_no_valid_source(hass: HomeAssistant) -> None:
    """One valid source: minimum = maximum, spread 0. None: no statistics."""
    entry = await _setup(
        hass,
        ["temperature"],
        _sensor("temp_a", SensorDeviceClass.TEMPERATURE, 21, UnitOfTemperature.CELSIUS),
        _sensor("temp_b", SensorDeviceClass.TEMPERATURE, 23, UnitOfTemperature.CELSIUS),
    )
    temp_a, temp_b = f"{SENSOR_DOMAIN}.temp_a", f"{SENSOR_DOMAIN}.temp_b"
    try:
        await _set(hass, temp_b, "warm", UnitOfTemperature.CELSIUS)
        stats = _stats(hass, "temperature")
        assert float(stats["state"]) == 21.0
        assert (stats["minimum"], stats["maximum"], stats["spread"]) == (
            21.0,
            21.0,
            0.0,
        )

        await _set(hass, temp_a, "cold", UnitOfTemperature.CELSIUS)
        stats = _stats(hass, "temperature")
        assert stats["state"] == STATE_UNKNOWN
        assert (stats["minimum"], stats["maximum"], stats["spread"]) == (
            None,
            None,
            None,
        )
        assert (stats["available_count"], stats["unavailable_count"]) == (2, 0)
    finally:
        await shutdown_integration(hass, [entry])
