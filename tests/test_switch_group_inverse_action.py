"""The optional opposite action of switch groups.

``*_switches_inverse_action`` (default True) decides whether a group switches the opposite
way when its conditions end or the Area becomes clear. The main action, manual override and
the Switch group control switch are not touched by it.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID, SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_SWITCH_GROUPS,
    CONF_SECONDARY_STATES,
    CONF_SLEEP_ENTITY,
    CONF_SLEEP_SWITCHES,
    CONF_SLEEP_SWITCHES_ACTION,
    CONF_SLEEP_SWITCHES_INVERSE_ACTION,
    CONF_SLEEP_SWITCHES_STATES,
    CONF_TASK_SWITCHES_INVERSE_ACTION,
    DOMAIN,
    SWITCH_GROUP_ACTION_TURN_OFF,
    AreaStates,
)
from custom_components.adaptive_areas.area_config import validate_area_options
from custom_components.adaptive_areas.switch import AreaSwitchGroup
from tests.const import DEFAULT_MOCK_AREA
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    setup_mock_entities,
    shutdown_integration,
)
from tests.mocks import MockBinarySensor, MockSwitch
from tests.test_switch_group_configuration import (  # noqa: F401  (fixtures)
    CONTROL,
    FEATURE,
    FOREIGN,
    HOLD,
    OWN,
    _record_switch_calls,
    _automated,
    _entry_with_hold,
    _flow,
    _form_values,
    _global_entry,
    _group,
    _occupy_and_clear,
    _panel_save,
    _setup,
    _stored,
    entries_fixture,
    switches_fixture,
)


def _calls_for(calls: list[tuple[str, str]], group: str) -> list[str]:
    return [service for service, target in calls if target == group]


# Defaults and storage ------------------------------------------------------------------


def test_missing_value_is_true_and_false_is_kept() -> None:
    """The schema fills True for stored configurations; an explicit False is kept."""
    legacy, errors = validate_area_options(
        {"type": "interior"}, {"features": {FEATURE: {"task_switches": ["switch.a"]}}}
    )
    assert legacy is not None, errors
    group = legacy[CONF_ENABLED_FEATURES][FEATURE]
    assert group[CONF_SLEEP_SWITCHES_INVERSE_ACTION] is True
    assert group[CONF_TASK_SWITCHES_INVERSE_ACTION] is True

    explicit, errors = validate_area_options(
        {"type": "interior"},
        {"features": {FEATURE: {CONF_SLEEP_SWITCHES_INVERSE_ACTION: False}}},
    )
    assert explicit is not None, errors
    group = explicit[CONF_ENABLED_FEATURES][FEATURE]
    assert group[CONF_SLEEP_SWITCHES_INVERSE_ACTION] is False
    assert group[CONF_TASK_SWITCHES_INVERSE_ACTION] is True


async def test_group_without_the_option_keeps_the_opposite_action(
    hass, switches, entries
) -> None:
    """A stored configuration without the key behaves as before (legacy)."""
    await _setup(hass, entries, _entry_with_hold(_automated([FOREIGN])))
    group = _group(hass)
    assert group.attributes["inverse_action"] is True
    calls = await _occupy_and_clear(hass)
    assert _calls_for(calls, group.entity_id) == ["turn_on", "turn_off"]


# Opposite action off ---------------------------------------------------------------------


async def test_disabled_opposite_action_keeps_main_action_and_skips_clear(
    hass, switches, entries
) -> None:
    """Occupied still switches; the Area becoming clear leaves the members alone."""
    await _setup(
        hass,
        entries,
        _entry_with_hold(
            {**_automated([FOREIGN]), CONF_TASK_SWITCHES_INVERSE_ACTION: False}
        ),
    )
    group = _group(hass)
    assert group.attributes["inverse_action"] is False
    calls = await _occupy_and_clear(hass)
    assert _calls_for(calls, group.entity_id) == ["turn_on"]
    assert hass.states.get(FOREIGN).state == STATE_ON


async def test_disabled_opposite_action_of_a_turn_off_group(
    hass, switches, entries
) -> None:
    """A group set to turn off is not turned on when the Area becomes clear."""
    await _setup(
        hass,
        entries,
        _entry_with_hold(
            {
                **_automated([FOREIGN]),
                "task_switches_action": "turn_off",
                CONF_TASK_SWITCHES_INVERSE_ACTION: False,
            }
        ),
    )
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: FOREIGN}, blocking=True
    )
    group = _group(hass).entity_id
    calls = await _occupy_and_clear(hass)
    assert _calls_for(calls, group) == ["turn_off"]


async def test_groups_are_independent(hass, switches, entries) -> None:
    """Sleep keeps its opposite action while task opted out."""
    await _setup(
        hass,
        entries,
        _entry_with_hold(
            {
                **_automated([FOREIGN]),
                CONF_TASK_SWITCHES_INVERSE_ACTION: False,
                CONF_SLEEP_SWITCHES: [OWN],
                CONF_SLEEP_SWITCHES_STATES: ["occupied"],
            }
        ),
    )
    task = _group(hass, "task_switches").entity_id
    sleep = _group(hass, "sleep_switches").entity_id
    calls = await _occupy_and_clear(hass)
    assert _calls_for(calls, task) == ["turn_on"]
    assert _calls_for(calls, sleep) == ["turn_on", "turn_off"]


async def test_combined_group_follows_the_opt_out(hass, switches, entries) -> None:
    """The combined group never switches members off if a category group opted out."""
    await _setup(
        hass,
        entries,
        _entry_with_hold(
            {
                **_automated([FOREIGN]),
                CONF_TASK_SWITCHES_INVERSE_ACTION: False,
                CONF_SLEEP_SWITCHES: [OWN],
                CONF_SLEEP_SWITCHES_STATES: ["occupied"],
            }
        ),
    )
    combined = _group(hass, "switch_group")
    assert combined is not None
    assert combined.attributes["inverse_action"] is False
    calls = await _occupy_and_clear(hass)
    assert _calls_for(calls, combined.entity_id) == []
    assert hass.states.get(FOREIGN).state == STATE_ON


async def test_combined_group_still_switches_off_when_all_groups_opposite(
    hass, switches, entries
) -> None:
    """With the default everywhere, the combined group behaves as before."""
    await _setup(
        hass,
        entries,
        _entry_with_hold(
            {
                **_automated([FOREIGN]),
                CONF_SLEEP_SWITCHES: [OWN],
                CONF_SLEEP_SWITCHES_STATES: ["occupied"],
            }
        ),
    )
    combined = _group(hass, "switch_group")
    assert combined.attributes["inverse_action"] is True
    await _occupy_and_clear(hass)
    assert hass.states.get(FOREIGN).state == STATE_OFF
    assert hass.states.get(OWN).state == STATE_OFF


# Manual override and the control switch ---------------------------------------------------


async def test_control_switch_off_still_blocks_everything(
    hass, switches, entries
) -> None:
    """The option does not bypass the Switch group control switch."""
    await _setup(
        hass,
        entries,
        _entry_with_hold(
            {**_automated([FOREIGN]), CONF_TASK_SWITCHES_INVERSE_ACTION: False}
        ),
    )
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CONTROL}, blocking=True
    )
    calls = _record_switch_calls(hass)
    for service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
        await hass.services.async_call(
            SWITCH_DOMAIN,
            service,
            {ATTR_ENTITY_ID: HOLD},
            blocking=True,
        )
        await hass.async_block_till_done()
    assert [c for c in calls if c[1] != HOLD] == []
    assert hass.states.get(FOREIGN).state == STATE_OFF


async def test_manual_override_is_unchanged(hass, switches, entries) -> None:
    """A manual switch while occupied still pauses the automation until clear."""
    await _setup(
        hass,
        entries,
        _entry_with_hold(
            {**_automated([FOREIGN]), CONF_TASK_SWITCHES_INVERSE_ACTION: False}
        ),
    )
    group_id = _group(hass).entity_id
    group = next(
        e for e in hass.data[SWITCH_DOMAIN].entities if e.entity_id == group_id
    )
    hold = HOLD
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: CONTROL}, blocking=True
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: hold}, blocking=True
    )
    await hass.async_block_till_done()
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: group_id}, blocking=True
    )
    await hass.async_block_till_done()
    assert group.controlling is False
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: hold}, blocking=True
    )
    await hass.async_block_till_done()
    assert group.controlling is True


# Storage paths -------------------------------------------------------------------------


async def test_options_flow_stores_and_reopens_the_option(
    hass, switches, entries
) -> None:
    """The Options Flow stores False, shows it again and keeps it on a plain save."""
    entry = await _setup(hass, entries, _entry_with_hold(_automated([FOREIGN])))
    assert (await _form_values(hass, entry))[CONF_TASK_SWITCHES_INVERSE_ACTION] is True

    submitted = await _form_values(hass, entry)
    submitted[CONF_TASK_SWITCHES_INVERSE_ACTION] = False
    await _flow(hass, entry, ("feature_conf_switch_groups", submitted))
    assert _stored(entry)[CONF_TASK_SWITCHES_INVERSE_ACTION] is False
    assert _stored(entry)[CONF_SLEEP_SWITCHES_INVERSE_ACTION] is True

    assert (await _form_values(hass, entry))[CONF_TASK_SWITCHES_INVERSE_ACTION] is False
    await _flow(hass, entry)  # opening and saving something else
    assert _stored(entry)[CONF_TASK_SWITCHES_INVERSE_ACTION] is False
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert _stored(entry)[CONF_TASK_SWITCHES_INVERSE_ACTION] is False
    assert _group(hass).attributes["inverse_action"] is False


async def test_panel_stores_the_same_value_and_survives_disable_enable(
    hass, switches, entries, hass_ws_client
) -> None:
    """A panel save persists False; disabling and enabling the feature keeps it."""
    entry = await _setup(hass, entries, _global_entry())
    client = await hass_ws_client(hass)
    values = {
        **_automated([FOREIGN]),
        CONF_TASK_SWITCHES_INVERSE_ACTION: False,
    }
    await _panel_save(hass, client, {FEATURE: values})
    assert _stored(entry)[CONF_TASK_SWITCHES_INVERSE_ACTION] is False

    await _panel_save(hass, client, {})
    assert _stored(entry) is None
    await _panel_save(hass, client, {FEATURE: {}})
    assert _stored(entry)[CONF_TASK_SWITCHES_INVERSE_ACTION] is False
    assert _group(hass).attributes["inverse_action"] is False


async def test_panel_and_options_flow_store_the_same_option(
    hass, switches, entries, hass_ws_client
) -> None:
    """Both surfaces write the same value for the new key."""
    values = {"task_switches": [FOREIGN], CONF_TASK_SWITCHES_INVERSE_ACTION: False}
    legacy = await _setup(hass, entries, _entry_with_hold({}))
    await _flow(hass, legacy, ("feature_conf_switch_groups", values))
    from_flow = _stored(legacy)
    assert await hass.config_entries.async_unload(legacy.entry_id)
    assert await hass.config_entries.async_remove(legacy.entry_id)
    entries.remove(legacy)

    entry = await _setup(hass, entries, _global_entry())
    await _panel_save(hass, await hass_ws_client(hass), {FEATURE: values})
    assert _stored(entry) == from_flow


async def test_panel_reports_the_control_switch_state(
    hass, switches, entries, hass_ws_client
) -> None:
    """The configuration payload tells the editor whether group control is on."""
    entry = await _setup(hass, entries, _global_entry(_automated([FOREIGN])))
    client = await hass_ws_client(hass)

    async def control() -> dict[str, str]:
        await client.send_json_auto_id(
            {"type": "adaptive_areas/get_area_configuration"}
        )
        response = await client.receive_json()
        assert response["success"], response
        return response["result"]["switch_group_control"]

    kitchen = entry.options["areas"] and next(iter(entry.options["areas"]))
    assert (await control())[kitchen] == STATE_OFF
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: CONTROL}, blocking=True
    )
    assert (await control())[kitchen] == STATE_ON


# The state driven path (conditions end while occupied) -----------------------------------


@pytest.fixture(name="sleep_entry")
def sleep_entry_fixture(request: pytest.FixtureRequest) -> MockConfigEntry:
    """Sleep group with the parametrised opposite action setting."""
    data = get_basic_config_entry_data(DEFAULT_MOCK_AREA)
    data.update(
        {
            CONF_SECONDARY_STATES: {CONF_SLEEP_ENTITY: "binary_sensor.sleep_sensor"},
            CONF_ENABLED_FEATURES: {
                CONF_FEATURE_SWITCH_GROUPS: {
                    CONF_SLEEP_SWITCHES: ["switch.mock_tv"],
                    CONF_SLEEP_SWITCHES_STATES: [AreaStates.SLEEP],
                    CONF_SLEEP_SWITCHES_ACTION: SWITCH_GROUP_ACTION_TURN_OFF,
                    CONF_SLEEP_SWITCHES_INVERSE_ACTION: request.param,
                }
            },
        }
    )
    return MockConfigEntry(domain=DOMAIN, data=data)


async def _sleep_cycle(
    hass: HomeAssistant, entry: MockConfigEntry, motion: MockBinarySensor
) -> tuple[str, str]:
    """Return the group state while sleeping and after the sleep state ended."""
    await setup_mock_entities(
        hass,
        SWITCH_DOMAIN,
        {DEFAULT_MOCK_AREA: [MockSwitch(name="mock_tv", state="on", unique_id="s1")]},
    )
    await setup_mock_entities(
        hass,
        BINARY_SENSOR_DOMAIN,
        {
            DEFAULT_MOCK_AREA: [
                MockBinarySensor(name="sleep_sensor", state="off", unique_id="z1")
            ]
        },
    )
    await init_integration(hass, [entry])
    group = f"switch.adaptive_areas_switch_groups_{DEFAULT_MOCK_AREA}_sleep_switches"
    control = (
        f"switch.adaptive_areas_switch_groups_{DEFAULT_MOCK_AREA}_switch_group_control"
    )
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: control}, blocking=True
    )
    hass.states.async_set(motion.entity_id, STATE_ON)
    await hass.async_block_till_done()
    hass.states.async_set("binary_sensor.sleep_sensor", STATE_ON)
    await hass.async_block_till_done()
    await asyncio.sleep(1)
    during = hass.states.get(group).state
    hass.states.async_set("binary_sensor.sleep_sensor", STATE_OFF)
    await hass.async_block_till_done()
    await asyncio.sleep(1)
    after = hass.states.get(group).state
    await shutdown_integration(hass, [entry])
    return during, after


@pytest.mark.parametrize(
    ("sleep_entry", "expected"),
    [(True, STATE_ON), (False, STATE_OFF)],
    indirect=["sleep_entry"],
    ids=["opposite action on", "opposite action off"],
)
async def test_conditions_ending_while_occupied(
    hass: HomeAssistant,
    sleep_entry: MockConfigEntry,
    expected: str,
    entities_binary_sensor_motion_one: list[MockBinarySensor],
) -> None:
    """Leaving the selected state switches back only with the opposite action on."""
    during, after = await _sleep_cycle(
        hass, sleep_entry, entities_binary_sensor_motion_one[0]
    )
    assert during == STATE_OFF  # the main action ran in both cases
    assert after == expected


def test_normalisation_is_unchanged() -> None:
    """The act_on normalisation used by the groups is untouched."""
    assert AreaSwitchGroup._normalize_act_on(None) == []


# Combined group and shared switches ------------------------------------------------------


def _both(
    sleep_inverse: bool,
    task_inverse: bool,
    sleep_members: list[str] | None = None,
    task_members: list[str] | None = None,
    **extra: Any,
) -> dict[str, Any]:
    """Sleep turns its members off, tasks turns its members on, both while occupied."""
    return {
        CONF_SLEEP_SWITCHES: sleep_members if sleep_members is not None else [OWN],
        CONF_SLEEP_SWITCHES_STATES: ["occupied"],
        CONF_SLEEP_SWITCHES_ACTION: SWITCH_GROUP_ACTION_TURN_OFF,
        CONF_SLEEP_SWITCHES_INVERSE_ACTION: sleep_inverse,
        "task_switches": task_members if task_members is not None else [FOREIGN],
        "task_switches_states": ["occupied"],
        "task_switches_action": "turn_on",
        CONF_TASK_SWITCHES_INVERSE_ACTION: task_inverse,
        **extra,
    }


async def _run(hass, entries, groups: dict[str, Any], on: list[str]) -> dict:
    """Set up, switch ``on`` members on, occupy and clear; return calls per phase."""
    await _setup(hass, entries, _entry_with_hold(groups))
    for entity_id in on:
        await hass.services.async_call(
            SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: entity_id}, blocking=True
        )
    await hass.async_block_till_done()
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: CONTROL}, blocking=True
    )
    await _settle_calls(hass)
    calls = _record_switch_calls(hass)
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: HOLD}, blocking=True
    )
    await _settle_calls(hass)
    occupied = [call for call in calls if call[1] != HOLD]
    calls.clear()
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: HOLD}, blocking=True
    )
    await _settle_calls(hass)
    return {
        "occupied": occupied,
        "clear": [call for call in calls if call[1] != HOLD],
    }


async def _settle_calls(hass: HomeAssistant) -> None:
    from tests.test_switch_group_configuration import _settle

    await _settle(hass)


@pytest.mark.parametrize(
    ("sleep_inverse", "task_inverse"),
    [(True, True), (False, True), (True, False), (False, False)],
    ids=["both on", "sleep off", "tasks off", "both off"],
)
async def test_combined_group_calls_with_different_main_actions(
    hass, switches, entries, sleep_inverse, task_inverse
) -> None:
    """Every service call at clear matches the settings; nothing goes through the combined group."""
    result = await _run(hass, entries, _both(sleep_inverse, task_inverse), on=[OWN])
    sleep = _group(hass, "sleep_switches").entity_id
    task = _group(hass, "task_switches").entity_id
    combined = _group(hass, "switch_group").entity_id

    # Main actions are identical in all four cases.
    assert (SERVICE_TURN_OFF, sleep) in result["occupied"]
    assert (SERVICE_TURN_ON, task) in result["occupied"]
    clear = result["clear"]

    # The opposite action of a group appears only if that group has it on.
    assert ((SERVICE_TURN_ON, sleep) in clear) is sleep_inverse
    assert ((SERVICE_TURN_OFF, task) in clear) is task_inverse
    # Group entity and member calls agree: an opted-out group's member is not touched.
    assert ((SERVICE_TURN_ON, OWN) in clear) is sleep_inverse
    assert ((SERVICE_TURN_OFF, FOREIGN) in clear) is task_inverse
    # The combined group acts only if no category group opted out.
    both_on = sleep_inverse and task_inverse
    assert ((SERVICE_TURN_OFF, combined) in clear) is both_on
    assert hass.states.get(combined).attributes["inverse_action"] is both_on
    if not both_on:
        assert not [call for call in clear if call[1] == combined]
    if not task_inverse:
        assert hass.states.get(FOREIGN).state == STATE_ON
    if not sleep_inverse and task_inverse:
        assert hass.states.get(OWN).state == STATE_OFF


@pytest.mark.parametrize(
    ("sleep_inverse", "task_inverse"),
    [(True, True), (False, True), (True, False), (False, False)],
    ids=["both on", "sleep off", "tasks off", "both off"],
)
async def test_shared_switch_follows_each_group_setting(
    hass, switches, entries, sleep_inverse, task_inverse
) -> None:
    """A switch in both groups is switched back only by a group that has the opposite action on."""
    result = await _run(
        hass,
        entries,
        _both(
            sleep_inverse,
            task_inverse,
            sleep_members=[FOREIGN],
            task_members=[FOREIGN],
            task_switches_action="turn_off",
        ),
        on=[FOREIGN],
    )
    sleep = _group(hass, "sleep_switches").entity_id
    task = _group(hass, "task_switches").entity_id
    combined = _group(hass, "switch_group").entity_id
    clear = result["clear"]

    # Both groups turn it off while occupied; at clear each group acts for itself.
    assert ((SERVICE_TURN_ON, sleep) in clear) is sleep_inverse
    if not sleep_inverse:
        assert ((SERVICE_TURN_ON, task) in clear) is task_inverse
    else:
        # The first acting group turns the shared member on; the second sees it on.
        assert (SERVICE_TURN_ON, FOREIGN) in clear
    # No call is made by an opted-out group, and the combined group is silent unless all opt in.
    both_on = sleep_inverse and task_inverse
    assert ((SERVICE_TURN_OFF, combined) in clear) is both_on
    switched_by_opted_out_only = [
        call
        for call in clear
        if call[1] == FOREIGN and not (sleep_inverse or task_inverse)
    ]
    assert switched_by_opted_out_only == []
    if not sleep_inverse and not task_inverse:
        assert clear == []


async def test_combined_group_silent_with_control_switch_off(
    hass, switches, entries
) -> None:
    """Without the Switch group control switch no group, including the combined one, switches."""
    await _setup(hass, entries, _entry_with_hold(_both(False, True)))
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CONTROL}, blocking=True
    )
    calls = _record_switch_calls(hass)
    for service in (SERVICE_TURN_ON, SERVICE_TURN_OFF):
        await hass.services.async_call(
            SWITCH_DOMAIN, service, {ATTR_ENTITY_ID: HOLD}, blocking=True
        )
        await _settle_calls(hass)
    assert [call for call in calls if call[1] != HOLD] == []


async def test_manual_override_of_an_opted_out_group_pauses_it_until_clear(
    hass, switches, entries
) -> None:
    """A manual switch pauses its group; at clear the other group still runs its opposite action."""
    await _setup(hass, entries, _entry_with_hold(_both(True, False)))
    sleep_id = _group(hass, "sleep_switches").entity_id
    task_id = _group(hass, "task_switches").entity_id
    entities = {e.entity_id: e for e in hass.data[SWITCH_DOMAIN].entities}
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: CONTROL}, blocking=True
    )
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: HOLD}, blocking=True
    )
    await _settle_calls(hass)
    # The task group turned its members on; switching it off by hand pauses it.
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: task_id}, blocking=True
    )
    await _settle_calls(hass)
    assert entities[task_id].controlling is False
    assert entities[sleep_id].controlling is True
    calls = _record_switch_calls(hass)
    await hass.services.async_call(
        SWITCH_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: HOLD}, blocking=True
    )
    await _settle_calls(hass)
    clear = [call for call in calls if call[1] != HOLD]
    assert (SERVICE_TURN_OFF, task_id) not in clear
    assert (SERVICE_TURN_ON, sleep_id) in clear
    assert entities[task_id].controlling is True
