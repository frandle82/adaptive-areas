"""Quality Scale rules entity-unique-id and has-entity-name for every created entity."""

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.adaptive_areas.const import (
    CONF_ENABLED_FEATURES,
    CONF_FEATURE_AGGREGATION,
    CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER,
    CONF_FEATURE_PRESENCE_HOLD,
    CONF_FEATURE_ROOM_USAGE,
    CONF_FEATURE_WASP_IN_A_BOX,
    DOMAIN,
)

from tests.const import MockAreaIds
from tests.helpers import (
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)


async def test_every_entity_has_unique_id_and_entity_name(hass: HomeAssistant) -> None:
    """All registered entities are stable (unique ID) and use device-relative names."""
    data = get_basic_config_entry_data(MockAreaIds.KITCHEN)
    data[CONF_ENABLED_FEATURES] = {
        CONF_FEATURE_AGGREGATION: {},
        CONF_FEATURE_PRESENCE_HOLD: {},
        CONF_FEATURE_ROOM_USAGE: {},
        CONF_FEATURE_WASP_IN_A_BOX: {},
        CONF_FEATURE_AREA_AWARE_MEDIA_PLAYER: {},
    }
    entry = MockConfigEntry(domain=DOMAIN, data=data, options=data)
    await init_integration(hass, [entry])

    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    platforms = {e.domain for e in entries}
    assert {"binary_sensor", "switch"} <= platforms
    unique_ids = [e.unique_id for e in entries]
    assert all(unique_ids)
    assert len(unique_ids) == len(set(unique_ids)), "duplicate unique IDs"
    assert all(e.has_entity_name for e in entries), [
        e.entity_id for e in entries if not e.has_entity_name
    ]
    await shutdown_integration(hass, [entry])
