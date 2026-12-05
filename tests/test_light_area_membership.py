"""Lamp discovery follows the effective HA Area; manual groups may use any lamp.

Real registries, real config entries and the real options flow.
"""

from __future__ import annotations

from homeassistant.components.light.const import DOMAIN as LIGHT_DOMAIN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import floor_registry as fr
from homeassistant.helpers.area_registry import async_get as async_get_ar
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.adaptive_areas.config_flow import OptionsFlowHandler
from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_EXCLUDE_ENTITIES,
    CONF_FEATURE_LIGHT_GROUPS,
    CONF_OVERHEAD_LIGHTS,
    DOMAIN,
)
from custom_components.adaptive_areas.helpers.area import get_runtime_areas_for_entry
from tests.const import MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    shutdown_integration,
)

KITCHEN = MockAreaIds.KITCHEN.value
LIVING = MockAreaIds.LIVING_ROOM.value
AREAS = [MockAreaIds.KITCHEN, MockAreaIds.LIVING_ROOM]


def _entry(
    area: MockAreaIds, groups: dict | None = None, exclude: list[str] | None = None
) -> MockConfigEntry:
    options = get_basic_config_entry_data(area)
    options[CONF_ENABLED_FEATURES] = {CONF_FEATURE_LIGHT_GROUPS: groups or {}}
    options[CONF_EXCLUDE_ENTITIES] = exclude or []
    return MockConfigEntry(
        domain=DOMAIN, data=get_basic_config_entry_data(area), options=options
    )


def _device(hass: HomeAssistant, name: str, area_id: str | None) -> str:
    source = MockConfigEntry(domain="test")
    source.add_to_hass(hass)
    registry = dr.async_get(hass)
    device = registry.async_get_or_create(
        config_entry_id=source.entry_id, identifiers={("test", name)}
    )
    registry.async_update_device(device.id, area_id=area_id)
    return device.id


def _lamp(
    hass: HomeAssistant,
    name: str,
    *,
    device_id: str | None = None,
    area_id: str | None = None,
) -> str:
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        LIGHT_DOMAIN,
        "test",
        name,
        suggested_object_id=name,
        original_name=name,
        device_id=device_id,
    ).entity_id
    if area_id is not None:
        registry.async_update_entity(entity_id, area_id=area_id)
    hass.states.async_set(entity_id, "off")
    return entity_id


def _lamps_of(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    area = get_runtime_areas_for_entry(hass, entry)[0]
    return {item["entity_id"] for item in area.entities.get(LIGHT_DOMAIN, [])}


def _prepare_areas(hass: HomeAssistant) -> None:
    """Create both HA Areas on one floor before any registry entry uses them."""
    floor = fr.async_get(hass).async_create("shared floor")
    registry = async_get_ar(hass)
    for area in AREAS:
        registry.async_create(name=area.value, floor_id=floor.floor_id)


async def _init(hass: HomeAssistant, entries: list[MockConfigEntry]) -> None:
    # The Areas exist already (see _prepare_areas); init_integration must not re-create.
    for entry in entries:
        entry.add_to_hass(hass)
    from homeassistant.setup import async_setup_component

    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()


async def test_discovery_follows_the_effective_ha_area(hass: HomeAssistant) -> None:
    """The entity's own Area wins over the device's; a shared floor adds nothing."""
    _prepare_areas(hass)
    kitchen_device = _device(hass, "kitchen_device", KITCHEN)
    living_device = _device(hass, "living_device", LIVING)
    own = _lamp(hass, "own", area_id=KITCHEN)
    inherited = _lamp(hass, "inherited", device_id=kitchen_device)
    moved_away = _lamp(hass, "moved_away", device_id=kitchen_device, area_id=LIVING)
    moved_in = _lamp(hass, "moved_in", device_id=living_device, area_id=KITCHEN)
    foreign = _lamp(hass, "foreign", device_id=living_device)
    unassigned = _lamp(hass, "unassigned")

    kitchen, living = _entry(MockAreaIds.KITCHEN), _entry(MockAreaIds.LIVING_ROOM)
    await _init(hass, [kitchen, living])
    try:
        assert _lamps_of(hass, kitchen) == {own, inherited, moved_in}
        assert _lamps_of(hass, living) == {moved_away, foreign}
        assert unassigned not in _lamps_of(hass, kitchen) | _lamps_of(hass, living)
    finally:
        await shutdown_integration(hass, [kitchen, living])


async def test_excluded_and_disabled_lamps_are_not_discovered(
    hass: HomeAssistant,
) -> None:
    """Exclusions and disabled entities stay out of the discovered lamps."""
    _prepare_areas(hass)
    kept = _lamp(hass, "kept", area_id=KITCHEN)
    excluded = _lamp(hass, "excluded", area_id=KITCHEN)
    disabled = _lamp(hass, "disabled", area_id=KITCHEN)
    er.async_get(hass).async_update_entity(
        disabled, disabled_by=er.RegistryEntryDisabler.USER
    )

    kitchen = _entry(MockAreaIds.KITCHEN, exclude=[excluded])
    await _init(hass, [kitchen])
    try:
        assert _lamps_of(hass, kitchen) == {kept}
    finally:
        await shutdown_integration(hass, [kitchen])


async def test_moving_an_inherited_lamp_reloads_the_old_area(
    hass: HomeAssistant,
) -> None:
    """A lamp that gets its own Area leaves the Area it inherited from its device."""
    _prepare_areas(hass)
    device = _device(hass, "kitchen_device", KITCHEN)
    lamp = _lamp(hass, "inherited", device_id=device)

    kitchen = _entry(MockAreaIds.KITCHEN)
    await _init(hass, [kitchen])
    try:
        assert _lamps_of(hass, kitchen) == {lamp}
        area = get_runtime_areas_for_entry(hass, kitchen)[0]
        event = {
            "action": "update",
            "entity_id": lamp,
            "changes": {"area_id": None},
        }
        er.async_get(hass).async_update_entity(lamp, area_id=LIVING)
        assert area.make_entity_registry_filter()(event)
    finally:
        await shutdown_integration(hass, [kitchen])


async def test_options_flow_offers_and_keeps_a_lamp_of_another_area(
    hass: HomeAssistant,
) -> None:
    """The form's own schema accepts a foreign lamp; it survives save and reload."""
    _prepare_areas(hass)
    own = _lamp(hass, "own", area_id=KITCHEN)
    foreign = _lamp(hass, "foreign", area_id=LIVING)

    kitchen = _entry(MockAreaIds.KITCHEN)
    await _init(hass, [kitchen])
    try:
        flow = OptionsFlowHandler()
        flow.hass = hass
        flow.handler = kitchen.entry_id
        await flow.async_step_init()
        form = await flow.async_step_feature_conf_light_groups()
        # Home Assistant validates the submitted data with exactly this schema.
        data = form["data_schema"]({CONF_OVERHEAD_LIGHTS: [own, foreign]})
        result = await flow.async_step_feature_conf_light_groups(data)
        assert not result.get("errors")
        saved = flow.area_options[CONF_ENABLED_FEATURES][CONF_FEATURE_LIGHT_GROUPS]
        assert saved[CONF_OVERHEAD_LIGHTS] == [own, foreign]
        assert er.async_get(hass).async_get(foreign).area_id == LIVING

        hass.config_entries.async_update_entry(kitchen, options=dict(flow.area_options))
        assert await hass.config_entries.async_reload(kitchen.entry_id)
        await hass.async_block_till_done()
        stored = kitchen.options[CONF_ENABLED_FEATURES][CONF_FEATURE_LIGHT_GROUPS]
        assert stored[CONF_OVERHEAD_LIGHTS] == [own, foreign]
        group = hass.states.get(
            "light.adaptive_areas_light_groups_kitchen_overhead_lights"
        )
        assert group.attributes["entity_id"] == [own, foreign]
    finally:
        await shutdown_integration(hass, [kitchen])


async def test_options_form_keeps_a_stored_lamp_without_state(
    hass: HomeAssistant,
) -> None:
    """A stored member that currently has no state does not block the form."""
    _prepare_areas(hass)
    own = _lamp(hass, "own", area_id=KITCHEN)
    stored = "light.currently_missing"

    kitchen = _entry(MockAreaIds.KITCHEN, {CONF_OVERHEAD_LIGHTS: [stored]})
    await _init(hass, [kitchen])
    try:
        flow = OptionsFlowHandler()
        flow.hass = hass
        flow.handler = kitchen.entry_id
        await flow.async_step_init()
        form = await flow.async_step_feature_conf_light_groups()
        data = form["data_schema"]({CONF_OVERHEAD_LIGHTS: [stored, own]})
        result = await flow.async_step_feature_conf_light_groups(data)
        assert not result.get("errors")
    finally:
        await shutdown_integration(hass, [kitchen])
