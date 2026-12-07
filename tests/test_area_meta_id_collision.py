"""A regular Area stays regular when its ID equals a floor or Meta type ID."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import STATE_OFF, STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.util import dt as dt_util
import pytest
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.adaptive_areas.base.adaptive import AdaptiveMetaArea
from custom_components.adaptive_areas.const import CONF_AREAS
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from custom_components.adaptive_areas.repairs import config_entry_area_exists

from tests.test_global_entry_lifecycle import (
    DARK_LUX,
    _area_config,
    _devices,
    _enable,
    _global_entry,
    _lux,
    _meta_config,
    _motion,
    _record_calls,
    _registered,
    _reload,
    _setup,
    _switch,
)

# "keller" is both a Home Assistant Area and a floor; the others are Meta type IDs.
COLLIDING = ["keller", "global", "interior", "exterior"]


def _presence(slug: str) -> str:
    return f"binary_sensor.adaptive_areas_presence_tracking_{slug}_area_state"


def _runtime(hass: HomeAssistant, entry, area_id: str):
    return next(
        (a for a in get_runtime_areas_for_entry(hass, entry) if a.id == area_id), None
    )


async def _house(hass: HomeAssistant, area_id: str, *, shared: bool = False):
    """Set up a colliding regular Area next to a second Area on the same floor."""
    await _lux(hass, DARK_LUX)
    floor = fr.async_get(hass).async_create("Keller")
    areas = ar.async_get(hass)
    colliding = areas.async_create(area_id.capitalize(), floor_id=floor.floor_id)
    other = areas.async_create("Den", floor_id=floor.floor_id)
    assert colliding.id == area_id
    (lamp, lamp_o), (motion, motion_o) = await _devices(
        hass, ["one", "two"], {"one": colliding.id, "two": other.id}
    )
    entry = _global_entry(
        {
            colliding.id: _area_config(colliding.id, colliding.name, lamp, motion),
            other.id: _area_config(
                other.id, "Den", lamp if shared else lamp_o, motion_o
            ),
        }
    )
    await _setup(hass, entry)
    return entry, floor, colliding, other, (lamp, lamp_o), (motion, motion_o)


async def _leave(hass: HomeAssistant, freezer, motion: str) -> None:
    await _motion(hass, motion, STATE_OFF)
    freezer.tick(timedelta(seconds=120))
    async_fire_time_changed(hass, dt_util.utcnow())
    await hass.async_block_till_done()


@pytest.mark.parametrize("area_id", COLLIDING)
async def test_regular_area_uses_its_own_sources(
    hass: HomeAssistant, area_id: str
) -> None:
    """Class, presence and light control follow the Area's own configuration."""
    entry, _floor, colliding, _other, (lamp, lamp_o), (motion, motion_o) = await _house(
        hass, area_id
    )
    area = _runtime(hass, entry, colliding.id)
    assert not area.is_meta()
    assert not isinstance(area, AdaptiveMetaArea)
    assert area.name == colliding.name
    for slug in (colliding.id, "den"):
        await _enable(hass, _switch(slug))

    await _motion(hass, motion_o, STATE_ON)
    assert hass.states.get(_presence(colliding.id)).state == STATE_OFF
    assert hass.states.get(lamp).state == STATE_OFF

    await _motion(hass, motion, STATE_ON)
    assert hass.states.get(_presence(colliding.id)).state == STATE_ON
    assert hass.states.get(lamp).state == STATE_ON
    presence = er.async_get(hass).async_get(_presence(colliding.id))
    assert presence.area_id == colliding.id


@pytest.mark.parametrize("area_id", COLLIDING)
async def test_identity_survives_rename_move_and_reload(
    hass: HomeAssistant, area_id: str
) -> None:
    """Renaming, moving and reloading keep the Area regular and its entities."""
    entry, floor, colliding, _other, _lamps, _motions = await _house(hass, area_id)
    entities = _registered(hass, entry)
    calls = _record_calls(hass)

    ar.async_get(hass).async_update(colliding.id, name="Renamed", floor_id=None)
    fr.async_get(hass).async_update(floor.floor_id, name="Basement")
    await hass.async_block_till_done()
    await _reload(hass, entry)

    area = _runtime(hass, entry, colliding.id)
    assert not area.is_meta() and not isinstance(area, AdaptiveMetaArea)
    assert area.name == "Renamed"
    assert _registered(hass, entry) == entities
    assert calls == []


@pytest.mark.parametrize("area_id", COLLIDING)
async def test_manual_override_and_shared_lamp(
    hass: HomeAssistant, freezer, area_id: str
) -> None:
    """First come, first served: the lamp goes off when the last user leaves."""
    _entry, _floor, colliding, _other, (lamp, _spare), (motion, motion_o) = (
        await _house(hass, area_id, shared=True)
    )
    for slug in (colliding.id, "den"):
        await _enable(hass, _switch(slug))
    await _motion(hass, motion, STATE_ON)
    await _motion(hass, motion_o, STATE_ON)
    assert hass.states.get(lamp).state == STATE_ON

    await _leave(hass, freezer, motion)
    assert hass.states.get(lamp).state == STATE_ON
    await _leave(hass, freezer, motion_o)
    assert hass.states.get(lamp).state == STATE_OFF


async def test_deleted_area_with_floor_of_same_id_is_skipped(
    hass: HomeAssistant,
) -> None:
    """The floor does not stand in for the deleted Area; the rest keeps running."""
    entry, _floor, colliding, other, _lamps, _motions = await _house(hass, "keller")

    ar.async_get(hass).async_delete(colliding.id)
    await hass.async_block_till_done()
    await _reload(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert _runtime(hass, entry, colliding.id) is None
    assert _runtime(hass, entry, other.id) is not None
    assert colliding.id in entry.options[CONF_AREAS]
    assert not config_entry_area_exists(hass, entry)


@pytest.mark.parametrize("meta_id", ["keller", "global", "interior", "exterior"])
async def test_stored_meta_area_stays_meta_next_to_area_of_same_id(
    hass: HomeAssistant, meta_id: str
) -> None:
    """The stored type decides, so a later Area with that ID changes nothing."""
    floor = fr.async_get(hass).async_create("Keller")
    areas = ar.async_get(hass)
    areas.async_create(meta_id.capitalize())
    other = areas.async_create("Den", floor_id=floor.floor_id)
    (lamp,), (motion,) = await _devices(hass, ["den"], {"den": other.id})
    entry = _global_entry(
        {
            other.id: _area_config(other.id, "Den", lamp, motion),
            meta_id: _meta_config(meta_id, meta_id.capitalize()),
        }
    )
    await _setup(hass, entry)

    area = _runtime(hass, entry, meta_id)
    assert area.is_meta() and isinstance(area, AdaptiveMetaArea)


async def test_floor_meta_area_without_floor_is_not_built_from_area(
    hass: HomeAssistant,
) -> None:
    """A deleted floor leaves its Meta Area skipped, even with a same-named Area."""
    areas = ar.async_get(hass)
    areas.async_create("Keller")
    other = areas.async_create("Den")
    (lamp,), (motion,) = await _devices(hass, ["den"], {"den": other.id})
    entry = _global_entry(
        {
            other.id: _area_config(other.id, "Den", lamp, motion),
            "keller": _meta_config("keller", "Keller"),
        }
    )
    await _setup(hass, entry)

    assert entry.state is ConfigEntryState.LOADED
    assert _runtime(hass, entry, "keller") is None
    assert not config_entry_area_exists(hass, entry)


async def test_meta_configuration_without_stored_type_keeps_working(
    hass: HomeAssistant,
) -> None:
    """Without a type and without such an Area the ID still means a Meta Area."""
    areas = ar.async_get(hass)
    other = areas.async_create("Den")
    (lamp,), (motion,) = await _devices(hass, ["den"], {"den": other.id})
    meta = _meta_config("interior", "Interior")
    del meta["type"]
    entry = _global_entry(
        {other.id: _area_config(other.id, "Den", lamp, motion), "interior": meta}
    )
    await _setup(hass, entry)

    assert isinstance(_runtime(hass, entry, "interior"), AdaptiveMetaArea)
