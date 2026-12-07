"""Creating, changing and removing Meta Areas inside the GlobalEntry."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    EVENT_HOMEASSISTANT_FINAL_WRITE,
    STATE_OFF,
    STATE_ON,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import floor_registry as fr
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.adaptive_areas.area_config import (
    async_create_area,
    async_create_meta_area,
    async_delete_area,
    async_update_area,
    available_meta_areas,
)
from custom_components.adaptive_areas.const import CONF_AREAS, DOMAIN
from custom_components.adaptive_areas.dashboard import build_area_summary
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry

from tests.test_global_entry_lifecycle import (
    BRIGHT_LUX,
    DARK_LUX,
    _advance,
    _area_config,
    _devices,
    _enable,
    _global_entry,
    _group,
    _lux,
    _meta_config,
    _motion,
    _record_calls,
    _registered,
    _reload,
    _setup,
    _switch,
    area_device_identifier,
)


def _presence(slug: str) -> str:
    return f"binary_sensor.adaptive_areas_presence_tracking_{slug}_area_state"


async def _house(
    hass: HomeAssistant, *, lux: str = BRIGHT_LUX, extra: dict | None = None
):
    """Two Areas on one floor: Hall (interior) and Garden (exterior)."""
    await _lux(hass, lux)
    floor = fr.async_get(hass).async_create("Ground")
    areas = ar.async_get(hass)
    hall = areas.async_create("Hall", floor_id=floor.floor_id)
    garden = areas.async_create("Garden", floor_id=floor.floor_id)
    (lamp_h, lamp_g), (motion_h, motion_g) = await _devices(
        hass, ["hall", "garden"], {"hall": hall.id, "garden": garden.id}
    )
    configs = {
        hall.id: _area_config(hall.id, "Hall", lamp_h, motion_h),
        garden.id: {
            **_area_config(garden.id, "Garden", lamp_g, motion_g),
            "type": "exterior",
        },
        **(extra or {}),
    }
    entry = _global_entry(configs)
    await _setup(hass, entry)
    return entry, floor, hall, garden, (lamp_h, lamp_g), (motion_h, motion_g)


def _meta(hass: HomeAssistant, entry, meta_id: str):
    return next(a for a in get_runtime_areas_for_entry(hass, entry) if a.id == meta_id)


def _candidates(hass: HomeAssistant) -> dict[str, list[str]]:
    return {
        item["id"]: [member["id"] for member in item["members"]]
        for item in available_meta_areas(hass)
    }


def _has_device(hass: HomeAssistant, entry, area_id: str) -> bool:
    return any(
        area_device_identifier(area_id) in device.identifiers
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
    )


async def test_candidates_follow_floor_and_area_type(hass: HomeAssistant) -> None:
    """Members are derived; a floor or type without configured Areas is not offered."""
    _entry, floor, hall, garden, _lamps, _motions = await _house(hass)
    fr.async_get(hass).async_create("Attic")

    assert _candidates(hass) == {
        "global": sorted([garden.id, hall.id]),
        "interior": [hall.id],
        "exterior": [garden.id],
        floor.floor_id: sorted([garden.id, hall.id]),
    }
    assert await async_create_meta_area(hass, "attic") == (
        None,
        {"area_id": "Meta Area is unknown, already configured or has no members"},
    )


@pytest.mark.parametrize("meta_id", ["global", "interior", "exterior", "ground"])
async def test_create_delete_and_create_again(
    hass: HomeAssistant, meta_id: str
) -> None:
    """Same ID, same entities; the stored data is the migrated Meta format."""
    entry, _floor, hall, garden, _lamps, _motions = await _house(hass)
    before = _registered(hass, entry)

    created, errors = await async_create_meta_area(hass, meta_id)
    await hass.async_block_till_done()
    assert created is entry and not errors
    stored = entry.options[CONF_AREAS][meta_id]
    assert stored["id"] == meta_id
    assert stored["type"] == "meta"
    assert stored["features"] == {}
    assert "members" not in stored
    first = _registered(hass, entry) - before
    assert first
    assert _has_device(hass, entry, meta_id)
    assert meta_id not in _candidates(hass)
    assert (await async_create_meta_area(hass, meta_id))[0] is None

    assert await async_delete_area(hass, meta_id) == {}
    await hass.async_block_till_done()
    assert _registered(hass, entry) == before
    assert not _has_device(hass, entry, meta_id)
    assert set(entry.options[CONF_AREAS]) == {hall.id, garden.id}

    assert (await async_create_meta_area(hass, meta_id))[0] is entry
    await hass.async_block_till_done()
    assert _registered(hass, entry) - before == first


async def test_presence_aggregates_and_survives_reload(hass: HomeAssistant) -> None:
    """A created Meta Area follows its members, also after a reload."""
    entry, floor, hall, _garden, _lamps, (motion_h, _motion_g) = await _house(hass)
    assert (await async_create_meta_area(hass, floor.floor_id))[0] is entry
    await hass.async_block_till_done()

    await _motion(hass, motion_h, STATE_ON)
    assert hass.states.get(_presence("ground")).state == STATE_ON
    await _reload(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert _meta(hass, entry, floor.floor_id).child_areas == ["garden", hall.id]
    assert hass.states.get(_presence("ground")).state == STATE_ON


async def test_membership_follows_registry_changes_and_area_removal(
    hass: HomeAssistant,
) -> None:
    """Moving, renaming and removing an Area updates the Meta Area; config stays."""
    entry, floor, hall, garden, _lamps, _motions = await _house(hass)
    assert (await async_create_meta_area(hass, floor.floor_id))[0] is entry
    await hass.async_block_till_done()
    stored = dict(entry.options[CONF_AREAS][floor.floor_id])
    entities = _registered(hass, entry)
    areas = ar.async_get(hass)

    areas.async_update(hall.id, name="Entrance")
    await hass.async_block_till_done()
    await _advance(hass, 5)
    assert _registered(hass, entry) == entities

    upstairs = fr.async_get(hass).async_create("Upstairs")
    areas.async_update(hall.id, floor_id=upstairs.floor_id)
    await hass.async_block_till_done()
    await _advance(hass, 5)
    assert _meta(hass, entry, floor.floor_id).child_areas == ["garden"]

    fr.async_get(hass).async_update(floor.floor_id, name="Basement")
    await hass.async_block_till_done()
    await _advance(hass, 5)
    assert _meta(hass, entry, floor.floor_id).name == "Basement"

    # The floor loses its last member: the configuration is kept, never rewritten.
    assert await async_delete_area(hass, garden.id) == {}
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert _meta(hass, entry, floor.floor_id).child_areas == []
    assert entry.options[CONF_AREAS][floor.floor_id] == stored
    assert hass.states.get(_presence("ground")).state != STATE_ON


async def test_adding_an_area_later_joins_the_meta_area(hass: HomeAssistant) -> None:
    """An Area created afterwards on the floor becomes a member."""
    entry, floor, _hall, _garden, _lamps, _motions = await _house(hass)
    assert (await async_create_meta_area(hass, floor.floor_id))[0] is entry
    await hass.async_block_till_done()
    office = ar.async_get(hass).async_create("Office", floor_id=floor.floor_id)

    assert await async_create_area(hass, office.id, {}) is not None
    await hass.async_block_till_done()
    assert office.id in _meta(hass, entry, floor.floor_id).child_areas


async def test_management_sends_no_light_command_and_keeps_override(
    hass: HomeAssistant, freezer
) -> None:
    """Create, edit and delete with a lamp on and one switched off by hand."""
    entry, floor, hall, garden, (lamp_h, lamp_g), (m_h, m_g) = await _house(
        hass, lux=DARK_LUX
    )
    for slug in (hall.id, garden.id):
        await _enable(hass, _switch(slug))
    await _motion(hass, m_h, STATE_ON)
    await _motion(hass, m_g, STATE_ON)
    assert hass.states.get(lamp_h).state == STATE_ON
    # A manual off of the garden group starts its override.
    await hass.services.async_call(
        "light", "turn_off", {"entity_id": _group(garden.id)}, blocking=True
    )
    await hass.async_block_till_done()
    calls = _record_calls(hass)

    assert (await async_create_meta_area(hass, "global"))[0] is entry
    await hass.async_block_till_done()
    assert (
        await async_update_area(
            hass,
            "global",
            {"features": {"light_groups": {}}, "clear_timeout": 2},
        )
        == {}
    )
    await hass.async_block_till_done()
    await _advance(hass, 5)
    assert hass.states.get("light.adaptive_areas_light_groups_global_all_lights")
    assert await async_delete_area(hass, "global") == {}
    await hass.async_block_till_done()
    await _advance(hass, 5)

    assert calls == []
    assert hass.states.get(lamp_h).state == STATE_ON
    assert hass.states.get(lamp_g).state == STATE_OFF
    # The automation still releases the lamp it switched on itself.
    await _motion(hass, m_h, STATE_OFF)
    freezer.tick(timedelta(seconds=120))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()
    assert hass.states.get(lamp_h).state == STATE_OFF
    assert hass.states.get(lamp_g).state == STATE_OFF


async def test_no_listeners_remain_after_management(hass: HomeAssistant) -> None:
    """Create and delete leave the bus as it was."""
    entry, floor, _hall, _garden, _lamps, _motions = await _house(hass)
    await _reload(hass, entry)
    before = dict(hass.bus.async_listeners())

    for _ in range(2):
        assert (await async_create_meta_area(hass, floor.floor_id))[0] is entry
        await hass.async_block_till_done()
        assert await async_delete_area(hass, floor.floor_id) == {}
        await hass.async_block_till_done()

    after = dict(hass.bus.async_listeners())
    # Home Assistant's own Stores register for the final write on demand.
    for listeners in (before, after):
        listeners.pop(EVENT_HOMEASSISTANT_FINAL_WRITE, None)
    assert after == before


async def test_migrated_meta_area_stays_compatible(hass: HomeAssistant) -> None:
    """A stored legacy Meta configuration is not offered again and stays editable."""
    entry, *_ = await _house(hass, extra={"global": _meta_config("global", "Global")})
    assert "global" not in _candidates(hass)
    assert await async_update_area(hass, "global", {"clear_timeout": 3}) == {}
    await hass.async_block_till_done()
    assert entry.options[CONF_AREAS]["global"]["type"] == "meta"


async def test_floor_with_the_id_of_an_area_is_not_offered(
    hass: HomeAssistant,
) -> None:
    """Areas and floors share one key space in the stored options."""
    await _lux(hass, BRIGHT_LUX)
    floor = fr.async_get(hass).async_create("Cellar")
    cellar = ar.async_get(hass).async_create("Cellar")
    hall = ar.async_get(hass).async_create("Hall", floor_id=floor.floor_id)
    assert floor.floor_id == cellar.id
    (lamp,), (motion,) = await _devices(hass, ["hall"], {"hall": hall.id})
    await _setup(
        hass, _global_entry({hall.id: _area_config(hall.id, "Hall", lamp, motion)})
    )
    assert floor.floor_id not in _candidates(hass)


async def test_websocket_contract_and_permissions(
    hass: HomeAssistant, hass_ws_client, hass_admin_user
) -> None:
    """Candidates, derived members and the admin-only create command."""
    assert await async_setup_component(hass, "websocket_api", {})
    entry, floor, hall, garden, _lamps, _motions = await _house(hass)
    client = await hass_ws_client(hass)

    async def _call(**message):
        await client.send_json_auto_id(message)
        return await client.receive_json()

    result = (await _call(type="adaptive_areas/get_area_configuration"))["result"]
    assert [item["id"] for item in result["available_meta_areas"]] == [
        "global",
        "interior",
        "exterior",
        floor.floor_id,
    ]
    response = await _call(
        type="adaptive_areas/create_meta_area", area_id=floor.floor_id
    )
    assert response["result"] == {"ok": True, "errors": {}}
    await hass.async_block_till_done()
    fr.async_get(hass).async_update(floor.floor_id, name="Basement")
    await hass.async_block_till_done()
    result = (await _call(type="adaptive_areas/get_area_configuration"))["result"]
    meta = next(a for a in result["areas"] if a["area_id"] == floor.floor_id)
    assert meta["name"] == "Basement"
    assert [m["id"] for m in meta["members"]] == sorted([garden.id, hall.id])

    hass_admin_user.groups = []
    response = await _call(type="adaptive_areas/create_meta_area", area_id="global")
    assert response["error"]["code"] == "unauthorized"
    assert "global" not in entry.options[CONF_AREAS]


async def test_no_candidates_without_a_global_entry(hass: HomeAssistant) -> None:
    """Without the container nothing is offered or created."""
    assert await async_setup_component(hass, DOMAIN, {})
    assert available_meta_areas(hass) == []
    assert (await async_create_meta_area(hass, "global"))[1] == {
        "base": "Exactly one GlobalEntry is required"
    }


async def test_shared_lamp_keeps_first_come_first_served(
    hass: HomeAssistant, freezer
) -> None:
    """Managing a Meta Area changes neither the claim nor who releases the lamp."""
    await _lux(hass, DARK_LUX)
    floor = fr.async_get(hass).async_create("Ground")
    areas = ar.async_get(hass)
    hall = areas.async_create("Hall", floor_id=floor.floor_id)
    den = areas.async_create("Den", floor_id=floor.floor_id)
    (lamp, _spare), (m_h, m_d) = await _devices(hass, ["hall", "den"])
    entry = _global_entry(
        {
            hall.id: _area_config(hall.id, "Hall", lamp, m_h),
            den.id: _area_config(den.id, "Den", lamp, m_d),
        }
    )
    await _setup(hass, entry)
    for slug in (hall.id, den.id):
        await _enable(hass, _switch(slug))
    await _motion(hass, m_h, STATE_ON)
    await _motion(hass, m_d, STATE_ON)
    assert hass.states.get(lamp).state == STATE_ON
    calls = _record_calls(hass)

    assert (await async_create_meta_area(hass, floor.floor_id))[0] is entry
    await hass.async_block_till_done()
    assert await async_delete_area(hass, floor.floor_id) == {}
    await hass.async_block_till_done()
    assert calls == []

    async def _leave(motion: str) -> None:
        await _motion(hass, motion, STATE_OFF)
        freezer.tick(timedelta(seconds=120))
        async_fire_time_changed(hass, dt_util.utcnow())
        await hass.async_block_till_done()

    await _leave(m_h)
    assert hass.states.get(lamp).state == STATE_ON
    await _leave(m_d)
    assert hass.states.get(lamp).state == STATE_OFF


@pytest.mark.parametrize("occupied", [False, True])
async def test_emptied_meta_area_is_unknown_and_recovers(
    hass: HomeAssistant, occupied: bool
) -> None:
    """Losing every member keeps the configuration and switches nothing."""
    entry, floor, hall, garden, _lamps, (motion_h, motion_g) = await _house(
        hass, lux=DARK_LUX
    )
    meta_id = floor.floor_id
    assert (await async_create_meta_area(hass, meta_id))[0] is entry
    await hass.async_block_till_done()
    assert not await async_update_area(
        hass, meta_id, {"features": {"light_groups": {}}}
    )
    await hass.async_block_till_done()
    for slug in (hall.id, garden.id):
        await _enable(hass, _switch(slug))
    if occupied:
        await _motion(hass, motion_h, STATE_ON)
        assert hass.states.get(_presence(meta_id)).state == STATE_ON
    stored = entry.options[CONF_AREAS][meta_id]
    calls = _record_calls(hass)

    areas = ar.async_get(hass)
    for area_id in (hall.id, garden.id):
        areas.async_update(area_id, floor_id=None)
    await hass.async_block_till_done()
    await _reload(hass, entry)

    meta = _meta(hass, entry, meta_id)
    summary = build_area_summary(hass, meta)
    assert (summary["members"], summary["members_total"]) == ([], 0)
    assert summary["presence"]["state"] == "unknown"
    assert hass.states.get(_presence(meta_id)).state != STATE_ON
    assert entry.options[CONF_AREAS][meta_id] == stored
    assert calls == []

    areas.async_update(hall.id, floor_id=meta_id)
    await hass.async_block_till_done()
    await _reload(hass, entry)
    await _motion(hass, motion_h, STATE_ON)

    assert build_area_summary(hass, _meta(hass, entry, meta_id))["members"] == [hall.id]
    assert hass.states.get(_presence(meta_id)).state == STATE_ON


@pytest.mark.parametrize("area_id", ["keller", "global", "interior", "exterior"])
async def test_colliding_regular_area_beside_managed_meta_areas(
    hass: HomeAssistant, area_id: str
) -> None:
    """A regular Area with a reserved ID is a member; its ID is never offered."""
    floor = fr.async_get(hass).async_create("Keller")
    areas = ar.async_get(hass)
    colliding = areas.async_create(area_id.capitalize(), floor_id=floor.floor_id)
    den = areas.async_create("Den", floor_id=floor.floor_id)
    (lamp, lamp_d), (motion, motion_d) = await _devices(
        hass, ["one", "two"], {"one": colliding.id, "two": den.id}
    )
    entry = _global_entry(
        {
            colliding.id: _area_config(colliding.id, colliding.name, lamp, motion),
            den.id: _area_config(den.id, "Den", lamp_d, motion_d),
        }
    )
    await _setup(hass, entry)
    meta_id = "global" if area_id != "global" else "interior"

    assert area_id not in _candidates(hass)
    assert (await async_create_meta_area(hass, area_id))[0] is None
    assert _candidates(hass)[meta_id] == sorted([colliding.id, den.id])
    before = _registered(hass, entry)
    calls = _record_calls(hass)
    assert (await async_create_meta_area(hass, meta_id))[0] is entry
    await hass.async_block_till_done()
    assert calls == []

    await _motion(hass, motion, STATE_ON)
    assert hass.states.get(_presence(meta_id)).state == STATE_ON
    await _reload(hass, entry)
    assert not _meta(hass, entry, colliding.id).is_meta()
    assert await async_delete_area(hass, meta_id) == {}
    await hass.async_block_till_done()
    assert _registered(hass, entry) == before
