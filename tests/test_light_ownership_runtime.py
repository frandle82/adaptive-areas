"""Runtime behaviour of shared lamps (first come, first served, 2026-12-05).

A lamp shared between light groups stays on while another group still needs it, and a call
of another Area is no manual intervention. Priority itself: test_light_priority.py. Real Home Assistant, config entries and
service events; no sleeps.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

import pytest
from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, EVENT_CALL_SERVICE, STATE_OFF, STATE_ON
from homeassistant.core import Context, Event, HomeAssistant, callback
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_LIGHT,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_GLOBAL_LIGHT_SENSOR,
    CONF_GLOBAL_OPTIONS,
    CONF_INCLUDE_ENTITIES,
    CONF_OVERHEAD_LIGHTS,
    CONF_OVERHEAD_LIGHTS_ACT_ON,
    CONF_OVERHEAD_LIGHTS_BLOCKING_STATES,
    CONF_OVERHEAD_LIGHTS_STATES,
    CONF_SECONDARY_STATES,
    CONF_SLEEP_ENTITY,
    CONF_SLEEP_LIGHTS,
    LIGHT_GROUP_ACTIVATION,
    LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE,
    AreaStates,
)
from tests.const import MockAreaIds
from homeassistant.config_entries import ConfigEntry
from custom_components.adaptive_areas.area_config import async_delete_area
from custom_components.adaptive_areas.const import CONF_AREAS
from tests.helpers import (
    area_config,
    global_config_entry,
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockLight
from tests import test_light_coordination_regression as regression
from tests.test_light import setup_entities_light_one  # noqa: F401
from tests.test_light_coordination_regression import (  # noqa: F401
    LUX,
    probe_devices,
)

# Motion sensors of the two Areas (probe entities of the shared test harness).
MOTION = {
    "a": "binary_sensor.probe_motion_kitchen",
    "b": "binary_sensor.probe_motion_living",
}


async def _enable(hass: HomeAssistant, area_id: str) -> None:
    switch = f"switch.adaptive_areas_light_groups_{area_id}_light_control"
    hass.states.async_set(switch, STATE_ON)
    await hass.services.async_call(
        "switch", "turn_on", {ATTR_ENTITY_ID: switch}, blocking=True
    )
    await hass.async_block_till_done()


pytestmark = pytest.mark.usefixtures("probe_devices", "lamps")

LIGHT = "light.mock_light_1"  # kitchen, the shared lamp in the invalid configuration
LIGHT_B = "light.mock_light_2"  # living room
POLICY_LAMP = "light.policy_lamp"  # kitchen, in no automatic light group
KITCHEN_ALL = "light.adaptive_areas_light_groups_kitchen_all_lights"
LIVING_ALL = "light.adaptive_areas_light_groups_living_room_all_lights"
LIVING_OVERHEAD = "light.adaptive_areas_light_groups_living_room_overhead_lights"

AREA = {"a": MockAreaIds.KITCHEN, "b": MockAreaIds.LIVING_ROOM}
EVENTS: list[dict] = []
Step = Callable[[HomeAssistant], Awaitable[None]]


@pytest.fixture(name="lamps")
async def setup_lamps(hass: HomeAssistant, probe_devices) -> None:  # noqa: F811
    """Policy-only lamp in the kitchen and a second living-room lamp (mock_light_1 is kitchen)."""
    await setup_mock_entities(
        hass,
        LIGHT_DOMAIN,
        {
            MockAreaIds.KITCHEN: [
                MockLight(
                    name="policy_lamp", state="off", unique_id="unique_policy_lamp"
                )
            ],
            MockAreaIds.LIVING_ROOM: [
                MockLight(name="mock_light_2", state="off", unique_id="unique_light_2")
            ],
        },
    )


@callback
def _record(event: Event) -> None:
    data = event.data
    if data.get("domain") != "light":
        return
    raw = data.get("service_data", {}).get(ATTR_ENTITY_ID)
    targets = [raw] if isinstance(raw, str) else list(raw or [])
    EVENTS.append(
        {
            "service": data.get("service"),
            "targets": targets,
            "user": bool(event.context and event.context.user_id),
        }
    )


def _area_data(key: str, lights: list[str], overhead: list[str]) -> dict:
    data = get_basic_config_entry_data(AREA[key])
    data[CONF_INCLUDE_ENTITIES] = [MOTION[key], *lights]
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_LIGHT: {"turn_on_below": 90.0, "turn_off_above": 110.0},
        CONF_FEATURE_LIGHT_GROUPS: {
            CONF_OVERHEAD_LIGHTS: overhead,
            CONF_OVERHEAD_LIGHTS_ACT_ON: [LIGHT_GROUP_ACT_ON_OCCUPANCY_CHANGE],
            CONF_OVERHEAD_LIGHTS_STATES: [AreaStates.OCCUPIED],
        },
    }
    return data


def _area_entry(key: str, lights: list[str], overhead: list[str]) -> MockConfigEntry:
    return global_config_entry(
        _area_data(key, lights, overhead),
        global_options={CONF_GLOBAL_LIGHT_SENSOR: LUX},
    )


async def _motion(hass: HomeAssistant, key: str, state: str) -> None:
    hass.states.async_set(MOTION[key], state, {"device_class": "motion"})
    await hass.async_block_till_done()


def _occupy(key: str) -> Step:
    async def step(hass: HomeAssistant) -> None:
        await _motion(hass, key, STATE_ON)

    return step


def _free(key: str) -> Step:
    async def step(hass: HomeAssistant) -> None:
        await _motion(hass, key, STATE_OFF)

    return step


async def _dark(hass: HomeAssistant) -> None:
    hass.states.async_set(LUX, "50", {"unit_of_measurement": "lx"})
    await hass.async_block_till_done()


def merged_entry(entries: dict[str, MockConfigEntry]) -> MockConfigEntry:
    """Return the one GlobalEntry that holds the Areas of the given entries.

    The Area configuration dicts are shared, so a test may change them before the run.
    """
    configs = [area_config(entry) for entry in entries.values()]
    global_options: dict = {}
    for entry in entries.values():
        global_options.update(entry.options.get(CONF_GLOBAL_OPTIONS, {}))
    merged = global_config_entry(*configs, global_options=global_options)
    # One GlobalEntry runs every Area: a per-Area entry id stands for that entry, so a
    # reload, unload or setup of "an Area" acts on the entry that holds it.
    for entry in entries.values():
        object.__setattr__(entry, "entry_id", merged.entry_id)
    return merged


def _global_of(hass: HomeAssistant, entries: dict[str, MockConfigEntry]) -> ConfigEntry:
    """Return the GlobalEntry that holds the Areas of ``entries``."""
    entry = hass.config_entries.async_get_entry(next(iter(entries.values())).entry_id)
    assert entry is not None
    return entry


async def unload_all(hass: HomeAssistant, entries: dict[str, MockConfigEntry]) -> None:
    """Unload the GlobalEntry once, which unloads every Area."""
    assert await hass.config_entries.async_unload(_global_of(hass, entries).entry_id)
    await hass.async_block_till_done()


async def setup_all(
    hass: HomeAssistant,
    entries: dict[str, MockConfigEntry],
    *,
    order: tuple[str, ...] = ("a", "b"),
    only: tuple[str, ...] = ("a", "b"),
) -> None:
    """Set the unloaded GlobalEntry up again with the given Areas in the given order."""
    entry = _global_of(hass, entries)
    areas = entry.options[CONF_AREAS]
    wanted = {
        AREA[key].value: areas[AREA[key].value]
        for key in order
        if key in only and AREA[key].value in areas
    }
    hass.config_entries.async_update_entry(
        entry, options={**entry.options, CONF_AREAS: wanted}
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def drop_area(hass: HomeAssistant, key: str) -> None:
    """Delete one Area from the GlobalEntry; the other Areas keep running."""
    assert await async_delete_area(hass, AREA[key].value) == {}
    await hass.async_block_till_done()


async def _run(
    hass: HomeAssistant,
    entries: dict[str, MockConfigEntry],
    steps: list[Step],
) -> list[list[dict]]:
    """Set up both Areas, run the steps, return the light events of each step."""
    EVENTS.clear()
    for key in ("a", "b"):
        hass.states.async_set(MOTION[key], STATE_OFF, {"device_class": "motion"})
    unsubscribe = hass.bus.async_listen(EVENT_CALL_SERVICE, _record)
    entry = merged_entry(entries)
    await init_integration(hass, [entry], areas=list(AREA.values()))
    await _enable(hass, AREA["a"].value)
    await _enable(hass, AREA["b"].value)
    per_step: list[list[dict]] = []
    try:
        for step in steps:
            start = len(EVENTS)
            await step(hass)
            await hass.async_block_till_done()
            per_step.append(list(EVENTS[start:]))
    finally:
        unsubscribe()
        await shutdown_integration(hass, [entry])
    return per_step


def _automatic(events: list[dict]) -> list[dict]:
    return [e for e in events if not e["user"]]


PHYSICAL = {LIGHT, LIGHT_B, POLICY_LAMP}
OVERHEAD = "light.adaptive_areas_light_groups_kitchen_overhead_lights"
ACCENT = "light.adaptive_areas_light_groups_kitchen_accent_lights"


def _lamp_calls_on(events: list[dict], target: str) -> list[dict]:
    """Automatic turn_on calls whose target is this entity (a lamp or a group)."""
    return [
        e
        for e in _automatic(events)
        if e["service"] == "turn_on" and target in e["targets"]
    ]


def _targets(events: list[dict]) -> set[str]:
    """Physical lights targeted by automatic calls (group entity ids are not lights)."""
    return {t for e in _automatic(events) for t in e["targets"] if t in PHYSICAL}


def _no_automatic_call_to(per_step: list[list[dict]], light: str) -> None:
    assert [
        e for step in per_step for e in _automatic(step) if light in e["targets"]
    ] == []


def _valid(lights_a=(LIGHT,), lights_b=(LIGHT_B,)) -> dict[str, MockConfigEntry]:
    return {
        "a": _area_entry("a", list(lights_a), [lights_a[0]]),
        "b": _area_entry("b", list(lights_b), [lights_b[0]]),
    }


def _shared() -> dict[str, MockConfigEntry]:
    """Build the stored invalid configuration: mock_light_1 is a member of both Areas."""
    return {
        "a": _area_entry("a", [LIGHT], [LIGHT]),
        "b": _area_entry("b", [LIGHT], [LIGHT]),
    }


async def test_distinct_lamps_are_controlled_independently(hass: HomeAssistant) -> None:
    """Valid: two Areas with distinct lamps. Each Area's calls reach only its own lamp."""
    per = await _run(
        hass,
        _valid(),
        [_dark, _occupy("a"), _occupy("b"), _free("b")],
    )
    # The kitchen policy-only lamp is in the kitchen Area too; it is not asserted here.
    assert LIGHT in _targets(per[1]) and LIGHT_B not in _targets(per[1])
    assert LIGHT_B in _targets(per[2]) and LIGHT not in _targets(per[2])
    assert LIGHT_B in _targets(per[3]) and LIGHT not in _targets(per[3])


SLEEP = "binary_sensor.probe_sleep"
BOTH = pytest.mark.parametrize(
    ("first", "second"), [("a", "b"), ("b", "a")], ids=["a_first", "b_first"]
)


def _shared() -> dict[str, MockConfigEntry]:
    """mock_light_1 is a member of the overhead group of both Areas."""
    return {
        "a": _area_entry("a", [LIGHT], [LIGHT]),
        "b": _area_entry("b", [LIGHT], [LIGHT]),
    }


def _groups(entry: MockConfigEntry) -> dict:
    return area_config(entry)[CONF_ENABLED_FEATURES][CONF_FEATURE_LIGHT_GROUPS]


def _override(hass: HomeAssistant, key: str, group: str = "overhead_lights") -> bool:
    entity_id = f"light.adaptive_areas_light_groups_{AREA[key].value}_{group}"
    return hass.states.get(entity_id).attributes["manual_override"]


def _expect(lamp: str, **overrides: bool) -> Step:
    """Assert the shared lamp state and the manual override of the named Areas."""

    async def step(hass: HomeAssistant) -> None:
        assert hass.states.get(LIGHT).state == lamp
        for key, expected in overrides.items():
            assert _override(hass, key) is expected, key

    return step


async def _bright(hass: HomeAssistant) -> None:
    hass.states.async_set(LUX, "500", {"unit_of_measurement": "lx"})
    await hass.async_block_till_done()


async def _sleep_on(hass: HomeAssistant) -> None:
    hass.states.async_set(SLEEP, STATE_ON)
    await hass.async_block_till_done()


async def test_distinct_lamps_use_the_normal_group_call(hass: HomeAssistant) -> None:
    """Without sharing an OFF still targets the group entity."""
    entries = {
        "a": _area_entry("a", [LIGHT], [LIGHT]),
        "b": _area_entry("b", [LIGHT_B], [LIGHT_B]),
    }
    per = await _run(hass, entries, [_dark, _occupy("a"), _occupy("b"), _free("b")])
    assert ["turn_off", [LIVING_ALL]] in [
        [e["service"], e["targets"]] for e in _automatic(per[3])
    ]


@BOTH
async def test_the_last_area_to_leave_switches_the_shared_lamp_off(
    hass: HomeAssistant, first, second
) -> None:
    """Whoever leaves first leaves the lamp on; no Area records a manual override."""
    per = await _run(
        hass,
        _shared(),
        [
            _dark,
            _occupy("a"),
            _occupy("b"),
            _free(first),
            _expect(STATE_ON, a=False, b=False),
            _free(second),
            _expect(STATE_OFF, a=False, b=False),
        ],
    )
    assert LIGHT not in _targets(per[3])
    assert [e["service"] for e in _automatic(per[5]) if LIGHT in e["targets"]]


async def test_only_the_needed_lamp_is_left_out(hass: HomeAssistant) -> None:
    """B leaves: its own lamp goes off, the shared one stays for A."""
    entries = {
        "a": _area_entry("a", [LIGHT], [LIGHT]),
        "b": _area_entry("b", [LIGHT, LIGHT_B], [LIGHT, LIGHT_B]),
    }

    async def _check(hass_: HomeAssistant) -> None:
        assert hass_.states.get(LIGHT).state == STATE_ON
        assert hass_.states.get(LIGHT_B).state == STATE_OFF

    per = await _run(
        hass, entries, [_dark, _occupy("a"), _occupy("b"), _free("b"), _check]
    )
    assert LIGHT_B in _targets(per[3]) and LIGHT not in _targets(per[3])
    assert LIVING_ALL not in {t for e in _automatic(per[3]) for t in e["targets"]}


async def test_disabled_automation_of_the_other_area_keeps_nothing(hass) -> None:
    """An Area whose light automation is off does not hold the lamp."""

    async def _disable_b(hass_: HomeAssistant) -> None:
        await hass_.services.async_call(
            "switch",
            "turn_off",
            {
                ATTR_ENTITY_ID: "switch.adaptive_areas_light_groups_"
                f"{AREA['b'].value}_light_control"
            },
            blocking=True,
        )

    await _run(
        hass,
        _shared(),
        [_dark, _occupy("a"), _occupy("b"), _disable_b, _free("a"), _expect(STATE_OFF)],
    )


async def test_a_blocking_state_leaves_the_lamp_for_the_other_area(hass) -> None:
    """A's sleep blocker does not darken the occupied Area B."""
    hass.states.async_set(SLEEP, STATE_OFF)
    entries = _shared()
    data = _area_data("a", [LIGHT, SLEEP], [LIGHT])
    data[CONF_SECONDARY_STATES] = {CONF_SLEEP_ENTITY: SLEEP}
    data[CONF_ENABLED_FEATURES][CONF_FEATURE_LIGHT_GROUPS][
        CONF_OVERHEAD_LIGHTS_BLOCKING_STATES
    ] = [AreaStates.SLEEP]
    entries["a"] = global_config_entry({**data, **entries["a"].options})
    per = await _run(
        hass,
        entries,
        [_dark, _occupy("a"), _occupy("b"), _sleep_on, _expect(STATE_ON, b=False)],
    )
    assert LIGHT not in _targets(per[3])


async def test_groups_of_one_area_follow_the_same_rule(hass: HomeAssistant) -> None:
    """Overhead is blocked by sleep, the sleep group wants the same lamp: it stays on."""
    hass.states.async_set(SLEEP, STATE_OFF)
    data = _area_data("a", [LIGHT, SLEEP], [LIGHT])
    data[CONF_SECONDARY_STATES] = {CONF_SLEEP_ENTITY: SLEEP}
    groups = data[CONF_ENABLED_FEATURES][CONF_FEATURE_LIGHT_GROUPS]
    groups[CONF_OVERHEAD_LIGHTS_BLOCKING_STATES] = [AreaStates.SLEEP]
    groups[CONF_SLEEP_LIGHTS] = [LIGHT]
    groups[LIGHT_GROUP_ACTIVATION[CONF_SLEEP_LIGHTS]] = AreaStates.SLEEP
    entries = {
        "a": global_config_entry(data, global_options={CONF_GLOBAL_LIGHT_SENSOR: LUX}),
        "b": _area_entry("b", [LIGHT_B], [LIGHT_B]),
    }
    await _run(
        hass, entries, [_dark, _occupy("a"), _sleep_on, _expect(STATE_ON, a=False)]
    )


async def test_a_user_switching_off_overrides_every_area(hass: HomeAssistant) -> None:
    """A manual action is manual for every Area that contains the lamp."""

    async def _user_off(hass_: HomeAssistant) -> None:
        await hass_.services.async_call(
            "light",
            "turn_off",
            {ATTR_ENTITY_ID: LIGHT},
            blocking=True,
            context=Context(user_id=regression.PROBE_USER[0]),
        )

    await _run(
        hass,
        _shared(),
        [
            _dark,
            _occupy("a"),
            _occupy("b"),
            _user_off,
            _expect(STATE_OFF, a=True, b=True),
        ],
    )


@pytest.mark.parametrize("order", ["ab", "ba"])
async def test_reload_keeps_the_lamp_for_the_occupied_area(hass, order) -> None:
    """Reload of both Areas, A occupied and B clear: the lamp ends up on."""
    entries = _shared()

    async def _reload(hass_: HomeAssistant) -> None:
        for key in order:
            await hass_.config_entries.async_reload(entries[key].entry_id)
            await hass_.async_block_till_done()
        await _enable(hass_, AREA["a"].value)
        await _enable(hass_, AREA["b"].value)

    await _run(hass, entries, [_dark, _occupy("a"), _reload, _expect(STATE_ON)])


async def test_removing_the_other_area_ends_its_claim(hass: HomeAssistant) -> None:
    """After Area B is unloaded, A switches the lamp off as usual."""
    entries = _shared()

    async def _unload_b(hass_: HomeAssistant) -> None:
        await drop_area(hass_, "b")

    await _run(
        hass,
        entries,
        [_dark, _occupy("a"), _occupy("b"), _unload_b, _free("a"), _expect(STATE_OFF)],
    )
