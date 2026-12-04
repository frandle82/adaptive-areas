"""Climate profiles: shared decision, native actions and command hygiene."""

import asyncio
from types import SimpleNamespace

import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from homeassistant.components.climate.const import (
    DOMAIN as CLIMATE_DOMAIN,
    ClimateEntityFeature,
    HVACMode,
)
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import (
    ATTR_ENTITY_ID,
    EVENT_CALL_SERVICE,
    UnitOfTemperature,
)
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_TYPE,
    DOMAIN,
    AdaptiveAreasEvents,
    AreaStates,
)
from custom_components.adaptive_areas.dashboard import build_climate_runtime_status
from custom_components.adaptive_areas.helpers.area import iter_runtime_areas
from custom_components.adaptive_areas.helpers.climate_profile import (
    ClimateProfile,
    build_profile,
    decide,
    profile_save_error,
    wanted_settings,
)
from custom_components.adaptive_areas.switch.climate_control import ClimateControlSwitch

from tests.const import DEFAULT_MOCK_AREA, MOCK_AREAS, MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockClimate

CLIMATE = "climate.device"
CELSIUS = "°C"
ALL_FEATURES = int(
    ClimateEntityFeature.TARGET_TEMPERATURE
    | ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
    | ClimateEntityFeature.TARGET_HUMIDITY
    | ClimateEntityFeature.FAN_MODE
    | ClimateEntityFeature.SWING_MODE
    | ClimateEntityFeature.SWING_HORIZONTAL_MODE
    | ClimateEntityFeature.PRESET_MODE
    | ClimateEntityFeature.TURN_OFF
)
ATTRIBUTES = {
    "supported_features": ALL_FEATURES,
    "hvac_modes": ["off", "heat", "cool", "heat_cool", "auto"],
    "preset_modes": ["comfort", "eco"],
    "fan_modes": ["auto", "low"],
    "swing_modes": ["off", "on"],
    "swing_horizontal_modes": ["off", "on"],
    "min_temp": 7.0,
    "max_temp": 30.0,
    "target_temp_step": 0.5,
    "min_humidity": 30,
    "max_humidity": 70,
    "temperature": 15.0,
    "preset_mode": "eco",
}


def custom(**settings) -> ClimateProfile:
    """Build an individual profile."""
    return ClimateProfile("custom", "", {"type": "custom", **settings})


class Harness:
    """A controller with recorded climate services and controllable Area states."""

    def __init__(self, hass: HomeAssistant, profiles: dict, state="heat", **attributes):
        """Register recording services and build the controller."""
        self.hass = hass
        self.states = [AreaStates.OCCUPIED]
        self.calls: list[tuple[str, dict]] = []
        self.traces: list[dict] = []
        self.fail: set[str] = set()
        self.gate: asyncio.Event | None = None
        # Attributes the device changes by itself when its operating mode changes.
        self.on_mode_change: dict | None = None
        self.set_device(state, **attributes)

        async def _service(call: ServiceCall) -> None:
            data = dict(call.data)
            assert data.pop(ATTR_ENTITY_ID) == CLIMATE
            if self.gate is not None:
                gate, self.gate = self.gate, None
                await gate.wait()
            if call.service in self.fail:
                raise ValueError("boom")
            self.calls.append((call.service, data))
            if call.service == "set_hvac_mode" and self.on_mode_change:
                self.set_device(data["hvac_mode"], **self.on_mode_change)

        for service in (
            "set_preset_mode",
            "set_hvac_mode",
            "set_temperature",
            "set_fan_mode",
            "set_humidity",
            "set_swing_mode",
            "set_swing_horizontal_mode",
            "turn_off",
        ):
            hass.services.async_register(CLIMATE_DOMAIN, service, _service)

        control = object.__new__(ClimateControlSwitch)
        control.hass = hass
        control.entity_id = "switch.climate_control"
        control.climate_entity_id = CLIMATE
        control.logger = SimpleNamespace(
            debug=lambda *a: None, error=lambda *a: None, warning=lambda *a: None
        )
        control.area = SimpleNamespace(
            id="a",
            name="A",
            states=self.states,
            has_state=lambda item: item in self.states,
            trace_decision=lambda **kwargs: self.traces.append(kwargs),
        )
        control._attr_is_on = True
        control.preset_map = {}
        stored = {}
        for item in AreaStates.CLEAR, AreaStates.SLEEP, AreaStates.EXTENDED, "occupied":
            profile = profiles.get(item, ClimateProfile("none"))
            control.preset_map[item] = profile.preset
            stored[item] = (
                {"type": "keep"} if profile.control_type == "keep" else profile.settings
            )
        control.profile_config = stored
        control.occupancy_threshold_minutes = 0
        control._occupied_since = None
        control._occupancy_threshold_callback = None
        control._command_lock = asyncio.Lock()
        self.control = control

    def set_device(self, state="heat", **attributes) -> None:
        """Set device."""
        self.hass.states.async_set(CLIMATE, state, {**ATTRIBUTES, **attributes})

    async def event(self, *states) -> None:
        """Event."""
        if states:
            self.states[:] = states
        await self.control.area_state_changed("a", ([], []))

    def services(self) -> list[str]:
        """Services."""
        return [service for service, _data in self.calls]


# --- Pure decision and model -------------------------------------------------------


@pytest.mark.parametrize(
    ("states", "stored", "expected"),
    [
        # clear ends the selection, with and without a profile
        (["clear", "sleep"], {"clear": "a", "sleep": "b"}, ("selected", "clear")),
        (["clear", "sleep"], {"sleep": "b"}, ("not_configured", "clear")),
        # priority sleep, extended, occupied
        (
            ["occupied", "extended", "sleep"],
            {"sleep": "a", "extended": "b", "occupied": "c"},
            ("selected", "sleep"),
        ),
        # an empty legacy preset falls back, "keep" does not
        (["occupied", "sleep"], {"occupied": "c"}, ("selected", "occupied")),
        (["occupied", "sleep"], {"sleep": "keep", "occupied": "c"}, ("keep", "sleep")),
        (["occupied"], {}, ("not_configured", None)),
        # no primary presence: no new command
        (["sleep"], {"sleep": "a"}, ("presence_unknown", None)),
    ],
)
def test_decision(states, stored, expected) -> None:
    """Decision."""
    profiles = {
        state: build_profile(
            None if value == "keep" else value,
            {"type": "keep"} if value == "keep" else None,
        )
        for state in ("clear", "sleep", "extended", "occupied")
        for value in [stored.get(state)]
    }
    decision = decide(profiles, lambda state: state in states, lambda: True)
    assert (decision.reason, decision.state) == expected


def test_occupancy_delay_applies_to_occupied_only() -> None:
    """Occupancy delay applies to occupied only."""
    profiles = {
        state: build_profile("x", None)
        for state in ("clear", "sleep", "extended", "occupied")
    }
    pending = decide(profiles, lambda s: s == "occupied", lambda: False)
    asleep = decide(profiles, lambda s: s in ("occupied", "sleep"), lambda: False)
    assert (pending.reason, pending.profile) == ("occupancy_pending", None)
    assert asleep.state == "sleep"


def test_wanted_settings_follow_the_mode() -> None:
    """Wanted settings follow the mode."""
    both = {"temperature": 21, "target_temp_low": 19, "target_temp_high": 23}
    assert wanted_settings(
        custom(hvac_mode="off", fan_mode="low", **both), CELSIUS
    ) == {"hvac_mode": "off"}
    assert (
        wanted_settings(custom(hvac_mode="heat", **both), CELSIUS)["temperature"] == 21
    )
    assert wanted_settings(custom(hvac_mode="heat_cool", **both), CELSIUS) == {
        "hvac_mode": "heat_cool",
        "target_temp_range": (19.0, 23.0),
    }
    assert wanted_settings(custom(), CELSIUS) == {}
    # individual values without type "custom" are inactive, the preset decides
    assert build_profile("eco", {"temperature": 21}).control_type == "preset"


def test_temperatures_are_converted_once() -> None:
    """Temperatures are converted once."""
    profile = custom(temperature=20.0, temperature_unit=CELSIUS)
    assert wanted_settings(profile, "°F") == {"temperature": 68.0}
    assert wanted_settings(profile, CELSIUS) == {"temperature": 20.0}


@pytest.mark.parametrize(
    ("settings", "error"),
    [
        ({"temperature": 21.5}, None),
        ({"temperature": 40}, "climate_profile_out_of_range"),
        ({"temperature": 21.3}, "climate_profile_step"),
        (
            {"temperature": 70, "temperature_unit": CELSIUS},
            "climate_profile_out_of_range",
        ),
        ({"target_temp_low": 21}, "climate_profile_range_incomplete"),
        (
            {"target_temp_low": 23, "target_temp_high": 21},
            "climate_profile_range_order",
        ),
        (
            {"temperature": 21, "target_temp_low": 19, "target_temp_high": 23},
            "climate_profile_temperature_conflict",
        ),
        ({"hvac_mode": "dry"}, "climate_profile_unsupported"),
        ({"fan_mode": "turbo"}, "climate_profile_unsupported"),
        ({"humidity": 90}, "climate_profile_out_of_range"),
        # inactive values never block
        ({"hvac_mode": "off", "temperature": 99, "fan_mode": "turbo"}, None),
    ],
)
async def test_profile_save_validation(hass, settings, error) -> None:
    """Profile save validation."""
    hass.states.async_set(CLIMATE, "heat", ATTRIBUTES)
    stored = {"type": "custom", **settings}
    assert profile_save_error(stored, hass.states.get(CLIMATE), CELSIUS) == error


# --- Execution ---------------------------------------------------------------------


async def test_individual_settings_use_native_services_in_order(hass) -> None:
    """Individual settings use native services in order."""
    profile = custom(
        hvac_mode="cool",
        temperature=24,
        fan_mode="low",
        humidity=50,
        swing_mode="on",
        swing_horizontal_mode="on",
    )
    harness = Harness(hass, {"occupied": profile}, state="heat")
    await harness.event("occupied")
    assert harness.calls == [
        ("set_hvac_mode", {"hvac_mode": "cool"}),
        ("set_temperature", {"temperature": 24.0}),
        ("set_fan_mode", {"fan_mode": "low"}),
        ("set_humidity", {"humidity": 50}),
        ("set_swing_mode", {"swing_mode": "on"}),
        ("set_swing_horizontal_mode", {"swing_horizontal_mode": "on"}),
    ]
    assert harness.control.last_result["outcome"] == "executed"


async def test_range_and_us_units_without_presets(hass) -> None:
    """Range and us units without presets."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    profile = custom(target_temp_low=20, target_temp_high=24, temperature_unit=CELSIUS)
    harness = Harness(
        hass,
        {"occupied": profile},
        state="heat_cool",
        supported_features=int(ClimateEntityFeature.TARGET_TEMPERATURE_RANGE),
        preset_modes=None,
        min_temp=45,
        max_temp=86,
    )
    await harness.event("occupied")
    assert harness.calls == [
        ("set_temperature", {"target_temp_low": 68.0, "target_temp_high": 75.2})
    ]


@pytest.mark.parametrize(
    ("modes", "expected"),
    [
        (["off", "heat"], [("set_hvac_mode", {"hvac_mode": "off"})]),
        (["heat"], [("turn_off", {})]),
    ],
)
async def test_switching_off_sends_one_command(hass, modes, expected) -> None:
    """Switching off sends one command."""
    profile = custom(hvac_mode="off", temperature=21, fan_mode="low")
    harness = Harness(hass, {"clear": profile}, hvac_modes=modes)
    await harness.event("clear")
    assert harness.calls == expected


async def test_only_needed_commands_and_empty_profiles_send_nothing(hass) -> None:
    """Only needed commands and empty profiles send nothing."""
    harness = Harness(
        hass,
        {"clear": custom(), "occupied": custom(hvac_mode="heat", temperature=15)},
        fan_mode="low",
    )
    await harness.event("occupied")
    await harness.event("clear")
    assert harness.calls == []


async def test_unchanged_action_is_not_repeated_and_manual_changes_stay(hass) -> None:
    """Unchanged action is not repeated and manual changes stay."""
    harness = Harness(
        hass,
        {
            "occupied": custom(temperature=21),
            "extended": custom(temperature=21.0),
            "sleep": custom(temperature=17),
        },
    )
    await harness.event("occupied")
    harness.set_device(temperature=25.0)  # manual change
    await harness.event("occupied", "dark")  # irrelevant secondary state
    await harness.event("occupied", "extended")  # same action, other state name
    assert harness.calls == [("set_temperature", {"temperature": 21.0})]

    await harness.event("occupied", "sleep")  # a real profile change
    assert harness.calls[-1] == ("set_temperature", {"temperature": 17.0})


async def test_keep_ends_the_selection_and_counts_as_a_profile_change(hass) -> None:
    """Keep ends the selection and counts as a profile change."""
    harness = Harness(
        hass,
        {
            "sleep": ClimateProfile("keep"),
            "occupied": ClimateProfile("preset", "comfort"),
        },
    )
    await harness.event("occupied")
    await harness.event("occupied", "sleep")
    await harness.event("occupied")
    assert harness.services() == ["set_preset_mode", "set_preset_mode"]


async def test_vacancy_without_profile_and_reenabling_apply_again(hass) -> None:
    """Vacancy without profile and reenabling apply again."""
    harness = Harness(hass, {"occupied": ClimateProfile("preset", "comfort")})
    await harness.event("occupied")
    await harness.event("clear")
    await harness.event("occupied")
    assert len(harness.calls) == 2

    harness.control.schedule_update_ha_state = lambda *args: None
    await harness.control.async_turn_off()
    await harness.control.async_turn_on()
    await harness.event("occupied")
    assert len(harness.calls) == 3


async def test_unavailable_entity_sends_nothing_until_a_later_event(hass) -> None:
    """Unavailable entity sends nothing until a later event."""
    harness = Harness(hass, {"occupied": ClimateProfile("preset", "comfort")})
    hass.states.async_set(CLIMATE, "unavailable")
    await harness.event("occupied")
    assert harness.calls == []
    assert harness.control.last_result["reason"] == "entity_unavailable"
    harness.set_device()
    assert harness.calls == []  # no listener and no retry
    await harness.event("occupied")
    assert harness.services() == ["set_preset_mode"]


@pytest.mark.parametrize(
    "profile",
    [
        ClimateProfile("preset", "gone"),
        custom(temperature=21, fan_mode="turbo"),
    ],
)
async def test_unsupported_action_is_not_started(hass, profile) -> None:
    """Unsupported action is not started."""
    harness = Harness(hass, {"occupied": profile})
    await harness.event("occupied")
    await harness.event("occupied", "dark")
    assert harness.calls == []
    assert harness.control.last_result["reason"] == "unsupported_setting"
    failed = [t for t in harness.traces if t["outcome"] == "failed"]
    assert len(failed) == 1


async def test_failing_command_stops_the_sequence_without_retry(hass) -> None:
    """Failing command stops the sequence without retry."""
    harness = Harness(
        hass, {"occupied": custom(hvac_mode="cool", temperature=24, fan_mode="low")}
    )
    harness.fail = {"set_temperature"}
    await harness.event("occupied")
    await harness.event("occupied", "dark")
    assert harness.services() == ["set_hvac_mode"]
    assert harness.control.last_result == {
        "state": "occupied",
        "outcome": "partial",
        "reason": "service_failed",
        "executed": ["hvac_mode"],
        "failed": "temperature",
    }


async def test_temperature_is_checked_again_after_a_mode_change(hass) -> None:
    """A mode that turns out to offer no single target stops before the temperature."""
    harness = Harness(
        hass,
        {"occupied": custom(hvac_mode="heat", temperature=21, fan_mode="low")},
        state="off",
        supported_features=int(
            ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
            | ClimateEntityFeature.FAN_MODE
        ),
    )
    await harness.event("occupied")
    assert harness.services() == ["set_hvac_mode"]
    assert harness.control.last_result["outcome"] == "partial"
    assert harness.control.last_result["failed"] == "temperature"


async def test_mode_change_sends_values_the_device_already_reported(hass) -> None:
    """Cool at 22, profile heat at 22, the device falls to 19 on the mode change.

    The comparison with the values before the change must not skip any setting.
    """
    harness = Harness(
        hass,
        {
            "occupied": custom(
                hvac_mode="heat",
                temperature=22,
                fan_mode="low",
                humidity=50,
                swing_mode="on",
                swing_horizontal_mode="on",
            )
        },
        state="cool",
        temperature=22.0,
        fan_mode="low",
        humidity=50,
        swing_mode="on",
        swing_horizontal_mode="on",
    )
    harness.on_mode_change = {
        "temperature": 19.0,
        "fan_mode": "auto",
        "humidity": 40,
        "swing_mode": "off",
        "swing_horizontal_mode": "off",
    }
    await harness.event("occupied")
    assert harness.calls == [
        ("set_hvac_mode", {"hvac_mode": "heat"}),
        ("set_temperature", {"temperature": 22.0}),
        ("set_fan_mode", {"fan_mode": "low"}),
        ("set_humidity", {"humidity": 50}),
        ("set_swing_mode", {"swing_mode": "on"}),
        ("set_swing_horizontal_mode", {"swing_horizontal_mode": "on"}),
    ]


async def test_mode_change_sends_a_range_the_device_already_reported(hass) -> None:
    """Both limits are sent again; settings the profile does not name stay untouched."""
    harness = Harness(
        hass,
        {
            "occupied": custom(
                hvac_mode="heat_cool", target_temp_low=19, target_temp_high=23
            )
        },
        state="cool",
        target_temp_low=19.0,
        target_temp_high=23.0,
    )
    harness.on_mode_change = {"target_temp_low": 17.0, "target_temp_high": 26.0}
    await harness.event("occupied")
    assert harness.calls == [
        ("set_hvac_mode", {"hvac_mode": "heat_cool"}),
        ("set_temperature", {"target_temp_low": 19.0, "target_temp_high": 23.0}),
    ]


async def _start_blocked(harness: Harness) -> tuple[asyncio.Task, asyncio.Event]:
    gate = harness.gate = asyncio.Event()
    task = harness.hass.async_create_task(harness.event("occupied"))
    for _ in range(5):
        await asyncio.sleep(0)
    return task, gate


async def test_newer_profile_stops_the_older_sequence(hass) -> None:
    """Newer profile stops the older sequence."""
    harness = Harness(
        hass,
        {
            "occupied": custom(hvac_mode="cool", temperature=24, fan_mode="low"),
            "clear": custom(hvac_mode="off"),
        },
    )
    first, gate = await _start_blocked(harness)
    second = hass.async_create_task(harness.event("clear"))
    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(first, second)
    assert harness.calls == [
        ("set_hvac_mode", {"hvac_mode": "cool"}),
        ("set_hvac_mode", {"hvac_mode": "off"}),
    ]


async def test_overtaking_profile_does_not_trust_unpublished_device_state(hass) -> None:
    """Heat is on its way but not yet reported: the newer "off" must still be sent."""
    harness = Harness(
        hass,
        {
            "occupied": custom(hvac_mode="heat", temperature=21),
            "clear": custom(hvac_mode="off"),
        },
        state="off",
    )
    first, gate = await _start_blocked(harness)
    second = hass.async_create_task(harness.event("clear"))
    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(first, second)
    assert harness.calls == [
        ("set_hvac_mode", {"hvac_mode": "heat"}),
        ("set_hvac_mode", {"hvac_mode": "off"}),
    ]


async def test_return_to_the_first_profile_restarts_it_once(hass) -> None:
    """A, B, A during one call: the old sequence stops, only the newest one sends."""
    harness = Harness(
        hass,
        {
            "occupied": custom(hvac_mode="heat", temperature=21, fan_mode="low"),
            "clear": custom(hvac_mode="off"),
        },
        state="off",
    )
    first, gate = await _start_blocked(harness)
    second = hass.async_create_task(harness.event("clear"))
    await asyncio.sleep(0)
    third = hass.async_create_task(harness.event("occupied"))
    await asyncio.sleep(0)
    gate.set()
    await asyncio.gather(first, second, third)
    assert harness.calls == [
        ("set_hvac_mode", {"hvac_mode": "heat"}),
        ("set_hvac_mode", {"hvac_mode": "heat"}),
        ("set_temperature", {"temperature": 21.0}),
        ("set_fan_mode", {"fan_mode": "low"}),
    ]
    assert harness.control.last_result["outcome"] == "executed"

    await harness.event("occupied", "dark")  # unchanged profile: nothing more
    assert len(harness.calls) == 4


@pytest.mark.parametrize("stop", ["disable", "unload"])
async def test_disable_or_unload_stops_a_running_sequence(hass, stop) -> None:
    """Disable or unload stops a running sequence."""
    harness = Harness(hass, {"occupied": custom(hvac_mode="cool", temperature=24)})
    task, gate = await _start_blocked(harness)
    if stop == "disable":
        harness.control._attr_is_on = False
    else:
        harness.control._unloaded = True
    gate.set()
    await task
    assert harness.services() == ["set_hvac_mode"]
    assert harness.control.last_result["outcome"] == "partial"


async def test_diagnostics_use_the_execution_decision(hass) -> None:
    """An unconfigured sleep preset falls back in execution and in diagnostics alike."""
    harness = Harness(
        hass,
        {
            "occupied": ClimateProfile("preset", "comfort"),
            "extended": ClimateProfile("preset", "eco"),
        },
        preset_mode="comfort",
    )
    await harness.event("occupied", "sleep", "extended")
    decision = harness.control.runtime_decision()
    assert (decision.state, decision.profile.preset) == (AreaStates.EXTENDED, "eco")
    assert harness.calls == [("set_preset_mode", {"preset_mode": "eco"})]


# --- Against Home Assistant's own climate services ----------------------------------


class FullClimate(MockClimate):
    """A thermostat without presets, using the real climate entity services."""

    _attr_hvac_mode = HVACMode.OFF
    _attr_hvac_modes = [HVACMode.OFF, HVACMode.HEAT]
    _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_target_temperature = 15.0
    _attr_fan_modes = ["auto", "low"]
    _attr_fan_mode = "auto"
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.FAN_MODE
        | ClimateEntityFeature.TURN_OFF
    )

    @property
    def state(self):
        """State."""
        return self._attr_hvac_mode

    def set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Set hvac mode."""
        self._attr_hvac_mode = hvac_mode
        self.schedule_update_ha_state()

    def set_temperature(self, **kwargs) -> None:
        """Set temperature."""
        self._attr_target_temperature = kwargs["temperature"]
        self.schedule_update_ha_state()

    def set_fan_mode(self, fan_mode: str) -> None:
        """Set fan mode."""
        self._attr_fan_mode = fan_mode
        self.schedule_update_ha_state()


async def test_native_services_accept_an_individual_profile(
    hass: HomeAssistant, entities_binary_sensor_motion_one
) -> None:
    """Native services accept an individual profile."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data[CONF_ENABLED_FEATURES] = {
        "climate_control": {
            "entity_id": "climate.mock_climate",
            "climate_occupancy_threshold": 0,
            "profile_occupied": {
                "type": "custom",
                "hvac_mode": "heat",
                "temperature": 21.5,
                "temperature_unit": "°C",
                "fan_mode": "low",
            },
        }
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data)
    await setup_mock_entities(
        hass,
        CLIMATE_DOMAIN,
        {DEFAULT_MOCK_AREA: [FullClimate(name="mock_climate", unique_id="full")]},
    )
    await init_integration(hass, [entry])
    await hass.services.async_call(
        SWITCH_DOMAIN,
        "turn_on",
        {ATTR_ENTITY_ID: f"switch.adaptive_areas_climate_control_{DEFAULT_MOCK_AREA}"},
        blocking=True,
    )
    hass.states.async_set(entities_binary_sensor_motion_one[0].entity_id, "on")
    await hass.async_block_till_done()

    state = hass.states.get("climate.mock_climate")
    assert (
        state.state,
        state.attributes["temperature"],
        state.attributes["fan_mode"],
    ) == ("heat", 21.5, "low")
    await shutdown_integration(hass, [entry])


async def test_meta_area_applies_an_individual_profile(
    hass: HomeAssistant,
    all_areas_with_meta_config_entry,
    entities_binary_sensor_motion_all_areas_with_meta,
) -> None:
    """The Interior Meta Area applies its profile when a child Area is occupied."""
    interior = next(
        entry
        for entry in all_areas_with_meta_config_entry
        if entry.data["id"] == MockAreaIds.INTERIOR
    )
    data = dict(interior.data)
    data[CONF_ENABLED_FEATURES] = {
        **data[CONF_ENABLED_FEATURES],
        "climate_control": {
            "entity_id": "climate.mock_climate",
            "climate_occupancy_threshold": 0,
            "profile_occupied": {
                "type": "custom",
                "hvac_mode": "heat",
                "temperature": 21.5,
                "temperature_unit": "°C",
            },
        },
    }
    entries = [
        MockConfigEntry(domain=DOMAIN, data=data) if entry is interior else entry
        for entry in all_areas_with_meta_config_entry
    ]
    await setup_mock_entities(
        hass,
        CLIMATE_DOMAIN,
        {MockAreaIds.KITCHEN: [FullClimate(name="mock_climate", unique_id="meta")]},
    )
    areas = [area for area in MockAreaIds if MOCK_AREAS[area][CONF_TYPE] != "meta"]
    await init_integration(hass, entries, areas=areas)
    await hass.services.async_call(
        SWITCH_DOMAIN,
        "turn_on",
        {
            ATTR_ENTITY_ID: "switch.adaptive_areas_climate_control_"
            f"{MockAreaIds.INTERIOR.value}"
        },
        blocking=True,
    )
    assert hass.states.get("climate.mock_climate").state == "off"
    service_calls = async_capture_events(hass, EVENT_CALL_SERVICE)

    def _climate_calls() -> list[tuple[str, str]]:
        return [
            (event.data["service"], event.data["service_data"][ATTR_ENTITY_ID])
            for event in service_calls
            if event.data["domain"] == CLIMATE_DOMAIN
        ]

    motion = entities_binary_sensor_motion_all_areas_with_meta[MockAreaIds.KITCHEN][0]
    hass.states.async_set(motion.entity_id, "on")
    await hass.async_block_till_done()

    state = hass.states.get("climate.mock_climate")
    assert (state.state, state.attributes["temperature"]) == ("heat", 21.5)
    expected = [
        ("set_hvac_mode", "climate.mock_climate"),
        ("set_temperature", "climate.mock_climate"),
    ]
    assert _climate_calls() == expected
    # Another state report of the Meta Area with the same effective profile.
    async_dispatcher_send(
        hass,
        AdaptiveAreasEvents.AREA_STATE_CHANGED,
        MockAreaIds.INTERIOR.value,
        ([], []),
    )
    await hass.async_block_till_done()
    assert _climate_calls() == expected
    # The same thermostat in a second Area is reported, never changed or blocked.
    meta = next(
        area for area in iter_runtime_areas(hass) if area.id == MockAreaIds.INTERIOR
    )
    assert build_climate_runtime_status(hass, meta)["shared_with"] == []
    kitchen = next(
        area for area in iter_runtime_areas(hass) if area.id == MockAreaIds.KITCHEN
    )
    kitchen.config[CONF_ENABLED_FEATURES]["climate_control"] = {
        "entity_id": "climate.mock_climate"
    }
    assert build_climate_runtime_status(hass, meta)["shared_with"] == [kitchen.name]
    await shutdown_integration(hass, entries)
