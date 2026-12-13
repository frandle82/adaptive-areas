"""Climate control after a Home Assistant restart and across its lifecycle.

A cold start (Home Assistant not running, restored states) with a real GlobalEntry.
The climate services are recorded; the fake device reports what it was told, so
"already set" behaves as with a real thermostat. Every test asserts the calls sent and
their order.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.const import ATTR_ENTITY_ID, STATE_OFF, STATE_ON
from homeassistant.core import CoreState, HomeAssistant, ServiceCall, State
from homeassistant.helpers import area_registry as ar
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_fire_time_changed,
    mock_restore_cache,
)

from custom_components.adaptive_areas.binary_sensor import presence as aa_presence
from custom_components.adaptive_areas.const import (
    CONF_CLEAR_TIMEOUT,
    CONF_ENABLED_FEATURES,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.switch import climate_control as aa_climate
from tests.const import MockAreaIds
from tests.helpers import (
    async_settle_meta_area_reloads,
    get_basic_config_entry_data,
    global_config_entry,
)

KITCHEN = MockAreaIds.KITCHEN
LIVING = MockAreaIds.LIVING_ROOM
META = MockAreaIds.INTERIOR
ATTRIBUTES = {
    "preset_modes": ["away", "comfort"],
    "preset_mode": "none",
    "hvac_modes": ["off", "heat"],
    "supported_features": 16,  # PRESET_MODE only
}


def motion(area: MockAreaIds) -> str:
    """Motion sensor of an Area."""
    return f"binary_sensor.motion_{area.value}"


def climate(area: MockAreaIds) -> str:
    """Climate entity of an Area."""
    return f"climate.thermostat_{area.value}"


def switch(area: MockAreaIds) -> str:
    """Climate control switch of an Area."""
    return f"switch.adaptive_areas_climate_control_{area.value}"


def presence(area: MockAreaIds) -> str:
    """Presence sensor of an Area."""
    return f"binary_sensor.adaptive_areas_presence_tracking_{area.value}_area_state"


def stored(area: MockAreaIds, *states: str, clear_at: float | None = None) -> State:
    """Presence state of the previous run; `clear_at` in seconds from now."""
    attributes: dict[str, Any] = {"states": list(states)}
    if clear_at is not None:
        deadline = dt_util.utcnow() + timedelta(seconds=clear_at)
        attributes["clear_at"] = deadline.isoformat()
    return State(
        presence(area), STATE_ON if "occupied" in states else STATE_OFF, attributes
    )


class House:
    """Areas with one thermostat each and every climate call that is sent."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Register the recording climate services."""
        self.hass = hass
        self.calls: list[tuple[str, str]] = []
        self.entry: Any = None
        self.gate: asyncio.Event | None = None
        self.started: asyncio.Event = asyncio.Event()
        self.fail = False
        for service in ("set_preset_mode", "set_hvac_mode", "set_temperature"):
            hass.services.async_register("climate", service, self._service)

    async def _service(self, call: ServiceCall) -> None:
        entity_id = call.data[ATTR_ENTITY_ID]
        value = call.data.get("preset_mode", call.service)
        self.started.set()
        if self.gate is not None:
            gate, self.gate = self.gate, None
            await gate.wait()
        self.calls.append((entity_id, value))
        if self.fail:
            raise ValueError("device failure")
        state = self.hass.states.get(entity_id)
        self.hass.states.async_set(
            entity_id, state.state, {**state.attributes, "preset_mode": value}
        )

    def sent(self, area: MockAreaIds = KITCHEN) -> list[str]:
        """Presets (or services) sent to the thermostat of an Area, in order."""
        return [value for entity_id, value in self.calls if entity_id == climate(area)]

    async def set(self, entity_id: str, value: str, **attributes: Any) -> None:
        """Report a state."""
        self.hass.states.async_set(entity_id, value, attributes)
        await self.hass.async_block_till_done()

    async def move(self, value: str, area: MockAreaIds = KITCHEN) -> None:
        """Report the motion sensor of an Area."""
        await self.set(motion(area), value, device_class="motion")

    async def thermostat(
        self, value: str = "heat", area: MockAreaIds = KITCHEN, **attributes: Any
    ) -> None:
        """Report the thermostat of an Area."""
        await self.set(climate(area), value, **{**ATTRIBUTES, **attributes})

    async def wait(self, freezer: Any, minutes: float) -> None:
        """Let time pass."""
        freezer.tick(timedelta(minutes=minutes))
        async_fire_time_changed(self.hass, dt_util.utcnow())
        await self.hass.async_block_till_done()

    async def start(
        self,
        areas: dict[MockAreaIds, str | None] | None = None,
        *,
        restore: list[State] | None = None,
        device: dict[MockAreaIds, Any] | None = None,
        clear_timeout: int = 0,
        profile_clear: dict[str, Any] | None = None,
        profile_occupied: dict[str, Any] | None = None,
        meta: bool = False,
        options: dict[str, Any] | None = None,
    ) -> None:
        """Cold start. `areas` maps an Area to the motion state it starts with.

        `device` overrides the thermostat of an Area: None means not there yet.
        """
        areas = areas or {KITCHEN: STATE_OFF}
        device = device or {}
        hass = self.hass
        given = {state.entity_id for state in restore or []}
        mock_restore_cache(
            hass,
            [
                *(State(switch(a), STATE_ON) for a in areas if switch(a) not in given),
                *(restore or []),
            ],
        )
        hass.set_state(CoreState.not_running)
        assert await async_setup_component(hass, "binary_sensor", {})
        configs = []
        for area, motion_state in areas.items():
            ar.async_get(hass).async_create(area.value)
            if motion_state is not None:
                hass.states.async_set(
                    motion(area), motion_state, {"device_class": "motion"}
                )
            attributes = device.get(area, {})
            if attributes is not None:
                hass.states.async_set(
                    climate(area),
                    attributes.pop("state", "heat"),
                    {**ATTRIBUTES, **attributes},
                )
            data = get_basic_config_entry_data(area)
            data["include_entities"] = [motion(area)]
            data[CONF_CLEAR_TIMEOUT] = clear_timeout
            feature: dict[str, Any] = {
                "entity_id": climate(area),
                "climate_occupancy_threshold": 0,
                "preset_clear": "away",
                "preset_occupied": "comfort",
            }
            if profile_clear is not None:
                feature["profile_clear"] = profile_clear
            if profile_occupied is not None:
                feature["profile_occupied"] = profile_occupied
            data[CONF_ENABLED_FEATURES] = {"climate_control": feature}
            data.update(options or {})
            configs.append(data)
        if meta:
            hass.states.async_set(climate(META), "heat", ATTRIBUTES)
            data = get_basic_config_entry_data(META)
            data[CONF_ENABLED_FEATURES] = {
                "climate_control": {
                    "entity_id": climate(META),
                    "climate_occupancy_threshold": 0,
                    "preset_clear": "away",
                    "preset_occupied": "comfort",
                }
            }
            configs.append(data)
            mock_restore_cache(
                hass,
                [
                    *(State(switch(a), STATE_ON) for a in (*areas, META)),
                    *(restore or []),
                ],
            )
        self.entry = global_config_entry(*configs)
        self.entry.add_to_hass(hass)
        assert await async_setup_component(hass, DOMAIN, {})
        await hass.async_block_till_done()
        await hass.async_start()
        await hass.async_block_till_done()
        if meta:
            await async_settle_meta_area_reloads(hass)

    async def reload(self) -> None:
        """Reload the config entry."""
        assert await self.hass.config_entries.async_reload(self.entry.entry_id)
        await self.hass.async_block_till_done()

    async def unload(self) -> None:
        """Unload the config entry."""
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()

    def trace(self) -> list[tuple[str, str, str]]:
        """Climate trace entries: (trigger, outcome, first reason)."""
        area = next(a for a in iter_runtime_areas(self.hass) if not a.is_meta())
        return [
            (entry["trigger"], entry["outcome"], entry["reason_codes"][0])
            for entry in area.decision_trace.export()
            if entry["feature"] == "climate_control"
        ]


def _force_order(monkeypatch: pytest.MonkeyPatch, first: str) -> None:
    """Make the presence sensor or the climate switch finish its setup first."""
    done = asyncio.Event()
    classes = {
        "presence": aa_presence.AreaStateBinarySensor,
        "switch": aa_climate.ClimateControlSwitch,
    }
    leader = classes[first]
    follower = classes["switch" if first == "presence" else "presence"]
    leader_added = leader.async_added_to_hass
    follower_added = follower.async_added_to_hass

    async def _leader(self: Any) -> None:
        await leader_added(self)
        done.set()

    async def _follower(self: Any) -> None:
        await done.wait()
        await follower_added(self)

    monkeypatch.setattr(leader, "async_added_to_hass", _leader)
    monkeypatch.setattr(follower, "async_added_to_hass", _follower)


@pytest.fixture(name="house")
async def house_fixture(hass: HomeAssistant):
    """Provide a House and unload it again."""
    house = House(hass)
    yield house
    if house.entry is not None:
        await hass.config_entries.async_unload(house.entry.entry_id)


# Restart: the state that is true now -------------------------------------------------


@pytest.mark.parametrize(
    "restore",
    [[], [stored(KITCHEN, "clear")]],
    ids=["nothing-stored", "stored-clear"],
)
async def test_01_a_confirmed_free_room_gets_the_clear_profile_once(
    house, restore
) -> None:
    """Nothing changes after the start; the profile is still applied, once."""
    await house.start(restore=restore)
    assert house.sent() == ["away"]
    await house.move(STATE_OFF)
    await house.thermostat(preset_mode="away", current_temperature=19)
    assert house.sent() == ["away"]
    assert ("initial", "executed", "area_state_matched") in house.trace()


async def test_02_an_occupied_room_gets_the_occupied_profile(house) -> None:
    """A room occupied at the start gets its profile without any further event."""
    await house.start({KITCHEN: STATE_ON})
    assert house.sent() == ["comfort"]


@pytest.mark.parametrize("value", ["unknown", "unavailable"])
async def test_03_04_unknown_presence_forces_no_clear_profile(house, value) -> None:
    """Missing data is not vacancy; the recovered source is evaluated."""
    await house.start({KITCHEN: value})
    assert house.sent() == []
    assert any(reason == "presence_unknown" for _, _, reason in house.trace())
    await house.move(STATE_OFF)
    assert house.sent() == ["away"]


async def test_05_a_late_sensor_is_followed(house) -> None:
    """The motion sensor is still unavailable at the start, as after a real restart."""
    await house.start({KITCHEN: "unavailable"})
    assert house.sent() == []
    await house.move(STATE_ON)
    assert house.sent() == ["comfort"]
    await house.move(STATE_OFF)
    assert house.sent() == ["comfort", "away"]


async def test_06_a_matching_device_gets_no_command(house) -> None:
    """A thermostat that already has the profile is left alone."""
    await house.start(device={KITCHEN: {"preset_mode": "away"}})
    assert house.sent() == []


async def test_07_a_differing_device_gets_one_command(house) -> None:
    """A thermostat with another preset is corrected once."""
    await house.start(device={KITCHEN: {"preset_mode": "comfort"}})
    assert house.sent() == ["away"]


# Clear timeout -----------------------------------------------------------------------


async def test_08_a_running_clear_timeout_still_counts_as_occupied(
    house, freezer
) -> None:
    """No clear profile before the stored deadline, exactly one after it."""
    await house.start(
        restore=[stored(KITCHEN, "occupied", clear_at=120)],
        clear_timeout=10,
    )
    assert house.sent() == ["comfort"]
    await house.wait(freezer, 3)
    assert house.sent() == ["comfort", "away"]


@pytest.mark.parametrize("first", ["presence", "switch"])
@pytest.mark.parametrize(
    ("clear_at", "timeout"),
    [(-3600, 10), (None, 0)],
    ids=["deadline-passed", "no-timeout"],
)
async def test_09_an_expired_clear_timeout_is_not_extended(
    house, monkeypatch, first, clear_at, timeout
) -> None:
    """The occupancy is over at setup: only the clear profile, in both orders."""
    _force_order(monkeypatch, first)
    await house.start(
        restore=[stored(KITCHEN, "occupied", clear_at=clear_at)],
        clear_timeout=timeout,
    )
    assert house.sent() == ["away"]


# Reload ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "preset"), [(STATE_OFF, "away"), (STATE_ON, "comfort")]
)
async def test_10_11_a_reload_sends_only_what_differs(house, value, preset) -> None:
    """A matching device gets nothing; a manually changed one gets the profile once."""
    await house.start({KITCHEN: value})
    assert house.sent() == [preset]
    await house.reload()
    assert house.sent() == [preset]
    await house.thermostat(preset_mode="none")
    assert house.sent() == [preset]  # a manual change stays without a reload
    await house.reload()
    assert house.sent() == [preset, preset]


# Device availability -----------------------------------------------------------------


@pytest.mark.parametrize("missing", [None, {"state": "unavailable"}])
async def test_12_13_a_late_thermostat_gets_the_current_profile(house, missing) -> None:
    """Nothing is sent or queued; the state at its return decides."""
    await house.start(device={KITCHEN: missing})
    assert house.sent() == []
    await house.move(STATE_ON)
    assert house.sent() == []
    await house.thermostat()
    assert house.sent() == ["comfort"]
    # A later dropout does not send a profile again: manual changes stay.
    await house.thermostat("unavailable")
    await house.thermostat(preset_mode="none")
    assert house.sent() == ["comfort"]


async def test_13_the_listener_ends_with_the_entry(house) -> None:
    """No call after the entry is unloaded."""
    await house.start(device={KITCHEN: None})
    await house.unload()
    await house.thermostat()
    assert house.sent() == []


@pytest.mark.parametrize(
    "profile",
    [
        {"type": "custom", "hvac_mode": "cool"},
        {"type": "custom", "temperature": 18, "temperature_unit": "°C"},
    ],
    ids=["14-hvac-mode", "15-temperature"],
)
async def test_14_15_an_unsupported_profile_sends_nothing(house, profile) -> None:
    """An unsupported profile is reported, not partly sent."""
    await house.start(profile_clear=profile)
    assert house.sent() == []
    assert ("initial", "failed", "unsupported_setting") in house.trace()


async def test_16_a_failed_call_is_not_repeated(house) -> None:
    """Neither presence reports nor the returning device repeat a failed call."""
    house.fail = True
    await house.start()
    assert house.sent() == ["away"]
    await house.move(STATE_OFF)
    await house.thermostat("unavailable")
    await house.thermostat()
    assert house.sent() == ["away"]
    assert ("initial", "failed", "action_failed") in house.trace()


# Incomplete device data --------------------------------------------------------------

NO_PRESETS: dict[str, Any] = {"preset_modes": [], "supported_features": 0}


@pytest.mark.parametrize(
    "first",
    [None, {"state": "unavailable"}, dict(NO_PRESETS)],
    ids=["appears-later", "unavailable-first", "available-at-once"],
)
async def test_late_functions_apply_the_profile_once(house, first) -> None:
    """An available thermostat adds its presets afterwards, without a dropout."""
    await house.start(device={KITCHEN: first})
    await house.thermostat(**NO_PRESETS)
    assert house.sent() == []
    await house.thermostat()
    assert house.sent() == ["away"]
    assert (
        "climate_capabilities_changed",
        "executed",
        "area_state_matched",
    ) in house.trace()
    # A manual change and further reports stay without a command.
    await house.thermostat(preset_mode="none", current_temperature=20)
    await house.thermostat(**NO_PRESETS)
    await house.thermostat()
    assert house.sent() == ["away"]


async def test_reports_without_the_needed_function_change_nothing(house) -> None:
    """No command and no further failure while the preset is still missing."""
    await house.start(device={KITCHEN: dict(NO_PRESETS)})
    entries = house.trace()
    await house.thermostat(**NO_PRESETS, current_temperature=20)
    await house.thermostat(preset_modes=["comfort"])
    await house.move(STATE_OFF)
    assert house.sent() == []
    assert house.trace() == entries


async def test_a_dropout_before_the_functions_arrive(house) -> None:
    """Nothing while unavailable; the returning, complete device gets the profile."""
    await house.start(device={KITCHEN: dict(NO_PRESETS)})
    await house.thermostat("unavailable")
    await house.thermostat(**NO_PRESETS)
    await house.thermostat("unavailable")
    assert house.sent() == []
    await house.thermostat()
    assert house.sent() == ["away"]


async def test_the_newest_room_decision_wins_after_late_functions(house) -> None:
    """A refused profile is not kept: the state of the room decides."""
    await house.start(device={KITCHEN: dict(NO_PRESETS)})
    await house.move(STATE_ON)
    await house.thermostat()
    assert house.sent() == ["comfort"]


async def test_an_applied_profile_forgets_its_earlier_refusal(house) -> None:
    """A report after a successful command never sends the profile again."""
    await house.start(
        device={KITCHEN: dict(NO_PRESETS)}, profile_occupied={"type": "keep"}
    )
    await house.move(STATE_ON)  # "no change" replaces the refused profile
    await house.thermostat()
    await house.move(STATE_OFF)
    assert house.sent() == ["away"]
    await house.thermostat(preset_mode="none", current_temperature=20)
    assert house.sent() == ["away"]


async def test_late_functions_after_unload_send_nothing(house) -> None:
    """The listener ends with the entry."""
    await house.start(device={KITCHEN: dict(NO_PRESETS)})
    await house.unload()
    await house.thermostat()
    assert house.sent() == []


async def test_late_functions_with_disabled_control_send_nothing(house) -> None:
    """A switched off automation stays off."""
    await house.start(device={KITCHEN: dict(NO_PRESETS)})
    await house.hass.services.async_call(
        "switch", "turn_off", {ATTR_ENTITY_ID: switch(KITCHEN)}, blocking=True
    )
    await house.thermostat()
    assert house.sent() == []


# Order, stale decisions, unload ------------------------------------------------------


async def test_17_quick_presence_changes_are_sent_in_order(house) -> None:
    """Each change sends its profile, in order."""
    await house.start()
    await house.move(STATE_ON)
    await house.move(STATE_OFF)
    assert house.sent() == ["away", "comfort", "away"]


async def test_18_the_newest_decision_wins_over_a_blocked_one(house) -> None:
    """A call in flight finishes; the decision overtaken meanwhile is never sent."""
    await house.start()
    house.gate = gate = asyncio.Event()
    house.started.clear()
    house.hass.states.async_set(motion(KITCHEN), STATE_ON, {"device_class": "motion"})
    await house.started.wait()  # "comfort" is in flight
    for value in (STATE_OFF, STATE_ON, STATE_OFF):
        house.hass.states.async_set(motion(KITCHEN), value, {"device_class": "motion"})
        for _ in range(10):
            await asyncio.sleep(0)
    gate.set()
    await house.hass.async_block_till_done()
    assert house.sent() == ["away", "comfort", "away"]


async def test_19_unload_during_a_call_sends_nothing_further(house) -> None:
    """The call in flight finishes, nothing follows the unload."""
    await house.start()
    house.gate = gate = asyncio.Event()
    house.started.clear()
    house.hass.states.async_set(motion(KITCHEN), STATE_ON, {"device_class": "motion"})
    await house.started.wait()
    house.hass.states.async_set(motion(KITCHEN), STATE_OFF, {"device_class": "motion"})
    for _ in range(10):
        await asyncio.sleep(0)
    assert await house.hass.config_entries.async_unload(house.entry.entry_id)
    gate.set()
    await house.hass.async_block_till_done()
    assert house.sent() == ["away", "comfort"]


async def test_a_meta_area_needs_every_member_to_confirm_absence(house) -> None:
    """One unmeasured member keeps the Meta Area from applying its clear profile."""
    await house.start({KITCHEN: STATE_OFF, LIVING: "unavailable"}, meta=True)
    assert house.sent(META) == []
    await house.move(STATE_OFF, LIVING)
    assert house.sent(META) == ["away"]


async def test_20_every_area_controls_its_own_thermostat(house) -> None:
    """Areas do not command each other's thermostats."""
    await house.start({KITCHEN: STATE_OFF, LIVING: STATE_ON})
    assert house.sent(KITCHEN) == ["away"]
    assert house.sent(LIVING) == ["comfort"]
    await house.move(STATE_OFF, LIVING)
    assert house.sent(KITCHEN) == ["away"]
    assert house.sent(LIVING) == ["comfort", "away"]
