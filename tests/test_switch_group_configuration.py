"""Configuring switch groups never loses stored members and really switches them.

Real Home Assistant, the real Options Flow manager, the panel's WebSocket API and a
real switch platform.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import pytest
from homeassistant.components.switch.const import DOMAIN as SWITCH_DOMAIN
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    EVENT_CALL_SERVICE,
    STATE_OFF,
    STATE_ON,
    STATE_UNAVAILABLE,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
)

from custom_components.adaptive_areas.area_config import validate_area_options
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_ENABLED_FEATURES,
    CONF_EXCLUDE_ENTITIES,
    CONF_GLOBAL_ENTRY,
    CONF_GLOBAL_OPTIONS,
    CONF_RETAINED_FEATURES,
    DOMAIN,
    GLOBAL_ENTRY_UNIQUE_ID,
    AdaptiveConfigEntryVersion,
)
from tests.const import MockAreaIds
from tests.helpers import get_basic_config_entry_data, setup_mock_entities
from tests.mocks import MockSwitch

KITCHEN = MockAreaIds.KITCHEN.value
LIVING = MockAreaIds.LIVING_ROOM.value
OWN = "switch.own_switch"
FOREIGN = "switch.foreign_switch"
SPARE = "switch.spare_switch"
FEATURE = "switch_groups"


@pytest.fixture(name="switches")
async def switches_fixture(hass: HomeAssistant) -> dict[str, MockSwitch]:
    """One switch of the controlling Area and two of another Area."""
    areas = ar.async_get(hass)
    for area_id in (KITCHEN, LIVING):
        areas.async_create(name=area_id)
    mocks = {
        name: MockSwitch(name=name, state=STATE_OFF, unique_id=name)
        for name in ("own_switch", "foreign_switch", "spare_switch")
    }
    await setup_mock_entities(
        hass,
        SWITCH_DOMAIN,
        {
            MockAreaIds.KITCHEN: [mocks["own_switch"]],
            MockAreaIds.LIVING_ROOM: [
                mocks["foreign_switch"],
                mocks["spare_switch"],
            ],
        },
    )
    return {f"switch.{name}": mock for name, mock in mocks.items()}


@pytest.fixture(name="entries")
async def entries_fixture(hass: HomeAssistant):
    """Collect the entries of a test and unload them."""
    entries: list[MockConfigEntry] = []
    yield entries
    for entry in entries:
        if entry.state is ConfigEntryState.LOADED:
            assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()


async def _settle(hass: HomeAssistant) -> None:
    await hass.async_block_till_done()
    for _ in range(3):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))
        await hass.async_block_till_done()


async def _setup(hass, entries, entry: MockConfigEntry) -> MockConfigEntry:
    entry.add_to_hass(hass)
    entries.append(entry)
    assert await async_setup_component(hass, DOMAIN, {})
    if entry.state is ConfigEntryState.NOT_LOADED:
        assert await hass.config_entries.async_setup(entry.entry_id)
    await _settle(hass)
    assert entry.state is ConfigEntryState.LOADED
    return entry


def _legacy_entry(
    groups: dict | None = None, exclude: list[str] | None = None
) -> MockConfigEntry:
    base = get_basic_config_entry_data(MockAreaIds.KITCHEN)
    options = {
        **base,
        CONF_EXCLUDE_ENTITIES: exclude or [],
        CONF_ENABLED_FEATURES: {} if groups is None else {FEATURE: groups},
    }
    return MockConfigEntry(domain=DOMAIN, data=base, options=options)


def _global_entry(groups: dict | None = None) -> MockConfigEntry:
    config, errors = validate_area_options(
        {"type": "interior"},
        {"features": {} if groups is None else {FEATURE: groups}},
    )
    assert config is not None, errors
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=GLOBAL_ENTRY_UNIQUE_ID,
        version=AdaptiveConfigEntryVersion.MAJOR,
        minor_version=AdaptiveConfigEntryVersion.MINOR,
        data={CONF_GLOBAL_ENTRY: True},
        options={
            CONF_GLOBAL_OPTIONS: {},
            CONF_AREAS: {KITCHEN: {**config, "id": KITCHEN, "name": "Kitchen"}},
        },
    )


def _stored(entry: MockConfigEntry) -> dict[str, Any] | None:
    """Return the stored switch groups of the kitchen."""
    options = entry.options
    if CONF_AREAS in options:
        options = options[CONF_AREAS][KITCHEN]
    return options.get(CONF_ENABLED_FEATURES, {}).get(FEATURE)


async def _flow(hass, entry, *steps: tuple[str, dict | None]) -> None:
    """Run the real Options Flow through the given menu steps and finish it."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    for step, data in steps:
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"next_step_id": step}
        )
        assert result["type"] is FlowResultType.FORM, result
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], data or {}
        )
        assert result["type"] is FlowResultType.MENU, result
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "finish"}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY, result
    await _settle(hass)


async def _panel_save(hass, client, features: dict) -> None:
    await client.send_json_auto_id(
        {
            "type": "adaptive_areas/update_area",
            "area_id": KITCHEN,
            "options": {"features": features},
        }
    )
    response = await client.receive_json()
    assert response["success"] and response["result"]["ok"], response
    await _settle(hass)


def _group(hass: HomeAssistant, suffix: str = "task_switches"):
    return hass.states.get(f"switch.adaptive_areas_switch_groups_{KITCHEN}_{suffix}")


async def _turn(hass: HomeAssistant, service: str) -> None:
    await hass.services.async_call(
        SWITCH_DOMAIN,
        service,
        {"entity_id": _group(hass).entity_id},
        blocking=True,
    )
    await hass.async_block_till_done()


# Stored groups are kept -----------------------------------------------------------


async def test_setup_keeps_stored_switch_groups(hass, switches, entries) -> None:
    """Setting up an entry neither removes nor rewrites stored switch groups."""
    entry = await _setup(
        hass, entries, _legacy_entry({"task_switches": [OWN, FOREIGN]})
    )
    assert _stored(entry) == {"task_switches": [OWN, FOREIGN]}
    assert _group(hass).attributes["entity_id"] == [OWN, FOREIGN]


@pytest.mark.parametrize(
    "steps",
    [(), (("select_features", {"presence_hold": True, FEATURE: True}),)],
    ids=["no change", "another feature enabled"],
)
async def test_options_flow_keeps_stored_switch_groups(
    hass, switches, entries, steps
) -> None:
    """Saving anything else in the Options Flow leaves switch groups alone."""
    entry = await _setup(hass, entries, _legacy_entry({"task_switches": [FOREIGN]}))
    await _flow(hass, entry, *steps)
    stored = _stored(entry)
    assert stored is not None
    assert stored["task_switches"] == [FOREIGN]


async def test_global_entry_panel_save_of_other_features_keeps_groups(
    hass, switches, entries, hass_ws_client
) -> None:
    """A panel save that resends the stored map keeps the groups."""
    entry = await _setup(hass, entries, _global_entry({"task_switches": [FOREIGN]}))
    before = _stored(entry)
    client = await hass_ws_client(hass)
    features = dict(entry.options[CONF_AREAS][KITCHEN][CONF_ENABLED_FEATURES])
    await _panel_save(hass, client, {**features, "presence_hold": {}})
    assert _stored(entry) == before


# Creating and editing ---------------------------------------------------------------


async def test_options_flow_creates_edits_and_removes(hass, switches, entries) -> None:
    """Create, extend, reduce, empty and finally remove switch groups."""
    entry = await _setup(hass, entries, _legacy_entry())

    await _flow(
        hass,
        entry,
        ("select_features", {FEATURE: True}),
        (
            "feature_conf_switch_groups",
            {"task_switches": [FOREIGN], "task_switches_states": ["occupied"]},
        ),
    )
    assert _stored(entry)["task_switches"] == [FOREIGN]
    assert _group(hass).attributes["entity_id"] == [FOREIGN]

    await _flow(
        hass,
        entry,
        ("feature_conf_switch_groups", {"task_switches": [FOREIGN, OWN]}),
    )
    assert _stored(entry)["task_switches"] == [FOREIGN, OWN]

    await _flow(hass, entry, ("feature_conf_switch_groups", {"task_switches": [OWN]}))
    assert _stored(entry)["task_switches"] == [OWN]
    assert _stored(entry)["task_switches_states"] == ["occupied"]

    # A submission without the member field is no request to delete.
    await _flow(
        hass,
        entry,
        ("feature_conf_switch_groups", {"task_switches_states": ["extended"]}),
    )
    assert _stored(entry)["task_switches"] == [OWN]
    assert _stored(entry)["task_switches_states"] == ["extended"]

    # An explicitly empty list is.
    await _flow(hass, entry, ("feature_conf_switch_groups", {"task_switches": []}))
    assert _stored(entry)["task_switches"] == []

    await _flow(hass, entry, ("select_features", {FEATURE: False}))
    assert _stored(entry) is None


async def test_options_flow_offers_switches_of_every_area(
    hass, switches, entries
) -> None:
    """Other Areas are offered; excluded and generated switches are not."""
    entry = await _setup(hass, entries, _legacy_entry({}, exclude=[SPARE]))
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "feature_conf_switch_groups"}
    )
    schema = result["data_schema"].schema
    selector = next(value for key, value in schema.items() if key == "task_switches")
    offered = set(selector.config["include_entities"])
    assert {OWN, FOREIGN} <= offered
    assert SPARE not in offered
    assert not any(item.startswith("switch.adaptive_areas") for item in offered)


async def test_panel_offers_creates_edits_and_removes(
    hass, switches, entries, hass_ws_client
) -> None:
    """The panel API offers the feature and treats partial data as unchanged."""
    entry = await _setup(hass, entries, _global_entry())
    client = await hass_ws_client(hass)

    await client.send_json_auto_id({"type": "adaptive_areas/get_area_configuration"})
    configuration = (await client.receive_json())["result"]
    assert FEATURE in configuration["areas"][0]["available_features"]
    assert FEATURE in configuration["feature_options"]

    await _panel_save(
        hass,
        client,
        {FEATURE: {"task_switches": [FOREIGN], "sleep_switches": [OWN]}},
    )
    assert _stored(entry)["task_switches"] == [FOREIGN]
    assert er.async_get(hass).async_get(FOREIGN).area_id == LIVING

    # Only one field submitted: the others stay.
    await _panel_save(hass, client, {FEATURE: {"task_switches": [FOREIGN, SPARE]}})
    assert _stored(entry)["task_switches"] == [FOREIGN, SPARE]
    assert _stored(entry)["sleep_switches"] == [OWN]

    await _panel_save(hass, client, {FEATURE: {"sleep_switches": []}})
    assert _stored(entry)["sleep_switches"] == []
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert _stored(entry)["sleep_switches"] == []
    assert _stored(entry)["task_switches"] == [FOREIGN, SPARE]

    # Disabling parks the configuration; enabling it again restores it.
    await _panel_save(hass, client, {})
    assert _stored(entry) is None
    parked = entry.options[CONF_AREAS][KITCHEN][CONF_RETAINED_FEATURES][FEATURE]
    assert parked["task_switches"] == [FOREIGN, SPARE]
    await _panel_save(hass, client, {FEATURE: {}})
    assert _stored(entry)["task_switches"] == [FOREIGN, SPARE]


async def test_panel_and_options_flow_store_the_same(
    hass, switches, entries, hass_ws_client
) -> None:
    """Both surfaces write one structure with the same values."""
    values = {"task_switches": [FOREIGN], "task_switches_states": ["occupied"]}
    legacy = await _setup(hass, entries, _legacy_entry())
    await _flow(
        hass,
        legacy,
        ("select_features", {FEATURE: True}),
        ("feature_conf_switch_groups", values),
    )
    from_flow = _stored(legacy)
    assert await hass.config_entries.async_unload(legacy.entry_id)
    assert await hass.config_entries.async_remove(legacy.entry_id)
    entries.remove(legacy)

    entry = await _setup(hass, entries, _global_entry())
    await _panel_save(hass, await hass_ws_client(hass), {FEATURE: values})
    assert _stored(entry) == from_flow


# Switching ------------------------------------------------------------------------


async def test_stored_group_switches_foreign_switch_after_reload(
    hass, switches, entries
) -> None:
    """The member of another Area is really switched, also after a reload."""
    entry = await _setup(hass, entries, _global_entry({"task_switches": [FOREIGN]}))
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert _stored(entry)["task_switches"] == [FOREIGN]

    await _turn(hass, "turn_on")
    assert hass.states.get(FOREIGN).state == STATE_ON
    assert hass.states.get(OWN).state == STATE_OFF
    await _turn(hass, "turn_off")
    assert hass.states.get(FOREIGN).state == STATE_OFF


async def test_unavailable_and_removed_switches_are_not_switched(
    hass, switches, entries
) -> None:
    """An unavailable member is skipped; a removed one leaves the group."""
    entry = await _setup(
        hass, entries, _global_entry({"task_switches": [OWN, FOREIGN, "switch.ghost"]})
    )
    assert _group(hass).attributes["entity_id"] == [OWN, FOREIGN]

    unavailable = switches[OWN]
    unavailable._attr_available = False
    unavailable.async_write_ha_state()
    await hass.async_block_till_done()
    assert hass.states.get(OWN).state == STATE_UNAVAILABLE
    await _turn(hass, "turn_on")
    assert hass.states.get(FOREIGN).state == STATE_ON
    assert unavailable.is_on is False

    unavailable._attr_available = True
    unavailable.async_write_ha_state()
    await switches[FOREIGN].async_remove(force_remove=True)
    er.async_get(hass).async_remove(FOREIGN)
    await _settle(hass)
    assert _group(hass).attributes["entity_id"] == [OWN]
    assert _stored(entry)["task_switches"] == [OWN, FOREIGN, "switch.ghost"]


# Emptying, disabling and exclusions -----------------------------------------------

HOLD = f"switch.adaptive_areas_presence_hold_{KITCHEN}"
CONTROL = f"switch.adaptive_areas_switch_groups_{KITCHEN}_switch_group_control"


def _record_switch_calls(hass: HomeAssistant) -> list[tuple[str, str]]:
    """Record every switch service call as (service, entity_id)."""
    calls: list[tuple[str, str]] = []

    @callback
    def _record(event) -> None:
        if event.data["domain"] != SWITCH_DOMAIN:
            return
        targets = event.data["service_data"].get("entity_id")
        for target in [targets] if isinstance(targets, str) else targets or []:
            calls.append((event.data["service"], target))

    hass.bus.async_listen(EVENT_CALL_SERVICE, _record)
    return calls


async def _occupy_and_clear(hass: HomeAssistant) -> list[tuple[str, str]]:
    """Occupy and clear the Area; return the calls the automation made."""
    if hass.states.get(CONTROL) is not None:
        await hass.services.async_call(
            SWITCH_DOMAIN, "turn_on", {"entity_id": CONTROL}, blocking=True
        )
    await _settle(hass)
    calls = _record_switch_calls(hass)
    for service in ("turn_on", "turn_off"):
        await hass.services.async_call(
            SWITCH_DOMAIN, service, {"entity_id": HOLD}, blocking=True
        )
        await _settle(hass)
    return [call for call in calls if call[1] != HOLD]


def _automated(members: list[str]) -> dict[str, Any]:
    return {"task_switches": members, "task_switches_states": ["occupied"]}


def _entry_with_hold(groups: dict, exclude: list[str] | None = None) -> MockConfigEntry:
    entry = _legacy_entry(groups, exclude)
    features = entry.options[CONF_ENABLED_FEATURES]
    return MockConfigEntry(
        domain=DOMAIN,
        data=dict(entry.data),
        options={
            **entry.options,
            CONF_ENABLED_FEATURES: {**features, "presence_hold": {}},
        },
    )


def _enabled(switch_groups: bool) -> tuple[str, dict]:
    return ("select_features", {"presence_hold": True, FEATURE: switch_groups})


async def _form_values(hass, entry) -> dict[str, Any]:
    """Return the values the switch groups form shows when it is opened."""
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "feature_conf_switch_groups"}
    )
    values = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
    }
    hass.config_entries.options.async_abort(result["flow_id"])
    return values


async def test_automation_switches_the_configured_group(
    hass, switches, entries
) -> None:
    """Control for the tests below: occupancy really calls the group."""
    await _setup(hass, entries, _entry_with_hold(_automated([FOREIGN])))
    group = _group(hass).entity_id
    calls = await _occupy_and_clear(hass)
    assert ("turn_on", group) in calls
    assert ("turn_off", group) in calls


async def test_options_flow_removing_the_last_switch_stays_empty(
    hass, switches, entries
) -> None:
    """The Home Assistant frontend sends [] for a cleared selector."""
    entry = await _setup(hass, entries, _entry_with_hold(_automated([FOREIGN])))
    submitted = await _form_values(hass, entry)
    submitted["task_switches"] = []

    await _flow(hass, entry, ("feature_conf_switch_groups", submitted))

    assert _stored(entry)["task_switches"] == []
    assert (await _form_values(hass, entry))["task_switches"] == []
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert _stored(entry)["task_switches"] == []
    assert _group(hass) is None or _group(hass).state == STATE_UNAVAILABLE
    calls = await _occupy_and_clear(hass)
    assert calls == []
    assert hass.states.get(FOREIGN).state == STATE_OFF


async def test_options_flow_disabling_retains_and_restores(
    hass, switches, entries
) -> None:
    """Disabled switch groups are kept, do not switch and come back unchanged."""
    entry = await _setup(
        hass,
        entries,
        _entry_with_hold({**_automated([FOREIGN]), "sleep_switches": [OWN]}),
    )
    before = _stored(entry)

    await _flow(hass, entry, _enabled(False))
    assert _stored(entry) is None
    # Saving through the flow fills the schema defaults; no stored value changes.
    parked = entry.options[CONF_RETAINED_FEATURES][FEATURE]
    assert parked.items() >= before.items()
    assert "presence_hold" in entry.options[CONF_ENABLED_FEATURES]
    assert await _occupy_and_clear(hass) == []

    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    assert entry.options[CONF_RETAINED_FEATURES][FEATURE] == parked
    # Saving something else keeps the parked settings.
    await _flow(hass, entry)
    assert entry.options[CONF_RETAINED_FEATURES][FEATURE] == parked

    await _flow(hass, entry, _enabled(True))
    assert _stored(entry) == parked
    assert FEATURE not in entry.options[CONF_RETAINED_FEATURES]
    assert _group(hass).attributes["entity_id"] == [FOREIGN]


async def test_options_flow_disabling_others_does_not_park(
    hass, switches, entries
) -> None:
    """Only switch groups are parked; other features keep their behaviour."""
    entry = await _setup(hass, entries, _entry_with_hold(_automated([FOREIGN])))
    await _flow(hass, entry, ("select_features", {FEATURE: True}))
    assert "presence_hold" not in entry.options[CONF_ENABLED_FEATURES]
    assert "presence_hold" not in entry.options.get(CONF_RETAINED_FEATURES, {})


async def test_panel_disabled_groups_survive_reload_without_switching(
    hass, switches, entries, hass_ws_client
) -> None:
    """Parked by the panel, reloaded, enabled again."""
    entry = await _setup(hass, entries, _global_entry(_automated([FOREIGN])))
    client = await hass_ws_client(hass)
    await _panel_save(
        hass,
        client,
        {
            **entry.options[CONF_AREAS][KITCHEN][CONF_ENABLED_FEATURES],
            "presence_hold": {},
        },
    )
    before = _stored(entry)

    await _panel_save(hass, client, {"presence_hold": {}})
    assert await hass.config_entries.async_reload(entry.entry_id)
    await _settle(hass)
    area = entry.options[CONF_AREAS][KITCHEN]
    assert area[CONF_RETAINED_FEATURES][FEATURE] == before
    assert await _occupy_and_clear(hass) == []

    await _panel_save(hass, client, {"presence_hold": {}, FEATURE: {}})
    assert _stored(entry) == before


async def test_replaced_members_are_not_switched_by_an_old_group(
    hass, switches, entries
) -> None:
    """After a change and reload only the current group object reacts."""
    entry = await _setup(hass, entries, _entry_with_hold(_automated([FOREIGN])))
    for _ in range(2):
        assert await hass.config_entries.async_reload(entry.entry_id)
        await _settle(hass)
    group = _group(hass).entity_id
    calls = await _occupy_and_clear(hass)
    assert calls.count(("turn_on", group)) == 1


async def test_excluded_switch_stays_stored_and_is_never_switched(
    hass, switches, entries
) -> None:
    """An exclusion filters the runtime, not the stored selection."""
    entry = await _setup(
        hass,
        entries,
        _entry_with_hold(_automated([OWN, FOREIGN]), exclude=[FOREIGN]),
    )
    assert _group(hass).attributes["entity_id"] == [OWN]
    calls = await _occupy_and_clear(hass)
    assert calls
    assert FOREIGN not in {target for _, target in calls}
    assert hass.states.get(FOREIGN).state == STATE_OFF
    await _flow(hass, entry)
    assert _stored(entry)["task_switches"] == [OWN, FOREIGN]


async def test_legacy_minimal_configuration_stays_usable(
    hass, switches, entries
) -> None:
    """A stored configuration with only members runs and is not rewritten."""
    stored = {"sleep_switches": [FOREIGN]}
    entry = await _setup(hass, entries, _legacy_entry(stored))
    assert _stored(entry) == stored
    assert _group(hass, "sleep_switches").attributes["entity_id"] == [FOREIGN]


@pytest.mark.parametrize(
    "change",
    [
        {"task_switches_states": ["extended"]},
        {"task_switches": []},
    ],
    ids=["other state", "emptied"],
)
async def test_replaced_configuration_no_longer_reacts(
    hass, switches, entries, change
) -> None:
    """A group built from the old configuration is gone after the reload."""
    entry = await _setup(hass, entries, _entry_with_hold(_automated([FOREIGN])))
    await _flow(hass, entry, ("feature_conf_switch_groups", change))

    calls = await _occupy_and_clear(hass)

    assert [call for call in calls if call[0] == "turn_on"] == []
    assert hass.states.get(FOREIGN).state == STATE_OFF


async def test_replaced_action_does_not_switch_new_members(
    hass, switches, entries
) -> None:
    """The former "turn off" action may not turn the new members on at vacancy."""
    entry = await _setup(
        hass,
        entries,
        _entry_with_hold({**_automated([FOREIGN]), "task_switches_action": "turn_off"}),
    )
    await _flow(
        hass,
        entry,
        (
            "feature_conf_switch_groups",
            {"task_switches": [OWN], "task_switches_action": "turn_on"},
        ),
    )
    group = _group(hass).entity_id

    calls = await _occupy_and_clear(hass)

    assert calls.count(("turn_on", group)) == 1
    assert hass.states.get(OWN).state == STATE_OFF
