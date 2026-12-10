"""Access to the Area configuration of the one GlobalEntry.

Replaces the former single-Area accessor tests. They pin what a reader of the
configuration sees for several Areas in one GlobalEntry: the right Area, no leakage
between Areas, stable identities and an untouched ConfigEntry across reload and save.
"""

from __future__ import annotations

from copy import deepcopy

from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.adaptive_areas.area_config import (
    area_configuration,
    area_configurations,
    async_delete_area,
    async_update_area,
)
from custom_components.adaptive_areas.const import (
    CONF_AREAS,
    CONF_CLEAR_TIMEOUT,
    CONF_ID,
    CONF_NAME,
    CONF_TYPE,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.area import (
    get_adaptive_areas_for_config_entry,
    get_runtime_area,
    get_runtime_areas_for_entry,
    iter_runtime_areas,
)
from custom_components.adaptive_areas.helpers.entity_identity import (
    area_device_identifier,
)
from custom_components.adaptive_areas.helpers.lifecycle import CONF_LIFECYCLES

from tests.const import MockAreaIds
from tests.helpers import (
    area_config,
    get_basic_config_entry_data,
    global_config_entry,
    init_integration,
)

KITCHEN = MockAreaIds.KITCHEN
LIVING = MockAreaIds.LIVING_ROOM
AREAS = [KITCHEN, LIVING]


def _two_area_entry(kitchen_timeout: int = 7, living_timeout: int = 99):
    kitchen = get_basic_config_entry_data(KITCHEN)
    living = get_basic_config_entry_data(LIVING)
    kitchen[CONF_CLEAR_TIMEOUT] = kitchen_timeout
    living[CONF_CLEAR_TIMEOUT] = living_timeout
    return global_config_entry(kitchen, living)


def _identity(hass: HomeAssistant, entry) -> dict:
    """Registry identities that must survive reload and unrelated saves."""
    entities = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    devices = {
        area.value: device
        for area in AREAS
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        if area_device_identifier(area.value) in device.identifiers
    }
    return {
        "entities": {e.unique_id: e.entity_id for e in entities},
        "devices": {key: device.id for key, device in devices.items()},
    }


# 1 to 3: the right Area, isolation, no takeover ---------------------------------------


async def test_every_reader_returns_the_configuration_of_the_right_area(
    hass: HomeAssistant,
) -> None:
    """DTOs and runtime Areas carry the settings of their own Area."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)

    dtos = {dto["area_id"]: dto for dto in area_configurations(entry)}
    assert set(dtos) == {KITCHEN.value, LIVING.value}
    assert dtos[KITCHEN.value]["options"][CONF_CLEAR_TIMEOUT] == 7
    assert dtos[LIVING.value]["options"][CONF_CLEAR_TIMEOUT] == 99
    assert dtos[KITCHEN.value]["entry_id"] == entry.entry_id

    for area in get_runtime_areas_for_entry(hass, entry):
        expected = 7 if area.id == KITCHEN.value else 99
        assert area.config[CONF_CLEAR_TIMEOUT] == expected, area.id
        assert get_runtime_area(hass, entry, {CONF_ID: area.id}) is area


async def test_saving_one_area_leaves_the_other_untouched(
    hass: HomeAssistant,
) -> None:
    """A save changes its own Area only: no setting, id or record moves to the other."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)
    living_before = deepcopy(area_config(entry, LIVING.value))
    living_record = deepcopy(entry.options[CONF_LIFECYCLES][LIVING.value])

    assert await async_update_area(hass, KITCHEN.value, {CONF_CLEAR_TIMEOUT: 31}) == {}

    assert area_config(entry, KITCHEN.value)[CONF_CLEAR_TIMEOUT] == 31
    assert area_config(entry, LIVING.value) == living_before
    assert entry.options[CONF_LIFECYCLES][LIVING.value] == living_record
    running = {a.id: a.config[CONF_CLEAR_TIMEOUT] for a in iter_runtime_areas(hass)}
    assert running == {KITCHEN.value: 31, LIVING.value: 99}


async def test_a_save_never_takes_over_identity_or_type_from_the_payload(
    hass: HomeAssistant,
) -> None:
    """Identity belongs to the container key; a payload cannot rename or re-key an Area."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)
    name_before = area_config(entry, KITCHEN.value)[CONF_NAME]

    assert (
        await async_update_area(
            hass,
            KITCHEN.value,
            {CONF_ID: LIVING.value, CONF_NAME: "Other", CONF_CLEAR_TIMEOUT: 12},
        )
        == {}
    )

    stored = area_config(entry, KITCHEN.value)
    assert stored[CONF_ID] == KITCHEN.value
    assert stored[CONF_NAME] == name_before
    assert set(entry.options[CONF_AREAS]) == {KITCHEN.value, LIVING.value}
    assert area_config(entry, LIVING.value)[CONF_CLEAR_TIMEOUT] == 99


# 4 and 5: missing ids, missing or invalid values --------------------------------------


async def test_unknown_area_ids_are_refused_and_change_nothing(
    hass: HomeAssistant,
) -> None:
    """Update and delete of an unknown id report an error and write nothing."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)
    options_before = deepcopy(dict(entry.options))

    assert await async_update_area(hass, "nowhere", {CONF_CLEAR_TIMEOUT: 5}) == {
        "area_id": "Adaptive Area not found"
    }
    assert await async_delete_area(hass, "nowhere") == {
        "area_id": "Adaptive Area not found"
    }

    assert dict(entry.options) == options_before
    assert get_runtime_area(hass, entry, {CONF_ID: "nowhere"}) is None
    assert get_runtime_area(hass, entry, {}) is None
    assert entry.state is ConfigEntryState.LOADED


async def test_invalid_values_are_refused_and_the_stored_value_stays(
    hass: HomeAssistant,
) -> None:
    """A value that fails validation is an error; the stored configuration is kept."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)
    options_before = deepcopy(dict(entry.options))

    errors = await async_update_area(hass, KITCHEN.value, {CONF_CLEAR_TIMEOUT: "soon"})

    assert CONF_CLEAR_TIMEOUT in errors
    assert dict(entry.options) == options_before


async def test_structurally_broken_areas_are_skipped_not_guessed(
    hass: HomeAssistant,
) -> None:
    """An Area without id or name is not set up; a non-mapping Area map yields nothing."""
    entry = _two_area_entry()
    entry.add_to_hass(hass)
    options = dict(entry.options)
    options[CONF_AREAS] = {
        **options[CONF_AREAS],
        "broken": {CONF_TYPE: "interior"},
    }
    hass.config_entries.async_update_entry(entry, options=options)

    ids = {
        area.id for area in get_adaptive_areas_for_config_entry(hass, entry)
    }  # the Home Assistant Areas do not exist here: nothing is built, nothing raises
    assert "broken" not in ids

    hass.config_entries.async_update_entry(entry, options={**options, CONF_AREAS: []})
    assert get_adaptive_areas_for_config_entry(hass, entry) == []
    assert area_configurations(entry) == []


def test_area_configuration_reports_validation_errors_without_raising() -> None:
    """The DTO of a stored, invalid value carries the error instead of failing."""
    entry = _two_area_entry(kitchen_timeout=7)
    config = dict(area_config(entry, KITCHEN.value))
    config[CONF_CLEAR_TIMEOUT] = "soon"

    dto = area_configuration(entry, config)

    assert dto["area_id"] == KITCHEN.value
    assert CONF_CLEAR_TIMEOUT in dto["validation_errors"]


# 6 and 7: reload, restoration and an untouched ConfigEntry ----------------------------


async def test_reload_restores_the_stored_configuration_and_leaves_the_entry_alone(
    hass: HomeAssistant,
) -> None:
    """A reload rebuilds the same Areas; entry data, version and identity are unchanged."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)
    assert await async_update_area(hass, KITCHEN.value, {CONF_CLEAR_TIMEOUT: 44}) == {}
    snapshot = (
        dict(entry.data),
        entry.version,
        entry.minor_version,
        entry.unique_id,
        entry.title,
        deepcopy(dict(entry.options)),
    )

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert entry.state is ConfigEntryState.LOADED
    assert (
        dict(entry.data),
        entry.version,
        entry.minor_version,
        entry.unique_id,
        entry.title,
        dict(entry.options),
    ) == snapshot
    running = {a.id: a.config[CONF_CLEAR_TIMEOUT] for a in iter_runtime_areas(hass)}
    assert running == {KITCHEN.value: 44, LIVING.value: 99}


# 8 to 10: identities, lifecycle adoption, no cross-area side effects ------------------


async def test_registry_identities_are_stable_across_reload_and_unrelated_saves(
    hass: HomeAssistant,
) -> None:
    """Entity ids, unique ids and device ids do not change on reload or on a save."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)
    before = _identity(hass, entry)
    assert before["entities"] and set(before["devices"]) == {
        KITCHEN.value,
        LIVING.value,
    }

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _identity(hass, entry) == before

    assert await async_update_area(hass, KITCHEN.value, {CONF_CLEAR_TIMEOUT: 10}) == {}
    assert _identity(hass, entry) == before


async def test_lifecycle_adoption_runs_once_and_does_not_reload(
    hass: HomeAssistant,
) -> None:
    """Areas without a lifecycle record get an id once; later setups keep it."""
    entry = _two_area_entry()
    assert CONF_LIFECYCLES not in entry.options
    await init_integration(hass, [entry], areas=AREAS)

    records = deepcopy(entry.options[CONF_LIFECYCLES])
    assert set(records) == {KITCHEN.value, LIVING.value}
    assert all(set(record) == {"id"} for record in records.values())
    assert entry.state is ConfigEntryState.LOADED

    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.options[CONF_LIFECYCLES] == records


async def test_deleting_one_area_keeps_the_other_area_and_its_registry_identity(
    hass: HomeAssistant,
) -> None:
    """No side effect across Areas: only the deleted Area's device and entities go."""
    entry = _two_area_entry()
    await init_integration(hass, [entry], areas=AREAS)
    before = _identity(hass, entry)
    living_record = deepcopy(entry.options[CONF_LIFECYCLES][LIVING.value])
    living_config = deepcopy(area_config(entry, LIVING.value))

    assert await async_delete_area(hass, KITCHEN.value) == {}
    await hass.async_block_till_done()

    after = _identity(hass, entry)
    assert set(after["devices"]) == {LIVING.value}
    assert after["devices"][LIVING.value] == before["devices"][LIVING.value]
    kept = {
        uid: eid for uid, eid in before["entities"].items() if uid in after["entities"]
    }
    assert kept == {uid: after["entities"][uid] for uid in kept}
    assert area_config(entry, LIVING.value) == living_config
    assert entry.options[CONF_LIFECYCLES][LIVING.value] == living_record
    assert [a.id for a in get_runtime_areas_for_entry(hass, entry)] == [LIVING.value]
    assert DOMAIN in {e.domain for e in hass.config_entries.async_entries()}
