"""Manual climate control and its override.

Real GlobalEntry, cold start and WebSocket commands. The climate services are recorded
(`house.sent`, what was commanded) and the fake thermostat reports what it was told;
assertions keep command and reported state apart.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import Context, HomeAssistant, ServiceCall, State
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.helpers.climate_override import (
    SOURCE_CONTROL_CENTER,
    SOURCE_EXTERNAL,
    is_own_climate_context,
)
from tests.test_climate_restart import (
    ATTRIBUTES,
    KITCHEN,
    LIVING,
    House,
    climate,
    motion,
    stored,
    switch,
)

SLEEP = "binary_sensor.sleep"
BRIGHT = "sensor.lux"
DEVICE = {"preset_modes": ["away", "comfort", "eco"]}
# The occupied profile as two commands: mode first, then the temperature.
TWO_STEPS = {
    "type": "custom",
    "hvac_mode": "heat",
    "temperature": 20,
    "temperature_unit": "°C",
}
TARGET = {"hvac_modes": ["off", "heat"], "supported_features": 17, "temperature": 17}


@pytest.fixture(name="house")
async def house_fixture(hass: HomeAssistant):
    """Provide a House and unload it again."""
    house = House(hass)
    yield house
    if house.entry is not None:
        await hass.config_entries.async_unload(house.entry.entry_id)


def controller(house: House, area: Any = KITCHEN) -> Any:
    """Return the loaded Climate control of an Area."""
    return next(
        item.climate_control_switch
        for item in iter_runtime_areas(house.hass)
        if item.id == area.value
    )


def override(house: House, area: Any = KITCHEN) -> str | None:
    """Return the source of the override, as published by the switch."""
    attributes = house.hass.states.get(switch(area)).attributes
    if not attributes.get("manual_override"):
        return None
    return str(attributes["manual_override_source"])


def reasons(house: House) -> list[str]:
    """Every traced reason code of the kitchen."""
    area = next(a for a in iter_runtime_areas(house.hass) if a.id == KITCHEN.value)
    return [
        code
        for entry in area.decision_trace.export()
        if entry["feature"] == "climate_control"
        for code in entry["reason_codes"]
    ]


async def apply(house: House, profile: str, area: Any = KITCHEN) -> dict[str, Any]:
    """Apply a profile by hand, as the Control Center does."""
    result = await controller(house, area).async_apply_manual_profile(
        profile, Context()
    )
    await house.hass.async_block_till_done()
    return result


async def external(
    house: House,
    preset: str = "eco",
    *,
    target: Any = None,
    context: Context | None = None,
) -> None:
    """Command the thermostat from outside Adaptive Areas."""
    await house.hass.services.async_call(
        "climate",
        "set_preset_mode",
        {"entity_id": target or climate(KITCHEN), "preset_mode": preset},
        blocking=True,
        context=context or Context(user_id="someone"),
    )
    await house.hass.async_block_till_done()


async def automation(house: House, service: str, area: Any = KITCHEN) -> None:
    """Turn the Climate control switch on or off."""
    await house.hass.services.async_call(
        "switch", service, {"entity_id": switch(area)}, blocking=True
    )
    await house.hass.async_block_till_done()


async def presence_report(house: House, value: str) -> None:
    """Report the motion sensor without waiting for the reaction."""
    house.hass.states.async_set(motion(KITCHEN), value, {"device_class": "motion"})


async def start(house: House, value: str = STATE_ON, **kwargs: Any) -> None:
    """Start the kitchen with a thermostat that knows eco."""
    kwargs.setdefault("device", {KITCHEN: dict(DEVICE)})
    await house.start({KITCHEN: value}, **kwargs)


# Manual profile ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "profile", "preset"),
    [(STATE_ON, "clear", "away"), (STATE_OFF, "occupied", "comfort")],
    ids=["occupied-room", "free-room"],
)
async def test_a_configured_profile_is_sent_and_held(
    house, value, profile, preset
) -> None:
    """One command, an override from the Control Center, and no automatic answer."""
    await start(house, value)
    house.calls.clear()
    assert await apply(house, profile) == {"outcome": "executed"}
    assert house.sent() == [preset]
    assert override(house) == SOURCE_CONTROL_CENTER
    await house.move(value)
    await house.thermostat(preset_modes=DEVICE["preset_modes"], preset_mode=preset)
    assert house.sent() == [preset]
    assert "command_sent" in reasons(house)


async def test_an_already_active_profile_sends_nothing_but_is_held(house) -> None:
    """The choice stands although no command is needed."""
    await start(house)
    house.calls.clear()
    assert await apply(house, "occupied") == {"outcome": "unchanged"}
    assert house.sent() == []
    assert override(house) == SOURCE_CONTROL_CENTER


async def test_the_command_carries_the_context_of_the_user(house) -> None:
    """The native action runs with the caller's Context."""
    await start(house)
    contexts: list[Context] = []

    async def _record(call: ServiceCall) -> None:
        contexts.append(call.context)

    house.hass.services.async_register("climate", "set_preset_mode", _record)
    context = Context(user_id="someone")
    await controller(house).async_apply_manual_profile("clear", context)
    assert [item.user_id for item in contexts] == ["someone"]
    assert is_own_climate_context(house.hass, context.id)


@pytest.mark.parametrize(
    ("profile", "device", "key"),
    [
        ("sleep", dict(DEVICE), "climate_profile_not_configured"),
        ("nonsense", dict(DEVICE), "climate_profile_not_configured"),
        ("clear", {"state": "unavailable"}, "climate_entity_unavailable"),
        ("clear", None, "climate_entity_unavailable"),
        ("clear", {"preset_modes": ["eco"]}, "climate_profile_unsupported"),
    ],
    ids=["not-configured", "unknown-state", "unavailable", "missing", "preset"],
)
async def test_a_refused_command_leaves_no_override(
    house, profile, device, key
) -> None:
    """Refused before anything is sent."""
    await house.start({KITCHEN: STATE_ON}, device={KITCHEN: device})
    house.calls.clear()
    with pytest.raises(ServiceValidationError) as err:
        await apply(house, profile)
    assert err.value.translation_key == key
    assert house.sent() == []
    assert override(house) is None


@pytest.mark.parametrize(
    "profile",
    [
        {"type": "custom", "hvac_mode": "cool"},
        {"type": "custom", "temperature": 18, "temperature_unit": "°C"},
    ],
    ids=["hvac-mode", "temperature"],
)
async def test_an_unsupported_function_is_refused(house, profile) -> None:
    """The mode and the target temperature are checked like the automatic control."""
    await start(house, profile_occupied=profile)
    house.calls.clear()
    with pytest.raises(ServiceValidationError) as err:
        await apply(house, "occupied")
    assert err.value.translation_key == "climate_profile_unsupported"
    assert house.sent() == []
    assert override(house) is None


# Failures ---------------------------------------------------------------------------


async def test_a_complete_failure_takes_the_override_back(house) -> None:
    """Nothing was carried out, so the automation stays in charge and sends nothing."""
    await start(house)
    house.calls.clear()
    house.fail = True
    with pytest.raises(HomeAssistantError) as err:
        await apply(house, "clear")
    assert err.value.translation_key == "climate_command_failed"
    assert "device failure" not in str(err.value)
    assert house.sent() == ["away"]  # tried once, not repeated
    assert override(house) is None


async def test_a_failure_keeps_an_earlier_override(house) -> None:
    """A failed command never removes what was valid before."""
    await start(house)
    await external(house)
    house.fail = True
    with pytest.raises(HomeAssistantError):
        await apply(house, "clear")
    assert override(house) == SOURCE_EXTERNAL


async def test_a_partly_applied_profile_keeps_the_override(house) -> None:
    """The mode was set, the temperature failed: no counter action."""
    await start(house, profile_occupied=TWO_STEPS, device={KITCHEN: {"state": "off"}})
    await house.thermostat("off", **TARGET)
    sent: list[str] = []

    async def _mode(call: ServiceCall) -> None:
        sent.append(call.service)

    async def _temperature(call: ServiceCall) -> None:
        raise HomeAssistantError("device failure")

    house.hass.services.async_register("climate", "set_hvac_mode", _mode)
    house.hass.services.async_register("climate", "set_temperature", _temperature)
    assert await apply(house, "occupied") == {"outcome": "partial"}
    assert sent == ["set_hvac_mode"]
    assert override(house) == SOURCE_CONTROL_CENTER
    assert "action_partial" in reasons(house)


async def test_a_timeout_is_not_taken_as_nothing_done(house) -> None:
    """The device may have carried it out: the override stays."""
    await start(house)

    async def _timeout(call: ServiceCall) -> None:
        raise TimeoutError

    house.hass.services.async_register("climate", "set_preset_mode", _timeout)
    assert await apply(house, "clear") == {"outcome": "partial"}
    assert override(house) == SOURCE_CONTROL_CENTER
    assert "command_unconfirmed" in reasons(house)


async def test_a_command_without_a_report_is_not_a_reported_state(house) -> None:
    """The thermostat keeps its old preset; the result only says what was sent."""
    await start(house)

    async def _silent(call: ServiceCall) -> None:
        return

    house.hass.services.async_register("climate", "set_preset_mode", _silent)
    assert await apply(house, "clear") == {"outcome": "executed"}
    assert house.hass.states.get(climate(KITCHEN)).attributes["preset_mode"] == (
        "comfort"
    )
    assert override(house) == SOURCE_CONTROL_CENTER


# Lifetime of the override -----------------------------------------------------------


@pytest.mark.parametrize("value", ["unknown", "unavailable"])
async def test_unknown_presence_does_not_end_the_override(house, value) -> None:
    """Missing data is no transition; the same presence afterwards is none either."""
    await start(house)
    await apply(house, "clear")
    house.calls.clear()
    await house.move(value)
    assert override(house) == SOURCE_CONTROL_CENTER
    await house.move(STATE_ON)
    assert override(house) == SOURCE_CONTROL_CENTER
    assert house.sent() == []


@pytest.mark.parametrize(
    ("first", "second", "profile", "expected"),
    [
        (STATE_ON, STATE_OFF, "occupied", ["away"]),
        (STATE_OFF, STATE_ON, "clear", ["comfort"]),
    ],
    ids=["occupied-to-clear", "clear-to-occupied"],
)
async def test_a_real_presence_change_ends_the_override(
    house, first, second, profile, expected
) -> None:
    """The automation judges the new state."""
    await start(house, first)
    await apply(house, profile)
    house.calls.clear()
    await house.move(second)
    assert override(house) is None
    assert house.sent() == expected
    assert "presence_changed" in reasons(house)


async def test_a_change_through_unknown_presence_still_counts(house) -> None:
    """Occupied, unknown, measured free is a change."""
    await start(house)
    await external(house)
    house.calls.clear()
    await house.move("unavailable")
    await house.move(STATE_OFF)
    assert override(house) is None
    assert house.sent() == ["away"]


async def test_secondary_states_and_attributes_keep_the_override(house) -> None:
    """Sleep, brightness-like and thermostat reports are no presence change."""
    house.hass.states.async_set(SLEEP, STATE_OFF)
    await start(
        house,
        options={"secondary_states": {"sleep_entity": SLEEP}},
        profile_occupied={"type": "custom", "hvac_mode": "heat"},
    )
    await external(house)
    house.calls.clear()
    await house.set(SLEEP, STATE_ON)
    await house.set(BRIGHT, "800", device_class="illuminance")
    await house.thermostat(preset_modes=DEVICE["preset_modes"], current_temperature=18)
    await house.move(STATE_ON)
    assert override(house) == SOURCE_EXTERNAL
    assert house.sent() == []
    assert "manual_override_active" in reasons(house)


async def test_a_returning_thermostat_does_not_bypass_the_override(house) -> None:
    """Availability is evaluated, the override is respected."""
    await start(house)
    await apply(house, "clear")
    house.calls.clear()
    await house.thermostat("unavailable")
    await house.thermostat(preset_modes=DEVICE["preset_modes"])
    assert house.sent() == []


async def test_ending_the_override_hands_back_to_the_automation(house) -> None:
    """The current Area state is applied at once."""
    await start(house)
    await apply(house, "clear")
    house.calls.clear()
    assert await controller(house).async_end_manual_override() is True
    await house.hass.async_block_till_done()
    assert override(house) is None
    assert house.sent() == ["comfort"]
    assert await controller(house).async_end_manual_override() is False
    assert "override_released" in reasons(house)


# Recognition ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "context",
    [
        Context(user_id="someone"),
        Context(parent_id="automation-run"),
        Context(),
    ],
    ids=["user", "automation", "script-without-parent"],
)
async def test_any_foreign_climate_action_is_a_manual_choice(house, context) -> None:
    """Users, automations and scripts are treated alike."""
    await start(house)
    await external(house, context=context)
    assert override(house) == SOURCE_EXTERNAL
    assert "external_change" in reasons(house)


@pytest.mark.parametrize("target", ["all", "list"])
async def test_every_way_of_targeting_the_thermostat_counts(house, target) -> None:
    """`all` and lists reach the thermostat too."""
    await start(house)

    async def _accept(call: ServiceCall) -> None:
        return

    house.hass.services.async_register("climate", "set_preset_mode", _accept)
    await external(
        house,
        target="all" if target == "all" else [climate(KITCHEN), climate(LIVING)],
    )
    assert override(house) == SOURCE_EXTERNAL


async def test_another_thermostat_and_device_reports_are_no_override(house) -> None:
    """A change at the device cannot be told apart from its own schedule."""
    await start(house)
    house.hass.states.async_set(climate(LIVING), "heat", ATTRIBUTES)
    await external(house, target=climate(LIVING))
    await house.thermostat(
        preset_modes=DEVICE["preset_modes"], preset_mode="eco", temperature=25
    )
    assert override(house) is None


async def test_own_automatic_commands_are_no_override(house) -> None:
    """Start, presence changes and reload leave no override."""
    await start(house)
    await house.move(STATE_OFF)
    await house.move(STATE_ON)
    await house.reload()
    assert house.sent() == ["comfort", "away", "comfort"]
    assert override(house) is None


# Reload and restart -----------------------------------------------------------------


@pytest.mark.parametrize("source", ["panel", "external"])
async def test_a_reload_keeps_the_override(house, source) -> None:
    """Nothing is sent over the manual choice."""
    await start(house)
    if source == "panel":
        await apply(house, "clear")
    else:
        await external(house)
    expected = override(house)
    house.calls.clear()
    await house.reload()
    assert override(house) == expected
    assert house.sent() == []
    await house.move(STATE_OFF)
    assert override(house) is None


def _stored_switch(presence: str | None, entity: str | None = None) -> State:
    return State(
        switch(KITCHEN),
        STATE_ON,
        {
            "manual_override": True,
            "manual_override_source": SOURCE_EXTERNAL,
            "manual_override_presence": presence,
            "manual_override_profile": None,
            "manual_override_entity": entity or climate(KITCHEN),
        },
    )


@pytest.mark.parametrize(
    ("presence", "value", "kept", "sent"),
    [
        ("occupied", STATE_ON, True, []),
        ("clear", STATE_OFF, True, []),
        ("occupied", STATE_OFF, False, ["away"]),
        ("clear", STATE_ON, False, ["comfort"]),
        ("occupied", "unavailable", True, []),
        (None, STATE_OFF, True, []),
    ],
    ids=[
        "same-occupied",
        "same-clear",
        "left",
        "entered",
        "unknown-presence",
        "made-while-unknown",
    ],
)
async def test_a_restart_restores_only_what_still_applies(
    house, presence, value, kept, sent
) -> None:
    """The stored presence is compared with the measured one."""
    await start(house, value, restore=[_stored_switch(presence)])
    assert override(house) == (SOURCE_EXTERNAL if kept else None)
    assert house.sent() == sent


async def test_a_restored_clear_timeout_keeps_the_override(house) -> None:
    """A running clear timeout is still occupied."""
    await start(
        house,
        STATE_OFF,
        restore=[
            _stored_switch("occupied"),
            stored(KITCHEN, "occupied", clear_at=120),
        ],
        clear_timeout=10,
    )
    assert override(house) == SOURCE_EXTERNAL
    assert house.sent() == []


async def test_an_override_of_another_thermostat_is_dropped(house) -> None:
    """The configured thermostat changed since."""
    await start(house, restore=[_stored_switch("occupied", "climate.old")])
    assert override(house) is None


async def test_unknown_presence_after_a_restart_sends_no_clear_profile(
    house,
) -> None:
    """The cold start rule of package D is unchanged."""
    await start(house, "unknown")
    assert house.sent() == []


# Enabling the automation ------------------------------------------------------------


async def test_enabling_the_automation_evaluates_a_free_room_at_once(house) -> None:
    """No movement is needed: a permanently empty room reports nothing further."""
    await start(house, STATE_OFF)
    await automation(house, "turn_off")
    await house.thermostat(preset_modes=DEVICE["preset_modes"], preset_mode="eco")
    house.calls.clear()
    await automation(house, "turn_on")
    assert house.sent() == ["away"]


async def test_enabling_sends_nothing_that_is_already_set_or_unknown(house) -> None:
    """A matching thermostat and unknown presence get no command."""
    await start(house, STATE_OFF)
    await automation(house, "turn_off")
    house.calls.clear()
    await automation(house, "turn_on")
    await automation(house, "turn_off")
    await house.move("unavailable")
    await automation(house, "turn_on")
    assert house.sent() == []


async def test_a_disabled_automation_stays_quiet_and_keeps_the_override(
    house,
) -> None:
    """Off and override are separate: enabling respects a valid override."""
    await start(house)
    await automation(house, "turn_off")
    await external(house)
    house.calls.clear()
    await automation(house, "turn_on")
    assert house.sent() == []
    assert override(house) == SOURCE_EXTERNAL


async def test_a_manual_profile_works_while_the_automation_is_off(house) -> None:
    """Manual control does not depend on the automation."""
    await start(house)
    await automation(house, "turn_off")
    house.calls.clear()
    assert await apply(house, "clear") == {"outcome": "executed"}
    assert house.sent() == ["away"]


# Concurrency ------------------------------------------------------------------------


async def test_two_quick_manual_commands_end_with_the_newer(house) -> None:
    """The older one waits or stops; nothing old follows the newer command."""
    await start(house)
    house.calls.clear()
    gate = house.gate = asyncio.Event()
    house.started.clear()
    first = asyncio.create_task(apply(house, "clear"))
    await house.started.wait()
    second = asyncio.create_task(apply(house, "occupied"))
    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(first, second)
    assert house.sent() == ["away", "comfort"]
    assert controller(house).override.profile == "occupied"


async def test_a_waiting_command_that_was_replaced_sends_nothing(house) -> None:
    """Only the newest of three reaches the thermostat after the running one."""
    await start(house)
    house.calls.clear()
    gate = house.gate = asyncio.Event()
    house.started.clear()
    first = asyncio.create_task(apply(house, "clear"))
    await house.started.wait()
    second = asyncio.create_task(apply(house, "occupied"))
    await asyncio.sleep(0)
    third = asyncio.create_task(apply(house, "clear"))
    await asyncio.sleep(0)
    gate.set()
    results = await asyncio.gather(first, second, third)
    assert results[1] == {"outcome": "superseded"}
    assert house.sent() == ["away", "away"]


async def test_a_thermostat_lost_while_waiting_refuses_the_command(house) -> None:
    """Checked again before sending; the earlier choice stays valid."""
    await start(house)
    house.calls.clear()

    async def _silent(call: ServiceCall) -> None:
        house.started.set()
        await gate.wait()

    gate = asyncio.Event()
    house.started.clear()
    house.hass.services.async_register("climate", "set_preset_mode", _silent)
    first = asyncio.create_task(
        controller(house).async_apply_manual_profile("clear", Context())
    )
    await house.started.wait()
    second = asyncio.create_task(
        controller(house).async_apply_manual_profile("occupied", Context())
    )
    await asyncio.sleep(0)
    house.hass.states.async_set(climate(KITCHEN), "unavailable")
    gate.set()
    await first
    with pytest.raises(ServiceValidationError):
        await second
    assert override(house) == SOURCE_CONTROL_CENTER
    assert controller(house).override.profile == "clear"


async def test_a_manual_command_follows_a_running_automatic_one(house) -> None:
    """The manual choice is sent last and held."""
    await start(house)
    house.calls.clear()
    gate = house.gate = asyncio.Event()
    house.started.clear()
    await presence_report(house, STATE_OFF)
    await house.started.wait()
    manual = asyncio.create_task(apply(house, "occupied"))
    await asyncio.sleep(0)
    gate.set()
    await manual
    # The reported state could not be trusted, so the command is sent again.
    assert house.sent() == ["away", "comfort"]
    assert override(house) == SOURCE_CONTROL_CENTER


async def test_a_presence_change_stops_the_rest_of_a_manual_command(house) -> None:
    """The transition is the newer decision."""
    await start(house, STATE_OFF, profile_occupied=TWO_STEPS)
    await house.thermostat("off", **TARGET, preset_modes=DEVICE["preset_modes"])
    house.calls.clear()
    gate = house.gate = asyncio.Event()
    house.started.clear()
    manual = asyncio.create_task(apply(house, "occupied"))
    await house.started.wait()
    await presence_report(house, STATE_ON)
    for _ in range(20):
        await asyncio.sleep(0)
    gate.set()
    assert (await manual) == {"outcome": "superseded"}
    assert override(house) is None


async def test_an_unload_stops_the_remaining_commands(house) -> None:
    """Nothing is sent after the entry is gone."""
    await start(house, STATE_OFF, profile_occupied=TWO_STEPS)
    await house.thermostat("off", **TARGET, preset_modes=DEVICE["preset_modes"])
    house.calls.clear()
    gate = house.gate = asyncio.Event()
    house.started.clear()
    manual = asyncio.create_task(
        controller(house).async_apply_manual_profile("occupied", Context())
    )
    await house.started.wait()
    await house.hass.config_entries.async_unload(house.entry.entry_id)
    gate.set()
    await manual
    await house.hass.async_block_till_done()
    assert house.sent() == ["set_hvac_mode"]


async def test_two_areas_keep_their_overrides_apart(house) -> None:
    """Each thermostat has its own override."""
    await house.start(
        {KITCHEN: STATE_ON, LIVING: STATE_ON},
        device={KITCHEN: dict(DEVICE), LIVING: dict(DEVICE)},
    )
    house.calls.clear()
    await apply(house, "clear")
    assert override(house) == SOURCE_CONTROL_CENTER
    assert override(house, LIVING) is None
    await house.move(STATE_OFF, LIVING)
    assert override(house) == SOURCE_CONTROL_CENTER
    assert house.sent(LIVING) == ["away"]


# WebSocket --------------------------------------------------------------------------


async def _command(client: Any, command: str, **data: Any) -> dict[str, Any]:
    await client.send_json_auto_id({"type": f"adaptive_areas/{command}", **data})
    return await client.receive_json()


async def test_the_panel_applies_and_ends(house, hass_ws_client) -> None:
    """The commands name an Area and a profile; the status reports the override."""
    await start(house)
    client = await hass_ws_client(house.hass)
    house.calls.clear()
    applied = await _command(
        client, "apply_climate_profile", area_id=KITCHEN.value, profile="clear"
    )
    assert applied["result"] == {"outcome": "executed"}
    status = (
        await _command(client, "get_climate_runtime_status", area_id=KITCHEN.value)
    )["result"]
    assert status["manual_override"] == {"source": "control_center", "profile": "clear"}
    assert status["reason"] == "manual_override"
    assert [item["state"] for item in status["profiles"]] == ["clear", "occupied"]
    assert status["automation_entity"] == switch(KITCHEN)
    ended = await _command(client, "end_climate_override", area_id=KITCHEN.value)
    assert ended["result"] == {"ended": True}
    assert house.sent() == ["away", "comfort"]


async def test_the_panel_gets_translatable_refusals(house, hass_ws_client) -> None:
    """Unknown Areas, unknown profiles and extra entity ids are refused."""
    await start(house)
    client = await hass_ws_client(house.hass)
    house.calls.clear()
    for data, key in (
        ({"area_id": "garage", "profile": "clear"}, "climate_area_not_found"),
        (
            {"area_id": KITCHEN.value, "profile": "extended"},
            "climate_profile_not_configured",
        ),
    ):
        response = await _command(client, "apply_climate_profile", **data)
        assert response["error"]["translation_key"] == key
    foreign = await _command(
        client,
        "apply_climate_profile",
        area_id=KITCHEN.value,
        profile="clear",
        entity_id="climate.other",
    )
    assert foreign["error"]["code"] == "invalid_format"
    house.fail = True
    failed = await _command(
        client, "apply_climate_profile", area_id=KITCHEN.value, profile="clear"
    )
    assert failed["error"]["translation_key"] == "climate_command_failed"
    assert "device failure" not in str(failed)


@pytest.mark.parametrize("command", ["apply_climate_profile", "end_climate_override"])
async def test_only_administrators_may_control(
    house, hass_ws_client, hass_read_only_access_token, command
) -> None:
    """The server, not the panel, is the boundary."""
    await start(house)
    client = await hass_ws_client(house.hass, hass_read_only_access_token)
    house.calls.clear()
    data = {"area_id": KITCHEN.value}
    if command == "apply_climate_profile":
        data["profile"] = "clear"
    response = await _command(client, command, **data)
    assert response["error"]["code"] == "unauthorized"
    assert house.sent() == []
    assert override(house) is None


async def test_the_public_trace_keeps_every_climate_code(house, hass_ws_client) -> None:
    """Allow lists: nothing the climate control records becomes `other` or vanishes."""
    await start(house)
    client = await hass_ws_client(house.hass)
    await _command(
        client, "apply_climate_profile", area_id=KITCHEN.value, profile="clear"
    )
    await automation(house, "turn_off")
    await automation(house, "turn_on")
    await _command(client, "end_climate_override", area_id=KITCHEN.value)
    await external(house)
    await house.move(STATE_OFF)
    public = (
        await _command(client, "get_decision_trace", area_id=KITCHEN.value, limit=20)
    )["result"]["entries"]
    public = [item for item in public if item["feature"] == "climate_control"]
    area = next(a for a in iter_runtime_areas(house.hass) if a.id == KITCHEN.value)
    stored_entries = [
        item
        for item in area.decision_trace.export()
        if item["feature"] == "climate_control"
    ][::-1]
    for key in ("trigger", "decision", "outcome", "reason_codes"):
        assert [item[key] for item in public] == [item[key] for item in stored_entries]


async def test_a_removed_area_takes_no_further_command(house, hass_ws_client) -> None:
    """The running command stops; the Area is unknown afterwards."""
    await house.start(
        {KITCHEN: STATE_OFF, LIVING: STATE_OFF},
        device={KITCHEN: dict(DEVICE), LIVING: dict(DEVICE)},
        profile_occupied=TWO_STEPS,
    )
    await house.thermostat("off", **TARGET, preset_modes=DEVICE["preset_modes"])
    client = await hass_ws_client(house.hass)
    old = controller(house)
    house.calls.clear()
    gate = house.gate = asyncio.Event()
    house.started.clear()
    manual = asyncio.create_task(old.async_apply_manual_profile("occupied", Context()))
    await house.started.wait()
    deleted = await _command(client, "delete_area", area_id=KITCHEN.value)
    assert deleted["result"]["ok"] is True
    gate.set()
    await manual
    await house.hass.async_block_till_done()
    assert house.sent() == ["set_hvac_mode"]
    response = await _command(
        client, "apply_climate_profile", area_id=KITCHEN.value, profile="clear"
    )
    assert response["error"]["translation_key"] == "climate_area_not_found"
