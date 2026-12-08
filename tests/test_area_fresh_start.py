"""Only an explicitly created Area starts without its predecessor's states.

The creation call marks the Area with `fresh_start` until its first successful setup.
Nothing else, in particular not a missing device, counts as a new Area.
"""

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers import restore_state
from pytest_homeassistant_custom_component.common import mock_restore_cache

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
    _reload,
    _setup,
    _switch,
)

HALL = "binary_sensor.adaptive_areas_presence_tracking_hall_area_state"
CONTROL = _switch("hall")
LIGHTS = {"features": {"light_groups": {}}}
PREDECESSOR = [
    State(HALL, STATE_ON, {"states": ["occupied"]}),
    State(CONTROL, STATE_ON),
]


async def _house(hass: HomeAssistant):
    await _lux(hass, DARK_LUX)
    hall = ar.async_get(hass).async_create("Hall")
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    entry = _global_entry({hall.id: _area_config(hall.id, "Hall", lamp, motion)})
    await _setup(hass, entry)
    return entry, hall.id


def _stored(entry, area_id: str) -> dict:
    return entry.options["areas"][area_id]


async def test_a_missing_device_is_not_a_new_area(hass: HomeAssistant) -> None:
    """An existing Area keeps presence and switches without its device entry."""
    entry, _area_id = await _house(hass)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        registry.async_remove_device(device.id)
    mock_restore_cache(hass, PREDECESSOR)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get(HALL).state == STATE_ON
    assert hass.states.get(CONTROL).state == STATE_ON


async def test_switches_of_a_recreated_area_start_off(hass: HomeAssistant) -> None:
    """The automation of the deleted Area is not switched on for the new one."""
    _entry, area_id = await _house(hass)
    await _enable(hass, CONTROL)
    assert not await async_delete_area(hass, area_id)

    assert (await async_create_area(hass, area_id, LIGHTS))[0]
    await hass.async_block_till_done()

    assert hass.states.get(CONTROL).state == STATE_OFF


async def test_the_marker_is_removed_after_setup(hass: HomeAssistant) -> None:
    """It is saved, the current states are written, and nothing reloads again."""
    await _setup(hass, entry := _global_entry({}))
    hall = ar.async_get(hass).async_create("Hall")
    order: list[str] = []
    data = restore_state.async_get(hass)

    async def _dump() -> None:
        order.append("dump")

    with (
        patch.object(data, "async_dump_states", _dump),
        patch.object(
            hass.config_entries,
            "async_reload",
            wraps=hass.config_entries.async_reload,
        ) as reload,
    ):
        assert (await async_create_area(hass, hall.id, LIGHTS))[0]
        await hass.async_block_till_done()

    assert "fresh_start" not in _stored(entry, hall.id)
    assert order == ["dump"]
    assert reload.call_count == 1
    await _enable(hass, CONTROL)
    await _reload(hass, entry)
    assert hass.states.get(CONTROL).state == STATE_ON


async def test_a_failed_setup_keeps_the_marker(hass: HomeAssistant) -> None:
    """Retries behave the same until one succeeds, also after a saved change."""
    mock_restore_cache(hass, PREDECESSOR)
    await _setup(hass, entry := _global_entry({}))
    hall = ar.async_get(hass).async_create("Hall")
    with patch(
        "custom_components.adaptive_areas._assign_generated_entities_to_areas",
        side_effect=RuntimeError("boom"),
    ):
        await async_create_area(hass, hall.id, LIGHTS)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.SETUP_ERROR
        assert not await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()
        assert _stored(entry, hall.id)["fresh_start"] is True
        await async_update_area(hass, hall.id, {"clear_timeout": 3})
        await hass.async_block_till_done()
        assert _stored(entry, hall.id)["clear_timeout"] == 3
        assert _stored(entry, hall.id)["fresh_start"] is True

    await _reload(hass, entry)

    assert "fresh_start" not in _stored(entry, hall.id)
    assert hass.states.get(HALL).state != STATE_ON
    assert hass.states.get(CONTROL).state == STATE_OFF


async def test_a_new_meta_area_is_marked_until_set_up(hass: HomeAssistant) -> None:
    """Meta Areas are created explicitly too."""
    entry, area_id = await _house(hass)
    floor = fr.async_get(hass).async_create("Ground")
    ar.async_get(hass).async_update(area_id, floor_id=floor.floor_id)
    await hass.async_block_till_done()
    with patch(
        "custom_components.adaptive_areas._assign_generated_entities_to_areas",
        side_effect=RuntimeError("boom"),
    ):
        await async_create_meta_area(hass, floor.floor_id)
        await hass.async_block_till_done()
        assert _stored(entry, floor.floor_id)["fresh_start"] is True
        assert "fresh_start" not in _stored(entry, area_id)

    await _reload(hass, entry)

    assert "fresh_start" not in _stored(entry, floor.floor_id)
