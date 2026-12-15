"""A lost presence sensor does not end a running circulation request (M2c-B).

The circulation request of Area Climate exists only while the Area is occupied. When every
measuring presence source is lost the Area still turns `clear` after its timeout, but
nothing was measured: a running request stays, as long as its other prerequisites hold.
Measured absence ends it as before; independent ventilation requests are never touched.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.sensor.const import SensorDeviceClass
from homeassistant.const import (
    EVENT_CALL_SERVICE,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, State, callback
from homeassistant.helpers import restore_state
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.adaptive_areas.const import (
    CONF_AREA_TEMPERATURE_SENSOR,
    CONF_CLEAR_TIMEOUT,
    CONF_ENABLED_FEATURES,
    CONF_ENVIRONMENT_CIRCULATION_FANS,
    CONF_FEATURE_ENVIRONMENT,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_LIST_META,
    CONF_INCLUDE_ENTITIES,
    CONF_PRESENCE_DEVICE_PLATFORMS,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    global_config_entry,
    init_integration,
    setup_mock_entities,
)
from tests.mocks import MockFan, MockSensor

LOST = [STATE_UNAVAILABLE, STATE_UNKNOWN]
AREA = DEFAULT_MOCK_AREA
MOTION = "binary_sensor.m_kitchen"
FAN = "fan.room_fan"
TEMPERATURE = "sensor.room_temperature"
CO2 = "sensor.room_co2"
CONTROL = f"switch.adaptive_areas_fan_groups_{AREA}_fan_control"
PRESENCE = f"binary_sensor.adaptive_areas_presence_tracking_{AREA}_area_state"


async def _tick(hass: HomeAssistant, freezer: Any, seconds: float = 2) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    for _ in range(3):
        await hass.async_block_till_done()


async def _motion(hass: HomeAssistant, state: str) -> None:
    hass.states.async_set(MOTION, state, {"device_class": "motion"})
    await hass.async_block_till_done()


def _record(hass: HomeAssistant) -> list[tuple[str, list[str]]]:
    calls: list[tuple[str, list[str]]] = []

    @callback
    def _listener(event: Any) -> None:
        if event.data.get("domain") != FAN_DOMAIN:
            return
        raw = event.data.get("service_data", {}).get("entity_id")
        calls.append(
            (event.data["service"], [raw] if isinstance(raw, str) else list(raw or []))
        )

    hass.bus.async_listen(EVENT_CALL_SERVICE, _listener)
    return calls


def _offs(calls: list[tuple[str, list[str]]]) -> int:
    """Count the turn_off calls to the Area's own fan group."""
    return sum(
        1
        for service, targets in calls
        if service == "turn_off" and any(".adaptive_areas_" in t for t in targets)
    )


def _circulation(hass: HomeAssistant) -> str:
    area = next(iter_runtime_areas(hass))
    return str(area.environment.assessment["circulation_fan_request"])


async def _house(
    hass: HomeAssistant, *, start: str = STATE_OFF, co2: bool = False, control=True
):
    """One warm Area with a circulation fan, a motion sensor and a one minute timeout."""
    temperature = MockSensor(
        name="room_temperature",
        unique_id="env_t",
        native_value=31,
        should_poll=False,
        device_class=SensorDeviceClass.TEMPERATURE,
        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
        unit_of_measurement=UnitOfTemperature.CELSIUS,
    )
    sensors = [temperature]
    if co2:
        sensors.append(
            MockSensor(
                name="room_co2",
                unique_id="env_c",
                native_value=450,
                should_poll=False,
                device_class=SensorDeviceClass.CO2,
                native_unit_of_measurement="ppm",
                unit_of_measurement="ppm",
            )
        )
    await setup_mock_entities(
        hass, "fan", {AREA: [MockFan(name="room_fan", unique_id="env_fan")]}
    )
    await setup_mock_entities(hass, "sensor", {AREA: sensors})
    data = get_basic_config_entry_data(AREA)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_FAN_GROUPS: {},
        CONF_FEATURE_ENVIRONMENT: {},
    }
    data[CONF_ENVIRONMENT_CIRCULATION_FANS] = [FAN]
    data[CONF_AREA_TEMPERATURE_SENSOR] = TEMPERATURE
    data[CONF_CLEAR_TIMEOUT] = 1
    data[CONF_INCLUDE_ENTITIES] = [MOTION]
    data[CONF_PRESENCE_DEVICE_PLATFORMS] = ["binary_sensor"]
    hass.states.async_set(MOTION, start, {"device_class": "motion"})
    entry = global_config_entry(data)
    await init_integration(hass, [entry])
    if control:
        await hass.services.async_call(
            "switch", "turn_on", {"entity_id": CONTROL}, blocking=True
        )
    await hass.async_block_till_done()
    return entry


async def _running(hass: HomeAssistant, freezer: Any, **kwargs: Any):
    """Run the circulation fan of a warm, occupied Area."""
    entry = await _house(hass, **kwargs)
    await _motion(hass, STATE_ON)
    await _tick(hass, freezer)
    assert hass.states.get(FAN).state == STATE_ON
    assert _circulation(hass) == "high"
    return entry


@pytest.mark.parametrize("lost", LOST)
async def test_c1_c2_a_lost_sensor_keeps_the_running_circulation(
    hass, freezer, lost
) -> None:
    """C1 c2 a lost sensor keeps the running circulation."""
    await _running(hass, freezer)
    calls = _record(hass)

    await _motion(hass, lost)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)

    assert hass.states.get(PRESENCE).state == STATE_UNKNOWN
    assert _circulation(hass) == "high"
    assert hass.states.get(FAN).state == STATE_ON
    assert _offs(calls) == 0


async def test_c3_measured_absence_ends_the_circulation(hass, freezer) -> None:
    """C3 measured absence ends the circulation."""
    await _running(hass, freezer)

    await _motion(hass, STATE_OFF)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)

    assert _circulation(hass) == "none"
    assert hass.states.get(FAN).state == STATE_OFF


async def test_c4_an_independent_ventilation_request_stays(hass, freezer) -> None:
    """C4 a lost sensor does not remove an independent ventilation request."""
    await _running(hass, freezer, co2=True)
    hass.states.async_set(
        CO2, "2500", {"unit_of_measurement": "ppm", "device_class": "carbon_dioxide"}
    )
    await _tick(hass, freezer)
    area = next(iter_runtime_areas(hass))
    assert area.environment.assessment["ventilation_fan_request"] == "high"

    await _motion(hass, STATE_UNAVAILABLE)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)

    assert area.environment.assessment["ventilation_fan_request"] == "high"
    assert hass.states.get(FAN).state == STATE_ON


@pytest.mark.parametrize("lost", LOST)
async def test_c5_no_earlier_circulation_means_none_from_unknown_presence(
    hass, freezer, lost
) -> None:
    """C5 unknown presence alone never starts a circulation."""
    await _house(hass, start=lost)
    calls = _record(hass)

    await _tick(hass, freezer, 3600)
    await _tick(hass, freezer)

    assert _circulation(hass) == "none"
    assert hass.states.get(FAN).state == STATE_OFF
    assert [c for c in calls if c[0] == "turn_on"] == []


async def test_c6_return_with_presence_evaluates_again(hass, freezer) -> None:
    """C6 return with presence: the circulation follows the current prerequisites."""
    await _running(hass, freezer)
    await _motion(hass, STATE_UNAVAILABLE)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)

    await _motion(hass, STATE_ON)
    await _tick(hass, freezer)

    assert _circulation(hass) == "high"
    assert hass.states.get(FAN).state == STATE_ON


async def test_c7_return_with_absence_ends_a_kept_request(hass, freezer) -> None:
    """C7 return with measured absence ends the request that was kept."""
    await _running(hass, freezer)
    await _motion(hass, STATE_UNAVAILABLE)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)
    assert hass.states.get(FAN).state == STATE_ON

    await _motion(hass, STATE_OFF)
    await _tick(hass, freezer)

    assert _circulation(hass) == "none"
    assert hass.states.get(FAN).state == STATE_OFF


async def test_c8_another_prerequisite_ending_still_ends_the_request(
    hass, freezer
) -> None:
    """C8 the kept request is not conserved when the room is no longer warm."""
    await _running(hass, freezer)
    await _motion(hass, STATE_UNAVAILABLE)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)
    assert _circulation(hass) == "high"

    hass.states.async_set(
        TEMPERATURE, "20", {"unit_of_measurement": UnitOfTemperature.CELSIUS}
    )
    await _tick(hass, freezer)

    assert _circulation(hass) == "none"
    assert hass.states.get(FAN).state == STATE_OFF


async def test_c9_a_reload_during_the_outage_keeps_an_occupied_start(
    hass, freezer
) -> None:
    """C9 a reload while the Area is still occupied keeps the request over the timeout."""
    entry = await _running(hass, freezer)
    await _motion(hass, STATE_UNAVAILABLE)
    await _tick(hass, freezer, 5)

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _tick(hass, freezer)
    assert _circulation(hass) == "high"
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)

    assert _circulation(hass) == "high"
    assert hass.states.get(FAN).state == STATE_ON


async def test_c9_a_reload_of_an_already_clear_area_has_nothing_to_keep(
    hass, freezer
) -> None:
    """C9 the earlier request is memory only: after a reload of a clear Area it is gone."""
    entry = await _running(hass, freezer)
    await _motion(hass, STATE_UNAVAILABLE)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)
    assert _circulation(hass) == "high"

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await _tick(hass, freezer, 5)

    assert _circulation(hass) == "none"


async def test_c10_a_restart_with_the_stored_occupied_state(hass, freezer) -> None:
    """C10 a restart restores `occupied`; the request is rebuilt and kept over the timeout."""
    entry = await _running(hass, freezer)
    data = restore_state.async_get(hass)
    await data.async_dump_states()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await data.async_dump_states()
    data.last_states = {}
    await data.async_load()
    hass.states.async_set(MOTION, STATE_UNAVAILABLE, {"device_class": "motion"})
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _tick(hass, freezer)
    assert _circulation(hass) == "high"

    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)

    assert _circulation(hass) == "high"
    assert hass.states.get(FAN).state == STATE_ON


async def test_c10_a_restart_with_the_stored_clear_state(hass, freezer) -> None:
    """C10 a restart restores `clear`: nothing was running in this process, none starts."""
    entry = await _house(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    hass.states.async_set(MOTION, STATE_UNAVAILABLE, {"device_class": "motion"})
    mock_restore_cache(
        hass,
        [State(PRESENCE, STATE_OFF, {"states": ["clear"]}), State(CONTROL, STATE_ON)],
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _tick(hass, freezer, 75)

    assert _circulation(hass) == "none"


def test_c11_meta_areas_have_no_area_climate() -> None:
    """C11 only regular Areas have Area Climate, so a Meta Area needs no such rule."""
    assert CONF_FEATURE_ENVIRONMENT not in CONF_FEATURE_LIST_META


async def test_c12_a_disabled_fan_control_sends_nothing(hass, freezer) -> None:
    """C12 with fan control off no circulation command is sent, lost sensor or not."""
    await _house(hass, control=False)
    calls = _record(hass)
    await _motion(hass, STATE_ON)
    await _tick(hass, freezer)
    await _motion(hass, STATE_UNAVAILABLE)
    await _tick(hass, freezer, 75)
    await _tick(hass, freezer)

    assert calls == []
