"""Test initializing the system."""

import logging
from unittest.mock import patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN
from homeassistant.const import STATE_UNKNOWN
from homeassistant.core import HomeAssistant

from custom_components.adaptive_areas.helpers.area import (
    get_runtime,
    get_runtime_areas_for_entry,
)

from tests.runtime_helpers import has_runtime
from tests.const import MockAreaIds
from tests.helpers import (
    global_config_entry,
    assert_state,
    get_basic_config_entry_data,
    init_integration,
    shutdown_integration,
)

_LOGGER = logging.getLogger(__name__)


async def test_init_default_config(
    hass: HomeAssistant, basic_config_entry: MockConfigEntry, _setup_integration_basic
) -> None:
    """Test loading the integration."""

    # Validate the right enties were created.
    area_binary_sensor = hass.states.get(
        f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_presence_tracking_kitchen_area_state"
    )

    # No presence source: nothing can tell whether the Area is vacant.
    assert_state(area_binary_sensor, STATE_UNKNOWN)


async def test_global_entry_sets_up_all_runtime_areas(
    hass: HomeAssistant,
) -> None:
    """A GlobalEntry loads each configured Area while forwarding platforms once."""
    area_ids = [
        MockAreaIds.KITCHEN,
        MockAreaIds.LIVING_ROOM,
        MockAreaIds.MASTER_BEDROOM,
    ]
    areas = {
        area_id.value: get_basic_config_entry_data(area_id) for area_id in area_ids
    }
    entry = global_config_entry(*areas.values())

    with patch.object(
        hass.config_entries,
        "async_forward_entry_setups",
        wraps=hass.config_entries.async_forward_entry_setups,
    ) as forward_setups:
        await init_integration(hass, [entry], areas=area_ids)

    forward_setups.assert_awaited_once()
    assert {str(platform) for platform in forward_setups.await_args.args[1]} >= {
        "sensor",
        "binary_sensor",
        "switch",
    }

    runtime_areas = get_runtime_areas_for_entry(hass, entry)
    assert [area.id for area in runtime_areas] == sorted(areas)
    assert len(get_runtime(hass, entry).areas) == 3
    for area_id in area_ids:
        assert (
            hass.states.get(
                f"{BINARY_SENSOR_DOMAIN}.adaptive_areas_presence_tracking_"
                f"{area_id.value}_area_state"
            )
            is not None
        )

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert not has_runtime(hass, entry)

    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert len(get_runtime_areas_for_entry(hass, entry)) == 3

    await shutdown_integration(hass, [entry])
    assert not has_runtime(hass, entry)
