"""Every Area of the GlobalEntry has a lifecycle identity that outlives edits.

`options["lifecycles"][area_id]` holds `id` and, for an explicitly added Area,
`created_at`. An added Area restores nothing that belongs to a predecessor with the
same Area ID, also for functions enabled later.
"""

from datetime import timedelta
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryDisabler
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import floor_registry as fr
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    mock_restore_cache,
    mock_restore_cache_with_extra_data,
)

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_create_meta_area,
    async_delete_area,
    async_update_area,
)
from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    _area_config,
    _devices,
    _enable,
    _global_entry,
    _lux,
    _record_calls,
    _reload,
    _setup,
    _switch,
)

HALL = "binary_sensor.adaptive_areas_presence_tracking_hall_area_state"
CONTROL = _switch("hall")


async def _house(hass: HomeAssistant, **options):
    """One Area that was configured before it had an identity."""
    await _lux(hass, DARK_LUX)
    hall = ar.async_get(hass).async_create("Hall")
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    config = _area_config(hall.id, "Hall", lamp, motion)
    entry = _global_entry({hall.id: config}, **options)
    await _setup(hass, entry)
    return entry, hall.id, lamp


def _record(entry, area_id: str) -> dict:
    return entry.options["lifecycles"][area_id]


def _lights(lamp: str) -> dict:
    return {"features": {"light_groups": {"overhead_lights": [lamp]}}}


async def _recreate(hass: HomeAssistant, area_id: str, options=None) -> None:
    assert not await async_delete_area(hass, area_id)
    assert (await async_create_area(hass, area_id, options or {}))[0]
    await hass.async_block_till_done()


async def test_an_existing_area_is_given_an_identity_once(hass: HomeAssistant) -> None:
    """Adoption changes neither the configuration nor what is restored."""
    mock_restore_cache(
        hass,
        [
            State(HALL, STATE_ON, {"states": ["occupied"]}),
            State(CONTROL, STATE_ON),
        ],
    )
    with patch.object(
        hass.config_entries,
        "async_reload",
        wraps=hass.config_entries.async_reload,
    ) as reload:
        entry, area_id, _lamp = await _house(hass)

    assert reload.call_count == 0
    assert set(_record(entry, area_id)) == {"id"}
    assert "lifecycle_id" not in entry.options["areas"][area_id]
    assert hass.states.get(HALL).state == STATE_ON
    assert hass.states.get(CONTROL).state == STATE_ON


async def test_the_identity_stays(hass: HomeAssistant) -> None:
    """Edit, reload, restart, disable and a missing device keep it."""
    entry, area_id, _lamp = await _house(hass)
    await _enable(hass, CONTROL)
    identity = dict(_record(entry, area_id))

    await async_update_area(hass, area_id, {"clear_timeout": 3})
    await hass.async_block_till_done()
    await _reload(hass, entry)
    for disabled_by in (ConfigEntryDisabler.USER, None):
        await hass.config_entries.async_set_disabled_by(entry.entry_id, disabled_by)
        await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        registry.async_remove_device(device.id)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert _record(entry, area_id) == identity
    assert hass.states.get(CONTROL).state == STATE_ON


async def test_adding_again_gives_another_identity(hass: HomeAssistant) -> None:
    """Delete removes the record; each addition creates its own."""
    entry, area_id, lamp = await _house(hass)
    first = _record(entry, area_id)["id"]
    assert not await async_delete_area(hass, area_id)
    assert area_id not in entry.options["lifecycles"]

    assert (await async_create_area(hass, area_id, _lights(lamp)))[0]
    second = dict(_record(entry, area_id))
    await _recreate(hass, area_id, _lights(lamp))

    assert second["created_at"]
    assert len({first, second["id"], _record(entry, area_id)["id"]}) == 3


async def test_a_function_enabled_later_takes_nothing_over(
    hass: HomeAssistant,
) -> None:
    """Light groups added after the Area start switched off."""
    entry, area_id, lamp = await _house(hass)
    await _enable(hass, CONTROL)
    await _recreate(hass, area_id)
    assert hass.states.get(CONTROL) is None or (
        hass.states.get(CONTROL).state != STATE_ON
    )
    calls = _record_calls(hass)

    await async_update_area(hass, area_id, _lights(lamp))
    await hass.async_block_till_done()

    assert hass.states.get(CONTROL).state == STATE_OFF
    assert not [call for call in calls if call[0] == "turn_on"]
    await _enable(hass, CONTROL)
    await _reload(hass, entry)
    assert hass.states.get(CONTROL).state == STATE_ON


async def test_states_stored_without_an_identity(hass: HomeAssistant) -> None:
    """Older than the Area: a predecessor. Newer: written by an older version."""
    entry, area_id, lamp = await _house(hass)
    await _recreate(hass, area_id, _lights(lamp))
    created = dt_util.parse_datetime(_record(entry, area_id)["created_at"])
    for age, expected in ((-60, STATE_OFF), (60, STATE_ON)):
        assert await hass.config_entries.async_unload(entry.entry_id)
        mock_restore_cache(
            hass,
            [
                State(
                    CONTROL,
                    STATE_ON,
                    last_updated=created + timedelta(seconds=age),
                )
            ],
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(CONTROL).state == expected


async def test_a_foreign_identity_is_never_restored(hass: HomeAssistant) -> None:
    """Also when the stored state is newer than the Area."""
    entry, area_id, lamp = await _house(hass)
    await _recreate(hass, area_id, _lights(lamp))
    assert await hass.config_entries.async_unload(entry.entry_id)
    later = dt_util.utcnow() + timedelta(minutes=1)
    mock_restore_cache_with_extra_data(
        hass,
        [
            (
                State(CONTROL, STATE_ON, last_updated=later),
                {"lifecycle_id": "someone-else"},
            )
        ],
    )

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(CONTROL).state == STATE_OFF


async def test_meta_areas_have_their_own_identity(hass: HomeAssistant) -> None:
    """A Meta Area is added explicitly too."""
    entry, area_id, _lamp = await _house(hass)
    floor = fr.async_get(hass).async_create("Ground")
    ar.async_get(hass).async_update(area_id, floor_id=floor.floor_id)
    await hass.async_block_till_done()

    assert (await async_create_meta_area(hass, floor.floor_id))[0]
    await hass.async_block_till_done()

    meta = _record(entry, floor.floor_id)
    assert meta["created_at"]
    assert meta["id"] != _record(entry, area_id)["id"]
