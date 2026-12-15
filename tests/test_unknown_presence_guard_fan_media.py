"""Unknown presence is not confirmed absence for fans, media players and Meta Areas (M2b).

M2a protected light and switch groups. Fan control and media player control also turn
their devices off on a `clear` Area; that must need measured absence too. A Meta Area is
only free when no member is present and none is unknown.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components.fan import DOMAIN as FAN_DOMAIN
from homeassistant.components.media_player.const import DOMAIN as MEDIA_PLAYER_DOMAIN
from homeassistant.components.sensor.const import (
    DOMAIN as SENSOR_DOMAIN,
    SensorDeviceClass,
)
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_CALL_SERVICE,
    SERVICE_TURN_ON,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, callback
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.adaptive_areas.const import (
    CONF_AGGREGATES_MIN_ENTITIES,
    CONF_CLEAR_TIMEOUT,
    CONF_ENABLED_FEATURES,
    CONF_FAN_GROUPS_REQUIRED_STATE,
    CONF_FAN_GROUPS_SETPOINT,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_FAN_GROUPS,
    CONF_FEATURE_MEDIA_PLAYER_GROUPS,
    CONF_INCLUDE_ENTITIES,
    CONF_PRESENCE_DEVICE_PLATFORMS,
    AreaStates,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.helpers.sources import (
    area_absence_unconfirmed,
    area_presence_known,
)
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    global_config_entry,
    init_integration,
    setup_mock_entities,
)
from tests.mocks import MockFan, MockMediaPlayer, MockSensor

LOST = [STATE_UNAVAILABLE, STATE_UNKNOWN]
MOTION = "binary_sensor.m_kitchen"
AREA = DEFAULT_MOCK_AREA
FAN_CONTROL = f"{SWITCH_DOMAIN}.adaptive_areas_fan_groups_{AREA}_fan_control"
FAN_GROUP = f"{FAN_DOMAIN}.adaptive_areas_fan_groups_{AREA}_fan_group"
MEDIA_CONTROL = (
    f"{SWITCH_DOMAIN}.adaptive_areas_media_player_groups_{AREA}_media_player_control"
)
MEDIA_GROUP = f"{MEDIA_PLAYER_DOMAIN}.adaptive_areas_media_player_groups_{AREA}_media_player_group"
PRESENCE = f"binary_sensor.adaptive_areas_presence_tracking_{AREA}_area_state"
TEMPERATURE = "sensor.mock_temperature_sensor"
SETPOINT = 30.0


async def _motion(hass: HomeAssistant, state: str) -> None:
    hass.states.async_set(MOTION, state, {"device_class": "motion"})
    await hass.async_block_till_done()


async def _wait(hass: HomeAssistant, freezer: Any, seconds: float) -> None:
    freezer.tick(timedelta(seconds=seconds))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    await hass.async_block_till_done()


def _record(hass: HomeAssistant, domain: str) -> list[tuple[str, list[str]]]:
    calls: list[tuple[str, list[str]]] = []

    @callback
    def _listener(event: Any) -> None:
        if event.data.get("domain") != domain:
            return
        raw = event.data.get("service_data", {}).get("entity_id")
        calls.append(
            (event.data["service"], [raw] if isinstance(raw, str) else list(raw or []))
        )

    hass.bus.async_listen(EVENT_CALL_SERVICE, _listener)
    return calls


def _offs(calls: list[tuple[str, list[str]]]) -> int:
    """Count the turn_off calls to the Area's own group; its members follow from it."""
    return sum(
        1
        for service, targets in calls
        if service == "turn_off" and any(".adaptive_areas_" in t for t in targets)
    )


async def _house(hass: HomeAssistant, *, fan: bool = False, media: bool = False):
    """One Area with a motion sensor, a one minute clear timeout and fan or media control."""
    features: dict[str, Any] = {}
    if fan:
        features[CONF_FEATURE_AGGREGATION] = {CONF_AGGREGATES_MIN_ENTITIES: 1}
        features[CONF_FEATURE_FAN_GROUPS] = {
            CONF_FAN_GROUPS_REQUIRED_STATE: AreaStates.OCCUPIED,
            CONF_FAN_GROUPS_SETPOINT: SETPOINT,
        }
        await setup_mock_entities(
            hass, FAN_DOMAIN, {AREA: [MockFan(name="mock_fan", unique_id="fan_1")]}
        )
        await setup_mock_entities(
            hass,
            SENSOR_DOMAIN,
            {
                AREA: [
                    MockSensor(
                        name="mock_temperature_sensor",
                        unique_id="temp_1",
                        native_value=25,
                        should_poll=False,
                        device_class=SensorDeviceClass.TEMPERATURE,
                        native_unit_of_measurement=UnitOfTemperature.CELSIUS,
                        unit_of_measurement=UnitOfTemperature.CELSIUS,
                        extra_state_attributes={
                            "unit_of_measurement": UnitOfTemperature.CELSIUS
                        },
                    )
                ]
            },
        )
    if media:
        features[CONF_FEATURE_MEDIA_PLAYER_GROUPS] = {}
        await setup_mock_entities(
            hass,
            MEDIA_PLAYER_DOMAIN,
            {AREA: [MockMediaPlayer(name="mp_1", unique_id="mp_1")]},
        )
    data = get_basic_config_entry_data(AREA)
    data[CONF_ENABLED_FEATURES] = features
    data[CONF_CLEAR_TIMEOUT] = 1
    data[CONF_INCLUDE_ENTITIES] = [MOTION]
    # The mock player must not be a presence source itself: it would measure `off`.
    data[CONF_PRESENCE_DEVICE_PLATFORMS] = ["binary_sensor"]
    hass.states.async_set(MOTION, STATE_OFF, {"device_class": "motion"})
    entry = global_config_entry(data)
    await init_integration(hass, [entry])
    for control, wanted in ((FAN_CONTROL, fan), (MEDIA_CONTROL, media)):
        if wanted:
            await hass.services.async_call(
                SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: control}, blocking=True
            )
    await hass.async_block_till_done()
    return entry


async def _hot(hass: HomeAssistant) -> None:
    hass.states.async_set(
        TEMPERATURE,
        str(int(SETPOINT * 2)),
        attributes={"unit_of_measurement": UnitOfTemperature.CELSIUS},
    )
    await hass.async_block_till_done()


async def _fan_running(hass: HomeAssistant):
    """Switch the fan on through the control: the Area is occupied and hot."""
    await _house(hass, fan=True)
    await _hot(hass)
    await _motion(hass, STATE_ON)
    assert hass.states.get(FAN_GROUP).state == STATE_ON
    return _record(hass, FAN_DOMAIN)


# Fans ------------------------------------------------------------------------------


@pytest.mark.parametrize("lost", LOST)
async def test_f1_f2_lost_sources_do_not_switch_the_fan_off(
    hass, freezer, lost
) -> None:
    """F1 f2 lost sources do not switch the fan off."""
    calls = await _fan_running(hass)

    await _motion(hass, lost)
    await _wait(hass, freezer, 70)

    assert hass.states.get(PRESENCE).state == STATE_UNKNOWN
    assert _offs(calls) == 0
    assert hass.states.get(FAN_GROUP).state == STATE_ON


async def test_f3_measured_absence_switches_the_fan_off(hass, freezer) -> None:
    """F3 measured absence switches the fan off."""
    await _fan_running(hass)

    await _motion(hass, STATE_OFF)
    await _wait(hass, freezer, 70)

    assert hass.states.get(FAN_GROUP).state == STATE_OFF


async def test_f4_an_aggregate_change_does_not_end_a_fan_that_waits_for_absence(
    hass, freezer
) -> None:
    """F4 an aggregate change does not read the clear Area as a departure."""
    calls = await _fan_running(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)

    await _hot(hass)
    hass.states.async_set(
        TEMPERATURE,
        "55",
        attributes={"unit_of_measurement": UnitOfTemperature.CELSIUS},
    )
    await hass.async_block_till_done()

    assert _offs(calls) == 0
    assert hass.states.get(FAN_GROUP).state == STATE_ON


async def test_f5_measured_absence_after_the_loss_is_made_up_once(
    hass, freezer
) -> None:
    """F5 measured absence after the loss is made up once."""
    calls = await _fan_running(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    assert _offs(calls) == 0

    await _motion(hass, STATE_OFF)
    await hass.async_block_till_done()

    assert hass.states.get(FAN_GROUP).state == STATE_OFF
    assert _offs(calls) == 1
    await _motion(hass, STATE_OFF)
    hass.states.async_set(MOTION, STATE_OFF, {"device_class": "motion", "x": 1})
    await hass.async_block_till_done()
    assert _offs(calls) == 1


async def test_f5_presence_on_return_drops_the_held_back_action(hass, freezer) -> None:
    """F5 presence on return drops the held back action."""
    calls = await _fan_running(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)

    await _motion(hass, STATE_ON)
    await _motion(hass, STATE_OFF)
    await _wait(hass, freezer, 10)

    # Occupied again in between: the old clear is gone; the new departure is its own.
    assert hass.states.get(FAN_GROUP).state == STATE_ON
    await _wait(hass, freezer, 70)
    assert hass.states.get(FAN_GROUP).state == STATE_OFF
    assert _offs(calls) == 1


async def test_f6_permanent_loss_never_turns_the_fan_off_by_time(hass, freezer) -> None:
    """F6 permanent loss never turns the fan off by time."""
    calls = await _fan_running(hass)
    await _motion(hass, STATE_UNAVAILABLE)

    await _wait(hass, freezer, 3600)
    await _wait(hass, freezer, 6 * 3600)

    assert _offs(calls) == 0
    assert hass.states.get(FAN_GROUP).state == STATE_ON


async def test_f7_a_disabled_control_makes_nothing_up(hass, freezer) -> None:
    """F7 a disabled control makes nothing up."""
    calls = await _fan_running(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    await hass.services.async_call(
        SWITCH_DOMAIN, "turn_off", {ATTR_ENTITY_ID: FAN_CONTROL}, blocking=True
    )

    await _motion(hass, STATE_OFF)
    await hass.async_block_till_done()

    assert _offs(calls) == 0


# Media players -----------------------------------------------------------------------


async def _playing(hass: HomeAssistant):
    await _house(hass, media=True)
    await _motion(hass, STATE_ON)
    return _record(hass, MEDIA_PLAYER_DOMAIN)


@pytest.mark.parametrize("lost", LOST)
async def test_m1_m2_lost_sources_do_not_stop_the_players(hass, freezer, lost) -> None:
    """M1 m2 lost sources do not stop the players."""
    calls = await _playing(hass)

    await _motion(hass, lost)
    await _wait(hass, freezer, 70)

    assert hass.states.get(PRESENCE).state == STATE_UNKNOWN
    assert _offs(calls) == 0


async def test_m3_measured_absence_stops_the_players(hass, freezer) -> None:
    """M3 measured absence stops the players."""
    calls = await _playing(hass)

    await _motion(hass, STATE_OFF)
    await _wait(hass, freezer, 70)

    assert _offs(calls) >= 1


async def test_m4_measured_absence_after_the_loss_is_made_up_once(
    hass, freezer
) -> None:
    """M4 measured absence after the loss is made up once."""
    calls = await _playing(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    assert _offs(calls) == 0

    await _motion(hass, STATE_OFF)
    await hass.async_block_till_done()
    first = _offs(calls)
    await _wait(hass, freezer, 5)
    hass.states.async_set(MOTION, STATE_OFF, {"device_class": "motion", "x": 1})
    await hass.async_block_till_done()

    assert first == 1
    assert _offs(calls) == 1


async def test_m5_presence_on_return_makes_nothing_up(hass, freezer) -> None:
    """M5 presence on return makes nothing up."""
    calls = await _playing(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)

    await _motion(hass, STATE_ON)
    await _wait(hass, freezer, 5)

    assert _offs(calls) == 0


async def test_m6_a_clear_event_without_sources_still_acts(hass) -> None:
    """M6 an Area without any measuring source keeps its behaviour."""
    from homeassistant.helpers.dispatcher import async_dispatcher_send

    from custom_components.adaptive_areas.const import AdaptiveAreasEvents

    data = get_basic_config_entry_data(AREA)
    data[CONF_ENABLED_FEATURES] = {CONF_FEATURE_MEDIA_PLAYER_GROUPS: {}}
    await setup_mock_entities(
        hass,
        MEDIA_PLAYER_DOMAIN,
        {AREA: [MockMediaPlayer(name="mp_1", unique_id="mp_1")]},
    )
    await init_integration(hass, [global_config_entry(data)])
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: MEDIA_CONTROL}, blocking=True
    )
    calls = _record(hass, MEDIA_PLAYER_DOMAIN)

    async_dispatcher_send(
        hass,
        AdaptiveAreasEvents.AREA_STATE_CHANGED,
        str(AREA),
        ([AreaStates.CLEAR], []),
    )
    await hass.async_block_till_done()

    assert _offs(calls) == 1


async def test_m7_the_area_aware_media_player_never_turns_off_on_clear() -> None:
    """M7 the area aware media player only follows states, it has no clear action."""
    import pathlib

    source = pathlib.Path(
        "custom_components/adaptive_areas/media_player/area_aware_media_player.py"
    ).read_text(encoding="utf-8")
    assert "AreaStates.CLEAR" not in source
    assert "SERVICE_TURN_OFF" not in source


async def test_t1_the_trace_names_why_an_action_was_held_back_and_made_up(
    hass, freezer
) -> None:
    """T1 the decision trace shows the held-back and the made-up absence action."""
    await _playing(hass)
    area = next(iter_runtime_areas(hass))
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    await _motion(hass, STATE_OFF)
    await hass.async_block_till_done()

    entries = [
        (e["decision"], e["outcome"], tuple(e["reason_codes"]))
        for e in area.decision_trace.export()
        if e["feature"] == "media_player_control"
    ]
    assert ("no_action", "skipped", ("presence_unknown",)) in entries
    assert ("no_action", "considered", ("absence_confirmed",)) in entries
    assert ("turn_off", "executed", ("presence_cleared", "action_executed")) in entries


# Start with lost sources ---------------------------------------------------------------


async def test_s1_sources_lost_at_start_stop_nothing(hass, freezer) -> None:
    """S1 sources lost at start stop nothing.

    Whether the held-back clear is made up when absence is measured later depends on
    when the first clear event reaches the control; that is a known limit (see
    docs/DECISIONS.md), so only the safe half is asserted.
    """
    hass.states.async_set(MOTION, STATE_UNAVAILABLE, {"device_class": "motion"})
    await _house(hass, media=True)
    hass.states.async_set(MOTION, STATE_UNAVAILABLE, {"device_class": "motion"})
    await hass.async_block_till_done()
    calls = _record(hass, MEDIA_PLAYER_DOMAIN)

    await _wait(hass, freezer, 3600)

    assert _offs(calls) == 0


async def test_s2_a_reload_forgets_the_held_back_action(hass, freezer) -> None:
    """S2 a reload forgets the held-back action: nothing is made up from before."""
    entry_calls = await _playing(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    assert _offs(entry_calls) == 0
    entry = hass.config_entries.async_entries("adaptive_areas")[0]

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    calls = _record(hass, MEDIA_PLAYER_DOMAIN)
    await _wait(hass, freezer, 5)

    assert _offs(calls) == 0


async def test_s3_the_gate_is_empty_after_a_removed_control(hass, freezer) -> None:
    """S3 unloading the entry leaves no listener that acts later."""
    calls = await _playing(hass)
    await _motion(hass, STATE_UNAVAILABLE)
    await _wait(hass, freezer, 70)
    entry = hass.config_entries.async_entries("adaptive_areas")[0]
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()

    await _motion(hass, STATE_OFF)
    await _wait(hass, freezer, 70)

    assert _offs(calls) == 0


# Meta Areas --------------------------------------------------------------------------


def _meta_unconfirmed(hass: HomeAssistant, area_id: str) -> tuple[bool, bool]:
    area = next(a for a in iter_runtime_areas(hass) if str(a.id) == area_id)
    return area_absence_unconfirmed(area), area_presence_known(area)


async def _meta_house(hass: HomeAssistant):
    from tests.test_presence_unknown_state import _house as house

    entry, motions = await house(hass)
    floor_id = next(
        a.id for a in iter_runtime_areas(hass) if a.is_meta() and a.floor_id
    )
    return entry, motions, str(floor_id)


async def _set(hass: HomeAssistant, entity_id: str, state: str) -> None:
    hass.states.async_set(entity_id, state, {"device_class": "motion"})
    await hass.async_block_till_done()
    await hass.async_block_till_done()


def _floor(hass: HomeAssistant) -> Any:
    return next(a for a in iter_runtime_areas(hass) if a.is_meta() and a.floor_id)


def _debug(hass: HomeAssistant) -> list[tuple[str, bool, Any]]:
    return [(str(a.id), a.is_occupied(), a.floor_id) for a in iter_runtime_areas(hass)]


async def test_meta_a_all_children_lost_is_unconfirmed(hass) -> None:
    """Meta A all children lost is unconfirmed."""
    _, motions, floor_id = await _meta_house(hass)
    for motion in motions.values():
        await _set(hass, motion, STATE_UNAVAILABLE)

    assert _meta_unconfirmed(hass, floor_id) == (True, False)


async def test_meta_b_one_free_child_and_one_lost_child_is_unconfirmed(hass) -> None:
    """Meta B one child off and one lost child: the Meta Area is not confirmed free."""
    _, motions, floor_id = await _meta_house(hass)
    hall, bath = list(motions.values())
    await _set(hass, hall, STATE_OFF)
    await _set(hass, bath, STATE_UNKNOWN)

    assert _meta_unconfirmed(hass, floor_id) == (True, False)
    assert _floor(hass).is_occupied() is False


async def test_meta_c_one_present_child_keeps_the_meta_area_occupied(hass) -> None:
    """Meta C one present child and one lost child: the Meta Area is occupied."""
    _, motions, floor_id = await _meta_house(hass)
    hall, bath = list(motions.values())
    await _set(hass, hall, STATE_ON)
    await _set(hass, bath, STATE_UNAVAILABLE)

    assert _meta_unconfirmed(hass, floor_id) == (False, True)
    assert _floor(hass).is_occupied() is True


async def test_meta_d_all_children_off_is_confirmed(hass) -> None:
    """Meta D all children off is confirmed."""
    _, motions, floor_id = await _meta_house(hass)
    for motion in motions.values():
        await _set(hass, motion, STATE_OFF)

    assert _meta_unconfirmed(hass, floor_id) == (False, True)


async def test_meta_e_the_lost_child_returns_with_absence(hass) -> None:
    """Meta E the lost child returns with absence: the Meta Area is confirmed."""
    _, motions, floor_id = await _meta_house(hass)
    hall, bath = list(motions.values())
    await _set(hass, hall, STATE_OFF)
    await _set(hass, bath, STATE_UNAVAILABLE)
    assert _meta_unconfirmed(hass, floor_id)[0] is True

    await _set(hass, bath, STATE_OFF)

    assert _meta_unconfirmed(hass, floor_id) == (False, True)


async def test_meta_f_the_lost_child_returns_with_presence(hass) -> None:
    """Meta F the lost child returns with presence: the Meta Area is occupied."""
    _, motions, floor_id = await _meta_house(hass)
    hall, bath = list(motions.values())
    await _set(hass, hall, STATE_OFF)
    await _set(hass, bath, STATE_UNAVAILABLE)

    await _set(hass, bath, STATE_ON)

    assert _meta_unconfirmed(hass, floor_id) == (False, True)
    assert _floor(hass).is_occupied() is True


async def test_meta_g_a_reload_starts_from_the_current_measurement(hass) -> None:
    """Meta G after a reload the Meta Area judges the children by their current state."""
    entry, motions, floor_id = await _meta_house(hass)
    hall, bath = list(motions.values())
    await _set(hass, hall, STATE_OFF)
    await _set(hass, bath, STATE_UNAVAILABLE)
    assert _meta_unconfirmed(hass, floor_id)[0] is True

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    await hass.async_block_till_done()

    assert _meta_unconfirmed(hass, floor_id)[0] is True
    await _set(hass, bath, STATE_OFF)
    assert _meta_unconfirmed(hass, floor_id) == (False, True)


async def test_meta_a_member_without_measuring_sources_is_not_lost(hass) -> None:
    """A child that never measured (no sensor) does not make the Meta Area unconfirmed."""
    from homeassistant.helpers import area_registry as ar, floor_registry as fr

    from tests.test_global_entry_lifecycle import (
        _area_config,
        _devices,
        _global_entry,
        _lux,
        _meta_config,
        _setup,
        validate_area_options,
    )

    await _lux(hass, "300")
    floor = fr.async_get(hass).async_create("Ground")
    ids = {}
    for name in ("Hall", "Den"):
        area = ar.async_get(hass).async_create(name)
        ar.async_get(hass).async_update(area.id, floor_id=floor.floor_id)
        ids[name.lower()] = area.id
    lamps, motions = await _devices(hass, ["hall"], {"hall": ids["hall"]})
    den, errors = validate_area_options({"type": "interior"}, {"features": {}})
    assert den is not None, errors
    areas = {
        ids["hall"]: _area_config(
            ids["hall"], "Hall", lamps[0], motions[0], clear_timeout=0
        ),
        ids["den"]: {**den, "id": ids["den"], "name": "Den", "clear_timeout": 0},
        floor.floor_id: {**_meta_config(floor.floor_id, "Ground"), "clear_timeout": 0},
    }
    await _setup(hass, _global_entry(areas))

    await _set(hass, motions[0], STATE_OFF)
    assert _meta_unconfirmed(hass, floor.floor_id) == (False, True)

    await _set(hass, motions[0], STATE_UNAVAILABLE)
    assert _meta_unconfirmed(hass, floor.floor_id)[0] is True
