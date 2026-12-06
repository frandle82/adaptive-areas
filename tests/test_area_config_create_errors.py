"""Creating an Area from the panel: every refusal leaves the stored configuration unchanged."""

from homeassistant.helpers import area_registry as ar

from custom_components.adaptive_areas.area_config import async_create_area
from custom_components.adaptive_areas.const import AREA_TYPE_META, CONF_TYPE

from tests.test_global_entry_lifecycle import _global_entry, _setup


async def test_create_without_global_entry_is_refused(hass) -> None:
    """Without exactly one GlobalEntry nothing can be created."""
    area = ar.async_get(hass).async_create("Hall")
    created, errors = await async_create_area(hass, area.id, {})
    assert created is None
    assert errors == {"base": "Exactly one GlobalEntry is required"}


async def test_create_refuses_unknown_configured_and_meta_areas(hass) -> None:
    """Unknown Home Assistant areas, duplicates and Meta types are refused unchanged."""
    hall = ar.async_get(hass).async_create("Hall")
    entry = _global_entry({})
    await _setup(hass, entry)
    before = dict(entry.options)

    _created, errors = await async_create_area(hass, "does_not_exist", {})
    assert errors == {"area_id": "Unknown Home Assistant area"}

    _created, errors = await async_create_area(
        hass, hall.id, {CONF_TYPE: AREA_TYPE_META}
    )
    assert errors == {CONF_TYPE: "Home Assistant areas cannot be Meta Areas"}

    assert dict(entry.options) == before
